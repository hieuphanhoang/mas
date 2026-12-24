"""Launch permission regressions from the Qwen workflow, no live model calls."""
import asyncio
import fnmatch
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from mas_backend.adapters import Adapter
from test_adapters import fake


def allowed(rules, value):
    # OpenCode 1: simple * / ? patterns, last matching rule wins.
    action = "deny"
    for pattern, candidate in rules.items():
        if fnmatch.fnmatchcase(value.replace("\\", "/"), pattern.replace("\\", "/")):
            action = candidate
    return action == "allow"


@pytest.mark.parametrize("harness", ["opencode", "claude"])
def test_member_launch_has_exact_handoff_and_owned_edits(harness, tmp_path, monkeypatch):
    scripts = tmp_path / "service venv" / "Scripts"
    monkeypatch.setattr("mas_backend.guard_paths.sysconfig.get_path", lambda _: str(scripts))
    binary = scripts / ("mas.exe" if os.name == "nt" else "mas")
    binaries = [binary, binary.with_suffix("")] if os.name == "nt" else [binary]
    command_paths = {str(p) for p in binaries} | {p.as_posix() for p in binaries}
    if os.name == "nt":
        command_paths |= {"/" + p.drive[0].lower() + p.as_posix()[2:] for p in binaries}
    root = tmp_path / "project with space"
    cwd = root / "team"
    cwd.mkdir(parents=True)
    (root / ".git").mkdir()
    owned = cwd / "qwen"
    owned.mkdir()
    owned_file = root / "shared" / "one.md"
    owned_file.parent.mkdir()
    owned_file.touch()
    external = tmp_path / "external-owned"
    external.mkdir()
    script = root / ".handoff/handoff.py"
    adapter = fake(harness, tmp_path)
    result = asyncio.run(adapter.run(
        model="google/exact" if harness == "opencode" else "exact",
        prompt="Read protocol and AGENT-004. Reply from an owned file.",
        cwd=cwd, session_id=None, effort=None, timeout=3, cancelled=lambda: False,
        on_session=lambda _: None, on_output=lambda *_: None,
        permission_profile="member", owned_paths=[owned, owned_file, external],
        handoff_paths=[script], state_dir=tmp_path / "state",
    ))
    assert result.reason is None
    record = json.loads((tmp_path / (harness + ".jsonl")).read_text(encoding="utf-8"))
    if harness == "opencode":
        permissions = record["config"]["permission"]
        edits = permissions["edit"]
        assert allowed(edits, "team/qwen/add.py")
        assert allowed(edits, "team/qwen/nested/result.md")
        assert allowed(edits, "shared/one.md")
        assert not allowed(edits, "shared/another.md")
        assert not allowed(edits, ".handoff/logs/main/AGENT-004-reply.md")
        assert not allowed(edits, "team/qwen-other/add.py")
        assert not allowed(edits, "team/other/add.py")
        assert allowed(edits, external.as_posix() + "/add.py")
        assert allowed(permissions["external_directory"], external.as_posix() + "/*")
        shell = permissions["bash"]
        for value in (str(script), script.as_posix()):
            assert allowed(shell, f'uv run --no-project "{value}" reply AGENT-004 --body-file qwen/reply.md')
        assert not allowed(shell, f'uv run --no-project "{root}/elsewhere/handoff.py" reply AGENT-004')
        assert not allowed(shell, f'uv run --no-project "{script}.evil" reply AGENT-004')
        for value in command_paths:
            for quoted in (value, '"' + value + '"', "'" + value + "'"):
                assert allowed(shell, quoted + " call sonnet --thread AGENT-007")
                assert not allowed(shell, quoted + " serve")
        assert not allowed(shell, str(scripts / "elsewhere/mas") + " call sonnet")
        assert not allowed(shell, str(binary) + ".evil call sonnet")
        assert record["config"]["agent"]["mas"]["permission"] == permissions
    else:
        argv = record["argv"]
        assert "Edit" not in argv and "Write" not in argv
        assert "--settings" in argv
        settings_path = Path(argv[argv.index("--settings") + 1])
        assert settings_path.is_file()
        assert settings_path.parent == tmp_path / "state/claude-settings"
        assert not (cwd / ".agents").exists()
        perms = json.loads(settings_path.read_text(encoding="utf-8"))["permissions"]
        allows = perms["allow"]
        def absolute(path):
            text = path.as_posix()
            return "//" + (path.drive[0].lower() + text[2:] if os.name == "nt" else text.lstrip("/"))
        edits = {rule for rule in allows if rule.startswith("Edit(")}
        assert edits == {
            f"Edit({absolute(owned)})", f"Edit({absolute(owned)}/**)",
            "Edit(qwen)", "Edit(qwen/**)",
            f"Edit({absolute(owned_file)})",
            f"Edit({absolute(external)})", f"Edit({absolute(external)}/**)",
        }
        assert not any(rule.startswith("Write(") for rule in allows)
        for tool in ("Bash", "PowerShell"):
            for value in command_paths:
                for quoted in (value, '"' + value + '"', "'" + value + "'"):
                    assert f"{tool}({quoted} call:*)" in allows
                    assert f"{tool}({quoted} serve:*)" not in allows
            for value in (str(script), script.as_posix()):
                assert f'{tool}(uv run --no-project "{value}":*)' in allows
        assert not any("elsewhere" in rule for rule in allows)


def test_claude_settings_without_state_use_tempdir(tmp_path, monkeypatch):
    monkeypatch.setattr("mas_backend.guard_paths.tempfile.gettempdir", lambda: str(tmp_path))
    cwd = tmp_path / "worktree"
    cwd.mkdir()
    argv = Adapter("claude", ["claude"]).argv("exact", permission_profile="member", cwd=cwd)
    file = Path(argv[argv.index("--settings") + 1])
    assert file.is_file() and file.parent == tmp_path / "mas-claude-settings"
    assert not list(cwd.iterdir())


def test_claude_windows_path_normalization():
    from mas_backend.guard_paths import posix_drive
    assert posix_drive(PureWindowsPath("D:/temp/mas-levels/sonnet")) == "/d/temp/mas-levels/sonnet"
    assert posix_drive(PurePosixPath("/tmp/sonnet")) == "/tmp/sonnet"


def test_default_profile_does_not_gain_member_permissions(tmp_path):
    from mas_backend.opencode import launch_environment
    env = launch_environment("google/exact", "default", {}, cwd=tmp_path,
        owned_paths=[tmp_path / "owned"], handoff_paths=[tmp_path / ".handoff/handoff.py"])
    permission = json.loads(env["OPENCODE_CONFIG_CONTENT"])["permission"]
    assert permission["edit"] == permission["bash"] == "deny"
    argv = Adapter("claude", ["fake"]).argv("exact", owned_paths=[tmp_path / "owned"])
    assert "--allowedTools" not in argv
    assert "--settings" not in argv


def test_claude_member_many_owned_directories_stay_under_windows_argv_limit(tmp_path):
    dirs = []
    for i in range(20):
        d = tmp_path / f"module_package_{i:02d}"
        d.mkdir()
        dirs.append(d)
    adapter = Adapter("claude", ["claude.exe"])
    argv = adapter.argv("claude-opus-5-5", session_id="11111111-1111-4111-8111-111111111111",
                        permission_profile="member", owned_paths=dirs,
                        handoff_paths=[tmp_path / ".handoff/handoff.py"], cwd=tmp_path)
    import subprocess
    assert len(subprocess.list2cmdline(argv)) < 2000
    settings_path = Path(argv[argv.index("--settings") + 1])
    perms = json.loads(settings_path.read_text(encoding="utf-8"))["permissions"]
    assert any("Edit(module_package_19/**)" == r for r in perms["allow"])


def test_claude_member_owned_python_commands(tmp_path):
    owned = tmp_path / "haiku"
    owned.mkdir()
    adapter = fake("claude", tmp_path)
    result = asyncio.run(adapter.run(
        model="exact", prompt="Test the owned Python file.", cwd=tmp_path,
        session_id=None, effort=None, timeout=3, cancelled=lambda: False,
        on_session=lambda _: None, on_output=lambda *_: None,
        permission_profile="member", owned_paths=[owned], handoff_paths=[],
    ))
    assert result.reason is None
    argv = json.loads((tmp_path / "claude.jsonl").read_text(encoding="utf-8"))["argv"]
    settings_path = Path(argv[argv.index("--settings") + 1])
    perms = json.loads(settings_path.read_text(encoding="utf-8"))["permissions"]
    allows, denies = perms["allow"], perms["deny"]
    def matches(rule, tool, command):
        if not rule.startswith(tool + "("):
            return False
        # Claude shell rules use '*' (including spaces), not gitignore or '?'.
        pattern = rule[len(tool) + 1:-1].replace(":*", " *")
        flags = re.I if tool == "PowerShell" else 0
        return re.fullmatch(re.escape(pattern).replace(r"\*", ".*"), command, flags=flags) is not None
    def permits(tool, command):
        return (any(matches(r, tool, command) for r in allows)
                and not any(matches(r, tool, command) for r in denies))
    from mas_backend.guard_paths import posix_drive
    for tool in ("Bash", "PowerShell"):
        paths = {"haiku"}
        if tool == "PowerShell":
            paths.add(str(owned))
        else:
            paths.add(posix_drive(owned))
            if owned.drive:
                paths.add("/" + posix_drive(owned))
        for command in ("python", "uv run --no-project python",
                        "python -m pytest", "uv run --no-project pytest"):
            for path in paths:
                separator = "\\" if "\\" in path else "/"
                for quote in (("", '"') if path == "haiku" else ('"',)):
                    assert permits(tool, command + " " + quote + path + separator + "test_upper.py" + quote)
            for bad in ("sonnet/test_upper.py", "haiku2/test_upper.py", "haiku/../sonnet/test.py",
                        "haiku\\..\\sonnet\\test.py", str(tmp_path / "sonnet/test.py"),
                        "haiku/test.py sonnet/test.py", '"haiku/test.py" "sonnet/test.py"'):
                assert not permits(tool, command + " " + bad)
        assert permits(tool, "python -m pytest haiku")
        assert permits(tool, "uv run --no-project pytest haiku/tests")
        if tool == "PowerShell" and os.name == "nt":
            assert permits(tool, r"python haiku\test_upper.py")
        for bad in ("python -c 'print(1)'", "uv run --no-project python -c 'print(1)'",
                    "python -m http.server", "uv run --no-project python -m pip",
                    "python sonnet/test.py", "pytest haiku", "node haiku/test.py"):
            assert not permits(tool, bad)
