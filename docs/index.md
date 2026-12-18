# LuxNix Documentation

LuxNix configures and deploys the NixOS machines of the network: clinical
workstations, study laptops and central servers. Pick your task below; you do
not need to read every guide. Use the documentation from the same branch or
commit as the configuration you work on.

New here? Read [Getting Started](getting-started.md), then
[best practices and everyday workflows](best-practices.md). The
[glossary](glossary.md) explains project terms and host roles.

## Common tasks

| I want to | Go to |
| --- | --- |
| Change a machine's configuration | [Workflow: change a machine's configuration](best-practices.md#workflow-change-a-machines-configuration) |
| Activate the machine I am sitting at | [Workflow: activate the machine you are sitting at](best-practices.md#workflow-activate-the-machine-you-are-sitting-at) |
| Activate a remote machine | [Workflow: activate a remote machine](best-practices.md#workflow-activate-a-remote-machine) |
| Understand why a switch failed | [Workflow: find out why a switch failed](best-practices.md#workflow-find-out-why-a-switch-failed) |
| Install a package | [Package management](package-management.md) |
| Add a new machine | [Prepare the checkout](getting-started.md#start-on-bare-metal), then [continue a fresh installation](getting-started.md#continue-a-fresh-installation) |
| Continue an interrupted fresh install | [Resume with the original bundle, journal and credential media](boot-storage-quickstart.md#continue-an-interrupted-fresh-installation) |
| Encrypt an existing machine | [Canonical encryption contract](boot-storage-migration.md#shared-encryption-contract) |
| Continue at the RAM terminal | [Console checklist](migration-environment.md#already-at-the-ram-terminal) |
| Unlock a laptop's encrypted root over SSH | [Laptop remote unlock](remote-unlock-laptop.md) |
| Connect a machine to the VPN | [AGLNet VPN certificates, step by step](guides/aglnet-vpn-certificates.md) |
| Run LX-Annotate clinically | Verified LUKS2 root encryption is required. Run [`devenv shell luxnix setup`](getting-started.md#choose-a-root-encryption-workflow) before clinical use. |
| Understand client and server encryption | [Canonical encryption contract](boot-storage-migration.md#shared-encryption-contract): shared layout, login, server unlock and acceptance. |
| Set up an application | [LX-Annotate, Podman and Nginx setup](deploying-services-lx-annotate-style.md#choose-an-application) |
| See what changed in a release | [Operator change notes](changelog.md) |
| See what was deployed where | [Deployment log](deployment-log.md) |

If you only use a machine while an upgrade is planned, ask your operator for
the maintenance window; you do not need to run any commands.

Agents and automation start with the
[machine-readable project map](https://github.com/wg-lux/luxnix/blob/main/luxnix.yml)
and the
[developer command catalog](https://github.com/wg-lux/luxnix/blob/main/devenv/commands.yml)
for canonical invocations and risk labels.

## Start here

- [Glossary](glossary.md#find-out-what-a-machine-does): project terms and how to find out what a machine does.
- [Getting Started](getting-started.md#who-this-is-for): who the guide is for, prerequisites and the setup wizard.
- [Best practices](best-practices.md#ten-rules): ten rules that prevent most incidents.
- [Machine Setup Secrets Checklist](machine-secrets-checklist.md): credentials to deliver, role-specific requirements and acceptance gates.
- [Autoconf and Local Inventory](./autoconf.md): inventory, safe fact refresh and configuration generation.

## Operations

- [Deployment Guide](deployment-guide.md): which procedure to use, releases, central servers and new hosts.
- [Activation failure recovery](activation-failure-recovery.md): NVIDIA driver and Vault certificate failures.
- [SSH Host Identity](ssh-host-identity.md): host-key registry, rotation and recovery.
- [Hardware Setup](hardware-setup.md): installation and hardware-specific preparation.
- [External storage detection](external-storage-detection.md): discovery, enrollment boundaries and diagnostic states.
- [Virtualization](virtualization-guide.md): virtual machines and host prerequisites.
- [NixOS version bump](nixos-version-bump.md): moving the fleet to a new NixOS release.
- [Access Management](access-management.md): accounts, authentication and access boundaries.

### Storage and encryption

- [Encrypted storage map](boot-storage-map.md): which layout each machine uses.
- [Root encryption quick steps](boot-storage-quickstart.md): fresh installation and existing-machine conversion.
- [Install wizard handoff](install-wizard-handoff.md): what the wizard passes to the installer.
- [Boot storage recovery](boot-storage-recovery.md): when a machine does not unlock or boot.
- [Storage arrays](storage-arrays.md): RAID and data arrays.
- [Credential backup](credential-backup.md): encrypted archive of the host's credentials.
- [Unmigrated hosts (legacy storage)](legacy-storage-recovery.md): machines with the old layout.
- [Fleet Secure Boot](secure-boot.md): keys, signing and enrollment.
- [Root integrity prototype](root-integrity-prototype.md): verified root filesystem experiment.

### Secrets and Vault

- [Vault Setup](vault-setup.md): secret bootstrap, storage and key migration, and lifecycle.
- [Admin Password Creation and Rotation](admin-passwords.md): canonical admin credential lifecycle.
- [Application secrets with sops-nix](sops-application-secrets.md): encrypted secrets in the repository.
- [Coordinated Secret Rotation](secret-rotation.md): central catalog and ordered gates across three repositories.
- [Secrets server backend](openbao.md): Vault or OpenBao.
- [Hub secret delivery](hub-secret-delivery.md): how hub credentials reach the sites.
- [Vault Hub Machine Enrollment](vault-hub-machine-enrollment.md): add, provision, verify, rotate or remove a hub-transfer site node.
- [Center identity salt activation](center-identity-salt-activation.md): shared pseudonymization salt per center.
- [Hub-export consumer walkthrough](lx-annotate-hub-export-mtls-consumer-walkthrough.md): roles, enrollment steps and acceptance checks.
- [HashiCorp Vault Owner Operations](vault-owner-immediate-actions.md): custody, status, seal, unseal and recovery.
- [HashiCorp Vault Maintainer Notes](vault-maintainer-operations.md): restart recovery, credential failures and escalation.
- [Vault Server Rebuild](vault-server-rebuild.md): guarded recovery after loss of the `gs-02` unseal share.

### Clinical operations

- [Clinical Hub Transfer Guide](clinical-hub-transfer-guide.md): daily transfer workflow and safe failure handling for medical staff.
- [Remote annotation tunnel](lx-annotate-remote-tunnel.md): open another host's lx-annotate from the controller.

## Service engineering

- [Service Module Pattern](deploying-services-lx-annotate-style.md): reusable pattern for Vault-backed services.
- [Wheel startup](guides/lx-annotate-wheel-startup.md): dependency admission and catalogue reconciliation.
- [Operational monitoring](guides/lx-annotate-monitoring.md): timing, readiness and rollout.
- [HLS backfill dispatch](hls-backfill-dispatch.md): dispatch order and acceptance limitations.
- [LLM configuration](guides/llm-configuration.md): shared runtime options and worker behavior.
- [LLM status](guides/llm-status.md): API readiness and sampled availability.
- [gc-02 reporting LLM](guides/gc-02-reporting-llm.md): model selection and consumer checks.
- [LX Terminology package host](guides/lx-terminology.md): ZIP distribution, publication and runtime imports.
- [LX package channel](guides/lx-package-channel.md): mTLS package channel on gs-02 and study rollouts.
- [lx-annotate Encrypted Data](lx-annotate-encrypted-data.md): OS-owned storage and stable application paths.
- [lx-annotate Secure HLS](lx-annotate-secure-hls.md): encrypted video playback and incident response.
- [lx-annotate Cluster Readiness](lx-annotate-cluster-readiness.md): release flow and remaining production gates.
- [Infrastructure and Application State Boundary](infrastructure-state-boundary.md): what each component persists.
- [gs-02 Local Redis Broker Recovery](operations/gs-02-local-redis-broker.md): preflight, activation, rollback and follow-up.

## Architecture and contributing

- [Architecture](architecture.md): from inventory to a running host, layout and sources of truth.
- [Network Architecture](network-architecture.md): topology sources and network boundaries.
- [Network source map](network-topology.md): canonical inputs and generated consumers.
- [Network Resolution](network-resolution.md): how inventory addresses become host mappings.
- [Database Ownership](database-ownership.md): PostgreSQL ownership and legacy names.
- [System Feature Tracking](system-feature-tracking.md): feature specifications and assessment state.
- [Agent context](agent_context.md): how agents and subagents get scoped context.
- [Development](development.md): environment, Python tooling and file ownership.
- [Continuous integration](ci.md): what each CI job checks and how to read failures.
- [Nix Quality](nix-quality.md): formatting, lint, generator and flake-quality checks.
- [Configuration and Nixtest Suites](testing-nixtests.md): evaluate every host and run VM contracts.
- [Maintaining documentation](documentation.md): writing standards, checks and first-reader review.
- [Documentation Compose example](docker-compose.md): preserved preview configuration.
- [Inventory variable ownership](https://github.com/wg-lux/luxnix/blob/main/ansible/inventory/group_vars/README.md): precedence and namespaces.
- [Nix generation templates](https://github.com/wg-lux/luxnix/blob/main/conf/nix-templates/readme.md): generated NixOS and Home Manager entry points.
- [Inventory-based Tmux sessions](https://github.com/wg-lux/luxnix/blob/main/tmux/README.md): open, attach and stop sessions.
- [Manual operations catalog](https://github.com/wg-lux/luxnix/blob/main/scripts/manual-operations.yml): preserved high-risk templates and safer alternatives.

## Logs and history

Dated records of what was done; they are not updated to match later behavior.

- [s-01 reinstallation over SSH (2026-12-16)](guides/s-01-ssh-deployment-log.md): status, action logs and the paused VPN plan.
- [s-01 first fresh installation (2026-12-16)](guides/s-01-installation-steps.md): superseded first attempt.
- [gc-10 boot review (2026-11-05)](guides/gc-10-boot-applicability.md) and [gc-02 boot repair (2026-11-04)](guides/gc-02-boot-repair.md).

## Implementation plans

Feature-tracking plans are maintained outside the published documentation set.
For the deployed feature-state model and recovery procedure, use
[System Feature Tracking](system-feature-tracking.md#migration-and-recovery).

## Validate, rollback, and recovery

For documentation-only changes, run `devenv tasks run docs:check`; if
`mkdocs.yaml` navigation changed, also run
`devenv tasks run docs:toc-generator` and review the generated diff. For
configuration changes, use the preflight commands in Getting Started before
activation, and activate remote hosts with `devenv shell safe-switch <host>`,
which rolls back automatically when the new generation is not acknowledged;
see [Safe remote activation](deployment-guide.md#safe-remote-activation). If a
NixOS switch is unhealthy, select a prior generation from the boot menu or run
`nh os rollback` at the affected host's console, then validate with
`systemctl --failed` and the relevant service checks. Record the outcome in the
deployment log. Recover feature-tracking projections by retaining the events
tree and following the Migration and recovery section in System Feature
Tracking.

## Troubleshooting

- [gc-02 memory protection](guides/gc-02-memory-protection.md): pressure policy and recorded follow-up.
- [CUDA source-build diagnosis](guides/cuda-source-builds.md): cache findings and opt-in behavior.
- [Configuration ownership audit](guides/lx-annotate-configuration-ownership-audit.md): source findings and runtime evidence.
- [Clinical readiness review](guides/clinical-readiness-review.md): recorded findings, blockers and verification limits.
- [Common Errors](https://github.com/wg-lux/luxnix/blob/main/CommonErrors.md)
- [LuxNix Cheatsheet](https://github.com/wg-lux/luxnix/blob/main/LxCheatsheet.md)
