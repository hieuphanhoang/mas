"""Build the Node-free release wheel: backend, API contract and built web UI.

    uv run --no-project scripts/build_release.py [--skip-frontend-build] [--out-dir DIR]

Standard library only. The staged copies under backend/src/mas_backend/_bundled/
are build output: they are replaced on every run and removed afterwards.
"""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import zipfile

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
SRC = BACKEND / "src"
BUNDLED = SRC / "mas_backend" / "_bundled"
DIST = REPO / "frontend" / "dist"
STAGED = (BUNDLED / "contract", BUNDLED / "static")


def load_build_backend():
    spec = importlib.util.spec_from_file_location("mas_build_backend", BACKEND / "build_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tool(name):
    # which() also finds npm.cmd, which Windows cannot start by its bare name.
    path = shutil.which(name)
    if path is None:
        raise RuntimeError(f"{name} was not found on PATH.")
    return path


def unstage():
    for directory in STAGED:
        if directory.exists():
            shutil.rmtree(directory)


def stage(contract_files):
    unstage()
    contract, static = STAGED
    contract.mkdir()
    for name in contract_files:
        shutil.copyfile(REPO / "docs" / "contract" / name, contract / name)
    shutil.copytree(DIST, static)


def check_wheel(wheel):
    """The built wheel must carry every staged file, byte for byte."""
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for directory in STAGED:
            for path in directory.rglob("*"):
                name = path.relative_to(SRC).as_posix()
                if path.is_file() and (name not in names or archive.read(name) != path.read_bytes()):
                    raise RuntimeError(f"Built wheel is missing or altered {name}")


def build(out_dir, skip_frontend_build=False, keep_staged=False):
    backend = load_build_backend()
    backend._verify_bundled_handoff(SRC)
    uv = os.environ.get("UV") or tool("uv")
    if not skip_frontend_build:
        subprocess.run([tool("npm"), "--prefix", str(REPO / "frontend"), "run", "build"], cwd=REPO, check=True)
    if not (DIST / "index.html").is_file():
        raise RuntimeError(f"No built web UI in {DIST}; run without --skip-frontend-build.")
    try:
        stage(backend.CONTRACT_FILES)
        backend._verify_staged_release(SRC)
        subprocess.run([uv, "build", "--project", str(BACKEND), "--wheel", "--out-dir", str(out_dir), str(BACKEND)],
                       cwd=REPO, check=True)
        project = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        wheel = out_dir / f"{project['name'].replace('-', '_')}-{project['version']}-py3-none-any.whl"
        check_wheel(wheel)
        return wheel
    finally:
        if not keep_staged:
            unstage()


def main():
    parser = argparse.ArgumentParser(description="Build the MAS release wheel with the web UI bundled.")
    parser.add_argument("--skip-frontend-build", action="store_true", help="Use the existing frontend/dist")
    parser.add_argument("--out-dir", type=Path, default=REPO / "dist", help="Wheel destination (default: dist/)")
    parser.add_argument("--keep-staged", action="store_true", help="Leave _bundled/contract and _bundled/static in place")
    args = parser.parse_args()
    try:
        wheel = build(args.out_dir.resolve(), args.skip_frontend_build, args.keep_staged)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Release build failed: {error}")
    print(f"Built {wheel}")


if __name__ == "__main__":
    main()
