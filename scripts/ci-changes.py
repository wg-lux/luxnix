#!/usr/bin/env python3
"""Decide whether a CI run needs the Nix evaluation lanes.

Flake evaluation and the Nix contract tests take most of the CI time but read
no documentation. A pull request that changes only documentation skips them;
every other pull request, every push and every scheduled or manual run keeps
them. When the changed files cannot be determined, the lanes run.

Prints `nix=true` or `nix=false` for `$GITHUB_OUTPUT` and explains the
decision on stderr.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys

# Paths that no Nix evaluation or Nix contract test reads. The fast Python lane,
# which always runs, still checks documentation contracts. Only documentation
# file types count: a script or Nix file under docs/ still runs the Nix lanes.
# fnmatch's `*` crosses `/`, so `docs/*.md` matches Markdown at any depth.
DOCUMENTATION_ONLY = (
    "docs/*.md",
    "docs/structure.yml",
    "*.md",
    "mkdocs.yaml",
    "LICENSE",
    ".github/ISSUE_TEMPLATE/*",
)


def is_documentation(path: str) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in DOCUMENTATION_ONLY)


def needs_nix(event: str, changed: list[str] | None) -> tuple[bool, str]:
    if event != "pull_request":
        return True, f"{event} runs every lane"
    if changed is None:
        return True, "changed files unknown; running every lane"
    if not changed:
        return True, "no changed files reported; running every lane"
    code = [path for path in changed if not is_documentation(path)]
    if code:
        shown = ", ".join(code[:5]) + (" ..." if len(code) > 5 else "")
        return True, f"{len(code)} non-documentation file(s) changed: {shown}"
    return False, f"only documentation changed ({len(changed)} file(s)); skipping Nix lanes"


def changed_files(base: str, head: str) -> list[str] | None:
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"git diff failed: {result.stderr.strip()}", file=sys.stderr)
        return None
    return [line for line in result.stdout.splitlines() if line]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", required=True, help="github.event_name")
    parser.add_argument("--base", default="", help="pull request base commit")
    parser.add_argument("--head", default="", help="pull request head commit")
    args = parser.parse_args()

    changed = None
    if args.event == "pull_request" and args.base and args.head:
        changed = changed_files(args.base, args.head)
    nix, reason = needs_nix(args.event, changed)
    print(reason, file=sys.stderr)
    print(f"nix={'true' if nix else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
