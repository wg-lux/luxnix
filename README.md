# LuxNix 🌐

LuxNix is a NixOS configuration framework for reproducible multi-host deployments with security-focused defaults.

**Clinical LX-Annotate requires verified LUKS2 root encryption.** From this
checkout, run `devenv shell luxnix setup` or open **Setup → Choose root
encryption workflow**. [Choose the correct workflow](docs/getting-started.md#choose-a-root-encryption-workflow)
before installing or bringing a host into clinical use.

## Start Here

| Goal | Entry point |
| --- | --- |
| Set up or deploy a host | [Getting Started](docs/getting-started.md) |
| Browse operator and contributor guides | [Documentation Home](docs/index.md) · [Documentation Map](TABLE_OF_CONTENTS.md) |
| Inspect paths, workflows, commands, and risks as data | [Project Map](luxnix.yml) · [Developer Command Catalog](devenv/commands.yml) |

## New machines

For graphical setup on Windows, Linux or macOS, launch the
[Desktop wizard](docs/getting-started.md#desktop-wizard).
For LX-Annotate or a Podman app with optional Nginx, see
[Application setup](docs/deploying-services-lx-annotate-style.md#choose-an-application).

[Prepare a checkout](docs/getting-started.md#start-on-bare-metal) on the trusted
computer that will build the installer. From its root run

```bash
devenv shell luxnix install
```

Choose **+ Register a new machine** for a laptop, server or study workstation.
To resume preparation, run the same command and select its name. Follow the
[guided steps](docs/getting-started.md#continue-a-fresh-installation).
For a verified NixOS live USB, [transfer the bundle](docs/boot-storage-quickstart.md#transfer-the-installer)
if you built it elsewhere. The experimental [host-specific ISO](docs/boot-storage-quickstart.md#build-a-host-specific-iso)
combines the live system and bundle on one boot USB. Both paths need
independent persistent storage for the journal and encrypted credentials.
Review every selected disk before approving erasure. If installation stops,
[resume with the original journal](docs/boot-storage-quickstart.md#continue-an-interrupted-fresh-installation).
[Preserve an existing system](docs/boot-storage-quickstart.md#preserve-an-existing-installation)
if you need to keep its data.

## Inspect the repository

To read the guides, open [Documentation Home](docs/index.md) in your Git
browser or local Markdown viewer. Running LuxNix requires Nix with flakes
enabled; contributor tasks also require Devenv.

```bash
git clone https://github.com/wg-lux/luxnix.git
cd luxnix

# List the host configurations exported by this checkout
nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
```

Success prints a JSON list of host names. To evaluate or build one of them,
follow [Getting Started](docs/getting-started.md). Evaluation checks whether a
configuration can be resolved. Building prepares its software locally.
Only the separately approved fresh installer can repartition the selected
disks in this workflow.

### Validate before activation

Before remote changes, verify the installed host key and run the evaluation,
build and connectivity checks in that guide. Activate remote hosts only with
`devenv shell safe-switch <host>`, which rolls back automatically when the new
generation is not acknowledged. See
[Safe remote activation](docs/deployment-guide.md#safe-remote-activation).
If an activated generation is unhealthy, select the previous NixOS generation
in the boot menu or run `nh os rollback` at the host's console, then check
`systemctl --failed` and the affected service. Keep deployment logs and
do not delete paths directly from `/nix/store`.

Contributors should start with [Development](docs/development.md) and
[Nix Quality](docs/nix-quality.md). Change generated host and home outputs
through their inventory or template inputs. For documentation changes, follow
[Maintaining documentation](docs/documentation.md).

Agents and automation should read [`luxnix.yml`](luxnix.yml) first for
structured paths, ownership, workflows, and command risks.

## Repository Structure

Branch roles and pull request targets are described in [BRANCHING.md](BRANCHING.md).

```text
luxnix/
├── flake.nix                 # Nix flake entry point
├── luxnix.yml                # machine-readable project map and workflows
├── secrets-management.yml    # central cross-repository rotation catalog
├── nix-quality.yml           # Nix quality policy, baselines, and progress
├── boot-storage.yml          # boot-storage workflow contract
├── TABLE_OF_CONTENTS.md      # generated documentation map
├── autoconf/                 # centralized pipeline options and intermediates
├── ansible/                  # inventory, variables, roles, and local facts
├── conf/                     # Nix generation templates
├── devenv/                   # contributor packages, tasks, and wrappers
├── shells/                   # Snowfall development-shell definitions
├── lx_administration/        # Python administration and Autoconf package
├── lib/                      # Snowfall helpers and repository task scripts
├── modules/                  # reusable Home Manager and NixOS modules
│   ├── home/
│   └── nixos/
├── packages/                 # project package definitions
├── overlays/                 # package-set overrides
├── systems/                  # generated or host-specific NixOS entry points
├── homes/                    # generated or user-specific home entry points
├── kubernetes/               # cluster deployment manifests
├── topology/                 # nix-topology module for flake output
├── scripts/                  # operational and maintenance tools
├── tmux/                     # inventory-driven session configuration
├── tests/                    # Python and Nix regression contracts
└── docs/                     # canonical operator and contributor guides
```

## Supported Host Types

- `gc-*`: development workstations
- `gs-*`: GPU servers
- `s-*`: base/service servers
- `c-*`: client-type hosts

## Internal Service Login (Project-Specific)

For environments using the EndoReg stack:

1. Log in to Keycloak: <https://keycloak.endo-reg.net/>
2. Complete required actions (email verification, OTP, password change).
3. Log in to Nextcloud via Keycloak: <https://cloud.endo-reg.net/login>

## License

MIT (see [LICENSE](LICENSE)).
