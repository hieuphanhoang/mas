"""Portable intent validation and local, canonical path resolution."""
import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path, PurePosixPath
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jsonschema import Draft202012Validator

from .common import Problem

_REMOTE_POSIX_FS = frozenset({
    "nfs", "nfs4", "cifs", "smb", "smb3", "smbfs", "sshfs", "fuse.sshfs",
    "afpfs", "webdav", "davfs", "fuse.davfs", "9p", "ncpfs", "glusterfs", "ceph",
})


def overlap(a, b):
    return a == b or a in b.parents or b in a.parents


@lru_cache(maxsize=64)
def _volume_case_insensitive(anchor_or_dir: str) -> bool:
    if os.name == "nt":
        return True
    if sys.platform != "darwin":
        return False
    # macOS APFS/HFS+ can be case-insensitive or case-sensitive per volume.
    probe = Path(anchor_or_dir)
    for candidate in (probe, *probe.parents):
        if not candidate.exists():
            continue
        name = candidate.name
        swapped = name.swapcase()
        if name and swapped != name:
            alt = candidate.with_name(swapped)
            try:
                return alt.exists() and os.path.samefile(candidate, alt)
            except OSError:
                return False
    return False


def _case_insensitive(path: Path) -> bool:
    if os.name == "nt":
        return True
    if sys.platform != "darwin":
        return False
    # Cache an existing directory, never a future path which may later
    # appear on a different mount.
    for directory in (path, *path.parents):
        if directory.is_dir():
            return _volume_case_insensitive(str(directory))
    return False


def path_identity(path: Path) -> str:
    """Canonical identity string for a resolved path.

    Byte-identical to str(path).casefold() on Windows to preserve existing
    manifest keys; respects volume case-sensitivity on POSIX.
    """
    text = str(path)
    return text.casefold() if _case_insensitive(path) else text


def root_identity(raw: str) -> str:
    """Canonical registry key for a project root string."""
    trimmed = raw.rstrip("/") or "/"
    return trimmed.casefold() if _case_insensitive(Path(trimmed)) else trimmed


_MNT_LOCAL = 0x00001000


class _DarwinStatFS(ctypes.Structure):
    # Darwin sys/mount.h, __DARWIN_STRUCT_STATFS64.
    _fields_ = [
        ("f_bsize", ctypes.c_uint32), ("f_iosize", ctypes.c_int32),
        ("f_blocks", ctypes.c_uint64), ("f_bfree", ctypes.c_uint64),
        ("f_bavail", ctypes.c_uint64), ("f_files", ctypes.c_uint64),
        ("f_ffree", ctypes.c_uint64), ("f_fsid", ctypes.c_int32 * 2),
        ("f_owner", ctypes.c_uint32), ("f_type", ctypes.c_uint32),
        ("f_flags", ctypes.c_uint32), ("f_fssubtype", ctypes.c_uint32),
        ("f_fstypename", ctypes.c_char * 16), ("f_mntonname", ctypes.c_char * 1024),
        ("f_mntfromname", ctypes.c_char * 1024), ("f_flags_ext", ctypes.c_uint32),
        ("f_reserved", ctypes.c_uint32 * 7),
    ]


def _darwin_statfs(path):
    libc = ctypes.CDLL(None, use_errno=True)
    # Intel Macs have a separate symbol for 64-bit inode numbers.
    statfs = getattr(libc, "statfs$INODE64", libc.statfs)
    statfs.argtypes = (ctypes.c_char_p, ctypes.POINTER(_DarwinStatFS))
    statfs.restype = ctypes.c_int
    info = _DarwinStatFS()
    if statfs(os.fsencode(path), ctypes.byref(info)) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), path)
    return info


def _is_remote_posix_mount(resolved: Path) -> bool:
    if os.name == "nt":
        return False
    if sys.platform == "darwin":
        try:
            info = _darwin_statfs(resolved)
        except (AttributeError, OSError) as exc:
            raise Problem(422, "invalid_path", "Cannot verify that the filesystem is local.") from exc
        fs = info.f_fstypename.decode("ascii", "replace").lower()
        return not (info.f_flags & _MNT_LOCAL) or fs in _REMOTE_POSIX_FS
    mountinfo = Path("/proc/self/mountinfo")
    if mountinfo.is_file():
        best_mount = ""
        best_fs = ""
        target = str(resolved)
        try:
            for line in mountinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split(" - ", 1)
                if len(parts) != 2:
                    continue
                left = parts[0].split()
                right = parts[1].split()
                if len(left) < 5 or not right:
                    continue
                mount_point = left[4].replace(r"\040", " ")
                if target == mount_point or target.startswith(mount_point.rstrip("/") + "/"):
                    if len(mount_point) > len(best_mount):
                        best_mount = mount_point
                        best_fs = right[0].lower()
        except OSError:
            return False
        return best_fs in _REMOTE_POSIX_FS
    return False


def local_directory(raw):
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise Problem(422, "invalid_path", "Folders must be canonical absolute local directories.")
    norm_raw = raw.replace("\\", "/")
    if norm_raw.startswith("//"):
        raise Problem(422, "invalid_path", "UNC or double-slash network paths cannot be registered.")
    if os.name == "nt":
        if len(norm_raw) < 3 or not norm_raw[0].isalpha() or norm_raw[1:3] != ":/":
            raise Problem(422, "invalid_path", "Windows host requires a local drive path (e.g. D:/project).")
    else:
        if not norm_raw.startswith("/"):
            raise Problem(422, "invalid_path", "POSIX host requires an absolute /path.")
    path = Path(raw)
    if not path.is_absolute() or any(p in (".", "..") for p in norm_raw.split("/")[1:]):
        raise Problem(422, "invalid_path", "Folders must be canonical absolute local directories.")
    if os.name == "nt":
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))
        if drive_type not in (2, 3, 6):
            raise Problem(422, "invalid_path", "Network or unavailable drives cannot be registered.")
    if not path.is_dir() or path.resolve() != path.absolute():
        raise Problem(422, "invalid_path", "Folder is missing or resolves through a reparse point.")
    resolved = path.resolve()
    if _is_remote_posix_mount(resolved):
        raise Problem(422, "invalid_path", "Network or remote filesystem mounts cannot be registered.")
    return resolved


def resolve(config, ref):
    folder = next((f for f in config["folders"] if f["id"] == ref["folder_id"]), None)
    if folder is None:
        raise Problem(422, "invalid_reference", "Unknown folder reference.")
    root = local_directory(folder["path"])
    raw = ref["path"]
    rel = PurePosixPath(raw)
    if rel.is_absolute() or ".." in rel.parts or "\\" in raw or ":" in raw or "\x00" in raw:
        raise Problem(422, "invalid_path", "Path must stay inside its registered folder.")
    path = root.joinpath(*rel.parts)
    actual = path.resolve()
    if not actual.is_relative_to(root) or actual != path.absolute():
        raise Problem(422, "invalid_path", "Symlink/reparse paths are not supported.")
    # Windows aliases and streams must not bypass path identity checks.
    if os.name == "nt" and any(p.endswith((" ", ".")) or Path(p).is_reserved() for p in rel.parts):
        raise Problem(422, "invalid_path", "Windows reserved or ambiguous path.")
    return actual


class ConfigValidator:
    def __init__(self, contract_dir):
        self.schema = json.loads((contract_dir / "project.schema.json").read_text(encoding="utf-8"))
        self.validator = Draft202012Validator(self.schema)

    def validate(self, config):
        errors = sorted(self.validator.iter_errors(config), key=lambda e: str(list(e.path)))
        if errors:
            raise Problem(422, "validation_error", "Project configuration is invalid.", [
                dict(location="/" + "/".join(map(str, e.path)), code=str(e.validator), message=e.message[:2000])
                for e in errors[:100]])
        collections = {}
        for name in ("folders", "logs", "levels", "agents", "rituals"):
            entries = config[name]
            collections[name] = {e["id"]: e for e in entries}
            if len(collections[name]) != len(entries):
                raise Problem(422, "duplicate_id", f"Duplicate IDs in {name}.")
        agents, logs = collections["agents"], collections["logs"]
        if len({a["name"].casefold() for a in agents.values()}) != len(agents):
            raise Problem(422, "duplicate_name", "Agent names must be unique.")
        try:
            ZoneInfo(config["project"]["timezone"])
            for ritual in config["rituals"]:
                ZoneInfo(ritual["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise Problem(422, "invalid_timezone", "Use an IANA timezone.")
        root = local_directory(config["project"]["root"])
        folders = [local_directory(f["path"]) for f in config["folders"]]
        if root not in folders:
            raise Problem(422, "invalid_reference", "Register the project root as a folder.")
        if len(set(folders)) != len(folders):
            raise Problem(422, "duplicate_folder", "Folder aliases must not duplicate a directory.")

        def require(name, value):
            if value not in collections[name]:
                raise Problem(422, "invalid_reference", f"Unknown {name} reference: {value}")

        protected = [resolve(config, r) for r in config["guard_policy"]["protected_paths"]]
        owned = []
        log_paths = []
        for log in logs.values():
            log_paths.append(resolve(config, {"folder_id": log["folder_id"], "path": log["relative_path"]}))
            for member in log["members"]:
                require("agents", member)
                if agents[member]["log_duty"] != "member" or log["id"] not in agents[member]["log_ids"]:
                    raise Problem(422, "invalid_membership", "Log and agent membership must agree.")
        for agent in agents.values():
            require("levels", agent["level_id"])
            require("folders", agent["cwd_folder_id"])
            for log_id in agent["log_ids"]:
                require("logs", log_id)
                if agent["id"] not in logs[log_id]["members"]:
                    raise Problem(422, "invalid_membership", "Log and agent membership must agree.")
            if agent["log_duty"] == "helper":
                sponsor = agent["sponsor_agent_id"]
                require("agents", sponsor)
                if sponsor == agent["id"] or agents[sponsor]["log_duty"] != "member" or agent["log_ids"]:
                    raise Problem(422, "invalid_sponsor", "Helpers need a distinct member sponsor and no log membership.")
            for ref in agent["reads"]:
                resolve(config, ref)
            if "prompt_file" in agent:
                resolve(config, agent["prompt_file"])
            for ref in agent["owns"]:
                path = resolve(config, ref)
                if any(overlap(path, p) for p in protected + log_paths):
                    raise Problem(422, "ownership_conflict", "Ownership intersects protected paths or a shared log.")
                if any(other != agent["id"] and overlap(path, p) for other, p in owned):
                    raise Problem(422, "ownership_conflict", "Agent ownership paths overlap.")
                owned.append((agent["id"], path))
        for ritual in config["rituals"]:
            require("agents", ritual["target_agent_id"])
            resolve(config, ritual["prompt_file"])
        for edge in config["call_policy"]["allowed_edges"]:
            require("agents", edge["from_agent_id"])
            require("agents", edge["to_agent_id"])
            if edge["from_agent_id"] == edge["to_agent_id"]:
                raise Problem(422, "invalid_edge", "Self-call edges are forbidden.")
        return config
