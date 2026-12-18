import os
import subprocess
from pathlib import Path
from typing import Any

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
LAYOUT = REPO_ROOT / "tests/layout.yml"


def _layout() -> dict[str, Any]:
    return yaml.safe_load(LAYOUT.read_text(encoding="utf-8"))


def test_test_layout_declares_existing_owned_entrypoints() -> None:
    layout = _layout()

    assert layout["schema_version"] == 1
    assert layout["pytest_root"] == "tests"
    assert layout["pytest_command"] == "uv run pytest -q"

    entries = (
        layout["python_suites"]
        + layout["nix_suites"]
        + layout["independent_projects"]
    )
    ids = [entry["id"] for entry in entries]
    assert len(ids) == len(set(ids))

    for entry in entries:
        path = REPO_ROOT / entry["path"]
        assert path.exists(), entry["id"]
        assert entry["scope"].strip(), entry["id"]
        assert entry["command"].strip(), entry["id"]


def test_default_pytest_configuration_excludes_nested_project_tests() -> None:
    config = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    assert "[tool.pytest.ini_options]" in config
    assert 'testpaths = ["tests"]' in config
    assert "wg-lux-mcp" not in config


def test_configuration_suite_retries_and_failures(tmp_path: Path) -> None:
    nix = tmp_path / "nix"
    nix.write_text(
        """#!/usr/bin/env bash
case "$2" in
  --json) echo '["broken","slow","failed","ready"]'; exit ;;
esac
echo "$@" >> calls
case "$1 $2" in
  'eval '*.broken.*) exit 1 ;;
  'build '*.slow.*) exec sleep 10 ;;
  'build '*.failed.*) exit 3 ;;
esac
"""
    )
    nix.chmod(0o700)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [REPO_ROOT / "tests/run-configuration-tests.sh", *args],
            cwd=tmp_path,
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            timeout=5,
        )

    calls = tmp_path / "calls"
    for args in (("--timeout", "0"), ("ready", "unknown")):
        assert run(*args).returncode != 0
        assert not calls.exists()

    result = run("--timeout", "1")
    assert result.returncode == 1, result.stderr
    assert "Failed hosts: broken slow failed" in result.stdout
    logs = tmp_path / "tests/eval-logs"
    assert "timed out" in (logs / "slow-build.log").read_text()
    assert "exit 3" in (logs / "failed-build.log").read_text()
    assert not any("broken" in line for line in calls.read_text().splitlines() if line.startswith("build"))
    assert calls.read_text().splitlines()[-1].endswith(".ready.config.system.build.toplevel --no-link")

    calls.write_text("")
    previous = logs / "ready-build.log"
    previous.write_text("old failure")
    assert run("--eval-only", "ready").returncode == 0
    assert len(calls.read_text().splitlines()) == 1
    assert ".ready.config.system.build.toplevel.drvPath" in calls.read_text()
    assert previous.read_text() == "old failure"
    assert run("ready").returncode == 0
    assert "old failure" not in previous.read_text()
