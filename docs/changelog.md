# Operator change notes

## Unreleased

- **Host logs moved to the private docs vault.** The fleet deployment log,
  the s-01 installation logs and the gc-02/gc-10 boot records now live in
  `wg-lux/docs` under `docs/hosts/luxnix/`. Record new activations there.
  Public pages use placeholders such as `<gs-02-vpn-ip>` and `~/luxnix`
  instead of real addresses and home paths; see
  [maintaining documentation](documentation.md#keep-host-details-out).

- **Vault-backed hub transfers.** [Enroll a site](vault-hub-machine-enrollment.md)
  from the wizard or terminal. Deploy the receiver first for the new mTLS check.
  Enrollment refreshes managed secrets and runtime files and can restart active
  services. Authorized operators can send eligible videos from either interface
  using the same LX-Annotate worker. Check Hub Export for receipts.
  The default LX-Annotate 1.9.9 wheel includes sign-in recovery and uses
  EndoReg DB 2.0.2 for media recovery and timeline conflicts. Hub transfers
  use node authentication separately from browser login.
  Review the [wheel rollout checks](guides/lx-annotate-wheel-startup.md)
  before activating the update.

- **A hanging flake evaluation no longer blocks CI for 45 minutes.** Every
  `nix eval` in `scripts/flake-eval.py` is limited to 5 minutes and restarted
  once. Listing the flake outputs had no limit and hung on `main` on
  2026-12-21. See [CI](ci.md#flake-evaluation).
- **Wildcard certificate renewal is guarded.** `devenv shell
  deploy-wildcard-certificate` checks a renewed `*.endo-reg.net` chain and key,
  then replaces them one host at a time, keeps `.prev` copies, restores them
  automatically when nginx or Keycloak do not come back, and fails if OpenVPN
  restarts. Hosts with file-backed nginx TLS fail a daily
  `nginx-certificate-expiry-check` 30 days before expiry
  ([issue #182](https://github.com/wg-lux/luxnix/issues/182),
  [guide](guides/wildcard-certificate-renewal.md)).
- **Encrypted-storage checks block guarded services again.** Since the
  2026-12-04 gate relaxation a guarded service started even when its storage
  check failed, for example on a plaintext mount in place of the encrypted one.
  Guarded services now `require` their check again, so they stay stopped and the
  migration's final check blocks on the failure
  ([issue #174](https://github.com/wg-lux/luxnix/issues/174)).
- **One worktree per agent session.** `devenv shell agent-worktree <branch>`
  (or `scripts/agent-worktree.sh`) creates a Git worktree and writes the `.env`
  that `devenv shell` needs there. Agents must not switch branches in a shared
  checkout ([issue #226](https://github.com/wg-lux/luxnix/issues/226),
  [agent context](agent_context.md#one-worktree-per-session)).
- **CI in about 10 minutes.** Tests that start `nix eval` run in six Nix
  shards with a per-shard store cache; the rest run in a fast lane, and
  documentation-only pull requests skip the Nix lanes
  ([PR #210](https://github.com/wg-lux/luxnix/pull/210)). The required
  `coordinator` check now reports on every pull request and skips its Nix steps
  when the coordinator and flake inputs are untouched
  ([PR #224](https://github.com/wg-lux/luxnix/pull/224)). See
  [continuous integration](ci.md).
- **main moves daily.** The Daily promotion workflow fast-forwards `main` to the
  newest `prototype` commit whose checks passed; releases are `v<X.Y.Z>` tags
  only, and the LX-Annotate fleet release runs only when started by hand with a
  reviewed plan digest ([PR #201](https://github.com/wg-lux/luxnix/pull/201),
  [BRANCHING.md](https://github.com/wg-lux/luxnix/blob/main/BRANCHING.md)).
- **Dependency updates go to prototype.** Dependabot security PRs against
  `main` were replaced by bundled fixes and weekly grouped updates against
  `prototype` ([PR #216](https://github.com/wg-lux/luxnix/pull/216)).
- **wg-lux-mcp uses MCP 2.4.** MCP 2.2 and newer hide exception messages from
  clients; rejected requests (unknown repository, unsafe path, bad argument,
  unresolved feature) are now raised as `ToolError` so clients still see why
  ([PR #217](https://github.com/wg-lux/luxnix/pull/217)).
- **NixOS 26.11.** `nixpkgs`, `home-manager` and `nixvim` follow the 26.11
  release branches. Hosts keep the systemd initrd they already used (26.11
  removed the scripted one). Nextcloud's admin account is now created by
  `nextcloud-admin-user.service`, `s-03` moves to Garage 2, and `lx-cluster`
  is built with Go 1.26.12, which has the stdlib fixes `govulncheck` asked for. See
  [the 26.11 upgrade status](nixos-version-bump.md#2611-upgrade-status).
- **gs-02 builds again.** The package channel's nginx location for package
  archives used an unquoted regex with `{64}`, which nginx reads as a block
  start. The build check (`nginx -t`) rejected gs-02's configuration before
  activation. The regex is now quoted.
- **One checkout path per host.** On gc-06 and gc-02, `nh` and the system
  `NH_FLAKE` pointed to `~/luxnix`, which does not exist there; only
  the Home Manager variables pointed to the real checkout in `~/dev/luxnix`.
  Both hosts now declare `~/dev/luxnix` on the NixOS side too, and a
  host fails to evaluate when its NixOS and Home Manager checkout paths
  disagree. On c-01, `client-user`'s `LUXNIX_FLAKE` now points to the admin's
  checkout. See
  [where the checkout lives](best-practices.md#where-the-luxnix-checkout-lives).
- **s-01 runs LX-Annotate** for the `university_hospital_wuerzburg` center
  (wheel mode, CPU video encoding; NVIDIA PRIME stays off) once it is switched.
  Hub transfer follows later; see the
  s-01 plan in the s-01 deployment log (private docs vault).
- **Self-hosted CI runner** (`services.luxnix.ciRunner`): a GitHub Actions
  runner in an isolated NixOS container, enabled on s-01. It starts only after
  a one-time registration token is placed; no workflow uses it yet. See
  [continuous integration](ci.md#self-hosted-runner-on-s-01).

## 2026-12-17 (hotfix) — LX-Annotate 1.9.4, Claude Code 2.1.332, Proton and Obsidian

- **LX-Annotate 1.9.4 is the default wheel** for every host in wheel mode, and
  gc-06 gates switches on its live acceptance check
  ([PR #178](https://github.com/wg-lux/luxnix/pull/178)). gc-06 already ran
  1.9.4 from an unmerged branch, so switching it from `v2026.12.17` failed with
  `Refusing shared-runtime downgrade: lx-annotate 1.9.4 -> 1.9.3`. Hosts on
  1.9.4 must switch from this release or newer. Corpus reconciliation now runs
  on its timer instead of during activation.
- **Claude Code 2.1.332** for every home with `cli.programs.claude-code`
  (admin on s-01, s-02 and gc-06). The Obsidian integration needs 2.1.281 or
  newer; `nixos-26.05` ships 2.1.223, so the module takes the package from the
  locked `nixpkgs-unstable` input and the build fails below 2.1.281. Run
  `claude --version` after switching. See
  [package management](package-management.md#a-newer-version-than-the-stable-channel).
- **Proton Mail, Pass, Authenticator and Obsidian** on s-01 and gc-06
  ([PR #179](https://github.com/wg-lux/luxnix/pull/179)). Proton Authenticator
  joined the `custom_packages.protonmail` bundle, which also installs Proton
  Mail Bridge and Planify. Obsidian is a system-wide machine package.
- **Documentation:** a [best practices](best-practices.md) page with everyday
  workflows and examples, a fleet-wide deployment log (since moved to the private docs vault),
  navigation grouped by task, and corrected deployment steps now that h-01 is
  the VPN server.

## 2026-12-17 — CI gates, temporary s-01 LAN SSH, VPN certificate guide

- **CI now finishes and judges only new failures.** Flake evaluation runs in
  four shards (`scripts/flake-eval.py`) and also covers Home Manager
  configurations; the Python job fails only on failures outside
  `tests/ci-known-failures.txt`. See [Continuous integration](ci.md).
- **Encrypted-storage checks do not block guarded services** since 183acbd8
  (2026-12-04): a service starts even when its storage check fails. The
  `operator-storage-migration` VM test fails on this. Decision pending in
  [issue #174](https://github.com/wg-lux/luxnix/issues/174); treat a failed
  `luxnix-storage-check-*` unit as a stop signal until it is resolved.
- **s-01 accepts SSH from `<lan-subnet>`** outside the VPN
  (`services.ssh.network.lanSources`) until it is enrolled in AGLNet; every
  build warns while it is set. It is removed after enrollment.
- **Enroll a VPN client step by step** with the CA on a separate drive:
  [AGLNet VPN certificates](guides/aglnet-vpn-certificates.md).
- **Desktop icon for lx-annotate tunnels.** Home Manager option
  `programs.lx-annotate-tunnel` (`enable`, `hosts`) adds **LX-Annotate Tunnel**
  to the menu and desktop; it asks for a host in a terminal and runs
  `devenv shell lx-annotate-tunnel`. See
  [Remote annotation tunnel](lx-annotate-remote-tunnel.md#desktop-icon).

## 2026-12-16 — Fresh-install boot fix, h-01 VPN server, git and Claude Code

- **Fresh-install layout boots without waiting for a swap disk.** Machines
  installed from `systems/x86_64-linux/fresh-layout.nix` have no disk swap and
  no `nixos` label, but inherited `resumeDevice = "/dev/disk/by-label/nixos"`.
  The first boot then stopped at "A start job is running for
  /dev/disk/by-label/nixos". The layout now forces an empty resume device and
  enables compressed RAM swap (`zramSwap`, 20 % of memory). A machine that hangs
  this way needs a system built from this revision; hibernation needs
  host-specific disk swap. Details: [hardware setup](hardware-setup.md).
- **s-01 was reinstalled** over SSH from gc-06 with the fresh installer and is
  being prepared for new duties. It is no longer the OpenVPN server; see
  the s-01 deployment log in the private docs vault for the procedure and
  the open follow-up tasks.
- **h-01 is the AGLNet OpenVPN server** at `<h-01-vpn-ip>`; s-01 is a client at
  `<s-01-vpn-ip>`. Do not deploy s-02 yet: it still enables Keycloak and nginx,
  but Keycloak binds the VPN service address owned by h-01.
- **Keycloak (8443) and the shared PostgreSQL (5432) are VPN-only.** The
  `keycloakHost` and `postgres.main` roles open their ports only on the VPN
  interface; on s-02 the global firewall now allows only 80 and 443. Confirm no
  client reaches these ports over the LAN before activating s-02.
- **`run-ansible` (`ansible/site.yml`) no longer switches hosts.** Its `managed`
  play still updates the production checkout, but no longer runs
  `nixos-rebuild switch` and `nh home switch` afterwards, which bypassed the
  rollback watchdog. Activate each host with `devenv shell safe-switch <host>`.
- **git is installed on every host** through the common role, so root, Ansible
  `become` and deployment checkouts have it. **GitHub CLI** (`cli.programs.gh`)
  is enabled for admin homes in `group_home_cli` and acts as git's credential
  helper; run `gh auth login` once per user.
- **Claude Code** is available per user through `cli.programs.claude-code`,
  enabled for admin on s-01, s-02 and gc-06. Only the package is managed;
  `~/.claude` stays writable. See [package management](package-management.md).
- The setup wizard handles cancellation, rolls back failed provisioning and
  verifies recovery handoffs; the bare-metal getting-started guide covers setup
  from reviewed hardware through live recovery.

## 2026-11-13 — RAM conversion: earlier checks, fewer commands

- `luxnix-migration run` mounts the plan's recovery drive itself and runs the
  read-only `btrfs check` before the typed approval and the passphrases. A
  failed check keeps its full report in
  `/run/luxnix-migration/btrfs-check-<partition>.log` (in RAM) and changes
  nothing.
- `migration-boot kexec` refuses a `controller_cidr` that excludes the wired SSH
  session it is run from, and marks an address it cannot verify.
- The conversion code runs from the plan's saved source: update the checkout on
  the target and rerun `devenv shell luxnix migrate` so the plan uses this
  revision, then start the RAM environment again. A plan whose earlier run
  stopped before any partition was encrypted is replaced automatically; it no
  longer stops with "The checkout or flake.lock changed after this plan
  started".
- The staged migration entry now loads the UAS driver in early boot, waits up
  to 60 seconds for the recovery drive and shows why it refuses a runtime.
  Earlier images never found a recovery drive on a USB SSD or NVMe enclosure
  and stopped before the approval prompt; build and stage a new image.
- A `migration-boot kexec` start checks its store image in memory and restarts
  into the installed system after 15 seconds when it is damaged or the RAM
  kernel crashes, instead of hanging.

## 2026-11-04 — NetworkManager startup

The shared boot module explicitly starts `NetworkManager` and
`NetworkManager-dispatcher` from `multi-user.target` when NetworkManager is enabled,
following [nixpkgs PR #368791](https://github.com/NixOS/nixpkgs/pull/368791).
The pinned nixpkgs already has these targets; this makes the local boot policy
explicit and does not establish the cause of gc-09's network outage.

## 2026-11-02 — Boot storage installation, recovery and LXENC v2

Use these instructions with the reviewed checkout for your machine. Start new
work with the [boot-storage operator checklist](boot-storage-quickstart.md).
These changes do not migrate a running machine or establish physical acceptance.
For help choosing a guide, use the [task-based documentation home](index.md).

### What changed

- Installation now checks the selected machine, disks, recovery evidence, mounts
  and administrator access before installing the reviewed system.
- Snapshot recovery and activation watchdogs retain operation state for recovery;
  retries do not authorize formatting, replacement keys or an automatic reboot.
- Encrypted-root recovery supports explicitly configured operator SSH unlock.
  Recovery custody must remain usable independently of the machine being restored.
- The single-path decision supersedes plain-root installation. New installations
  require boot LUKS2; existing gc-09/gc-10 recovery remains until physical acceptance.
- Shared encryption checks now reject missing or plaintext Btrfs members.
  Credential creation and every export reject incomplete or mismatched pairs.
- Hub backups pause writers across a fresh database/media capture and restore
  their prior state after failures. Plan for backup downtime before deployment.
- LX-Annotate 1.7.2 installs from a complete hashed offline wheelhouse, including
  pinned builds for source-only dependencies. Hub node provisioning delegates to
  its tested installed command; recovery/authentication parity remains gated.
- LXENC v2 adds authenticated file endings and safe range reads. Application
  rotation now upgrades v1 with the existing active key and supports repeatable
  resume. Follow the [EndoReg v1 and mid-migration instructions](https://github.com/wg-lux/endoreg-db/blob/main/docs/secret_rotation.md#v1-machines-and-interrupted-media-migrations)
  before enabling v2 writes; this does not require disk reprovisioning.

### Existing installations

- Keep an unmigrated machine on its explicit `legacy-containers` selection.
  Preserve its volume identities, enrolled keys and recovery copies. Follow
  [legacy maintenance](boot-storage-migration.md#temporary-compatibility-and-removal)
  before changing its layout; activating `boot-luks` does not convert disks.
- Test a backup restore and retain old disks or a verified whole-disk image
  before approving reprovisioning. Keep application keys and salts with the
  protected recovery material. Verify old media decryption after restore.
- Treat LXENC v1/v2 as application-file formats managed by EndoReg/LX-Annotate.
  Boot LUKS protects disks independently. Do not rotate application keys or
  rewrite LXENC files merely to adopt this boot workflow; follow the separate
  [secret rotation procedure](secret-rotation.md) when rotation is intended.

### Continue an installation or migration

1. Keep the same private state directory, evidence, checkout and planned paths.
   On the controller, replace `<state>` below with that absolute directory:

   ```sh
   devenv shell boot-storage-migration status --state <state>
   ```

2. Complete the next reported assessment or check. Reuse existing credentials;
   `prepare-access` preserves valid existing access material. Do not delete
   state, replace a missing enrolled key or repeat formatting to clear a failure.
3. For an interrupted install, inspect the target and record `install-recovery`
   evidence. Only then use `install --retry-interrupted` from trusted installer
   media, following the [guided workflow](boot-storage-migration.md#guided-operator-workflow).
   A successful install is not repeated; an approved retry installs the same
   closure without a disk-format phase.
4. After a snapshot interruption, inspect snapshot `status`; use the
   [snapshot journal recovery procedure](boot-storage-migration.md#snapshot-backups-from-the-existing-gc-09-and-gc-10-installations)
   if automatic cleanup leaves writers stopped. After lost SSH during activation,
   reconnect and inspect the retained operation before retrying through the
   [activation recovery procedure](secure-boot.md#how-a-deployment-is-signed).
   Confirm stateful compatibility before rollback; a system generation cannot
   undo formatting or database migrations.
5. Verify normal administrator access, a cold boot and restored applications.
   Record acceptance before separately approving removal of recovery copies.

### New installations

Use `boot-luks` and `root_encryption: luks2`. The earlier plain-root policy is
superseded. Fresh encrypted installations on verified empty disks retain their
recovery and preparation gates without requiring a nonexistent source backup.

### Choose recovery access before installation

For encrypted root, explicitly configure
[operator SSH unlock](boot-storage-migration.md#remote-ssh-root-unlock), including
the management interface, allowed sources and dedicated operator key. Pin the
printed SSH host key through the trusted installer session and keep console
recovery available. Reconnect after a mistyped disk credential.

Do not combine early SSH unlock with the current controller-held Secure Boot
signer. Preserve required Secure Boot policy and use console unlock until a
compatible signing path is supported. Keep firmware enrollment and reboot as
separate approved steps; follow the [Secure Boot procedure](secure-boot.md).
