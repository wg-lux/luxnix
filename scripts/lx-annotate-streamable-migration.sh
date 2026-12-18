#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 || $1 == --help || $1 == -h ]]; then
  cat <<'EOF'
Usage: lx-annotate-streamable-migration <inventory-host> [migrate_media_storage args...]
Preview: lx-annotate-streamable-migration gc-10 --limit 5 --include-processed --json
The default is a dry run. Add --apply only after reviewing the same scope.
EOF
  [[ $# -gt 0 ]] || exit 2
  exit 0
fi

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
