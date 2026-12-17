# Continuous integration

CI checks pull requests and the `main` and `prototype` branches. It deploys
nothing: hosts change only through an operator running
`devenv shell safe-switch <host>` ([deployment guide](deployment-guide.md)).

## Workflows

| Workflow | Triggers | Jobs |
| --- | --- | --- |
| `.github/workflows/nix-quality.yml` | pull requests, pushes to `main` and `prototype`, Mondays 03:17 UTC, manual | Ratcheted source checks; Generated Nix renderer contracts; Flake evaluation 1/4 to 4/4 and the summary job Full flake evaluation; Python correctness and security contracts; MCP integration and provenance contracts |
| `.github/workflows/coordinator.yml` | pull requests, pushes to `main` and `prototype`, nightly 02:43 UTC, manual | Go race and lease-model checks; nightly fuzzing, `staticcheck` and `govulncheck` |
| `.github/workflows/branch-policy.yml` | pull requests to `main` | Accepts only `prototype`, `release/*`, `hotfix/*` and Dependabot branches ([BRANCHING.md](https://github.com/wg-lux/luxnix/blob/main/BRANCHING.md)) |

Each job has a timeout, and a timeout is a failure. Workflows have read-only
repository permissions. Actions are pinned to commit hashes;
`.github/dependabot.yml` proposes weekly updates against `prototype`.

GitHub apps also post checks: GitGuardian (secret scanning), Graphify (code
graph review) and CodeRabbit (review, currently skipped). They are not part of
the workflows above.

## Flake evaluation

A single `nix flake check --no-build` needs about 11 GB and is killed on a
hosted runner. CI instead runs `scripts/flake-eval.py`, which evaluates the
`drvPath` of every NixOS system, Home Manager activation package, check,
package, dev shell and the formatter in its own `nix eval` process. Four
matrix jobs each take every fourth target; the **Full flake evaluation** job
passes only if all four pass. Nothing is built, so VM tests are evaluated but
not run.

Run it locally the same way:

```console
python3 scripts/flake-eval.py --list            # targets
python3 scripts/flake-eval.py --jobs 4          # everything, about 3 minutes
python3 scripts/flake-eval.py --shard 2/4       # what CI shard 2 runs
```

`devenv tasks run nix-quality:full` still runs `nix flake check --no-build`
on machines with enough memory; see [Nix quality](nix-quality.md).

## Python tests and the known-failure baseline

The Python job runs `tests` and `feature-tracking/test_tracker.py`. The suite
has long-standing failures, listed in `tests/ci-known-failures.txt`.
`scripts/check-test-baseline.py` reads the JUnit report and:

- fails on any failure or error that is not in the list,
- fails when pytest did not finish (exit code other than 0 or 1, missing or
  empty report),
- posts a notice for a listed test that passed or no longer exists, but does
  not fail, because some listed tests are flaky.

Only remove lines from the list: fix a test, then delete its entry. Never add
a new failure to make CI green. The list reflects the hosted runner; a few
tests fail only on developer machines (library or tool versions) and are not
listed.

## Reading a failing pull request

1. Open the failing job. For the Python job, the step "Reject failures outside
   the known-failure baseline" names each new failure.
2. For flake evaluation, the shard log shows `FAIL <target>` and the last
   lines of the Nix error, plus the command to reproduce it.
3. A job that ends after a few minutes with "The runner has received a
   shutdown signal" (exit code 143) ran out of memory or was cancelled; rerun
   it once, and report it if it repeats.

## Not covered yet

Required status checks and branch protection, a Nix binary cache for CI, and
running VM tests are tracked in `docs/tasks/todo.md`.
