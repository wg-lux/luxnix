"""Contracts for the CI helper scripts: sharded flake evaluation and the test baseline."""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module here
    spec.loader.exec_module(module)
    return module


baseline = load("check-test-baseline")
flake_eval = load("flake-eval")


@pytest.mark.parametrize(
    ("node_id", "key"),
    [
        ("tests/test_a.py::test_b", "tests.test_a::test_b"),
        ("tests/lx-annotate/test_a.py::test_b[x]", "tests.lx-annotate.test_a::test_b[x]"),
        ("tests/test_a.py::TestC::test_d[p q]", "tests.test_a.TestC::test_d[p q]"),
        ("feature-tracking/test_tracker.py::test_e", "feature-tracking.test_tracker::test_e"),
    ],
)
def test_node_ids_map_to_junit_keys(node_id: str, key: str) -> None:
    assert baseline.node_id_key(node_id) == key


def junit(tmp_path: Path, cases: str) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    return path


def run_baseline(tmp_path: Path, cases: str, known: str, *extra: str):
    known_file = tmp_path / "known.txt"
    known_file.write_text(known)
    return subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/check-test-baseline.py"),
            "--junit",
            str(junit(tmp_path, cases)),
            "--baseline",
            str(known_file),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


FAIL_A = '<testcase classname="tests.test_x" name="test_a"><failure/></testcase>'
PASS_B = '<testcase classname="tests.test_x" name="test_b"/>'
ERROR_C = '<testcase classname="tests.test_x" name="test_c"><error/></testcase>'


def test_known_failures_pass_and_new_failures_fail(tmp_path: Path) -> None:
    ok = run_baseline(tmp_path, FAIL_A + PASS_B, "tests/test_x.py::test_a  # known\n")
    assert ok.returncode == 0, ok.stdout
    new = run_baseline(tmp_path, FAIL_A + ERROR_C, "tests/test_x.py::test_a\n")
    assert new.returncode == 1
    assert "New test failure::tests.test_x::test_c" in new.stdout


def test_passing_or_missing_baseline_entries_only_notify(tmp_path: Path) -> None:
    result = run_baseline(
        tmp_path, PASS_B, "tests/test_x.py::test_b\ntests/test_x.py::test_gone\n"
    )
    assert result.returncode == 0
    assert "Known failure passed::tests/test_x.py::test_b" in result.stdout
    assert "Baseline entry not run::tests/test_x.py::test_gone" in result.stdout


@pytest.mark.parametrize("code", ["2", "3", "4", "5"])
def test_incomplete_pytest_runs_fail(tmp_path: Path, code: str) -> None:
    result = run_baseline(tmp_path, PASS_B, "", "--pytest-exit-code", code)
    assert result.returncode == 1


def test_missing_or_empty_reports_fail(tmp_path: Path) -> None:
    assert run_baseline(tmp_path, "", "").returncode == 1
    known = tmp_path / "known.txt"
    known.write_text("")
    missing = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/check-test-baseline.py"),
            "--junit",
            str(tmp_path / "absent.xml"),
            "--baseline",
            str(known),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 1


def test_tracked_baseline_entries_are_unique_node_ids() -> None:
    lines = (REPO_ROOT / "tests/ci-known-failures.txt").read_text().splitlines()
    entries = [line.split("#", 1)[0].strip() for line in lines]
    entries = [entry for entry in entries if entry]
    assert entries and len(entries) == len(set(entries))
    assert all("::" in entry and entry.split("::")[0].endswith(".py") for entry in entries)


@pytest.mark.parametrize(("value", "parsed"), [("1/1", (1, 1)), ("3/4", (3, 4))])
def test_shard_values(value: str, parsed: tuple[int, int]) -> None:
    assert flake_eval.parse_shard(value) == parsed


@pytest.mark.parametrize("value", ["0/4", "5/4", "1/0", "x", "1-4"])
def test_invalid_shards_are_rejected(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        flake_eval.parse_shard(value)


def test_shards_partition_the_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    names = {"nixosConfigurations": ["a", "b"], "homeConfigurations": ["admin@a"]}
    monkeypatch.setattr(flake_eval, "nix_attr_names", lambda _f, attr: names.get(attr, []))
    monkeypatch.setattr(flake_eval, "has_attr", lambda _f, _attr: True)
    targets = flake_eval.list_targets(".")
    assert [t.installable for t in targets] == [
        '.#formatter.x86_64-linux.drvPath',
        '.#homeConfigurations."admin@a".activationPackage.drvPath',
        '.#nixosConfigurations."a".config.system.build.toplevel.drvPath',
        '.#nixosConfigurations."b".config.system.build.toplevel.drvPath',
    ]
    shards = [targets[k::3] for k in range(3)]
    assert sorted(t.label for shard in shards for t in shard) == sorted(t.label for t in targets)
