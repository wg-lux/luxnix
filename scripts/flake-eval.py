#!/usr/bin/env python3
"""Evaluate every flake output target in its own bounded `nix eval` process.

`nix flake check --no-build` evaluates all NixOS configurations and checks in
one process and needs about 11 GB, which exceeds a hosted CI runner. This
script lists the derivations instead (NixOS systems, Home Manager activation
packages, checks, packages, dev shells and the formatter) and evaluates each
`drvPath` separately, a few at a time, so memory stays bounded per process.

`--shard K/N` selects every N-th target starting at K, so CI can spread the
work over a matrix. Targets are sorted, so shards are stable for a given flake.
Nothing is built; only derivation paths are computed.

Every `nix` call has a time limit and is started once more if it hits the
limit. A call that hangs twice fails the shard and is named in the log.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

SYSTEM = "x86_64-linux"
# The slowest target takes about 40 seconds on a hosted runner. Two attempts of
# this length stay well below the 45-minute limit of the CI job.
NIX_TIMEOUT_SECONDS = 300
NIX_ATTEMPTS = 2


@dataclass(frozen=True)
class Target:
    label: str
    installable: str


def run_nix_eval(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Run `nix eval`, restarting it only when it exceeds the time limit."""
    command = ["nix", "eval", *arguments]
    for attempt in range(1, NIX_ATTEMPTS + 1):
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=NIX_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            print(
                f"::warning title=nix eval timed out::attempt {attempt}/{NIX_ATTEMPTS}, "
                f"{NIX_TIMEOUT_SECONDS} s: {' '.join(command)}",
                flush=True,
            )
    detail = f"timed out {NIX_ATTEMPTS} times after {NIX_TIMEOUT_SECONDS} s"
    return subprocess.CompletedProcess(command, 124, stdout="", stderr=detail)


def query_output(flake: str, attribute: str, function: str) -> str | None:
    """Apply a function to one flake output; None when the flake does not export it."""
    result = run_nix_eval("--json", f"{flake}#{attribute}", "--apply", function)
    if result.returncode == 0:
        return result.stdout
    if "does not provide attribute" in result.stderr:
        return None
    sys.stderr.write(result.stderr + "\n")
    raise SystemExit(f"error: cannot read flake output '{attribute}'")


def nix_attr_names(flake: str, attribute: str) -> list[str]:
    """Return the attribute names of one flake output without evaluating them."""
    names = query_output(flake, attribute, "builtins.attrNames")
    return [] if names is None else json.loads(names)


def has_attr(flake: str, attribute: str) -> bool:
    return query_output(flake, attribute, "_: true") is not None


def quote(name: str) -> str:
    return json.dumps(name)


def list_targets(flake: str) -> list[Target]:
    targets: list[Target] = []
    for name in nix_attr_names(flake, "nixosConfigurations"):
        targets.append(
            Target(
                f"nixos {name}",
                f"{flake}#nixosConfigurations.{quote(name)}.config.system.build.toplevel.drvPath",
            )
        )
    for name in nix_attr_names(flake, "homeConfigurations"):
        targets.append(
            Target(
                f"home {name}",
                f"{flake}#homeConfigurations.{quote(name)}.activationPackage.drvPath",
            )
        )
    for output in ("checks", "packages", "devShells"):
        for name in nix_attr_names(flake, f"{output}.{SYSTEM}"):
            targets.append(
                Target(
                    f"{output} {name}",
                    f"{flake}#{output}.{SYSTEM}.{quote(name)}.drvPath",
                )
            )
    if has_attr(flake, f"formatter.{SYSTEM}"):
        targets.append(Target("formatter", f"{flake}#formatter.{SYSTEM}.drvPath"))
    if not targets:
        raise SystemExit("error: the flake exports no evaluation targets")
    return sorted(targets, key=lambda target: target.label)


def parse_shard(value: str) -> tuple[int, int]:
    try:
        index, total = (int(part) for part in value.split("/", 1))
    except ValueError as error:
        raise argparse.ArgumentTypeError("use K/N, for example 2/4") from error
    if total < 1 or not 1 <= index <= total:
        raise argparse.ArgumentTypeError("K must be between 1 and N")
    return index, total


def evaluate(target: Target) -> tuple[Target, bool, float, str]:
    started = time.monotonic()
    result = run_nix_eval("--raw", target.installable)
    return target, result.returncode == 0, time.monotonic() - started, result.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--flake", default=".", help="flake reference (default: .)")
    parser.add_argument("--shard", type=parse_shard, default=(1, 1), metavar="K/N")
    parser.add_argument(
        "--jobs", type=int, default=2, help="parallel evaluations (about 2 GB each)"
    )
    parser.add_argument(
        "--list", action="store_true", help="print the selected targets and exit"
    )
    args = parser.parse_args()

    index, total = args.shard
    targets = list_targets(args.flake)[index - 1 :: total]
    if args.list:
        for target in targets:
            print(target.label)
        return 0

    print(f"Evaluating {len(targets)} targets (shard {index}/{total}, {args.jobs} jobs)", flush=True)
    failures: list[tuple[Target, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for target, ok, seconds, detail in pool.map(evaluate, targets):
            print(f"  {'ok  ' if ok else 'FAIL'} {target.label} ({seconds:.0f} s)", flush=True)
            if not ok:
                failures.append((target, detail))

    for target, detail in failures:
        print(f"\n::error title=Evaluation failed::{target.label}")
        print(f"$ nix eval --raw '{target.installable}'")
        print("\n".join(detail.strip().splitlines()[-40:]))
    print(f"\n{len(targets) - len(failures)} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
