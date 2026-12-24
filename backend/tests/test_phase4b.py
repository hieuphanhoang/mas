"""Phase 4B boundaries. No live provider calls or desktop windows."""
import asyncio
import json
import os
from pathlib import Path
import shlex
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from conftest import CONTRACT, mutate, write_log
from test_adapters import real_runtime
from test_api import contract_response
from test_phase3_platform import tmux
from test_resume_window import ready
from test_runtime import A, P, REF, live, poll
from mas_backend import resume_window, runtime, suggest_roster
from mas_backend.app import create_app
from mas_backend.generated import ProjectEvent
from mas_backend.platform import terminal_posix as posix

SUGGEST = "/projects/suggest-roster"


def request_body(config, **changes):
    return {"root": config["project"]["root"], "task": "Separate server and UI", "consent": True, **changes}


def assert_problem(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def assert_suggestion(app, response):
    assert response.status_code == 200, response.text
    contract_response(response, SUGGEST, "post")
    suggestion = response.json()
    config = app.state.validator.validate(suggestion["preset"]["config"])
    assert {p["path"] for p in config["guard_policy"]["protected_paths"]} == {".git", ".agents"}
    paths = {p["path"] for a in config["agents"] for p in a["owns"]}
    assert "." not in paths and paths.issubset(suggestion["sent_paths"])
    return suggestion


def test_consent_precedes_inspection_and_launch(real_runtime, monkeypatch):
    client, _, config, _ = real_runtime
    inspect = Mock(side_effect=AssertionError("folder accessed"))
    launch = AsyncMock(side_effect=AssertionError("provider called"))
    monkeypatch.setattr(suggest_roster, "local_directory", inspect)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    for value in (False, 1, "true", None):
        response = mutate(client, "POST", SUGGEST, request_body(config, consent=value))
        assert_problem(response, 422, "consent_required")
    for invalid in ({"task": ""}, {"task": "x" * 4001}, {"harness": "codex"},
                    {"model": "--help"}, {"model": None}, {"extra": True}):
        assert_problem(mutate(client, "POST", SUGGEST, request_body(config, **invalid)), 422, "validation_error")
    inspect.assert_not_called()
    launch.assert_not_awaited()


def test_disabled_and_browser_guards(client, config):
    data = request_body(config)
    assert_problem(mutate(client, "POST", SUGGEST, data), 503, "adapter_disabled")
    assert_problem(client.post("/api/v1" + SUGGEST, json=data), 422, "validation_error")
    client.headers.pop("X-MAS-CSRF")
    assert_problem(mutate(client, "POST", SUGGEST, data), 403, "csrf_invalid")


def test_live_agent_cannot_suggest(live):
    client, app, config = live
    supervisor = app.state.runtime
    supervisor.delay = 2
    call = mutate(client, "POST", A + "/call", dict(thread_ref=REF)).json()
    active = poll(client, P + "/calls/" + call["delivery_id"], lambda d: d["state"] == "running").json()
    secret = supervisor.issue_credential("mas-self", "codex", active["run_id"])
    supervisor.store.db.commit()
    response = client.post("/api/v1" + SUGGEST, json=request_body(config),
                           headers={"Authorization": "Bearer " + secret, "Idempotency-Key": "agent-attempt"})
    assert_problem(response, 403, "forbidden")


def test_fake_suggestion_is_local_deterministic_and_bounded(tmp_path, config, monkeypatch):
    root = Path(config["project"]["root"])
    for name in suggest_roster.EXCLUDED | {"bad[glob]", "src"}:
        (root / name).mkdir()
        (root / name / "secret.txt").write_text("private contents")
    (root / "src/deeper").mkdir()
    (root / "src/deeper/invisible").touch()
    (root / "src/.git").mkdir()
    if os.name == "posix":
        (root / "control\nname").touch()
        (root / "link").symlink_to(root / ".git", target_is_directory=True)
    for index in range(205):
        (root / f"src/file-{index:03}.txt").touch()
    launch = Mock(side_effect=AssertionError("external CLI"))
    monkeypatch.setattr("subprocess.Popen", launch)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    app = create_app(tmp_path / "fake", CONTRACT, fake_adapter=True)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["X-MAS-CSRF"] = client.get("/api/v1/session").json()["csrf_token"]
        data = request_body(config)
        value = assert_suggestion(app, mutate(client, "POST", SUGGEST, data))
        assert value["provider"] == "fake" and value["preset"]["id"] == "ai"
        assert len(value["sent_paths"]) == 200
        assert set(value["sent_paths"]) - {"src", "src/deeper"} == {f"src/file-{i:03}.txt" for i in range(198)}
        assert mutate(client, "POST", SUGGEST, data).json() == value
        assert not app.state.store.projects()
    app.state.store.db.close()
    launch.assert_not_called()


def claude_process(monkeypatch, result):
    raw = json.dumps(dict(type="result", subtype="success", is_error=False, result=result)).encode()
    process = Mock(returncode=0, communicate=AsyncMock(return_value=(raw, None)))
    launch = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    return launch, process


def test_real_suggestion_argv_privacy_profiles_and_replay(real_runtime, monkeypatch):
    client, app, config, adapters = real_runtime
    root = Path(config["project"]["root"])
    (root / "src").mkdir()
    (root / "src/code").write_text("file contents must stay private")
    monkeypatch.setenv("MAS_AGENT_TOKEN", "never-forward")
    agents = [dict(name=name, role="Build", harness=name.lower(), owns=["src"] if i == 0 else [])
              for i, name in enumerate(["Codex", "Claude", "OpenCode"])]
    launch, process = claude_process(monkeypatch, json.dumps(dict(agents=agents, rationale="Separate roles.")))
    data = request_body(config, model="requested-model", harness="claude")
    response = mutate(client, "POST", SUGGEST, data, key="suggest-once")
    suggestion = assert_suggestion(app, response)
    assert suggestion["provider"] == "claude" and suggestion["model"] == data["model"]
    assert list(launch.await_args.args) == [
        *adapters["claude"].command, "--print", "--output-format", "json", "--tools", "",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--model", data["model"],
        "--permission-mode", "manual", "--permission-prompts", "none"]
    assert "MAS_AGENT_TOKEN" not in launch.await_args.kwargs["env"]
    assert Path(launch.await_args.kwargs["cwd"]) != root
    prompt = process.communicate.await_args.args[0].decode()
    assert data["task"] in prompt and "src/code" in prompt and "file contents must stay private" not in prompt
    assert root.as_posix() not in prompt and ".handoff" not in prompt and ".agents" not in prompt
    profiles = [a["permission_profile"] for a in suggestion["preset"]["config"]["agents"]]
    assert profiles == ["default", "member", "member"]
    assert any("network" in warning for warning in suggestion["warnings"])
    assert mutate(client, "POST", SUGGEST, data, key="suggest-once").json() == suggestion
    assert_problem(mutate(client, "POST", SUGGEST, dict(data, task="other"), key="suggest-once"),
                   409, "idempotency_conflict")
    launch.assert_awaited_once()


def test_untrusted_model_cannot_expand_permissions(real_runtime, monkeypatch):
    client, _, config, _ = real_runtime
    member = dict(name="Builder", role="Build", harness="codex", owns=[])
    proposal = dict(rationale="Plan", agents=[member])
    for invalid in ("markdown " + json.dumps(proposal), json.dumps(proposal) + "{}",
                    json.dumps(dict(proposal, agents=[dict(member, permission_profile="member")])),
                    json.dumps(dict(proposal, agents=[dict(member, owns=["."])])),
                    json.dumps(dict(proposal, agents=[dict(member, owns=["unknown"])]))):
        claude_process(monkeypatch, invalid)
        response = mutate(client, "POST", SUGGEST, request_body(config))
        assert_problem(response, 502, "invalid_suggestion")


def test_timeout_kills_and_reaps_provider(real_runtime, monkeypatch):
    client, _, config, _ = real_runtime
    _, process = claude_process(monkeypatch, "")
    process.returncode = None
    process.communicate.side_effect = TimeoutError
    process.wait = AsyncMock()
    assert_problem(mutate(client, "POST", SUGGEST, request_body(config)), 504, "adapter_timeout")
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()


@pytest.mark.parametrize("platform,desktop,expected", [
    ("linux", {"SSH_CONNECTION": "remote", "DISPLAY": ":0"}, None),
    ("linux", {}, None),
    ("linux", {"DISPLAY": ":0", "TERMINAL": "kitty"}, "kitty"),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, "x-terminal-emulator"),
    ("darwin", {}, "osascript"),
    ("linux", {"DISPLAY": ":0"}, "failure"),
])
def test_gui_resume_receipt(real_runtime, tmux, monkeypatch, platform, desktop, expected):
    client, app, *_ = real_runtime
    supervisor = client.portal.call(ready, app)
    supervisor.windows = posix.Posix(supervisor.store)
    monkeypatch.setattr(resume_window, "supported", lambda: True)
    monkeypatch.setattr(posix, "sys", SimpleNamespace(platform=platform))
    for key in ("SSH_CONNECTION", "DISPLAY", "WAYLAND_DISPLAY", "TERMINAL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in desktop.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "top-secret")
    monkeypatch.setattr(posix, "shutil", SimpleNamespace(which=lambda name: name))
    popen = Mock(side_effect=OSError if expected == "failure" else None)
    monkeypatch.setattr(posix.subprocess, "Popen", popen)
    response = mutate(client, "POST", A + "/resume-window")
    assert response.status_code == 202, response.text
    contract_response(response, "/projects/{project_id}/agents/{agent_id}/resume-window", "post", "202")
    receipt = response.json()
    attached = expected not in (None, "failure")
    assert receipt["gui_attached"] is attached
    pane = supervisor.windows.processes["mas-self:codex"]
    assert pane.gui_attached is attached
    attach = shlex.split(receipt["attach_command"])
    assert attach == ["tmux", "-S", pane.socket, "attach", "-t", "$0"]
    assert "top-secret" not in str([receipt, popen.call_args_list, tmux[0][0][0]])
    if expected is None:
        popen.assert_not_called()
    elif attached:
        argv = popen.call_args.args[0]
        assert argv[0] == expected
        if platform == "darwin":
            assert argv[-1] == receipt["attach_command"]
        else:
            assert argv[-len(attach):] == attach
    else:
        assert popen.called and supervisor.windows.reason("mas-self", "codex")


def test_external_ask_events_baseline_stream_and_shutdown(app, config, monkeypatch):
    store, supervisor, events = app.state.store, app.state.runtime, app.state.events
    threads = write_log(config, asks=[("ASK-002", "open", "Fable", "Owner", "Fable")]) / "threads"
    store.register(config)
    store.db.commit()
    principal, _ = store.new_session()
    monkeypatch.setattr(runtime, "ASK_SCAN_INTERVAL", 0.02)

    async def check():
        await supervisor.start()
        try:
            after = int(store.cursor("mas-self"))
            await asyncio.sleep(0.08)
            assert not events.batch("mas-self", after)
            (threads / "AGENT-001-test.md").touch()
            path = threads / "ASK-001-direct.md"
            for body in ("created", None, "modified externally"):
                if body is None:
                    # Change just the timestamp, even on coarse filesystems.
                    info = path.stat()
                    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
                else:
                    path.write_text(body)
                async with asyncio.timeout(3):
                    while not (batch := events.batch("mas-self", after)):
                        await asyncio.sleep(0.01)
                assert len(batch) == 1
                event = batch[0]
                ProjectEvent.model_validate(event)
                assert event["type"] == "inbox.changed"
                assert event["payload"] == dict(thread_ref=dict(REF, thread_id="ASK-001"))
                stream = events.stream("mas-self", after, principal, AsyncMock(return_value=False))
                frame = await asyncio.wait_for(anext(stream), 1)
                await stream.aclose()
                assert "event: inbox.changed\n" in frame
                assert json.loads(frame.split("data: ")[1]) == event
                after = int(event["event_id"])
                await asyncio.sleep(0.08)
                assert not events.batch("mas-self", after)
        finally:
            await supervisor.close()
        assert supervisor.inbox_task.cancelled()

    asyncio.run(check())


def test_service_reply_not_reported_twice(app, config, monkeypatch):
    write_log(config)
    app.state.store.register(config)
    app.state.store.db.commit()
    monkeypatch.setattr(runtime, "ASK_SCAN_INTERVAL", 0.02)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["X-MAS-CSRF"] = client.get("/api/v1/session").json()["csrf_token"]
        route = P + "/logs/main/threads/ASK-001"
        before = client.get("/api/v1" + route).json()
        reply = mutate(client, "POST", route + "/reply",
                       dict(body="Approved", expected_revision=before["metadata"]["revision"]))
        assert reply.status_code == 201, reply.text
        client.portal.call(asyncio.sleep, 0.12)
        batch = client.portal.call(app.state.events.batch, "mas-self", int(before["event_cursor"]))
        # The CLI may also repair stale headers on other ASK files during sync.
        changed = [e["payload"]["thread_ref"] for e in batch if e["type"] == "inbox.changed"]
        assert changed.count(dict(REF, thread_id="ASK-001")) == 1
