# Review: `prototype` after maxhild's changes (2026-12-19)

Scope: everything on `prototype` after the last reviewed merge (PR #180,
`7a0d67fb`, 2026-12-17) up to `9b4cc7be` (2026-12-18). That is 24 commits by
maxhild: 17 from `feature/ssh-config` and `feature/lx-ai-container-jobs`
(2026-12-15 to 2026-12-17) and 7 pushed directly to `prototype` on 2026-12-18
without a pull request. In total: 300 files, +5,183 / −3,212 lines (147 files
deleted, 142 modified, 11 added).

> **Status update (2026-12-19, evening).** This review describes `prototype`
> at `9b4cc7be`. Since then the statix findings were fixed (#189), PR #181 was
> squash-merged (`6d0c70d2`), followed by #198, #199 and #200 (`7f4f6efa`).
> Concern 1 is addressed by the open PR #201 (fleet release only by manual
> dispatch). The "Nix quality" workflow on `7f4f6efa` still fails.

## Verdict

- **Compatible with our recent work.** Nothing from PRs #170–#180 was lost or
  reverted (details below).
- **`prototype` is red** since `9b4cc7be`: 6 new Python test failures and 5
  statix findings. The code builds: all 78 flake targets evaluate.
- **One change needs a decision before anything reaches `main`:** a new
  workflow that deploys LX-Annotate to the fleet automatically from GitHub
  Actions.
- **Mergeability:** only PR #181 is open; it conflicts with `prototype` and
  waits for `prototype` to be green. Every other branch on GitHub is already
  merged.

## What maxhild changed

| Area | Commits | What it does |
| --- | --- | --- |
| Network security | `3b0c3764` | Keycloak (8443) and shared PostgreSQL (5432) only on the VPN interface. This is the `fix/vpn-only-keycloak-postgres` branch we discussed; it is now merged. |
| Boot and storage | `3e2b202a`, `f58b3a34` | Reports each EFI entry's own unlock settings after root verification; wizard `--iso` packaging, `continue --status`, EFI generation diagnostics, root guard and fresh-install updates. |
| Vault enrollment | `8a5b9028`, `f58b3a34` | Read-only site and hub status check over pinned SSH; enrollment requires an initialized, unsealed Vault leader over trusted TLS before asking for a token; malformed credentials are rejected. |
| SSH identity | `729055ba`, `787ce510`, `7c0aec6e` | Monitor, tunnel and migration tools use inventory addresses and pinned host keys. `safe-switch` checks the remote hostname and system profile before switching. h-01's host key is pinned (`SHA256:HaTXNIWy…`, the same key we saw on 2026-12-17). The `dev-01` admin key slot is enabled on s-01 (gc-02 admin access). |
| LX-Annotate | `aaf57e67`, `3c22d032`, `4a4efd91`, `76ed79cd`, `2edb55cb` | Identity-salt migration preview (on demand, read-only), media cleanup timer when free space runs low (gc-10 at 20 %, off elsewhere), corpus reconciliation on its own timer, SAP import fails on conversion errors. |
| LX-AI | `0ad47041`, `bbebe0ae`, `734495c3` | Local compute preflight (rootless Podman, cgroup limits) and opt-in manual submission of dedicated GPU jobs. |
| Agent tools | `2bd506a3` | wg-lux-mcp tools that read committed feature-tracking requirements with provenance. |
| Cleanup | `09507482`, `a1dc29da` | Removes 147 files without a consumer: unused Home Manager and NixOS modules (monitoring roles, terminals, gtk, kanshi, xdg, syncthing, podman, locale and others), the hyprpanel and zjstatus overlays, unused Ansible roles, the incomplete `managed-update-luxnix.yml` playbook, bundled fonts, wallpapers and old evidence files. |
| Wheel rollout | `9b4cc7be` | `luxnix-release annotate` rolls out a reviewed LX-Annotate wheel pin through guarded activation; a wheel-recovery script restores failed runtimes; new `lx-annotate-release.yml` workflow (see concern 1). |
| Integration | `76ab2525`, `875450d2`, `4146010f`, `d274d42c` | Merges of the work above with `prototype`. |

## Compatibility with our recent changes

| Our change (PR) | State on `prototype` |
| --- | --- |
| Claude Code from `nixpkgs-unstable`, version check (#180) | Intact |
| Proton bundle with Authenticator, Obsidian on s-01 and gc-06 (#179) | Intact |
| LX-Annotate 1.9.4 pin and gc-06 activation acceptance (#178) | Intact |
| Docs restructure: best practices, deployment log, navigation (#180) | Intact; `2e320abe` removed one duplicate link on the home page |
| CI: sharded flake evaluation, known-failure baseline, pinned actions, Dependabot (#173) | Intact; extended by a new workflow (concern 1) |
| Managed Ansible role no longer switches hosts (#171) | Intact: no task notifies `Run nho`/`Run nhh`; the guard test is present |
| s-01 temporary LAN SSH (#175) | Intact |
| gh module, git in the common role (#166, #171) | Intact |
| Removed modules and roles | None of them was used by our work; all 78 flake targets still evaluate |

## Concerns that need a decision

### 1. Automatic fleet deployment from GitHub Actions

`.github/workflows/lx-annotate-release.yml` (`9b4cc7be`):

- On every push to `main` that changes only the LX-Annotate wheel pin, a job
  plans a fleet release and a second job **applies it automatically**. It can
  also be started by hand with a plan digest.
- It runs on a self-hosted runner labelled `luxnix-controller`, i.e. on the
  machine that holds the controller vault and SSH access to every host, in a
  repository that is public.
- It uses the environment `lx-annotate-production` for approval.

Current state (checked 2026-12-19): no runner is registered for the
repository, the environment does not exist and the variable `LUXNIX_CHECKOUT`
is not set, so the workflow cannot run yet. Organization-level runners could
not be checked (missing token permission).

Conflicts with what we decided this week:

- "Disable fleet activation before `main`, re-implement it once everything is
  sorted out" (#171).
- `docs/ci.md`: "CI deploys nothing: hosts change only through an operator
  running `safe-switch`".
- The runner isolation rule we used for s-01: never a runner on a host that
  holds VPN keys, vault access or production data. Any workflow file in a
  branch of this repository can select the `luxnix-controller` label.
- If the environment is created implicitly by a first run, it has **no
  required reviewers**, so `apply` would run without a human approval.

Options:

1. Keep the workflow, but before registering the runner create
   `lx-annotate-production` with required reviewers and a deployment branch
   rule for `main`, and document it in `docs/ci.md` and the deployment guide.
2. Remove the automatic `apply` job and keep only planning plus a manual
   `workflow_dispatch` apply.
3. Remove the workflow until fleet activation is re-designed (todo:
   "re-implement guarded fleet activation").

My recommendation: option 2 or 3 before the next release to `main`. Discuss
with maxhild.

### 2. Direct pushes to `prototype`

The 7 commits of 2026-12-18 went to `prototype` without a pull request, and the
last one turned CI red. `BRANCHING.md` asks for pull requests with passing
checks. Branch protection with required checks on `prototype` and `main` is
already a task in `docs/tasks/todo.md`; CI was green and reliable until
2026-12-18, so it can be switched on.

### 3. Another admin key on s-01

`7c0aec6e` enables the `dev-01` key slot on s-01 ("grant gc-02 admin access to
s-01"; `roles.ssh-access.dev-01`, default key from gc-02). Unlike gs-02's key,
which only works from `172.16.255.22` with `restrict`, this key has **no source
address limit and no restrictions**: a full admin login from wherever SSH is
reachable, today including the whole `192.168.178.0/24` LAN. s-01 will hold
the CI runner and LX-Annotate data. Confirm that this is intended, or limit it
with `from="<gc-02 address>"`.

## Overall state of the repository

| | State |
| --- | --- |
| `main` | `8ef0d4d4`, release `v2026.12.17`, CI green |
| `prototype` | `9b4cc7be`, 35 commits ahead of `main`, **CI red** |
| Flake evaluation on `prototype` | 78 of 78 targets evaluate (local check on 2026-12-19) |
| Python tests on `prototype` | 3,781 tests, 76 failed: 70 known, **6 new** |
| Ratcheted source checks | **Failed:** 5 statix findings (baseline 0) |
| Known-failure list | 33 of 103 entries now pass and can be removed |
| Hosts | None switched to anything after `v2026.12.17` by us; gc-06 runs a configuration with LX-Annotate 1.9.4 |

New test failures (all from 2026-12-18, owner maxhild):

| Test | Cause |
| --- | --- |
| `test_devenv_command_catalog::test_streamable_migration_executes_only_the_deployed_system_command` and two siblings | The streamable migration wrapper now calls `ssh` from Python (`os.execvp`) instead of `exec ssh -t`; the tests still expect the old form |
| `test_in_place::test_operator_is_told_to_back_up_and_nothing_says_erase` | The in-place encryption summary no longer says "The target disk is preserved in place" |
| `test_project_map_contract::test_readme_start_here_has_only_canonical_role_based_entry_points` | README links `docs/getting-started.md#choose-a-root-encryption-workflow`, which is not in the canonical entry list |
| `test_project_map_contract::test_readme_inspection_links_to_canonical_host_workflows` | The order of the README's inspection links changed |

statix findings (repeated keys, style only): `tests/nixtest/startup_recovery_vm_test.nix:34`,
`tests/nixtest/activation_vm_test.nix:37, 40, 48`,
`modules/nixos/services/lx-annotate-local/config.nix:1785`.

## Branches and mergeability

| Branch | Last commit | State |
| --- | --- | --- |
| `feature/s-01-lx-annotate-ci-runner` (PR #181) | 2026-12-17, maddonix | 1 commit ahead, 24 behind, **conflicts**. Resolved locally (s-01 inventory: center key and `dev_01` both kept; host file regenerated; one test updated because s-01 now runs LX-Annotate). Not pushed: the merge cannot pass the pre-commit statix gate or CI while `prototype` is red. |
| `feature/lx-ai-container-jobs` | 2026-12-18, maxhild | Merged; can be deleted |
| `feature/ssh-config` | 2026-12-17, maxhild | Merged; can be deleted |
| `fix/lx-annotate-hls-timer-dispatch` | 2026-12-16, maxhild | Merged; can be deleted |
| `fix/vpn-only-keycloak-postgres` | 2026-12-15, maxhild | Merged (`3b0c3764`); the open decision in the todo list is settled; can be deleted |
| `fix/s-01-temporary-lan-ssh` | 2026-12-17, maddonix | Merged; keep until s-01's checkout has moved to `prototype` (plan step 1) |
| `main` | 2026-12-17 | Release `v2026.12.17` |

## Suggested order

1. Decide concern 1 (automatic deployment workflow) with maxhild.
2. Make `prototype` green:
   - statix findings: separate PR, proven to change no derivation (prepared on
     `fix/prototype-statix`, not pushed);
   - the 6 test failures: issue for maxhild, who decides whether code or test
     is right;
   - prune the 33 passing entries from `tests/ci-known-failures.txt`.
3. Turn on branch protection with required checks for `prototype` and `main`.
4. Push the #181 merge, wait for CI, merge.
5. s-01 plan step 1 (console switch), then the release PR `prototype` → `main`.
6. Delete the merged branches listed above.
