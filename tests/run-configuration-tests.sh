#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "Usage: $0 [--eval-only] [--timeout SECONDS] [HOST ...]"
  echo "Defaults to all exported hosts, with 80 seconds per build."
}

eval_only=false
seconds=80
while (( $# )); do
  case "$1" in
    --eval-only) eval_only=true ;;
    --timeout)
      if [[ ! ${2-} =~ ^[1-9][0-9]*$ ]]; then
        usage >&2
        exit 2
      fi
      seconds=$2
      shift ;;
    --help|-h) usage; exit 0 ;;
    -*) usage >&2; exit 2 ;;
    *) break ;;
  esac
  shift
done

# Validate the complete selection before starting any expensive work.
selection=$(nix eval --json '.#nixosConfigurations' --apply builtins.attrNames |
  jq -er --args '
    ($ARGS.positional - .) as $unknown |
    if type != "array" or length == 0 or any(.[]; test("^[A-Za-z0-9][A-Za-z0-9_-]*\\z") | not)
    then error("Empty or invalid NixOS host list")
    elif ($unknown | length) > 0 then error("Unknown hosts: \($unknown). Exported hosts: \(.)")
    elif $ARGS.positional == [] then .[] else $ARGS.positional[] end
  ' -- "$@")
mapfile -t hosts <<< "$selection"

umask 077
logdir=tests/eval-logs
mkdir -p "$logdir"
failures=()
for host in "${hosts[@]}"; do
  target=".#nixosConfigurations.$host.config.system.build.toplevel"
  eval_log="$logdir/$host-eval.log"
  build_log="$logdir/$host-build.log"
  echo "Evaluating $host"
  if ! nix eval "$target.drvPath" --show-trace > /dev/null 2> "$eval_log"; then
    if ! "$eval_only"; then
      echo "Skipped because evaluation failed" > "$build_log"
    fi
    echo "$host: evaluation failed (see $eval_log)"
    tail -n 20 "$eval_log"
    failures+=("$host")
    continue
  fi
  if "$eval_only"; then
    continue
  fi

  echo "Building $host (timeout ${seconds}s)"
  if timeout "$seconds" nix build "$target" --no-link > "$build_log" 2>&1; then
    echo "$host: build successful"
  else
    status=$?
    if [[ $status == 124 ]]; then
      echo "$host: build timed out after ${seconds}s. Retry with a larger --timeout." >> "$build_log"
    else
      echo "$host: build failed (exit $status)" >> "$build_log"
    fi
    tail -n 20 "$build_log"
    failures+=("$host")
  fi
done

if (( ${#failures[@]} )); then
  echo "Failed hosts: ${failures[*]} (see $logdir)"
  exit 1
fi
echo "Passed: ${hosts[*]}"
