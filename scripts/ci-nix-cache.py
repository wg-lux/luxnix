#!/usr/bin/env python3
"""Keep store paths that CI built locally between runs of the Nix test shards.

Some Nix contract tests read built scripts (`builtins.readFile "${tool}/..."`),
so evaluation builds their closure. Paths that cache.nixos.org does not serve,
such as unfree packages, are then rebuilt from source on every fresh runner,
which took 10 to 15 minutes per test. The shards keep those paths in a
directory that the workflow stores with actions/cache:

    ci-nix-cache.py restore --cache DIR              # after installing Nix
    ci-nix-cache.py snapshot --output before.txt     # before the tests
    ci-nix-cache.py export --before before.txt --cache DIR

`export` selects paths that appeared during the job and were built here
(`ultimate` in `nix path-info`), except derivations, fetched sources and
archives. Of those, it keeps every path in the runtime closure of a built path
that nothing else built here references and that is at most MAX_ROOT_BYTES,
so a large build-only toolchain (e.g. Rust from rust-overlay) stays out while
an unfree package that a kept script references stays in. The paths are written
with `nix-store --export` in dependency order, plus the list of references they
need from other substituters. `restore` substitutes those references first and
then imports the paths. It writes `changed=true|false` for `$GITHUB_OUTPUT`;
the workflow saves the directory only when it changed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

MAX_ROOT_BYTES = 150_000_000
SKIPPED_SUFFIXES = (".drv", "-source", ".tar.xz", ".tar.gz", ".tar.zst", ".zip")
ARCHIVE = "paths.nar"  # actions/cache compresses it
PATHS = "paths.txt"
REFERENCES = "references.txt"
IMPORTED = "imported.txt"  # written next to the snapshot by restore


def nix(*arguments: str, stdin: bytes | None = None) -> str:
    result = subprocess.run(arguments, check=True, capture_output=True, input=stdin)
    return result.stdout.decode()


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
    return {line for line in nix("nix", "path-info", "--all").splitlines() if line}


def built_here(path: str, info: dict[str, object]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return bool(info.get("ultimate")) and not name.endswith(SKIPPED_SUFFIXES)


def select(
    candidates: set[str],
    infos: dict[str, dict[str, object]],
    keep: set[str] | None = None,
) -> set[str]:
    """Runtime closures, within the candidates, of small candidates nothing else references.

    Paths in `keep` (restored from the cache and still valid) are roots
    regardless of size or referrers, so an oversized new build that references
    them cannot push them out of the cache.
    """
    keep = (keep or set()) & candidates
    references = {
        path: {str(ref) for ref in infos.get(path, {}).get("references") or [] if ref != path}
        & candidates
        for path in candidates
    }
    referenced = set().union(*references.values()) if references else set()
    roots = [
        path
        for path in candidates - referenced
        if int(infos.get(path, {}).get("narSize") or 0) <= MAX_ROOT_BYTES
    ]
    kept: set[str] = set()
    pending = [*roots, *keep]
    while pending:
        path = pending.pop()
        if path not in kept:
            kept.add(path)
            pending.extend(references[path])
    return kept


def local_only(info: dict[str, object]) -> bool:
    """A path this store built or added itself; substituted paths carry signatures."""
    return bool(info.get("ultimate")) or not info.get("signatures")


def add_local_references(
    kept: set[str],
    infos: dict[str, dict[str, object]],
    lookup: Callable[..., dict[str, dict[str, object]]],
) -> set[str]:
    """Add every path a kept path references that only this machine can provide.

    Restore realises the references that are not in the archive from the
    substituters. A locally added reference, such as a `-source` path, a
    `builtins.toFile` text or a path built before the snapshot, cannot be substituted on a fresh runner,
    so it must travel in the archive or the whole restore fails.
    """
    kept = set(kept)
    pending = set(kept)
    while pending:
        refs = {
            str(ref)
            for path in pending
            for ref in infos[path].get("references") or []
        } - kept
        infos.update(lookup(*sorted(refs - infos.keys())))
        pending = {ref for ref in refs if local_only(infos.get(ref, {}))}
        kept |= pending
    return kept


def dependency_order(paths: set[str]) -> list[str]:
    # `nix-store --query --requisites` lists dependencies before their referrers.
    order = nix("nix-store", "--query", "--requisites", *sorted(paths)).splitlines()
    return [path for path in order if path in paths]


def restore(cache: Path, imported: Path) -> int:
    imported.write_text("")
    listing = cache / PATHS
    if not (cache / ARCHIVE).is_file() or not listing.is_file():
        print("no cached paths to restore", file=sys.stderr)
        return 0
    references = (cache / REFERENCES).read_text().split()
    try:
        if references:
            nix("nix-store", "--realise", *references)
        nix("nix-store", "--import", stdin=(cache / ARCHIVE).read_bytes())
    except subprocess.CalledProcessError as error:
        # A stale cache only costs the rebuild it was meant to avoid.
        print(f"::warning::CI Nix cache not restored: {error.stderr.decode()[-500:]}", file=sys.stderr)
        return 0
    imported.write_text(listing.read_text())
    print(f"restored {len(listing.read_text().split())} cached paths", file=sys.stderr)
    return 0


def export(before: set[str], imported: set[str], cache: Path) -> int:
    now = valid_paths()
    new_paths = sorted(now - before)
    infos = path_info(*new_paths)
    candidates = {path for path in new_paths if built_here(path, infos[path])}
    if not candidates:
        print(f"{len(new_paths)} new store paths, none built here; cache unchanged", file=sys.stderr)
        print("changed=false")
        return 0
    still_cached = imported & now
    infos.update(path_info(*sorted(still_cached - infos.keys())))
    kept = select(candidates | still_cached, infos, keep=still_cached)
    kept = add_local_references(kept, infos, path_info)
    added = kept - still_cached
    if not added:
        print("only previously cached or excluded paths were built; cache unchanged", file=sys.stderr)
        print("changed=false")
        return 0
    order = dependency_order(kept)
    external = sorted(
        {str(ref) for path in order for ref in infos[path].get("references") or []} - kept
    )
    total = 0
    for path in order:
        size = int(infos[path].get("narSize") or 0)
        total += size
        print(f"  {size / 1e6:8.1f} MB  {'new ' if path in added else '    '}{path}", file=sys.stderr)
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / ARCHIVE).open("wb") as archive:
        subprocess.run(["nix-store", "--export", *order], check=True, stdout=archive)
    (cache / PATHS).write_text("\n".join(order) + "\n")
    (cache / REFERENCES).write_text("\n".join(external) + ("\n" if external else ""))
    print(
        f"{len(new_paths)} new store paths; caching {len(order)} paths "
        f"({len(added)} new, {total / 1e6:.1f} MB before compression)",
        file=sys.stderr,
    )
    print("changed=true")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    restore_parser = commands.add_parser("restore", help="import cached paths")
    restore_parser.add_argument("--cache", type=Path, required=True)
    restore_parser.add_argument("--imported", type=Path, required=True)
    snapshot = commands.add_parser("snapshot", help="record the valid store paths")
    snapshot.add_argument("--output", type=Path, required=True)
    export_parser = commands.add_parser("export", help="write paths built since the snapshot")
    export_parser.add_argument("--before", type=Path, required=True)
    export_parser.add_argument("--imported", type=Path, required=True)
    export_parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "restore":
        return restore(args.cache, args.imported)
    if args.command == "snapshot":
        args.output.write_text("\n".join(sorted(valid_paths())) + "\n", encoding="utf-8")
        return 0
    before = set(args.before.read_text(encoding="utf-8").split())
    imported = set(args.imported.read_text(encoding="utf-8").split()) if args.imported.is_file() else set()
    return export(before, imported, args.cache)


if __name__ == "__main__":
    sys.exit(main())
