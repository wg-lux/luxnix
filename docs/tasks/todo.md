# To do

## CI/CD (from the review on 2026-12-16)

Order matters: make the checks trustworthy first, then require them.

- [ ] **Make "Full flake evaluation" finish.** It has failed on every recent run:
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
- [ ] **Give the Python suite a baseline.** 103 tests fail on `prototype` (89
  failed, 14 errors in PR #170), so the job is always red.
  - Record the known failures in a tracked list; fail CI only on a new failure
    or on a listed test that now passes (so the list only shrinks).
  - Assign owners and burn the list down; never add to it to make CI green.
- [ ] **Write `docs/ci.md`:** every workflow, its triggers, which checks are
  required, the GitHub apps that post checks (GitGuardian, Graphify, CodeRabbit),
  how to read a failing pull request, and how to rerun jobs. Register it in
  `mkdocs.yaml` and `docs/structure.yml`.
- [ ] **Test `prototype` after merges:** add `push` to `prototype` in
  `nix-quality.yml` and `coordinator.yml`.
- [ ] **Pin actions to commit hashes** (`actions/checkout`,
  `actions/upload-artifact`, `DeterminateSystems/determinate-nix-action`) and add
  `.github/dependabot.yml` for `github-actions`. BRANCHING.md and
  `branch-policy.yml` already expect Dependabot branches.
- [ ] **Separate scheduled runs** from push runs in the `nix-quality.yml`
  concurrency group, so a scheduled run cannot cancel a push run on `main`.
- [ ] **Add a Nix binary cache to CI** so the five jobs stop rebuilding the dev
  shell (FlakeHub cache through the Determinate action, or Cachix).
- [ ] **Turn on enforcement once the checks are green:**
  - `prototype`: require a pull request and passing checks; block force pushes
    and deletion (it has no protection today).
  - `main`: the `protect-main` ruleset requires a pull request with 0 approvals
    and no checks; require the checks and one maintainer approval, matching
    BRANCHING.md.
- [ ] **Self-hosted runner: decide only if hosted runners prove too small.**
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
- [ ] Copy the changed luxnix paragraph of BRANCHING.md to the other eight
  wg-lux repositories (the copies must stay identical).
- [ ] After the first `prototype` → `main` merge, tag it `v<YYYY.MM.DD>` and
  rename the old "Unreleased — 2026-11-02" heading in `docs/changelog.md`.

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

## Branches

- [ ] Decide about `fix/vpn-only-keycloak-postgres` (3b0c3764, maxhild): its
  Keycloak and PostgreSQL firewall changes are already on `prototype`; only its
  s-02 end-to-end test is not.
