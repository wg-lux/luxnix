# Continuous integration

CI checks pull requests and the `main` and `prototype` branches and moves
`main` forward once a day. It deploys nothing on its own: hosts change through
an operator running `devenv shell safe-switch <host>`
([deployment guide](deployment-guide.md)), or through the manually started
LX-Annotate fleet release below.

## Workflows

| Workflow | Triggers | Jobs |
| --- | --- | --- |
| `.github/workflows/nix-quality.yml` | pull requests, pushes to `main` and `prototype`, Mondays 03:17 UTC, manual | Select CI lanes; Ratcheted source checks; Generated Nix renderer contracts; Flake evaluation 1/4 to 4/4 and the summary job Full flake evaluation; Python correctness and security contracts; Nix contract tests 1/6 to 6/6 and the summary job Nix contract tests; MCP integration and provenance contracts |
| `.github/workflows/coordinator.yml` | every pull request; pushes to `main` and `prototype`, nightly 02:43 UTC, manual | The `coordinator` job: Go race and lease-model checks; nightly fuzzing, `staticcheck` and `govulncheck`. On a pull request that changes none of `packages/lx-cluster`, `tests/atomic-compute`, `flake.nix`, `flake.lock` or the workflow, the job skips its Nix steps and passes |
| `.github/workflows/branch-policy.yml` | pull requests to `main` | Accepts only `prototype`, `release/*`, `hotfix/*` and Dependabot branches ([BRANCHING.md](https://github.com/wg-lux/luxnix/blob/main/BRANCHING.md)) |
| `.github/workflows/promote.yml` | daily schedule, manual (dry run by default) | Daily promotion: fast-forwards `main` to the newest `prototype` commit whose checks all passed, through the hub's reusable workflow and the promotion GitHub App. Never tags, bumps a version or publishes ([BRANCHING.md](https://github.com/wg-lux/luxnix/blob/main/BRANCHING.md)) |
| `.github/workflows/lx-annotate-release.yml` | manual only, on `main` | LX-Annotate fleet release on the self-hosted controller runner, in the `lx-annotate-production` environment: run once without a digest to plan, then again at the same commit with the reviewed `plan_sha256` to apply |

Rulesets on `main` and `prototype` require these checks before a pull request
merges: Ratcheted source checks, Generated Nix renderer contracts, Full flake
evaluation, MCP integration and provenance contracts and `coordinator`; pull
requests to `main` also need Allowed source branch for main. A required check
that never reports blocks the merge, so every required job starts on every pull
request and skips its expensive steps when they do not apply. Python correctness
and the Nix contract tests are not required yet.

Each job has a timeout, and a timeout is a failure. Workflows have read-only
repository permissions. Actions are pinned to commit hashes;
`.github/dependabot.yml` proposes weekly updates against `prototype`.

GitHub apps also post checks: GitGuardian (secret scanning), Graphify (code
graph review) and CodeRabbit (review, currently skipped). They are not part of
the workflows above.

## Lanes and run time

Every job runs on its own hosted runner, so the slowest job sets the run time.
Until December 2026 one job ran all 3,800 Python tests in series and took about
40 minutes; about 470 tests that start `nix eval` needed 38 of them. CI now
splits the suite:

- **Python correctness and security contracts** runs every test that does
  not start Nix (`pytest --lane fast`, a few minutes).
- **Nix contract tests 1/6 to 6/6** run the tests that do
  (`pytest --lane nix --shard K/6`). The summary job **Nix contract tests**
  passes only if every shard passes.
- **Select CI lanes** (`scripts/ci-changes.py`) skips flake evaluation and the
  Nix contract tests on pull requests that change only documentation
  (Markdown files, `docs/structure.yml`, `mkdocs.yaml`, issue templates; a
  script or Nix file under `docs/` still runs them). Pushes, scheduled and
  manual runs always run every lane. The summary jobs pass when their lane
  was skipped this way.

`tests/ci_lanes.py` decides the lane per test: a test is in the Nix lane when
its function, a fixture it uses or a helper under `tests/` that either calls
starts `nix` (a list such as `["nix", "eval", ...]` or a string such as
`"nix build ..."`). Literals inside `assert` statements or comparisons do not
count. A test that starts Nix only through application code needs
`@pytest.mark.nix_eval`; a missed test still runs correctly in the fast lane,
just slower. Check the split locally:

```console
uv run pytest --collect-only -q --lane nix          # tests in the Nix lane
uv run pytest -q --lane fast                        # what the Python job runs
uv run pytest -q --lane nix --shard 2/6             # what Nix shard 2 runs
```

Shards keep each test file together, so module fixtures and cached
evaluations run once per file. They are balanced by `tests/ci-durations.json`.
When one shard takes much longer than the others, download the
`luxnix-nix-tests-junit-*` artifacts of a recent run and refresh the file:

```console
python3 scripts/ci-test-durations.py --output tests/ci-durations.json junit-*.xml
```

Each shard log also lists every test that took two seconds or more.

Some Nix tests read built scripts (`builtins.readFile "${tool}/bin/..."`), so
evaluating them builds the script's closure. Paths that cache.nixos.org does
not serve, such as unfree packages, used to be rebuilt from source on every
runner, 10 to 15 minutes per test. Each Nix shard therefore keeps the paths it
built (`scripts/ci-nix-cache.py`): after the tests it writes them with
`nix-store --export`, together with the references they need from
cache.nixos.org, and `actions/cache` stores the result under a key derived
from `flake.lock` and the shard number. The next run substitutes those
references and imports the paths before the tests. Large build-only toolchains
are left out. Locally added references that no substituter serves, such as
`-source` paths, go into the archive, and paths restored from the cache stay in
it while they remain valid. A new `flake.lock` starts an empty cache. The step "Export paths
built in this job" lists what was kept.

## Flake evaluation

A single `nix flake check --no-build` needs about 11 GB and is killed on a
hosted runner. CI instead runs `scripts/flake-eval.py`, which evaluates the
`drvPath` of every NixOS system, Home Manager activation package, check,
package, dev shell and the formatter in its own `nix eval` process. Four
matrix jobs each take every fourth target; the **Full flake evaluation** job
passes only if all four pass. Nothing is built, so VM tests are evaluated but
not run. Each `nix eval` may take 5 minutes and is restarted once if it hangs;
the log then shows a `nix eval timed out` warning. Other errors are not retried.

Run it locally the same way:

```console
python3 scripts/flake-eval.py --list            # targets
python3 scripts/flake-eval.py --jobs 4          # everything, about 3 minutes
python3 scripts/flake-eval.py --shard 2/4       # what CI shard 2 runs
```

`devenv tasks run nix-quality:full` still runs `nix flake check --no-build`
on machines with enough memory; see [Nix quality](nix-quality.md).

## Python tests and the known-failure baseline

The Python job and the Nix test shards together run `tests` and
`feature-tracking/test_tracker.py`. The suite has long-standing failures, listed in `tests/ci-known-failures.txt`.
`scripts/check-test-baseline.py` reads the JUnit report and:

- fails on any failure or error that is not in the list,
- fails when pytest did not finish (exit code other than 0 or 1, missing or
  empty report),
- posts a notice for a listed test that passed or no longer exists, but does
  not fail, because some listed tests are flaky. Each lane passes `--partial`,
  so a listed test that runs in another lane is not reported as missing.

Only remove lines from the list: fix a test, then delete its entry. Never add
a new failure to make CI green. The list reflects the hosted runner; a few
tests fail only on developer machines (library or tool versions) and are not
listed.

## Reading a failing pull request

1. Open the failing job. For the Python job and the Nix test shards, the step
   "Reject failures outside the known-failure baseline" names each new failure.
2. For flake evaluation, the shard log shows `FAIL <target>` and the last
   lines of the Nix error, plus the command to reproduce it.
3. A job that ends after a few minutes with "The runner has received a
   shutdown signal" (exit code 143) ran out of memory or was cancelled; rerun
   it once, and report it if it repeats.
4. When every flake evaluation shard, the Nix test shards and `coordinator`
   fail within the same minute with `Failed to fetch git repository`, a flake
   input host was unreachable, not your change. The `winapps` input comes from
   `gitlab.phaidra.org`, which returned errors on 20 December 2026 (10:06 and
   12:25 UTC). Rerun the failed jobs once the host answers.

## Self-hosted runner on s-01

s-01 carries a GitHub Actions runner for jobs that are too large for hosted
runners, such as full system builds and NixOS VM tests. It is configured but
**no workflow uses it yet**.

**Isolation.** The repository is public and s-01 also holds VPN keys,
centrally managed secrets and LX-Annotate data. The runner therefore runs in a
NixOS container (`services.luxnix.ciRunner`,
`modules/nixos/services/ci-runner`):

- Private network with NAT to the internet only. Traffic from the container to
  private ranges (VPN, LAN, loopback, link-local) and to the host itself is
  dropped.
- No host directories are mounted except the read-only registration token.
  Host secrets under `/etc/secrets` and `/var/lib` are not visible.
- `nix build` in a job uses the host's Nix daemon (container store is
  read-only). Downloads with a fixed hash run in the host network, so the
  host's build users (`nixbld`) may reach only DNS and public addresses.
- The container is limited to 10 GiB of memory and half the default CPU weight,
  so LX-Annotate keeps priority.
- s-01 does not route between LAN and VPN even though NAT enables forwarding.

**Register the runner once** (repository administrator, then s-01 operator):

1. On GitHub: *Settings → Actions → Runners → New self-hosted runner*. Copy only
   the token from the `--token` line. It expires after one hour.
2. On s-01, write it without echoing it to the terminal history:

   ```bash
   sudo install -d -m 0700 -o root -g root /var/lib/luxnix-ci-runner
   sudo sh -c 'umask 077; cat > /var/lib/luxnix-ci-runner/registration-token'
   # paste the token, press Enter, then Ctrl-D
   sudo systemctl start container@ci-runner
   ```

3. Check: `sudo machinectl list` shows `ci-runner`, and the runner `s-01`
   appears as *Idle* on GitHub with the labels `self-hosted`, `Linux`, `X64`,
   `luxnix` and `s-01`.

Leave the token file in place. The runner keeps its own credential after
registration and the expired token is useless. Without the file the container
does not start (its unit requires the path). To register again, for example
after removing the runner on GitHub, replace the file with a new token and
restart `container@ci-runner`.

**Before a workflow uses it:**

- *Settings → Actions → General*: keep "Require approval for all outside
  collaborators". Never run fork pull requests on this runner.
- Select it only in jobs that run on `push` to `prototype` or `main`, or on
  pull requests from branches of this repository:

  ```yaml
  jobs:
    vm-tests:
      if: github.event_name == 'push' || github.event.pull_request.head.repo.full_name == github.repository
      runs-on: [self-hosted, luxnix, s-01]
  ```

- gs-01 as a second runner is tracked in `docs/tasks/todo.md`.

The registration token is the one secret that is not centrally managed yet:
the controller vault only generates passwords and cannot hold tokens issued by
GitHub. It is short-lived, so it is placed by hand; see the task list.

## Not covered yet

A shared Nix binary cache for all CI jobs (the Nix test shards only keep their own built paths), and running
VM tests are tracked in `docs/tasks/todo.md`.
