"""Preview-bound, generated-only writes. Never overwrite harness instructions."""
import difflib
import json
import os
from datetime import timedelta
from pathlib import Path

from .common import Problem, digest, stamp, token, utcnow
from .config import path_identity, resolve
from .roster import block_hash, project_roster, roster_block

BUNDLE = Path(__file__).with_name("_bundled") / "handoff"
SEEDS = ("PROTOCOL.md", "INDEX.template.md", "CONTRIBUTING.template.md", "handoff.py", "test_handoff.py")
MAX_FILE = 2 * 1024 * 1024
PREAMBLE = "# MAS role prompt v1\n\nRead the project's .handoff/PROTOCOL.md and ROSTER.md before work.\nRespect ownership; record decisions in the assigned thread.\n\n## Role\n\n"


def legacy_warnings(root, state=".handoff"):
    found = [path.relative_to(root).as_posix() for base in (root, root / state)
             for path in (base / "CHATLOG.md", base / "chat_logs") if path.exists()]
    if found:
        return [f"Legacy handoff storage found ({', '.join(found)}). Review and migrate before applying."]
    return []


def log_targets(config, log):
    def ref(name):
        return dict(folder_id=log["folder_id"], path=f"{log['relative_path']}/{name}")

    for name in SEEDS:
        data = (BUNDLE / name).read_bytes().replace(b"\r\n", b"\n")
        if name.endswith(".template.md"):
            project = " ".join(config["project"]["name"].splitlines())
            data = data.replace(b"<PROJECT>", project.encode())
        yield ref(name.replace(".template.md", ".md")), data, "seed"
    yield ref("threads/.gitkeep"), b"", "seed"
    yield ref("ROSTER.md"), roster_block(config, log).encode(), "roster"


def read_file(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE + 1)
    except FileNotFoundError:
        return None
    if len(data) > MAX_FILE:
        raise Problem(413, "file_too_large", "Generated input exceeds the bounded read size.")
    return data


def hash_file(path):
    data = read_file(path)
    return digest(data) if data is not None else None


def atomic_write(path, data, create=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".mas-" + token() + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            # Hard-link creation is atomic and fails if a concurrent writer won.
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Scaffold:
    def __init__(self, store):
        self.store = store

    def preview(self, record, adopt_roster=False):
        config = record["config"]
        project_id = config["project"]["id"]
        root_folder = next(f["id"] for f in config["folders"]
                           if Path(f["path"]) == Path(config["project"]["root"]))
        intent = {"folder_id": root_folder, "path": ".agents/mas/project.json"}
        targets = [(intent, (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode(), "intent")]
        for agent in config["agents"]:
            explicit = agent.get("prompt_file")
            ref = explicit or {"folder_id": agent["cwd_folder_id"], "path": f".agents/mas/prompts/{agent['id']}.md"}
            targets.append((ref, (PREAMBLE + agent["role"] + "\n").encode(), "explicit" if explicit else "prompt"))
        seen = set()
        changes, inputs, warnings = [], [], [
            "Apply preserves harness instructions and existing handoff seeds. Review roster changes before applying.",
            "Apply does not authorize dispatch.",
        ]
        for log in config["logs"]:
            base = resolve(config, dict(folder_id=log["folder_id"], path=log["relative_path"]))
            warnings.extend(legacy_warnings(base.parent, log["relative_path"]))
            targets.extend(log_targets(config, log))
        manifest = self.store.get("manifest", project_id) or {}
        for ref, desired, kind in targets:
            path = resolve(config, ref)
            identity = path_identity(path)
            if identity in seen:
                raise Problem(422, "generator_conflict", "Two scaffold targets resolve to the same file.")
            seen.add(identity)
            # Existing seeds belong to the log. Never copy them into the
            # receipt or check them on apply, even if sync rewrites the index.
            if kind == "seed" and path.is_file():
                try:
                    existing = hash_file(path)
                except (OSError, Problem):
                    existing = None
                    warnings.append(f"Preserving existing seed without a readable hash: {ref['path']}")
                changes.append(dict(path=ref, action="unchanged", before_sha256=existing,
                                    after_sha256=existing, diff="", conflict_reason=None))
                continue
            conflict = None
            try:
                if path.exists() and not path.is_file():
                    raise OSError("Expected a regular file.")
                before = read_file(path)
                before_text = before.decode("utf-8") if before is not None else ""
            except (OSError, UnicodeError) as error:
                before = None
                before_text = ""
                conflict = f"Cannot read target as UTF-8 text: {type(error).__name__}"
            before_hash = digest(before) if before is not None else None
            after = desired
            action = "create" if before is None else "update"
            if kind == "roster" and not conflict:
                block = desired.decode()
                if before is None:
                    after = ("# ROSTER\n\n" + block + "\n").encode()
                else:
                    proposed, conflict = project_roster(before_text, block, manifest.get(identity), adopt_roster)
                    after = proposed.encode()
                    if after == before:
                        action = "unchanged"
            elif kind == "explicit":
                after = before
                action = "unchanged"
                if before is None:
                    conflict = "Explicit prompt_file must already exist and be readable."
            elif kind == "prompt" and before is not None:
                after, action = before, "unchanged"
                if before != desired:
                    warnings.append(f"Existing prompt preserved despite role/preamble drift: {ref['path']}")
            elif before == desired:
                action = "unchanged"
            elif before is not None and manifest.get(identity) != before_hash:
                conflict = "Existing file is unmanaged or has changed since the last MAS apply."
            if conflict:
                action, after = "conflict", before
            diff = "" if after == before else "".join(difflib.unified_diff(
                before_text.splitlines(keepends=True), (after or b"").decode().splitlines(keepends=True),
                fromfile=ref["path"], tofile=ref["path"]))
            if len(diff) > 262144:
                raise Problem(413, "diff_too_large", "Preview diff exceeds the contract limit; nothing was truncated.")
            changes.append(dict(path=ref, action=action, before_sha256=before_hash,
                                after_sha256=digest(after) if after is not None else None,
                                diff=diff, conflict_reason=conflict))
            inputs.append(dict(ref=ref, identity=identity, before=before_hash,
                               after=changes[-1]["after_sha256"],
                               text=after.decode() if action in ("create", "update") else None,
                               kind=kind, action=action,
                               block_hash=block_hash(desired.decode()) if kind == "roster" else None))
        preview = dict(preview_id=token(), project_id=project_id, revision=record["revision"],
                       expires_at=stamp(utcnow() + timedelta(minutes=15)),
                       can_apply=all(c["action"] != "conflict" for c in changes), changes=changes, warnings=warnings)
        self.store.put("preview", preview["preview_id"], dict(public=preview, inputs=inputs))
        return preview

    def apply(self, record, preview_id):
        saved = self.store.get("preview", preview_id)
        if not saved or saved["public"]["project_id"] != record["config"]["project"]["id"]:
            raise Problem(404, "not_found", "Unknown preview for this project.")
        preview = saved["public"]
        journal = self.store.get("journal", preview_id)
        if preview["revision"] != record["revision"]:
            raise Problem(409, "revision_conflict", "Preview belongs to a different configuration revision.")
        if not journal and preview["expires_at"] <= stamp():
            raise Problem(409, "preview_expired", "Preview expired; generate a fresh preview.")
        if not preview["can_apply"]:
            raise Problem(409, "apply_conflict", "Preview contains file conflicts.")
        if journal and journal["state"] == "complete":
            return record
        # Check EVERY input before writing the first file. Re-resolve paths now.
        for index, item in enumerate(saved["inputs"]):
            path = resolve(record["config"], item["ref"])
            if item.get("kind") == "seed" and journal and index in journal["completed"]:
                continue
            actual = hash_file(path)
            allowed = {item["before"]}
            if journal and item["action"] in ("create", "update"):
                allowed.add(item["after"])
            if actual not in allowed:
                record["scaffold_state"] = "conflict"
                self.store.save_project(record)
                self.store.db.commit()
                raise Problem(409, "file_conflict", "A preview input changed; generate a fresh preview.")
        journal = journal or dict(project_id=preview["project_id"], state="pending", completed=[])
        self.store.put("journal", preview_id, journal)
        self.store.db.commit()
        try:
            manifest = self.store.get("manifest", preview["project_id"]) or {}
            for index, item in enumerate(saved["inputs"]):
                if item.get("kind") == "roster":
                    manifest[item["identity"]] = item["block_hash"]
                if item["action"] not in ("create", "update"):
                    continue
                if item.get("kind") == "seed" and index in journal["completed"]:
                    continue
                path = resolve(record["config"], item["ref"])
                actual = hash_file(path)
                if actual != item["after"]:
                    if actual != item["before"]:
                        raise Problem(409, "file_conflict", "Concurrent external file edit detected during apply.")
                    previous = read_file(path)
                    if previous is not None:
                        backup = self.store.directory / "backups" / preview_id / str(index)
                        if not backup.exists():
                            atomic_write(backup, previous, create=True)
                    # Direct external writers have a check/replace race; the journal
                    # never claims filesystem-wide locking over other processes.
                    atomic_write(path, item["text"].encode(), create=item["before"] is None)
                if item.get("kind") not in ("seed", "roster"):
                    manifest[item["identity"]] = item["after"]
                if index not in journal["completed"]:
                    journal["completed"].append(index)
                self.store.put("journal", preview_id, journal)
                self.store.db.commit()
            record.update(applied_revision=record["revision"], scaffold_state="applied")
            journal["state"] = "complete"
            self.store.put("manifest", preview["project_id"], manifest)
            self.store.put("journal", preview_id, journal)
            self.store.save_project(record)
            return record
        except (OSError, Problem) as error:
            record["scaffold_state"] = "apply_failed"
            journal["state"] = "failed"
            self.store.put("journal", preview_id, journal)
            self.store.save_project(record)
            self.store.db.commit()
            if isinstance(error, Problem):
                raise
            location = str(error.filename or path)
            os_code = "winerror_" + str(error.winerror) if getattr(error, "winerror", None) is not None else "errno_" + str(error.errno)
            raise Problem(503, "apply_failed", "Partial apply recorded; reconcile the same preview with a new request key.",
                          details=[dict(location=location[:500], code=os_code, message=str(error)[:2000])])
