#!/usr/bin/env python3
"""Write tests/ci-durations.json from the JUnit reports of the Nix test shards.

`tests/ci_lanes.py` spreads the Nix contract tests over CI shards by these
durations. Refresh the file when shards drift apart: download the
`luxnix-nix-tests-junit-*` artifacts of a recent run and pass them here.

    python3 scripts/ci-test-durations.py --output tests/ci-durations.json junit-*.xml

Test files are looked up relative to the repository root, so the command works
from any directory. The output file is replaced only after every report has
been read, so a failure leaves the previous durations in place.
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def node_id(classname: str, name: str, root: Path = REPO_ROOT) -> str:
    """Invert pytest's JUnit classname (`tests.lx-annotate.test_a.TestB`) to a node id."""
    parts = classname.split(".")
    for split in range(len(parts), 0, -1):
        candidate = Path(*parts[:split]).with_suffix(".py")
        if (root / candidate).is_file():
            return "::".join([candidate.as_posix(), *parts[split:], name])
    raise ValueError(f"no test file for JUnit classname {classname!r}")


def read(paths: list[Path], root: Path = REPO_ROOT) -> dict[str, float]:
    durations: dict[str, float] = {}
    for path in paths:
        for case in ElementTree.parse(path).getroot().iter("testcase"):
            # A module skipped at collection is reported with an empty
            # classname and its module as the name; it ran no test. A module
            # that failed to import looks the same but carries an <error>, and
            # its durations must not silently disappear from the file.
            if not case.get("classname"):
                if case.find("error") is not None:
                    raise ValueError(
                        f"{path}: collection error in {case.get('name', '')!r}; "
                        "durations would be incomplete"
                    )
                continue
            key = node_id(case.get("classname", ""), case.get("name", ""), root)
            # A test reported twice (e.g. a rerun) keeps its longest duration,
            # independent of the order of the reports.
            seconds = round(float(case.get("time", "0")), 2)
            durations[key] = max(seconds, durations.get(key, 0.0))
    return dict(sorted(durations.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("junit", type=Path, nargs="+")
    parser.add_argument(
        "--output",
        type=Path,
        help="write here (replaced only on success) instead of standard output",
    )
    args = parser.parse_args()
    text = json.dumps(read(args.junit), indent=1) + "\n"
    if args.output is None:
        sys.stdout.write(text)
        return 0
    partial = args.output.with_name(args.output.name + ".tmp")
    partial.write_text(text, encoding="utf-8")
    partial.replace(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
