# To do

## CI/CD (from the review on 2026-12-16)

Order matters: make the checks trustworthy first, then require them.

- [x] **Make "Full flake evaluation" finish** (2026-12-17: `scripts/flake-eval.py`,
  four shards plus a summary job; it also found the broken
  `operator-storage-migration` check). It has failed on every recent run:
  the GitHub runner is killed about 4 minutes into `nix flake check --no-build`
  (exit 143, no output). Measured on gc-06: the whole check needs 10.7 GB in one
  process; one host needs 1.9 GB and about 20 s.
  - Replace the single check with a matrix job, one host or Home Manager
    configuration per entry (`nix eval ...toplevel.drvPath`), generated from
    `nixosConfigurations` and `homeConfigurations`, so a new host is covered
    automatically.
  - Keep the non-host flake checks in a separate small job.
  - Update `nix-quality.yml` and [nix-quality.md](../nix-quality.md) to match.
  - Done when the job is green on `prototype`.
- [x] **Give the Python suite a baseline** (2026-12-17:
  `tests/ci-known-failures.txt`, `scripts/check-test-baseline.py`). Next: burn
  the list down. 103 tests fail on `prototype` (89
  failed, 14 errors in PR #170), so the job is always red.
  - Record the known failures in a tracked list; fail CI only on a new failure
    or on a listed test that now passes (so the list only shrinks).
  - Assign owners and burn the list down; never add to it to make CI green.
- [x] **Write `docs/ci.md`** (2026-12-17): every workflow, its triggers, which checks are
  required, the GitHub apps that post checks (GitGuardian, Graphify, CodeRabbit),
  how to read a failing pull request, and how to rerun jobs. Register it in
  `mkdocs.yaml` and `docs/structure.yml`.
- [x] **Test `prototype` after merges** (2026-12-17): add `push` to `prototype` in
  `nix-quality.yml` and `coordinator.yml`.
- [x] **Pin actions to commit hashes** (2026-12-17) (`actions/checkout`,
  `actions/upload-artifact`, `DeterminateSystems/determinate-nix-action`) and add
  `.github/dependabot.yml` for `github-actions`. BRANCHING.md and
  `branch-policy.yml` already expect Dependabot branches.
- [x] **Separate scheduled runs** (2026-12-17) from push runs in the `nix-quality.yml`
  concurrency group, so a scheduled run cannot cancel a push run on `main`.
- [ ] **Add a Nix binary cache to CI** so the five jobs stop rebuilding the dev
  shell (FlakeHub cache through the Determinate action, or Cachix).
- [ ] **Turn on enforcement once the checks are green:**
  - `prototype`: require a pull request and passing checks; block force pushes
    and deletion (it has no protection today).
  - `main`: the `protect-main` ruleset requires a pull request with 0 approvals
    and no checks; require the checks and one maintainer approval, matching
    BRANCHING.md.
- [x] **Self-hosted runner on s-01, isolated container** (decided 2026-12-17):
  `services.luxnix.ciRunner`, enabled on s-01, not registered yet. See
  `docs/ci.md#self-hosted-runner-on-s-01`.
- [ ] **First workflow on the s-01 runner**: NixOS VM tests or full system
  builds, `push` and same-repository pull requests only, after the runner is
  registered and "Require approval for all outside collaborators" is checked.
- [ ] **Second runner on gs-01** for redundancy, same module, once gs-01 is
  reachable over the VPN again.
- [ ] **Runner registration token is placed by hand.** The controller vault only
  generates passwords; it cannot store tokens issued by GitHub. Decide whether
  such secrets go to sops-nix (`docs/sops-application-secrets.md`) or to a new
  external secret type in the vault.
- [ ] **Hub site defaults without NVIDIA.** `group_vars/gpu_client.yml` mixes
  hub transfer defaults (Vault AppRole, mTLS, node provisioning, tunnel) with
  NVIDIA settings, and `enroll_reachable_hub_sites.yml`,
  `deliver_hub_enrollment.yml`, `rotate_hub_enrollment.yml`,
  `scripts/vault/site_enrollment_preflight.py` and the wizard expect
  `gpu_client`. Move the transfer defaults into a GPU-independent group and
  update those consumers, so s-01 (AMD graphics) can send to the gs-02 hub.
  Generated output of the existing gc-* hosts must stay identical.

Earlier notes on the runner decision:

- [x] **Self-hosted runner: decide only if hosted runners prove too small.**
  The matrix above should fit GitHub's hosted runners. A self-hosted runner is
  worth it later for full system builds or NixOS VM tests. Constraints if we do
  it:
  - The repository is public: never run fork pull requests on it. Limit it to
    pushes and same-repository pull requests, and keep "require approval for
    outside contributors" on.
  - Use ephemeral, isolated runners (NixOS `services.github-runners` inside a
    microVM or container), not a runner user on a host that holds VPN keys,
    Vault access or production data.
  - Candidates: s-01 (primary) and gs-01 (redundancy), only if neither carries
    production secrets; otherwise a dedicated machine.

- [x] **Decided 2026-12-20 (Thomas): encrypted-storage checks block guarded services again.**
  Restored `requires` in the follow-up PR to issue #174; run the VM test below on a KVM host before deploying.
  Original note:
  [Issue #174](https://github.com/wg-lux/luxnix/issues/174), assigned to maxhild.
  `183acbd8` ("gate relaxation", 2026-12-04) changed the checks from `requires`
  to `wants`, so a guarded service now starts even when its storage check
  fails. The `operator-storage-migration` VM test still expects it to be
  blocked and fails at `locked.fail("systemctl start locked-consumer.service")`.
  The test had not evaluated since that commit, so nobody saw it. Either
  restore fail-closed checks or update the test and the docs to the fail-open
  design; this is a security decision (maddonix, maxhild). Then consider
  running the VM tests in CI (self-hosted or larger runner).

## Releases

- [x] **Disable activation through the `managed` Ansible role** before the
  first `main` release (2026-12-16). Its git task no longer notifies the
  `Run nho` / `Run nhh` handlers, which ran a plain `sudo nixos-rebuild switch`
  and `nh home switch` on all 12 `managed` hosts without the `safe-switch`
  rollback watchdog. `tests/test_managed_role_activation.py` guards it.
- [ ] **Re-implement fleet activation once hosts are on the new `main`:** a
  guarded path (one host at a time through the `safe-switch` watchdog and
  fresh-SSH acknowledgement, never a plain switch), with its risk entry in
  `devenv/commands.yml`. Then remove or replace the unused handlers in
  `ansible/roles/managed/handlers/main.yml` and update the guard test.
- [x] BRANCHING.md is now the hub's canonical copy in every repository; the
  luxnix release convention (date tags) lives in `docs/best-practices.md`.
- [x] First `prototype` → `main` release: `v2026.12.17` (#172, 2026-12-17); the old
  "Unreleased — 2026-11-02" heading is renamed.

## s-01

- [ ] **Revert s-01 LAN SSH** once s-01 is enrolled in AGLNet and
  `devenv shell check-connectivity s-01` passes from gs-02 over the VPN:
  remove `ssh.network.lanSources` from `ansible/inventory/host_vars/s-01.yml`,
  regenerate with Autoconf, and activate with `devenv shell safe-switch s-01`.
  Then confirm from gc-06 that `192.168.178.41:22` no longer answers. The
  exception (2026-12-16) lets the local wired network `192.168.178.0/24` reach
  SSH outside the VPN; every build of s-01 prints a warning while it is set.
  Keep the `services.ssh.network.lanSources` option for the next bootstrap,
  or remove it if no host uses it.

## Checkout locations (sweep 2026-12-19)

Hosts default to `/home/admin/luxnix`
([best practices](../best-practices.md#where-the-luxnix-checkout-lives)). The
reachable hosts that differ:

- [ ] **gc-05** and **gs-02**: the checkout is in `~/dev/luxnix` (branch
  `lx-annotate_ollama`), and `~/luxnix` is missing, so `nh` without a path
  fails. Decision 2026-12-19: **move the checkout to `~/luxnix`**, keeping the
  inventory default. Both copies hold local work (gc-05: 7 unpushed commits
  and 6 stashes; gs-02: 2 stashes and a second worktree), so move them rather
  than re-clone, after agreeing on it with whoever works there:

  ```bash
  mv ~/dev/luxnix ~/luxnix && cd ~/luxnix
  git worktree repair                       # re-links worktrees after the move
  sed -i "s|^WORKING_DIR=.*|WORKING_DIR=$HOME/luxnix|" .env
  rm -rf .devenv .direnv                    # cached absolute paths; rebuilt on next use
  ```

  For gs-02 this settles the controller-checkout question in #177.
- [ ] **h-01**: runs a generation built from `~/lx-production` (branch
  `server-migration`) and has no `~/luxnix`. Clone `~/luxnix` before the
  rebuild from `prototype` (#193, task 8).
- [ ] Hosts not reachable over the VPN during the sweep: c-01, gc-01–04,
  gc-07–10, gs-01, s-02–s-04.

## Branches

- [ ] Decide about `fix/vpn-only-keycloak-postgres` (3b0c3764, maxhild): its
  Keycloak and PostgreSQL firewall changes are already on `prototype`; only its
  s-02 end-to-end test is not.

## Documentation (from the review on 2026-12-17)

Done in the same change: best-practices page, fleet deployment log, navigation
grouped by task, landing page rewritten, deployment guide corrected for h-01 as
VPN server, s-01 logs given a status table.

- [ ] **Getting Started (840 lines) reads in the wrong order.** It opens with
      the desktop wizard and only later says who it is for and what you need.
      Reorder: who it is for, components, the quick path for a new machine, then
      the wizard menus as reference. Keep the anchors that tests and other
      guides link to (`#start-on-bare-metal`, `#continue-a-fresh-installation`).
- [ ] **Overlapping encryption guides.** `boot-storage-quickstart.md`,
      `boot-storage-migration.md`, `migration-environment.md` and
      `install-wizard-handoff.md` (about 2,200 lines together) repeat
      prerequisites. Keep one procedure per task and link the rest.
- [ ] **Vault guides for owner, maintainer and rebuild** overlap with
      `vault-setup.md`. Decide one entry page per role.
- [ ] **Very long single pages:** `vault-hub-machine-enrollment.md` (855),
      `lx-annotate-configuration-ownership-audit.md` (841),
      `lx-annotate-cluster-readiness.md` (811). Add a short "do this" summary at
      the top of each, or split reference material out.
- [ ] **Deployment guide still mixes policy and procedure.** "Production source
      and temporary-file policy" belongs in best practices; "Updating an existing
      LX-Annotate host" should use `nh os switch` at the console and
      `safe-switch` remotely instead of a raw `nixos-rebuild switch`.
- [ ] **Stale inventory facts in docs about old s-01** (L1 gateway, Syncthing
      ID): fix together with the inventory cleanup in issue #177.
- [ ] **Usage examples:** add an "Example" block with real host names and
      expected output to `autoconf.md`, `ssh-host-identity.md` and
      `vault-setup.md`.
- [ ] **Move dated reviews** (`guides/clinical-readiness-review.md`,
      `guides/lx-annotate-configuration-ownership-audit.md`,
      `guides/gc-02-memory-protection.md`, `guides/cuda-source-builds.md`) under
      "Logs and history" in the navigation once their open findings are tracked
      elsewhere.
- [ ] Ask an unfamiliar colleague to follow `best-practices.md` once
      (first-reader test in `documentation.md`).
