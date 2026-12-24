"""Private tmux servers. Only tmux's pane metadata reaches MAS."""
import asyncio
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from .base import LivenessState, TerminalBackend, UncertainLaunch

FORMAT = "#{session_id} #{pane_id} #{pane_pid} #{pane_dead}"
ROW = re.compile(r"(\$\d+) (%\d+) (\d+) ([01])")


@dataclass(frozen=True)
class Pane:
    socket: str
    session_id: str
    pane_id: str
    pane_pid: int


def tmux(socket, *args, **options):
    return subprocess.run(
        ["tmux", "-S", socket, "-f", "/dev/null", *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=3, text=True, encoding="utf-8", errors="replace", **options,
    )


def cleanup(socket):
    # Only remove our empty private directory once the server has gone.
    path = Path(socket)
    try:
        if path.is_socket():
            path.unlink()
        path.parent.rmdir()
    except OSError:
        pass


def probe(pane):
    try:
        result = tmux(pane.socket, "list-panes", "-a", "-F", FORMAT,
                      env={"LC_ALL": "C", "PATH": os.environ.get("PATH", os.defpath)})
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if result.returncode:
        if ("no server running on " in result.stderr or
                "error connecting to " in result.stderr and "No such file or directory" in result.stderr):
            cleanup(pane.socket)
            return "exited"
        return "unknown"
    for line in result.stdout.splitlines():
        row = ROW.fullmatch(line)
        if not row:
            return "unknown"
        session, ident, pid, dead = row.groups()
        if (session, ident, int(pid)) == (pane.session_id, pane.pane_id, pane.pane_pid):
            return "live" if dead == "0" else "exited"
    return "exited" if result.stdout.strip() else "unknown"


class Posix(TerminalBackend):
    def __init__(self, store):
        super().__init__(store)
        self.states: dict[Pane, LivenessState] = {}
        self.restarted = {}

    def spawn(self, args, env, cwd):
        # mkdtemp is 0700. A short base also fits macOS sockaddr_un.
        directory = tempfile.mkdtemp(prefix="mas-", dir="/tmp")
        socket = str(Path(directory) / "s")
        command = shlex.join(args)
        try:
            result = tmux(socket, "new-session", "-d", "-P", "-F", FORMAT, "-s", "mas",
                          "/bin/sh", "-c", "exec " + command, cwd=cwd, env=env)
        except OSError:
            cleanup(socket)
            raise
        if result.returncode:
            cleanup(socket)
            raise OSError("tmux new-session failed")
        row = ROW.fullmatch(result.stdout.strip())
        if not row:
            raise UncertainLaunch()
        session, ident, pid, _ = row.groups()
        pane = Pane(socket, session, ident, int(pid))
        attach = shlex.join(["tmux", "-S", socket, "attach", "-t", session])
        return pane, {"pane": asdict(pane)}, dict(command=command, terminal_kind="tmux_session",
                                                 attach_command=attach)

    async def refresh(self, key=None):
        # Probe restarted panes only on explicit requests, never adopt them.
        if key is not None and key not in self.processes:
            saved = self.store.get("resume_window", key)
            if saved and saved["state"] != "closed" and saved.get("pane"):
                self.restarted[key] = await asyncio.to_thread(probe, Pane(**saved["pane"]))
            return
        for k, pane in list(self.processes.items()):
            if pane is not None and (key is None or key == k):
                state = await asyncio.to_thread(probe, pane)
                if self.processes.get(k) is pane:
                    self.states[pane] = state

    def liveness(self, key):
        if key not in self.processes:
            return self.restarted.get(key, "unknown")
        pane = self.processes[key]
        return "live" if pane is None else self.states.get(pane, "unknown")

    def forget(self, key):
        self.states.pop(self.processes.get(key), None)
        self.restarted.pop(key, None)
        super().forget(key)
