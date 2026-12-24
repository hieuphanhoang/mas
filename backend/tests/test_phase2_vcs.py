"""Owner-only review endpoints exercised against real, temporary Git repositories."""
import asyncio
import os
from pathlib import Path
import subprocess

import pytest

from conftest import mutate, write_log
from mas_backend import vcs
from mas_backend.common import Problem
from test_api import contract_response

BASE = "/api/v1/projects/mas-self/folders/root/"
ASK = "/projects/mas-self/logs/main/threads/ASK-001"
SRC = "backend/one.txt"


def git(root, *args, check=True):
    env = vcs.git_environment()
    env.update(GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                          cwd=root, env=env, check=check, capture_output=True).stdout.decode().strip()


def initialize(root):
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")


@pytest.fixture
def repo(config, registered):
    root = Path(config["project"]["root"])
    initialize(root)
    (root / "backend").mkdir()
    (root / SRC).write_bytes(b"base\nkeep\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    return root


def get(client, route, *, contract=False, **params):
    response = client.get(BASE + route, params=params)
    assert response.status_code == 200, response.text
    if contract:
        contract_response(response, "/projects/{project_id}/folders/{folder_id}/" + route)
    if route == "vcs/diff":
        assert len(response.content) <= vcs.DIFF_LIMIT
    return response.json()


def diff(client, target="head", **params):
    return get(client, "vcs/diff", target=target, **params)


def review(client, snapshot, key=None):
    rev = client.get("/api/v1" + ASK).json()["metadata"]["revision"]
    body = dict(body="Review accepted", expected_revision=rev, review_snapshot=snapshot)
    return mutate(client, "POST", ASK + "/reply", body, key=key)


def test_status_targets_history_and_content(repo, client):
    (repo / SRC).write_bytes(b"staged\nkeep\n")
    git(repo, "add", SRC)
    (repo / SRC).write_bytes(b"worktree\nkeep\n")
    status = get(client, "vcs/status", contract=True)
    entry, = status["files"]
    assert entry["staged"] and entry["unstaged"]
    assert entry["owner_agent_ids"] == ["codex"]
    assert status["head_sha"] == git(repo, "rev-parse", "HEAD")
    for rev, text in [("HEAD", "base"), ("worktree", "worktree")]:
        file = get(client, "files/content", rev=rev, path=SRC, contract=True)
        assert file["content"] == text + "\nkeep\n"
        assert file["owner_agent_ids"] == ["codex"]
    for target, before, after in [("unstaged", "staged", "worktree"),
                                  ("staged", "base", "staged"), ("head", "base", "worktree")]:
        item, = diff(client, target, context=0, contract=True)["files"]
        assert "-" + before in item["patch"] and "+" + after in item["patch"]
        assert "keep" not in item["patch"]
    git(repo, "commit", "-qm", "second")
    commits = get(client, "vcs/commits", contract=True)["items"]
    assert [c["subject"] for c in commits] == ["second", "initial"]
    assert get(client, "vcs/commits", limit=1)["items"] == commits[:1]
    for commit, expected in zip(commits, ["+staged", "+base"]):
        item, = diff(client, "commit", commit=commit["sha"][:9])["files"]
        assert expected in item["patch"] and "worktree" not in item["patch"]


def test_untracked_binary_lfs_and_rename(repo, client):
    git(repo, "mv", SRC, "backend/new name.txt")
    (repo / "plain").write_bytes(b"one\ntwo")
    (repo / "image").write_bytes(b"\x00\xfe")
    (repo / "pointer").write_bytes(vcs.LFS + b"\noid sha256:" + b"0" * 64 + b"\nsize 123\n")
    for data in (get(client, "vcs/status"), diff(client), diff(client, "unstaged")):
        files = {e["path"]: e for e in data["files"]}
        assert files["image"]["is_binary"] and files["image"]["patch"] is None
        assert files["pointer"]["is_lfs"]
        assert files["plain"]["status"] == "untracked" and not files["plain"]["owner_agent_ids"]
        if "target" in data:
            assert "--- /dev/null" in files["plain"]["patch"]
            assert "+one\n+two\n\\ No newline" in files["plain"]["patch"]
    renamed, = diff(client, "staged", path=SRC)["files"]
    assert renamed["status"] == "renamed" and renamed["old_path"] == SRC
    assert renamed["path"] == "backend/new name.txt"
    assert get(client, "files/content", path="image")["content"] is None
    assert get(client, "files/content", path="pointer")["is_lfs"]


def test_unborn_and_deleted_files(repo, client):
    (repo / SRC).unlink()
    (repo / "backend").rmdir()
    deleted, = diff(client, path=SRC)["files"]
    assert deleted["status"] == "deleted" and "-base" in deleted["patch"]
    assert get(client, "files/content", rev="HEAD", path=SRC)["content"].startswith("base")
    git(repo, "switch", "--orphan", "empty")
    assert get(client, "vcs/commits")["items"] == []
    (repo / "first").write_bytes(b"initial\n")
    git(repo, "add", "first")
    result = diff(client)
    assert result["head_sha"] is None and "+initial" in result["files"][0]["patch"]


def test_conflicted(repo, client):
    git(repo, "switch", "-c", "branch")
    (repo / SRC).write_bytes(b"branch\n")
    git(repo, "commit", "-am", "branch")
    git(repo, "switch", "main")
    (repo / SRC).write_bytes(b"main\n")
    git(repo, "commit", "-am", "main")
    git(repo, "merge", "branch", check=False)
    for result in (get(client, "vcs/status"), diff(client, "unstaged"), diff(client)):
        entry, = result["files"]
        assert entry["status"] == "conflicted"


def test_query_validation_and_owner_boundary(repo, client, app, monkeypatch):
    for params in (dict(target="all"), dict(target="commit"), dict(target="commit", commit="--help"),
                   dict(target="commit", commit="abcdef0"), dict(target="staged", commit="abcdef0"),
                   dict(target="head", context=-1), dict(target="head", context=16)):
        assert client.get(BASE + "vcs/diff", params=params).status_code == 422
    for limit in (0, 51):
        assert client.get(BASE + "vcs/commits", params={"limit": limit}).status_code == 422
    monkeypatch.setattr(app.state.runtime, "authenticate",
                        lambda _: dict(project_id="mas-self", agent_id="codex"))
    for path in ("vcs/status", "vcs/diff?target=head", "vcs/commits", "files/content?path=plain"):
        response = client.get(BASE + path, headers={"Authorization": "Bearer test"})
        assert response.status_code == 403


def test_traversal_and_nonregular(repo, client):
    for path in ("../outside", "backend/../one.txt", "/absolute", "d:/x", "a\\b", ".git/config",
                 "./backend/one.txt", "backend//one.txt", ".", ""):
        for route in ("files/content", "vcs/diff?target=head"):
            assert client.get(BASE + route, params={"path": path}).status_code == 422
    assert client.get(BASE + "files/content?path=backend").status_code == 422
    if hasattr(os, "mkfifo"):
        os.mkfifo(repo / "pipe")
        assert client.get(BASE + "files/content?path=pipe").status_code == 422
    try:
        (repo / "link").symlink_to(repo / SRC)
    except OSError:
        # Windows without symlink privilege still allows directory junctions.
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "link"), str(repo / "backend")],
                       check=True, capture_output=True)
        name = "link/one.txt"
    else:
        name = "link"
    for route in ("files/content", "vcs/diff?target=head"):
        assert client.get(BASE + route, params={"path": name}).status_code == 422


def assert_metadata_only(repo, client, name, *, status=None):
    (repo / "regular.txt").write_bytes(b"still reviewable\n")
    for result in (get(client, "vcs/status", contract=True), diff(client, contract=True)):
        files = {entry["path"]: entry for entry in result["files"]}
        assert result["truncated"] and files[name]["truncated"]
        assert files[name]["patch"] is None
        if status:
            assert files[name]["status"] == status
        if "review_snapshot" in result:
            assert result["review_snapshot"]["digest"] is None
            assert "+still reviewable" in files["regular.txt"]["patch"]
    assert diff(client, path="regular.txt")["review_snapshot"]["digest"]
    response = client.get(BASE + "vcs/diff", params=dict(path=name, target="head"))
    assert response.status_code == 422 and response.json()["code"] == "invalid_path"


def test_staged_symlink_type_change(repo, client):
    # Exercise real Git modes even on Windows without symlink privileges.
    oid = git(repo, "rev-parse", "HEAD:" + SRC)
    git(repo, "update-index", "--cacheinfo", "120000", oid, SRC)
    (repo / SRC).unlink()
    (repo / SRC).write_bytes(b"base\nkeep\n")
    git(repo, "config", "core.symlinks", "false")
    assert_metadata_only(repo, client, SRC, status="type_changed")
    git(repo, "commit", "-qm", "link")
    (repo / SRC).unlink()
    assert_metadata_only(repo, client, SRC, status="deleted")
    assert client.get(BASE + "files/content", params=dict(path=SRC, rev="HEAD")).status_code == 422


def test_worktree_link_does_not_break_folder_review(repo, client, tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("secret outside content")
    try:
        (repo / "link").symlink_to(outside)
    except OSError:
        if os.name != "nt":
            raise
        # Use a tracked file replaced by a junction when symlinks are disabled.
        (repo / "link").touch()
        git(repo, "add", "link")
        git(repo, "commit", "-qm", "ordinary file")
        (repo / "link").unlink()
        directory = tmp_path / "other"
        directory.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "link"), str(directory)],
                       check=True, capture_output=True)
    assert_metadata_only(repo, client, "link")
    assert client.get(BASE + "files/content?path=link").status_code == 422
    assert "secret outside content" not in str(diff(client))


def test_dirty_gitlink_does_not_break_folder_review(repo, client):
    sub = repo / "nested"
    sub.mkdir()
    initialize(sub)
    git(sub, "commit", "--allow-empty", "-qm", "first")
    git(repo, "add", "nested")
    git(repo, "commit", "-qm", "gitlink")
    git(sub, "commit", "--allow-empty", "-qm", "second")
    (sub / "private").write_bytes(b"untracked submodule content")
    assert_metadata_only(repo, client, "nested")
    assert client.get(BASE + "files/content?path=nested").status_code == 422
    git(repo, "add", "nested")
    assert_metadata_only(repo, client, "nested")
    assert diff(client, "staged")["files"][0]["patch"] is None
    git(repo, "commit", "-qm", "move gitlink")
    historical = diff(client, "commit", commit=git(repo, "rev-parse", "HEAD"))
    assert historical["truncated"] and historical["review_snapshot"]["digest"] is None


def test_filters_fsmonitor_and_crlf(repo, client, monkeypatch):
    git(repo, "config", "core.autocrlf", "true")
    git(repo, "config", "core.eol", "crlf")
    (repo / ".git/info/attributes").write_bytes(b"*.txt filter=Trick.foo diff=evil\n")
    marker = "echo executed > executed.txt"
    for key in ("filter.Trick.foo.clean", "filter.Trick.foo.smudge", "filter.Trick.foo.process",
                "diff.evil.textconv", "diff.evil.command", "diff.external", "core.fsmonitor"):
        git(repo, "config", key, marker)
    git(repo, "config", "filter.Trick.foo.required", "true")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", marker)
    monkeypatch.setenv("GIT_DIR", str(repo / "nonexistent"))
    (repo / SRC).write_bytes(b"base\r\nkeep\r\n")
    assert SRC not in [f["path"] for f in get(client, "vcs/status")["files"]]
    (repo / SRC).write_bytes(b"edited\r\nkeep\r\n")
    item, = diff(client, path=SRC)["files"]
    assert "+edited" in item["patch"] and "-keep" not in item["patch"]
    assert not (repo / "executed.txt").exists()


def test_parent_repo_linked_worktree_and_literal_paths(tmp_path, config, client):
    root = Path(config["project"]["root"])
    initialize(root)
    (root / "outside").write_bytes(b"keep secret")
    git(root, "add", ".")
    git(root, "commit", "-m", "outside only")
    linked = tmp_path / "linked"
    git(root, "worktree", "add", "-b", "linked", str(linked))
    sub = linked / "[sub]"
    sub.mkdir()
    file = sub / "[abc].txt"
    file.write_bytes(b"inside\n")
    git(linked, "add", ".")
    git(linked, "commit", "-m", "inside")
    (linked / "outside").write_bytes(b"private\n")
    file.write_bytes(b"changed\n")
    (sub / "a.txt").write_bytes(b"untracked\n")
    config["project"]["root"] = config["folders"][0]["path"] = sub.as_posix()
    assert mutate(client, "POST", "/projects", config).status_code == 201
    for result in (get(client, "vcs/status"), diff(client)):
        assert sorted(e["path"] for e in result["files"]) == ["[abc].txt", "a.txt"]
        assert "outside" not in str(result) and "[sub]" not in str(result)
    one, = diff(client, path=file.name)["files"]
    assert "+changed" in one["patch"]
    assert get(client, "files/content", rev="HEAD", path=file.name)["content"] == "inside\n"
    commit, = get(client, "vcs/commits")["items"]
    assert commit["subject"] == "inside"
    historical, = diff(client, "commit", commit=commit["sha"])["files"]
    assert historical["path"] == file.name and "[sub]" not in historical["patch"]


def test_review_ignores_logs_and_other_files_and_replays(repo, config, client):
    log = write_log(config)
    (repo / SRC).write_bytes(b"approved\n")
    (repo / "unrelated").write_text("one")
    snapshot = diff(client, path=SRC)["review_snapshot"]
    assert snapshot["files"] == [SRC] and len(snapshot["digest"]) == 64
    (log / "INDEX.md").write_text((log / "INDEX.md").read_text() + "\nlog activity\n")
    (repo / "unrelated").write_text("two")
    assert diff(client, path=SRC)["review_snapshot"] == snapshot
    assert set(diff(client)["review_snapshot"]["files"]) == {SRC, "unrelated"}
    rev = client.get("/api/v1" + ASK).json()["metadata"]["revision"]
    body = dict(body="Review accepted", expected_revision=rev, review_snapshot=snapshot)
    response = mutate(client, "POST", ASK + "/reply", body, key="snapshot-key")
    assert response.status_code == 201, response.text
    (repo / SRC).write_bytes(b"drift\n")
    assert mutate(client, "POST", ASK + "/reply", body, key="snapshot-key").json() == response.json()
    assert (log / "threads/ASK-001-test.md").read_text().count("Review accepted") == 1


@pytest.mark.parametrize("change", ["contents", "index", "head"])
def test_review_drift_no_append(repo, config, client, change):
    log = write_log(config)
    (repo / SRC).write_bytes(b"review\n")
    snapshot = diff(client)["review_snapshot"]
    if change == "contents":
        (repo / SRC).write_bytes(b"edited\n")
    elif change == "index":
        git(repo, "add", SRC)
    else:
        git(repo, "commit", "--allow-empty", "-m", "new HEAD")
    response = review(client, snapshot)
    assert response.status_code == 409 and response.json()["code"] == "snapshot_changed"
    assert "Review accepted" not in (log / "threads/ASK-001-test.md").read_text()


def test_bounded_content_patches_and_invalid_approval(repo, config, client):
    write_log(config)
    (repo / SRC).write_bytes(b"a" * (vcs.CONTENT_LIMIT + 1))
    git(repo, "commit", "-am", "large")
    for rev in ("worktree", "HEAD"):
        result = get(client, "files/content", path=SRC, rev=rev)
        assert result["truncated"] and len(result["content"]) == vcs.CONTENT_LIMIT
    (repo / SRC).write_bytes(b"b" * (vcs.PATCH_LIMIT + 1))
    for n in range(5):
        (repo / str(n)).write_bytes(b"x" * (vcs.PATCH_LIMIT - 128))
    result = diff(client)
    assert result["truncated"] and any(f["truncated"] for f in result["files"])
    for file in result["files"]:
        assert len((file["patch"] or "").encode()) <= vcs.PATCH_LIMIT
    snapshot = result["review_snapshot"]
    assert snapshot["digest"] is None
    assert review(client, snapshot).status_code == 422
    assert review(client, dict(snapshot, digest="0" * 64, files=[".handoff/INDEX.md"])).status_code == 422
    del snapshot["digest"]
    assert review(client, snapshot).status_code == 422


def test_binary_utf8_boundary_and_escaped_diff_size(repo, client):
    (repo / "invalid").write_bytes(b"\xff" * 200)
    assert get(client, "files/content", path="invalid")["is_binary"]
    assert diff(client, path="invalid")["files"][0]["patch"] is None
    (repo / "unicode").write_bytes(b"a" * (vcs.CONTENT_LIMIT - 1) + "界".encode())
    content = get(client, "files/content", path="unicode")
    assert content["truncated"] and len(content["content"].encode()) == vcs.CONTENT_LIMIT - 1
    # Control bytes expand to six bytes per character in JSON.
    (repo / "escaped").write_bytes(b"\x01" * 200000)
    result = diff(client, path="escaped")
    assert result["truncated"] and result["review_snapshot"]["digest"] is None


def test_registered_nested_log_and_unborn_snapshot(config, client):
    root = Path(config["project"]["root"])
    initialize(root)
    nested = root / "nested"
    (nested / ".handoff").mkdir(parents=True)
    config["folders"].append(dict(id="nested", path=nested.as_posix()))
    config["logs"].append(dict(id="second", folder_id="nested", relative_path=".handoff", members=[]))
    assert mutate(client, "POST", "/projects", config).status_code == 201
    write_log(config)
    (root / "file").write_text("review")
    log = nested / ".handoff/INDEX.md"
    log.write_text("first")
    snapshot = diff(client)["review_snapshot"]
    assert snapshot["files"] == ["file"] and snapshot["head_sha"] is None
    log.write_text("another log write")
    assert review(client, snapshot).status_code == 201


def test_subprocess_timeout_kills_git(repo, monkeypatch):
    monkeypatch.setattr(vcs, "GIT_TIMEOUT", 0.5)
    original = asyncio.create_subprocess_exec
    processes = []

    async def sleeping(*args, **kwargs):
        import sys
        process = await original(sys.executable, "-c", "import time; time.sleep(10)", **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", sleeping)
    with pytest.raises(Problem, match="deadline"):
        asyncio.run(vcs.execute(repo, vcs.git_environment(), ["status"], 1024))
    assert processes[0].returncode is not None
