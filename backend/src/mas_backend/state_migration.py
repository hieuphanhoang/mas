"""Offline move of one state directory, leaving exactly one usable registry."""
from collections import Counter
import json
import os
import shutil
import sqlite3

from .common import stamp, token
from .config import path_identity
from .instance import state_lock
from .scaffold import atomic_write

REGISTRY = "registry.sqlite3"
MARKER = "migrated.json"
PENDING = ".import-pending"
# `uncertain` is a run interrupted by a crash: its process may still be alive.
# `awaiting_manual` never has a process and moves safely.
ACTIVE = {"queued", "dispatching", "running", "cancelling", "uncertain"}


def check_state_directory(directory):
    pending = directory / PENDING
    if pending.exists():
        raise ValueError(f"Incomplete state-import at {pending}. Stop MAS and back up both directories. "
                         f"Verify the target {REGISTRY} and backups before removing {PENDING}. "
                         f"If the registry is missing, set the target aside, restore the source "
                         f"by removing its {MARKER} if present, then retry state-import.")
    marker = directory / MARKER
    if not marker.exists():
        return
    try:
        target = json.loads(marker.read_text(encoding="utf-8"))["migrated_to"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(f"{directory} was already migrated, but {marker} is unreadable.") from None
    raise ValueError(f"{directory} was already migrated to {target}. Use --state-dir \"{target}\" instead.")


def check_directories(source, target):
    if source == target or (source.exists() and target.exists() and os.path.samefile(source, target)):
        raise ValueError("Source and target state directories are the same.")
    if source in target.parents or target in source.parents:
        raise ValueError("Source and target state directories must not contain each other.")
    if not (source / REGISTRY).is_file():
        raise ValueError(f"No {REGISTRY} in source state directory: {source}")
    check_state_directory(source)
    check_state_directory(target)
    # A leftover -wal would be replayed into the imported registry.
    for name in (REGISTRY, REGISTRY + "-wal", REGISTRY + "-shm", "backups"):
        if (target / name).exists():
            raise ValueError(f"Target state directory already contains {name}: {target}")


def quiesce(registry):
    """Refuse live work, then fold the WAL into the main database file."""
    db = sqlite3.connect(registry)
    try:
        def states(kind):
            rows = db.execute("SELECT data FROM documents WHERE kind=?", (kind,))
            return Counter(json.loads(row[0])["state"] for row in rows)

        active = {state: n for state, n in states("delivery").items() if state in ACTIVE}
        if active:
            summary = ", ".join(f"{n} {state}" for state, n in sorted(active.items()))
            raise ValueError(f"Source has active deliveries ({summary}). Start MAS there, finish, cancel or "
                             "reconcile them, stop it, then retry.")
        windows = sum(n for state, n in states("resume_window").items() if state != "closed")
        if windows:
            raise ValueError(f"Source has {windows} open or unreconciled Owner terminal(s). Start MAS there, "
                             "close or reconcile them, stop it, then retry.")
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise ValueError("Source registry is in use by another process; WAL checkpoint did not complete.")
    except sqlite3.Error as error:
        raise ValueError(f"Cannot read source registry {registry}: {error}") from error
    finally:
        db.close()


def copy_registry(source, staged):
    shutil.copyfile(source, staged)
    with staged.open("rb+") as stream:
        os.fsync(stream.fileno())
    try:
        db = sqlite3.connect(staged.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            result = db.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error as error:
        result = str(error)
    if result != "ok":
        raise ValueError(f"Copied registry failed its integrity check: {result}")


def import_state(source, target):
    source, target = source.resolve(), target.resolve()
    check_directories(source, target)
    first, second = sorted((source, target), key=path_identity)
    with state_lock(first), state_lock(second):
        check_directories(source, target)
        quiesce(source / REGISTRY)
        stage = target / (".import-" + token())
        stage.mkdir()
        try:
            copy_registry(source / REGISTRY, stage / REGISTRY)
            if (source / "backups").is_dir():
                shutil.copytree(source / "backups", stage / "backups", symlinks=True)
            record = dict(migrated_to=str(target), migrated_at=stamp())
            publish(stage, source / MARKER, target, record)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    return dict(record, migrated_from=str(source))


def publish(stage, marker, target, record):
    """Retire the source before the target goes live: a crash in between leaves
    no usable registry rather than two. Any error restores the source."""
    pending = target / PENDING
    atomic_write(pending, (json.dumps({"source": str(marker.parent)}) + "\n").encode())
    try:
        atomic_write(marker, (json.dumps(record, indent=2) + "\n").encode())
        if (stage / "backups").exists():
            os.rename(stage / "backups", target / "backups")
        os.rename(stage / REGISTRY, target / REGISTRY)
        pending.unlink()
    except BaseException:
        # If interrupted just after unlink, publication already committed.
        # Otherwise undo the moves before making the source usable again.
        if pending.exists():
            if (target / REGISTRY).exists():
                os.rename(target / REGISTRY, stage / REGISTRY)
            if (target / "backups").exists():
                os.rename(target / "backups", stage / "backups")
            marker.unlink(missing_ok=True)
            pending.unlink()
        raise
