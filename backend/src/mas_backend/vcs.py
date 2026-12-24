"""Bounded, Owner-only Git reads and optimistic review validation."""
import asyncio
import codecs
from dataclasses import dataclass
from functools import cached_property
from itertools import batched
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
from typing import Literal

from fastapi import Query

from .adapters import clean_environment
from .common import Problem, digest, encoded
from .config import resolve
from .generated import DiffTarget, FileContent, VcsCommits, VcsDiff, VcsStatus

PATCH_LIMIT = 256 * 1024
CONTENT_LIMIT = 512 * 1024
DIFF_LIMIT = 1024 * 1024
FILE_LIMIT = 256
GIT_TIMEOUT = 5
LFS = b"version https://git-lfs.github.com/spec/v1"
GIT_OPTIONS = (
    "--no-optional-locks", "--no-pager", "--no-replace-objects",
    "-c", "core.fsmonitor=false", "-c", "core.quotepath=false",
    "-c", "diff.external=", "-c", "log.showSignature=false",
    "-c", "color.ui=false", "-c", "submodule.recurse=false",
    "-c", "diff.submodule=short",
    "-c", "core.hooksPath=" + os.devnull,
)
DIFF_OPTIONS = ("--no-ext-diff", "--no-textconv", "--color=never", "--ignore-submodules=dirty")
STATES = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed",
          "T": "type_changed", "U": "conflicted", "?": "untracked"}


def invalid_path():
    return Problem(422, "invalid_path", "Expected a regular file inside the registered folder.")


def special_mode(*modes):
    return any(mode in (b"120000", b"160000") for mode in modes)


def changed():
    return Problem(409, "snapshot_changed", "Reviewed files or HEAD changed. Refresh the diff.")


def git_error():
    return Problem(422, "git_error", "Cannot read this Git repository or revision.")


def git_environment():
    env = {k: v for k, v in clean_environment().items() if k.upper() in {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMDATA",
    }}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_CONFIG_NOSYSTEM="1",
               GIT_ALLOW_PROTOCOL="", LC_ALL="C")
    return env


async def execute(cwd, env, args, limit, allowed=(0,)):
    """Read at most limit + one overflow byte. Never buffer stderr or wait on a full pipe."""
    executable = shutil.which("git", path=env["PATH"])
    if not executable:
        raise Problem(503, "git_unavailable", "Git is unavailable.")
    process = None
    try:
        async with asyncio.timeout(GIT_TIMEOUT):
            process = await asyncio.create_subprocess_exec(
                executable, *GIT_OPTIONS, *args, cwd=cwd, env=env, limit=16384,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            data = bytearray()
            while chunk := await process.stdout.read(min(16384, limit + 1 - len(data))):
                data.extend(chunk)
                if len(data) > limit:
                    return bytes(data[:limit]), True
            if await process.wait() not in allowed:
                raise git_error()
            return bytes(data), False
    except TimeoutError as exc:
        raise Problem(503, "git_timeout", "Git exceeded its five-second deadline.") from exc
    except OSError as exc:
        raise Problem(503, "git_unavailable", "Cannot start Git.") from exc
    finally:
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            while await process.stdout.read(16384):
                pass
            await process.wait()


async def git_config(root, env):
    # Read system defaults (including Git for Windows line endings) only during
    # config discovery. No status, index scan or conversion runs in this step.
    probe = env.copy()
    probe.pop("GIT_CONFIG_NOSYSTEM")
    pattern = r"^(core\.(autocrlf|eol)|filter\..*\.(clean|smudge|process))$"
    data, overflow = await execute(root, probe, ("config", "-z", "--get-regexp", pattern),
                                   65536, (0, 1))
    if overflow:
        raise git_error()
    settings = {"core.autocrlf": "false", "core.eol": "native"}
    for record in data.split(b"\0")[:-1]:
        key, _, value = record.partition(b"\n")
        name = key.decode("utf-8", "strict")
        if name.startswith("core."):
            settings[name] = value.decode("ascii") if b"\n" in record else "true"
        else:
            driver = name.rsplit(".", 1)[0]
            if "=" in driver or "\n" in driver:
                raise git_error()
            for action in ("clean", "smudge", "process", "required"):
                settings[driver + "." + action] = "false" if action == "required" else ""
    return [arg for key, value in settings.items() for arg in ("-c", f"{key}={value}")]


@dataclass
class Content:
    data: bytes
    truncated: bool
    mode: int = 0

    @cached_property
    def text(self):
        if b"\0" in self.data:
            return None
        try:
            # A byte cap may split a multibyte character. Drop only an
            # incomplete trailing sequence, never replace invalid file bytes.
            return codecs.utf_8_decode(self.data, "strict", not self.truncated)[0]
        except UnicodeDecodeError:
            return None

    @property
    def binary(self):
        return self.text is None

    @property
    def lfs(self):
        return self.data.startswith((LFS + b"\n", LFS + b"\r\n")) or self.data == LFS


def read_regular(path, limit=CONTENT_LIMIT):
    try:
        original = path.lstat()
        if not stat.S_ISREG(original.st_mode):
            raise invalid_path()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb", buffering=0) as stream:
            info = os.fstat(stream.fileno())
            # Windows has no O_NOFOLLOW. Check the opened file identity too.
            if (not stat.S_ISREG(info.st_mode) or not os.path.samestat(original, info)
                    or path.resolve(strict=True) != path):
                raise invalid_path()
            data = stream.read(limit + 1)
            return Content(data[:limit], len(data) > limit, info.st_mode)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise invalid_path() from exc


class Folder:
    def __init__(self, config, folder_id):
        self.config = config
        self.id = folder_id
        self.root = resolve(config, dict(folder_id=folder_id, path="."))
        roots = {f["id"]: Path(f["path"]) for f in config["folders"]}
        self.logs = {self.root / ".handoff"}
        self.logs.update(roots[log["folder_id"]] / log["relative_path"] for log in config["logs"])
        self.owns = [(a["id"], roots[r["folder_id"]] / r["path"])
                     for a in config["agents"] for r in a["owns"]]

    def path(self, name):
        rel = PurePosixPath(name)
        if (not rel.parts or len(name) > 4096 or rel.as_posix() != name
                or any(p.lower() == ".git" for p in rel.parts)):
            raise invalid_path()
        try:
            path = resolve(self.config, dict(folder_id=self.id, path=name))
            if path.exists():
                if not stat.S_ISREG(path.lstat().st_mode):
                    raise invalid_path()
            else:
                # Deleted files (including removed directories) still need
                # canonical, contained ancestors.
                parent = resolve(self.config, dict(folder_id=self.id, path=rel.parent.as_posix()))
                if path != parent / rel.name:
                    raise invalid_path()
            return path
        except (OSError, RuntimeError, ValueError) as exc:
            raise invalid_path() from exc

    def owners(self, name):
        return [agent for agent, base in self.owns if (self.root / name).is_relative_to(base)]

    def is_log(self, name):
        return any((self.root / name).is_relative_to(log) for log in self.logs)


class Repository:
    @classmethod
    async def open(cls, folder):
        self = cls()
        self.folder = folder
        self.root = folder.root
        self.env = git_environment()
        try:
            self.options = await git_config(self.root, self.env)
            paths = await self.run("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir")
            top, metadata = paths.decode().splitlines()
            self.root = Path(top).resolve(strict=True)
            self.git_dir = Path(metadata).resolve(strict=True)
            relative = folder.root.relative_to(self.root).as_posix()
        except (OSError, ValueError) as exc:
            raise git_error() from exc
        self.env.update(GIT_DIR=str(self.git_dir), GIT_WORK_TREE=str(self.root))
        self.prefix = "" if relative == "." else relative + "/"
        self.scope = [":(literal)" + relative if self.prefix else "."]
        self.scope.extend(":(exclude,literal)" + p.relative_to(self.root).as_posix()
                          for p in folder.logs if p.is_relative_to(folder.root))
        self.head = await self.revision("HEAD")
        return self

    async def output(self, *args, limit, allowed=(0,)):
        return await execute(self.root, self.env, [*self.options, *args], limit, allowed)

    async def run(self, *args, allowed=(0,)):
        data, truncated = await self.output(*args, limit=DIFF_LIMIT, allowed=allowed)
        if truncated:
            raise Problem(413, "too_large", "Git metadata exceeds the review limit.")
        return data

    async def revision(self, rev):
        data = await self.run("rev-parse", "--verify", "--quiet", "--end-of-options",
                              rev + "^{commit}", allowed=(0, 1))
        return data.decode().strip() or None

    def literal(self, path):
        return ":(literal)" + self.prefix + path

    def relative(self, raw):
        try:
            name = raw.decode()
        except UnicodeError as exc:
            raise invalid_path() from exc
        if not name.startswith(self.prefix):
            raise invalid_path()
        return name[len(self.prefix):]

    async def blob(self, oid, limit=CONTENT_LIMIT):
        return Content(*await self.output("cat-file", "blob", oid, limit=limit))

    async def head_file(self, name):
        if not self.head:
            return None
        data = await self.run("ls-tree", "-z", self.head, "--", self.literal(name))
        if not data:
            return None
        metadata, _, raw = data.removesuffix(b"\0").partition(b"\t")
        mode, kind, oid = metadata.split()
        if kind != b"blob" or not mode.startswith(b"100") or self.relative(raw) != name:
            raise invalid_path()
        return await self.blob(oid.decode())

    async def commits(self, limit):
        if not self.head:
            return {"items": []}
        data = await self.run("log", *DIFF_OPTIONS, "-z", "--format=%H%x00%an%x00%aI%x00%s",
                              f"-{limit}", self.head, "--", *self.scope)
        fields = data.decode("utf-8", "replace").split("\0")[:-1]
        if len(fields) % 4:
            raise git_error()
        return {"items": [dict(sha=sha, author=author, timestamp=timestamp, subject=subject)
                          for sha, author, timestamp, subject in batched(fields, 4)]}

    async def status_entries(self):
        # Porcelain v2 includes HEAD, index and worktree modes, even for
        # removed links and Windows checkouts that materialize links as files.
        data = await self.run("status", "--porcelain=v2", "-z", "--find-renames",
                              "--untracked-files=all", "--ignore-submodules=dirty", "--", *self.scope)
        fields = iter(data.split(b"\0")[:-1])
        entries = {}
        for record in fields:
            kind = record[:1]
            if kind == b"?":
                xy, raw, special = "??", record[2:], False
            else:
                count = {b"1": 8, b"2": 9, b"u": 10}[kind]
                parts = record.split(b" ", count)
                xy, raw = parts[1].decode(), parts[-1]
                special = special_mode(*parts[3:7 if kind == b"u" else 6])
            name = self.relative(raw)
            old = self.relative(next(fields)) if kind == b"2" else None
            if self.folder.is_log(name):
                continue
            code = "U" if kind == b"u" else "R" if old else "T" if "T" in xy else xy.strip(".")[0]
            entries[name] = Change(name, STATES.get(code, "modified"), old,
                                   xy[0] not in ".?", xy[1] != ".", special=special)
        return entries

    async def status(self):
        entries = await self.status_entries()
        # Porcelain can report a size-only change when a checkout switches
        # from LF to CRLF. Git's content comparison applies the EOL rules.
        if any(e.unstaged and e.status == "modified" for e in entries.values()):
            data = await self.run("diff", *DIFF_OPTIONS, "--name-only", "-z", "--", *self.scope)
            modified = {self.relative(p) for p in data.split(b"\0")[:-1]}
            for name, entry in list(entries.items()):
                if entry.status == "modified" and name not in modified:
                    entry.unstaged = False
                    if not entry.staged:
                        del entries[name]
        files = []
        for entry in list(entries.values())[:FILE_LIMIT]:
            content = None
            if not entry.special:
                try:
                    path = self.folder.path(entry.path)
                    content = await asyncio.to_thread(read_regular, path)
                    if content is None and entry.status == "deleted":
                        content = await self.head_file(entry.path)
                except Problem as error:
                    if error.code != "invalid_path":
                        raise
                    entry.special = True
            files.append(entry.view(self.folder, content))
        ref = await self.run("symbolic-ref", "--quiet", "HEAD", allowed=(0, 1))
        branch = ref.decode("utf-8", "replace").strip().removeprefix("refs/heads/") or None
        return dict(folder_id=self.folder.id, head_sha=self.head, branch=branch, files=files,
                    truncated=len(entries) > len(files) or any(f["truncated"] for f in files))

    async def comparison(self, target, commit):
        if target == "commit":
            if not commit or not re.fullmatch(r"[0-9a-fA-F]{7,64}", commit):
                raise Problem(422, "invalid_commit", "Expected a hexadecimal commit ID.")
            oid = await self.revision(commit)
            if not oid:
                raise Problem(422, "invalid_commit", "Unknown commit.")
            parent = await self.revision(oid + "^1")
            if not parent:
                return ["diff-tree", "-r", "--root", "--no-commit-id", oid]
            return ["diff", parent, oid]
        if commit is not None:
            raise Problem(422, "invalid_commit", "Only target=commit accepts a commit ID.")
        if target == "staged":
            return ["diff", "--cached"]
        if target == "head":
            if self.head:
                return ["diff", self.head]
            # Git's empty tree ID depends on the repository object format.
            empty = await self.run("hash-object", "-t", "tree", "--stdin")
            return ["diff", empty.decode().strip()]
        return ["diff"]

    async def diff_entries(self, command, target):
        status = await self.status_entries() if target != "commit" else {}
        data = await self.run(*command, "--raw", "-z", "--no-abbrev", "--", *self.scope)
        fields = iter(data.split(b"\0")[:-1])
        entries = {}
        for record in fields:
            before, after, src, dst, code = record.split()
            code = code.decode()
            name = self.relative(next(fields))
            old = None
            if code.startswith("R"):
                old, name = name, self.relative(next(fields))
            if self.folder.is_log(name):
                continue
            state = status.get(name)
            if state and state.status == "conflicted":
                entries[name] = state
                continue
            special = special_mode(before.removeprefix(b":"), after) or bool(state and state.special)
            blob = (src if after == b"000000" else dst).decode()
            entries[name] = Change(name, STATES[code[0]], old, bool(state and state.staged),
                                   bool(state and state.unstaged), blob if blob.strip("0") else None, special)
        if target in ("head", "unstaged"):
            entries.update((k, v) for k, v in status.items() if v.status == "untracked")
        return list(entries.values())

    async def snapshot(self, names):
        """Bind only these exact paths, including all index stages of a conflict."""
        index = {}
        batch = []
        size = 0
        for name in [*names, None]:
            if batch and (size > 12000 or name is None):
                listing = await self.run("ls-files", "-z", "--stage", "--", *batch)
                for row in listing.split(b"\0")[:-1]:
                    metadata, raw = row.split(b"\t", 1)
                    if special_mode(metadata.partition(b" ")[0]):
                        return None
                    index.setdefault(self.relative(raw), []).append(metadata.decode())
                batch, size = [], 0
            if name is not None:
                spec = self.literal(name)
                batch.append(spec)
                size += len(spec.encode()) + 3

        def fingerprints():
            values = []
            for name in names:
                try:
                    item = read_regular(self.folder.path(name))
                except Problem as error:
                    if error.code == "invalid_path":
                        return None
                    raise
                if item and item.truncated:
                    return None
                values.append([name, index.get(name), [item.mode, digest(item.data)] if item else None])
            return values

        values = await asyncio.to_thread(fingerprints)
        if await self.revision("HEAD") != self.head:
            raise changed()
        return digest(encoded([self.folder.id, self.head, values])) if values else None

    async def diff(self, target, commit, path, context):
        if path is not None:
            self.folder.path(path)
        command = await self.comparison(target, commit)
        command.extend([*DIFF_OPTIONS, "--find-renames", "--default-prefix"])
        entries = await self.diff_entries(command, target)
        if self.prefix:
            command.append("--relative=" + self.prefix.rstrip("/"))
        if path is not None:
            entries = [e for e in entries if path in (e.path, e.old_path)]
            if any(e.special for e in entries):
                raise invalid_path()
        truncated = len(entries) > FILE_LIMIT
        entries = entries[:FILE_LIMIT]
        names = sorted({p for e in entries for p in (e.path, e.old_path) if p})
        snapshot = dict(folder_id=self.folder.id, head_sha=self.head, files=names, digest=None)
        result = dict(folder_id=self.folder.id, head_sha=self.head, target=target,
                      files=[], review_snapshot=snapshot, truncated=truncated)
        # Reserve space for the final digest and JSON separators before adding
        # patches. JSON escaping can take more bytes than the Git stream.
        remaining = DIFF_LIMIT - len(encoded(result)) - 64
        if remaining < 0:
            raise Problem(413, "too_large", "Too many paths for a review.")
        complete = names and not truncated and not any(e.special for e in entries)
        initial = await self.snapshot(names) if complete else None
        for entry in entries:
            try:
                view = (entry.view(self.folder, None) if entry.special else
                        await self.patch(command, entry, context, min(PATCH_LIMIT, remaining)))
            except Problem as error:
                if path is not None or error.code != "invalid_path":
                    raise
                entry.special = True
                view = entry.view(self.folder, None)
            cost = len(encoded(view)) + 1
            if cost > remaining:
                result["truncated"] = True
                view.update(patch=None, truncated=True)
                cost = len(encoded(view)) + 1
                if cost > remaining:
                    break
            remaining -= cost
            result["files"].append(view)
            result["truncated"] |= view["truncated"]
        if names and not initial:
            result["truncated"] = True
        if initial and not result["truncated"]:
            if await self.snapshot(names) != initial:
                raise changed()
            snapshot["digest"] = initial
        return result

    async def patch(self, command, entry, context, limit):
        path = self.folder.path(entry.path)
        if entry.blob:
            content = await self.blob(entry.blob)
        else:
            content = await asyncio.to_thread(read_regular, path)
        view = entry.view(self.folder, content)
        if entry.status == "untracked":
            if not content:
                raise changed()
            if content.binary:
                return view
            raw = synthetic(entry.path, content.data[:limit])
            overflow = len(raw) > limit or len(content.data) > limit
            raw = raw[:limit]
        else:
            specs = [self.literal(p) for p in (entry.old_path, entry.path) if p]
            raw, overflow = await self.output(*command, "--patch", f"--unified={context}",
                                              "--", *specs, limit=limit)
            view["is_binary"] |= b"\nBinary files " in raw
        patch = Content(raw, overflow)
        view["is_binary"] |= patch.binary
        view["truncated"] |= overflow
        if not view["is_binary"]:
            view["patch"] = patch.text
        return view


@dataclass
class Change:
    path: str
    status: str
    old_path: str | None = None
    staged: bool = False
    unstaged: bool = False
    blob: str | None = None
    special: bool = False

    def view(self, folder, content):
        return dict(path=self.path, old_path=self.old_path, status=self.status,
                    staged=self.staged, unstaged=self.unstaged, owner_agent_ids=folder.owners(self.path),
                    is_binary=bool(content and content.binary), is_lfs=bool(content and content.lfs),
                    truncated=self.special or bool(content and content.truncated), patch=None)


def synthetic(path, data):
    header = f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
    if not data:
        return header.encode()
    count = data.count(b"\n") + int(not data.endswith(b"\n"))
    header += f"@@ -0,0 +1,{count} @@\n"
    body = b"+" + data.removesuffix(b"\n").replace(b"\n", b"\n+") + b"\n"
    if not data.endswith(b"\n"):
        body += b"\\ No newline at end of file\n"
    return header.encode() + body


async def verify_snapshot(config, snapshot):
    if not snapshot or not snapshot["digest"] or not snapshot["files"]:
        raise Problem(422, "invalid_snapshot", "A complete review snapshot is required.")
    folder = Folder(config, snapshot["folder_id"])
    names = snapshot["files"]
    if sorted(set(names)) != names or any(folder.is_log(name) for name in names):
        raise Problem(422, "invalid_snapshot", "Invalid review paths.")
    for name in names:
        folder.path(name)
    repo = await Repository.open(folder)
    if repo.head != snapshot["head_sha"]:
        raise changed()
    fresh = await repo.snapshot(names)
    if not fresh:
        raise Problem(422, "invalid_snapshot", "Truncated files cannot be approved.")
    if fresh != snapshot["digest"]:
        raise changed()


def install_vcs_routes(app, store):
    base = "/api/v1/projects/{project_id}/folders/{folder_id}"

    def folder(project_id, folder_id):
        return Folder(store.project(project_id)["config"], folder_id)

    @app.get(base + "/vcs/status", response_model=VcsStatus)
    async def status(project_id: str, folder_id: str):
        target = folder(project_id, folder_id)
        try:
            repo = await Repository.open(target)
        except Problem as error:
            # A broken checkout or an unavailable Git executable must still surface.
            if error.code != "git_error" or any(
                os.path.lexists(parent / ".git") for parent in (target.root, *target.root.parents)
            ):
                raise
            return dict(folder_id=folder_id, head_sha=None, branch=None, files=[], truncated=False)
        return await repo.status()

    @app.get(base + "/vcs/diff", response_model=VcsDiff)
    async def diff(project_id: str, folder_id: str, target: DiffTarget,
                   commit: str | None = None, path: str | None = None,
                   context: int = Query(3, ge=0, le=15)):
        repo = await Repository.open(folder(project_id, folder_id))
        return await repo.diff(target, commit, path, context)

    @app.get(base + "/vcs/commits", response_model=VcsCommits)
    async def commits(project_id: str, folder_id: str, limit: int = Query(20, ge=1, le=50)):
        repo = await Repository.open(folder(project_id, folder_id))
        return await repo.commits(limit)

    @app.get(base + "/files/content", response_model=FileContent)
    async def content(project_id: str, folder_id: str, path: str, rev: Literal["worktree", "HEAD"] = "worktree"):
        registered = folder(project_id, folder_id)
        file = registered.path(path)
        if rev == "worktree":
            item = await asyncio.to_thread(read_regular, file)
        else:
            repo = await Repository.open(registered)
            item = await repo.head_file(path)
        if item is None:
            raise Problem(404, "not_found", "File not found.")
        return dict(path=path, rev=rev, content=item.text,
                    is_binary=item.binary, is_lfs=item.lfs, truncated=item.truncated,
                    owner_agent_ids=registered.owners(path))
