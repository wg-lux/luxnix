# Getting Started

**Adding a machine?** The controller is the trusted computer where you edit
the checkout and build the installer. The target is the machine you will erase.
They can be the same computer if the checkout and recovery media are safe
outside the disks being installed.

- **No checkout yet** — [Start on bare metal](#start-on-bare-metal).
- **Running LX-Annotate?** [Set up and verify required root encryption](#choose-a-root-encryption-workflow).
- **Checkout ready** — [Run the guided installation](#continue-a-fresh-installation).
- **Set up an application** — [Choose LX-Annotate, a Podman container or a reverse proxy](deploying-services-lx-annotate-style.md#choose-an-application).
- **Keep an existing system** — [Preserve its data](boot-storage-quickstart.md#preserve-an-existing-installation).

For a concise, machine-readable index of repository paths and commands, see
[`luxnix.yml`](https://github.com/wg-lux/luxnix/blob/main/luxnix.yml). Its workflow risk labels distinguish read-only
inspection from local-state and remote deployment operations.

## Choose a root encryption workflow

**Clinical LX-Annotate requires verified LUKS2 root encryption.** A running
web service alone cannot establish that the operating system protects its
keys, credentials and database. [Check the storage boundary](lx-annotate-encrypted-data.md#check-storage)
before bringing the target into clinical use.

Run `devenv shell luxnix setup` in a terminal or select **Setup → Choose root
encryption workflow** in the desktop or browser wizard. Check the displayed
hostname first. Over SSH this is the remote machine.

| What do you need? | Choose | Where to run it |
| --- | --- | --- |
| Install on new disks or disks explicitly approved for erasure | **1** to [prepare a fresh LUKS2 installer](#continue-a-fresh-installation). Disk erasure requires separate approval at the live console. | Trusted controller |
| Check an already encrypted installation | **2** to verify mounts, secondary keys and the administrator hash with sudo. | Installed target |
| Keep the current installation or resume a conversion | **3** to [open the in-place guide](boot-storage-quickstart.md#preserve-an-existing-installation). Verify an independent restore first. The guide may mount recovery media to read progress. | Machine being converted |

If you are unsure, choose **?** for the reference or press **Enter** to exit.
Opening the chooser does not scan disks. For fresh installs, keep the root
passphrase off the target and verify a cold boot and login before handover.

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

1. Under **Setup**, choose **Install a new machine** to register or resume. Other tasks include networking, profile validation, installer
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

For a registered machine, choose **Check installation progress** and
**Show result here** to see controller evidence and the next step. Review
the host and checkout, then choose **Continue preparation** to open that
host's guide in the terminal. The profile check also offers an inline result. **Build a bootable installer
ISO** starts the experimental build on the selected Linux controller.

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

For in-place encryption with a spare disposable stick, choose **Setup → Encrypt in place →
Prepare recovery USB**. This separate step [erases the whole stick](boot-storage-quickstart.md#prepare-a-disposable-usb-stick)
after typed approval and creates a recovery filesystem. It does not create
bootable media. Skip it for an existing recovery drive or a fresh install.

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

For a fresh install, the NixOS USB boots the target. The LuxNix guide
builds a host-specific program that runs **inside** that live session.
If the target hardware is already recorded, you can build an
[experimental installer ISO](boot-storage-quickstart.md#build-a-host-specific-iso)
on the controller and skip the upstream image. Otherwise, prepare the USB
in steps 1 and 2 to measure the target and use the controller for steps 3–5.
The repository's legacy `systems/x86_64-install-iso/` definitions include
preset access settings and are outside this workflow.

1. On a working computer, back up anything on the destination disk and
   USB stick. Download the [NixOS graphical ISO](https://nixos.org/download/)
   for the target architecture. Verify the download against its published
   checksum. Use an image writer to write the ISO to the USB stick, then
   boot it from the target's UEFI boot menu. Connect to the network if
   you need downloads or remote assistance.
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
   - **Existing Linux controller** — The controller itself needs no USB boot. If Nix is missing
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
   as your normal user.

   ```bash
   git clone https://github.com/wg-lux/luxnix.git
   cd luxnix
   if [ ! -e .env ]; then
     (umask 077; printf 'HOME_DIR=%s\nWORKING_DIR=%s\n' "$HOME" "$PWD" >.env)
   fi
   ```

5. [Start the guide](#continue-a-fresh-installation) on the controller.
   Downloads need internet access. You can reserve an inventory address
   before you have VPN connectivity.

## Who this is for

- You are installing or reprovisioning a LuxNix host.
- You have local console access for installation. The live machine can also serve as the controller with persistent storage.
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

Start with [root encryption](#choose-a-root-encryption-workflow) using
`devenv shell luxnix setup`. After a cold boot, run option **2** on the
installed target. Resolve failures before clinical use.

For LX-Annotate choose **study-client** during registration. The role already
[configures Nginx for the site](deploying-services-lx-annotate-style.md#lx-annotate-on-a-study-workstation).

Before generating the host, agree on the site hostname, VPN address, center key,
operator, data custodian, storage capacity and backup destination. Obtain approval
for the study and its data flow separately from machine enrollment.

The study wizard drafts the inventory groups, host settings, receiver entry
and minimal admin Home Manager inputs. Review the following in the diff
before applying it. Avoid adding a second copy of any entry.

1. Reserve one unused VPN address. In `ansible/inventory/hosts.ini` give the
   hostname a single `ansible_host` under `[all]`. Add the same name to
   `active_clients`, `operator_unlocked_secrets`, `lx_annotate_site` and
   `endoreg_client`, and to `gpu_client` for an NVIDIA machine. Check the GPU and
   driver requirements before adopting the GPU profile. Include `hub_enrollment_admin_access` if gs-02 is the controller.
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
   an existing OS. A Home-only entry uses the two [Home Manager inputs](#manual-preflight)
   and skips disk installation and remote inventory registration.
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
2. On the controller, [prepare the checkout](#start-on-bare-metal) once.
3. [Register the host](#continue-a-fresh-installation). Review the group
   memberships, inherited users and SSH keys, permanent deployment checkout,
   storage settings and any changes to other machines. For role-specific
   checks see [study client](#study-client) and [laptop](#laptop).
4. Have the guide generate the configuration and declare the target disks.
   Inspect the generated imports and [hardware files](hardware-setup.md).
5. Choose [how to set the first admin password](admin-passwords.md#6-install-on-a-new-machine).
   You can enter it on the live system. Keep controller keys off the target.
6. Review the full Git release including new files, then commit it.
   The guide evaluates the clean revision before building the installer.
   Keep the commit and lock-file digest for recovery.
7. [Transfer the bundle](boot-storage-quickstart.md#transfer-the-installer) and follow the live checklist
   with the independent journal and encrypted credential media.
8. After success, shut down, disconnect the removable media and
   [boot from the installed disk](#first-boot-and-registration). Keep the
   journal, custody media and matching bundle available for recovery.

### Manual preflight

The guide handles preparation. For independent review or troubleshooting,
check `ansible/inventory/hosts.ini`, shared `ansible/inventory/group_vars/`
and `ansible/inventory/host_vars/<host>.yml`. Home Manager uses
`ansible/inventory/home-hosts.yml` and `ansible/inventory/host_vars/home/<host>.yml`.
Review generated system and home entries without editing them directly.

For manual generation and validation, replace `<host>` with your registered name.
Review all generated files before building.

```bash
devenv tasks run autoconf:check
devenv tasks run autoconf:generate
nix eval '.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath'
nix build '.#nixosConfigurations.<host>.config.system.build.toplevel' --no-link
```

This builds the host system only. Use the guide to build the installer bundle. Before remote operations on a pinned host, run
`devenv shell check-connectivity <host>`.

## Inventory wizard

LuxNix recommends safe defaults. Choose your own tools and services and
run only the steps you need. A missing optional dependency should affect
only the feature that uses it. For instance, optional hub secrets need not
delay their consumers. When a value arrives, delivery restarts only the
configured active units whose value changed.

### Choose a workflow

For [fresh installation](#continue-a-fresh-installation), use the guide below.
For inventory work alone run `devenv shell luxnix wizard`. If the inventory contains hosts, choose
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

1. Choose **+ Register a new machine**. If you already applied the draft,
   choose its name or number instead. Press `:q` to cancel the interview.
2. Select a purpose and an unused hostname. Accept the suggested free VPN
   address or enter your reservation. Confirm the permanent checkout path
   on the installed host, for example `/home/admin/luxnix`.
3. Choose **0 Keep local** for optional central services you do not use.
   That choice is independent of VPN enrollment. If a server has no VPN
   files yet, answer **y** to **Defer VPN enrollment**. Keeping the client
   enabled requires [four OpenVPN files](machine-secrets-checklist.md#credentials-supplied-from-outside-the-machine).
   [Study clients](#study-client) require a receiver and separate site preparation.
4. Type **y** to create the draft. Read the diff, approve the local edit
   and choose **Continue preparing this machine now?** Press Enter at the
   render step and review the Autoconf prompt. It can regenerate other hosts.
5. At **Declare the target disks**, press Enter. For a blank UEFI system
   disk, type `here` only if you are physically working on the target.
   For a plain live USB without Devenv, enter `manual` on the controller
   and follow the [hardware prompts](hardware-setup.md#fresh-installation-without-devenv).
   After reviewing the diff, continue at step 6.
   On a separate target with a checkout and Devenv, run the following there.

   ```bash
   devenv shell luxnix wizard --probe "$HOME/target.json"
   sudo cat /sys/class/dmi/id/product_uuid
   ```

   Transfer the report privately and enter its absolute path on the controller.
   Compare the whole-disk ID, serial and byte count with the target console.
   Select its number. With a report, supply the target UUID to save a private
   profile outside Git, or press Enter to measure later. Review the disk diff
   before approving.
   For arrays start with [Hardware and RAID](#hardware-and-raid) before registration.
6. If **Prepare administrator credentials** appears, press **s** to
   [set the first password on the target](admin-passwords.md#6-install-on-a-new-machine).
   Enter offers [managed Vault setup](vault-setup.md#set-up-the-controller-vault)
   for the whole inventory. Keep the master key on the controller.
7. At **Review and commit**, use `git status --short` to find new files
   as well as edits. Inspect and stage only the intended inventory, disk and
   generated files. Review `git diff --cached`, commit and return to the guide.
   Keep hardware reports, profiles and credentials outside Git.
8. Press Enter for each remaining step. Verify the profile against the target,
   then build the bundle. At **Export the installer cache**, choose **Enter**
   for a cache, **i** for a bootable ISO, or **s** if the live session already
   contains the bundle. Use **o** to revisit steps or **q** to stop. Resume
   with the same install command and the registered name.

| Step | Counts as done when |
| --- | --- |
| Render the system | Autoconf has written the host's `default.nix` |
| Declare the disks | `disks.nix` names disks by their by-id path |
| Administrator credentials | The local vault holds the host's password and hash |
| Review and commit | The checkout is clean |
| Evaluate | This exact revision evaluated and fits the installer |
| Measure the hardware | A valid profile names this host and checkout |
| Build the installer | The bundle matches the revision and the profile |
| Export the installer cache | The matching ISO is still present or a cache receipt records matching store paths at export time |

After inventory edits, use **o** to repeat generation. The guide detects
existing files but cannot tell whether you regenerated them. New commits
repeat evaluation and build. If the profile is still missing, measure on
the target or choose **Use a profile measured on the target**. Skip export
if the complete bundle is already in the live Nix store. An export receipt
cannot tell you whether the drive is still present or readable.

Inspect progress at any time with `devenv shell luxnix wizard continue <host> --status`.
It reads the checkout and saved evidence without building or contacting the
target. Optional administrator setup can wait until installation.

The final screen lists the required credentials and the live command. Use
**e** to export again, **i** to build an ISO, **o** to revisit steps or Enter
to finish. The controller cannot erase the target. [Transfer the bundle](boot-storage-quickstart.md#transfer-the-installer)
and [start the live wizard](boot-storage-quickstart.md#live-installation-wizard).

### Edit an existing machine

Select the inventory host. Choose **5 Add a container application** for a
[Podman app with optional Nginx](deploying-services-lx-annotate-style.md#add-a-container-application).
For other changes choose settings, address or Autoconf.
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

Use the [guided installation](#continue-a-fresh-installation) and select
`laptop`. Choose **Keep local** and skip managed credentials. Keep the
existing inventory and review the [laptop checklist](#laptop). The address
is reserved for later. No reachable server or VPN is needed.

For an inventory-only review without server choices, use
`devenv shell luxnix wizard --local --output "$HOME/new-machine.patch"`.
Review the private file and apply it once with `git apply "$HOME/new-machine.patch"`
if approved. Resume the guide by name.

**No SSH host key yet?** Continue locally. A new machine can evaluate and
install before it has a registry entry. The wizard checks the proposed
hostname, `.intern` name and VPN address against the checkout without
contacting the target. For a missing entry, Nix may warn that the SSH
identity guard is inactive. [Register the installed host key](ssh-host-identity.md#register-a-new-machine)
from a trusted console before remote management or enrollment.

After installation, complete the [cold boot checks](#first-boot-and-registration).

### Hardware and RAID

On the target, run `devenv shell luxnix wizard --probe "$HOME/target.json"`.
Transfer the report privately if using another controller. It includes
serials. Before registering a machine with an array, run
`devenv shell luxnix wizard --hardware "$HOME/target.json" --apply` on the controller for CPU, RAM,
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
   unchanged. If two inventory hosts share a VPN address, the wizard lists
   both names and stops before writing any keys for that address. Confirm
   the assignment with the network operator before retrying. An Ansible
   connection override does not change the VPN address the wizard pins.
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
SSH trust and VPN enrollment are independent. If multiple VPN servers or
duplicate server addresses are listed, option 5 still lets the client create
its own key and signing request. Resolve the inventory with the network
operator before signing, installing credentials or connecting.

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
automatically. Pair `lx_annotate_site` and `endoreg_client` to request study
settings; add `gpu_client` for NVIDIA hardware. Keep language and hub administration out of purpose groups.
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
for the private prompts. The playbook refreshes managed secrets and the site
runtime and tests mTLS. If a temporary defer exception was used, remove it,
regenerate and deploy the reviewed configuration.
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

For a [fresh installation failure](boot-storage-quickstart.md#continue-an-interrupted-fresh-installation),
keep the live session, original bundle, journal and credential media.
For [in-place conversion](boot-storage-quickstart.md#preserve-an-existing-installation),
keep the conversion journal and follow that workflow's recovery instructions.
For an activation failure on an existing installation, select the previous
NixOS generation in the boot menu or run `nh os rollback` in a terminal at the
host's console (`safe-switch` rolls back on its own; see
[Safe remote activation](deployment-guide.md#safe-remote-activation)), then
verify SSH, `/run/current-system`, mounts, and critical services. Restore
host-specific files from the approved backup if required, regenerate from the
canonical inventory, and repeat all preflight checks before deployment. Treat
the procedure as incomplete until those checks pass.
