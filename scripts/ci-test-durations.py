#!/usr/bin/env python3
"""Write tests/ci-durations.json from the JUnit reports of the Nix test shards.

`tests/ci_lanes.py` spreads the Nix contract tests over CI shards by these
durations. Refresh the file when shards drift apart: download the
`luxnix-nix-tests-junit-*` artifacts of a recent run and pass them here.

    python3 scripts/ci-test-durations.py junit-1.xml junit-2.xml ... > tests/ci-durations.json
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path


def node_id(classname: str, name: str) -> str:
    """Invert pytest's JUnit classname (`tests.lx-annotate.test_a.TestB`) to a node id."""
    parts = classname.split(".")
    for split in range(len(parts), 0, -1):
        candidate = Path(*parts[:split]).with_suffix(".py")
        if candidate.is_file():
            return "::".join([candidate.as_posix(), *parts[split:], name])
    raise ValueError(f"no test file for JUnit classname {classname!r}")


def read(paths: list[Path]) -> dict[str, float]:
    durations: dict[str, float] = {}
    for path in paths:
        for case in ElementTree.parse(path).getroot().iter("testcase"):
            key = node_id(case.get("classname", ""), case.get("name", ""))
            durations[key] = round(float(case.get("time", "0")), 2)
    return dict(sorted(durations.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("junit", type=Path, nargs="+")
    args = parser.parse_args()
    json.dump(read(args.junit), sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
