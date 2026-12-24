"""Take short-lived snapshots off-loop. Never retain process command lines."""
import asyncio
from dataclasses import dataclass
import json
import os
import subprocess
import time

import psutil

from ..adapters import clean_environment, executable
from .base import LivenessState

HARNESSES = {"claude", "codex", "opencode"}
NODE = {"node", "nodejs"}
SCRIPTS = {
    "/@openai/codex/bin/codex.js": "codex",
    "/@anthropic-ai/claude-code/cli.js": "claude",
    "/opencode-ai/bin/opencode": "opencode",
    "/opencode-ai/bin/opencode.js": "opencode",
}
UNAVAILABLE = "session liveness unavailable"
LIVE = "session open elsewhere"
MAX_AGE = 4.0


def binary(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


def command(name, argv):
    """Classify the executable or Node's script position, never prompt text."""
    if name in HARNESSES:
        return name, argv[1:]
    if name in NODE and len(argv) >= 2:
        i = 1
        while i < len(argv) and argv[i].startswith("-"):
            option = argv[i]
            if option.partition("=")[0] in ("-", "-e", "--eval", "-p", "--print"):
                return None, ()
            i += 1
            if option == "--":
                break
            if option in ("-r", "--require", "--import", "--loader", "--experimental-loader",
                          "--conditions", "-C", "--env-file"):
                i += 1
        if i >= len(argv):
            return None, ()
        script = "/" + argv[i].replace("\\", "/").lstrip("/")
        entry = script.rsplit("/", 1)[-1]
        if entry in HARNESSES:
            return entry, argv[i + 1:]
        for suffix, harness in SCRIPTS.items():
            if script.endswith(suffix):
                return harness, argv[i + 1:]
    return None, ()


def session_ids(args):
    for i, arg in enumerate(args):
        if arg == "--":
            break
        if arg in ("--resume", "--session-id", "resume", "--session") and i + 1 < len(args):
            value = args[i + 1]
            if value and not value.startswith("-"):
                yield value
        elif arg.startswith("--resume=") and arg[9:]:
            yield arg[9:]


def directory(path):
    return os.path.normcase(os.path.normpath(path))


@dataclass(frozen=True)
class Scan:
    sessions: frozenset[tuple[str, str]]
    ambiguous: frozenset[tuple[str, str]]
    unavailable: frozenset[str]


def scan_processes():
    sessions, ambiguous, unavailable = set(), set(), set()
    try:
        for proc in psutil.process_iter():
            name = None
            try:
                name = binary(proc.name())
                if name not in HARNESSES and name not in NODE:
                    continue
                argv = proc.cmdline()
                if not argv:
                    raise psutil.AccessDenied()
                harness, args = command(name, argv)
                if not harness:
                    continue
                name = harness
                ids = set(session_ids(args))
                if ids:
                    sessions.update((harness, sid) for sid in ids)
                elif harness != "claude":
                    ambiguous.add((harness, directory(proc.cwd())))
            except (psutil.ZombieProcess, psutil.NoSuchProcess):
                continue  # Gone before inspection, no longer a writer.
            except (psutil.AccessDenied, OSError):
                # An unreadable Node command might wrap any supported CLI.
                unavailable.update({name} if name in HARNESSES else HARNESSES)
    except (OSError, psutil.Error, ValueError, TypeError, RuntimeError):
        return None
    return Scan(frozenset(sessions), frozenset(ambiguous), frozenset(unavailable))


def claude_agents():
    try:
        cli = executable("claude")
        if not cli:
            return None
        result = subprocess.run(
            [cli, "agents", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=3, env=clean_environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return None
        rows = json.loads(result.stdout)
        if not isinstance(rows, list):
            return None
        active = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("sessionId"), str) or not row["sessionId"]:
                return None
            if row.get("status") not in ("completed", "stopped", "exited", "failed"):
                active.add(row["sessionId"])
        return frozenset(active)
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
        return None


class ExternalSessions:
    def __init__(self):
        self._lock = asyncio.Lock()
        self.observed = float("-inf")
        self.scan = None
        self.claude_ids = None

    async def refresh(self, *, claude=True):
        async with self._lock:
            # Timestamp at the start so a slow probe cannot revive stale evidence.
            started = time.monotonic()
            if claude:
                scan, ids = await asyncio.gather(
                    asyncio.to_thread(scan_processes), asyncio.to_thread(claude_agents)
                )
            else:
                scan, ids = await asyncio.to_thread(scan_processes), None
            self.observed, self.scan, self.claude_ids = started, scan, ids

    def state(self, harness, session_id, cwd=None) -> LivenessState:
        if time.monotonic() - self.observed >= MAX_AGE:
            return "unknown"
        if harness == "claude" and self.claude_ids and session_id in self.claude_ids:
            return "live"
        if self.scan is None:
            return "unknown"
        if (harness, session_id) in self.scan.sessions:
            return "live"
        if harness in self.scan.unavailable or (harness == "claude" and self.claude_ids is None):
            return "unknown"
        if cwd is not None and (harness, directory(cwd)) in self.scan.ambiguous:
            return "unknown"
        return "exited"

    def reason(self, harness, session_id, cwd=None):
        if not session_id:
            return None
        return {"live": LIVE, "unknown": UNAVAILABLE, "exited": None}[self.state(harness, session_id, cwd)]
