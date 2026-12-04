# Shared outbound hub transfer invariant for acknowledged activation.
# capture: record the secret-free job counts of the running generation.
# verify: fail when a job record or completed receipt disappeared, or when a
# release-attributable terminal failure class grew since the capture.
# Exhausted transient retries are left to lx-annotate-hub-export-health: they
# follow network conditions and would roll back healthy releases.
{
  pkgs,
  manage,
  mode,
}:
assert builtins.elem mode [
  "capture"
  "verify"
];
pkgs.writeShellScript "lx-annotate-hub-transfer-${mode}" ''
  set -euo pipefail
  umask 077
  export PATH=${pkgs.coreutils}/bin:${pkgs.jq}/bin
  baseline="$RUNTIME_DIRECTORY/baseline.json"
  snapshot() {
    ${manage} check_hub_export_health --no-fail-on-attention | tail -n 1 | jq --compact-output --exit-status '
      select(type == "object" and ([
        .total_jobs, .completed, .configuration_rejection, .authorization_denial,
        .integrity_inconsistency, .unclassified_failure
      ] | all(type == "number")))'
  }
  if [ ${mode} = capture ]; then
    snapshot > "$baseline.new"
    mv -f "$baseline.new" "$baseline"
    exit 0
  fi
  if [ ! -s "$baseline" ]; then
    echo "ERROR: no outbound hub transfer baseline was captured before this activation." >&2
    exit 1
  fi
  age=$(( $(date +%s) - $(stat -c %Y "$baseline") ))
  # One acknowledged activation is bounded to 35 minutes by its watchdog.
  if [ "$age" -lt 0 ] || [ "$age" -gt 2700 ]; then
    echo "ERROR: outbound hub transfer baseline does not belong to this activation (age ''${age}s)." >&2
    exit 1
  fi
  current="$(snapshot)"
  if ! jq --null-input --exit-status --slurpfile before "$baseline" --argjson after "$current" '
      $before[0] as $b
      | $after.total_jobs >= $b.total_jobs
        and $after.completed >= $b.completed
        and ([
          "configuration_rejection", "authorization_denial",
          "integrity_inconsistency", "unclassified_failure"
        ] | all(. as $class | $after[$class] <= $b[$class]))' >/dev/null; then
    echo "ERROR: outbound hub transfer state regressed across activation." >&2
    echo "before: $(cat "$baseline")" >&2
    echo "after: $current" >&2
    exit 1
  fi
''
