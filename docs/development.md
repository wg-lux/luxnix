# Development

Use this page for contributor-facing configuration changes. For initial host
installation, follow [Getting Started](./getting-started.md); for the complete
generation model, see [Autoconf and Local Inventory](./autoconf.md).

## Development environment commands

### Prepare the local environment file

Every `devenv shell ...` and `devenv tasks run ...` command loads its settings
through secretspec. `devenv.yaml` enables secretspec with the `dotenv`
provider, so values come from a `.env` file in the repository root. The file is
local-only and git-ignored (`**.env` in `.gitignore`); never commit it.

`secretspec.toml` (profile `default`) requires two keys; the rest have
defaults derived from them:

| Key | Required | Meaning |
| --- | --- | --- |
| `HOME_DIR` | yes | Your home directory; `CONFIG_DIR` defaults to `{HOME_DIR}/.config` |
| `WORKING_DIR` | yes | Absolute path of this LuxNix checkout; local storage defaults live below `{WORKING_DIR}/data/` |
| `CONFIG_DIR`, `STORAGE_FAST_ROOT`, `STORAGE_PERSISTING_*` | no | Local storage tooling overrides; omit unless you need them |

Create the file once from the repository root before the first Devenv command:

```bash
cat > .env <<EOF
HOME_DIR=$HOME
WORKING_DIR=$(pwd)
EOF
```

The result looks like `HOME_DIR=/home/<user>` and
`WORKING_DIR=/home/<user>/luxnix`. The `devenv shell` entry hook rewrites
`.env` with exactly these two values on every shell entry (see `enterShell` in
`devenv.nix`), so optional keys added to `.env` by hand do not persist.

A new `git worktree` has no `.env` of its own, so `devenv shell` fails there
until one exists. Create worktrees with `devenv shell agent-worktree <branch>`
(or `scripts/agent-worktree.sh <branch>`), which writes it; see
[one worktree per session](./agent_context.md#one-worktree-per-session).

secretspec's `require_reason` policy (default: agents) refuses non-interactive
and agent access until a reason is given. Agents and automation set
`SECRETSPEC_REASON` per command, for example
`SECRETSPEC_REASON="docs check before PR" devenv tasks run docs:check`.

### Python tooling and quality gates

LuxNix currently supports Python 3.12. The upper bound below 3.13 is deliberate
while controller password hashing depends on Passlib's deprecated `crypt`
compatibility. A maintained hashing-backend migration and installed-artifact
tests are required before raising that bound; this change does not alter hashes.

The base package contains storage-node runtime dependencies. Vault, Autoconf and
playbook tooling use the `controller` extra (`uv sync --locked
--no-default-groups --extra controller` for a controller-only environment).
Use `uv sync --locked --no-default-groups` for the minimal runtime. The default
`uv sync --locked` installs the `dev` group, which includes
controller, test, documentation and lint tooling so existing contributor wrappers
continue to work. `test`, `docs` and `profiling` are separate dependency groups;
profiling tools are opt-in with `uv sync --locked --group profiling`. Ansible's full
distribution is kept in the controller extra for its required collections;
Ansible Core is a transitive dependency rather than a second direct declaration.

Run `devenv tasks run python-quality:check` before submitting Python changes.
Run `devenv tasks run storage-types:check` for changes in
`lx_administration/storage`. The locked mypy check uses `storage-types.yml`
to reject new diagnostics. After fixing typed code, run
`uv run --locked python scripts/python-quality.py --storage-types --ratchet`
to remove resolved diagnostics from the baseline.
`python-quality.yml` pins Ruff, scope, the 120-character line limit and reviewed
diagnostic fingerprints.
The gate permits existing debt to decrease but rejects new diagnostics, even
when another violation of the same rule was removed in the same file. After
fixing debt, `uv run --locked python scripts/python-quality.py --ratchet` removes
resolved fingerprints. It cannot add findings or raise the baseline. The initial
baseline records the current working tree's debt; it is not a clean-lint claim.
Prefer failure-path contract tests before consolidating operational helpers;
do not merge their different lock, subprocess or storage semantics blindly.

Enter the development shell with `devenv shell`. The `manage` wrapper provides
the supported local modes and points deployment requests to the host-specific
guide instead of guessing a target:

```bash
devenv shell manage help
devenv shell manage setup
devenv shell manage dev
devenv shell manage prod
```

The equivalent environment tasks are useful for automation. CUDA probing is
best-effort and does not block the general setup:

```bash
devenv tasks run env:setup
devenv tasks run env:setup-cuda
```

Local EndoReg database initialization is a composite task. Use its lower-level
tasks only when initialization and migration must be run separately:

```bash
devenv tasks run initialize-environment:endoreg-db
devenv tasks run initialize-environment:finished
devenv tasks run endoreg-db:init
devenv tasks run endoreg-db:migrate
```

These database commands change local state. Consult `devenv/commands.yml` for
the canonical invocation, effect summary, and risk label before automating
them.

## Know which file owns a change

- Edit reusable NixOS behavior below `modules/nixos/`.
- Edit reusable Home Manager behavior below `modules/home/`.
- Edit host inputs below `ansible/inventory/host_vars/` and shared defaults
  below `ansible/inventory/group_vars/`.
- Do not hand-edit generated files below `systems/x86_64-linux/` or
  `homes/x86_64-linux/`; regenerate them from their inputs.

The machine-readable ownership map is in `luxnix.yml` under
`artifact_ownership`.

## Reference central settings

NixOS modules can consume centralized host settings through `config`. For
example:

```nix
{
  config,
  ...
}:
let
  repositoryPath = config.luxnix.generic-settings.configurationPath;
in
{
  # Use repositoryPath when declaring the module's configuration.
}
```

The option is declared in
`modules/nixos/luxnix/generic-settings/default.nix`. Host-specific values
belong in the appropriate inventory variables and flow into generated Nix
through Autoconf.

## Install contributor packages

Use this workflow when adding command-line tools for EndoReg client machines:

1. Add tools required on all EndoReg clients to
   `modules/nixos/roles/custom-packages/default.nix`.
2. Prefer the `baseDevelopment` package list for general utilities.
3. Keep service modules limited to hard runtime dependencies.
4. Put host-only packages in the corresponding inventory variables or host
   configuration.
5. Build the host configuration, activate it, and verify the command:

   ```bash
   nix build '.#nixosConfigurations.<host>.config.system.build.toplevel' --no-link
   devenv shell safe-switch <host>   # remote host, from the controller checkout
   ssh <host> command -v <package-command>
   ```

   Only on the machine you are sitting at, activate from a local terminal with
   `nh os switch . --accept-flake-config` instead. Never run
   `nixos-rebuild switch`, `nh os switch` or `nho` over SSH; see
   [Safe remote activation](deployment-guide.md#safe-remote-activation).

## Configure a Home Manager Git identity

Home profiles are generated. Set the Git identity in
`ansible/inventory/host_vars/home/<host>.yml`, not in the generated Home
Manager file:

```yaml
host_home_cli:
  cli.programs.git.userName: "Example User"
  cli.programs.git.email: "user@example.invalid"
  cli.programs.git.allowedSigners: "ssh-ed25519 <public-key> user@example.invalid"
```

`allowedSigners` is public verification material, not a private key or a
secret. Omit the host override to use the shared value from
`ansible/inventory/group_vars/group_home_cli.yml`.

Validate and regenerate after changing inventory inputs:

```bash
devenv tasks run autoconf:check
devenv tasks run autoconf:generate
```

## Repository cleanup policy

Keep source inputs, deployment history, and intentionally maintained host
files in Git. Do not commit local runtime state, generated build output,
archives, or command transcripts. Generated NixOS and Home Manager outputs
remain reviewable when they are part of the repository's host layout, but
they must be regenerated from their documented inputs rather than edited as
if they were source files.

The current cleanup inventory is:

| Item | Decision | Recovery or source of truth |
| --- | --- | --- |
| `result.txt` | Remove; local command transcript | Recoverable from Git history; no repository consumer references it |
| `wg-lux-mcp.zip` | Remove; generated package archive | Rebuild from `wg-lux-mcp/` using the project packaging workflow |
| `result/`, `.devenv/`, `.direnv/`, caches, logs | Ignore; local/generated state | Recreated by Nix/devenv, tests, or the relevant service |
| `systems/x86_64-linux/`, `homes/x86_64-linux/` | Retain; active generated deployment inputs | Regenerate from inventory and templates; see [Autoconf and Local Inventory](./autoconf.md) |
| historical documents and rollback guides | Retain when referenced; label legacy status | Their Git history and the document's stated compatibility purpose |

Before opening a cleanup change, run this check from a clean checkout. It
reports tracked generated/cache candidates and tracked repository-local
bundles; the first command should produce no output, while the second prints
the matching ignore rules:

```bash
git ls-files -z | while IFS= read -r -d '' path; do test -e "$path" && printf '%s\n' "$path"; done | rg '(^|/)(result|build|dist|node_modules|__pycache__|\.pytest_cache|\.mypy_cache|\.direnv|\.devenv|coverage|target|site|\.venv|venv|\.tox|\.cache)(/|$)|(^|/)(result\.txt|wg-lux-mcp\.zip|.*\.log)$'
git check-ignore -v --no-index result/ .devenv/ .direnv/ .ruff_cache/ .pytest_cache/ result.txt wg-lux-mcp.zip
```

If the first command reports an active input, classify it before changing
policy. Never remove secrets, host configuration, deployment inputs, or
rollback documentation merely because they resemble generated content.
