"""Host lifecycle and contract tests. No live model or provider calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import psutil
import pytest

from conftest import mutate
from mas_backend import capabilities, resume_window
from mas_backend.adapters import Adapter, clean_environment
from mas_backend.common import Problem
from mas_backend.generated import ResumeWindowReceipt
from mas_backend.platform import inspector, terminal_posix
from mas_backend.platform.base import TerminalBackend
from mas_backend.platform.inspector import ExternalSessions
from mas_backend.platform.terminal_posix import Posix
from mas_backend.platform.terminal_windows import Windows
from mas_backend.runtime import Runtime
from test_adapters import real_runtime
from test_api import contract_response
from test_phase2_vcs import get, git, repo
from test_resume_window import ready, SESSION
from test_runtime import A, P, REF, poll


def process(*argv, cwd="/work"):
    return SimpleNamespace(name=lambda: argv[0], cmdline=lambda: list(argv), cwd=lambda: cwd)


def inventory(monkeypatch, *processes, code=0, output="[]"):
    main = threading.get_ident()

    def scan():
        assert threading.get_ident() != main
        return iter(processes)

    def run(argv, **kwargs):
        assert threading.get_ident() != main
        assert argv == ["claude", "agents", "--json"]
        return subprocess.CompletedProcess(argv, code, output)

    monkeypatch.setattr(psutil, "process_iter", scan)
    monkeypatch.setattr(inspector, "executable", lambda _: "claude")
    monkeypatch.setattr(inspector.subprocess, "run", run)
    sessions = ExternalSessions()
    assert sessions.state("codex", SESSION) == "unknown"
    asyncio.run(sessions.refresh())
    return sessions


@pytest.mark.parametrize(("harness", "argv"), [
    ("codex", ["node", "/opt/homebrew/bin/codex", "resume", SESSION]),
    ("codex", ["node", "--no-warnings", "/path/to/codex", "resume", SESSION]),
    ("codex", ["node", "--require", "preload.js", "--", "/bin/codex", "resume", SESSION]),
    ("codex", ["nodejs", "/lib/@openai/codex/bin/codex.js", "exec", "resume", SESSION]),
    ("claude", ["node.exe", r"C:\npm\@anthropic-ai\claude-code\cli.js", "--resume=" + SESSION]),
    ("opencode", ["node", "/lib/opencode-ai/bin/opencode", "--session", SESSION]),
    ("codex", ["codex.exe", "exec", "resume", SESSION]),
    ("claude", ["claude", "--session-id", SESSION]),
    ("claude", ["claude.exe", "--resume", SESSION]),
    ("opencode", ["opencode", "--session", SESSION]),
])
def test_exact_session_and_staleness(monkeypatch, harness, argv):
    sessions = inventory(monkeypatch, process(*argv))
    assert sessions.state(harness, SESSION) == "live"
    assert sessions.state(harness, SESSION[:-1], "/work") == "exited"
    sessions.observed -= inspector.MAX_AGE
    assert sessions.state(harness, SESSION) == "unknown"
    assert sessions.reason(harness, SESSION) == "session liveness unavailable"


def test_ignore_substrings_prompts_and_unrelated_scripts(monkeypatch):
    sessions = inventory(monkeypatch,
        process("my-codex.exe", "resume", SESSION),
        process("node", "/tmp/other.js", "/bin/codex", "resume", SESSION),
        process("node", "--eval", "/bin/codex", "resume", SESSION),
        process("node", "--require", "/bin/codex", "other.js", "resume", SESSION),
        process("node", "/tmp/codex.js", "resume", SESSION),
        process("codex", "--prompt", "please resume " + SESSION),
        process("codex", "--", "resume", SESSION),
        process("claude", "--resume=" + SESSION + "-extra"))
    for harness in ("codex", "claude"):
        assert sessions.state(harness, SESSION, "/elsewhere") == "exited"


@pytest.mark.parametrize("harness", ["codex", "opencode"])
def test_same_cwd_ambiguous(monkeypatch, harness):
    sessions = inventory(monkeypatch, process(harness, "--model", "example"))
    assert sessions.state(harness, SESSION, "/work/.") == "unknown"
    assert sessions.state(harness, SESSION, "/worker") == "exited"


@pytest.mark.parametrize(("code", "output"), [(1, "[]"), (0, ""), (0, "{"), (0, "{}"), (0, "[{}]")])
def test_claude_requires_valid_inventory_and_successful_scan(monkeypatch, code, output):
    sessions = inventory(monkeypatch, code=code, output=output)
    assert sessions.state("claude", SESSION) == "unknown"
    assert sessions.state("codex", SESSION) == "exited"
    sessions = inventory(monkeypatch, process("claude", "--resume", SESSION), code=code, output=output)
    assert sessions.state("claude", SESSION) == "live"


def test_failed_process_scan_and_claude_positive(monkeypatch):
    sessions = inventory(monkeypatch, output=json.dumps([dict(sessionId=SESSION, status="stopped")]))
    assert sessions.state("claude", SESSION) == "exited"
    monkeypatch.setattr(psutil, "process_iter", Mock(side_effect=OSError))
    asyncio.run(sessions.refresh())
    assert sessions.state("claude", SESSION) == sessions.state("codex", SESSION) == "unknown"
    monkeypatch.setattr(inspector, "claude_agents", lambda: {SESSION})
    asyncio.run(sessions.refresh())
    assert sessions.state("claude", SESSION) == "live"


def test_unreadable_candidates_and_disappearing_processes(monkeypatch):
    denied, gone, zombie = process("codex"), process("claude"), process("opencode")
    denied.cmdline = Mock(side_effect=psutil.AccessDenied(1))
    gone.name = Mock(side_effect=psutil.NoSuchProcess(2))
    zombie.cwd = Mock(side_effect=psutil.ZombieProcess(3))
    sessions = inventory(monkeypatch, gone, denied, zombie)
    assert sessions.state("codex", SESSION) == "unknown"
    assert sessions.state("opencode", SESSION) == sessions.state("claude", SESSION) == "exited"


def test_resume_preflight_and_queued_dispatch_use_snapshot(real_runtime, monkeypatch):
    client, app, *_ = real_runtime
    runtime = client.portal.call(ready, app)
    runtime.inspector = ExternalSessions()
    runtime.external_reason = runtime.inspector.reason
    monkeypatch.setattr(resume_window, "supported", lambda: True)
    cwd = app.state.store.project("mas-self")["config"]["project"]["root"]
    processes = [process("codex", cwd=cwd)]
    loop_thread = client.portal.call(threading.get_ident)

    def scan():
        assert threading.get_ident() != loop_thread
        return iter(processes)

    monkeypatch.setattr(psutil, "process_iter", scan)
    refused = mutate(client, "POST", A + "/resume-window")
    assert refused.status_code == 409 and refused.json()["message"] == inspector.UNAVAILABLE
    call = mutate(client, "POST", A + "/call", dict(thread_ref=REF)).json()
    url = P + "/calls/" + call["delivery_id"]
    held = poll(client, url, lambda d: d["reason"] == inspector.UNAVAILABLE).json()
    assert held["state"] == "queued" and held["run_id"] is None
    processes.clear()
    poll(client, url, lambda d: d["state"] == "failed")


def test_pending_launch_keeps_loop_responsive_and_prevents_duplicates(real_runtime, monkeypatch):
    client, app, *_ = real_runtime
    runtime = client.portal.call(ready, app)
    monkeypatch.setattr(resume_window, "supported", lambda: True)
    started, finish = threading.Event(), threading.Event()
    launches = []

    def launch(command, env, cwd):
        launches.append(command)
        started.set()
        assert finish.wait(5)
        return SimpleNamespace(poll=lambda: None)

    runtime.windows = Windows(runtime.store, launch)
    url = A + "/resume-window"
    key = "pending-launch"
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(mutate, client, "POST", url, key=key)
        try:
            assert started.wait(3)
            assert runtime.store.get("resume_window", "mas-self:codex")["state"] == "opening"
            assert not runtime.store.db.in_transaction
            assert mutate(client, "POST", url, key=key).json()["code"] == "operation_in_progress"
            assert mutate(client, "POST", url).json()["code"] == "agent_busy"
            assert mutate(client, "POST", A + "/stop").json()["queue_paused"]
        finally:
            finish.set()
        receipt = first.result().json()
    assert receipt["terminal_kind"] == "window" and receipt["attach_command"] is None
    assert mutate(client, "POST", url, key=key).json() == receipt
    assert len(launches) == 1


def test_tmux_timeout_preserves_uncertain_writer(real_runtime, monkeypatch, tmux):
    client, app, *_ = real_runtime
    runtime = client.portal.call(ready, app)
    runtime.windows = Posix(runtime.store)
    monkeypatch.setattr(resume_window, "supported", lambda: True)
    monkeypatch.setattr(terminal_posix, "tmux", Mock(side_effect=subprocess.TimeoutExpired("tmux", 3)))
    response = mutate(client, "POST", A + "/resume-window", key="tmux-timeout")
    assert response.status_code == 409 and response.json()["code"] == "uncertain"
    status = runtime.status("mas-self", "codex")
    assert status["state"] == "unknown" and status["queue_paused"]
    assert runtime.windows.reason("mas-self", "codex")
    assert runtime.store.get("resume_window", "mas-self:codex")["state"] == "unknown"


@pytest.fixture
def tmux(monkeypatch, tmp_path):
    monkeypatch.setenv("SSH_CONNECTION", "headless test")
    calls, panes = [], {}
    real_mkdtemp = terminal_posix.tempfile.mkdtemp

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        assert argv[:2] == ["tmux", "-S"]
        socket = argv[2]
        if "new-session" in argv:
            assert "-d" in argv and "-e" not in argv and socket not in panes
            panes[socket] = "$0 %1 1234 0"
        else:
            assert "list-panes" in argv
        return subprocess.CompletedProcess(argv, 0, panes[socket], "")

    monkeypatch.setattr(terminal_posix, "tempfile", SimpleNamespace(
        mkdtemp=lambda **kw: real_mkdtemp(dir=tmp_path, prefix=kw["prefix"])))
    monkeypatch.setattr(terminal_posix.subprocess, "run", run)
    return calls, panes


def test_private_tmux_servers_detach_and_pane_exit(app, tmp_path, tmux):
    calls, panes = tmux
    store = app.state.store
    backend = Posix(store)
    secrets = ["private-a", "private-b"]
    for agent, secret in zip(("a", "b"), secrets):
        env = {"OPENCODE_CONFIG_CONTENT": secret, "GEMINI_API_KEY": secret}
        receipt = asyncio.run(backend.open("p", agent, ["opencode", "--session", "ses_" + agent], env, tmp_path))
        assert receipt["terminal_kind"] == "tmux_session"
        socket = calls[-1][0][2]
        assert shlex.split(receipt["attach_command"]) == ["tmux", "-S", socket, "attach", "-t", "$0"]
        assert calls[-1][1]["env"] == env
        saved = store.get("resume_window", "p:" + agent)
        assert saved["pane"] == dict(socket=socket, session_id="$0", pane_id="%1", pane_pid=1234)
        assert secret not in json.dumps([saved, receipt]) and secret not in str(calls[-1][0])
        assert not list(Path(socket).parent.iterdir())
    assert len(panes) == 2
    asyncio.run(backend.refresh())
    assert backend.liveness("p:a") == backend.liveness("p:b") == "live"
    first, second = panes
    panes[first] = "$0 %1 1234 1"
    panes[second] = "invalid metadata"
    asyncio.run(backend.refresh())
    assert backend.reason("p", "a") is None
    assert store.get("resume_window", "p:a")["state"] == "closed"
    assert backend.reason("p", "b") and backend.liveness("p:b") == "unknown"
    panes[second] = "$0 %1 5678 0"  # Replaced pane PID is not our original writer.
    asyncio.run(backend.refresh())
    assert backend.reason("p", "b") is None


def test_tmux_restart_never_adopts_or_auto_releases(real_runtime, tmux, monkeypatch):
    client, app, _, adapters = real_runtime
    runtime = client.portal.call(ready, app)
    store = app.state.store
    monkeypatch.setattr(resume_window, "supported", lambda: True)
    monkeypatch.setattr(resume_window, "backend", Posix)
    runtime.windows = Posix(store)
    opened = mutate(client, "POST", A + "/resume-window", key="private-tmux")
    assert opened.status_code == 202
    contract_response(opened, "/projects/{project_id}/agents/{agent_id}/resume-window", "post", "202")
    assert mutate(client, "POST", A + "/resume-window", key="private-tmux").json() == opened.json()
    calls, panes = tmux
    assert sum("new-session" in argv for argv, _ in calls) == 1
    restarted = client.portal.call(lambda: Runtime(store, app.state.logs, runtime.handoff, {},
                                                     real=True, adapters=adapters))
    runtime.windows = restarted.windows
    runtime.external_reason = lambda *_: inspector.UNAVAILABLE
    confirm = {"confirm_stopped": True}
    assert mutate(client, "POST", A + "/resume-queue", confirm).json()["code"] == "agent_busy"
    panes[next(iter(panes))] = "$0 %1 1234 1"
    client.portal.call(runtime.refresh_liveness, "mas-self", "codex")
    client.portal.call(runtime.tick)
    status = runtime.status("mas-self", "codex")
    assert status["state"] == "unknown" and status["queue_paused"]
    assert runtime.windows.reason("mas-self", "codex")
    assert mutate(client, "POST", A + "/resume-queue", confirm).status_code == 200
    assert store.get("resume_window", "mas-self:codex")["state"] == "closed"


def test_reconciliation_uses_terminal_backend(real_runtime):
    client, app, *_ = real_runtime
    runtime = client.portal.call(ready, app)
    terminal = Mock(spec=TerminalBackend)
    runtime.windows = terminal
    terminal.reason.return_value = None
    terminal.reconcile_stopped.side_effect = Problem(409, "agent_busy", "Still live")
    status = runtime.status("mas-self", "codex")
    status.update(state="unknown", queue_paused=True)
    runtime.save_status("mas-self", status)
    runtime.store.db.commit()
    assert mutate(client, "POST", A + "/resume-queue", {"confirm_stopped": True}).status_code == 409
    assert terminal.reconcile_stopped.call_args.args[:2] == ("mas-self", "codex")


@pytest.mark.skipif(os.name != "posix" or not shutil.which("tmux"), reason="requires POSIX tmux")
def test_native_detached_pane_exits(app, tmp_path, monkeypatch):
    monkeypatch.setenv("SSH_CONNECTION", "headless test")
    async def check():
        backend = Posix(app.state.store)
        await backend.open("p", "a", ["/bin/sleep", "1"], clean_environment(), tmp_path)
        await backend.refresh()
        assert backend.liveness("p:a") == "live"
        async with asyncio.timeout(5):
            while backend.reason("p", "a"):
                await asyncio.sleep(0.1)
                await backend.refresh()
    asyncio.run(check())


def test_host_capabilities(client, monkeypatch):
    response = client.get("/api/v1/capabilities")
    contract_response(response, "/capabilities")
    info = response.json()
    assert info["host_platform"] == capabilities.host_capabilities()["host_platform"]
    assert info["default_shell"] == ("powershell" if os.name == "nt" else "posix")
    monkeypatch.setattr(Adapter, "probe", lambda _: ("fake", None))
    for system, host, shell in [("win32", "windows", "powershell"), ("linux", "linux", "posix"),
                                ("darwin", "macos", "posix")]:
        monkeypatch.setattr(capabilities, "sys", SimpleNamespace(platform=system))
        info = capabilities.probe_capabilities()
        assert (info["host_platform"], info["default_shell"]) == (host, shell)


def test_old_receipt_remains_valid():
    old = dict(opened=True, command="codex resume example", working_folder="C:/project")
    assert ResumeWindowReceipt.model_validate(old).model_dump(exclude_unset=True) == old


def test_branch_and_detached_head(client, repo):
    assert get(client, "vcs/status", contract=True)["branch"] == "main"
    git(repo, "checkout", "--detach", "-q")
    status = get(client, "vcs/status", contract=True)
    assert status["branch"] is None and status["head_sha"]


def test_non_git_folder(client, registered):
    status = get(client, "vcs/status", contract=True)
    assert status["branch"] is status["head_sha"] is None
    assert not status["files"] and not status["truncated"]
