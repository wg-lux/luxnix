# Ecosystem board sync

**Owner:** LuxNix maintainers

**Canonical topic:** Scheduled sync of the organization-wide "LX Ecosystem"
GitHub Project from the controller

**Purpose:** Keep the board in step with the repositories without anyone
running the hub script by hand.

The board itself, its fields and views and the weekly routine are owned by the
hub: see `docs/maintenance/project-board.md` in wg-lux/lx-ecosystem. This page
covers only how gs-02 runs the sync.

## What runs

On weekdays at 06:45 Europe/Berlin (up to five minutes later, and at the next
boot if gs-02 was off) the timer `luxnix-ecosystem-board-sync.timer` starts a
oneshot service that runs:

```bash
python3 scripts/lx_eco.py project sync --apply
```

from a pinned wg-lux/lx-ecosystem commit in the Nix store. It adds open issues
from every component to the board and fills in empty fields. It never creates,
renames or deletes fields, options or views, and it never overwrites a value
someone set. Creating or changing the board stays a manual
`lx_eco.py project --apply` from a maintainer's checkout.

The unit runs as a dynamic user without capabilities, with a read-only system,
no access to home directories and only network sockets. It reads no clinical
data and writes nothing but its own runtime directory.

## Deployment

**Host:** gs-02

**Module:** `modules/nixos/services/ecosystem-board-sync/default.nix`
(`services.luxnix.ecosystemBoardSync`)

**Inventory:** `host_services` in `ansible/inventory/host_vars/gs-02.yml`,
rendered into `systems/x86_64-linux/gs-02/default.nix` by
`devenv tasks run autoconf:generate`.

| Option | Meaning |
| --- | --- |
| `enable` | Install the service and timer |
| `source.rev` | Full lx-ecosystem commit the sync runs; pin a reviewed commit on the hub's default branch |
| `source.hash` | SRI hash of that commit, from `nix flake prefetch github:wg-lux/lx-ecosystem/<rev>` |
| `tokenFile` | Path of the GitHub token file; gs-02 uses `/etc/secrets/vault/github_project_token` |
| `onCalendar` | systemd calendar expression, default `Mon..Fri *-*-* 06:45:00 Europe/Berlin` |
| `apply` | `false` only logs what would change, for a first run with a new token |

To pick up a new `project.yml` or script version, change `source.rev` and
`source.hash` together in inventory, regenerate and deploy as usual.

## The token

The sync needs a GitHub token that can write organization projects. The
default Actions token cannot, and a personal login must not be used. Create a
fine-grained token owned by the `wg-lux` organization, or a GitHub App
installed on it, with:

- organization permission **Projects**: read and write;
- repository permissions **Issues** and **Metadata**: read, on the
  repositories listed in the hub's `project.yml`.

It needs no write access to any repository. Give it an expiry and note the
date; the unit starts failing when it expires.

gs-02 is not an authenticated client of its own secrets server, so the token
is not delivered through hub secret delivery. Install it on the encrypted,
operator-unlocked secrets volume, which must be unlocked first, with a hidden
prompt so the value never appears in the shell history or process list:

```bash
read -rsp 'GitHub project token: ' GH_PROJECT_TOKEN; echo
printf '%s' "$GH_PROJECT_TOKEN" |
  sudo install -m 0600 -o root -g root /dev/stdin /etc/secrets/vault/github_project_token
unset GH_PROJECT_TOKEN
```

The service reads the file through `LoadCredential`, so the dynamic user never
sees the original path. A missing or empty file fails the run with
`github_token_missing` in the journal; there is no fallback.

To rotate, create the new token, install it the same way and revoke the old
one in GitHub.

## Operating it

```bash
systemctl list-timers luxnix-ecosystem-board-sync.timer   # next run
sudo systemctl start luxnix-ecosystem-board-sync.service    # run now
journalctl -u luxnix-ecosystem-board-sync.service -n 100     # what it did
```

The log lists each added or prefilled issue and ends with a count. A
repository the token cannot read appears as `<repo>: skipped (<status>)`
without failing the run, so check the log after a repository is added to
`project.yml`. A failed item makes the run exit nonzero.

The script talks only to `api.github.com`; gs-02 needs outbound HTTPS to it.
