# Glossary

This page explains the words used throughout the LuxNix documentation. It is
written for new developers and for readers without a system-administration
background. Each entry gives a short, plain-language meaning and links to the
guide that holds the details.

Where the repository does not establish a fact, this page says so instead of
guessing. Host names below are examples already used in the guides; the
canonical list of machines and their groups is the inventory (see
[Find out what a machine does](#find-out-what-a-machine-does)).

## The project

**LuxNix**: This repository. It holds the configuration for a group of Linux machines
(the *fleet*) so that each machine can be rebuilt the same way from version
control, with security-focused defaults. Its users are the administrators who
install and update the machines and the developers who change the
configuration. Clinical staff use the applications it deploys, not LuxNix
itself. See [Architecture](architecture.md).

**Fleet**: All machines managed by LuxNix. A change to a shared module or group setting
can affect every machine in the fleet, not only the one being worked on. See
the [Deployment Guide](deployment-guide.md).

**LX-Annotate (`lx-annotate`)**: A web application, developed in a separate repository, that LuxNix installs
and runs on site machines and on the hub. In it, authorized users sign in,
validate anonymization, review and annotate videos, and mark approved,
processed data for transfer to the central hub. LuxNix owns how it is
installed, started, stored and secured; the application's own logic lives
upstream. See the
[Clinical Hub Transfer guide](clinical-hub-transfer-guide.md) and the
[Service Module Pattern](deploying-services-lx-annotate-style.md).

**endoreg-db**: The separate backend software package used by LX-Annotate. It defines the
database layer, database migrations and background jobs (for example video
preparation and hub pseudonyms). Its version is part of the selected
LX-Annotate release. See [Database Ownership](database-ownership.md).

**EndoReg**: The project name shared by endoreg-db, the `endoreg-client` machine role and
the public services under the `endo-reg.net` domain (for example the Keycloak
login). The repository does not spell out what the name stands for.

**lx-ai**: An optional training service (`services.luxnix.lxAiLocal`, switched on with
`roles.endoreg-client.lxAi`). It generates training frames, trains models and
stores checkpoints, and can read the protected videos that LX-Annotate
produces. It shares its database settings with the EndoReg client role; see
[Database Ownership](database-ownership.md).

**Feature tracking**: Two related things. The `feature-tracking/` directory is the repository's
readiness tracker for cleanup and production-readiness work: a feature counts
as done only when every required criterion has verified evidence. *System
feature tracking* is a runtime service that records which application
features are deployed on a machine. See the
[tracker README](https://github.com/wg-lux/luxnix/blob/main/feature-tracking/README.md)
and [System Feature Tracking](system-feature-tracking.md).

## Machines and roles

**Host**: One managed machine. Each host has a short name such as `gc-09` or `gs-02`.
See [Architecture](architecture.md).

**Host name prefixes**: The first letters of a host name indicate its kind. The README describes
`gc-*` as development workstations, `gs-*` as GPU servers, `s-*` as base or
service servers and `c-*` as client-type hosts. In the inventory, every
`gc-*` host is also a GPU client, and most are Intel/NVIDIA laptops that run
LX-Annotate as site machines. `lx-test` is a separate, hardware-neutral test
host. See [Supported Host Types](https://github.com/wg-lux/luxnix/blob/main/README.md#supported-host-types).

**Controller (control machine)**: The administrator workstation that holds the LuxNix checkout and runs the
commands that build and deploy other hosts. "Controller" and "control
machine" mean the same thing; gc-02 is the example used in the guides. See
[Getting Started](getting-started.md) and the
[RAM migration environment](migration-environment.md).

**Hub (central hub)**: The central server that receives approved, processed data from site machines
and also runs the hub secrets server. The guides name gs-02 as the current
hub. In LX-Annotate configuration this is the deployment role `central_hub`.
See the [Clinical Hub Transfer guide](clinical-hub-transfer-guide.md).

**Site (site node)**: A machine at a clinical center that runs LX-Annotate locally and sends data
to the hub. In LX-Annotate configuration this is the deployment role
`site_node`. See [Machine Enrollment](vault-hub-machine-enrollment.md).

**Hub export and hub transfer**: *Hub Export* is the LX-Annotate page where a user marks a validated resource
for the hub. The *hub transfer* is the automatic, encrypted sending of that
resource from the site to the hub. Raw clinical media is never eligible. See
the [Clinical Hub Transfer guide](clinical-hub-transfer-guide.md).

**Center and center key**: A *center* is one clinical institution whose machines belong together. Its
*center key* is a short identifier (`roles.endoreg-client.defaultCenterKey`),
for example `university_hospital_wuerzburg`. A *center identity salt* is a
secret shared by a center's machines so that records sent to the hub carry
pseudonyms the hub cannot reverse. See
[Center Identity Salt Activation](center-identity-salt-activation.md).

**Role and profile**: A *role* (for example `roles.endoreg-client`) is a reusable bundle of
settings that turns a host into a particular kind of machine. A *profile* is
a bundle of defaults for a repeated host shape. See
[Architecture](architecture.md).

**Keycloak and Nextcloud**: Keycloak is the login service (identity provider) at `keycloak.endo-reg.net`;
LX-Annotate and Nextcloud can sign users in through it. Nextcloud is the file
sharing service at `cloud.endo-reg.net`. See
[Internal Service Login](https://github.com/wg-lux/luxnix/blob/main/README.md#internal-service-login-project-specific)
and [Hub Secret Delivery](hub-secret-delivery.md).

**AGLNet**: The OpenVPN private network that connects fleet machines. See
[Network Architecture](network-architecture.md).

## Find out what a machine does

There is no static table of machines in the documentation, on purpose: the
inventory is the single source, and copies go stale. To learn what a host does,
look up its groups and then the settings those groups apply.

1. List the hosts that the flake can build:

    ```bash
    nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
    ```

2. Show the inventory groups of one host (replace `gc-09` with a host from
   step 1). This prints group names only, not addresses:

    ```bash
    awk -v h=gc-09 '/^\[/{g=$0; next} $1==h{print g}' ansible/inventory/hosts.ini
    ```

3. Read the matching files in `ansible/inventory/group_vars/` and the host's
   own `ansible/inventory/host_vars/<host>.yml`. Host values override group
   values; see the
   [variable ownership guide](https://github.com/wg-lux/luxnix/blob/main/ansible/inventory/group_vars/README.md).

4. Ask the evaluated configuration directly. These commands are read-only:

    ```bash
    # central_hub, site_node or standalone
    nix eval --json '.#nixosConfigurations.gs-02.config.services.luxnix.lxAnnotateLocal.runtime.deploymentRole'
    # does the host run the EndoReg client role, and for which center?
    nix eval --json '.#nixosConfigurations.gc-09.config.roles.endoreg-client.enable'
    nix eval --json '.#nixosConfigurations.gc-09.config.roles.endoreg-client.defaultCenterKey'
    ```

The main inventory groups, as defined by their group variables and the
playbooks that use them:

| Group | What membership means |
| --- | --- |
| `active_clients` | Hosts currently in use; hub enrollment and study rollout target its members that are also in `lx_annotate_site` and `endoreg_client`. |
| `managed` | Hosts that receive the Ansible managed-host baseline (`ansible/site.yml`). |
| `operator_unlocked_secrets` | Hosts with operator-unlocked encrypted storage for secrets and application data; kept aligned with `active_clients`. |
| `base_server` | Servers: enables the base-server role and the AGLNet VPN client. |
| `gpu_server` | GPU servers: base-server and GPU-server roles, LX-Annotate monitoring, NVIDIA video encoding, an external database and a host-local, in-memory Celery broker. |
| `gpu_client` | NVIDIA client machines: EndoReg client role, VPN client, NVIDIA driver and NVENC video profile. |
| `lx_annotate_site` | LX-Annotate hub sites, with or without a GPU: wheel mode, monitoring, remote annotation tunnel, Vault client and outbound hub transfer. |
| `intel_gpu_laptop` | Shared hardware settings for Intel/NVIDIA laptops. |
| `endoreg_client` | Enables the EndoReg client role (LX-Annotate and its database) with gs-02 as the central node. |
| `endoreg_central_hub` | The central LX-Annotate hub (gs-02): hub mode, the mTLS transfer API, node provisioning and the Django central-node flag. |
| `inactive` | Hosts that are not physically present. Their host variables stay as a reference; no system is generated for them. |
| `hub_enrollment_admin_access` | Hosts that the hub's administration key may reach for enrollment. |
| `openvpn_host` | The host that runs the AGLNet VPN server. |
| `nginx_host`, `keycloak_host`, `nextcloud_host` | Hosts that receive the web proxy, Keycloak and Nextcloud setup. |
| `storage_persisting_extern` | Hosts whose EndoReg client storage lives on an external drive. |
| `core_dev_ssh_access` | Hosts that accept SSH keys of named developers. |
| `tmux_hosts` | Default host set for the inventory Tmux commands. |
| `high_rmem_wmem`, `language_english` | Network buffer sizes and system language. |

## Configuration pipeline

**Nix and NixOS**: Nix is a tool that builds software and system configurations from exact
descriptions. NixOS is the Linux distribution configured entirely through
Nix. See [Getting Started](getting-started.md).

**Flake**: The repository's Nix entry point (`flake.nix`). Its lock file `flake.lock`
records the exact versions of every external input. See
[Getting Started](getting-started.md).

**Module**: A reusable piece of configuration that defines options and behavior, under
`modules/nixos/` or `modules/home/`. See [Architecture](architecture.md).

**Snowfall**: The library that arranges hosts, homes, modules and packages into the flake's
outputs by directory layout. See [Architecture](architecture.md).

**Home Manager**: The tool that configures a user's own environment (shell, editors, desktop
settings), separate from the system configuration. See
[Architecture](architecture.md).

**Inventory**: The Ansible files under `ansible/inventory/` that list hosts and groups
(`hosts.ini`) and their settings (`group_vars/`, `host_vars/`). It is the
source of fleet policy. See [Autoconf](autoconf.md).

**cmdb**: Local snapshots of host hardware facts under `ansible/cmdb/`. They may
contain sensitive details, stay on the controller and are never committed.
See [Autoconf](autoconf.md).

**Autoconf**: The pipeline that combines the inventory, local facts and templates into
generated host and home configuration files. Change its inputs and
regenerate; do not hand-edit its output. See [Autoconf](autoconf.md).

**Evaluation, build and activation**: *Evaluation* checks that a configuration can be resolved. *Building*
prepares all of its software locally. *Activation* applies it to a running
machine; only this step changes the machine. See
[Getting Started](getting-started.md).

**Generation**: One activated version of a host's configuration. A host keeps earlier
generations so it can boot or roll back to a previous one. See
[Activation Failure Recovery](activation-failure-recovery.md).

**Devenv**: The contributor environment that provides the documented commands
(`devenv shell <command>`, `devenv tasks run <task>`). See
[Development](development.md) and the
[command catalog](https://github.com/wg-lux/luxnix/blob/main/devenv/commands.yml).

## Secrets and security

**Vault (two different things)**: *HashiCorp Vault* is the hub secrets server on gs-02 from which enrolled
hosts fetch shared and per-host secrets. *Ansible Vault* is the separate,
encrypted local secret store on the controller (`~/.lxv`). They are
independent. See [Setup and Bootstrap](vault-setup.md) and
[Hub Secret Delivery](hub-secret-delivery.md).

**OpenBao**: An alternative product for the hub secrets server. Vault and OpenBao are a
configuration choice behind the same interface; currently every host uses
Vault. See [Secrets Server Backend](openbao.md).

**managed-secrets**: The LuxNix role and service (`managed-secrets-setup`) that writes a host's
secret files locally, including those fetched from the hub, before the
applications that need them start. See
[Service Module Pattern](deploying-services-lx-annotate-style.md).

**SOPS (sops-nix)**: A way to keep secrets encrypted in configuration and decrypt them on the
host with a per-host key. LuxNix has a documented setup path for application
secrets; no host uses it yet. See
[Application Secrets with sops-nix](sops-application-secrets.md).

**sync-secrets**: The Devenv command that deploys secrets from the controller's encrypted
store to hosts with an Ansible playbook. It changes remote secret state and
needs operator confirmation. See [Setup and Bootstrap](vault-setup.md).

**mTLS**: Mutual TLS: an encrypted connection where both sides prove their identity
with certificates. Site-to-hub transfers use it. See
[Hub Export Consumer Walkthrough](lx-annotate-hub-export-mtls-consumer-walkthrough.md).

**boot-LUKS**: The standard disk layout in which the whole root disk is encrypted (LUKS2)
and unlocked with one operator passphrase at boot. See the
[shared encryption contract](boot-storage-migration.md#shared-encryption-contract)
and the [Encrypted Storage Map](boot-storage-map.md).

**Operator-unlocked storage**: The LuxNix storage module (`luxnix.storage.operatorUnlocked`) that defines
encrypted volumes for secrets and application data, opened by a person
rather than by a network service. Applications start only when their storage
is present. See the [Encrypted Storage Map](boot-storage-map.md).

**Secure Boot**: Firmware checking that only signed boot files start. LuxNix signs
generations with a key held by the controller; no host has the key enrolled
in firmware yet. See
[Fleet Secure Boot](secure-boot.md).

**HLS**: HTTP Live Streaming, a video format split into small segments plus a
playlist. LX-Annotate plays videos in the browser through authenticated
HLS. See [lx-annotate Secure HLS](lx-annotate-secure-hls.md).

## Deployment

**Risk levels**: Every documented command has a risk label, from `read-only` to
`destructive-remote`, defined in the
[project map](https://github.com/wg-lux/luxnix/blob/main/luxnix.yml).

**safe-switch**: The only supported way to activate a remote host
(`devenv shell safe-switch <host>`). It builds on the controller, applies the
change on the host and rolls back automatically unless a fresh SSH login
confirms the host is still reachable. See
[Safe remote activation](deployment-guide.md#safe-remote-activation).

**check-connectivity**: The command that checks SSH access to a host or group before a remote
change. It connects to the hosts but does not change them. See the [Deployment Guide](deployment-guide.md).

**RAM migration environment**: A temporary system started in memory to encrypt an existing machine's root
disk in place. See [RAM migration](migration-environment.md).
