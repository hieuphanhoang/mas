"""MAS-only PEP 517 wheel build using the standard library.

An editable install points at src; a normal wheel contains the package. This
keeps the approved dependency set unchanged. No downloads or external commands.
"""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).parent
CONTRACT_FILES = ("openapi.yaml", "project.schema.json", "events.schema.json")


def _handoff_bytes(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def _verify_bundled_handoff(src_root: Path):
    handoff_dir = src_root / "mas_backend" / "_bundled" / "handoff"
    manifest_path = handoff_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"Missing bundled handoff manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest.get("files", {}).items():
        target = handoff_dir / name
        if not target.is_file():
            raise RuntimeError(f"Missing bundled handoff asset: {target}")
        actual = hashlib.sha256(_handoff_bytes(target)).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Bundled handoff SHA256 mismatch for {name}: {actual} != {expected}")


def _verify_staged_release(src_root: Path, *, required=True):
    """Check the assets scripts/build_release.py stages; a dev checkout has none."""
    bundled = src_root / "mas_backend" / "_bundled"
    contract = bundled / "contract"
    static = bundled / "static"
    if required and not (contract.is_dir() and static.is_dir()):
        raise RuntimeError("Release wheels require staged _bundled/contract and _bundled/static. "
                           "Run scripts/build_release.py or set MAS_ALLOW_UNSTAGED_WHEEL=1 "
                           "for a development-only wheel.")
    if contract.exists():
        found = {p.relative_to(contract).as_posix() for p in contract.rglob("*") if p.is_file()}
        if found != set(CONTRACT_FILES):
            raise RuntimeError(f"Staged contract must contain exactly {sorted(CONTRACT_FILES)}, found {sorted(found)}")
        for name in CONTRACT_FILES:
            data = (contract / name).read_bytes()
            if name.endswith(".json"):
                json.loads(data)
            source = ROOT.parent / "docs" / "contract" / name
            if source.is_file() and source.read_bytes() != data:
                raise RuntimeError(f"Staged contract is stale: {name} differs from {source}")
    if static.exists():
        index = static / "index.html"
        if not index.is_file():
            raise RuntimeError(f"Staged web UI has no index.html: {static}")
        for asset in re.findall(r'(?:src|href)="/(assets/[^"?#]+)"', index.read_text(encoding="utf-8")):
            if not (static / asset).is_file():
                raise RuntimeError(f"Staged web UI is missing {asset}")


def _package_files(src_root: Path):
    for path in sorted(src_root.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
            continue
        yield path


def _build(wheel_directory, editable=False):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    name = project["name"].replace("-", "_")
    version = project["version"]
    info = f"{name}-{version}.dist-info"
    metadata = (f"Metadata-Version: 2.3\nName: {project['name']}\nVersion: {version}\n"
                f"Requires-Python: {project['requires-python']}\n")
    metadata += "".join(f"Requires-Dist: {dep}\n" for dep in project["dependencies"])
    files = {
        f"{info}/METADATA": metadata.encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: mas-stdlib\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": b"[console_scripts]\nmas = mas_backend.cli:main\n",
    }
    _verify_bundled_handoff(ROOT / "src")
    if editable:
        files["mas_backend.pth"] = (str(ROOT / "src") + "\n").encode()
    else:
        _verify_staged_release(ROOT / "src", required=os.getenv("MAS_ALLOW_UNSTAGED_WHEEL") != "1")
        for path in _package_files(ROOT / "src"):
            member = path.relative_to(ROOT / "src").as_posix()
            files[member] = _handoff_bytes(path) if member.startswith("mas_backend/_bundled/handoff/") else path.read_bytes()
    rows = []
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append((path, f"sha256={digest}", len(data)))
    rows.append((f"{info}/RECORD", "", ""))
    output = io.StringIO(newline="")
    csv.writer(output).writerows(rows)
    files[f"{info}/RECORD"] = output.getvalue().encode()
    filename = f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(Path(wheel_directory) / filename, "w", zipfile.ZIP_DEFLATED) as wheel:
        for path, data in sorted(files.items()):
            wheel.writestr(path, data)
    return filename


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    return _build(wheel_directory)


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    return _build(wheel_directory, editable=True)


def build_sdist(sdist_directory, config_settings=None):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    name = project["name"].replace("-", "_")
    version = project["version"]
    _verify_bundled_handoff(ROOT / "src")
    _verify_staged_release(ROOT / "src", required=False)
    prefix = f"{name}-{version}"
    filename = f"{prefix}.tar.gz"
    metadata = (f"Metadata-Version: 2.3\nName: {project['name']}\nVersion: {version}\n"
                f"Requires-Python: {project['requires-python']}\n")
    metadata += "".join(f"Requires-Dist: {dep}\n" for dep in project["dependencies"])
    with tarfile.open(Path(sdist_directory) / filename, "w:gz") as tar:
        pkg_info = metadata.encode("utf-8")
        info = tarfile.TarInfo(f"{prefix}/PKG-INFO")
        info.size = len(pkg_info)
        tar.addfile(info, io.BytesIO(pkg_info))
        for rel in ("pyproject.toml", "build_backend.py"):
            tar.add(ROOT / rel, arcname=f"{prefix}/{rel}")
        for path in _package_files(ROOT / "src"):
            member = path.relative_to(ROOT).as_posix()
            arcname = f"{prefix}/{member}"
            if member.startswith("src/mas_backend/_bundled/handoff/"):
                data = _handoff_bytes(path)
                info = tar.gettarinfo(str(path), arcname)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.add(path, arcname=arcname)
    return filename
