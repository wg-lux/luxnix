# Boot LUKS migration and recovery

New machines start with the [setup quickstart](boot-storage-quickstart.md). This
reference covers encrypting an existing installation in place and recovering
retained storage. The
[current contract](https://github.com/wg-lux/luxnix/blob/main/boot-storage.yml)
holds the requirements; historical OpenBao/TPM acceptance and retired installer
details are in the [versioned archive](https://github.com/wg-lux/luxnix/blob/39eeabdbc52af4129eafb76bfa9e8d84757ade92/docs/boot-storage-migration.md).
Live hosts are accepted by their own physical evidence.

## Shared encryption contract

Root uses LUKS2 with one operator passphrase and unlocks without a network key
service. Secondary keys live on the encrypted root, outside EFI, the initrd and
the Nix store. Homes, Nix, logs and secrets sit on encrypted storage; MD arrays
assemble below LUKS and every Btrfs member has encrypted backing. Swap is encrypted
or disabled. Protected writers start only on the right storage, and boot services
keep existing storage and keys as they are.

| Role | Mapping |
| --- | --- |
| Root | `cryptroot` |
| Application volume | `luxnix-app-storage` |
| Retained secrets volume | `luxnix-secrets` |
| Encrypted swap | `cryptswap` |
| Other data/members | `luxnix-data-<mount-path>`, optionally `-member-N` |

LUKS, login, wallet and application passwords are independent. Storage changes
keep existing application keys, salts and account hashes; accounts change through
[explicit rotation](admin-passwords.md#explicit-replacement-and-activation-safety).
SDDM shows the account chooser, with auto-login disabled.

### Splash unlock and generation recovery

The initrd unlocks the LUKS2 header on the configured root partition. A host
with legacy encrypted containers can retain `legacy-containers` until it
migrates. The target-host preflight checks that a candidate generation matches
the physical disk before activation. With `plaintextRootBridge`, one
generation can handle both layouts. The initrd checks for LUKS2 first.
On a LUKS2 partition it invokes systemd-cryptsetup, with Plymouth displaying
the passphrase prompt when needed. A failed unlock never falls back to
plaintext. Only a recognized plaintext filesystem of the configured type
can use the bridge, with a console warning. The bridge can therefore stay on through the
conversion. After acceptance, pin `rootIdentity.luksUUID`, which makes evaluation
fail until the bridge is removed. See [boot storage recovery](boot-storage-recovery.md).

In the RAM environment with the target and EFI mounted, `luxnix-migration verify`
checks the planned encrypted root and reports retained EFI generations.
Each entry
is checked against its own stored initrd settings. A matching declaration
cannot prove the passphrase works, that EFI will select this entry or that
the system boots. Keep the migration boot default until installation finishes.

Guarded services fail closed: each one requires its encrypted-storage check, so
a failed check (for example a plaintext or unexpected filesystem in place of the
encrypted mount) keeps the service stopped. The failure is visible in the
journal and in `systemctl --failed`. The final migration check treats a failed
check as blocking and verifies the installed system, encrypted root and actual
mounts.


Plymouth uses the graphical `bgrt` theme (firmware logo, spinner and password
field) and waits for the passphrase without a limit. Without a usable
framebuffer it falls back to its text prompt. Keep console access and a matching generation. After a failure, compare
`/run/current-system`, `/run/booted-system`, the system profile and the bootloader
default separately. Rollback selects software only; disk conversion, keys and
application data stay as they are.

### Explicit password verification

On an encrypted host, run the helpers from the reviewed candidate in a private
terminal (replace `./result` with its path):

```sh
sudo ./result/sw/bin/luxnix-setup-root-encryption --setup-password
sudo ./result/sw/bin/luxnix-verify-boot-storage
```

They diagnose and verify, and record a private host-, UUID- and header-bound
receipt (never the password). `sudo luxnix-setup-boot-password --change` adds a
password after verifying an existing one and backing up the header, keeping all
slots. Cold boot confirms secondary unlock.

## Guided operator workflow

`devenv shell luxnix migrate` preserves and encrypts the existing machine. It reads
`autoconf/config.yml`; `--host`, `--config` and `--device` select reviewed
alternatives. `devenv shell luxnix status` shows progress without changing state.
`devenv shell luxnix storage <action>` and `devenv shell boot-storage-setup` expose
the administrator interface.

### Order

The order is the contract. Nothing irreversible happens before step 5, and each
step requires the previous one.

| # | Where | Step | Done when |
| --- | --- | --- | --- |
| 1 | controller | Deploy every pending change and confirm the host is healthy | The host runs the current commit and `systemctl --failed` is empty. After step 3, normal rebuilds are refused (`root-not-luks`). |
| 2 | controller | Choose the passphrase and keep it off the host; the guide runs the secret preflight | The preflight receipt is all verified (automated) |
| 3 | controller | Inventory `boot-luks` plus disk facts, Autoconf, commit | `autoconf:check` passes and the checkout is clean |
| 4 | target | `devenv shell luxnix migrate --backup --launch-ram` | Recovery verified, local copy checked if requested and attended one-shot boot offered |
| 5 | target console | Boot the RAM environment and type its approval phrase | This proves console access and that the installer sees the drives |
| 6 | RAM | `luxnix-migration run --apply`: convert, automated review, install | Every automated check passes; the boot default is the encrypted generation |
| 7 | target console | Cold boot, unlock, log in, rerun `devenv shell luxnix migrate` | Automated acceptance passes (below) |
| 8 | target | `devenv shell luxnix retire-containers --apply` | Only after acceptance |

To skip the optional application copy in step 4, run
`devenv shell luxnix wizard encrypt --step start-no-backup --launch-ram`
on the target. See [when to skip the copy](boot-storage-quickstart.md#preserve-an-existing-installation).

The operator confirms the disk serials, enters the passphrases and attends steps
5 and 7 at the console. Make and test any data backup independently before
conversion. A host whose admission sets `recovery_usb_boots: both` also requires
the two USB boot checks.

**Acceptance criteria.** On the installed host, `devenv shell luxnix migrate`
records acceptance only when all of these hold:

- `/run/booted-system` and `/run/current-system` are the planned closure;
- `/` is the `cryptroot` mapping and the root guard reports no findings;
- every declared non-tmpfs mount is mounted;
- every `crypttab` volume is unlocked;
- `systemctl --failed` lists nothing.

Failure-injection and recovery drills are fleet tests, not per-host acceptance.

### Selecting a host for migration

A host whose running root is already LUKS2 and that has no migration plan has
nothing to convert: `luxnix migrate` stops and names `luxnix inspect <host>`.

`luxnix migrate` plans a host only when all of the following hold. Otherwise it
stops before planning, changes nothing, and lists every missing step at once, in
the order to do them.

1. **The inventory selects `boot-luks`.** Set
   `storage.operatorUnlocked.layout: '"boot-luks"'` under `host_luxnix` in
   `ansible/inventory/host_vars/<host>.yml`, then run
   `devenv tasks run autoconf:check` and `devenv tasks run autoconf:generate`.
   From then until conversion finishes, normal rebuilds of that host are refused
   with `root-not-luks`, so deploy unrelated changes first.
2. **`boot_storage.hosts.<host>` exists in `autoconf/config.yml`,** with facts read
   on the host itself, never copied from `disks.nix`:

   ```yaml
   boot_storage:
     hosts:
       <host>:
         hardware_uuid: <sudo cat /sys/class/dmi/id/product_uuid>
         root_encryption: luks2
         installation: in-place
         source_retention: in-place
         disks:
           - path: /dev/disk/by-id/<disk>
             serial: <serial>
             size_bytes: <bytes>
   ```

   On the target, `ls -l /dev/disk/by-id/` names the disks and
   `lsblk -bdno SERIAL,SIZE /dev/disk/by-id/<disk>` prints each serial and size.
   List **every** disk the host's `disks.nix` declares, system and data disks
   alike, but no external backup disk.
3. **The evaluated layout is convertible:** a Btrfs root plus, optionally,
   independent Btrfs data partitions. MD arrays, multi-member Btrfs and other
   filesystems stop planning; declare each data disk as one Btrfs partition, or
   keep the host on `legacy-containers`.
4. **The host evaluates without failed assertions.**

For a client without legacy container files, override the inherited migration
metadata in its inventory `host_luxnix` section before generating a plan:

```yaml
host_luxnix:
  storage.operatorUnlocked.layout: '"boot-luks"'
  storage.operatorUnlocked.volumes: "{ }"
  storage.operatorUnlocked.bindMounts: "{ }"
```

The planner reads `volumes` and `bindMounts` to select legacy data to consolidate;
`boot-luks` alone does not clear them. Keep these entries for hosts whose existing
containers hold data. Regenerate with Autoconf after changing inventory. A saved
plan retains its original configuration; this change does not repair an existing
plan or authorize replacing a started migration journal.

Then follow the [two-machine migration](migration-environment.md#two-machines-the-standard-setup).

### Configuration and recovery media

Migration requires `root_encryption: luks2`, `installation: in-place` and
`source_retention: in-place`. `boot_storage.hosts.<host>` supplies the hardware UUID
and each disk's exact `path`, `serial` and `size_bytes`; `paths.nix_output` names
the clean release checkout. State lives in `boot_storage.state_root`, normally
`/recovery/luxnix-state/<host>`.

If you need to prepare a disposable **recovery data drive**, the
[USB preparation step](boot-storage-quickstart.md#prepare-a-disposable-usb-stick)
erases the whole selected stick after confirmation and creates one ext4
partition. Keep [bootable recovery media](boot-storage-recovery.md#build-recovery-media-first)
separate. Formatting a boot stick this way destroys its boot image.

Migration picks an existing removable ext4 or Btrfs filesystem apart
from the system and target disks, checks its space and mounts it at `/recovery`.
Use [`wizard encrypt --device`](boot-storage-quickstart.md#choose-a-recovery-device)
to choose among several. The journal and encrypted credential custody still
require this drive when you select `start-no-backup`.

Planning pins the revision, lockfile, closure and hardware, and copies the plan's
source to `/recovery/luxnix-state/sources/<revision>` for the RAM environment.
State belongs to the planning operator and stays private; root in the RAM
environment uses it and hands new files back. Conversion starts with targets
unmounted, swap off and no conflicting mappings.

### Local application copies

Run `devenv shell luxnix backup plan` to see the priorities and available space
without touching the database. On the installed host, pause imports, workers,
timers and other application writers. Keep PostgreSQL running. For a hub use
the coordinated hub backup service for an independently recoverable snapshot.
The guided copy does not stop writers or guarantee a shared point in time.

1. `devenv shell luxnix migrate --backup --launch-ram` offers a native
   `pg_dumpall` of the local default cluster on `/run/postgresql` as postgres.
   This includes Endoreg databases and roles. Remote databases and additional
   clusters need their own backup. A dump failure stops the launch. Only use
   `--files-only` if you intentionally want to omit PostgreSQL.
2. The guide shows existing roots from `lx_administration/storage/migration-data.yml`
   and includes them in a tar archive with ACLs and extended attributes.
   Review the configured media, intake and ledger locations. Repeat
   `--include /absolute/path` for additional files or directories. Existing hub
   backup history is excluded. Confirm the displayed scope with `BACKUP <host>`.
3. The guide streams directly into private age archives and checks each by
   decrypting and hashing the entire stream. The default destination is
   `~/.luxnix-backup-<host>/<id>/`. Choose an existing operator-writable
   directory with `--backup /absolute/directory`. A 10 GiB reserve protects
   working space. The host-specific age key stays in independent encrypted
   custody. Keep the printed key location and access to that custody.
4. A local copy shares the disk's failure risk. Preserve an independent copy
   and test in an isolated encrypted environment. Decrypt `postgresql.sql.age`
   into a disposable PostgreSQL cluster using `psql`, and `files.tar.age` into
   an empty private restore directory using tar. Check database records against
   the restored media and application keys before conversion. Never restore
   over production. For extra time, omit `--launch-ram` and resume with
   `devenv shell luxnix migrate --launch-ram` after verification.

Use the same operator and add `--directory /absolute/directory` for a custom
destination. Each confirmed capture creates a new ID. Failed captures retain
completed components and any partial file. Listing shows the space and
completion status. For `verify` and `free`, use only the 32 lowercase hexadecimal
characters at the end of the listed directory name. Paths are rejected.
Use the key path printed at capture while custody is open.

```sh
devenv shell luxnix backup list
devenv shell luxnix backup verify <id> --identity <key-path>
devenv shell luxnix backup free <id>
```

After acceptance and independent restore testing, add `--apply` to the last
command and type `FREE <id>` to remove that run. The command refuses unexpected
files and links. It keeps custody, keys, migration state, source files and older
recovery media archives. It never searches for unrelated files to delete.

### Strict admission per host

A host can require more than the fleet contract before its root is converted.
Use this only where the extra time is justified.
Add an `admission` block to `boot_storage.hosts.<host>`; each omitted field keeps
the fleet default, and a host without the block plans exactly as before:

```yaml
boot_storage:
  hosts:
    <host>:
      # hardware_uuid, root_encryption, installation, source_retention, disks
      admission:
        recovery_usb_boots: both      # default: not-required
        staged_boot: required         # default: advisory
        first_cold_boot: console      # default: any
```

| Setting | Effect |
| --- | --- |
| `recovery_usb_boots: both` | Adds `luxnix_recovery_usb_booted` and `minimal_usb_booted` to the recovery assessment: both [recovery USBs](boot-storage-recovery.md#build-recovery-media-first) were booted from the firmware menu on this machine. |
| `staged_boot: required` | Conversion runs only from this host's staged migration entry (`devenv shell migration-boot prepare`), checked through `LoaderEntrySelected` before the typed approval and passphrases. If the boot default then cannot be held on that entry, it stops before any disk write instead of warning. |
| `first_cold_boot: console` | Adds `first_cold_boot_attended` to acceptance and reminds the operator after installation: the first encrypted cold boot is attended at the physical console, not started or unlocked remotely. |

The block becomes part of the plan, so changing an active setting requires a new
plan. The retired `backup` setting can be removed from older configurations.
gc-06 requires a staged migration boot. For `LoaderEntryOneShot` or a failed restart,
see [one-shot boot recovery](migration-environment.md#one-shot-boot-recovery). Its inherited legacy container entries
are cleared because inspection confirmed those images are absent.

#### Operator policy for services on a plaintext root

When a host has `luxnix.storage.operatorUnlocked.plaintextRootBridge` enabled and runs on its initrd's
plaintext root mapping, the managed-secrets setup, Vault client authentication,
hub certificate renewal, LX-Annotate runtime setup and identity-salt services
can access credentials on that filesystem. The verifier logs a warning when
it admits an unencrypted path. The default is off. LX-Annotate still verifies
application-managed media encryption and the master key. This does not encrypt
the key file, service environment or database. The bridge can leave Vault credentials, application
keys and identity salts on disk in plaintext. Keep the disk under physical
control. In-place conversion can leave remnants of earlier plaintext writes
on SSD flash.

The verifier requires the path's sole backing device to be the active
plaintext root mapping. Paths on other filesystems and swap still require
their normal protection. A LUKS2 boot automatically restores strict checking
for these services. Remove `plaintextRootBridge` from the host inventory when
pinning the converted root's LUKS UUID.

To publish a plan without entering the guided recovery and conversion steps, run
`devenv shell boot-storage-setup plan --host gc-06` from the reviewed checkout
with its recovery drive mounted. Follow with
`devenv shell boot-storage-setup status --host gc-06` to check the plan and the
pending steps. A controller can build the plan using a private configuration
with a separate state directory. Keep that plan pending until its complete state
and pinned source are available on the target's independent recovery media.

### Replacing a saved plan

Run `devenv shell luxnix migrate --launch-ram` from the reviewed checkout.
The guide uses one active plan at `/recovery/luxnix-state/<host>`. There is
no need to select a `.superseded-*` directory. Check `devenv shell luxnix status`
to see the active plan ID.

- **Same inputs and revision** reuse the plan and its valid evidence.
- **New revision or configuration** builds an updated plan before switching
  directories atomically. A failed build leaves the current plan usable.
  With unchanged host inputs, the guide carries over `migration-settings.yml`.
  Recovery checks run again for the new plan ID. Previous evidence stays under
  `/recovery/luxnix-state/.plan-history/`.
- **Conversion started** keeps its plan. An interrupted attempt can update
  only if installation is pending and every target still probes as plaintext
  Btrfs. Otherwise follow [interrupted setup](#interrupted-setup).

Inspection and previews never replace a plan. For an older scheduled RAM
image, see [update a scheduled boot](migration-environment.md#update-a-scheduled-boot).

### In-place root encryption

The initrd unlocks `cryptroot` before NixOS opens secondary devices. Disk swap
is unnecessary for root unlock. New plans record whether encrypted swap is
optional. An in-progress plan still uses its saved source and system closure.
Keep its recovery drive attached until the installer verifies the boot default.

The converter handles the plaintext Btrfs root and independent Btrfs data
partitions; MD arrays, multi-member Btrfs and other filesystems are not converted
(see [selecting a host](#selecting-a-host-for-migration)). In the
[RAM migration environment](migration-environment.md), started from the controller
as the [two-machine standard](migration-environment.md#two-machines-the-standard-setup), `luxnix-migration run
--apply` runs the plan's own source, asks for typed `ENCRYPT IN PLACE` approval and
the passphrases, checks for mains power, moves the boot default to the migration
entry, and then:

1. Tests the container credentials and checks that their data fits on root.
2. Shrinks Btrfs by 32 MiB and runs `cryptsetup reencrypt --encrypt`.
3. Verifies the filesystem UUID and Btrfs consistency, then mounts the encrypted root.
4. Copies each container's contents onto the encrypted root, compares them, and
   publishes the result; earlier data at those paths stays as
   `<path>.pre-consolidation`.
5. Provisions `cryptswap` on confirmed inactive plaintext swap under the same
   approval. It stores the key on encrypted root and keeps disk swap inactive
   throughout installation. When both crypttab and swap options specify
   `nofail` and swap is not the resume device, a missing partition or key
   produces a warning. A blank partition stays untouched. An open mapping
   must still match its device and key. Failures during formatting stop the
   workflow for inspection.
6. Records the password check and saves a LUKS header backup in
   `header-after-conversion-*/luks.header` beside the state. Copy it into encrypted
   custody and protect it like the passphrase: with a passphrase valid now it opens
   the disk, even after that passphrase is removed.
7. Prepares access and installs the system, in the same session.
8. Clears the boot default override so `loader.conf` selects the installed
   encrypted generation, and verifies it boots the planned closure. Until that is
   proven, the install stays open and reboots return to the migration environment.

The boot default always matches the disk: the old generation before conversion,
the migration environment during it, and the verified encrypted generation after.
The recovery review authorizes starting; once the disk changes, it stays valid until
installation. The prepared review is taken fresh in the same session. The planned
closure may come from the host's own store, mounted at `/mnt`, where it must be
registered.

Choose a conversion passphrase of letters a-x, digits and spaces, which type the
same on every keyboard layout, and keep it independently. An interruption resumes
from the LUKS2 header with the same journal. Containers stay until acceptance;
afterwards `devenv shell luxnix retire-containers` previews their removal, and
`--apply` deletes them after typed approval, keeping their vault recovery records.

### Prepared review in the RAM environment

The prepared review is automated. After **Login and unlock files are ready**,
`luxnix-migration run --apply` checks the target before installation and stops on
the first failure:

| Check | Pass criterion |
| --- | --- |
| Disk identity and layout | All required mounts, Btrfs members and LUKS2 devices match the plan. Required secondary keys unlock their devices |
| Boot artifacts | The planned closure is registered, its root-storage contract selects `boot-luks` and the guard reports no findings |
| Passphrase | The password receipt matches the current LUKS UUID and header |
| Data | Every declared container is still present and every consolidated target has its consolidation marker |
| Swap | Disk swap is inactive. A closed optional `cryptswap` produces a warning. An open mapping must pass key and device checks |

The result is a private report `prepared-automated-<id>.json` in the state
directory, recorded as an automated assessment. Installation runs the same disk,
closure and guard checks again immediately before writing.

Copy the saved `header-after-conversion-*/luks.header` into encrypted custody;
with a passphrase valid now it opens the disk. If a check fails, fix the cause in
the same RAM session and rerun `luxnix-migration run --apply`. Do not replace a
started plan or edit its source copy to get past a failure.

### Legacy mount overrides

Before installing boot LUKS, retire host-local container mounts that would shadow
the directories now protected by encrypted root. The install preflight rejects
matching `.mount` files under `/etc/systemd/system.control`, together with legacy
`90-luxnix-secret-storage.conf` and `91-luxnix-app-storage.conf` drop-ins. They can
otherwise keep PostgreSQL and LX-Annotate waiting for deleted container devices
after an apparently successful encrypted boot.

Review each reported definition's `What`, `Where` and dependencies. Stop its
affected writers and ensure the old mounts are inactive. Back up only the
matching files on verified encrypted storage, preserve their relative paths,
and retire those originals; keep unrelated units. In the installed system,
`systemctl show <unit> -p FragmentPath -p DropInPaths` identifies loaded overrides.
Reload systemd after the change and start the affected services; confirm the
encrypted-storage checks pass. Never remove the whole `system.control` directory
or disable the storage guards. Legacy-container hosts still need their mounts.

### Recovery and secret preflight

Before conversion, make and test a consistent data backup. Keep LUKS headers,
original application master keys, historical keys and salts, and account
credentials on independent encrypted media. Inventory nested mounts and database
paths, stop writers before dumps or filesystem capture, and prove recovery by
restoring to an isolated encrypted target, querying PostgreSQL and decrypting old
media.

The guide prepares or opens custody, copies only missing credentials and verifies
reopening. For custom custody:

```sh
devenv shell luxnix storage preflight --custody <private-encrypted-directory>
```

On a controller, `luxnix migrate` copies the admin vault into encrypted custody
and encrypts its key separately as `controller/lxv.key.age`. Enter a separate
passphrase for that file and keep the passphrase off both machines and media.
The guide asks for it again, checks the recovered key in memory and opens the
copied vault records. It preserves any existing key archive. For extra
protection, keep a spare key on a separate encrypted drive. The advanced
preflight checks that copy when you supply `--vault-key-custody <key-copy>`.
Run `luxnix migrate` to prepare a guided vault backup.

To recover the archived key, open custody on a trusted machine and decrypt
`controller/lxv.key.age` with `age --decrypt` into a **new private file on
encrypted storage**. Keep the recovered key separate from the copied vault and
use it to open the records. Direct the command's output to that private file
and keep the passphrase and key out of the terminal output and logs.

Preflight derives the required credentials from the evaluated host: admin and
client hashes, application keys and every salt generation, recipient keys,
OpenVPN/SOPS identities and keys of volumes outside the selected disks. It tests
the admin password privately, compares custody copies under
`<custody>/<host>/secrets/<original-path>` (vault copies under
`<custody>/controller/.lxv`) and authenticates controller vault recovery. Unlock
source containers first; recovery uses the original keys.

The receipt is bound to the plan and valid for 24 hours. [Credential
backup](credential-backup.md) adds authenticated archives; Vault/OpenBao server
data follows [Vault Server Rebuild](vault-server-rebuild.md). Keep passwords,
hashes and key bytes out of notes and logs.

### Evidence and advanced interface

`next` names the required checks, and `review --assessor <name> --report
<private-notes>` records the ones performed. `devenv shell boot-storage-migration`
offers `plan`, `status`, `attest`, `prepare-access`, `check` and `install` for
reviewed automation.

Stages are `recovery`, `prepared` and the physical `acceptance`. Evidence holds
exactly `schema_version: 1`, `plan_id`, `stage`, `checks` and private absolute
`artifacts`, bound to the plan by hash. Reviews before installation are valid for
24 hours; missing evidence pauses the work.

From trusted media, `check --stage provision` validates prerequisites. After
conversion, `prepare-access` keeps or restores the admin hash and can create the
dedicated initrd SSH identity; the automated prepared review then records itself; pass
`check --stage install`. The install step verifies hardware, mounts, keys and
access before and after `nixos-install`, under a machine-wide lock. Signed first
installation follows the [signing workflow](secure-boot.md).

### Interrupted setup

Keep the original recovery drive connected. After an interruption, choose the
temporary LuxNix migration system in the boot menu and run
`luxnix-migration run --apply` again. It resumes encryption from the disk's own
progress record. If encryption already finished, it can open and mount the
recorded filesystems with your disk passphrase and continue with installation.

If setup stopped before the LUKS header was created, the retry checks how
much space is already reserved at the end of each partition. It leaves at
least 32 MiB for the header without shrinking an already prepared filesystem
again. Leave secondary key files and the original containers in place.

If a container copy stopped before verification, setup rebuilds the partial
copy only when its copy record is present. If setup reports an untracked
`.consolidating` directory, preserve it for inspection. This can happen after
an interruption with an older installer. Missing destination directories,
damaged completion records and conflicting progress records block recovery
and container retirement. Never create completion records by hand.

If setup stopped while publishing a verified container copy, the retry compares
the staged or published directory with the original container again. A mismatch
stops setup. Keep both copies, any `.pre-consolidation` directory and the
records under `/var/lib/luxnix-in-place` for inspection.

If the command reports that **system installation** was interrupted, first fix
the error it reported. Then run `luxnix-migration run --apply --retry-install`
in that same temporary system. It shows what to inspect, records your review,
and asks you to approve the install-only retry. Keep the saved progress and
backup files on the recovery drive.

If an administrator needs to accept an already fully encrypted layout after
verifying it, the read-only preview is
`luxnix-migration recover --assessor YOUR_NAME`. Repeat it with `--apply`
only after reviewing its output.
Fresh-install journals use the path in the [quickstart](boot-storage-quickstart.md).

### Remote SSH root unlock

A root-encrypted host that reboots without remote unlock stays unreachable until
someone types the passphrase at its console. `sudo luxnix-operator-storage start`
does not change that: it needs a booted system. Only the initrd SSH endpoint
below unlocks root remotely, and it is opt-in per host.

`sudo luxnix-operator-storage start` works in a normal SSH session on either
layout: legacy hosts open their existing containers; boot-LUKS hosts verify the
already unlocked root, open secondary mappings with keys on encrypted root,
mount their filesystems, verify storage and start the configured guarded
consumers. It does not encrypt, decrypt or re-open the mounted root.

Before root unlock, the normal system, its SSH server and its OpenVPN client
have not started. Use the dedicated **initrd SSH endpoint** to enter the root
passphrase, then reconnect to normal SSH after boot. The inventory's
`172.16.255.x` OpenVPN addresses are not an early-boot management network.
Use `ssh -tt admin@<host> 'sudo luxnix-operator-storage start'` after boot;
use `ssh -tt -p 2222 root@<management-address>` while root is locked. The
initrd connection uses its dedicated operator key and pinned host key; it cannot
run sudo or arbitrary shell commands. Entering the passphrase unlocks root and
allows boot to continue without removing encryption.

Every host needs an independently reachable wired management network, verified
NIC drivers, dedicated operator keys, an allowed source address/CIDR and a pinned
initrd host identity. Fleet-wide support does not imply these host-specific inputs
are configured or physically tested. Do not enable an incomplete configuration.


Opt in through the host YAML and regenerate: set
`luxnix.storage.operatorUnlocked.remoteUnlock` with the interface and NIC modules,
a static CIDR address, an optional gateway, management `allowedSources` and
dedicated Ed25519 `authorizedKeys`. Port 2222 offers interactive unlock only; the
console works as well. `prepare-access` creates the host identity once and prints
its public key. Pin it through the installer channel, then connect with
`ssh -tt -p 2222` and strict host-key checking. Test the real management network.

#### Physical acceptance before relying on SSH unlock

The staged test sequence is recorded in [boot-storage.yml](https://github.com/wg-lux/luxnix/blob/main/boot-storage.yml).
Start with gc-02 and gc-09, one at a time, and keep the other operator or jump
host running. Keep hardware observations in the ignored private directory
`cmdb/boot-access-checks/`; never put passwords or local host facts into this guide.

First compare the running, booted and persistent system closures with the default
boot entry and inspect one-shot overrides. Inspect the **installed initrd**, not
just the inventory: a normal SSH server or an installed operator command does
not prove that early-boot SSH exists. Confirm normal SSH from the intended
operator as well; otherwise a successful disk unlock can still leave remote
administration inaccessible.

In a private terminal on each host, run `sudo luxnix-verify-boot-storage`. Resolve
the backing device of the **mounted** `cryptroot`, then test its existing disk
passphrase with `sudo cryptsetup open --type luks2 --test-passphrase <device>`.
This tests a keyslot without opening another mapping or modifying credentials.
Do not use a device copied from another host or a historical runbook. Passwords
stay in the terminal; report only the exit status. A missing or inaccessible
receipt is an incomplete observation, not proof that a passphrase was verified.

Before changing any boot entry, require a reserved management address, the exact
wired interface and its drivers, dedicated operator keys and a pinned initrd
host identity. Prove management LAN reachability separately from the VPN. Normal
SSH and initrd SSH can have different listeners and access rules. If using USB
Ethernet, keep its physical port fixed and verify its adapter and USB-controller
drivers; prefer the built-in wired port when possible.

Only after those checks and a successful build of the exact reviewed candidate
should boot staging and an attended reboot be approved. Keep an operator at the
console with the verified disk passphrase, a working keyboard/display and the
previous compatible entry. Unlock through strictly pinned initrd SSH, then
reconnect normally and verify the actual booted closure, encrypted mounts,
administrator access and guarded services. A VM pass or a passphrase test alone
never establishes physical reboot acceptance.

#### Enabling it on an already encrypted host

`prepare-access` only runs inside a migration. On a host that is already
encrypted, including one converted earlier with console unlock, follow the
steps below. For a laptop (USB adapters, docks, changing networks) use the
detailed [laptop remote unlock guide](remote-unlock-laptop.md).

1. Deploy a generation that contains `luxnix-setup-remote-unlock` (every
   boot-LUKS generation built from this release) and run
   `sudo luxnix-setup-remote-unlock` on the host. It verifies the encrypted root,
   creates `/etc/luxnix/initrd-ssh/ssh_host_ed25519_key` once and prints the
   `known_hosts` line. Rerunning it keeps the identity and prints the line again.
2. Record the management inputs in the inventory. In shared variables give the
   host and every allowed client an `ip_local` and the same `network_cluster`
   under `generic_settings.network.hosts`. In the host YAML name the allowed
   clients in `networkAccess.operatorHosts` (followers also accept
   `networkAccess.leaderHosts`); only those in the same cluster become allowed
   sources. Then set `storage.operatorUnlocked.remoteUnlock` (`enable`,
   `interface`, `kernelModules`, `address`, optional `gateway`,
   `authorizedKeys`). Read the
   interface and driver on the host:
   `basename "$(readlink /sys/class/net/<interface>/device/driver)"`. Reserve the
   static address outside the DHCP pool, or reserve the lease for it.
3. Regenerate, build and install with `boot`. A missing identity stops the
   switch and names the command from step 1.
4. With someone at the console as fallback, reboot, pin the printed line and
   unlock once from each allowed client:
   `ssh -tt -p 2222 root@<address>`. Only then rely on it.

An operator outside the site reaches the endpoint through an allowed host on the
same LAN: `ssh -tt -J admin@<jump host> -p 2222 root@<address>`. The endpoint sees
the jump host's LAN address, so that address must be an allowed source, and the
jump host must itself be running. Hosts that share one power circuit and all
wait for a passphrase cannot unlock each other; keep one always-on entry point
per site, or accept a console visit after a site-wide outage.

A USB network adapter is a weak management interface: its name follows the port
it is plugged into and it needs the USB host-controller and adapter drivers in
the initrd. Prefer the built-in wired port.

The dedicated key sits in the **unencrypted initrd**, so it is used for unlock
only. The current controller-signed Secure Boot policy requires an empty
`boot.initrd.secrets`, which is incompatible with this host-local SSH host-key
method. Hosts using that policy need a compatible signing and initrd identity
provisioning design before enabling remote unlock; keep Secure Boot as configured.
Fresh installation uses console unlock by default.

### USB key unlock (experimental)

Where no wired management network can be guaranteed, a host can unlock root from
a key file on a USB stick. With the enrolled stick inserted at boot, root opens
without input. Without it, or when its key is rejected, boot waits
`timeoutSeconds` (15 by default) and then shows the usual passphrase prompt. The
passphrase stays valid; the stick is one more keyslot.

**The stick is a bearer credential.** Whoever holds the stick and the machine
reads the disk, and the key file is not protected by a password. A stick left
in an unattended machine means theft of that machine exposes its data. Choose
per host whether reachability after a reboot is worth that, keep the stick
elsewhere whenever someone can insert it on request, and never store the disk
passphrase on it.

1. On the running host, insert a stick with an existing ext4 or vfat filesystem
   and run `sudo luxnix-setup-usb-unlock /dev/<partition>` (find it with
   `lsblk -o NAME,TRAN,FSTYPE,SIZE`). It asks for the disk passphrase, backs up
   the LUKS header, writes `luxnix/<host>.luks-key` to the stick, adds it as a
   keyslot and tests both credentials. Nothing is formatted; an existing key
   file is reused unchanged, so the command is safe to repeat.
2. Put the printed values under `host_luxnix` in the host YAML
   (`storage.operatorUnlocked.usbKeyUnlock.enable`, `.filesystemUuid`,
   `.fsType`), regenerate, build and install with `boot`.
3. With someone at the console, test all three cases before relying on it:
   reboot with the stick (no prompt), reboot without it (prompt after the wait,
   passphrase works), and select the previous generation from the boot menu.

One stick can hold key files for several hosts; each host only reads its own
file. To revoke a lost stick, find its slot with
`sudo cryptsetup luksDump <root device>`, remove it with
`sudo cryptsetup luksKillSlot <root device> <slot>` and the passphrase, then run
`sudo luxnix-setup-boot-password` so rebuilds accept the changed header. Any
other key file or token option on root remains refused at evaluation.

### Readiness observations versus admission

`devenv shell storage-readiness --limit <host>` collects observations. Private
request YAML with `storage_readiness_mode: admit`, the expected host and layout and
the exact attached serials also checks probes, boot generations and swap, still
read-only. Full reports are sensitive, gitignored files under
`cmdb/storage-readiness/`. Admission is a readiness signal; restore proof and
erasure approval come from their own steps.

## Snapshot backups from the existing gc-09 and gc-10 installations

After connectivity checks, run `devenv shell storage-migration-snapshot` with the
host, a unique snapshot ID, the root become user and a private sudo password file.
It serializes operations, stops declared writers, freezes inner filesystems, keeps
read-only Btrfs snapshots and restarts only previously active services. Coverage
is defined in `lx_administration/storage/migration-policy.yml`; update it when
hosts, paths or writers change. Snapshots cover the listed subvolumes; whole-disk
images, GPT/EFI and controller vault custody need their own copies.

Retries verify the original identities; each capture window stays separate.
`migration_snapshot_action=status` reads the journal and
`migration_snapshot_action=recover` retries thaw and service recovery. Keep
journals, locks and snapshots until recovery succeeds.

`devenv shell storage-recovery-custody prepare` creates dedicated age identities on
encrypted controller storage and independent custodian media, testing each against
a challenge; `verify` repeats the checks. `devenv shell storage-migration-backup`
takes the backup mountpoint, host, snapshot ID and both identities (see the command
catalog), reads only recorded snapshots, encrypts to both recipients and
authenticates each copy before publishing. Backup media hold ciphertext only.

`.partial` and `.unverified` files are incomplete. Receipts bind source, producer,
snapshot identities and recipients. `--recover-existing` authenticates existing
archives against the current source before adopting them. Keep the identities that
existing archives need. Restore into an empty, isolated, encrypted Btrfs directory
with authenticated `age` decryption, decompression and `btrfs receive`, checking
every pipeline status, then validate the database and old media.

### Full-disk image of the original NVMe

Shut down and boot trusted media. Identify the source by serial, keep its
partitions unmounted, disable swap and automounting, and identify the destination
independently. Stream the whole device, GPT and EFI included, into a new encrypted
archive, check every pipeline status, and verify byte count and hash through a full
decrypt and decompress. Keep failed artifacts for review. Restoring the image
replaces newer writes and needs its own authorization.

## Acceptance, recovery and rollback limits

Acceptance is an offline cold boot with one root unlock, automatic secondary
unlock, local SOPS where used, administrator login, sudo and SSH, and database and
application startup. Query restored data, decrypt old media and test the
independent recovery credentials. On a disposable copy, confirm that missing data
disks or invalid secondary keys stop writes. Check that key identities hold across
activation, reboots and a normal signed update. Record physical evidence separately
from VM results.

A missing mapping or key calls for identity and custody investigation with the
original keys. Application backups need their own application keys. In-place
conversion has the tested backup as its rollback, which returns data to the backup
point. Keep backups and containers until signed-off acceptance.

## Temporary compatibility and removal

`legacy-containers` hosts, including the explicit gc-10 exception, keep their
container UUIDs, bind maps, original keys and recovery tools, and normal rebuilds
leave them as they are. gc-10's migration target encrypts both existing Btrfs
partitions independently, without introducing MD RAID or changing their partition
layout. The system partition uses `cryptroot`; the data partition uses
`luxnix-app-storage`. Existing containers remain readable on their original
filesystems until separate retirement after acceptance. Application and PostgreSQL
subvolumes live on the encrypted data partition, and secondary unlock keys live
only on encrypted root. The external Backup export disk is outside the target
selection and is not converted or formatted.

A recovery console, independent backups, matching disk identities and cold-boot
acceptance are still required. MD arrays and multi-member Btrfs conversions remain
unsupported; they require a separately reviewed workflow. See
[legacy recovery](legacy-storage-recovery.md) for guarded activation and backups.
Applications start only on encrypted storage, and disk swap stays off.

Select compatibility in the host inventory, validate with
`devenv tasks run autoconf:check`, compare, and regenerate with
`devenv tasks run autoconf:generate`. Container `migration.enable` controls copying
only. Remove exceptions and recovery material after supported conversion, physical
acceptance and the retention decision; each host's migration is proven on the host.

<a id="reprovision-and-restore-explicit-destructive-operator-action"></a>
## Retired destructive installation paths

Old erase and restore plans are kept unchanged as evidence. Fresh installation uses its own
reviewed bundle and operation-specific consent, separate from preservation
journals. Preservation supports the layouts above and keeps the data in place.

## Coordinated hub snapshots

The gs-02 coordinator stops declared application and database writers, creates a
fresh PostgreSQL dump in root-controlled `/run`, copies encrypted media, verifies
checksums and atomically publishes the restore point. Its journal restarts only
previously active units; after a failed recovery,
`/run/luxnix-hub-backup/recovery.json` stays for `luxnix-hub-backup recover`.
External or manual writers need their own quiescence. Destinations are separate
real paths on encrypted storage. Restore and cold-boot acceptance follow.

## Repository verification and physical evidence

Run the focused suites in [Testing](testing-nixtests.md), plus:

```sh
nix build .#checks.x86_64-linux.boot-storage-fresh --no-link -L
nix build .#checks.x86_64-linux.boot-storage-in-place --no-link -L
nix build .#checks.x86_64-linux.boot-default-hold --no-link -L
nix build .#checks.x86_64-linux.hub-backup --no-link -L
devenv tasks run nix-quality:check
devenv tasks run docs:check
python scripts/lint_structure.py
```

VMs use disposable media and synthetic credentials. Physical boot, production
Secure Boot custody and clinical restoration are confirmed on the hosts, and
readiness is tracked in the feature tracker.
