# Getting Started

Use this guide to prepare and install a LuxNix host. You can also inspect an
existing configuration locally before deciding whether to deploy it.

Choose [study client](#study-client) or [laptop](#laptop) first. A laptop
used for a study needs both checklists. Then follow [installation](#install-a-host)
and [first boot](#first-boot-and-registration) in order.

Before installation, complete the [Machine Setup Secrets Checklist](machine-secrets-checklist.md)
to identify credentials to deliver and secrets provisioned by the selected roles.

For a concise, machine-readable index of repository paths and commands, see
[`luxnix.yml`](https://github.com/wg-lux/luxnix/blob/main/luxnix.yml). Its workflow risk labels distinguish read-only
inspection from local-state and remote deployment operations.

## Who this is for

- You are installing or reprovisioning a LuxNix host.
- You have local console access for installation and a controller for later SSH access.
- You want one reliable path from clone to first successful deploy.

## Components you need

- `luxnix` repository (this repository)
- Nix with flakes enabled on the control machine
- Devenv for cataloged tasks and shell wrappers
- A local, git-ignored `.env` with `HOME_DIR` and `WORKING_DIR` ([Prepare the local environment file](./development.md#prepare-the-local-environment-file))
- SSH keypair on the control machine (default: `~/.ssh/id_ed25519`)

Notes:
- The Python admin package is part of this repository as `lx_administration/`.
- Older docs may mention `luxnix_administration`; use `lx_administration`.

## Read command examples

Run control-machine commands from the repository root. Replace values in angle
brackets before running a command; do not paste the brackets literally.

| Value | How to choose it |
| --- | --- |
| `<host>` | A host returned by the discovery command below, matching the intended machine |
| `<target-ip>` | The independently confirmed address of that machine in the installer |
| `<staging-root>` | The protected directory prepared by the admin password installation guide |

A **flake** is the repository's Nix entry point; `flake.lock` records its pinned
dependencies. **Inventory** is the host and group data under `ansible/inventory/`.
**Autoconf** turns that data and templates into configuration files.
**Activation** applies a built configuration to a machine.

## Inspect an existing host locally

With Nix and flakes enabled, run:

```bash
nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
```

Expect a JSON list of host names. For a local evaluation or build of an existing
configuration, choose one and use the commands in step 5 below, replacing
`<host>`. If you change inventory inputs first, validate and regenerate them as
shown in step 4. Stop after evaluation and build if you only want to inspect the
configuration; connectivity checks and subsequent steps concern deployment.

## Study client

Before generating the host, agree on the site hostname, VPN address, center key,
operator, data custodian, storage capacity and backup destination. Obtain approval
for the study and its data flow separately from machine enrollment.

1. Reserve one unused VPN address. In `ansible/inventory/hosts.ini` give the
   hostname a single `ansible_host` under `[all]`. Add the same name to
   `active_clients`, `operator_unlocked_secrets`, `gpu_client` and
   `endoreg_client`. Check the GPU and driver requirements before adopting the
   GPU profile. Include `hub_enrollment_admin_access` if gs-02 is the controller.
2. In `ansible/inventory/host_vars/<host>.yml` set `luxnix_dev_repo` to the
   durable deployment checkout. Under `host_roles` set
   `endoreg-client.defaultCenterKey` to the approved database key. Under
   `host_luxnix` explicitly set `vault.client.auth.deferUntilProvisioned` to
   `"false"` unless the temporary host exception in the enrollment guide is
   needed. Verify the evaluated center, outbound mTLS, DNS, trusted CA, clock,
   VPN routing and OIDC redirect addresses. Keep shared defaults in the group.
3. Register exactly one matching receiver node in the gs-02 inventory. Follow
   [Add a new site](vault-hub-machine-enrollment.md#add-a-new-site-to-the-configuration)
   for the node fields and shared-secret path. Confirm the center exists on
   both sides before running node provisioning. Build both hosts, review their
   generated configurations together and deploy the receiver first.
4. Arrange the [site credentials](machine-secrets-checklist.md) with their owners.
   Include the enabled client account, VPN certificate and matching private key,
   Keycloak client registration, application keys, identity salt custody and
   recovery copies. Distinguish files required by the installer from keys
   created by the service or delivered by the hub. If a required input is
   unavailable, stop before erasure. Never clone a site's identities.
5. For a separate media disk, match every Disko by-id path and serial to the
   profile. Confirm the application and database mountpoints, space for imports
   and retention, GPU support, and a tested independent restore. Keep transfers
   and clinical input out of acceptance testing until both sides are approved.

## Laptop

1. Decide whether this is a managed NixOS machine or a Home Manager profile on
   an existing OS. A Home-only entry uses the two Home Manager inputs in step 3
   below and skips disk installation and remote inventory registration.
2. For managed NixOS, reserve a unique hostname and VPN address under `[all]`
   and add the host to `active_clients` and `operator_unlocked_secrets`.
   A general-purpose laptop needs no study groups, receiver node or AppRole.
   Select the actual desktop, accounts, locale, keyboard and Home Manager users.
   Review the inherited administrator keys with the machine owner.
3. Connect AC power. Record UEFI support, storage controller and disk identity,
   CPU microcode, graphics adapters and PCI IDs, Wi-Fi firmware, wired adapter
   and keyboard layout. Use `intel_gpu_laptop` only if its Intel and NVIDIA
   PRIME assumptions match. Check initrd modules for the internal disk and
   keyboard. Verify the early-boot keyboard layout before choosing a passphrase.
4. Use the single-disk EFI and encrypted Btrfs layout unless the hardware calls
   for additional independent data disks. Review encrypted swap or disable it.
   Do not assume hibernation works without a verified encrypted resume device.
   Keep the recovery copy separate from the laptop.
5. After [first boot](#first-boot-and-registration), test login without a network,
   Wi-Fi, VPN, audio, graphics, external displays, lid close, suspend and resume,
   battery operation and a second cold boot. Test recovery with the owner.
   [Remote unlock](remote-unlock-laptop.md) is a later opt-in for a stable
   wired LAN with console fallback.

## Install a host

New client and server installations require `boot-luks` with LUKS2 root.
The former `unencrypted-root` installation path is retired and rejected.
Use the [fresh encrypted installer](boot-storage-quickstart.md) for new or
explicitly disposable machines. Existing contents that must survive use the
separate `luxnix migrate` workflow.

The steps below prepare a reviewed configuration and installer bundle. Preparation
does not authorize erasure: the live installer verifies the selected hardware
and requires separate typed consent. Retain independent recovery access and any
application keys or data still needed elsewhere. For local development only,
continue with [Development](development.md).

1. Boot trusted NixOS installer media in UEFI mode on the selected machine.
   Work at its console. Record the [hardware identifiers](boot-storage-quickstart.md#fresh-installation)
   and separate the installer, target and credential disks. Keep the target
   unmounted and installer swap disabled. Remote installation assistance
   requires independent verification of the temporary SSH identity.
2. Clone LuxNix on the control machine:
   - `git clone https://github.com/wg-lux/luxnix.git`
   - `cd luxnix`
3. Select and configure the target hostname:
   - Discover existing exported hosts with
     `nix eval --json '.#nixosConfigurations' --apply builtins.attrNames`.
   - For a new remote host, add it to `ansible/inventory/hosts.ini`, including
     the appropriate inventory groups, and add its durable values below
     `ansible/inventory/host_vars/<host>.yml`.
   - Only `active_clients` receives generated systems. Check the hostname is
     unambiguous in inventory and is distinct from any group. Use
     `template_name: main` for the standard system template. Review the
     `host_luxnix` storage layout, persistent root identity and hardware
     settings. Exclude legacy container mounts from a fresh layout.
   - Put shared values below `ansible/inventory/group_vars/`; its `README.md`
     documents ownership and load order.
   - When Home Manager is needed, add the host to
     `ansible/inventory/home-hosts.yml` and add its values below
     `ansible/inventory/host_vars/home/<host>.yml`.
4. Validate and generate the derived configurations:
   - `devenv tasks run autoconf:check`
   - `devenv tasks run autoconf:generate`
   - Review `systems/x86_64-linux/<host>/default.nix` and the optional generated
     home entry; do not edit either output directly.
   - Add or verify adjacent `disks.nix` and `hardware-configuration.nix` only
     when the generated system entry point imports them. See
     [Hardware Setup](./hardware-setup.md).
   - Ensure the host disk module applies `../encrypted-layout.nix`, the system
     has one EFI partition and one `cryptroot`, and the evaluated admin has
     sudo, an explicit login key and a persistent hash file. Include new inputs
     and generated entries in the reviewed Git release. Use a clean checkout
     outside `/tmp` and retain its commit and lock-file digest.
5. Run preflight checks:
   - `nix eval '.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath'`
   - `nix build '.#nixosConfigurations.<host>.config.system.build.toplevel' --no-link`
   - Before remote operations on an already pinned host, run
     `devenv shell check-connectivity <host>`. A blank machine can complete
     local installation before its permanent SSH identity exists.

   Evaluation should print a `/nix/store/…drv` path. A successful build exits
   with status zero; `--no-link` creates no `result` link. Evaluation and build
   may download dependencies or populate the local Nix store, but do not
   activate the configuration. The connectivity check contacts the target and
   must succeed before deployment.

6. Prepare the admin credential using the canonical
   [Admin Password Creation and Rotation](admin-passwords.md) guide:
   - Create, import, validate and export the host's unique password/hash pair.
     On first registration use inventory synchronization during
     `vault-bootstrap` so the local Ansible Vault creates the host PSK. Check
     the export scope with the custodian. Keep controller keys off the target.
   - Stage the protected runtime hash for first activation as described under
     [Install on a new machine](admin-passwords.md#6-install-on-a-new-machine).
7. Prepare the fresh encrypted installer:
   - `devenv shell luxnix` shows setup guidance without changing state.
   - `devenv shell luxnix install --profile /absolute/host.yml` builds the pinned
     bundle from the administrator-prepared hardware profile.
   - Follow the [installation checklist](boot-storage-quickstart.md), using the
     verified account/application credential staging tree. Existing data is
     preserved only through the explicit migration workflow, never by fresh installation.
8. Remove installer media after the installer reports success. Keep the
   journal, custody media and matching bundle available for recovery.

## First boot and registration

At the target console, unlock root with the disk passphrase. Log in using the
separate admin password. Keep this session open while testing remote access.

```bash
hostnamectl --static
findmnt -no SOURCE,FSTYPE /
sudo cryptsetup status cryptroot
swapon --show
systemctl --failed
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Check the hostname, Btrfs root on the expected mapping, LUKS2, encrypted or
absent swap, and all required data mounts. Investigate failed units before
starting writers. Run `devenv shell luxnix inspect <host>` from the reviewed
checkout **on the installed machine**. Confirm administrator sudo and any
enabled client login. Apply the selected Home Manager profile with
`nh home switch` from its configured checkout when needed.

Compare the installed public host key against the console fingerprint. Record
the verified full public key for the hostname, `<host>.intern` and VPN address
in `conf/ssh-host-keys/known_hosts` and establish controller trust following
[SSH Host Identity](ssh-host-identity.md). The installer key expires with the
installer. Review and commit the pins before enrollment. Test a new admin
session and run `devenv shell check-connectivity <host>` on the controller.
Retain the console until both succeed.

### Complete study registration

From the reviewed controller checkout, confirm the site and receiver revisions
and the exact target before requesting a short-lived token from the custodian.
The enrollment command changes both hosts and can start queued transfers.

```bash
devenv shell vault-site-preflight <host> --controller
devenv shell check-connectivity <host>
devenv shell check-connectivity gs-02
devenv shell enroll-reachable-hub-sites --site <host> --ask-sudo-password
```

Use the [enrollment procedure](vault-hub-machine-enrollment.md#enroll-a-configured-site)
for the private prompts. Refresh managed secrets on the site, remove any
temporary defer exception, regenerate and deploy the reviewed configuration.
Check [both sides](vault-hub-machine-enrollment.md#verify) for authentication,
certificate identity and renewal, node provisioning, envelope keys and workers.
Test application login and one approved nonclinical transfer with a matching
receiver receipt. On a failed run, reconcile the existing identity before
retrying. Never mint replacement credentials just to clear a failed check.

Record the operator, host, release, locked inputs, storage and login results,
SSH fingerprint, backup restore result and outstanding exceptions. For a site,
include the approved center, receiver and acceptance record. Keep values,
tokens and raw diagnostic logs out of the record.

## Preflight checklist

Run these before a production deploy:

- Host exists in flake outputs:
  - `nix eval --json '.#nixosConfigurations' --apply builtins.attrNames`
- Target reachable over SSH:
  - `devenv shell check-connectivity <host>`
- Optional full-repo config validation:
  - `./tests/run-configuration-tests.sh`
- Deploy from the controller checkout:
  - `devenv shell safe-switch <host>` (add `--action boot` to stage for the
    next reboot); see
    [Safe remote activation](deployment-guide.md#safe-remote-activation)

## Canonical vs aliases

Always use canonical commands in documentation and runbooks:

- Remote host OS switch: `devenv shell safe-switch <host>` from the controller
  checkout; stage for the next boot with
  `devenv shell safe-switch <host> --action boot`. Never run `nixos-rebuild
  switch`, `nh os switch` or `nho` over SSH on a remote host; see
  [Safe remote activation](deployment-guide.md#safe-remote-activation).
- Local OS switch, only in a terminal on the machine you are sitting at:
  `nh os switch . --accept-flake-config`. The connectivity guard refuses
  `sudo nixos-rebuild switch --flake '.#<host>'` and its alias `nho` when
  network, VPN or SSH units restart, because they activate through
  `systemd-run`; see the [LuxNix Cheatsheet](https://github.com/wg-lux/luxnix/blob/main/LxCheatsheet.md).
- Local stage next boot without live activation: `sudo nixos-rebuild boot --flake '.#<host>'` (alias: `nhb`)
- Update inputs only: `nix flake update --flake <checkout>` (alias: `nhu`)
- Home switch: `nh home switch` (alias: `nhh`)
- GC: `nix-collect-garbage -d` (alias: `cleanup`)

Rebuild aliases require `LUXNIX_FLAKE` and `LUXNIX_HOST`; they do not use `nh`'s
temporary activation. Follow the [SSH deployment checks](deployment-guide.md#ssh-access-during-updates)
and retain console recovery for changes that could break remote access.

## If deployment fails

- Start with [Common Errors](https://github.com/wg-lux/luxnix/blob/main/CommonErrors.md).
- Then review:
  - `logs/connectivity-*.log`
  - `tests/eval-logs/*.log`

For an installer failure, leave the target in the installer, preserve the
in-place conversion journal, and follow the interrupted-conversion recovery procedure before retrying.
For an activation failure on an existing installation, select the previous
NixOS generation in the boot menu or run `nh os rollback` in a terminal at the
host's console (`safe-switch` rolls back on its own; see
[Safe remote activation](deployment-guide.md#safe-remote-activation)), then
verify SSH, `/run/current-system`, mounts, and critical services. Restore
host-specific files from the approved backup if required, regenerate from the
canonical inventory, and repeat all preflight checks before deployment. Treat
the procedure as incomplete until those checks pass.
