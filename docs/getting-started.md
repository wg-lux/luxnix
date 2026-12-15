# Getting Started

Use this guide to prepare and install a LuxNix host. You can also inspect an
existing configuration locally before deciding whether to deploy it.

For a fresh installation, [start the guided installer](#continue-a-fresh-installation).
Choose [study client](#study-client) or [laptop](#laptop) first. A laptop
used for a study needs both checklists. Then follow [installation](#install-a-host)
and [first boot](#first-boot-and-registration) in order.

Before installation, complete the [Machine Setup Secrets Checklist](machine-secrets-checklist.md)
to identify credentials to deliver and secrets provisioned by the selected roles.

For a concise, machine-readable index of repository paths and commands, see
[`luxnix.yml`](https://github.com/wg-lux/luxnix/blob/main/luxnix.yml). Its workflow risk labels distinguish read-only
inspection from local-state and remote deployment operations.

## Desktop wizard

Use Python 3.12. On Linux and macOS, the launcher opens the desktop
window when Tk is available. If Tk is missing or cannot open a window,
the same command opens a local browser wizard. Windows uses Tk.
Use `python3` in place of `python` if needed.

Keep the launcher running during browser setup. If the browser does not
open, paste the private link printed in the terminal into a browser on
the same computer. The link expires after 15 minutes. **Cancel**,
a successful terminal launch or displaying an in-window report ends the
local server session. Closing the tab alone leaves it running until timeout
or Ctrl+C. Credentials and disk approvals stay in the terminal.

**From a GitHub checkout**, double-click `LuxNix.pyw` on Windows with Python
file associations enabled, or run these commands from a terminal.

```sh
git clone https://github.com/wg-lux/luxnix.git
cd luxnix
python LuxNix.pyw
```

On NixOS, to explicitly use the Tk window, run
`nix-shell -p 'python312.withPackages (p: [p.tkinter])' --run 'python LuxNix.pyw'`
from the checkout.

**From a wheel**, install the LuxNix administration package in an active
Python 3.12 virtual environment. Substitute your wheel's filename.
To produce the wheel from a reviewed checkout, run `uv build --wheel` first.

```sh
python -m pip install --force-reinstall ./dist/lx_administration-0.1.0-py3-none-any.whl
luxnix-gui
```

The desktop entry point also works as `python -m lx_administration.gui`.
Opening the window needs no Nix installation or network connection.

For [administrator operations](#administrator-operations), use the other sections of the same window.

1. Under **Setup**, choose machine setup, networking, profile validation, fresh installer
   preparation, in-place encryption or inspection. For existing data, read
   [Preserve an existing installation](boot-storage-quickstart.md#preserve-an-existing-installation).
2. Select the trusted checkout on the Linux machine that will run the command.
   It needs Nix and `devenv` on its path. On Linux, browse locally or choose SSH.
   On Windows and macOS, use OpenSSH to reach Linux. Verify and save the host
   key independently before launching. Use an SSH alias for custom ports or
   identity files. Supply absolute paths on that machine. The launcher does
   not upload profiles or copy a checkout.
3. Review the destination, effects and Linux command. **Back** edits the
   selection. **Open terminal** starts the selected workflow. On macOS,
   allow Terminal automation when prompted. On Linux, install a terminal
   such as xterm if none is detected. Enter credentials and approvals only
   in that terminal. **Finish** closes the launcher and leaves the workflow
   running.

For **Encrypt in place**, select the step once in the window. **Status**
is the default. **Show result here** displays saved progress or the result
of **Verify**. Choose the terminal option if SSH or a hardware check needs
an interactive prompt. **Start** and **Resume** can offer a RAM boot.
Leave it off for signed staging. Review the target and disk serials in the
terminal before giving any approval. Update the target checkout along
with the launcher so both support `--step`.

On Linux the launcher checks for an interactive terminal before reporting
success. It tries other installed terminals if the first one fails. A
delayed window cannot start a second copy of the reviewed command.
The terminal stays open after completion so you can read the exit status.

Under **Setup → Encrypt in place**, select **Start without backup** to skip the
local PostgreSQL and application file copy. In the terminal wizard, type
`encrypt` at the opening prompt, then choose `start-no-backup`. Use this
when there is no application data to preserve or you have tested a recent
independent backup. Choose `start` to make the copy. Both paths check recovery
access and ask for approval before disk changes.

For a disposable installer stick, first choose **Setup → Encrypt in place →
Prepare recovery USB**. This separate step [erases the whole stick](boot-storage-quickstart.md#prepare-a-disposable-usb-stick)
after typed approval. Skip it for an existing recovery drive.

Connect the recovery drive to the **target**. Run `lsblk -fp` there and enter
its ext4 or Btrfs filesystem path in **Recovery device**. Leave the field blank
for automatic selection. See [choosing a recovery device](boot-storage-quickstart.md#choose-a-recovery-device)
for terminal examples and supported steps.

If **Encrypt in place** cannot open a terminal, open one yourself on the
intended Linux machine. From the trusted checkout run
`devenv shell`, then `luxnix wizard encrypt`. Check the displayed target and
progress before accepting the suggested next action. If the wizard reports an already encrypted root with no
migration configured, use **Inspect encrypted storage** to check it.
If a workflow started and the connection then dropped, check saved
migration progress before retrying.

Run hardware checks on the target. For a network change or reboot, keep
independent console access in case SSH disconnects. Building an installer
leaves disk erasure to the separately confirmed installer step.

### Administrator operations

Use your personal operator account. The launcher reviews a command before
running it. The selected host and service enforce their existing permissions.
Use absolute paths on the machine that runs the command. The launcher never
uploads weights or credentials.

**Host monitoring** — Choose **Check connectivity** for a single inventory
host or group on a Linux controller. For **Monitor hosts**, use the local
controller checkout on Linux with Devenv or macOS with `uv` and OpenSSH.
Enter your personal SSH and LX-Annotate login and individual inventory
hosts separated by commas or spaces. Open the loopback URL printed in the
terminal and enter its session code. Keep the terminal open. Review CPU,
GPU, disk space and transfers before separately confirming any video
offload. Stop the dashboard with Ctrl+C. See the
[monitoring guide](guides/lx-annotate-monitoring.md) for site permissions.
The dashboard runs on the controller desktop because its port is private.

**AI models** — On Linux locally or over SSH, use **Hash model weights**
and **Prepare a model inventory entry** with a Nix-enabled checkout and
the staged weights. Use **Browse** for the native file chooser on local
Linux. The browser and remote picker run `lux-assets browse-weights` through
Nix in the selected trusted checkout. Start in the operator's home folder
and use **Parent folder** to navigate to a different location. Remote
browsing requires a pinned SSH key and noninteractive SSH login. Only
directory and file names return to the launcher. No upload takes place.

Choose **Show result here** for the SHA-256 or inventory YAML. Compare
the digest against the reviewed release. Supply the actual catalogue model
type, version and ordered training label set. Review and deploy the YAML using
the [asset guide](guides/lx-package-channel.md#install-local-models-and-lx-dtypes-packages).
On a configured host, **Apply all deployed assets** restarts registration
for every declared model, package and vocabulary. Earlier successes can
persist after a later failure. Check asset status and validate inference
before selecting a model. You can also list local Ollama models and
inspect the server, loader and worker units. These host operations need
the installed tools and no source checkout.

**Virtualization shares** — Follow the [private browser access rollout](virtualization-guide.md#browser-access-for-a-team).
After approving a private endpoint, choose **Create a reviewer share**,
enter the center key and HTTPS origin, then check the preview. Save the
`.url` shortcut and the `.txt` instructions for the reviewer. On desktops
without a shortcut handler, open the URL in the instructions. Choose
**Finish** after saving. This offline action checks syntax only. Verify
routing, TLS, center roles and revocation separately. No DNS record,
account, network route, VM or shared folder is created. For personal
operator access, **Open an operator tunnel** runs the
[scoped Firefox workflow](lx-annotate-remote-tunnel.md) from a local
Linux checkout with XWayland. Never distribute operator credentials.

## Start on bare metal

1. On a working computer, back up anything on the destination disk and
   USB stick. Download the [NixOS graphical ISO](https://nixos.org/download/)
   for the target architecture. Verify the download against its published
   checksum. Use an image writer to write the ISO to the USB stick, then
   boot it from the target's UEFI boot menu. Connect Ethernet or Wi-Fi.
2. Choose your starting environment.
   - **Fresh LuxNix install** — Open a terminal in the live session. It
     already has Nix. Skip the graphical installer. Keep inventory changes,
     recovery information and encrypted credentials on separate persistent
     storage or a controller. The live session disappears on reboot.
   - **Plain NixOS first** — Follow the [NixOS installer](https://nixos.org/manual/nixos/stable/).
     Choose language, keyboard, user and destination disk. Review encryption
     and partition changes before installing. Reboot without the USB stick.
     Use the existing-system workflow to keep this installation. A later
     fresh installation would erase the selected disks.
   - **Existing Linux controller** — Skip the USB steps. If Nix is missing
     on a systemd machine with SELinux disabled and sudo available, download
     and review the [official multi-user installer](https://nixos.org/download/).
     Run these commands as your normal user and open a fresh terminal afterward.

     ```bash
     curl -fL --proto '=https' --tlsv1.2 https://nixos.org/nix/install -o install-nix
     less install-nix
     sh install-nix --daemon
     ```

3. Check Nix, then start a temporary shell with Git and
   [Devenv](https://devenv.sh/getting-started/). The
   [Nix features](https://nix.dev/manual/nix/stable/command-ref/conf-file.html)
   below apply to this terminal. For a persistent installation, use
   `nix profile install nixpkgs#devenv` and install Git if needed.

   ```bash
   nix --version
   export NIX_CONFIG="${NIX_CONFIG:-}
   extra-experimental-features = nix-command flakes"
   nix shell nixpkgs#git nixpkgs#devenv
   ```

4. Use your existing deployment checkout if you have one. Otherwise clone
   the project on persistent storage. From its root, prepare the
   [local environment](development.md#prepare-the-local-environment-file)
   and enter the project's shell.

   ```bash
   git clone https://github.com/wg-lux/luxnix.git
   cd luxnix
   if [ ! -e .env ]; then
     (umask 077; printf 'HOME_DIR=%s\nWORKING_DIR=%s\n' "$HOME" "$PWD" >.env)
   fi
   devenv shell
   ```

5. Inside the shell, run `luxnix wizard`. Choose **First installation**
   for explanations even when the checkout lists other machines. Empty
   inventories start with explanations automatically. Type `:q` to cancel.
   Follow the [inventory wizard](#inventory-wizard) below. Internet access
   for downloads is separate from fleet VPN access.

## Who this is for

- You are installing or reprovisioning a LuxNix host.
- You have local console access for installation. A controller can be added later.
- You want one reliable path from clone to first successful deploy.

## Components you need

- `luxnix` repository (this repository)
- Nix with flakes enabled on the control machine
- Devenv for cataloged tasks and shell wrappers
- A local, git-ignored `.env` with `HOME_DIR` and `WORKING_DIR` ([Prepare the local environment file](./development.md#prepare-the-local-environment-file))
- For remote administration, an SSH keypair on the control machine

Notes:
- The Python admin package is part of this repository as `lx_administration/`.
- Older docs may mention `luxnix_administration`; use `lx_administration`.

## Read command examples

Run control-machine commands from the repository root. Replace values in angle
brackets before running a command; do not paste the brackets literally.

| Value | How to choose it |
| --- | --- |
| `<host>` | A host returned by the discovery command below, matching the intended machine |
| `<target-ip>` | The independently confirmed address of that machine in the installer |
| `<staging-root>` | The protected directory prepared by the admin password installation guide |

A **flake** is the repository's Nix entry point; `flake.lock` records its pinned
dependencies. **Inventory** is the host and group data under `ansible/inventory/`.
**Autoconf** turns that data and templates into configuration files.
**Activation** applies a built configuration to a machine.

## Inspect an existing host locally

With Nix and flakes enabled, run:

```bash
nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
```

Expect a JSON list of host names. For a local evaluation or build of an existing
configuration, choose one and use the commands in step 5 below, replacing
`<host>`. If you change inventory inputs first, validate and regenerate them as
shown in step 4. Stop after evaluation and build if you only want to inspect the
configuration; connectivity checks and subsequent steps concern deployment.

## Study client

Before generating the host, agree on the site hostname, VPN address, center key,
operator, data custodian, storage capacity and backup destination. Obtain approval
for the study and its data flow separately from machine enrollment.

1. Reserve one unused VPN address. In `ansible/inventory/hosts.ini` give the
   hostname a single `ansible_host` under `[all]`. Add the same name to
   `active_clients`, `operator_unlocked_secrets`, `gpu_client` and
   `endoreg_client`. Check the GPU and driver requirements before adopting the
   GPU profile. Include `hub_enrollment_admin_access` if gs-02 is the controller.
2. In `ansible/inventory/host_vars/<host>.yml` set `luxnix_dev_repo` to the
   durable deployment checkout. Under `host_roles` set
   `endoreg-client.defaultCenterKey` to the approved database key. Under
   `host_luxnix` explicitly set `vault.client.auth.deferUntilProvisioned` to
   `"false"` unless the temporary host exception in the enrollment guide is
   needed. Verify the evaluated center, outbound mTLS, DNS, trusted CA, clock,
   VPN routing and OIDC redirect addresses. Keep shared defaults in the group.
3. Register exactly one matching receiver node in the gs-02 inventory. Follow
   [Add a new site](vault-hub-machine-enrollment.md#add-a-new-site-to-the-configuration)
   for the node fields and shared-secret path. Confirm the center exists on
   both sides before running node provisioning. Build both hosts, review their
   generated configurations together and deploy the receiver first.
4. Arrange the [site credentials](machine-secrets-checklist.md) with their owners.
   Include the enabled client account, VPN certificate and matching private key,
   Keycloak client registration, application keys, identity salt custody and
   recovery copies. Distinguish files required by the installer from keys
   created by the service or delivered by the hub. If a required input is
   unavailable, stop before erasure. Never clone a site's identities.
5. For a separate media disk, match every Disko by-id path and serial to the
   profile. Confirm the application and database mountpoints, space for imports
   and retention, GPU support, and a tested independent restore. Keep transfers
   and clinical input out of acceptance testing until both sides are approved.

## Laptop

1. Decide whether this is a managed NixOS machine or a Home Manager profile on
   an existing OS. A Home-only entry uses the two Home Manager inputs in step 3
   below and skips disk installation and remote inventory registration.
2. For managed NixOS, reserve a unique hostname and VPN address under `[all]`
   and add the host to `active_clients` and `operator_unlocked_secrets`.
   A general-purpose laptop needs no study groups, receiver node or AppRole.
   Select the actual desktop, accounts, locale, keyboard and Home Manager users.
   Review the inherited administrator keys with the machine owner.
3. Connect AC power. Record UEFI support, storage controller and disk identity,
   CPU microcode, graphics adapters and PCI IDs, Wi-Fi firmware, wired adapter
   and keyboard layout. Use `intel_gpu_laptop` only if its Intel and NVIDIA
   PRIME assumptions match. Check initrd modules for the internal disk and
   keyboard. Verify the early-boot keyboard layout before choosing a passphrase.
4. Use the single-disk EFI and encrypted Btrfs layout unless the hardware calls
   for additional independent data disks. Review encrypted swap or disable it.
   Do not assume hibernation works without a verified encrypted resume device.
   Keep the recovery copy separate from the laptop.
5. After [first boot](#first-boot-and-registration), test login without a network,
   Wi-Fi, VPN, audio, graphics, external displays, lid close, suspend and resume,
   battery operation and a second cold boot. Test recovery with the owner.
   [Remote unlock](remote-unlock-laptop.md) is a later opt-in for a stable
   wired LAN with console fallback.

## Install a host

New client and server installations require `boot-luks` with LUKS2 root.
The former `unencrypted-root` installation path is retired and rejected.
Use the [fresh encrypted installer](boot-storage-quickstart.md) for new or
explicitly disposable machines. Existing contents that must survive use the
separate `luxnix migrate` workflow.

Start with [guided installation](#continue-a-fresh-installation). The checklist
below describes the individual checks for operators preparing a release manually.
Skip commands the guide has already completed for this revision. Preparation
does not authorize erasure: the live installer verifies the selected hardware
and requires separate typed consent. Retain independent recovery access and any
application keys or data still needed elsewhere. For local development only,
continue with [Development](development.md).

1. Boot trusted NixOS installer media in UEFI mode on the selected machine.
   Work at its console. Record the [hardware identifiers](boot-storage-quickstart.md#fresh-installation)
   and separate the installer, target and credential disks. Keep the target
   unmounted and installer swap disabled. Remote installation assistance
   requires independent verification of the temporary SSH identity.
2. Clone LuxNix on the control machine:
   - `git clone https://github.com/wg-lux/luxnix.git`
   - `cd luxnix`
3. Select and configure the target hostname:
   - Discover existing exported hosts with
     `nix eval --json '.#nixosConfigurations' --apply builtins.attrNames`.
   - For a new remote host, add it to `ansible/inventory/hosts.ini`, including
     the appropriate inventory groups, and add its durable values below
     `ansible/inventory/host_vars/<host>.yml`.
   - Only `active_clients` receives generated systems. Check the hostname is
     unambiguous in inventory and is distinct from any group. Use
     `template_name: main` for the standard system template. Review the
     `host_luxnix` storage layout, persistent root identity and hardware
     settings. Exclude legacy container mounts from a fresh layout.
   - Put shared values below `ansible/inventory/group_vars/`; its `README.md`
     documents ownership and load order.
   - When Home Manager is needed, add the host to
     `ansible/inventory/home-hosts.yml` and add its values below
     `ansible/inventory/host_vars/home/<host>.yml`.
4. Validate and generate the derived configurations:
   - `devenv tasks run autoconf:check`
   - `devenv tasks run autoconf:generate`
   - Review `systems/x86_64-linux/<host>/default.nix` and the optional generated
     home entry; do not edit either output directly.
   - Add or verify adjacent `disks.nix` and `hardware-configuration.nix` only
     when the generated system entry point imports them. See
     [Hardware Setup](./hardware-setup.md).
   - Ensure the host disk module applies `../encrypted-layout.nix`, the system
     has one EFI partition and one `cryptroot`, and the evaluated admin has
     sudo and a persistent hash file. Verify SSH keys before remote use. Include new inputs
     and generated entries in the reviewed Git release. Use a clean checkout
     outside `/tmp` and retain its commit and lock-file digest.
5. Run preflight checks:
   - `nix eval '.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath'`
   - `nix build '.#nixosConfigurations.<host>.config.system.build.toplevel' --no-link`
   - Before remote operations on an already pinned host, run
     `devenv shell check-connectivity <host>`. A blank machine can complete
     local installation before its permanent SSH identity exists.

   Evaluation should print a `/nix/store/…drv` path. A successful build exits
   with status zero; `--no-link` creates no `result` link. Evaluation and build
   may download dependencies or populate the local Nix store, but do not
   activate the configuration. The connectivity check contacts the target and
   must succeed before deployment.

6. Choose [how to set the first admin password](admin-passwords.md#6-install-on-a-new-machine).
   You can enter it on the live system. Keep controller keys off the target.
7. Follow the [live installation checklist](boot-storage-quickstart.md#stage-the-required-credentials)
   with the prepared bundle, independent journal and encrypted credential media.
8. Remove installer media after the installer reports success. Keep the
   journal, custody media and matching bundle available for recovery.

## Inventory wizard

LuxNix recommends safe defaults. Choose your own tools and services and
run only the steps you need. A missing optional dependency should affect
only the feature that uses it. For instance, optional hub secrets need not
delay their consumers. When a value arrives, delivery restarts only the
configured active units whose value changed.

### Choose a workflow

Run `devenv shell luxnix wizard`. If the inventory contains hosts, choose
**Edit an existing machine**, **Define a new machine** or **First installation**.
The hostname marker is a hint. Check the target yourself.

At the opening prompt or purpose selection, type `network` for the
[networking wizard](#networking-wizard) or `encrypt` for the
[in-place encryption guide](boot-storage-quickstart.md) on this computer.
You can also type `network` at the address prompt. Switching discards
unsaved answers. Restart setup after finishing the other wizard.
Direct entry points are `luxnix wizard network` and `luxnix wizard encrypt`.
If the local root already uses LUKS2 and no migration is configured,
the encryption wizard exits successfully and suggests a read-only inspection.

The wizard checks local interface addresses against the configured
inventory subnet. An absent match can mean an offline VPN, a new machine
or a controller on another network. A match does not prove VPN connectivity.
For a new host, Enter accepts the suggested inventory address when one is
available. Check any reservations outside this checkout first. This
reserves an address for Autoconf without configuring a tunnel.

### Continue a fresh installation

Start or resume from an interactive terminal in the trusted controller's checkout.

```bash
devenv shell luxnix install
```

Select a machine by name or number. For a new host, press `+`, choose
**Define a new machine** if prompted, review the inventory changes and
confirm **Continue with these steps now?** after applying them.

Press Enter for the next step, `o` to review steps or `q` to stop.
At **Prepare administrator credentials**, press `s` to choose the first
password in the live installer. For managed preparation, Enter offers to
[set up the controller vault](vault-setup.md#set-up-the-controller-vault).
Keep the master key on the controller. Import any password chosen locally
before synchronizing secrets.

| Step | Counts as done when |
| --- | --- |
| Render the system | Autoconf has written the host's `default.nix` |
| Declare the disks | `disks.nix` names disks by their by-id path |
| Administrator credentials | The local vault holds the host's password and hash |
| Review and commit | The checkout is clean |
| Evaluate | This exact revision evaluated and fits the installer |
| Measure the hardware | A valid profile names this host and checkout |
| Build the installer | The bundle matches the revision and the profile |
| Copy to media | The copied path list matches the bundle |

Commit your own changes. The guide never commits. A new commit repeats the
evaluation and build. After an inventory edit, regenerate with `o`: the guide
checks that the files exist, not that they are current. Skip the media copy if the installer runs on the same computer. Measure the profile on the target, then choose
**Use a profile measured on the target** on the controller.

The guide ends by listing the required credentials and the installer commands.
It cannot erase a disk. The installer does that after its own checks and typed
approval. See the [installation checklist](boot-storage-quickstart.md#stage-the-required-credentials).

### Edit an existing machine

Select the inventory host and choose settings, address or Autoconf.
Settings opens a private copy of the host YAML in `VISUAL`, `EDITOR` or
Nano. Use a waiting editor such as `code --wait`. Keep secrets out of YAML.
Save and exit to review the diff. Changing an address updates inventory
only. Check VPN routing and SSH identities separately.

In a terminal, confirm the local edit, then decide separately whether to
check and regenerate **all managed systems and homes**. Generation does
not activate a system. You can also select generation without editing.
For a patch to review later or a direct interactive edit, use one of these
commands, replacing `<host>` with the inventory hostname.

```bash
devenv shell luxnix wizard --edit <host> --output "$HOME/host.patch"
devenv shell luxnix wizard --edit <host> --apply
```

### First laptop, no server

Use an encrypted working environment and a checkout for your network.
The laptop can be its own controller. Reserve a hostname and an address
in the configured inventory subnet. The address identifies the machine
in Autoconf even before you set up the VPN. You do not need a reachable
server, an SSH login, remote inference or a study center.

```bash
devenv shell luxnix wizard --local --apply
```

Choose `laptop`, confirm the permanent deployment checkout and review
the summary. Use `r` to restart, `:q` to cancel or `y` to create the draft.
With `--apply`, the wizard displays the diff, checks it, then asks before
editing local inventory and any selected disk declaration. It does not
commit, deploy, format disks or contact a secrets server. Keep your
existing inventory if adding to a fleet. In a separate new network,
`hosts.ini` can start with just an empty `[all]` section. Keep the shared
role and group definitions. Review inherited users, keys, services and
network settings independently.

For a file review instead, omit `--apply`. Printing is the default.
Output files must be new paths outside the checkout and use mode 0600.

```bash
devenv shell luxnix wizard --local --output "$HOME/new-machine.patch"
git apply --stat "$HOME/new-machine.patch"
git apply --check "$HOME/new-machine.patch"
less "$HOME/new-machine.patch"
```

After review, apply the saved file once with `git apply "$HOME/new-machine.patch"`.
This covers the inventory edits in [installation step 3](#install-a-host).
The wizard prints a checklist, then offers to
[continue with it](#continue-a-fresh-installation) after `--apply`. Print it again with
`devenv shell luxnix wizard --guide <host>`.

**No SSH host key yet?** Continue locally. A new machine can evaluate and
install before it has a registry entry. The wizard checks the proposed
hostname, `.intern` name and VPN address against the checkout without
contacting the target. For a missing entry, Nix may warn that the SSH
identity guard is inactive. [Register the installed host key](ssh-host-identity.md#register-a-new-machine)
from a trusted console before remote management or enrollment.

1. Review the [laptop checklist](#laptop), including hardware and optional
   Home Manager inputs. Run `devenv shell luxnix wizard run generate`.
   It validates Autoconf before generation.
2. Keep the initial [local Ansible Vault](vault-setup.md) on encrypted
   storage. Review the generated inventory first. Bootstrap synchronizes
   the inventory, so `--local-hostname` does **not** limit its scope.
   Run `devenv shell luxnix wizard run bootstrap --local-hostname <host>`.
   Confirm the local update, then follow [admin credentials](admin-passwords.md)
   to import, validate and export the account credentials. Back up
   `~/.lxv` independently and protect `~/.lxv.key` separately. Verify
   recovery before erasing the only machine.
3. Review and build the release, then follow the
   [encrypted installation guide](boot-storage-quickstart.md). The wizard
   forwards `run profile`, `run install`, `run inspect` and `run migrate`
   to the corresponding existing commands. Use `run migrate` to preserve
   existing data. The fresh installer checks the profile, password and
   actual devices and asks for typed consent before erasure. Finish with
   [cold boot checks](#first-boot-and-registration). Skip remote checks
   until you want remote management.

### Hardware and RAID

On the target, run `devenv shell luxnix wizard --probe "$HOME/target.json"`.
Transfer the report privately if using another controller. It includes
serials. Pass `--hardware "$HOME/target.json"` to the wizard for CPU, RAM,
graphics and storage recommendations. The wizard never substitutes the
controller's disks. Review every by-id path and serial on the target.
An apparently blank disk can still contain valuable data.

Choose one fresh UEFI system disk or press Enter to defer selection. With
enough separate disks, choose RAID1 with two members or RAID10 with four,
then select the members explicitly. This adds an encrypted Btrfs archive
at `/archive` and leaves root on a separate disk. Keep independent backups.
See [storage arrays](storage-arrays.md) for additional layouts, monitoring
and replacement procedures. Existing arrays require a separate migration
plan. Only the fresh installer creates arrays and erases their members.

### Networking wizard

Run `devenv shell luxnix wizard network` and choose a workflow. Enter
`:q` to cancel before confirming a change. Only temporary Ethernet needs NetworkManager
and `nmcli`. The two Ethernet workflows use IPv4 and leave IPv6 automatic.

1. **Plan Ethernet** on any controller. Enter the target interface name
   from `ip link`, then accept DHCP or choose `static`. For static IPv4,
   enter the reserved address with prefix and an on-link gateway, or leave
   the gateway empty for a local subnet. Space-separated IPv4 DNS servers
   replace DHCP DNS. Blank keeps DHCP DNS or leaves static DNS unset.
   Review the summary and choose `y` to print YAML or `r` to restart.
   Merge the keys into the single `host_nixos` mapping in
   `ansible/inventory/host_vars/<host>.yml` via `luxnix wizard --edit <host>`.
   Check competing profiles and address reservations before running
   `luxnix wizard run generate`. The plan creates no files.
2. **Fleet VPN and services** lists inventory reservations and approved
   endpoints. Choose Edit and Address to change a reservation, or New to
   select services for a new machine using the [site rules](#central-services-and-offload).
   Existing edits offer a reviewed local diff in a terminal. New machines
   print a patch. An inventory address does not connect a VPN.
3. **Connect this installer** from its local console. Select a listed
   Ethernet interface by name. Review the settings before typing
   `connect <interface>`. This may interrupt SSH. NetworkManager activates
   a memory-only profile with autoconnect off. Check the address and routes
   in another console with `ip address` and `ip route` before confirming
   the checkpoint. Without confirmation NetworkManager restores the prior
   device configuration after 90 seconds. The temporary profile can remain
   in memory until NetworkManager restarts. Use Plan Ethernet separately
   for the installed system.
4. **Add an SSH host key** on the connecting computer. Enter the destination
   inventory name, for example `s-01`. The wizard uses the checkout's Ed25519
   pin if available. Otherwise paste the public key from
   `sudo cat /etc/ssh/ssh_host_ed25519_key.pub` on the installed machine's
   trusted console. Compare the displayed fingerprint with
   `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` there. Only if they
   match, type `trust s-01` for this example. The wizard adds missing hostname,
   `.intern` and VPN address entries to your local `~/.ssh/known_hosts`.
   Investigate conflicts before connecting. This grants no login access,
   changes no VPN settings and leaves the [shared registry](ssh-host-identity.md#register-a-new-machine)
   unchanged.
5. **Join this machine to the VPN** creates a signing request on the client.
   Return here to install signed credentials and connect after registration.
6. **Register a VPN client** signs the request on the existing EasyRSA
   authority or reserves the inventory address locally on the VPN server.
7. **Check VPN credentials and connectivity** validates the local client files,
   checks the service and assigned tunnel address, and pings the server.
8. **Renew or revoke a VPN certificate** manages issued certificates on the
   authority and publishes the signed revocation list on the server.

Follow the [AGLNet enrollment steps](network-architecture.md#enroll-a-vpn-client)
for the order, file locations, approvals and server enforcement settings.
SSH trust and VPN enrollment are independent.

### Central services and offload

Omit `--local` to see the configured server choices. Local custody remains
available for ordinary machines. The site default comes from the network
and GPU client group settings. To add approved endpoints, edit
`lx_administration/wizard-network.yml`. Both maps use inventory names
as keys. Keep private credentials outside the repository.

- Each `servers` entry supplies `url` (an HTTPS origin) and `backend`
  (`vault` or `openbao`). Selecting one configures the client. Ordinary hosts get the client
  authentication defaults without study-transfer certificates. Verify
  routing, CA trust and host-specific enrollment separately. Never select
  a different authority as an automatic fallback during outages.
- A study workstation needs the configured site contract and matching
  receiver. Enter an approved exact center key or select an existing one.
  Check that both databases recognize the center. Only grant the enrollment
  administrator group when you have reviewed its SSH restrictions.
- Each `inference` entry supplies `url`, `provider` (`ollama` or `vllm`),
  `model`, an approved `centers` list, and three runtime paths under
  `/etc/secrets` or `/run/secrets` named `caFile`, `clientCertificateFile`
  and `clientKeyFile`. Confirm mTLS, model availability and data-flow
  authorization before use. Local inference remains selectable. Media
  transfers still use the enrolled receiver. See [LLM settings](guides/llm-configuration.md).

### Move selected local records to server custody

Use a short-lived scoped token for a dedicated KV v2 mount on an initialized
Vault or OpenBao server. Allow reads of selected data and metadata and
creation of missing records under `custody/`. Deny overwrite and deletion.
Keep this namespace separate from application tokens. Confirm the HTTPS
origin and CA with the custodian and verify local backups first.

Prepare an owner-private mode-0600 YAML manifest outside the checkout on
protected storage. Use the actual encrypted record names from local vault
metadata. The fields below are labels for your own values.

```yaml
version: 1
target:
  url: <approved HTTPS origin>
  ca_file: <absolute path to the verified CA>
  token_file: <absolute path to the protected short-lived token file>
mount: <dedicated KV v2 mount name>
records:
  - <exact local password record name>
  - <matching hash record name>
```

For mutual TLS also supply `client_cert_file` and `client_key_file` under
`target`. Include both members of account pairs. Only explicitly named
password and system-password records are supported. Master keys, host
PSKs, private keys and server tokens stay outside this flow.

```bash
devenv shell luxnix transfer "$HOME/transfer.yml"
devenv shell luxnix transfer "$HOME/transfer.yml" --apply
devenv shell luxnix transfer "$HOME/transfer.yml" --verify
```

Preview contacts the server without writing. The Go workflow repeats
preview before publication, asks for a typed confirmation and verifies
every selected record afterward. It creates missing records at
`custody/<record-name>` in the selected mount with field `value`.
Matching values are unchanged. A conflict or deleted record stops the
operation. After an interruption recheck the preview and rerun. Keep the
local vault, backups and recovery key. Copying these records does not
transfer machine identities or switch consumers. Test server recovery and
enroll each client separately using [hub delivery](hub-secret-delivery.md)
before moving any dependency to the server.

### Add a server purpose

Add a distinct ID in `lx_administration/machine-purposes.yml` with a
`label` and a list of existing inventory `groups`. For example, after
reviewing both groups for the intended web server, add this entry.

```yaml
web-server:
  label: Base server with Nginx
  groups: [base_server, nginx_host]
```

Keep reusable service settings in group variables. Optional `roles` lists
existing role names with a boolean `.enable` option, as in the laptop entry.
The wizard adds the Autoconf system group and `operator_unlocked_secrets`
automatically. Pair `gpu_client` and `endoreg_client` to request study
settings. Keep language and hub administration out of purpose groups.
Preview the new choice, check its patch and evaluate the generated system
before deployment.

## First boot and registration

At the target console, unlock root with the disk passphrase. Log in using the
separate admin password. Keep this session open while testing remote access.

```bash
hostnamectl --static
findmnt -no SOURCE,FSTYPE /
sudo cryptsetup status cryptroot
swapon --show
systemctl --failed
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Check the hostname, Btrfs root on the expected mapping, LUKS2, encrypted or
absent swap, and all required data mounts. Investigate failed units before
starting writers. Run `devenv shell luxnix inspect <host>` from the reviewed
checkout **on the installed machine**. Confirm administrator sudo and any
enabled client login. Apply the selected Home Manager profile with
`nh home switch` from its configured checkout when needed.

For remote access, [register the installed machine](ssh-host-identity.md#register-a-new-machine)
and verify a fresh login before closing the console. If the public key is
absent, follow the console checks there. Local-only setup can continue.

### Complete study registration

From the reviewed controller checkout, confirm the site and receiver revisions
and the exact target before requesting a short-lived token from the custodian.
The enrollment command changes both hosts and can start queued transfers.

```bash
devenv shell vault-site-preflight <host> --controller
devenv shell check-connectivity <host>
devenv shell check-connectivity gs-02
devenv shell enroll-reachable-hub-sites --site <host> --ask-sudo-password
```

Use the [enrollment procedure](vault-hub-machine-enrollment.md#enroll-a-configured-site)
for the private prompts. Refresh managed secrets on the site, remove any
temporary defer exception, regenerate and deploy the reviewed configuration.
Check [both sides](vault-hub-machine-enrollment.md#verify) for authentication,
certificate identity and renewal, node provisioning, envelope keys and workers.
Test application login and one approved nonclinical transfer with a matching
receiver receipt. On a failed run, reconcile the existing identity before
retrying. Never mint replacement credentials just to clear a failed check.

Record the operator, host, release, locked inputs, storage and login results,
SSH fingerprint, backup restore result and outstanding exceptions. For a site,
include the approved center, receiver and acceptance record. Keep values,
tokens and raw diagnostic logs out of the record.

## Preflight checklist

Run these before a production deploy:

- Host exists in flake outputs:
  - `nix eval --json '.#nixosConfigurations' --apply builtins.attrNames`
- Target reachable over SSH:
  - `devenv shell check-connectivity <host>`
- Optional full-repo config validation:
  - `./tests/run-configuration-tests.sh`
- Deploy from the controller checkout:
  - `devenv shell safe-switch <host>` (add `--action boot` to stage for the
    next reboot); see
    [Safe remote activation](deployment-guide.md#safe-remote-activation)

## Canonical vs aliases

Always use canonical commands in documentation and runbooks:

- Remote host OS switch: `devenv shell safe-switch <host>` from the controller
  checkout; stage for the next boot with
  `devenv shell safe-switch <host> --action boot`. Never run `nixos-rebuild
  switch`, `nh os switch` or `nho` over SSH on a remote host; see
  [Safe remote activation](deployment-guide.md#safe-remote-activation).
- Local OS switch, only in a terminal on the machine you are sitting at:
  `nh os switch . --accept-flake-config`. The connectivity guard refuses
  `sudo nixos-rebuild switch --flake '.#<host>'` and its alias `nho` when
  network, VPN or SSH units restart, because they activate through
  `systemd-run`; see the [LuxNix Cheatsheet](https://github.com/wg-lux/luxnix/blob/main/LxCheatsheet.md).
- Local stage next boot without live activation: `sudo nixos-rebuild boot --flake '.#<host>'` (alias: `nhb`)
- Update inputs only: `nix flake update --flake <checkout>` (alias: `nhu`)
- Home switch: `nh home switch` (alias: `nhh`)
- GC: `nix-collect-garbage -d` (alias: `cleanup`)

Rebuild aliases require `LUXNIX_FLAKE` and `LUXNIX_HOST`; they do not use `nh`'s
temporary activation. Follow the [SSH deployment checks](deployment-guide.md#ssh-access-during-updates)
and retain console recovery for changes that could break remote access.

## If deployment fails

- Start with [Common Errors](https://github.com/wg-lux/luxnix/blob/main/CommonErrors.md).
- Then review:
  - `logs/connectivity-*.log`
  - `tests/eval-logs/*.log`

For an installer failure, leave the target in the installer, preserve the
in-place conversion journal, and follow the interrupted-conversion recovery procedure before retrying.
For an activation failure on an existing installation, select the previous
NixOS generation in the boot menu or run `nh os rollback` in a terminal at the
host's console (`safe-switch` rolls back on its own; see
[Safe remote activation](deployment-guide.md#safe-remote-activation)), then
verify SSH, `/run/current-system`, mounts, and critical services. Restore
host-specific files from the approved backup if required, regenerate from the
canonical inventory, and repeat all preflight checks before deployment. Treat
the procedure as incomplete until those checks pass.
