#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: lx-annotate-streamable-migration <inventory-host> [migrate_media_storage args...]
Preview: lx-annotate-streamable-migration gc-10 --limit 5 --include-processed --json
The default is a dry run. Add --apply only after reviewing the same scope.
EOF
}

if [[ $# -eq 0 ]]; then
  echo "ERROR: a target host is required." >&2
  usage >&2
  exit 2
fi

case "$1" in
  -h | --help)
    usage
    exit 0
    ;;
  -*)
    echo "ERROR: the first argument must be a target host, not a migration option." >&2
    usage >&2
    exit 2
    ;;
esac

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
# SSH transmits one command string. Quote every argument for the remote shell.
exec uv run python -c '
import os, shlex, sys
from pathlib import Path
from scripts.vault.site_enrollment_preflight import pinned_ssh_destination

host, *args = sys.argv[1:]
try:
    destination = pinned_ssh_destination(Path.cwd(), host)
except ValueError as error:
    sys.exit(str(error))

command = shlex.join([
    "sudo", "-u", "endoreg-service-user", "-g", "endoreg-service", "--",
    "/run/current-system/sw/bin/lx-annotate-migrate-video-streamable-storage", *args,
])
os.execvp("ssh", ["ssh", "-t", *destination, command])
' "$@"
