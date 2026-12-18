# RAM migration environment

[Start a migration](#two-machines-the-standard-setup) ·
[Already scheduled](#update-a-scheduled-boot) ·
[One-shot boot recovery](#one-shot-boot-recovery) ·
[Already in RAM](#already-at-the-ram-terminal) ·
[Black screen](#if-the-screen-stays-black)

## One-shot boot recovery

### Update a scheduled boot

**“Already has a boot entry scheduled” on gc-06** can mean an earlier run
armed a different RAM image. Keep the same recovery drive connected.
From the installed target’s clean checkout, run as your usual user.

```sh
devenv shell luxnix migrate --launch-ram
```

Check the plan and type `ARM UNVERIFIED gc-06` when prompted.

- **Same image** reuses the scheduled boot.
- **Older LuxNix console image** shows both entry IDs. Type `UPDATE gc-06`
  only if you intend to replace the next boot. Enter leaves it unchanged.
- **Different host, disks, recovery drive or boot trust** stops the update.
  Leave the entry intact and check it below.

`REBOOT gc-06` is separate. Other hosts use their displayed name.
The normal boot default stays unchanged. See [plan updates](boot-storage-migration.md#replacing-a-saved-plan).

### Permission denied on LoaderEntryOneShot

If you saw `Armed` or `Restart failed`, the next restart may already boot RAM.
Keep the recovery drive connected. On the **installed target**, stay on the
reviewed commit and run as your usual user.

```sh
sudo bootctl status
devenv shell luxnix status
```

Compare **OneShot Entry** with the full filename after `Armed`, including
`.conf`. Check `host`, `plan_id` and recovery evidence against the approved plan.
The normal default does not tell you what will boot next.

| Result | Next step |
| --- | --- |
| Entry and plan match | At the physical console, use `sudo /run/current-system/sw/bin/systemctl reboot` when ready. Approve the displayed `BOOT UNVERIFIED` phrase, then run [`luxnix-migration next`](#already-at-the-ram-terminal). |
| Entry differs or checks failed | Do not reboot. For an older LuxNix entry, [review the update](#update-a-scheduled-boot). Leave unrelated entries intact. |
| Firmware confirms no pending boot and recovery review is complete | Resume with `devenv shell luxnix migrate --launch-ram`. This skips a second application copy. |
| Staging failed before `Armed` | Check firmware first. To verify the original image, digest and payload, use the printed `devenv shell migration-boot stage` command **without `--apply`**. Older guides include that flag. |

**If `bootctl` cannot show the entry**, read the same EFI variable the guide
checks after staging and just before reboot. Only the read needs sudo.

```sh
sudo -- cat /sys/firmware/efi/efivars/LoaderEntryOneShot-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f |
  python3 -c 'import sys; print(sys.stdin.buffer.read()[4:].decode("utf-16-le").rstrip("\0"))'
```

An error or blank output leaves the entry unverified. Keep EFI permissions
intact. If `sudo devenv` fails with Git ownership errors, run Devenv as the checkout owner.

### Preview or retry RAM staging

After recovery review, preview the guide’s local-console path using the saved
settings. gc-06 requires a staged boot. With Secure Boot, use [signed staging](#3-build).

```sh
devenv shell migration-boot prepare --allow-unverified-boot
```

If no settings exist and you need console access only, add
`--controller-cidr 127.0.0.1/32` to both commands. This disables remote access.

Only after verifying the target, revision and settings, with no pending boot,
run `devenv shell migration-boot prepare --allow-unverified-boot --apply`.
This builds again and arms one boot immediately, without the guide’s
`ARM UNVERIFIED` prompt. Check the entry and plan above before restarting.

## Already at the RAM terminal

Keep the recovery drive attached and plug in mains power. In the root shell
that opens after `BOOT UNVERIFIED`, run:

```sh
luxnix-migration next
```

This opens the saved plan and tells you what is due next. It can mount the
recovery drive at `/recovery` to read the plan. It does not convert or install
anything. Check that the host and plan on screen match the machine you intend
to migrate. If the command stops, write down the reason before proceeding.

Current images verify the mounted recovery filesystem, its backing disks and
the host's plan before running the saved source. A missing operation lock is
recreated under the parent directory lock only if the plan and progress agree.
If that fails, check the original drive and the complete host state. Keep
existing locks and evidence intact.

| What the guide reports | What to do |
| --- | --- |
| **Recovery review is pending** | Return to the installed system and run `devenv shell luxnix migrate` from the reviewed checkout; it verifies the credential backup and records the recovery stage. Then [re-arm the one-shot entry](#two-machines-the-standard-setup) and boot it again. Keep the existing plan. |
| **Next step: provision**, with no interruption reported | Run `luxnix-migration run --apply`, check the target disk serials and give typed approval. Enter the LUKS passphrase at the prompt privately. |
| Conversion already started, or **Login and unlock files are ready** | Stay in the temporary system and run `luxnix-migration run --apply` again. It resumes encryption or checks the existing filesystems and continues. For an interrupted installation, use the [install-only retry](boot-storage-migration.md#interrupted-setup). |

### Run the machine checks over SSH

On the installed system, open an interactive SSH terminal and run this from
the checkout named by the saved plan:

```sh
devenv shell luxnix migrate --preflight-only
```

This verifies the selected disks and writes a credential preflight receipt
when the custody copies and the administrator password pass. It records no
review. Run `devenv shell luxnix migrate` to record the recovery stage. Hosts
with `recovery_usb_boots: both` also confirm their firmware USB boot checks.

Default custody is per host, under `/recovery/luxnix-state/luxnix-custody-HOST.luks`.
The prompt names the file you are opening. Its passphrase is separate from
the administrator password and the LUKS passphrase you choose for root during
conversion. To use custody from an older shared image, open it explicitly and
pass its mounted private directory using `--custody`.

After recovery review, [schedule the RAM boot](#two-machines-the-standard-setup).
Run `luxnix-migration run --apply` only in the [RAM terminal](#already-at-the-ram-terminal).

If the guide asks for firmware USB boot checks, type `VERIFIED` after completing
them or press Enter to pause. The separate `ENCRYPT IN PLACE` prompt is the
approval to begin conversion. Stay in RAM after conversion starts until the
installer confirms the new boot default. Then do the first cold boot at the
physical console and verify unlock, login, sudo and application data before
recording acceptance from the installed system.

If the admission service fails before opening a shell, capture the line
beginning with `Migration boot refused:` from the screen. If it says
`Local console approval declined`, the prompt expects the host and the full
**12-character revision prefix** shown on that screen. If you have a RAM shell,
`journalctl -b -u luxnix-migration-admission.service --no-pager` shows messages
from this boot. The boot approval alone starts no conversion.

## Two machines: the standard setup

The standard migration uses two machines on the same wired management network:

| Machine | What it is | What stays there |
| --- | --- | --- |
| **Controller** | Your administrator workstation with the LuxNix checkout, for example gc-02 | Your SSH keys, the pinned RAM `known_hosts` file, encrypted custody (`~/.lxv`) and the inventory changes |
| **Target** | The host being encrypted | Its disks, the recovery drive at `/recovery` and a clean checkout of the same reviewed commit |

Before you start:

- The host is configured for migration: see
  [selecting a host](boot-storage-migration.md#selecting-a-host-for-migration).
  `luxnix migrate` lists every missing step at once.
- Both machines reach each other over **wired** Ethernet without VPN. The RAM
  environment has no VPN, Wi-Fi or DNS, and it reuses the target's current IPv4
  address statically.
- Your administrator SSH keys are in the inventory; the RAM environment accepts
  only those, only from the controller's address.
- The recovery drive (ext4 or Btrfs) is attached to the target, on mains power.
- Someone can reach the target's screen and keyboard to approve the RAM boot and
  for the first cold boot: the
  installed system asks for the root passphrase on its boot splash, unless
  [remote SSH root unlock](boot-storage-migration.md#remote-ssh-root-unlock) is
  configured. Conversion can continue over SSH after console approval.

Each step names where it runs.

1. **Controller: check the configuration and the connection.**

   ```sh
   devenv tasks run autoconf:check
   devenv shell check-connectivity <host>
   ```

   Commit the reviewed configuration so the target can check out the same commit.

2. **Controller → target: open a session.** Connect over the wired management
   address, not the VPN, so the RAM environment allows the same controller
   address later:

   ```sh
   ssh admin@<target wired address>
   cd ~/luxnix && git fetch && git checkout <reviewed commit>
   git status --short    # must print nothing
   ```

3. **Target preparation and startup.** Pause application writers. In that SSH
   session run

   ```sh
   devenv shell luxnix migrate --backup --launch-ram
   ```

   This saves the plan, verifies credential custody and records recovery review.
   It offers a [local safety copy](boot-storage-migration.md#local-application-copies)
   before building the image. `devenv shell luxnix wizard encrypt` detects this
   stage, asks whether to make the copy and offers the same RAM boot.
   Omit `--backup` when repeating only the launch.
   Check the controller CIDR. Specify `--controller-cidr <wired-ip>/32` when
   necessary. A first local console run without saved settings restricts the
   controller address to loopback. Network discovery still needs a default route.
   Firmware Secure Boot requires the signed workflow below.

4. **Schedule one boot.** Type `ARM UNVERIFIED <host>` after checking the target.
   The guide verifies firmware readback and asks for `REBOOT <host>`. Press
   Enter to leave the machine running with the next boot scheduled.
   For a failed or deferred restart, follow [one-shot boot recovery](#one-shot-boot-recovery).

   If you deferred the restart, reboot when ready. At its screen, enter the displayed
   `BOOT UNVERIFIED <host> <revision-prefix>` phrase. This opens a root terminal;
   encryption still requires step 6. Keep the recovery drive connected.
   With Secure Boot enabled, use the [signed build](#3-build) and
   [staging](#4-stage-then-arm) instead.

5. **Controller: connect to the RAM environment**, or continue at its console.
   Before leaving the site, check the wired address, port and allowed controller
   printed during the build. The installed host's VPN is unavailable in RAM.
   If you need remote access, test the connection from the intended controller
   while someone can still verify the fingerprint at the console. A console-only
   image requires physical or trusted remote console access.

   For SSH, collect the public key on port 2222 and compare its SHA256 fingerprint
   with the one shown on the target's screen before trusting it:

   ```sh
   mkdir -p ~/migration-<host>
   ssh-keyscan -t ed25519 -p 2222 <target wired address> > ~/migration-<host>/known_hosts
   ssh-keygen -lf ~/migration-<host>/known_hosts
   # Continue only after the fingerprint matches the physical display.
   ssh -o UserKnownHostsFile=~/migration-<host>/known_hosts \
     -o StrictHostKeyChecking=yes -p 2222 root@<target wired address>
   ```

   The key changes each boot. A mismatch means stop and investigate.

6. **RAM environment (over SSH or at the console): convert.**

   ```sh
   luxnix-migration run --apply
   ```

   It mounts the plan's recovery drive at `/recovery` itself; unlock and mount
   an encrypted recovery drive yourself first. Before it asks for anything, it
   checks the root filesystem read-only (`btrfs check`), which can take a long
   time on a large disk. If that check fails, nothing has been changed and no
   passphrase was needed; the full report is in
   `/run/luxnix-migration/btrfs-check-<partition>.log`. That file is in RAM, so
   read it before rebooting.

   Then type `ENCRYPT IN PLACE` and the passphrases privately. The workflow runs in the
   tmux session `luxnix-migration`; after a dropped connection, reconnect as in
   step 5 and run the same command to return to it. The
   [prepared review](boot-storage-migration.md#prepared-review-in-the-ram-environment)
   runs automatically. Stay connected until installation reports the new
   boot default.

7. **Target: cold boot and unlock.** Power the target off and on, then enter the
   root passphrase on the boot splash (or over remote unlock, if configured).

8. **Controller → target: accept.** Connect to the installed host as in step 2
   and run `devenv shell luxnix migrate` again. It records acceptance when the
   [acceptance criteria](boot-storage-migration.md#order) hold. Keep backups and
   custody.

The firmware path is recommended for gc-05 and gc-09: it resets the hardware
before starting the RAM kernel. UAS recovery discovery and console access have
been exercised in QEMU; physical acceptance on these hosts is still pending.
The [kexec path](#start-without-a-reboot-remote) remains available for separately
validated hardware. Its observed post-switch memory corruption is unresolved.

## One machine at its console (exception)

Use this only when no second machine can reach the target, for example **one
laptop and an external recovery drive**. Use the staged `local-console` entry.
Build the complete planned host closure and RAM bundle while the installed
system still has network access, complete the pre-conversion recovery review, and
follow steps 1–4 below. Reboot, approve the image at the laptop's screen, and use
its root shell. Ethernet and SSH are not required for this console path once the
needed artifacts and independent credentials are local.
The builder still requires network settings; for a console-only image,
`--controller-cidr 127.0.0.1/32` prevents remote SSH access. Choose an existing
interface with `--interface` if route discovery is ambiguous.

Keep the recovery drive attached, mains power connected and the laptop awake.
After entering RAM, mount the recovery filesystem at `/recovery` if it is not
already mounted, then use `luxnix-migration run --apply`. After conversion, the
[prepared review](boot-storage-migration.md#prepared-review-in-the-ram-environment)
runs automatically on that same screen. Stay in RAM until the install reports the new boot default;
then cold-boot, unlock and test login locally. Do not select the old plaintext
generation after root encryption.

## Getting in

There are two ways to start the RAM environment:

| | `migration-boot kexec` (optional) | Staged boot entry |
| --- | --- | --- |
| Use when | Separately validated hardware with no console approval available | Recommended; someone can approve at the target's screen |
| How it starts | From the running host, without a reboot ([remote start](#start-without-a-reboot-remote)) | Reboot; the firmware takes the one-shot entry ([stage it first](#4-stage-then-arm)) |
| The screen shows | Boot messages, then an access screen with the address and SSH fingerprint | Boot messages, then the approval prompt |
| At the machine | The access screen stays up; type `LOCAL TERMINAL` and press Enter for a root shell on the screen, `exit` returns to the access screen | Type `BOOT UNVERIFIED <host> <revision-prefix>`; a root shell opens on the screen |
| Over SSH | Port 2222 with the `known_hosts` file the `--apply` run wrote before switching | Port 2222 after approval, when administrator keys are configured; check the fingerprint shown on the screen |

Either way an operator at the machine can work in a terminal on its screen, also
when the network or SSH fails during a conversion. The RAM environment holds no
account passwords, so the typed phrase only prevents accidental input: anyone at
the machine can open this root shell. Keep the machine attended or in a locked
room while the RAM environment runs. The screen uses the German console layout
of the fleet; both phrases type the same on a US keyboard.

Connect from the controller (an address in `controller_cidr`) with:

```sh
ssh -o UserKnownHostsFile=<known_hosts> -o StrictHostKeyChecking=yes -p 2222 root@<address>
```

For the staged entry, collect the public key and compare its fingerprint with
the screen as in step 5 above; it changes with every boot. Then continue with
[luxnix-migration](#5-boot-and-migrate).

### If the screen stays black

Starting takes a minute or two while the image is copied and unpacked. If the
screen is still black after that:

1. **Switch to the first console:** press `Ctrl`+`Alt`+`F1`; the prompt and
   messages appear there.
2. **Check the image's age:** images built before the console fix sent the
   prompt to the serial port, not the screen. The `gc-09` image built from
   `b716c024` is one of them. Build and stage a new image from the current checkout.
3. **Check the build option:** an image built with `--console ttyS0` uses the
   serial port by design. Build with the default `--console tty1` for a screen.
4. **After a kexec start, use SSH:** the screen is not needed; connect as above.

### If the staged start stops in early boot

The staged entry reads its runtime from the recovery drive before it shows any
prompt. It waits up to 60 seconds for that drive and prints
`Waiting for the recovery drive <uuid> ...`. If it cannot continue, the screen
shows `Migration payload refused:` with the reason, for example that the drive
did not appear or that the staged runtime file is missing, and nothing was
changed.

Images built before 2026-11-13 could not see recovery drives that attach through
UAS (USB SSDs and NVMe enclosures, as on gc-05 and gc-09). They stopped after
the early messages, typically after the `noresume` notice of the hibernate
generator, without ever reaching the prompt. Build and stage a new image.

To leave a black staged boot, power off and on: the migration entry is armed for
one boot only, so the normal system starts again, as long as conversion has not
begun. Once it has begun, every reboot returns to the migration entry by design;
see [the boot default during conversion](boot-storage-map.md#the-boot-default-during-conversion).
Report where the screen went black, before or after the first kernel messages,
so the cause can be found.

## 1. Prepare

- Use a clean, committed checkout with the reviewed revision and locked inputs.
- Make a data backup independently if the host holds data you cannot recreate.
  Keep the journal, evidence, credentials and checkout on local storage outside
  the target disks.
- Mount an independent **ext4 or Btrfs** filesystem at `/recovery`, at its root. The
  migration state needs file permissions, so FAT and exFAT cannot hold it. This is
  the recovery drive only; the host's own `supportedFilesystems` (for example `nfs`)
  lists kernel drivers and is unrelated.
- Have systemd-boot, enough `/boot` space, and physical console or BMC access.
  The target needs Python 3.12+, `objcopy`, `sbverify`, `bootctl`, `findmnt`,
  `lsblk` and `blkid`.

## 2. Settings file

The settings tell the RAM environment how to reach the network and find the
recovery drive. They live with the plan, in
`/recovery/luxnix-state/<host>/migration-settings.yml`, so `build` and `kexec`
need no path:

1. Run `devenv shell luxnix migrate` first, so the plan's state directory exists.
2. Keep the recovery drive mounted at `/recovery` and the wired network connected.
3. Run `build` or `kexec` on the **target host** without `--settings`. On first
   use they discover the values below, save them with the plan (mode 0600) and
   print them; later runs reuse that file.

The controller address comes from your SSH session when it arrives over the
management network. Over a VPN or from the local console, add
`--controller-cidr <controller wired ip>/32`; the RAM environment has no VPN.
To start over, move the saved file aside and run again. `--settings <file>` uses
another file, and a flag such as `--address` overrides one value for one run.

| Key | Where discovery gets it | What to check |
| --- | --- | --- |
| `host` | This machine's hostname | It names the host in `autoconf/config.yml` |
| `hardware_uuid` | `boot_storage.hosts.<host>.hardware_uuid` in `autoconf/config.yml` | It equals `sudo cat /sys/class/dmi/id/product_uuid` |
| `interface` | The interface of the default route (`--interface` to choose) | A wired interface; the RAM environment has no Wi-Fi |
| `address` | That interface's IPv4 address and prefix (`--address`) | A stable address: the RAM environment uses it statically |
| `gateway` | The default route's gateway (`--gateway`), or `null` | Needed only when the controller is on another subnet |
| `controller_cidr` | Only `--controller-cidr` | The address SSH may come from, usually one `/32` |
| `recovery_uuid`, `recovery_fstype` | The filesystem mounted at `/recovery` (`--recovery` for another mount) | ext4 or Btrfs, at the drive's root |
| `recovery_luks_uuid` | The LUKS layer below that filesystem, or `null` | Present when the recovery drive is encrypted |

A settings file must hold exactly these keys, with `host` and `hardware_uuid`
matching the inventory. An empty or older file stops with the keys it lacks or
should not have; move it aside and run again to rediscover.
`migration-boot discover` prints the same values as YAML without saving them.

## 3. Build

The guide stages directly from the verified Nix output. It rechecks the
reviewed inputs on each run. Standalone `migration-boot prepare
--allow-unverified-boot` also exports a fresh bundle and reads the plan’s
settings. Add `--apply` to arm it.
From the local console, pass `--controller-cidr <controller wired ip>/32`, or
`--controller-cidr 127.0.0.1/32` for console-only access. The separate commands
below remain available for signing and explicitly selected bundles.

```sh
devenv shell migration-boot build gc-09 --output ~/migration-gc-09
```

Use a reachable management network; the image has no VPN, DNS or Wi-Fi of the
host. Without administrator SSH keys, a local-console image disables SSH and the
physical root terminal still works. Limits live in `conf/migration-environment.yml`.

For encrypted recovery media, add `--recovery-luks-uuid <uuid>`; its password is
entered at the console during boot. The image holds no private key or password.

Keep `migration.efi`, `migration.squashfs`, `manifest.json` and the reported EFI
SHA256. In local-console mode the digest detects payload corruption; the loader
itself is not authenticated by firmware, so the physical approval prompt is the
trust step. For firmware authentication, build with `--boot-trust secure-boot
--sign` using [fleet signing custody](secure-boot.md); that needs Secure Boot with
the fleet certificate enrolled, and administrator SSH keys.

## 4. Stage, then arm

On the target, as your normal user in the devenv shell:

```sh
migration-boot stage gc-09 --allow-unverified-boot
migration-boot stage gc-09 --allow-unverified-boot --apply
```

The first command verifies; the second publishes the image and arms it for the
next boot only, asking for sudo itself. It finds the bundle in `~/migration-<host>`
(`--bundle <directory>` for another), checks identities and payloads, and leaves
the normal boot default unchanged.

From the controller, after `devenv shell check-connectivity <host>`:

```text
devenv shell stage-migration-boot --limit <host> \
  -e migration_image=<absolute-migration.efi> -e migration_sha256=<digest> \
  -e migration_payload=<absolute-migration.squashfs> \
  -e migration_allow_unverified_boot=true
```

This copies and verifies the artifacts. Review the result, then repeat with
`-e migration_apply=true` to publish and arm. Secure Boot images omit
`migration_allow_unverified_boot`; another recovery mount uses
`-e migration_recovery=<mountpoint>`.

## 5. Boot and migrate

Get in as described in [Getting in](#getting-in): approve at the screen, or
connect over SSH. Then run:

```sh
luxnix-migration run --apply
```

It mounts the plan's recovery drive at `/recovery` when nothing is mounted
there. Images built before 2026-11-13 need `mkdir -p /recovery` and
`mount -o nosuid,nodev /dev/disk/by-uuid/<recovery-uuid> /recovery` first.

After **Login and unlock files are ready**, the
[prepared review](boot-storage-migration.md#prepared-review-in-the-ram-environment)
runs automatically and stops on the first failed check; installation follows only
when it passes.

`luxnix-migration` finds this host's saved plan, checks the plan's source copy in
`/recovery/luxnix-state/sources/<revision>` against its revision and `flake.lock`,
and runs that source. A plan from a newer commit therefore needs no new image.
Afterwards, files created as root are handed back to the plan's operator, so the
installed host continues as that user. The steps follow the
[migration reference](boot-storage-migration.md).

The environment keeps the conversion running safely:

- Conversion starts on mains power; on battery alone it asks to connect power.
- Sleep and hibernation are disabled, and the lid, suspend key and idle are ignored.
- Over SSH it runs in the tmux session `luxnix-migration`. After a dropped
  connection, run the same command to return to it. When the workflow ends, the
  window shows its result and closes after you press Enter.
- One workflow runs at a time.

Just before the first disk write, the boot default moves to the migration entry
this environment started from, so every reboot returns here (still behind console
approval). Installation then clears that override, `loader.conf` selects the new
encrypted generation, and the install verifies it boots the planned system. If
nothing on the disk changed, the previous default returns. Started from another
entry, the environment warns instead; then stay in the session until installation
reports the new default.

Keep recovery material until cold boot, unlock, administrator login and
LX-Annotate data access all pass. A retained generation can unlock a fully converted root if its own initrd
supports LUKS2 on that partition. A plaintext-only generation cannot.
During conversion keep the migration entry selected. After installation use
the verified boot default.

## Attended RAM boot and display acceptance

Test the RAM environment on the selected running host before using it for storage
work. Keep the controller on a different running computer and an operator at the
target's physical screen. A kexec switch stops the current system and disconnects
its SSH sessions; it does not test the installed generation's firmware boot or
root-unlock path.

Before `--apply`, verify the exact host and immutable bundle, the wired interface
and source address, and that the controller's SSH identity is allowed by the
bundle. Copy and pin the newly generated `known_hosts` file while the command
waits for the typed phrase. Verify the existing disk passphrase privately so the
operator can recover the unchanged installed system if RAM networking or display
fails. No migration or encryption command is part of this boot-only test.

After the switch, require both observations:

- The physical screen shows the **LuxNix migration environment** banner with the
  selected host, management address and host-key fingerprint. A working SSH
  connection does not prove that the display is visible.
- The controller reconnects with strict host-key checking and verifies the
  expected `-migration` hostname, `tmpfs` root, admitted RAM environment and
  unchanged target storage. Do not mount target filesystems or run migration.

Record screen visibility separately from network access. If the display stays
black, record the test as failed even if SSH works; inspect DRM/framebuffer and
console logs through that verified SSH connection. If networking fails as well,
the console operator can restart into the unchanged installed system and enter
its disk passphrase. Never reboot both the target and its only jump/controller
host together.

The `migration-kexec` VM check switches from its running system into RAM, asserts
readable screen text through OCR and saves `migration-kexec-visible-console.png`.
This catches a blank emulated screen; actual GPU, monitor and cable behaviour
still requires the physical observation above.

## Prepare and start through luxnix

Run these commands on the controller; no Nix store path needs to be copied or
typed:

```sh
devenv shell luxnix ram push gc-09 --settings /path/to/reviewed-settings.yml
devenv shell luxnix ram gc-09
devenv shell luxnix ram gc-09 --apply
```

The first push saves the reviewed settings privately on the controller. Later
pushes can use `luxnix ram push gc-09` without the settings argument. Settings use
the existing migration-boot schema; they cannot select executable code. The
host's durable checkout must be clean and match the controller's selected Git
HEAD. Uncommitted controller edits are not packaged as a RAM release.

Push sends the small operator helper and settings over host-key-checked SSH,
then builds the RAM bundle on the host using its normal Nix trust rules. It does
not import unsigned controller paths, relax signature checks, modify the host
checkout, change boot entries or start RAM. Successful preparation saves private
receipts binding the host, release revision and artifact hashes.

The start command verifies those receipts and the pushed helper before invoking
the existing `migration-boot kexec` workflow in an interactive SSH terminal.
Without `--apply` it is a preview. With `--apply`, sudo and the `START RAM` phrase
remain mandatory. Enter passwords only in the terminal. While the command waits
at that phrase, copy its freshly generated `known_hosts` file to the controller
and pin it **before** confirming. Every run creates a different identity: do not
start a second copy while the first one waits.

Once the same CLI is available locally on a prepared target, `luxnix ram --apply`
uses that target's saved receipt. No command here authorizes storage migration.

## Start without a reboot (remote)

Run `devenv shell migration-boot ...` as the normal administrator, without a
leading `sudo`. The helper requests sudo for the privileged steps. `sudo devenv`
can fail before the helper starts with a Nix store remount or mount-namespace
error; this is not a failure of kexec itself.

If staging reports a `bootctl` error mentioning `GLIBC_ABI_GNU2_TLS` or a missing
`GLIBC_...` version, the Python development environment supplied incompatible
libraries to the installed tool. The migration launcher clears `LD_LIBRARY_PATH`
after Python starts, including after its sudo re-exec. Update to the corrected
source and retry the staging preview before arming a boot.

For remote work, build and start the RAM environment directly from the running
host, with no reboot, boot entry or console. Over your existing SSH session, from
the devenv shell on the **target host**:

```sh
devenv shell migration-boot kexec
devenv shell migration-boot kexec --apply
```

The first command builds the RAM environment from the reviewed checkout and shows
what it will do; nothing is loaded. The second builds the same, creates the SSH
host key the RAM environment will use, writes it to
`~/migration-<host>-kexec/known_hosts` and waits for `START RAM <host>`. Each run
creates a new key, so copy that file to your controller **while the second command
waits**, then type the phrase. It loads the RAM environment and switches through
`systemctl kexec`: the host shuts down cleanly, and the disks stay as they are.
Your connection ends; after a minute or two, reconnect with the printed command.
The machine's screen shows the address, the allowed controller and the
fingerprint, or says that SSH stayed closed if the key did not arrive.

Before anything runs from it, the RAM environment compares its store image in
memory with the digest in the bundle. If they differ, the screen says so and the
machine restarts into the installed system after 15 seconds; no disk was
changed, so start again. A crash of the RAM kernel also restarts the machine
after 15 seconds instead of hanging; its report is kept in
`/var/lib/systemd/pstore` on the installed system. If starts keep failing this
way on one machine, use the [staged boot entry](#4-stage-then-arm): a firmware
restart resets all hardware, which a switch from the running system does not.

Run both commands in an interactive terminal as your normal user (not `sudo -i`):
they need your private runtime directory and ask for the phrase and for `sudo`.
The image is about 430 MB and fits there on machines with 16 GB.

The running host is the trust step: you start the environment as root from a
verified session, so no console phrase is needed. Remote access stays narrow:

- SSH listens on port 2222 only, for `controller_cidr` only, with the
  administrator keys from the inventory.
- The host key is created on the host before the switch and handed over in the
  initrd; the environment opens SSH only with that exact key, so the fingerprint
  you pinned is the one you reach.
- The management interface keeps its name, matched by its permanent hardware
  address.

It needs the plan's settings, a wired interface with its
permanent address, and free memory for the image. Kernel lockdown, usually from
Secure Boot, blocks unsigned images; such hosts use the staged boot entry instead.
`--bundle <path>` starts a prebuilt bundle. A later reboot returns to the boot
default, which [during conversion](boot-storage-map.md#the-boot-default-during-conversion)
is the staged migration entry.

## Developer checks

Build a disposable console fixture with
`LUXNIX_MIGRATION_LOCAL_CONSOLE=1 uv run python -m tests.test_migration_loader_vm`,
set `LUXNIX_MIGRATION_BUNDLE` to its output and `LUXNIX_QEMU` to QEMU, then run
`uv run pytest -q tests/test_migration_loader_vm.py`. This needs KVM, mtools,
dosfstools, e2fsprogs, binutils, OpenSSL and sbsigntool. The test attaches the
recovery image as a USB drive through UAS, like real recovery media; set
`OVMF_CODE` and `OVMF_VARS` and build the fixture with
`LUXNIX_MIGRATION_CONSOLE=tty1` for the firmware and screen test.

VM tests cover RAM startup, console approval, tamper rejection, the boot default
across power cuts (`boot-default-hold`) and the remote start without reboot with a
pinned host key (`migration-kexec`). Firmware trust, networking,
encrypted recovery media and installation acceptance are confirmed on the host.
