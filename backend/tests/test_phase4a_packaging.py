"""Release wheel, runtime paths, `mas web` identity and offline state import."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import sysconfig
import threading
import time
from types import SimpleNamespace
from urllib.request import ProxyHandler, build_opener

import pytest

from conftest import CONTRACT, REPO
from mas_backend import cli, instance, state_migration
from mas_backend.store import Store

PACKAGE = Path(cli.__file__).parent
INDEX = '<!doctype html><title>release-ui</title><script type="module" src="/assets/app.js"></script>'


def wait_until(check, timeout=20):
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)
    return value


def get(url):
    with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
        return response.status, response.read().decode()


# --- runtime paths -------------------------------------------------------

def test_checkout_paths_stay_repo_relative():
    expected = (REPO / "backend/dev.settings.json", REPO / "backend/state", REPO / "docs/contract",
                REPO / "frontend/dist")
    assert tuple(vars(cli.resolve_runtime_paths()).values()) == expected
    # A checkout wins over any user directory, on every platform.
    paths = cli.resolve_runtime_paths(platform="win32", env={"LOCALAPPDATA": "C:/Users/o/AppData/Local"},
                                      home="C:/Users/o", repo_root=REPO)
    assert tuple(vars(paths).values()) == expected


@pytest.mark.parametrize("platform,env,settings,state", [
    ("win32", {"LOCALAPPDATA": "/local"}, "/local/mas/settings.json", "/local/mas/state"),
    ("win32", {}, "/home/o/AppData/Local/mas/settings.json", "/home/o/AppData/Local/mas/state"),
    ("darwin", {"XDG_DATA_HOME": "/ignored"}, "/home/o/Library/Application Support/mas/settings.json",
     "/home/o/Library/Application Support/mas/state"),
    ("linux", {"XDG_CONFIG_HOME": "/cfg", "XDG_DATA_HOME": "/data"}, "/cfg/mas/settings.json", "/data/mas/state"),
    ("linux", {}, "/home/o/.config/mas/settings.json", "/home/o/.local/share/mas/state"),
    ("linux", {"XDG_CONFIG_HOME": "relative", "XDG_DATA_HOME": ""}, "/home/o/.config/mas/settings.json",
     "/home/o/.local/share/mas/state"),
])
def test_installed_paths(tmp_path, platform, env, settings, state):
    paths = cli.resolve_runtime_paths(platform=platform, env=env, home="/home/o", repo_root=tmp_path)
    assert (paths.settings, paths.state_dir) == (Path(settings), Path(state))
    assert paths.contract_dir == PACKAGE / "_bundled/contract"
    assert paths.static_dir == PACKAGE / "_bundled/static"


# --- release wheel -------------------------------------------------------

@pytest.fixture(scope="module")
def release(tmp_path_factory):
    """Run the real script on a copy of the sources, never staging into this checkout."""
    root = tmp_path_factory.mktemp("release")
    repo = root / "repo"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(REPO / "backend/src", repo / "backend/src", ignore=ignore)
    for name in ("backend/build_backend.py", "backend/pyproject.toml", "scripts/build_release.py"):
        (repo / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(REPO / name, repo / name)
    shutil.copytree(CONTRACT, repo / "docs/contract")
    (repo / "frontend/dist/assets").mkdir(parents=True)
    (repo / "frontend/dist/index.html").write_text(INDEX, encoding="utf-8")
    (repo / "frontend/dist/assets/app.js").write_text("console.log('ui')\n", encoding="utf-8")
    bundled = repo / "backend/src/mas_backend/_bundled"
    before = sorted(p.name for p in bundled.iterdir())
    result = subprocess.run([sys.executable, "-B", str(repo / "scripts/build_release.py"), "--skip-frontend-build",
                             "--out-dir", str(root / "out")], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in bundled.iterdir()) == before == ["handoff"]
    wheels = list((root / "out").glob("*.whl"))
    assert len(wheels) == 1
    return SimpleNamespace(root=root, repo=repo, bundled=bundled, wheel=wheels[0])


@pytest.fixture(scope="module")
def installed(release):
    """A real install in its own venv; only the dependencies come from this one."""
    venv = release.root / "venv"
    uv = shutil.which("uv")
    subprocess.run([uv, "venv", "--offline", "--python", sys.executable, str(venv)], check=True, capture_output=True)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    subprocess.run([uv, "pip", "install", "--offline", "--no-deps", "--python", str(python), str(release.wheel)],
                   check=True, capture_output=True)
    home = release.root / "home"
    home.mkdir()
    # Without provider CLIs on PATH, startup probes find nothing to run.
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "PATHEXT", "TEMP", "TMP")}
    env.update(PYTHONPATH=sysconfig.get_path("purelib"), HOME=str(home), USERPROFILE=str(home),
               LOCALAPPDATA=str(home / "local"), XDG_DATA_HOME=str(home / "data"),
               PATH=os.path.join(os.environ["SYSTEMROOT"], "System32") if os.name == "nt" else "/usr/bin:/bin")
    return SimpleNamespace(python=python, scripts=scripts, env=env, cwd=home,
                           mas=scripts / ("mas.exe" if os.name == "nt" else "mas"))


def test_failed_release_build_also_cleans_up(release):
    source = release.repo / "docs/contract/project.schema.json"
    original = source.read_bytes()
    source.write_text("{broken", encoding="utf-8")
    try:
        result = subprocess.run([sys.executable, "-B", str(release.repo / "scripts/build_release.py"),
                                 "--skip-frontend-build", "--out-dir", str(release.root / "failed")],
                                capture_output=True, text=True, timeout=120)
    finally:
        source.write_bytes(original)
    assert result.returncode != 0
    assert [p.name for p in release.bundled.iterdir()] == ["handoff"]


def test_build_backend_rejects_bad_staging(release, tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("copied_build_backend", release.repo / "backend/build_backend.py")
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    contract, static = release.bundled / "contract", release.bundled / "static"
    try:
        shutil.copytree(release.repo / "docs/contract", contract, ignore=shutil.ignore_patterns("README.md"))
        monkeypatch.delenv("MAS_ALLOW_UNSTAGED_WHEEL", raising=False)
        with pytest.raises(RuntimeError, match="_bundled/static"):
            backend.build_wheel(tmp_path)
        monkeypatch.setenv("MAS_ALLOW_UNSTAGED_WHEEL", "1")
        backend.build_wheel(tmp_path)
        (contract / "openapi.yaml").write_text("stale", encoding="utf-8")
        with pytest.raises(RuntimeError, match="stale"):
            backend.build_wheel(tmp_path)
        (contract / "openapi.yaml").unlink()
        with pytest.raises(RuntimeError, match="exactly"):
            backend.build_wheel(tmp_path)
        shutil.rmtree(contract)
        static.mkdir()
        (static / "index.html").write_text(INDEX, encoding="utf-8")
        with pytest.raises(RuntimeError, match="assets/app.js"):
            backend.build_wheel(tmp_path)
    finally:
        shutil.rmtree(contract, ignore_errors=True)
        shutil.rmtree(static, ignore_errors=True)


def test_installed_wheel_app_and_call_path(installed):
    code = """
import json, shutil, sys
from pathlib import Path
from fastapi.testclient import TestClient
import mas_backend
from mas_backend.adapters import clean_environment
from mas_backend.app import create_app
from mas_backend.cli import resolve_runtime_paths
from mas_backend.guard_paths import mas_commands
paths = resolve_runtime_paths()
app = create_app(Path(sys.argv[1]), paths.contract_dir, paths.static_dir, capabilities={})
with TestClient(app, base_url="http://127.0.0.1:8790") as client:
    index, asset = client.get("/").text, client.get("/assets/app.js").text
app.state.store.db.close()
print(json.dumps(dict(package=str(Path(mas_backend.__file__).parent), contract=str(paths.contract_dir),
    state=str(paths.state_dir), index=index, asset=asset,
    mas=shutil.which("mas", path=clean_environment()["PATH"]), commands=mas_commands())))
"""
    result = subprocess.run([installed.python, "-c", code, str(installed.cwd / "smoke-state")], env=installed.env,
                            cwd=installed.cwd, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    package = Path(seen["package"])
    assert package.is_relative_to(installed.scripts.parent) and not package.is_relative_to(REPO)
    assert Path(seen["contract"]) == package / "_bundled/contract"
    assert Path(seen["state"]).is_relative_to(installed.cwd)
    assert seen["index"] == INDEX and "console.log" in seen["asset"]
    # A managed child finds this install's `mas`, and the guard rules allow it.
    assert os.path.samefile(seen["mas"], installed.mas)
    assert str(installed.mas) + " call" in seen["commands"]
    call = subprocess.run([seen["mas"], "call", "codex", "--thread", "AGENT-001"], env=installed.env,
                          cwd=installed.cwd, capture_output=True, text=True, timeout=60)
    assert call.returncode == 2 and "MAS_API_URL" in call.stderr


def test_installed_mas_web_attaches_and_stops_cleanly(installed):
    command = [installed.mas, "web", "--no-browser"]
    options = dict(env=installed.env, cwd=installed.cwd, text=True)
    flags = dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else {}
    # A file, not a pipe: a grandchild holding a pipe would block a failing test.
    log = installed.cwd / "web.log"
    with log.open("w") as stream:
        server = subprocess.Popen([*command, "--port", "0"], stdout=stream, stderr=subprocess.STDOUT, **options, **flags)
    try:
        def announced():
            assert server.poll() is None, log.read_text()
            return "http://" in log.read_text() and log.read_text().split("MAS web UI: ")[1].split()[0]

        url = wait_until(announced, 60)
        again = subprocess.run(command, capture_output=True, timeout=60, **options)
        assert again.returncode == 0, again.stderr
        assert url in again.stdout
        assert get(url) == (200, INDEX)
        record = next(installed.cwd.rglob("instance.json"))
        server.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
        server.wait(30)
        assert not record.exists()
        assert (record.parent / "registry.sqlite3").is_file()
    finally:
        if server.poll() is None:
            server.kill()
            server.wait(10)


# --- mas web identity ----------------------------------------------------

@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: urls.append(url) or True)
    monkeypatch.setattr("mas_backend.app.probe_capabilities", lambda: {})
    return urls


@pytest.fixture
def serving(monkeypatch, tmp_path, opened):
    """Run `mas <command>` in a thread, on a real socket, and stop it cleanly."""
    @contextmanager
    def run(command, *options):
        servers, errors = [], []

        class Server(cli.uvicorn.Server):
            def __init__(self, config):
                super().__init__(config)
                servers.append(self)

        def target():
            try:
                cli.main([command, "--port", "0", "--state-dir", str(tmp_path / "state"), *options])
            except BaseException as error:
                errors.append(error)

        monkeypatch.setattr(cli.uvicorn, "Server", Server)
        thread = threading.Thread(target=target)
        thread.start()
        try:
            wait_until(lambda: errors or (servers and servers[0].started))
            assert not errors
            yield json.loads((tmp_path / "state/instance.json").read_text())
        finally:
            if servers:
                servers[0].should_exit = True
            thread.join(20)
        assert not thread.is_alive() and not errors
    return run


def test_health_match_header_needs_the_instance_token(app, client):
    body = {"status": "ok", "api_version": "v1"}

    def probe(value):
        response = client.get("/api/v1/health", headers={} if value is None else {instance.PROBE_HEADER: value})
        assert response.status_code == 200 and response.json() == body
        return response.headers.get(instance.MATCH_HEADER)

    assert probe("anything") is None  # no token configured
    app.state.instance_token = "secret"
    assert [probe(v) for v in (None, "", "secre", "secrets", b"\xff\xfe", "secret")] == [None] * 5 + ["true"]


@pytest.mark.parametrize("command", ["web", "serve"])
def test_web_reopens_the_verified_instance(serving, opened, tmp_path, capsys, command):
    options = ["--no-browser"] if command == "web" else []
    with serving(command, *options) as record:
        assert set(record) == {"pid", "host", "port", "token", "state_dir"}
        assert record["pid"] == os.getpid() and Path(record["state_dir"]) == (tmp_path / "state").resolve()
        url = f"http://127.0.0.1:{record['port']}/"
        again = ["web", "--state-dir", str(tmp_path / "state")]
        cli.main([*again, "--no-browser"])
        assert opened == [] and url in capsys.readouterr().out
        cli.main(again)
        assert opened == [url]
        with pytest.raises(SystemExit) as error:
            cli.main(["serve", "--state-dir", str(tmp_path / "state")])
        assert error.value.code == 2 and "Another MAS service" in capsys.readouterr().err
    assert not (tmp_path / "state/instance.json").exists()


def test_web_rejects_an_unverified_lock_holder(serving, opened, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(instance, "ATTACH_TIMEOUT", 0.3)
    path = tmp_path / "state/instance.json"
    with serving("web", "--no-browser") as record:
        for bad in (dict(record, token="0" * 48), dict(record, host="example.com"), dict(record, port="80"), [], None):
            path.unlink() if bad is None else path.write_text(json.dumps(bad))
            with pytest.raises(SystemExit) as error:
                cli.main(["web", "--state-dir", str(tmp_path / "state")])
            assert error.value.code == 2 and "no verified running MAS instance" in capsys.readouterr().err
    assert opened == []


def test_web_opens_browser_only_once_ready(serving, monkeypatch):
    seen, probes = [], []

    def matches(host, port, token):
        # The first probes report "not ready"; opening then would be a bug.
        probes.append(len(probes) >= 3 and instance.matches(host, port, token))
        return probes[-1]

    def browser(url):
        seen.append((url, list(probes), get(url + "api/v1/health")[0]))

    monkeypatch.setattr(cli, "matches", matches)
    monkeypatch.setattr(cli.webbrowser, "open", browser)
    with serving("web") as record:
        wait_until(lambda: seen)
    assert len(seen) == 1
    url, before, status = seen[0]
    assert url == f"http://127.0.0.1:{record['port']}/" and status == 200
    assert before[:3] == [False] * 3 and before[-1] is True


# --- state import --------------------------------------------------------

@pytest.fixture
def source(tmp_path):
    """State as a crash leaves it: the last commits are only in the WAL."""
    live = Store(tmp_path / "live")
    live.put("note", "one", {"text": "only in the WAL"})
    live.db.commit()
    directory = tmp_path / "source"
    (directory / "backups/preview").mkdir(parents=True)
    (directory / "backups/preview/0").write_bytes(b"original\r\n")
    for name in ("registry.sqlite3", "registry.sqlite3-wal"):
        shutil.copyfile(live.directory / name, directory / name)
    live.db.close()
    assert (directory / "registry.sqlite3-wal").stat().st_size > 0
    return directory


def put(directory, kind, state):
    store = Store(directory)
    store.put(kind, "item", {"state": state})
    store.db.commit()
    store.db.close()


def refused(source, target, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["state-import", "--from", str(source), "--to", str(target)])
    assert error.value.code == 2
    return capsys.readouterr().err


def test_state_import_moves_wal_and_backups(source, tmp_path, monkeypatch, capsys):
    target = tmp_path / "target"
    put(source, "delivery", "awaiting_manual")
    put(source, "resume_window", "closed")
    # --to defaults to the directory the service itself would use.
    monkeypatch.setattr(cli, "resolve_runtime_paths", lambda: SimpleNamespace(state_dir=target))
    cli.main(["state-import", "--from", str(source)])
    marker = json.loads((source / "migrated.json").read_text())
    assert set(marker) == {"migrated_to", "migrated_at"} and Path(marker["migrated_to"]) == target.resolve()
    assert sorted(p.name for p in target.iterdir()) == ["backups", "registry.sqlite3", "service.lock"]
    assert (target / "backups/preview/0").read_bytes() == b"original\r\n"
    store = Store(target)
    assert store.get("note", "one") == {"text": "only in the WAL"}
    store.db.close()
    capsys.readouterr()
    assert "already migrated" in refused(source, tmp_path / "other", capsys)
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("kind,state,message", [
    *[("delivery", state, "active deliveries") for state in ("queued", "dispatching", "running", "uncertain")],
    *[("resume_window", state, "Owner terminal") for state in ("opening", "open", "unknown")],
])
def test_state_import_refuses_live_work(source, tmp_path, capsys, kind, state, message):
    put(source, kind, state)
    assert message in refused(source, tmp_path / "target", capsys)
    assert not (source / "migrated.json").exists()
    assert [p.name for p in (tmp_path / "target").iterdir()] == ["service.lock"]


def test_state_import_refuses_bad_directories(source, tmp_path, capsys):
    target = tmp_path / "target"
    assert "No registry.sqlite3" in refused(tmp_path / "missing", target, capsys)
    assert not (tmp_path / "missing").exists()
    assert "are the same" in refused(source, source, capsys)
    assert "contain each other" in refused(source, source / "backups", capsys)
    for held in (source, target):
        with cli.state_lock(held):
            assert "Another MAS service" in refused(source, target, capsys)
    put(target, "delivery", "completed")
    assert "already contains registry.sqlite3" in refused(source, target, capsys)
    (tmp_path / "corrupt").mkdir()
    (tmp_path / "corrupt/registry.sqlite3").write_bytes(b"not a database" * 100)
    assert "Cannot read source registry" in refused(tmp_path / "corrupt", tmp_path / "fresh", capsys)
    assert not (source / "migrated.json").exists()


def test_state_import_failure_restores_the_source(source, tmp_path, monkeypatch, capsys):
    rename = os.rename

    def fail(old, new):
        if Path(new).name == "registry.sqlite3":
            assert (source / "migrated.json").exists()  # never two usable registries
            assert (target / ".import-pending").is_file()
            raise OSError("disk error")
        rename(old, new)

    monkeypatch.setattr(state_migration.os, "rename", fail)
    target = tmp_path / "target"
    assert "disk error" in refused(source, target, capsys)
    assert not (source / "migrated.json").exists()
    assert [p.name for p in target.iterdir()] == ["service.lock"]
    monkeypatch.undo()
    cli.main(["state-import", "--from", str(source), "--to", str(target)])
    assert (target / "registry.sqlite3").is_file()


@pytest.mark.parametrize("command", ["serve", "web"])
def test_interrupted_state_import_refuses_start(tmp_path, capsys, command, monkeypatch):
    pending = tmp_path / ".import-pending"
    pending.touch()
    monkeypatch.setattr(cli, "create_app", lambda *a, **kw: pytest.fail("opened incomplete state"))
    with pytest.raises(SystemExit) as error:
        cli.main([command, "--state-dir", str(tmp_path), "--port", "0"])
    message = capsys.readouterr().err
    assert error.value.code == 2 and ".import-pending" in message and "retry state-import" in message
    assert pending.exists() and not (tmp_path / "registry.sqlite3").exists()


def test_import_pending_precedes_source_marker(source, tmp_path, monkeypatch, capsys):
    target = tmp_path / "target"
    write = state_migration.atomic_write

    def fail(path, data):
        if path == source / "migrated.json":
            assert (target / ".import-pending").is_file()
            raise OSError("cannot retire source")
        write(path, data)

    monkeypatch.setattr(state_migration, "atomic_write", fail)
    assert "cannot retire source" in refused(source, target, capsys)
    assert not (source / "migrated.json").exists()
    assert [p.name for p in target.iterdir()] == ["service.lock"]


@pytest.mark.parametrize("command", ["serve", "web"])
def test_migrated_directory_refuses_to_start(source, tmp_path, monkeypatch, capsys, command):
    cli.main(["state-import", "--from", str(source), "--to", str(tmp_path / "target")])
    monkeypatch.setattr(cli, "create_app", lambda *a, **kw: pytest.fail("started on migrated state"))
    with pytest.raises(SystemExit) as error:
        cli.main([command, "--state-dir", str(source), "--port", "0"])
    message = capsys.readouterr().err
    assert error.value.code == 2 and "already migrated" in message and str((tmp_path / "target").resolve()) in message
