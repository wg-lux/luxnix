#!/usr/bin/env python3
"""Keep store paths that CI built locally in a file binary cache between runs.

Some Nix contract tests read built scripts (`builtins.readFile "${tool}/..."`),
so evaluation builds their closure. Paths that cache.nixos.org does not serve,
such as unfree packages, are then rebuilt from source on every fresh runner,
which took 10 to 15 minutes per test. The Nix test shards therefore keep a
small file binary cache in the GitHub Actions cache:

    ci-nix-cache.py snapshot --output before.txt   # before the tests
    ci-nix-cache.py export --before before.txt --cache DIR

`export` copies every path that appeared during the job and was built here
(`ultimate` in `nix path-info`), except derivations, fetched sources and
archives, and paths over MAX_PATH_BYTES, into DIR without its references
(those are substituted as usual). It prints what it added and writes
`added=<count>` for `$GITHUB_OUTPUT`. The workflow adds DIR as
a substituter with `?trusted=true`; the cache is written only by this
repository's own workflow runs.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


# Paths per `nix path-info` call, so a job that adds many paths stays far
# below the kernel's argument-length limit.
PATH_INFO_BATCH = 500


def path_info(*arguments: str) -> dict[str, dict[str, object]]:
    infos: dict[str, dict[str, object]] = {}
    for start in range(0, len(arguments), PATH_INFO_BATCH):
        result = subprocess.run(
            ["nix", "path-info", "--json", *arguments[start : start + PATH_INFO_BATCH]],
            check=True,
            capture_output=True,
            text=True,
        )
        data = json.loads(result.stdout)
        # Nix 2.19+ returns an object keyed by path; older versions a list.
        if isinstance(data, list):
            infos.update({str(entry["path"]): entry for entry in data})
        else:
            infos.update({str(path): entry or {} for path, entry in data.items()})
    return infos


def valid_paths() -> set[str]:
    result = subprocess.run(
        ["nix", "path-info", "--all"], check=True, capture_output=True, text=True
    )
    return {line for line in result.stdout.splitlines() if line}


# Larger paths are toolchains (e.g. a Rust toolchain from rust-overlay) that
# are needed only to build the paths kept here; keeping them would exceed the
# repository's 10 GB Actions cache across six shards.
MAX_PATH_BYTES = 150_000_000
SKIPPED_SUFFIXES = (".drv", "-source", ".tar.xz", ".tar.gz", ".tar.zst", ".zip")


def cacheable(path: str, info: dict[str, object]) -> bool:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(SKIPPED_SUFFIXES):
        return False
    if int(info.get("narSize") or 0) > MAX_PATH_BYTES:
        return False
    return bool(info.get("ultimate"))


def cached(cache: Path, path: str) -> bool:
    digest = path.rsplit("/", 1)[-1].split("-", 1)[0]
    return (cache / f"{digest}.narinfo").is_file()


def select(new_paths: set[str], infos: dict[str, dict[str, object]], cache: Path) -> list[str]:
    return sorted(
        path
        for path in new_paths
        if cacheable(path, infos.get(path, {})) and not cached(cache, path)
    )


def copy(paths: list[str], store: str) -> list[str]:
    """Copy paths to the cache; on failure retry one by one and skip what cannot be added."""
    command = ["nix", "copy", "--no-recursive", "--to", store]
    if subprocess.run([*command, *paths], check=False).returncode == 0:
        return paths
    copied = []
    for path in paths:
        if subprocess.run([*command, path], check=False, capture_output=True).returncode == 0:
            copied.append(path)
        else:
            # e.g. a path whose reference is not valid in this store
            print(f"  skipped (cannot be added): {path}", file=sys.stderr)
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="record the valid store paths")
    snapshot.add_argument("--output", type=Path, required=True)
    export = commands.add_parser("export", help="copy paths built since the snapshot")
    export.add_argument("--before", type=Path, required=True)
    export.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "snapshot":
        args.output.write_text("\n".join(sorted(valid_paths())) + "\n", encoding="utf-8")
        return 0

    before = set(args.before.read_text(encoding="utf-8").split())
    new_paths = valid_paths() - before
    infos = path_info(*sorted(new_paths)) if new_paths else {}
    paths = select(new_paths, infos, args.cache)
    for path in paths:
        size = int(infos[path].get("narSize") or 0)
        print(f"  {size / 1e6:8.1f} MB  {path}", file=sys.stderr)
    if paths:
        args.cache.mkdir(parents=True, exist_ok=True)
        paths = copy(paths, f"file://{args.cache.resolve()}?compression=zstd")
    total = sum(int(infos[path].get("narSize") or 0) for path in paths)
    print(
        f"{len(new_paths)} new store paths, {len(paths)} built here and added "
        f"to the CI cache ({total / 1e6:.1f} MB)",
        file=sys.stderr,
    )
    print(f"added={len(paths)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
