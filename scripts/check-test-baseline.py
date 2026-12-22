#!/usr/bin/env python3
"""Compare a pytest JUnit report with the tracked list of known CI failures.

The repository suite has long-standing failures, so "any failure" cannot gate
pull requests. This check fails only on a failure that is not in the baseline
file. A baseline entry that passed, or that no longer exists, is reported as a
notice: remove it in a later change. Some entries are flaky, so a passing
entry never fails the check.

Baseline lines are pytest node ids (`tests/x/test_y.py::Class::test[param]`);
`#` starts a comment.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path


def junit_key(classname: str, name: str) -> str:
    return f"{classname}::{name}"


def node_id_key(node_id: str) -> str:
    """Map a pytest node id to the classname/name pair pytest writes to JUnit."""
    parts = node_id.split("::")
    path = parts[0].removesuffix(".py").replace("/", ".")
    classname = ".".join([path, *parts[1:-1]])
    return junit_key(classname, parts[-1])


def read_baseline(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        node_id = line.split("#", 1)[0].strip()
        if node_id:
            entries[node_id_key(node_id)] = node_id
    return entries


def read_junit(path: Path) -> tuple[set[str], set[str], set[str]]:
    """Return (all, failed, passed) test keys from a JUnit report."""
    every: set[str] = set()
    failed: set[str] = set()
    passed: set[str] = set()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        key = junit_key(case.get("classname", ""), case.get("name", ""))
        every.add(key)
        if case.find("failure") is not None or case.find("error") is not None:
            failed.add(key)
        elif case.find("skipped") is None:
            passed.add(key)
    return every, failed, passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument(
        "--baseline", type=Path, default=Path("tests/ci-known-failures.txt")
    )
    parser.add_argument(
        "--pytest-exit-code",
        type=int,
        help="pytest's exit code; anything but 0 or 1 means the run is incomplete",
    )
    parser.add_argument(
        "--partial",
        action="store_true",
        help="the report covers one CI lane or shard; do not report baseline entries it did not run",
    )
    args = parser.parse_args()

    if args.pytest_exit_code not in (None, 0, 1):
        print(
            f"::error::pytest exited with {args.pytest_exit_code} (interrupted, "
            "internal or usage error); the report cannot be trusted."
        )
        return 1
    if not args.junit.is_file():
        print(f"::error::JUnit report {args.junit} is missing; pytest did not finish.")
        return 1

    baseline = read_baseline(args.baseline)
    every, failed, passed = read_junit(args.junit)
    if not every:
        print(f"::error::JUnit report {args.junit} contains no tests.")
        return 1

    new = sorted(failed - baseline.keys())
    known = failed & baseline.keys()
    now_passing = sorted(baseline[key] for key in baseline.keys() & passed)
    stale = [] if args.partial else sorted(baseline[key] for key in baseline.keys() - every)

    print(
        f"{len(every)} tests, {len(failed)} failed: {len(known)} known, "
        f"{len(new)} new. Baseline has {len(baseline)} entries."
    )
    for node_id in now_passing:
        print(f"::notice title=Known failure passed::{node_id} (remove it from {args.baseline} if it stays green)")
    for node_id in stale:
        print(f"::notice title=Baseline entry not run::{node_id} (renamed or removed? update {args.baseline})")
    for key in new:
        print(f"::error title=New test failure::{key}")
    if new:
        print(
            f"\n{len(new)} failure(s) are not in {args.baseline}. Fix them; do not add "
            "them to the baseline to make CI pass."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
