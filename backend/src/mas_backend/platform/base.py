"""Boundaries between the synchronous supervisor and host I/O."""
import asyncio
import subprocess
from typing import Literal, Protocol

from ..common import Problem, stamp

LivenessState = Literal["live", "exited", "unknown"]


class ProcessInspector(Protocol):
    async def refresh(self, *, claude: bool) -> None: ...
    def state(self, harness: str, session_id: str, cwd: str | None = None) -> LivenessState: ...
    def reason(self, harness: str, session_id: str, cwd: str | None = None) -> str | None: ...


class TerminalHandle(Protocol):
    def poll(self) -> int | None: ...


class UncertainLaunch(Exception):
    """The writer may have started but no usable handle came back."""


class TerminalBackend:
    def __init__(self, store):
        self.store = store
        self.processes = {}

    async def refresh(self, key=None):
        """Backends with blocking probes refresh their cache here."""

    def spawn(self, args, env, cwd):
        raise NotImplementedError

    def liveness(self, key) -> LivenessState:
        if key not in self.processes:
            return "unknown"
        handle: TerminalHandle | None = self.processes[key]
        return "live" if handle is None or handle.poll() is None else "exited"

    def forget(self, key):
        self.processes.pop(key, None)

    def save(self, key, record, state):
        record["state"] = state
        self.store.put("resume_window", key, record)
        self.store.db.commit()

    async def open(self, project_id, agent_id, args, env, cwd):
        key = f"{project_id}:{agent_id}"
        if held := self.reason(project_id, agent_id):
            raise Problem(409, "agent_busy", held)
        record = dict(project_id=project_id, agent_id=agent_id, started_at=stamp())
        self.save(key, record, "opening")
        self.processes[key] = None
        try:
            handle, metadata, receipt = await asyncio.to_thread(self.spawn, args, env, cwd)
        except (UncertainLaunch, subprocess.TimeoutExpired, asyncio.CancelledError) as error:
            self.forget(key)
            self.save(key, record, "unknown")
            if isinstance(error, subprocess.TimeoutExpired):
                raise UncertainLaunch() from error
            raise
        except (OSError, ValueError) as error:
            self.forget(key)
            self.save(key, record, "closed")
            raise Problem(503, "terminal_unavailable", "Could not open the Owner terminal.") from error
        self.processes[key] = handle
        self.save(key, {**record, **metadata}, "open")
        return dict(opened=True, working_folder=str(cwd), **receipt)

    def reason(self, project_id, agent_id):
        key = f"{project_id}:{agent_id}"
        if key in self.processes:
            if self.liveness(key) != "exited":
                return "session open elsewhere (Owner terminal)"
            self.forget(key)
            self.save(key, dict(project_id=project_id, agent_id=agent_id), "closed")
        saved = self.store.get("resume_window", key)
        if saved and saved["state"] != "closed":
            return "Owner terminal liveness unknown after restart; reconciliation required"
        return None

    def reconcile_stopped(self, project_id, agent_id, now):
        key = f"{project_id}:{agent_id}"
        if self.liveness(key) == "live":
            raise Problem(409, "agent_busy", "Owner terminal is still open.")
        window = self.store.get("resume_window", key)
        if window:
            window.update(state="closed", confirmed_stopped_at=now)
            self.store.put("resume_window", key, window)
        self.forget(key)
