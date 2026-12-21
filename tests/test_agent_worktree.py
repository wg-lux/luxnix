"""Contract tests for scripts/agent-worktree.sh (one worktree per agent session)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/agent-worktree.sh"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _make_repo(root: Path) -> Path:
    repo = root / "luxnix"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "prototype")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "init")
    return repo


def _run(cwd: Path, home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HOME": home.as_posix()}
    return subprocess.run([SCRIPT.as_posix(), *args], cwd=cwd, env=env, capture_output=True, text=True)


@pytest.fixture
def durable_root() -> Iterator[Path]:
    # The script refuses /tmp targets, so pytest's tmp_path cannot hold them.
    root = REPO_ROOT / "test_wd" / f"agent-worktree-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    try:
        yield root.resolve()
    finally:
        shutil.rmtree(root)


def test_creates_worktree_with_devenv_env_file(durable_root: Path) -> None:
    repo = _make_repo(durable_root)

    result = _run(repo, durable_root, "agent/docs-fix", "--base", "prototype")

    assert result.returncode == 0, result.stderr
    target = durable_root / "luxnix-worktrees" / "agent-docs-fix"
    assert _git(target, "rev-parse", "--abbrev-ref", "HEAD") == "agent/docs-fix"
    env_file = target / ".env"
    assert env_file.read_text(encoding="utf-8") == (f"HOME_DIR={durable_root}\nWORKING_DIR={target}\n")
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    # The main checkout keeps its branch.
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "prototype"


def test_refuses_existing_target(durable_root: Path) -> None:
    repo = _make_repo(durable_root)
    existing = durable_root / "taken"
    existing.mkdir()

    result = _run(repo, durable_root, "feature/x", "--base", "prototype", "--path", existing.as_posix())

    assert result.returncode == 1
    assert "already exists" in result.stderr


def test_refuses_target_below_tmp(durable_root: Path) -> None:
    repo = _make_repo(durable_root)
    target = Path("/tmp") / f"luxnix-agent-worktree-{uuid.uuid4().hex}"

    result = _run(repo, durable_root, "feature/x", "--base", "prototype", "--path", target.as_posix())

    assert result.returncode == 1
    assert "below /tmp" in result.stderr
    assert not target.exists()


def test_rejects_unknown_base(durable_root: Path) -> None:
    repo = _make_repo(durable_root)

    result = _run(repo, durable_root, "feature/x", "--base", "origin/missing")

    assert result.returncode == 1
    assert "base ref not found" in result.stderr


def test_refuses_symlink_that_resolves_below_tmp(durable_root: Path) -> None:
    repo = _make_repo(durable_root)
    tmp_target = Path("/tmp") / f"luxnix-agent-worktree-{uuid.uuid4().hex}"
    tmp_target.mkdir()
    link = durable_root / "scratch"
    link.symlink_to(tmp_target)
    try:
        result = _run(
            repo,
            durable_root,
            "feature/x",
            "--base",
            "prototype",
            "--path",
            (link / "wt").as_posix(),
        )
    finally:
        tmp_target.rmdir()

    assert result.returncode == 1
    assert "below /tmp" in result.stderr


def test_refuses_branch_that_tracks_env_file(durable_root: Path) -> None:
    repo = _make_repo(durable_root)
    (repo / ".env").write_text("TRACKED=1\n", encoding="utf-8")
    _git(repo, "add", "-f", ".env")
    _git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "-m",
        "track env",
    )

    result = _run(repo, durable_root, "feature/x", "--base", "prototype")

    assert result.returncode == 1
    assert "tracks a .env file" in result.stderr
    assert not (durable_root / "luxnix-worktrees").exists()


def test_refuses_unset_home(durable_root: Path) -> None:
    repo = _make_repo(durable_root)
    env = {k: v for k, v in os.environ.items() if k != "HOME"}

    result = subprocess.run(
        [SCRIPT.as_posix(), "feature/x", "--base", "prototype"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "HOME is not set" in result.stderr
