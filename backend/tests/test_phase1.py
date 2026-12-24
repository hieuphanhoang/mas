import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from conftest import CONTRACT, mutate
from test_api import contract_response
from mas_backend import cli, scaffold, vendor_handoff as handoff
from mas_backend import config as paths
from mas_backend.common import Problem
from mas_backend.generated import LocalRoot
from mas_backend.roster import START, END

INSPECT = "/projects/inspect-folder"
PREVIEW = "/projects/mas-self/preview"
APPLY = "/projects/mas-self/apply"


def change(preview, name="ROSTER.md"):
    return next(c for c in preview["changes"] if c["path"]["path"] == ".handoff/" + name)


@pytest.fixture
def darwin(monkeypatch):
    # Leave pathlib and the host OS untouched on Windows.
    monkeypatch.setattr(paths, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(paths, "os", SimpleNamespace(name="posix", path=SimpleNamespace()))
    paths._volume_case_insensitive.cache_clear()
    yield
    paths._volume_case_insensitive.cache_clear()


@pytest.mark.parametrize("insensitive", [True, False])
def test_darwin_missing_nested_paths(darwin, monkeypatch, tmp_path, insensitive):
    root = tmp_path / "Existing"
    root.mkdir()
    missing = root / "NewDir" / "Nested" / "File"
    seen = []
    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda p: exists(p) or str(p) == str(root.with_name("eXISTING")))

    def samefile(candidate, alt):
        seen.append(candidate)
        return insensitive

    paths.os.path.samefile = samefile
    expected = str(missing).casefold() if insensitive else str(missing)
    assert paths.path_identity(missing) == expected
    assert paths.root_identity(str(missing) + "/") == expected
    assert paths.path_identity(root) == (str(root).casefold() if insensitive else str(root))
    assert seen == [root]  # one cached probe for the existing ancestor
    assert paths._volume_case_insensitive(str(missing)) is insensitive
    assert seen == [root, root]


@pytest.mark.parametrize("flags,fs,remote", [
    (0x1000, b"apfs", False), (0, b"custom", True), (0x1000, b"SMBFS", True), (0, b"nfs", True),
])
def test_darwin_remote_mount(darwin, monkeypatch, tmp_path, flags, fs, remote):
    info = paths._DarwinStatFS(f_flags=flags, f_fstypename=fs)
    monkeypatch.setattr(paths, "_darwin_statfs", lambda path: info)
    assert paths._is_remote_posix_mount(tmp_path) is remote


def test_local_root_contract_and_generated_model():
    schema = json.loads((CONTRACT / "project.schema.json").read_text())["$defs"]["LocalRoot"]
    validator = Draft202012Validator(schema)
    for raw in ("C:/", "d:/work/demo", "/", "/home/user/repo"):
        validator.validate(raw)
        assert LocalRoot.model_validate(raw).root == raw
    for raw in ("//server/share", "///", "C:foo", "D:\\work", "/a:b", "/a\x00", "relative"):
        assert not validator.is_valid(raw)
        with pytest.raises(ValidationError):
            LocalRoot.model_validate(raw)


def test_seeds_and_index_sync_between_preview_and_apply(app, registered):
    engine = app.state.scaffold
    root = Path(registered["config"]["project"]["root"])
    base = root / ".handoff"
    for name in ("AGENTS.md", "CLAUDE.md"):
        (root / name).write_bytes(b"Owner instructions")
    first = engine.preview(registered)
    assert first["can_apply"]
    engine.apply(registered, first["preview_id"])
    for name in ("PROTOCOL.md", "handoff.py", "test_handoff.py"):
        assert (base / name).read_bytes() == (scaffold.BUNDLE / name).read_bytes().replace(b"\r\n", b"\n")
    for name in ("INDEX.md", "CONTRIBUTING.md"):
        assert registered["config"]["project"]["name"] in (base / name).read_text(encoding="utf-8")
    assert (base / "threads/.gitkeep").read_bytes() == b""
    trusted = app.state.runtime.handoff
    receipt = trusted.append(registered, "main", "Please review.", target="Codex")
    trusted.complete(receipt)
    assert receipt["sync_state"] == "synced"
    args = SimpleNamespace(root=root, state_dir=".handoff")
    handoff.cmd_sync(args)
    index = base / "INDEX.md"
    assert receipt["thread_ref"]["thread_id"] in index.read_text()
    (base / "PROTOCOL.md").write_bytes(b"Custom protocol")
    preview = engine.preview(registered)
    assert preview["can_apply"]
    for name in ("INDEX.md", "PROTOCOL.md", "threads/.gitkeep"):
        assert change(preview, name)["action"] == "unchanged"
    before = index.read_bytes()
    reply = trusted.append(registered, "main", "Follow up.", thread_id=receipt["thread_ref"]["thread_id"])
    trusted.complete(reply)
    assert reply["sync_state"] == "synced"
    # Index timestamps only have minute precision. Force a second index change.
    extra = trusted.append(registered, "main", "Second topic.", target="Fable")
    trusted.complete(extra)
    handoff.cmd_sync(args)
    after = index.read_bytes()
    assert before != after
    engine.apply(registered, preview["preview_id"])
    assert index.read_bytes() == after
    assert (base / "PROTOCOL.md").read_bytes() == b"Custom protocol"
    for name in ("AGENTS.md", "CLAUDE.md"):
        assert (root / name).read_bytes() == b"Owner instructions"
    handoff.cmd_doctor(args)


def test_log_specific_members_and_crlf(app, config, tmp_path):
    root = Path(config["project"]["root"])
    second = tmp_path / "other"
    second.mkdir()
    config["folders"].append(dict(id="other", path=second.as_posix()))
    config["logs"][0]["members"] = ["fable"]
    config["logs"].append(dict(id="two", folder_id="other", relative_path=".handoff", members=["codex"]))
    config["agents"][1]["log_ids"] = ["two"]
    config["agents"][0].update(role="UI | docs\n## Members", model="test|model")
    record = app.state.store.register(app.state.validator.validate(config))
    engine = app.state.scaffold
    engine.apply(record, engine.preview(record)["preview_id"])
    for folder, name in [(root, "Fable"), (second, "Codex")]:
        assert handoff.roster_invocation_mode(folder, ".handoff")["value"] == "orchestrated"
        headers, rows = handoff.roster_member_table(folder, ".handoff")
        assert [row["Name"] for row in rows] == ["Owner", name]
        assert "mas call" in rows[1]["Invoked by"]
        if name == "Fable":
            assert "docs" in rows[1]["Role"]
            assert "model" in rows[1]["Model / harness"]
        for line in (folder / ".handoff/ROSTER.md").read_text().splitlines():
            if line.startswith("|"):
                assert len(handoff.table_cells(line)) == len(headers)
        handoff.cmd_doctor(SimpleNamespace(root=folder, state_dir=".handoff"))
    path = root / ".handoff/ROSTER.md"
    notes = "Owner preface\n" + path.read_text() + "## Notes\nKeep this.\n"
    path.write_bytes(notes.replace("\n", "\r\n").encode())
    preview = engine.preview(record)
    assert preview["can_apply"] and change(preview)["action"] == "unchanged"
    record["config"]["call_policy"]["mode"] = "independent"
    preview = engine.preview(record)
    assert change(preview)["action"] == "update"
    engine.apply(record, preview["preview_id"])
    data = path.read_bytes()
    assert data.startswith(b"Owner preface\r\n") and data.endswith(b"Keep this.\r\n")
    assert handoff.roster_invocation_mode(root, ".handoff")["value"] == "independent"
    assert engine.preview(record)["can_apply"]


@pytest.mark.parametrize("case", ["unmanaged", "duplicate", "extra_mode", "edited"])
def test_explicit_adoption_and_diff(client, registered, case):
    revision = registered["revision"]
    path = Path(registered["config"]["project"]["root"]) / ".handoff/ROSTER.md"
    first = mutate(client, "POST", PREVIEW, revision=revision).json()
    assert mutate(client, "POST", APPLY, dict(preview_id=first["preview_id"]), revision).status_code == 200
    text = path.read_text()
    table = "## Members\n\n| Name | Owns |\n|---|---|\n| Old | src |\n"
    if case == "unmanaged":
        text = "Invocation mode: mixed\n" + table
    elif case == "duplicate":
        text += table
    elif case == "extra_mode":
        text = "- **Invocation mode:** independent\n" + text
    else:
        text = text.replace("Fable", "Other")
    path.write_text("# Owner preface\n" + text + "\nKeep this note.\n")
    original = path.read_bytes()
    preview = mutate(client, "POST", PREVIEW, revision=revision).json()
    assert not preview["can_apply"]
    assert change(preview)["action"] == "conflict" and change(preview)["conflict_reason"]
    assert mutate(client, "POST", APPLY, dict(preview_id=preview["preview_id"]), revision).status_code == 409
    adopted = mutate(client, "POST", PREVIEW, dict(adopt_roster=True), revision).json()
    assert adopted["can_apply"] and change(adopted)["diff"]
    assert path.read_bytes() == original
    assert mutate(client, "POST", APPLY, dict(preview_id=adopted["preview_id"]), revision).status_code == 200
    result = path.read_text()
    for token in (START, END, "## Members", "Invocation mode:", "# Owner preface", "Keep this note."):
        assert result.count(token) == 1
    assert "Old" not in result and "Other" not in result
    assert mutate(client, "POST", PREVIEW, dict(adopt_roster=False), revision).json()["can_apply"]


def test_preview_strict_body_and_rechecks_owner_notes(client, registered):
    revision = registered["revision"]
    for invalid in (True, [], {"adopt_roster": "true"}, {"adopt_roster": 1}, {"extra": False}):
        assert mutate(client, "POST", PREVIEW, invalid, revision).status_code == 422
    path = Path(registered["config"]["project"]["root"]) / ".handoff/ROSTER.md"
    path.parent.mkdir()
    path.write_text("Manual")
    preview = mutate(client, "POST", PREVIEW, dict(adopt_roster=True), revision).json()
    path.write_text("New Owner note")
    result = mutate(client, "POST", APPLY, dict(preview_id=preview["preview_id"]), revision)
    assert result.json()["code"] == "file_conflict"
    assert path.read_text() == "New Owner note"
    assert not (path.parent / "INDEX.md").exists()


def test_apply_retry_after_partial_seed(app, registered, monkeypatch):
    engine = app.state.scaffold
    preview = engine.preview(registered)
    original = scaffold.atomic_write

    def fail_after_index(path, data, create=False):
        if path.name == "CONTRIBUTING.md":
            raise OSError("interrupted")
        original(path, data, create)

    with monkeypatch.context() as patch:
        patch.setattr(scaffold, "atomic_write", fail_after_index)
        with pytest.raises(Problem, match="Partial apply"):
            engine.apply(registered, preview["preview_id"])
    base = Path(registered["config"]["project"]["root"]) / ".handoff"
    (base / "INDEX.md").write_bytes(b"Owner edit")
    assert engine.apply(registered, preview["preview_id"])["scaffold_state"] == "applied"
    assert (base / "INDEX.md").read_bytes() == b"Owner edit"
    assert engine.preview(registered)["can_apply"]


@pytest.mark.parametrize("harness", ["claude", "opencode"])
def test_inspect_folder_presets(app, client, config, harness):
    root = Path(config["project"]["root"])
    for name in (".git", ".agents", ".handoff", ".venv", "node_modules", "__pycache__", "build",
                 "dist", "tests", "backend", "frontend", "[slug]", "chat_logs"):
        (root / name).mkdir()
    (root / ".handoff/CHATLOG.md").touch()
    (root / ".handoff/ROSTER.md").write_text(
        "Invocation mode: mixed\n## Members\n| Name | Owns |\n|---|---|\n| Ana | tests |\n")
    app.state.capabilities["adapters"] = [
        dict(harness=h, availability="available") for h in ("codex", harness)]
    data = dict(root=root.as_posix())
    before = set(root.rglob("*"))
    response = mutate(client, "POST", INSPECT, data, key="snapshot-key")
    assert response.status_code == 200, response.text
    contract_response(response, INSPECT, "post")
    result = response.json()
    assert result["root"] == root.resolve().as_posix() and result["has_handoff"]
    assert result["existing_roster"] == dict(invocation_mode="mixed", members=[dict(Name="Ana", Owns="tests")])
    assert result["top_level_entries"] == ["[slug]", "backend", "chat_logs", "frontend", "tests"]
    warnings = " ".join(result["warnings"])
    for phrase in ("[slug]", "CHATLOG.md", "chat_logs", "no network", "mas call", "any host"):
        assert phrase in warnings
    assert [p["id"] for p in result["presets"]] == ["solo", "duo", "fullstack"]
    for preset in result["presets"]:
        draft = app.state.validator.validate(preset["config"])
        assert {p["path"] for p in draft["guard_policy"]["protected_paths"]} == {".git", ".agents"}
        agents = draft["agents"]
        assert len(agents) == (1 if preset["id"] == "solo" else 2)
        owned = [p["path"] for a in agents for p in a["owns"]]
        assert len(owned) == len(set(owned)) and "." not in owned
        assert set(owned) == {"backend", "frontend", "tests"}
        if len(agents) == 2:
            assert draft["call_policy"]["mode"] == "orchestrated"
            assert len(draft["call_policy"]["allowed_edges"]) == 2
            assert {a["harness"] for a in agents} == {harness, "codex"}
        for a in agents:
            assert a["permission_profile"] == ("default" if a["harness"] == "codex" else "member")
    assert set(root.rglob("*")) == before
    assert client.get("/api/v1/projects").json()["items"] == []
    (root / "another").touch()
    assert mutate(client, "POST", INSPECT, data, key="snapshot-key").json() == result
    assert mutate(client, "POST", INSPECT, dict(root="/"), key="snapshot-key").status_code == 409
    preview = app.state.scaffold.preview(dict(config=config, revision="draft"))
    assert "CHATLOG.md" in " ".join(preview["warnings"])


def test_inspect_empty_and_unpartitionable(app, client, config):
    root = Path(config["project"]["root"])
    for paths in ([], ["src"]):
        if paths:
            (root / "src").mkdir()
            app.state.capabilities["adapters"] = [dict(harness="codex", availability="available")]
        result = mutate(client, "POST", INSPECT, dict(root=root.as_posix())).json()
        solo, duo = result["presets"]
        for preset in (solo, duo):
            app.state.validator.validate(preset["config"])
            builder = preset["config"]["agents"][0]
            assert builder["harness"] == ("codex" if paths else "relay")
            assert [p["path"] for p in builder["owns"]] == paths
        reviewer = duo["config"]["agents"][1]
        assert reviewer["owns"] == [] and reviewer["reads"] == [dict(folder_id="root", path=".")]
        assert duo["warnings"]


def test_quick_task_register_apply_and_manual_message(client, config):
    root = Path(config["project"]["root"])
    (root / "src").mkdir()
    inspection = mutate(client, "POST", INSPECT, dict(root=root.as_posix())).json()
    solo = inspection["presets"][0]["config"]
    created = mutate(client, "POST", "/projects", solo)
    assert created.status_code == 201
    revision = created.json()["revision"]
    url = "/projects/" + solo["project"]["id"]
    preview = mutate(client, "POST", url + "/preview", revision=revision)
    contract_response(preview, "/projects/{project_id}/preview", "post")
    assert preview.json()["can_apply"]
    applied = mutate(client, "POST", url + "/apply", dict(preview_id=preview.json()["preview_id"]), revision)
    assert applied.status_code == 200
    route = url + "/agents/builder/message"
    message = dict(text="Review src.", log_id="main")
    delivery = mutate(client, "POST", route, message, key="initial-message").json()
    assert delivery["state"] == "awaiting_manual"
    assert mutate(client, "POST", route, message, key="initial-message").json() == delivery
    assert delivery["thread_ref"]["thread_id"] in (root / ".handoff/INDEX.md").read_text()
    assert len(list((root / ".handoff/threads").glob("AGENT-*.md"))) == 1


def test_inspect_owner_boundary(app, config, monkeypatch):
    data = dict(root=config["project"]["root"])
    with TestClient(app, base_url="http://127.0.0.1:8766") as client:
        assert mutate(client, "POST", INSPECT, data).status_code == 401
        csrf = client.get("/api/v1/session").json()["csrf_token"]
        assert mutate(client, "POST", INSPECT, data).status_code == 403
        client.headers["X-MAS-CSRF"] = csrf
        assert client.post("/api/v1" + INSPECT, json=data).status_code == 422
        for bad in ({}, dict(root="//server/share"), dict(root="."), dict(data, extra=1)):
            assert mutate(client, "POST", INSPECT, bad).status_code == 422
        monkeypatch.setattr(app.state.runtime, "authenticate",
                            lambda _: dict(project_id="mas-self", agent_id="codex"))
        client.headers["Authorization"] = "Bearer test"
        assert mutate(client, "POST", INSPECT, data).status_code == 403


def test_port_conflict_precedes_app_startup(tmp_path, monkeypatch):
    with cli.bind_loopback_socket("127.0.0.1", 0) as listener:
        port = listener.getsockname()[1]
        assert port > 0
        with pytest.raises(OSError):
            cli.bind_loopback_socket("127.0.0.1", port)
        monkeypatch.setattr(cli, "create_app", lambda *a, **kw: pytest.fail("startup before bind"))
        monkeypatch.setattr(sys, "argv", ["mas", "serve", "--port", str(port), "--state-dir", str(tmp_path)])
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 2


def test_serve_supplies_bound_url_before_lifespan(tmp_path, monkeypatch):
    observed = []

    async def serve(self, sockets):
        port = sockets[0].getsockname()[1]
        assert port == self.config.port and port != 0
        observed.append(self.config.app.state.runtime.api_url == f"http://127.0.0.1:{port}/api/v1")

    monkeypatch.setattr(cli.uvicorn.Server, "serve", serve)
    monkeypatch.setattr("mas_backend.app.probe_capabilities", lambda: {})
    monkeypatch.setattr(sys, "argv", ["mas", "serve", "--port", "0", "--state-dir", str(tmp_path)])
    cli.main()
    assert observed == [True]
