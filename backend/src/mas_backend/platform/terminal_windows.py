"""PowerShell consoles owned by the user. Only the process handle is observed."""
import base64
import os
from pathlib import Path
import shutil
import subprocess

from .base import TerminalBackend


def powershell():
    pwsh = shutil.which("pwsh.exe")
    if pwsh:
        return Path(pwsh)
    return Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def literal(value):
    # PowerShell treats smart single quotes as delimiters too.
    return "'" + "".join(c * 2 if c in "'\u2018\u2019\u201a\u201b" else c for c in str(value)) + "'"


def script(args, cwd):
    return "; ".join(["$ErrorActionPreference = 'Stop'", "Set-Location -LiteralPath " + literal(cwd),
                      "& " + " ".join(literal(arg) for arg in args)])


def launch(command, env, cwd):
    return subprocess.Popen(
        [str(powershell()), "-NoLogo", "-NoProfile", "-NoExit", "-EncodedCommand",
         base64.b64encode(command.encode("utf-16le")).decode("ascii")],
        cwd=cwd, env=env, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10),
    )


class Windows(TerminalBackend):
    def __init__(self, store, launcher=launch):
        super().__init__(store)
        self.launcher = launcher

    def spawn(self, args, env, cwd):
        command = script(args, cwd)
        process = self.launcher(command, env, cwd)
        return process, {}, dict(command=command, terminal_kind="window", attach_command=None)
