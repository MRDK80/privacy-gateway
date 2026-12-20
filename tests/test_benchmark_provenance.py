"""A benchmark source must match the commit claimed by its registration."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from tools.benchmark.privacy_pipeline import source_snapshot


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def test_source_snapshot_rejects_wrong_archive_and_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Benchmark Test")
    _git(repo, "config", "user.email", "benchmark@example.test")
    (repo / "fixture.txt").write_text("synthetic fixture\n", encoding="utf-8")
    _git(repo, "add", "fixture.txt")
    _git(repo, "commit", "-qm", "fixture")
    sha = _git(repo, "rev-parse", "HEAD")

    archive = tmp_path / "archive"
    archive.mkdir()
    shutil.copy2(repo / "fixture.txt", archive / "fixture.txt")
    expected = source_snapshot(repo, archive, sha)
    assert expected["kind"] == "archive"
    assert expected["digest"]
    assert source_snapshot(repo, repo, sha)["kind"] == "worktree"

    (archive / "fixture.txt").write_text("different fixture\n", encoding="utf-8")
    with pytest.raises(ValueError, match="content differs"):
        source_snapshot(repo, archive, sha)

    (repo / "fixture.txt").write_text("dirty fixture\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dirty"):
        source_snapshot(repo, repo, sha)

    _git(repo, "add", "fixture.txt")
    _git(repo, "commit", "-qm", "changed fixture")
    with pytest.raises(ValueError, match="HEAD differs"):
        source_snapshot(repo, repo, sha)
