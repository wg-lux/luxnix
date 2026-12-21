# LuxNix Agent and Contributor Guide

LuxNix is a security-focused NixOS configuration repository for reproducible
multi-host deployments. Treat this repository as infrastructure code: a small
change to a shared module, inventory variable, template, or secret contract
may affect more than the host currently being inspected.

## Setup and startup policy

Give operators practical defaults, explain risks before acting and let them
choose their own tools, services and rollout order. Treat recommendations as
advice. Block only the affected operation when a security boundary or an
essential technical dependency requires it. Explain what is missing and how
to continue. Optional network services, enrollment, offload and telemetry
must not gate unrelated application startup, local installation or encryption.

The wizard may perform setup, deployment and encryption steps. Show the
target, scope and effects first. Use the existing workflows for each operation.
Keep explicit confirmation for destructive actions, credential changes and
remote changes. Protect disk identity, recovery access, authenticated
transport, secret ownership and required inputs for the affected service.
Never invent an approval gate for unrelated or read-only work.

## Start here

Start at [`structure.yml`](structure.yml), then follow only the domain manifests
needed for the task. Within that scope, read the relevant entries in this order:

1. [`luxnix.yml`](luxnix.yml), the machine-readable project map, path
   ownership map, risk vocabulary, and canonical workflows.
2. [`devenv/commands.yml`](devenv/commands.yml), for supported shell wrappers
   and tasks.
3. The relevant guide under [`docs/`](docs/index.md), especially Architecture,
   Autoconf, Deployment, and Testing.
4. The feature-tracking YAML and its [`README`](feature-tracking/README.md)
   when the work belongs to a tracked cleanup or readiness feature.

Do not infer ownership or deployment behavior from filenames alone. Inspect
actual imports, inventory precedence, templates, call sites, tests, and
documentation before editing.

## Source of Truth & Context Protocol

- **Read:** Traverse from root `structure.yml` through its `submodules` before
  searching code. Read the selected manifests, entrypoints and contracts; use
  scoped searches inside that ownership boundary rather than broad repository
  grepping. Follow declared dependencies when a task crosses domains.
- **Authority:** Manifests are navigation and boundary contracts. `luxnix.yml`
  remains authoritative for source ownership and risk, and `devenv/commands.yml`
  for supported commands. Read actual imports and consumers before editing.
- **Write:** Whenever adding, removing or renaming files or changing boundaries,
  review and update the corresponding `structure.yml` files in the same
  changeset. Update affected entrypoints, contracts, dependencies, parent links
  and child links. Leaf files need not all be enumerated; keep manifests at
  meaningful architectural tiers and maintain accurate responsibilities.
- **Scope:** Give any authorized subagent its local manifest and directory tree,
  relevant contracts, and explicit dependency boundaries. See
  [agent context guidance](docs/agent_context.md).
- **Pre-flight:** Run `python scripts/lint_structure.py` from the repository root
  before concluding every prompt or submitting a pull request. A nonzero exit is
  a blocker; report it rather than weakening the schema or ignoring drift.

## Working agreement

Before editing:

- Inspect the relevant files, generated status, and `git status --short`.
- Identify canonical inputs, derived outputs, consumers, tests, and ownership
  boundaries.
- State the exact files intended to change and the files deliberately left
  untouched for non-trivial work.
- Preserve unrelated user changes. Never reset, discard, or overwrite them.

During implementation:

- Follow [`BRANCHING.md`](BRANCHING.md) for branches and pull requests.
- Use one Git worktree per agent session for any branch change, commit or
  deployment; never switch branches in a checkout other sessions may use.
  Create it with `devenv shell agent-worktree <branch>` and set
  `SECRETSPEC_REASON` for non-interactive Devenv commands. See
  [one worktree per session](docs/agent_context.md#one-worktree-per-session).
- Use the read-only wg-lux MCP call `get_related_tests(repo, path)` when
  available to select focused tests. Check live feature tracker locks and
  messages, then agree on one owner for overlapping suites.
  Check swap pressure before and during tests with `vmstat 1 5` on Linux.
  If later samples show sustained `si` or `so` activity, reduce workers or
  stagger heavy runs. Report deferred checks and resume them when pressure eases.
- Run one large Nix evaluation or VM test at a time on a shared workstation.
  Each can use several gigabytes; check for other sessions' jobs first.
- Keep the change minimal and directly tied to the request.
- Prefer existing modules, wrappers, helpers, tasks, and tests over one-off
  mechanisms.
- Do not add placeholders, fake secrets, fake API keys, mock production data,
  or silent fallbacks unless explicitly required.
- Fail loudly when configuration is inconsistent; do not hide errors to make
  evaluation or deployment continue.
- Keep documentation and comments in English.
- Prefer editing canonical YAML inputs and templates; do not hand-edit
  generated Nix output when a generator owns it. This does not apply to documentation, write ocumentation to .md files.

After implementation, run the narrowest relevant checks first, then broader
checks when module, generator, deployment, or security boundaries were crossed.
Report exact commands and results, including failures and residual risk.

## Canonical ownership and generated files

- Host entry points live under `systems/x86_64-linux/<host>/`.
- Home Manager entry points live under `homes/x86_64-linux/<user>@<host>/`.
- Reusable NixOS modules belong under `modules/nixos/`; Home Manager modules
  belong under `modules/home/`.
- Autoconf inputs are inventories, `autoconf/config.yml`, and templates under
  `conf/nix-templates/`. Generated inventory and host/home Nix files must be
  regenerated with the documented Autoconf workflow.
- `TABLE_OF_CONTENTS.md` is derived: change `mkdocs.yaml`, then regenerate it.
- Local facts under `ansible/cmdb/` and generated reports are local-sensitive
  artifacts and must not be committed.
- Check `nix-quality.yml` for generated-file exclusions and ratcheted quality
  baselines before interpreting lint results.

When adding or changing a package:

1. Put shared contributor tooling in
   `modules/nixos/roles/custom-packages/default.nix`, normally in
   `baseDevelopment`.
2. Put a package in a service module only when it is a hard runtime dependency.
3. Put host-only tooling in `systems/x86_64-linux/<host>/default.nix`.
4. Avoid duplicate package definitions across roles and hosts.

## Nix and configuration validation

Use canonical commands from the repository root. Replace placeholders with a
known host discovered from the flake; never run a literal placeholder.

```bash
nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
nix eval '.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath'
nix build '.#nixosConfigurations.<host>.config.system.build.toplevel' --no-link
devenv tasks run nix-quality:check
devenv tasks run nix-quality:generators
devenv tasks run nix-quality:full
./tests/run-configuration-tests.sh
```

Use `devenv tasks run autoconf:check` before generation and
`devenv tasks run autoconf:generate` only when generated files are intended to
change. For generator work, render into a new directory outside the repository
and compare results before replacing tracked output. Never raise a quality
baseline merely to make a check pass.

## Secrets, identity, and sensitive data

- Never commit plaintext production secrets, private keys, tokens, passwords,
  local inventory facts, or rendered secret files.
- Treat SOPS files, Vault configuration, Ansible variables, host facts, and
  generated reports as sensitive according to their documented lifecycle.
- Never print secret values in logs, test output, diffs, shell traces, or docs.
- A propagated path or environment variable is only a handle. Verify that the
  referenced secret exists, has the expected format and permissions, and is
  cryptographically appropriate before declaring a service configured.
- Do not weaken encryption, host identity checks, TLS/mTLS, access controls, or
  secret ownership to unblock local development.
- Preserve encrypted-at-rest and least-privilege boundaries.

For secret bootstrap, validation, or deployment, use documented Devenv
wrappers and require operator confirmation for sensitive state changes:

```bash
devenv shell validate-admin-passwords
devenv shell vault-bootstrap
devenv shell sync-secrets --limit <host-or-group>
```

Review the command catalog and documentation first; do not substitute ad-hoc
`scp`, plaintext environment files, or hand-written remote commands.

## Deployment and destructive operations

Classify commands using the risk levels in `luxnix.yml`. Read-only evaluation
and local builds are not equivalent to activation or remote deployment.

- Activate remote hosts only with `devenv shell safe-switch <host>` (rollback
  watchdog, fresh-SSH acknowledgement). Never suggest `nixos-rebuild switch`,
  `nh os switch` or `nho` over SSH, `tmux` included, for a remote host. Never
  run or suggest `luxnix-allow-connectivity-switch` for a host without
  confirmed console or out-of-band access. See
  `docs/deployment-guide.md#safe-remote-activation`.
- Confirm the exact host, address, flake revision, locked inputs, and intended
  scope before any remote-state command.
- Run `devenv shell check-connectivity <host-or-group>` before remote changes.
- Use the documented Ansible and deployment workflows rather than bypassing
  inventory and host safeguards.
- Use `nixos-anywhere` only after the Getting Started checklist and explicit
  confirmation of the target; it may repartition the target.
- Treat shared modules, defaults, group variables, and secrets as fleet-impacting.
- Review `scripts/manual-operations.yml` before reproducing a preserved
  high-risk operation.
- Never use a temporary checkout, test environment, cache, or verification
  clone below `/tmp` as a production source.

Do not run `sudo nixos-rebuild switch`, `nixos-anywhere`, Ansible state changes,
secret synchronization, disk formatting, mounts, or cleanup commands unless
the user explicitly requested that operational action and the target is
unambiguous.

## Machine setup and storage arrays

- Declare redundant data disks only as `storage.arrays.<name>` in the host
  inventory. Do not write `mdadm` or multi-device Btrfs layouts into a host's
  `disks.nix`, and do not create arrays by hand. See
  [storage arrays](docs/storage-arrays.md).
- Only `luxnix install` creates an array, and it erases every member.
  `luxnix migrate` does not support arrays. gs-02's existing Btrfs `/archive`
  is an exception awaiting its own backup and restore plan.
- Never guess a disk, RAID level or member. Use whole-disk `/dev/disk/by-id/`
  paths confirmed on the target machine. RAID is not a backup.
- The wizard previews inventory by default and may apply a reviewed patch or
  run a selected setup step. For storage changes, hand off to the guarded
  installer or migration workflow. See the [wizard guide](docs/getting-started.md#inventory-wizard).

## Feature tracking and agent coordination

When `feature-tracking/tracker.py` exists, choose one stable agent ID for the
entire Codex process. Use that exact ID for locks and messages. At task start
and immediately after acquiring a lock, run:

```bash
./feature-tracking/tracker.py message inbox --owner <agent-id>
```

Before releasing a feature lock, acknowledge every message acted upon and
reply with exact verification results or blockers. Never acknowledge feedback
that was not reviewed or acted upon. Use feature locks for overlapping tracked
work and inspect the applicable YAML before changing its state.

Feature tracking is evidence, not approval. Validate the tracker after related
changes:

```bash
./feature-tracking/tracker.py validate
./feature-tracking/tracker.py check <feature-id>
```

Only mark a feature done after every required criterion has stable, reviewable
evidence and an identified assessor. A nonzero readiness check is a blocker,
not a reason to weaken a criterion.

## Documentation and handoff

Documentation is part of the implementation when behavior, operations,
ownership, or risk changes. Keep canonical guidance in `docs/` and structured
workflow data in the relevant `.yml` files. After documentation changes run:

```bash
devenv tasks run docs:check
devenv tasks run docs:toc-generator   # when mkdocs navigation changed
```

The final handoff should name changed files, verification performed, anything
not run and why, deployment or security implications, and remaining blockers.
