"""Contracts for the CI helper scripts: sharded flake evaluation and the test baseline."""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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

from tests import ci_lanes  # noqa: E402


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


def fake_nix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    """Put a `nix` on PATH that records each start in the returned file."""
    calls = tmp_path / "calls"
    executable = tmp_path / "bin/nix"
    executable.parent.mkdir()
    executable.write_text(f'#!/bin/sh\necho "$*" >> "{calls}"\n{body}\n')
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(executable.parent), prepend=":")
    monkeypatch.setattr(flake_eval, "NIX_TIMEOUT_SECONDS", 1)
    return calls


def test_a_hanging_flake_listing_is_restarted_once_then_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_nix(tmp_path, monkeypatch, "exec sleep 30")
    with pytest.raises(SystemExit, match="cannot read flake output 'nixosConfigurations'"):
        flake_eval.nix_attr_names(".", "nixosConfigurations")
    assert len(calls.read_text().splitlines()) == 2
    output = capsys.readouterr()
    assert output.out.count("::warning title=nix eval timed out::") == 2
    assert "timed out 2 times" in output.err


def test_a_listing_that_hangs_once_recovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "hung"
    body = f'[ -e "{marker}" ] || {{ : > "{marker}"; exec sleep 30; }}\necho \'["a"]\''
    fake_nix(tmp_path, monkeypatch, body)
    assert flake_eval.nix_attr_names(".", "nixosConfigurations") == ["a"]


def test_only_a_missing_output_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_nix(tmp_path, monkeypatch, 'echo "error: $MESSAGE" >&2; exit 1')
    monkeypatch.setenv("MESSAGE", "flake '.' does not provide attribute 'formatter'")
    assert flake_eval.nix_attr_names(".", "packages") == []
    assert not flake_eval.has_attr(".", "formatter")
    monkeypatch.setenv("MESSAGE", "Failed to fetch git repository")
    with pytest.raises(SystemExit, match="cannot read flake output 'formatter'"):
        flake_eval.has_attr(".", "formatter")
    assert len(calls.read_text().splitlines()) == 3  # an error is not retried


def test_partial_reports_do_not_flag_entries_run_elsewhere(tmp_path: Path) -> None:
    known = "tests/test_x.py::test_b\ntests/test_x.py::test_elsewhere\n"
    result = run_baseline(tmp_path, PASS_B, known, "--partial")
    assert result.returncode == 0
    assert "Known failure passed::tests/test_x.py::test_b" in result.stdout
    assert "Baseline entry not run" not in result.stdout
    new = run_baseline(tmp_path, ERROR_C, known, "--partial")
    assert new.returncode == 1


ci_changes = load("ci-changes")
ci_durations = load("ci-test-durations")


@pytest.mark.parametrize(
    ("event", "changed", "nix"),
    [
        ("pull_request", ["docs/ci.md", "README.md", "modules/x/README.md"], False),
        ("pull_request", ["mkdocs.yaml", ".github/ISSUE_TEMPLATE/bug.yml"], False),
        ("pull_request", ["docs/ci.md", "modules/nixos/x.nix"], True),
        ("pull_request", ["tests/test_x.py"], True),
        ("pull_request", ["docs/assets/script.py"], True),
        ("pull_request", ["docs/examples/flake.nix"], True),
        ("pull_request", ["docs/operations/runbook.md", "docs/structure.yml"], False),
        ("pull_request", [], True),
        ("pull_request", None, True),
        ("push", ["docs/ci.md"], True),
        ("schedule", None, True),
        ("workflow_dispatch", None, True),
    ],
)
def test_only_documentation_pull_requests_skip_nix_lanes(
    event: str, changed: list[str] | None, nix: bool
) -> None:
    assert ci_changes.needs_nix(event, changed)[0] is nix


def test_lane_selection_reads_the_pull_request_diff(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init", "-q")
    (tmp_path / "flake.nix").write_text("{}\n")
    git("add", "."), git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("a\n")
    git("add", "."), git("commit", "-qm", "docs")
    docs = git("rev-parse", "HEAD")
    (tmp_path / "flake.nix").write_text("{ }\n")
    git("add", "."), git("commit", "-qm", "code")
    code = git("rev-parse", "HEAD")

    def select(*args: str) -> str:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci-changes.py"), *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        ).stdout.strip()

    assert select("--event", "pull_request", "--base", base, "--head", docs) == "nix=false"
    assert select("--event", "pull_request", "--base", base, "--head", code) == "nix=true"
    assert select("--event", "pull_request", "--base", base, "--head", "0" * 40) == "nix=true"
    assert select("--event", "push") == "nix=true"


def test_durations_map_junit_classnames_back_to_node_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tests/lx-annotate").mkdir(parents=True)
    (tmp_path / "tests/lx-annotate/test_a.py").write_text("")
    monkeypatch.chdir(tmp_path.parent)
    report = junit(
        tmp_path,
        '<testcase classname="tests.lx-annotate.test_a" name="test_b[x.y]" time="12.345"/>'
        '<testcase classname="tests.lx-annotate.test_a.TestC" name="test_d" time="0.5"/>'
        '<testcase classname="" name="tests.lx-annotate.test_skipped" time="0.000">'
        '<skipped message="collection skipped"/></testcase>',
    )
    rerun = tmp_path / "rerun.xml"
    rerun.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.lx-annotate.test_a" name="test_b[x.y]" time="3.0"/>'
        '<testcase classname="tests.lx-annotate.test_a.TestC" name="test_d" time="2.0"/>'
        "</testsuite></testsuites>"
    )
    assert ci_durations.read([rerun, report], root=tmp_path) == ci_durations.read(
        [report, rerun], root=tmp_path
    ) == {
        "tests/lx-annotate/test_a.py::TestC::test_d": 2.0,
        "tests/lx-annotate/test_a.py::test_b[x.y]": 12.35,
    }
    assert ci_durations.read([report], root=tmp_path) == {
        "tests/lx-annotate/test_a.py::TestC::test_d": 0.5,
        "tests/lx-annotate/test_a.py::test_b[x.y]": 12.35,
    }


def test_durations_refuse_reports_with_collection_errors(tmp_path: Path) -> None:
    report = tmp_path / "errored.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="" name="tests.test_broken" time="0.0">'
        '<error message="collection failure">ImportError</error></testcase>'
        "</testsuite></testsuites>"
    )
    with pytest.raises(ValueError, match="collection error"):
        ci_durations.read([report], root=tmp_path)


def test_durations_cli_resolves_from_any_directory_and_keeps_output_on_failure(
    tmp_path: Path,
) -> None:
    script = REPO_ROOT / "scripts/ci-test-durations.py"
    good = junit(tmp_path, '<testcase classname="tests.test_ci_scripts" name="test_x" time="1"/>')
    output = tmp_path / "durations.json"

    def run(report: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), "--output", str(output), str(report)],
            cwd=tmp_path, capture_output=True, text=True, check=False,
        )

    assert run(good).returncode == 0
    assert json.loads(output.read_text()) == {"tests/test_ci_scripts.py::test_x": 1.0}

    bad = tmp_path / "bad.xml"
    bad.write_text('<testsuites><testcase classname="tests.missing" name="t" time="1"/></testsuites>')
    assert run(bad).returncode != 0
    assert json.loads(output.read_text()) == {"tests/test_ci_scripts.py::test_x": 1.0}
    assert not output.with_name(output.name + ".tmp").exists()


def test_tracked_durations_name_collected_node_ids() -> None:
    durations = ci_lanes.read_durations()
    assert all("::" in node_id and node_id.split("::")[0].endswith(".py") for node_id in durations)
    assert all(seconds >= 0 for seconds in durations.values())


def test_nix_shards_keep_files_together_and_balance_by_duration() -> None:
    node_ids = [f"tests/test_{name}.py::test_{index}" for name in "abcde" for index in range(3)]
    durations = {"tests/test_a.py::test_0": 100.0, "tests/test_b.py::test_1": 60.0}
    shards = ci_lanes.assign_shards(node_ids, 3, durations)
    for name in "abcde":
        assert len({shards[f"tests/test_{name}.py::test_{index}"] for index in range(3)}) == 1
    assert shards["tests/test_a.py::test_0"] != shards["tests/test_b.py::test_0"]
    assert set(shards.values()) == {1, 2, 3}
    assert ci_lanes.assign_shards(node_ids, 3, durations) == shards


@pytest.mark.parametrize(("value", "parsed"), [("1/1", (1, 1)), ("6/6", (6, 6))])
def test_lane_shard_values(value: str, parsed: tuple[int, int]) -> None:
    assert ci_lanes.parse_shard(value) == parsed


@pytest.mark.parametrize("value", ["0/4", "5/4", "x"])
def test_invalid_lane_shards_are_rejected(value: str) -> None:
    with pytest.raises(pytest.UsageError):
        ci_lanes.parse_shard(value)


LANE_SAMPLES = '''
import functools
import subprocess


@functools.lru_cache(maxsize=None)
def evaluate(expression):
    return subprocess.run(["nix", "eval", "--expr", expression])


def build(attribute):
    return subprocess.run(f"nix build {attribute}", shell=True)


class Helper:
    @staticmethod
    def run():
        return evaluate("1")


def direct_list():
    subprocess.run(["nix", "eval", ".#x"])


def direct_string():
    build(".#y")


def through_cached_helper():
    assert evaluate("{}") is not None


def through_class():
    Helper.run()


def describes_command_only(commands):
    assert commands[0] == ["nix", "copy", "--to", "file:///x"]
    assert "nix eval" in "see nix eval"


def unrelated():
    subprocess.run(["bash", "-c", "echo nix"])
'''


@pytest.fixture
def lane_samples(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "lane_samples.py"
    path.write_text(LANE_SAMPLES)
    monkeypatch.setattr(ci_lanes, "TESTS_ROOT", tmp_path)
    ci_lanes._function_starts_nix.cache_clear()
    ci_lanes._scan_function.cache_clear()
    spec = importlib.util.spec_from_file_location("lane_samples", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    ci_lanes._function_starts_nix.cache_clear()
    ci_lanes._scan_function.cache_clear()


@pytest.mark.parametrize(
    ("name", "starts_nix"),
    [
        ("direct_list", True),
        ("direct_string", True),
        ("through_cached_helper", True),
        ("through_class", True),
        ("describes_command_only", False),
        ("unrelated", False),
    ],
)
def test_lane_detection_follows_helpers_and_ignores_assertions(
    lane_samples, name: str, starts_nix: bool
) -> None:
    assert ci_lanes._function_starts_nix(getattr(lane_samples, name)) is starts_nix


ci_nix_cache = load("ci-nix-cache")


def test_ci_nix_cache_keeps_runtime_closures_of_small_roots() -> None:
    store = "/nix/store"
    tool, vault, rustc, lzbt = (f"{store}/{name}" for name in ("a-tool", "b-vault", "c-rustc", "d-lzbt"))
    infos = {
        tool: {"ultimate": True, "narSize": 10_000, "references": [vault, f"{store}/glibc"]},
        vault: {"ultimate": True, "narSize": 450_000_000, "references": [vault]},
        rustc: {"ultimate": True, "narSize": 400_000_000, "references": []},
        lzbt: {"ultimate": True, "narSize": 5_000_000, "references": []},
    }
    # The large unfree package stays because a kept script needs it at run time;
    # the large build-only toolchain is a root of its own and stays out.
    assert ci_nix_cache.select(set(infos), infos) == {tool, vault, lzbt}


def test_ci_nix_cache_keeps_restored_paths_an_oversized_build_references() -> None:
    store = "/nix/store"
    cached, toolchain, script = (f"{store}/{name}" for name in ("a-cached", "b-toolchain", "c-script"))
    infos = {
        cached: {"ultimate": True, "narSize": 20_000_000, "references": []},
        toolchain: {"ultimate": True, "narSize": 900_000_000, "references": [cached]},
        script: {"ultimate": True, "narSize": 1_000, "references": []},
    }
    assert ci_nix_cache.select(set(infos), infos, keep={cached}) == {cached, script}


def test_ci_nix_cache_archives_references_no_substituter_can_provide() -> None:
    store = "/nix/store"
    script, source, nested, text, glibc = (
        f"{store}/{name}"
        for name in ("a-script", "b-local-source", "c-nested", "d-check.py", "e-glibc")
    )
    infos = {script: {"ultimate": True, "references": [script, source, text, glibc]}}
    lookups = {
        source: {"ultimate": True, "references": [nested]},
        nested: {"ultimate": True, "references": []},
        # builtins.toFile output: added locally, neither built nor signed.
        text: {"ultimate": False, "signatures": [], "references": []},
        glibc: {"ultimate": False, "signatures": ["cache.nixos.org-1:x"], "references": []},
    }

    def lookup(*paths: str) -> dict[str, dict[str, object]]:
        return {path: lookups[path] for path in paths}

    assert ci_nix_cache.add_local_references({script}, infos, lookup) == {
        script, source, nested, text
    }


@pytest.mark.parametrize(
    ("name", "info", "built"),
    [
        ("a-vault-1.0", {"ultimate": True}, True),
        ("b-substituted", {"ultimate": False}, False),
        ("c-tool.drv", {"ultimate": True}, False),
        ("d-source", {"ultimate": True}, False),
        ("e-rustc-1.98.1.tar.xz", {"ultimate": True}, False),
    ],
)
def test_ci_nix_cache_counts_only_outputs_built_here(name: str, info: dict, built: bool) -> None:
    assert ci_nix_cache.built_here(f"/nix/store/{name}", info) is built


def test_ci_nix_cache_queries_path_info_in_bounded_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):
        paths = command[3:]
        calls.append(paths)
        stdout = json.dumps({path: {"narSize": 1} for path in paths})
        return subprocess.CompletedProcess(command, 0, stdout=stdout)

    monkeypatch.setattr(ci_nix_cache.subprocess, "run", fake_run)
    paths = [f"/nix/store/{index:04d}-p" for index in range(ci_nix_cache.PATH_INFO_BATCH * 2 + 1)]
    infos = ci_nix_cache.path_info(*paths)
    assert [len(call) for call in calls] == [
        ci_nix_cache.PATH_INFO_BATCH,
        ci_nix_cache.PATH_INFO_BATCH,
        1,
    ]
    assert set(infos) == set(paths)


def test_nix_test_shards_restore_and_save_the_built_path_cache() -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/nix-quality.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["nix-tests"]["steps"]
    names = [step.get("name", step.get("uses", "")) for step in steps]
    install = next(step for step in steps if "determinate-nix-action" in step.get("uses", ""))
    restore = names.index("Restore locally built Nix paths")
    assert restore < names.index(install["uses"]) < names.index("Import cached Nix paths and record the store")
    assert names.index("Import cached Nix paths and record the store") < names.index(
        "Run this shard's Nix contract tests"
    )
    save = steps[names.index("Save locally built Nix paths")]
    assert save["if"] == "always() && steps.nix-cache.outputs.changed == 'true'"
    assert save["with"]["key"] == steps[restore]["with"]["key"]
    assert "hashFiles('flake.lock')" in save["with"]["key"]
