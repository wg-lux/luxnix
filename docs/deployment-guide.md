# Deployment Guide

This guide describes how to deploy a LuxNix host with current repository tooling.

For a first-time setup flow, start with [Getting Started](./getting-started.md).

Before restarting or shutting down an LX-Annotate host, follow the central
[worker lifecycle rules](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/Workers.md#activation-and-shutdown).
Shutdown waits for workers to stop within their configured grace periods,
including the longer FFmpeg allowance; plan maintenance around active tasks.

## LX operator handbook

### Choose the path

Use one storage profile for site and hub. The hub adds its authenticated
ingress, broker, coordinated backup and transfer checks. Keep those role
differences explicit. Use a clean, locked release and record the host, source
paths, revisions, lock hashes, closure and application digests, credential
generation identifiers and last compatible boot entry off-machine. Keep
trusted recovery media, verified credentials and the console passphrase
independently available. Never put secrets in this record.

1. **New or expressly disposable** — use the [fresh guide](boot-storage-quickstart.md#fresh-installation)
   on x86_64 UEFI with systemd-boot, one GPT disk with EFI and manual LUKS2 Btrfs root.
   Add independent encrypted data disks only for capacity or isolation.
   Confirm UUID, by-id, serial, bytes, inactive swap, administrator access
   and the exact erase preview. Keep the bundle, state and encrypted credentials.
   Preserve required Secure Boot policy. Stop if the installer cannot meet it.
2. **Encrypted** — run `devenv shell luxnix inspect <host>` on the target.
   Verify every backing member, key and mount against inventory. Adopt only
   matching storage through guarded activation. Never reformat on mismatch.
3. **Anything else** — preserve the disks. Prefer replacement and verified
   restore. Keep legacy containers for recovery, existing arrays under their
   own rehearsed procedure and [in-place conversion](boot-storage-quickstart.md#preserve-an-existing-installation)
   for exceptions. A rebuild cannot change the disk layout.

Unlock locally without DNS, VPN, TPM, USB or a secrets server. Keep secondary
keys on encrypted root and swap encrypted or disabled. Use one configured
[central backend](openbao.md) for managed credentials. Keep local account
access independent. Do not add a local secrets server to unlock root. Require
authenticated secrets, encrypted mounts and schema compatibility before
starting dependent writers. Keep transfer mTLS and key checks intact.

### Upgrade and recover

* Before building, review the [controller dry run](#credentials-and-local-preflight).
  `safe-switch` requires 2 GiB currently free on each of
  `/`, `/var` and `/nix/store` on the controller. Check the estimated
  closure size and build scratch requirements separately.
  [gc-02 NCCL compilation](guides/cuda-source-builds.md) and a
  [gs-02 closure fetch](operations/gs-02-local-redis-broker.md#preflight)
  exhausted space before activation. Stop if unpacked inputs and build
  scratch cannot fit alongside the recovery margin. Isolate large builds
  from clinical storage. The target copy check runs only after the build.
* Before copying, check `df -h / /var /nix/store /boot`, `df -i` and
  `sudo btrfs filesystem usage /`. Guarded copies estimate missing NAR
  bytes and require 2 GiB spare on root, /var and the store after that estimate.
  `safe-switch` rechecks the target margin immediately before activation.
  These checks cannot reserve blocks or predict metadata use or concurrent
  writes. On pressure, keep the console and existing login open, pause
  ingestion and builds, check quotas and snapshots and expand capacity or
  remove only identified disposable artifacts under the [cleanup policy](#post-deployment-cleanup).
  Retain logs, rollback generations, backups and keys. Verify a fresh login.
  Reconcile [failed imports](guides/lx-annotate-configuration-ownership-audit.md)
  by job ID before retrying. Freeing space does not replay failed writes.
* For an [offline wheel release](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/README.md#wheel-install-behavior),
  pin `runtime.wheelPath` as a Nix input and `runtime.wheelhousePath` as
  a recursive SHA-256 fixed-output derivation of the complete platform wheel set without symlinks. A host directory
  still requires dependency resolution on the target. Build on the controller
  after the dry run with `--print-out-paths`. Verify the printed closure with
  `nix-store -qR <system-store-path> | grep -- '-lx-annotate-offline-'`.
  Match the returned store path to the reviewed release. Stop on mismatch
  or interrupted staging. Keep the previous generation and admission stamp.
* Verify a paired restore and console access. From the controller run
  `devenv shell check-connectivity <host>`, then
  `devenv shell safe-switch <host> --require-compatibility`
  for compatible changes. For a changed footprint supply `--receipt <host-path>` with a reviewed
  [compatibility receipt](#safe-remote-activation). Stage kernel or loaded
  NVIDIA version changes with `--action boot` and arrange attended boot.
  GPU clients use production with PRIME where configured, GPU servers use
  stable. Check PCI IDs, loaded module, `nvidia-smi`, CDI where enabled and
  an actual inference job. See [driver recovery](activation-failure-recovery.md).
* On disconnect, wait for the watchdog. Read
  `luxnix-safe-activate status --id <id>` from the candidate's `sw/bin`.
  Never retry an unresolved activation. A restored OS can still have an
  incompatible database or wheel. Keep writers stopped and roll forward
  to a matching release or recover the verified pair in isolation.
* For interrupted fresh installation use the [original resume preview](boot-storage-quickstart.md#continue-an-interrupted-fresh-installation).
  For failed boot, use trusted media and [classify the partition](boot-storage-recovery.md#identify-the-disk-state).
  Resume an interrupted conversion only from its original evidence. Stop on
  unknown state. Select only a matching generation.
* After a cold boot verify the console chooser, administrator login and sudo,
  fresh SSH, encrypted mounts, `systemctl --failed`, and `bootctl status`.
  Compare `readlink -e` for /run/booted-system, /run/current-system and
  /nix/var/nix/profiles/system. Check the default entry, application health,
  a protected read and worker dispatch before resuming ingress.

### Deliberate maintenance stop

Pause intake and scheduling. Record active units and timers with
`systemctl list-units 'lx-annotate*' --state=active`. On the target run
`sudo systemctl stop lx-annotate-start-retry.timer` **before** stopping
the affected units. Wait for the command to finish, stop relevant triggers
and let workers drain with storage, database and broker available. Use
`sudo systemctl stop <unit>` for each affected service and confirm
`systemctl show <unit> -p ActiveState -p SubState` stays inactive across
a retry interval (five minutes plus up to 30 seconds). A reboot or switch
can start units again.

Restore prerequisites and use `sudo systemctl start <unit>` for previously
active services. Check worker health before restoring schedules and intake.
If the retry timer was active, run
`sudo systemctl start lx-annotate-start-retry.timer`. For failed units see the
[retry diagnostics](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/Diagnostics.md#start-retry-after-a-failed-boot-dependency).
The timer only retries inactive units.

### Rehearse hub restore

Use a disposable isolated guest with synthetic secrets and no delivery routes.
For [coordinated snapshots](boot-storage-migration.md#coordinated-hub-snapshots),
record one completed timestamp and its independently trusted manifest digest.
Verify host, dump and checksum-file digests. From that snapshot run
`sha256sum --check <absolute-checksum-file>` and `gzip -t database/all.sql.gz`.
Stop on mismatch. Use a fresh compatible PostgreSQL cluster initialized with a
distinct restore administrator to avoid role collisions. With shell pipefail
enabled, stream `gzip -dc database/all.sql.gz | psql -X -v ON_ERROR_STOP=1 -d postgres`
as that administrator. Restore the same snapshot excluding `database/` into
an empty encrypted runtime root preserving ownership and modes. Restore
[credentials separately](credential-backup.md). Check schema compatibility,
ledger IDs, acknowledgements and authenticated media reads after restart.
Discard a failed test target and preserve diagnostics. Never merge partial
restores or treat a backup job's success as restore evidence.

### Fleet exceptions to verify at the console

| Host | Recorded risk and required check |
| --- | --- |
| gc-02 | Stale account copy and offline Vault (gc-02 boot repair log in the private docs vault). Verify local login separately from authenticated application startup. The original lockout cause remains uncertain. |
| gc-09 | [Network outage of uncertain cause](changelog.md). Confirm console access and actual encryption before trusting the boot-luks declaration. Keep the jump host available. |
| gc-10 | Legacy two-disk observation (gc-10 boot review in the private docs vault) predates the boot-luks target. Verify both members and persistent generation. A test-only upgrade previously left a newer wheel behind. |
| gs-02 | Inventory still selects legacy containers. A [502 followed failed broker dispatch](operations/gs-02-local-redis-broker.md). Verify loopback Redis, queue recovery, database ownership, web listener and coordinated restore independently. |

These are historical findings and inventory targets. Run the
[storage checks](https://github.com/wg-lux/luxnix/blob/main/boot-storage.yml)
sequentially. The activation guest checks already staged synthetic closures
with Nix offline, withholds acknowledgement and invokes rollback before timer
expiry. It then acknowledges a replacement through fresh loopback SSH,
cold boots, and rehearses delayed mount, credential and maintenance recovery.

To include a reviewed candidate in this rehearsal, set shell variables
`wheel` to its absolute Nix store file and `digest` to its independently
verified lowercase SHA-256. From the LuxNix root with cached test inputs run

```sh
wheel="${wheel:?}" digest="${digest:?}" nix build --offline --no-link --impure --expr '
  let f = builtins.getFlake ("git+file://" + toString ./.); in
  import ./tests/nixtest/activation_vm_test.nix {
    pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
    release = {
      wheel = builtins.storePath (builtins.getEnv "wheel");
      sha256 = builtins.getEnv "digest";
    };
  }'
```

The guest checks the wheel digest, static assets and service commands before
acknowledgement and after reboot. Its counting services exercise the retry
timer. Verify the installed clinical runtime and its database separately.
An earlier direct-boot guest with GRUB hooks failed to restore the approved
closure. Keep that combination outside routine support. Record physical boot,
remote reachability, actual driver and application evidence separately.

## Scope

- Example host names: `gc-02`, `s-02`, etc.
- Existing-host root conversion: in-place LUKS2, followed by install-only boot configuration
- Control machine: host where this repository is cloned

## Which procedure do I need?

| Situation | Procedure |
| --- | --- |
| Activate the machine you are sitting at | [Best practices: activate the machine you are sitting at](best-practices.md#workflow-activate-the-machine-you-are-sitting-at) |
| Activate one remote machine | [Safe remote activation](#safe-remote-activation) |
| Roll out one reviewed revision to all reachable clients | [Release to reachable machines](#release-to-reachable-machines) |
| Upgrade the central server | [Upgrading the central server](#upgrading-the-central-server-h-01) |
| Update an LX-Annotate host | [Updating an existing LX-Annotate host](#updating-an-existing-lx-annotate-host) |
| Install a new machine | [Add a new host](#add-a-new-host) |
| A switch failed | [Best practices: find out why a switch failed](best-practices.md#workflow-find-out-why-a-switch-failed) |

Record every activation in the deployment log in the
private docs vault (`wg-lux/docs`, `docs/hosts/luxnix/deployment-log.md`).

## Upgrading the central server (h-01)

h-01 is the AGLNet OpenVPN server (`<h-01-vpn-ip>`) since 2026-12-16. Its
inventory also assigns it the public Nginx ingress, Keycloak and the Keycloak
PostgreSQL database. s-01 is
now a VPN client and no longer belongs to this procedure. s-02, s-03 and s-04
are not physically present; their inventory is kept only as a reference (see
the note in `ansible/inventory/hosts.ini`). Add a host back to this procedure
only after it has been reinstalled.

Keep the Hetzner console for h-01 open. Every VPN client loses the tunnel while
h-01 reboots, so schedule the upgrade and keep console access to the machines
you need. If h-01 is unreachable, check the provider console, instance
identity, public ingress target and authoritative Keycloak database before
powering it on. Public DNS and a working login page cannot identify the
backend. Keep a superseded instance offline.

1. From the reviewed release checkout, evaluate and build each host locally.
   Record the revision and lockfile digest. Compare the console Ed25519
   fingerprint with the [SSH host key registry](ssh-host-identity.md#host-key-registry)
   and register any missing verified public key for the hostname and VPN IP.
2. Follow the [existing storage checks](boot-storage-quickstart.md). Match the
   root device to its LUKS2 header, verify console passphrase access independently
   of USB and locate any [legacy containers](legacy-storage-recovery.md).
   Preserve their contents before changing mounts. Skip root conversion on LUKS2.
3. Keep encrypted off-host backups of the LUKS headers, VPN keys and secrets.
   Include PostgreSQL roles and the Keycloak database on `h-01`. Test restoration
   in isolation. Verify the [terminology token and TLS prerequisites](guides/lx-terminology.md)
   before starting that service.
4. Confirm the target address and scope with the operator. Follow
   [safe remote activation](#safe-remote-activation), using `--action boot`. Retain the previous generation and console access.
   A live-switch watchdog cannot recover a failed disk unlock.
5. After an attended reboot, check storage, failed units and a fresh SSH login.
   Verify Keycloak login and database continuity on `h-01`, then test VPN
   connectivity from a separate client. If boot fails,
   select the previous compatible generation at the console. Rolling back a
   generation leaves database changes in place.

## Release to reachable machines

Use a clean, committed, durable checkout on the controller. Run as your
ordinary login with SSH keys and pinned host keys. The Go publisher uses
Ansible inventory and the locked Nix flake. No Terraform installation or
state file is required.

```bash
devenv shell luxnix-release plan
devenv shell luxnix-release apply <plan-sha256> --ask-sudo-password
```

1. Review the full revision, lockfile SHA-256, SSH destinations and active,
   persistent and desired store paths. Plan builds locally and probes over
   SSH without changing remote configurations. Only `active_clients` are
   eligible. Other inventory entries are excluded. Connection timeouts,
   refused connections and unreachable routes are reported as offline.
   Authentication failures, unknown host keys, wrong hostnames, missing
   configurations and an empty reachable set stop planning.
2. Supplying the printed digest authorizes that exact plan. Apply rebuilds
   the plan and refuses drift. Omit `--ask-sudo-password` only when remote
   sudo already works noninteractively. The flag prompts privately per changed
   host and passes passwords through pipes. Never run Devenv under sudo.
3. Preparation runs `check-connectivity`, copies closures to trusted Nix
   stores and checks live kernel compatibility and sudo authorization.
   A failure here can leave copied paths but prevents all switches.
4. Switches start concurrently, including infrastructure hosts. Schedule
   downtime for simultaneous network and service restarts. Each host runs
   the reviewed closure's `luxnix-safe-activate` under sudo in strict
   compatibility mode. A fresh SSH login acknowledges it. Success requires
   both `/run/current-system` and `/nix/var/nix/profiles/system` to resolve
   to the desired closure. No reboot is scheduled.

A failed switch returns a nonzero result and does not undo successful peers.
Allow the 35-minute watchdog to recover unacknowledged hosts. Inspect failures
and replan before retrying. Use the single-host procedure below for kernel
changes or migrations requiring a compatibility receipt.

## Safe remote activation

> **Remote hosts: use the guarded fleet release above or `devenv shell safe-switch <host>` from the
> controller checkout.** A lost SSH connection to a remote host costs on-site
> staff days. Do not run `nixos-rebuild switch`, `nh os switch` or `nho` over
> SSH on a remote host.

```bash
devenv shell check-connectivity gc-05
devenv shell safe-switch gc-05                 # live switch with rollback watchdog
devenv shell safe-switch gc-05 --action boot   # stage for the next reboot only
```

`safe-switch` checks that the remote short hostname matches the inventory name
before building. If the reviewed system is already running, a live switch
also checks the system profile. A mismatch stops the command and preserves
the staged generation for review before reboot.

The controller builds the system locally, copies the closure over
pinned SSH, lists the SSH, network, VPN and firewall units a live switch would
restart, refuses a live kernel change, and asks you to type the host name. It
then starts `luxnix-safe-activate` on the host:

- The switch runs in a detached systemd unit, so a dropped SSH session cannot
  interrupt it.
- A watchdog returns the host to its previous generation 35 minutes after the
  start unless the new generation is acknowledged.
- `safe-switch` acknowledges only through a **new** SSH login after the
  switch. If the network does not come back, nothing can acknowledge and the
  host rolls back on its own. Do not intervene while it waits.
- Declared acceptance units must pass first; a failure rolls back at once.
- Check the activation ID in the status record before retrying. Only
  `rolled-back` confirms restoration. A `recovering` record can persist if
  recovery fails, and `rejected` indicates refusal before switching.

**Policy: remote access outranks data continuity.** Automatic rollback does
not undo database or shared-virtualenv changes. A rollback after a release that
migrated its database is accepted as the necessary evil, because the data can
be reconciled over SSH, while a lost connection cannot. `safe-switch`
therefore passes `--accept-data-rollback` when the stateful footprint
(`/etc/luxnix/activation-compatibility.json`) differs. The record stores
`compatibility: operator-accepted-data-divergence`, and its failure report
repeats the reconciliation steps.

After such a rollback the host is reachable, but LX-Annotate may stay stopped:
the older generation's wheel installer refuses to downgrade the virtualenv and
its migration check rejects the newer database. Reconcile over SSH:

```bash
ssh <host> systemctl --failed
ssh <host> journalctl -u lx-annotate.service -b
# fix the cause in the checkout, then roll forward again
devenv shell safe-switch <host>
```

A rollback that reaches the previous generation counts as `rolled-back` even
when application units fail to start (`rollback units: failed`); only a
rollback that cannot select the previous generation stays `recovering`.

Pass `--receipt <host-path>` to bind the rollback to a reviewed compatible
application/database pair instead, or `--require-compatibility` to refuse
unless the footprint is unchanged.

### Connectivity guard

Every generation with `system.boot.enable` carries a pre-switch check
(`system.boot.connectivityGuard.enable`, default on). A live `switch` or
`test` is refused before anything changes when it would restart any of:
`sshd`, `NetworkManager`, `wpa_supplicant`, `iwd`, `systemd-networkd`,
`systemd-resolved`, `firewall`, `nftables`, `dhcpcd`, `network-*`,
`openvpn-*`, `wireguard-*` or `tailscaled`. It counts changed, added and removed
units, and units the activation script restarts on every switch.

The refusal names the units and the safe route. It admits only:

- switches run by `luxnix-safe-activate` (the worker and its rollback),
- switches started from a terminal on the machine itself, for example
  `nh os switch` in Konsole or the VS Code terminal on gc-02. The guard walks
  every process from itself to PID 1 and admits the run only if one has a
  terminal, none is `sshd`, `tmux`, `screen`, `zellij`, `dtach`, `abduco` or
  `mosh-server`, and none carries `SSH_CONNECTION`, `SSH_CLIENT` or `SSH_TTY`.
  Unreadable process data counts as remote. `nixos-rebuild` activates through
  `systemd-run`, which breaks that chain, so it stays guarded; services and
  timers have no terminal and stay guarded, and
- one live switch within 15 minutes after an operator **at the console or with
  other out-of-band access** ran `sudo luxnix-allow-connectivity-switch` and
  typed the host name. The approval is bound to this boot and single use.

`boot` and `dry-activate` always pass. The managed Ansible handler runs
`nixos-rebuild switch` on the host and is refused the same way; use
`safe-switch` for those hosts. The guard ships in the incoming generation, so
it protects every switch from the first generation that contains it.

## Production Source And Temporary-File Policy

LuxNix is a fleet repository: shared modules and defaults can affect every
clinical-network host, even when a command names only one target. A production
deployment must therefore be built from an attributable, reviewable source.

Use a long-lived LuxNix clone or a deliberately retained release worktree as the
deployment source. Before evaluating or switching a host:

1. Confirm the repository path and target host explicitly.
2. Record `git rev-parse HEAD`, the selected branch or tag, and the `flake.lock`
   revision with the deployment evidence.
3. Review `git status --short`; do not deploy unrelated or unexplained changes.
4. Run evaluation and build from the same source path that will be deployed.
5. Run the host acceptance checks after activation and retain their logs.

Do not use any of the following as a production Flake or repository source:

- an untracked checkout or Git worktree below `/tmp`;
- a copied repository whose commit and local changes are not recorded;
- a generated render directory, test fixture, cache, or verification clone;
- a temporary safety override that has not been incorporated into the reviewed
  production configuration.

Temporary directories are appropriate for disposable build output, rendered
configuration, test environments, and short-lived artifact staging. They are
not runtime dependencies and must not become an operator's source of truth.
Secrets, clinical data, and durable audit evidence must never be stored there.

### Scheduled upgrades

Scheduled upgrades are disabled by default. Opting in requires an explicitly
reviewed `github:wg-lux/luxnix/<full 40-character commit SHA>` in
`maintenance.autoUpdates.flake`; branch names and an omitted revision fail
admission. Set these options in canonical inventory YAML and regenerate through
Autoconf. The schedule only stages `boot`, preserves the pinned lockfile and
never reboots automatically. Build and review that revision before enabling the
timer. Live activation and reboot remain separately authorized operator actions.
Inspect `systemctl status nixos-upgrade.timer` and
`systemctl status nixos-upgrade.service` before the planned reboot; retain the
previous boot generation for recovery. Existing generated configurations with
the old moving branch or `switch` selection must be regenerated before opting in.

### Release Worktrees

A release worktree is justified when it provides a stable, named and reviewable
release boundary while other development continues. Keep it outside `/tmp`,
attach it to a named branch or tag, and require a clean status before deployment.
Remove it when the release is superseded and all unique commits are preserved by
a durable Git reference. A worktree created only to render, build, or test one
candidate has no continuing production need after acceptance.

### Post-Deployment Cleanup

After acceptance succeeds:

1. Verify `/run/current-system` and the relevant service `ExecStart` paths. The
   active NixOS generation must resolve to `/nix/store`, not to a temporary
   checkout.
2. Confirm that no live process references the candidate's temporary paths.
3. Remove registered temporary worktrees with `git worktree remove`, then run
   `git worktree prune` in the owning repository.
4. Remove disposable wheels, virtual environments, render output, caches, and
   diagnostic response bodies according to the host's temporary-file policy.
5. Remove an extra temporary GC root only after another durable root, such as
   `/run/current-system` or a system profile generation, protects the selected
   closure. Never delete paths directly from `/nix/store`.

Prefer a recoverable quarantine when the contents have not yet been independently
verified. Preserve structured deployment and acceptance logs, but move them to
the approved audit-log location rather than leaving them in `/tmp`.

## Release LX-Annotate to active machines

Update the shared `runtime.wheelPath` URL and hash in
`modules/nixos/services/lx-annotate-local/options/runtime.nix` following
[Publishing.md](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/Publishing.md).
Commit the reviewed settings and any host overrides. Keep the previous
generation and a verified database backup. Check that the previous application
can read the migrated schema and that each host has room for a second virtual
environment. Schedule downtime for application restarts.

```bash
devenv shell luxnix-release annotate plan
devenv shell luxnix-release annotate apply <plan-sha256> --ask-sudo-password
```

Review each version, closure and offline or excluded machine. Apply approves
the **full NixOS switch** and accepts responsibility for reconciling migrated
data separately. It recomputes the digest, prepares all changes before switching
in parallel and acknowledges healthy machines independently via fresh SSH.
Only active inventory hosts with LX-Annotate enabled are selected. Repo-mode
targets require separate deployment. Rerun plan and apply for offline hosts.
This upgrade path requires a running service and an existing wheel stamp.

Before switching, the host saves the admission stamp and copies the mutable
virtual environment under the installer lock. Immutable releases retain their
store closure. The controller requires repeated live acceptance even on hosts
without the general activation gate. Failure or missing acknowledgement triggers
host-local recovery. The previous generation regenerates static assets and
runs acceptance again. Check the activation report and journal for wheel
recovery and rollback unit failures. A failed candidate may remain beside
the virtual environment in `.venv.rollback-<activation-id>` for investigation.
The database and media are never restored by this operation. If migrations
prevent startup, reconcile over SSH and roll forward a compatible release.

For CI, restrict a dedicated `luxnix-controller` runner group to the reviewed
main-branch workflow and protect the `lx-annotate-production` environment with
required reviewers and main-only deployments. Set its `LUXNIX_CHECKOUT`
variable to the absolute durable checkout at the dispatch commit. Provision
Devenv, pinned SSH trust, noninteractive sudo and private runner logs on the
controller. Use a dedicated clean main branch tracking the trusted LuxNix
origin with read-only fetch access. Both planning and application use the
protected environment. Keep required reviews enabled.
**LX-Annotate fleet release** starts only by manual dispatch on `main`. A push
never starts it, because `main` is fast-forwarded daily by the promotion
routine and may carry many reviewed changes at once. Dispatch with the digest
blank to fast-forward the checkout and plan under production protection.
Review the printed targets and plan digest, including the responsibility for
separate data reconciliation, then dispatch at the same commit with the
reviewed digest to apply. A newer main or changed plan stops apply. A failed
host rolls back individually.

## Updating an existing LX-Annotate host

> **Check the pinned LX-Annotate version first.** The shared wheel runtime
> refuses a downgrade (`Refusing shared-runtime downgrade`), because the
> database may already have the newer schema. Build only from a branch that
> pins the version the host runs or a newer one:
> `systemctl show -p ExecStart lx-annotate-wheel-runtime.service` shows the
> running version, and `nix eval --raw '.#nixosConfigurations.<host>.config.systemd.services.lx-annotate-wheel-runtime.serviceConfig.ExecStart'`
> the version of the checkout.

For remote changes use [safe remote activation](#safe-remote-activation).
The native commands below are for the selected host's local console only,
after the source, build, connectivity and target checks above.
The generic native command is cataloged as `rebuild-host-switch` in
`devenv/commands.yml`. Select the reviewed durable checkout and inventory host
explicitly. Managed deployment and Secure Boot completion use the detached
activation helper, compatibility evidence and fresh authenticated acknowledgement.
Do not bypass that workflow with a copied machine-specific command.

```bash
sudo nixos-rebuild switch --flake '<checkout>#<host>'
readlink -e /run/current-system
readlink -e /nix/var/nix/profiles/system
systemctl --failed
systemctl is-active lx-annotate.service
```

`nh os switch . --accept-flake-config` is intended to activate a configuration
and make it the boot default when the entire command succeeds. The flag only
accepts the flake's Nix settings; it does not add persistence. A failed or
interrupted switch must not be treated as a durable install, even if the newer
application is already running. Use the native command above for this service's
canonical deployment path. It installs the version selected by the reviewed
checkout and lockfile; it does not fetch a newer application release.

### Switching the live generation without a restart

A host whose root is already encrypted and unlocked switches live; no restart
is part of the procedure. On the host, from the reviewed checkout:

```bash
sudo luxnix-root-preflight status
sudo nixos-rebuild switch --flake '<checkout>#<host>'    # alias: nho
readlink -e /run/current-system /nix/var/nix/profiles/system
ls /boot/loader/entries
```

The two `readlink` paths must be equal, and the boot entries must include the
generation number that `/nix/var/nix/profiles/system` points at. Only then does
a later restart start the same generation.

`nh os switch` works differently: it activates with `test`, sets the system
profile and then runs `boot`. The root-storage preflight used to apply its
persistence requirements (verified disk-passphrase receipt, EFI capacity) only to `boot` and `switch`. A host missing one of them therefore
activated the new generation, was then refused its boot entry, and returned to
the previous generation on every restart. The preflight now applies the same
requirements to `test` and refuses before anything is activated, so `nh os
switch` either completes both steps or changes nothing.

If a host is already in that state (`/run/current-system` differs from the
newest boot entry), repair it live:

1. Run `sudo luxnix-root-preflight status` and resolve each finding using the
   [boot storage recovery table](boot-storage-recovery.md). The common one,
   `recovery-credential`, is fixed by `sudo luxnix-setup-boot-password`, which
   is safe to repeat and needs no restart.
2. Repeated failed attempts leave generations in the system profile that have
   no boot entry. They occupy retention slots and can cause the
   `no-fallback-generation` warning. Compare `ls /nix/var/nix/profiles` with
   `ls /boot/loader/entries`; after confirming a number has no boot entry and is
   not the running generation, remove it with
   `sudo nix-env --profile /nix/var/nix/profiles/system --delete-generations <number>`.
3. Run `sudo nixos-rebuild switch --flake '<checkout>#<host>'` again. Switching
   to the generation that is already running is harmless and writes its boot
   entry.

A restart is still required for changes that cannot be applied to a running
kernel: a new kernel or initrd, and an NVIDIA driver version change (see below).
Converting a plaintext root to encryption is a separate migration, not a rebuild.

Require a successful rebuild and equal active/system-profile paths before
declaring deployment successful. Equality alone does not prove the firmware's
boot selection: check the bootloader default and any one-shot override, then
verify `/run/booted-system` matches the intended closure after a scheduled reboot.
The managed Ansible handler checks active/profile equality after switching.

For kernel or NVIDIA driver changes that cannot be activated safely live, use
`sudo nixos-rebuild boot --flake '<checkout>#<host>'` and reboot in an authorized maintenance
window. The running generation is expected to differ until that reboot.

Do not use `nixos-rebuild test` on wheel-mode LX-Annotate production hosts.
Their pre-switch check rejects this action before activation, including helpers
that internally perform `test` before persisting the boot generation. Use
`nixos-rebuild build` or `dry-activate` for non-activating review instead.
The shell alias `nho` now invokes native `nixos-rebuild switch`; `nhb` stages
with `nixos-rebuild boot` without restarting running services. Both require
`LUXNIX_FLAKE` and `LUXNIX_HOST` to select the reviewed checkout and host explicitly.
`nhu` only updates that checkout's flake lock; review and build before activation.
Existing shells retain their old aliases until Home Manager is applied and a
new shell is opened. Use the explicit command above for the first deployment.
See the [NixOS switching documentation](https://github.com/NixOS/nixpkgs/blob/master/nixos/doc/manual/development/what-happens-during-a-system-switch.chapter.md).

The detached activation watchdog serializes worker termination and rollback
under the activation state lock. A worker already collected by systemd does not
prevent rollback when a fresh query proves it absent and inactive. A live worker,
failed systemd query or uncertain stop remains a blocker; inspect the retained
record rather than starting concurrent recovery. Accepted and rolled-back
records are terminal no-ops.

Before scheduling detached activation, the helper runs each generation's
`luxnix-root-preflight verify` against the live storage: both the candidate and
its proposed rollback must pass. It repeats the candidate check before changing
the system profile and the rollback check before restoring that profile. A
storage rejection records `rejected` without changing the profile; rerunning the
watchdog does nothing for that record. If storage changes after activation,
recovery stops with its record retained rather than selecting an incompatible
generation.

When either generation has a root-storage contract, both must have one. Older
generations without the checker cannot serve as automatic rollback targets;
use the administrator recovery procedure to select and verify a compatible
system. A previous plaintext-root generation is not a recovery option after
root encryption. These checks do not replace the application compatibility
receipt, tested independent recovery media, or post-boot hardware acceptance.

### SSH access during updates

For remote hosts use [safe remote activation](#safe-remote-activation); the
rest of this section applies when you activate without it.

Run `devenv shell check-connectivity gc-10` from the controller before changing
gc-10. Keep the original SSH session open, then verify a second fresh connection
with host-key verification enabled after activation. The managed Ansible handler
closes its cached connection and requires a fresh authenticated connection before
continuing. A successful rebuild or an existing SSH session alone is insufficient.

The pinned NixOS SSH module uses `stopIfChanged = false` and `KillMode = "process"`
to preserve established SSH child sessions during daemon replacement. These
settings do not preserve a broken VPN route, firewall policy, or authentication
configuration. Keep key-only authentication and pinned host identity checks.

No rebuild command guarantees SSH after arbitrary failures. For changes to SSH,
VPN, firewall, kernel, or boot configuration, stage with `nhb` and arrange console
or out-of-band recovery before the separately authorized reboot. Staging leaves
the current running SSH configuration in place; it does not prove the next boot
will be reachable. The automatic rollback of `safe-switch` cannot roll back
database or shared-runtime mutations; by policy it is still armed, and the data
is reconciled over SSH afterwards (see
[safe remote activation](#safe-remote-activation)). A failed activation
requires inspection, not an automatic reboot.

On gc-10, an October 8, 2026 `test` activation installed LX-Annotate 1.4.9,
while the persisted generation retained 1.3.12. The October 12 reboot exposed
this mismatch and the downgrade guard stopped startup. The activation log does
not establish whether `test` was requested directly or invoked by a helper.

NixOS generation rollback does not restore the shared virtualenv or database.
For these hosts, the rollback suggestions elsewhere in this guide require an
independently verified compatible application/database pair. Preserve the
downgrade and migration checks; recover using a reviewed compatible persistent
generation. Older generations do not acquire this new pre-switch check.

## Add a new host

Use [Getting Started](getting-started.md#install-a-host) for the full checklist.
If any contents must survive, choose the [preservation workflow](boot-storage-quickstart.md#preserve-an-existing-installation)
before preparing disks. For an already encrypted system, run
`devenv shell luxnix inspect <host>` on that host and review the results before
deploying changes.

### Prepare a fresh installation

On the target, boot a verified NixOS USB in UEFI mode and collect the
[hardware record](hardware-setup.md#fresh-installation-without-devenv) at the
console. Local installation requires no SSH login. If you arrange remote
assistance, verify the live system's temporary SSH fingerprint independently.
The installed host gets its own identity.

On a trusted controller with Nix, flakes and Devenv, run
`devenv shell luxnix install`. Choose **+** to register a host or its name to
resume preparation. The guide builds a host-specific bundle and can export
a Nix cache to separate data media. Keep the boot USB available.

### Review the host configuration

Review the guide’s changes on the controller. If preparing the host manually,
use the same inputs and generation steps.

1. Check the target and its groups in `ansible/inventory/hosts.ini`.
2. Put durable host values in `ansible/inventory/host_vars/<host>.yml` and
   shared defaults below `ansible/inventory/group_vars/`.
3. When Home Manager is needed, add the host to
   `ansible/inventory/home-hosts.yml` and its values below
   `ansible/inventory/host_vars/home/<host>.yml`. A Home-only host does not need
   a fake remote inventory entry.
4. For manual generation, run `devenv tasks run autoconf:check`, then
   `devenv tasks run autoconf:generate`. Review changes across all hosts.
5. Review the generated outputs without editing them directly:
   - `systems/x86_64-linux/<host>/default.nix`: Required for every exported
     NixOS host configuration.
   - `homes/x86_64-linux/<user>@<host>/default.nix`: Required only when the host
     has a Home Manager configuration.
6. Inspect the system entry point's imports and add only the adjacent files the
   selected host needs:
   - `disks.nix`: Required when the host entry point imports it for a disko-based installation.
   - `hardware-configuration.nix`: Required only when the host entry point imports generated hardware configuration.
7. If the entry point imports generated hardware configuration, copy only the
   relevant fields from the installer output into `hardware-configuration.nix`.
8. If the entry point imports `disks.nix`, confirm its disk identifiers match
   the target hardware.

### Credentials and local preflight

Choose a [first administrator password](admin-passwords.md#6-install-on-a-new-machine)
on the target or stage the managed hash on encrypted media. A new password
does not replace other required credentials. Keep controller vault keys off
the live system.

Review and commit the release. For independent verification, replace
`<host>` with the registered name and run these checks on the controller.
They evaluate and preview the system build. The guide prepares the installer separately.

```bash
nix eval ".#nixosConfigurations.<host>.config.system.build.toplevel.drvPath"
nix build --dry-run --no-update-lock-file ".#nixosConfigurations.<host>.config.system.build.toplevel" --no-link
```

Once the inputs, scratch space and recovery margin fit, repeat the build
without `--dry-run`.

Optional full validation for all configured hosts:

```bash
./tests/run-configuration-tests.sh
```

### Install and verify at the console

Follow the [fresh installation checklist](boot-storage-quickstart.md#fresh-installation).
Make the bundle available on the live system, stage credentials and persistent
state, then use the [live wizard](boot-storage-quickstart.md#live-installation-wizard)
to check the host, release and every selected disk. Type the approval phrase
only if all listed contents can be erased.

After success, boot from the installed disk and follow
[first boot and registration](getting-started.md#first-boot-and-registration).
Verify console unlock, login, mounts and required services. Before remote
changes, pin the installed host key, run `devenv shell check-connectivity <host>`
on the controller and follow [safe remote activation](#safe-remote-activation).

### Deployment failure and recovery

- For an [interrupted fresh installation](boot-storage-quickstart.md#continue-an-interrupted-fresh-installation),
  keep the original bundle, journal and credential media. Preview with
  `--resume`. Never rerun formatting to bypass a missing checkpoint.
- For an [interrupted preservation migration](boot-storage-migration.md#interrupted-setup),
  keep the same plan, journal and independent backups. An older unencrypted
  boot generation cannot open a newly encrypted root.
- For a failed update, retain logs and generations and check
  [activation status](#safe-remote-activation) before retrying. Verify
  compatibility with current storage and application data before rollback.

### Study laptops that send to the central hub

A study laptop is not hub-ready merely because its base NixOS configuration
boots. After completing the host checklist, follow
[Add a Machine to Vault-Backed Hub Transfer](./vault-hub-machine-enrollment.md)
in full. That runbook covers both sides of the declarative `NetworkNode`
configuration, Vault AppRole enrollment, mTLS, the per-site request secret, the
hub X25519 envelope-recipient key, local storage master-key separation,
deployment order, acceptance checks, a disposable transfer, and the controlled
first Django-superuser bootstrap on `gs-02`.

Do not copy credentials from another `gc-*` host. Every site has its own
AppRole identity, mTLS private key, and request-authentication secret. Only the
hub's public X25519 recipient key and public CA certificates are distributed;
the hub recipient private key, Vault unseal shares, and each node's application
master key remain inside their respective security boundaries.

## LX-Annotate rollout to study machines

The playbook targets the intersection of `active_clients`, `lx_annotate_site`, and
`endoreg_client`, the same site selection used for hub enrollment. Review the
inventory addresses, checkout revision, and locked inputs before a switch.
Start with a single study machine to verify the release before targeting the
whole group.

```bash
devenv shell lx-annotate-study-rollout --limit endoreg_client -e lx_annotate_rollout_mode=switch --list-hosts
devenv shell check-connectivity 'active_clients:&lx_annotate_site:&endoreg_client'
devenv shell lx-annotate-study-rollout --limit endoreg_client -e lx_annotate_rollout_mode=switch --check
```

Use `--limit gc-06`, for example, for a single authorized study machine.
`--check` probes SSH and reports the selected action. Each live run repeats
the probe. Review unreachable hosts in the output and retry them when they
are back online. A failed switch or package install is reported as a failure.

- **Switch the LX-Annotate runtime.** Set the runtime package in the canonical
  configuration and commit the reviewed revision. The playbook runs
  `safe-switch` from the controller, one host at a time. It builds and
  activates the full NixOS generation, shows the impact, and asks for each
  hostname in an interactive terminal. The usual SSH verification and
  rollback watchdog apply. [Safe remote activation](#safe-remote-activation)

  ```bash
  devenv shell lx-annotate-study-rollout --limit endoreg_client -e lx_annotate_rollout_mode=switch
  ```

- **Apply study packages.** Deploy the desired pins first. The playbook
  restarts the rollout unit one host at a time and waits for the installer
  to finish. Use `--ask-become-pass` when the selected hosts share a sudo
  password, or run with a host-specific limit if they use different passwords.
  Verify the installed versions in LX-Annotate Administration. [Study package rollout](guides/lx-package-channel.md#plan-and-apply-a-study-package-rollout)

  ```bash
  devenv shell lx-annotate-study-rollout --limit endoreg_client -e lx_annotate_rollout_mode=packages
  ```

## Notes on old commands in historical docs

Older docs may reference scripts such as `deploy-authorized-key.sh` or `deploy-openvpn-certificates*.sh`. Those scripts are not present in this repository; use the flow above.
