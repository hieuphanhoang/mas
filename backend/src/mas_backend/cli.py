import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import signal
import socket
import sys
import threading
import webbrowser

import uvicorn

from .app import create_app
from .common import Problem, token
from .instance import (StateLocked, base_url, clear_instance, matches, state_lock, wait_for_running,
                       write_instance)
from .state_migration import check_state_directory, import_state

PACKAGE = Path(__file__).resolve().parent
# An installed package can sit closer to the filesystem root than a checkout.
REPO = PACKAGE.parents[min(2, len(PACKAGE.parents) - 1)]


@dataclass(frozen=True)
class RuntimePaths:
    settings: Path
    state_dir: Path
    contract_dir: Path
    static_dir: Path


def resolve_runtime_paths(platform=None, env=None, home=None, repo_root=None):
    """Defaults for the four path options: repo-relative in a checkout, else
    bundled assets plus the OS per-user config and data directories."""
    repo = REPO if repo_root is None else Path(repo_root)
    if (repo / "docs/contract/openapi.yaml").is_file():
        return RuntimePaths(repo / "backend/dev.settings.json", repo / "backend/state",
                            repo / "docs/contract", repo / "frontend/dist")
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env

    def base(variable, *fallback):
        value = env.get(variable) if variable else None
        # The XDG specification says to ignore relative values.
        if value and (Path(value).is_absolute() or PurePosixPath(value).is_absolute()):
            return Path(value) / "mas"
        return (Path.home() if home is None else Path(home)).joinpath(*fallback, "mas")

    if platform == "win32":
        config = data = base("LOCALAPPDATA", "AppData", "Local")
    elif platform == "darwin":
        config = data = base(None, "Library", "Application Support")
    else:
        config = base("XDG_CONFIG_HOME", ".config")
        data = base("XDG_DATA_HOME", ".local", "share")
    bundled = Path(__file__).with_name("_bundled")
    return RuntimePaths(config / "settings.json", data / "state", bundled / "contract", bundled / "static")


def bind_loopback_socket(host: str, port: int) -> socket.socket:
    """Bind the loopback TCP listener before starting FastAPI lifespan/queue pump."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(128)
        sock.setblocking(False)
        return sock
    except OSError:
        sock.close()
        raise


def load_registration(path):
    """Resolve relative project/folder paths against the registration JSON file."""
    path = path.absolute()
    config = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(config, dict):
        folders = config.get("folders", [])
        fields = [(config.get("project"), "root")]
        if isinstance(folders, list):
            fields.extend((folder, "path") for folder in folders)
        for item, key in fields:
            if isinstance(item, dict) and isinstance(item.get(key), str):
                value = PureWindowsPath(item[key])
                if item[key] and not value.anchor:
                    # Collapse dot segments without hiding junctions from local_directory.
                    item[key] = Path(os.path.normpath(path.parent / value)).as_posix()
    return config


def add_service_arguments(parser):
    note = " (default: repo path in a checkout, otherwise "
    parser.add_argument("--host", choices=["127.0.0.1", "::1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--settings", type=Path, help="Optional settings JSON" + note + "the user config directory)")
    parser.add_argument("--state-dir", type=Path, help="Registry and backups" + note + "the user data directory)")
    parser.add_argument("--contract-dir", type=Path, help="API contract" + note + "bundled)")
    parser.add_argument("--static-dir", type=Path, help="Built web UI" + note + "bundled)")
    adapter_mode = parser.add_mutually_exclusive_group()
    adapter_mode.add_argument("--fake-adapter", action="store_true", help="Enable simulated runs; never invokes provider CLIs")
    adapter_mode.add_argument("--real-adapters", action="store_true", help="Enable real Claude/Codex managed turns; model calls require Owner authorization")


@contextmanager
def clean_termination():
    """Uvicorn re-raises its stop signal after shutdown. Unwind on it, so the
    registry closes and instance.json is removed, instead of dying."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    signals = [getattr(signal, name) for name in ("SIGTERM", "SIGBREAK") if hasattr(signal, name)]
    previous = {signum: signal.signal(signum, stop) for signum in signals}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def open_when_ready(host, port, instance_token, stopped):
    while not stopped.wait(0.1):
        if matches(host, port, instance_token):
            webbrowser.open(base_url(host, port) + "/")
            return


def run_service(args, origins):
    """Own the state directory until shutdown. No reload/workers: one registry
    owner, so a second process on this directory is rejected by the OS lock."""
    state_dir = args.state_dir.resolve()
    with state_lock(state_dir):
        check_state_directory(state_dir)
        clear_instance(state_dir)  # left behind by a crash
        sock = bind_loopback_socket(args.host, args.port)
        stopped = threading.Event()
        try:
            port = sock.getsockname()[1]
            app = create_app(state_dir, args.contract_dir.resolve(), args.static_dir.resolve(), origins,
                             fake_adapter=args.fake_adapter, real_adapters=args.real_adapters)
            url = base_url(args.host, port)
            app.state.runtime.api_url = url + "/api/v1"
            app.state.instance_token = token()
            try:
                if getattr(args, "register", None):
                    config = app.state.validator.validate(load_registration(args.register))
                    record = app.state.store.register(config, first_run=True)
                    app.state.store.db.commit()
                    print(f"Registered {record['config']['project']['id']}: {record['scaffold_state']} (no apply)")
                write_instance(state_dir, args.host, port, app.state.instance_token)
                if args.command == "web":
                    print(f"MAS web UI: {url}/ (Ctrl+C to stop)", flush=True)
                    if not args.no_browser:
                        threading.Thread(target=open_when_ready, daemon=True,
                                         args=(args.host, port, app.state.instance_token, stopped)).start()
                server_cfg = uvicorn.Config(app, host=args.host, port=port, workers=1,
                                            access_log=False, proxy_headers=False)
                with clean_termination():
                    asyncio.run(uvicorn.Server(server_cfg).serve(sockets=[sock]))
            finally:
                stopped.set()
                app.state.store.db.close()
        finally:
            clear_instance(state_dir)
            sock.close()


def attach(args):
    """Reuse the running service, but only if it proves it holds this lock."""
    state_dir = args.state_dir.resolve()
    url = wait_for_running(state_dir)
    if url is None:
        raise ValueError(f"State directory {state_dir} is locked by another process, but no verified running MAS "
                         "instance answered for it, so nothing was opened. Stop that process, or choose another "
                         "--state-dir and --port.")
    print(f"MAS is already running: {url} (options given now do not change it)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mas", description="Single-process loopback MAS backend")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run the service")
    add_service_arguments(serve)
    serve.add_argument("--register", type=Path, help="Register fixture on first run, preserving any existing draft; relative project/folder paths are based on the JSON file")
    web = sub.add_parser("web", help="Open the web UI, starting the service if it is not already running")
    add_service_arguments(web)
    web.add_argument("--no-browser", action="store_true", help="Print the URL without opening a browser")
    importer = sub.add_parser("state-import", help="Move the state of a stopped MAS into a new state directory")
    importer.add_argument("--from", dest="source", type=Path, required=True, metavar="SOURCE_DIR")
    importer.add_argument("--to", dest="target", type=Path, metavar="TARGET_DIR",
                          help="Default: the state directory that serve and web use")
    smoke = sub.add_parser("smoke-adapters", help="Four live CLI turns; requires explicit Owner approval")
    smoke.add_argument("--workspace", type=Path, required=True)
    smoke.add_argument("--claude-model", default="claude-opus-5-5")
    smoke.add_argument("--codex-model", default="gpt-6-astra")
    smoke.add_argument("--turn-timeout", type=int, default=120)
    smoke.add_argument("--harness", choices=["both", "claude", "codex"], default="both")
    smoke.add_argument("--plan", action="store_true", help="Print the procedure without probes, writes or model calls")
    call = sub.add_parser("call", help="Queue a call using the current agent run's scoped credentials")
    call.add_argument("agent")
    call.add_argument("--thread", required=True)
    call.add_argument("--log")
    call.add_argument("--note", default="")
    args = parser.parse_args(argv)
    try:
        if args.command == "call":
            from .agent_cli import call as agent_call
            print(json.dumps(agent_call(args.agent, args.thread, args.log, args.note), ensure_ascii=False))
            return
        if args.command == "smoke-adapters":
            from .smoke import plan, run_smoke
            models = dict(claude=args.claude_model, codex=args.codex_model)
            if args.harness != "both":
                models = {args.harness: models[args.harness]}
            if args.turn_timeout < 1 or any(not value or value.startswith("-") for value in models.values()):
                parser.error("Explicit model values and a positive timeout are required.")
            if args.plan:
                print(json.dumps(plan(models, args.workspace), indent=2))
            else:
                receipts = asyncio.run(run_smoke(args.workspace.resolve(), models, args.turn_timeout))
                print(f"Completed {len(receipts)} smoke turns; receipt: {args.workspace / 'smoke-receipt.json'}")
            return
        paths = resolve_runtime_paths()
        if args.command == "state-import":
            result = import_state(args.source, args.target or paths.state_dir)
            print(f"Migrated {result['migrated_from']} to {result['migrated_to']}")
            return
        for name, default in vars(paths).items():
            if getattr(args, name) is None:
                setattr(args, name, default)
        settings = json.loads(args.settings.read_text(encoding="utf-8")) if args.settings.is_file() else {}
        if not isinstance(settings, dict) or set(settings) - {"dev_allowed_origins"}:
            parser.error("Settings support only dev_allowed_origins.")
        origins = settings.get("dev_allowed_origins", [])
        if not isinstance(origins, list) or any(not isinstance(o, str) for o in origins):
            parser.error("dev_allowed_origins must be a list of origins.")
        try:
            run_service(args, origins)
        except StateLocked:
            if args.command != "web":
                raise
            attach(args)
        except KeyboardInterrupt:
            raise SystemExit(130) from None
    except (OSError, ValueError, Problem) as error:
        parser.error(str(error))
