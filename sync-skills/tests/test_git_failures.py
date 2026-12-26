"""Regression tests for git failure detection in sync-skills.

Bug fixed: pull/commit/push ran with check=False, so run_cmd never returned
None and failures were reported as success ("Pushed to GitHub.").
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "sync_skills.py"
spec = importlib.util.spec_from_file_location("sync_skills", MODULE)
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """A clone of a local bare remote with one commit on main."""
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    remote, local = tmp_path / "remote.git", tmp_path / "local"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    git(tmp_path, "clone", str(remote), str(local))
    git(local, "checkout", "-B", "main")
    (local / "a.txt").write_text("one")
    git(local, "add", ".")
    git(local, "commit", "-m", "init")
    git(local, "push", "origin", "main")
    monkeypatch.setattr(ss, "REPO_LOCAL", local)
    return local


def break_remote(clone):
    (clone.parent / "remote.git").rename(clone.parent / "gone.git")


def restore_remote(clone):
    (clone.parent / "gone.git").rename(clone.parent / "remote.git")


def test_pull_succeeds_with_reachable_remote(clone):
    assert ss.clone_or_pull_repo() is True


def test_failed_pull_aborts(clone):
    break_remote(clone)
    assert ss.clone_or_pull_repo() is False


def test_failed_commit_is_reported(clone):
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (clone / "a.txt").write_text("two")
    assert ss.commit_and_push("update", clone) is False


def test_failed_push_is_reported_then_retried(clone, capsys):
    (clone / "a.txt").write_text("two")
    break_remote(clone)
    assert ss.commit_and_push("update", clone) is False
    assert "Pushed to GitHub." not in capsys.readouterr().out

    restore_remote(clone)
    assert ss.commit_and_push("update", clone) is True
    assert git(clone.parent / "remote.git", "rev-parse", "main") == git(clone, "rev-parse", "HEAD")


def test_no_changes_is_not_a_failure(clone):
    assert ss.commit_and_push("update", clone) is True
