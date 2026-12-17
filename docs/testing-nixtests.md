# Configuration and Nixtest Suites

LuxNix has two complementary Nix configuration entry points. Use the repository
configuration suite for every exported host and Nixtests for focused safety and
VM contracts.

The complete test ownership map is
[`tests/layout.yml`](https://github.com/wg-lux/luxnix/blob/main/tests/layout.yml).
The default Python command is deliberately scoped to `tests/`; the nested
`wg-lux-mcp` project is an independent package and must be tested from its own
directory with its own locked dependencies.

## Python contracts

Run the repository Python suite from the root:

```bash
uv run pytest -q
```

This command does not discover `wg-lux-mcp/tests`. Run that project separately
when changing it:

```bash
cd wg-lux-mcp && uv run pytest -q
```

Optional CUDA probes are not part of the default suite; use
`devenv tasks run env:setup-cuda` when the host supports them.

The same repository suite is available through the command catalog:

```bash
devenv tasks run tests:pytest
```

## Repository configuration suite

Run the full host evaluation and build loop from the repository root:

```bash
./tests/run-configuration-tests.sh
```

By default the suite evaluates every exported host and builds each successful
configuration with `--no-link`. It never activates a host. Builds run one at a
time with an 80-second limit each. For faster feedback, check derivation paths
without building, or retry just the slow hosts with a larger budget.

```bash
./tests/run-configuration-tests.sh --eval-only
./tests/run-configuration-tests.sh --timeout 1800 gc-06 gs-01 gs-02 s-02
```

Put options before host names. The suite validates the entire selection against
the flake before evaluating individual hosts. It continues after failures,
lists failed hosts at the end and exits nonzero if any failed. Each attempt
writes diagnostics to `tests/eval-logs/<host>-eval.log` and, in build mode,
`tests/eval-logs/<host>-build.log`. Evaluation alone leaves build logs intact.
A targeted retry only covers the selected hosts.

## Nixtest entry point

From the LuxNix repo root:

```bash
nix run .#nixtests -- --workers 1
```

The flake also exposes the derivation as:

```bash
nix build .#nixtests
```

## What It Covers

The current suite focuses on operational safety around Vault-backed `lx-annotate` deployment.

### Contract Tests

These are fast source-level checks that verify:

- Vault bootstrap service wiring exists
- `managed-secrets` includes `customSecrets`
- secret refresh and atomic replacement are enabled
- lx-annotate Vault secrets stay root-only
- lx-annotate Vault mode asserts required prerequisites

### Fresh encrypted installation in a small VM

Run the packaged installer against disposable virtual disks before using a new
release. This fixture uses a minimal NixOS target and test-only credentials.
It exercises interrupted installation, resume, UEFI boot, LUKS2 unlock and
PAM login. The offline installed guest must have its expected hostname,
machine ID, readable Ed25519 host public key and registered system closure.
There is no network adapter on this boot, so DHCP can time out before the
multi-user target. The test guest already contains the installer bundle.
Verify USB boot, cache import and physical disk identities separately on the
[actual target](boot-storage-quickstart.md#fresh-installation). Site enrollment
also has separate tests.

On a Linux controller with KVM and a user systemd instance, first check
`free -h`, `cat /proc/pressure/memory` and `df -h "$HOME" /nix/store`.
Use a disk-backed private directory with space for the closure and virtual
disks. The driver prefers `XDG_RUNTIME_DIR` over `TMPDIR`. Setting only
`TMPDIR` can leave the entire guest disk on the desktop's runtime tmpfs.

```bash
set -eu
work=$(mktemp -d "$HOME/.luxnix-vm-XXXXXXXX")
driver=$(systemd-run --user --pipe --quiet --wait --working-directory="$PWD" \
  -p MemoryMax=1500M -p MemorySwapMax=0 \
  nix build .#checks.x86_64-linux.boot-storage-fresh.driver \
  --no-link --no-update-lock-file --max-jobs 1 --cores 1 --print-out-paths)
systemd-run --user --pipe --quiet --wait --working-directory="$work" \
  -p MemoryMax=2100M -p MemorySwapMax=0 -p 'UnsetEnvironment=DISPLAY WAYLAND_DISPLAY' \
  -E XDG_RUNTIME_DIR="$work" -E TMPDIR="$work" \
  "$driver/bin/nixos-test-driver" --output_directory "$work"
```

These limits apply separately to the Nix client and test driver. The Nix
daemon and other applications have their own budgets. Monitor available RAM
and swap in another terminal. Run one VM at a time. On memory pressure, stop
the test and investigate before retrying. Keep test output private. For a
separate data disk, repeat with `boot-storage-fresh-multidisk.driver` in a
new directory. Run registration checks separately with
`python -m pytest -q tests/test_vault_site_enrollment_preflight.py tests/test_vault_fleet_enrollment.py`.

### VM Reachability Tests

These use NixOS VMs to verify:

- a secret/bootstrap failure does not make the machine unreachable over SSH
- an application service failure does not remove administrative reachability

### Build-Time nginx Validation

Every host with `services.nginx.enable` runs the real `nginx -t` against its
rendered configuration as part of `system.build.toplevel`, through
`system.checks` (module `modules/nixos/services/nginx-config-check/`, option
`services.luxnix.nginxConfigCheck.enable`, default on). A configuration nginx
would reject therefore fails the build, before activation stops the running
nginx. nixpkgs' own `services.nginx.validateConfigFile` only runs gixy, whose
parser accepted the unbalanced quote that broke gc-02 activation on
2026-12-04.

In the sandbox, TLS file arguments point at throwaway material, writable
runtime paths move to a scratch root, and `bind`/`listen` are no-ops. Only
argument values are substituted, so syntax errors are never masked and
reported line numbers match the original file. A missing non-store `include`
or an unsupported file directive fails loudly rather than being skipped.

The regression test builds a valid configuration and expects the gc-02 failure
to be rejected:

```bash
nix build .#checks.x86_64-linux.nginx-config-check --no-link -L
```

## Why This Matters

These tests are intended to prevent two classes of outage:

- secret-management regressions that break encrypted-data boot
- security hardening changes that accidentally lock out authorized operators

## Extending The Suite

Tests live in:

- [`tests/nixtest`](https://github.com/wg-lux/luxnix/tree/main/tests/nixtest)

Rules of thumb:

- use script tests for static module contracts
- use VM tests only for boot order, reachability, or service-failure behavior
- keep VM tests narrow and single-purpose so failures stay attributable

Files ending with `*_test.nix` are autodiscovered by the flake.
