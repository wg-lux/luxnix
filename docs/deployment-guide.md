# Deployment Guide

This guide describes how to deploy a LuxNix host with current repository tooling.

For a first-time setup flow, start with [Getting Started](./getting-started.md).

Before restarting or shutting down an LX-Annotate host, follow the central
[worker lifecycle rules](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/Workers.md#activation-and-shutdown).
Shutdown waits for workers to stop within their configured grace periods,
including the longer FFmpeg allowance; plan maintenance around active tasks.

## Upgrading existing s-01 and s-02 servers

Schedule separate console windows. Keep the VPN on `s-01` available while
upgrading `s-02` first. If `s-02` is unreachable, check the provider console,
instance identity, public ingress target and authoritative Keycloak database
before powering it on. Public DNS and a working login page cannot identify the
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
   Include PostgreSQL roles and the Keycloak database on `s-02`. Test restoration
   in isolation. Verify the [terminology token and TLS prerequisites](guides/lx-terminology.md)
   before starting that service.
4. Confirm the target address and scope with the operator. Follow
   [safe remote activation](#safe-remote-activation) for one host at a time,
   using `--action boot`. Retain the previous generation and console access.
   A live-switch watchdog cannot recover a failed disk unlock.
5. After an attended reboot, check storage, failed units and a fresh SSH login.
   Verify Keycloak login and database continuity on `s-02`, then test VPN
   connectivity from a separate client after upgrading `s-01`. If boot fails,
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

## Scope

- Example host names: `gc-02`, `s-02`, etc.
- Existing-host root conversion: in-place LUKS2, followed by install-only boot configuration
- Control machine: host where this repository is cloned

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

## Updating an existing LX-Annotate host

Use `nixos-rebuild switch` for a persistent live update after the source, build,
connectivity, and target checks above. Run on the explicitly selected host from
the reviewed checkout. The generic native command is cataloged as `rebuild-host-switch` in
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

## Prerequisites

- Nix + flakes enabled on the control machine
- SSH keypair on control machine (`~/.ssh/id_ed25519` by default)
- Target machine booted into NixOS installer
- Existing host inputs are present in the Ansible inventory, or you are ready
  to add them in the next section.

## 1. Prepare target machine (NixOS installer)

On target machine:

```bash
passwd
ip a
mkdir -p ~/.ssh
chmod 700 ~/.ssh
nano ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

On control machine, copy your key if needed:

```bash
cat ~/.ssh/id_ed25519.pub
```

Verify SSH access from control machine:

```bash
ssh nixos@<target-ip>
```

## 2. Prepare host configuration

On the control machine:

1. Add a new remote target to `ansible/inventory/hosts.ini` and its appropriate
   inventory groups. Existing hosts should already be present there.
2. Put durable host values in `ansible/inventory/host_vars/<host>.yml` and
   shared defaults below `ansible/inventory/group_vars/`.
3. When Home Manager is needed, add the host to
   `ansible/inventory/home-hosts.yml` and its values below
   `ansible/inventory/host_vars/home/<host>.yml`. A Home-only host does not need
   a fake remote inventory entry.
4. Run `devenv tasks run autoconf:check`, then
   `devenv tasks run autoconf:generate`.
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

## 3. Prepare managed admin credentials

Follow [Admin Password Creation and Rotation](admin-passwords.md) for private
input creation, paired import, mandatory validation and encrypted export.
For a new installation, follow its runtime-hash staging procedure before first
activation. A missing hash fails activation; no shared fallback is installed.
For an existing account, use its scoped rotation workflow and acceptance checks.

## 4. Preflight checks

Run before deployment:

```bash
# Host evaluates
nix eval ".#nixosConfigurations.<host>.config.system.build.toplevel.drvPath"

# Host builds
nix build ".#nixosConfigurations.<host>.config.system.build.toplevel" --no-link

# Connectivity via Ansible inventory
devenv shell check-connectivity <host>
```

Optional full validation for all configured hosts:

```bash
./tests/run-configuration-tests.sh
```

Record the evaluation, build, connectivity, and hardware checks before
continuing. If any check fails, stop, correct the canonical inventory or
template input, regenerate, and repeat the preflight; do not start an
installer deployment from a failed or stale result.

## 5. Install encrypted storage

Fresh LUKS2 installation is the default for new or explicitly disposable machines.
Run `devenv shell luxnix` for non-destructive setup guidance, then prepare the
reviewed bundle with `devenv shell luxnix install --profile /absolute/host.yml`.
Follow the [installation checklist](boot-storage-quickstart.md) for credentials,
trusted installer media and the separate typed erasure approval.

Already encrypted machines use `devenv shell luxnix inspect <host>` before applying
matching configuration. Existing plaintext contents that must survive use
`devenv shell luxnix migrate`; its backup/recovery gates remain mandatory.
Unsupported preservation layouts stop without a formatting fallback. Never reuse
an old erase/restore plan or infer disposal approval from an earlier operation.

### Deployment failure and recovery

Preserve the plan, journal and independent backups. Follow the
[interrupted setup procedure](boot-storage-migration.md#interrupted-setup) using
the same plan. Do not delete journals or restart through a disk formatter.
An older unencrypted boot generation cannot open a newly encrypted root.

## 6. Post-install on target host

```bash
# Canonical commands
sudo nixos-rebuild switch --flake .
nh home switch

# Aliases (if enabled)
# nho
# nhh
```

If using a boot decryption stick, continue with
[Hardware Setup](./hardware-setup.md#boot-decryption-setup).

Validate the active generation, SSH access, expected mounts, and critical
services before cleanup. If activation or acceptance fails, retain the failed
generation and logs, boot or switch to the previous known-good generation,
restore any host-specific files from the approved backup, and repeat the
preflight before another activation. Do not remove temporary worktrees or GC
roots until recovery is no longer needed.

### Encrypted storage

The canonical client and server target is [boot LUKS storage](boot-storage-quickstart.md).
Verify the actual disk layout before deployment: selecting this configuration
does not encrypt an existing plaintext root. Hosts still using containers follow
[legacy recovery](legacy-storage-recovery.md) until explicit reprovisioning and
acceptance. Root unlock and application-secret delivery are separate gates.

## 7. Add a new host checklist

1. Add the remote target to `ansible/inventory/hosts.ini` and the appropriate
   inventory groups.
2. Add durable host inputs below `ansible/inventory/host_vars/<host>.yml` and
   shared defaults below `ansible/inventory/group_vars/`.
3. When an admin Home Manager configuration is needed, add the host to
   `ansible/inventory/home-hosts.yml` and its values below
   `ansible/inventory/host_vars/home/<host>.yml`.
4. Add deliberately hand-maintained disk, boot, or hardware files beside the
   system entry point only when its imports require them.
5. Run `devenv tasks run autoconf:check`, then
   `devenv tasks run autoconf:generate`.
6. Review generated outputs without editing them directly. Correct their
   Inventory, template, or Autoconf inputs instead.
7. Run preflight checks, then follow the fresh encrypted installation checklist.
   Select explicit preservation migration when existing contents must survive.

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

The playbook targets the intersection of `active_clients`, `gpu_client`, and
`endoreg_client`, the same site selection used for hub enrollment. Review the
inventory addresses, checkout revision, and locked inputs before a switch.
Start with a single study machine to verify the release before targeting the
whole group.

```bash
devenv shell lx-annotate-study-rollout --limit endoreg_client -e lx_annotate_rollout_mode=switch --list-hosts
devenv shell check-connectivity 'active_clients:&gpu_client:&endoreg_client'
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
