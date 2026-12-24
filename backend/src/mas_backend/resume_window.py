"""Interactive harness arguments and compatibility imports for Windows callers."""
import json
import os
import shutil
import subprocess

from .adapters import AdapterError, clean_environment, valid_session
from .common import Problem
from .opencode import launch_environment
from .platform.terminal_posix import Posix
from .platform.terminal_windows import Windows, launch, literal, powershell, script


def supported():
    return powershell().is_file() if os.name == "nt" else bool(shutil.which("tmux"))


def backend(store):
    if os.name == "nt":
        return Windows(store, lambda *args: launch(*args))
    return Posix(store)


def arguments(adapter, agent, session_id, cwd, owned_paths, handoff_paths, *, state_dir=None):
    harness = agent["harness"]
    if not valid_session(harness, session_id):
        raise Problem(409, "uncertain", "Stored session ID cannot be resumed safely.")
    try:
        args = adapter.argv(agent["model"], session_id, agent.get("effort"),
                            permission_profile=agent["permission_profile"],
                            owned_paths=owned_paths, handoff_paths=handoff_paths, cwd=cwd, state_dir=state_dir)
    except AdapterError as error:
        raise Problem(422, "unsupported_configuration", str(error))
    if harness == "claude":
        for flag, size in (("--print", 1), ("--verbose", 1), ("--output-format", 2)):
            index = args.index(flag, len(adapter.command))
            del args[index:index + size]
    elif harness == "codex":
        del args[len(adapter.command)]  # exec
        args.remove("--json")
        args.remove("--skip-git-repo-check")
        args.pop()  # stdin prompt marker
        args += ["-C", str(cwd)]
    elif harness == "opencode":
        del args[len(adapter.command)]  # run -> interactive TUI
        index = args.index("--format", len(adapter.command))
        del args[index:index + 2]
        if agent.get("effort"):
            index = args.index("--variant", len(adapter.command))
            del args[index:index + 2]
    else:
        raise Problem(422, "unsupported_capability", "Harness has no interactive resume.")

    env = clean_environment(dict(UV_CACHE_DIR=str(cwd / ".agents/mas/uv-cache"), UV_OFFLINE="true"))
    if harness == "opencode":
        try:
            settings = launch_environment(agent["model"], agent["permission_profile"], env,
                cwd=cwd, owned_paths=owned_paths, handoff_paths=handoff_paths)
        except ValueError as error:
            raise Problem(422, "unsupported_configuration", str(error))
        if agent.get("effort"):
            # The TUI has no --variant flag; the agent config selects it.
            config = json.loads(settings["OPENCODE_CONFIG_CONTENT"])
            config["agent"]["mas"].update(model=agent["model"], variant=agent["effort"])
            settings["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        env.update(settings)
    return args, env


def prepare(adapter, agent, session_id, cwd, owned_paths, handoff_paths, *, state_dir=None):
    """Legacy copy command with generated, nonsecret OpenCode settings."""
    args, env = arguments(adapter, agent, session_id, cwd, owned_paths, handoff_paths, state_dir=state_dir)
    settings = [f"$env:{key} = {literal(value)}" for key, value in env.items() if key.startswith("OPENCODE_")]
    return "; ".join([*settings, script(args, cwd)]), env
