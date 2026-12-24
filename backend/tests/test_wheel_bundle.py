"""Wheel and sdist bundling smoke tests (outside-checkout verification)."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tarfile
import zipfile

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _load_build_backend():
    spec = importlib.util.spec_from_file_location("mas_build_backend", BACKEND_ROOT / "build_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wheel_contains_verified_bundled_handoff_assets(tmp_path):
    bb = _load_build_backend()
    whl_name = bb.build_wheel(tmp_path)
    whl_path = tmp_path / whl_name
    assert whl_path.is_file()
    extract_dir = tmp_path / "site-packages"
    with zipfile.ZipFile(whl_path) as zf:
        zf.extractall(extract_dir)
    handoff_dir = extract_dir / "mas_backend" / "_bundled" / "handoff"
    manifest = json.loads((handoff_dir / "manifest.json").read_text(encoding="utf-8"))
    expected_names = {
        "PROTOCOL.md",
        "INDEX.template.md",
        "ROSTER.template.md",
        "CONTRIBUTING.template.md",
        "handoff.py",
        "test_handoff.py",
    }
    assert set(manifest["files"]) == expected_names
    for name, expected_sha in manifest["files"].items():
        data = (handoff_dir / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected_sha


def test_sdist_contains_build_backend_and_bundled_assets(tmp_path):
    bb = _load_build_backend()
    sdist_name = bb.build_sdist(tmp_path)
    sdist_path = tmp_path / sdist_name
    assert sdist_path.is_file()
    with tarfile.open(sdist_path, "r:gz") as tf:
        names = set(tf.getnames())
    assert any(n.endswith("/build_backend.py") for n in names)
    assert any(n.endswith("/src/mas_backend/_bundled/handoff/manifest.json") for n in names)
    assert any(n.endswith("/src/mas_backend/_bundled/handoff/handoff.py") for n in names)
