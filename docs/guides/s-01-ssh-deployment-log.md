# s-01 reinstallation over SSH: deployment log (2026-12-16)

> Dated operator log for a second fresh installation of s-01, this time driven over SSH
> from gc-06 instead of from USB cache media. The general procedure is the
> [fresh installation quickstart](https://github.com/wg-lux/luxnix/blob/main/docs/boot-storage-quickstart.md#fresh-installation).
> Where they differ, follow it. The first attempt is logged in
> [s-01 fresh installation](s-01-installation-steps.md).

## Scope

- **Target:** s-01, booted from a plain NixOS installer stick, at `192.168.178.41`.
  Its only disk (Lexar NM6A1 512 GB) holds the failed first installation and is wiped again.
- **Controller:** gc-06 at `192.168.178.42`, same Ethernet segment.
- **Release:** branch `feature/hetzner-h01-migration`, revision `64cea8c3`, clean and pushed.
- **Method:** the supported `luxnix-install` bundle. Only the transport changes: the closure is
  sent with `nix copy` over SSH, and the interactive installer runs in `ssh -t`.
  The legacy `packages/install` script (kexec plus `nixos-anywhere`) is not used, because it
  skips the hardware checks, credential staging, install journal and typed erasure approval.
- **Still needs the console:** disk unlock at first boot. `luxnix-install` rejects remote
  unlock profiles.

## Why reinstall

The first installation (revision `1a107f80`) hung at boot with
`A start job is running for /dev/disk/by-label/nixos`. The host still had
`resumeDevice = "/dev/disk/by-label/nixos"`, which put `resume=/dev/disk/by-label/nixos` on the
kernel command line. `fresh-layout.nix` creates neither that label nor any swap, so the initrd
waited for a device that never appears. Revision `64cea8c3` fixes this:

- `fresh-layout.nix` forces `resumeDevice = ""` and enables zram swap (20% of RAM).
- `ansible/inventory/host_vars/s-01.yml` sets `resumeDevice` to `""`, regenerated with Autoconf.
- Verified on gc-06: the s-01 configuration evaluates without `resume=` and builds.

## Action log

Times are CET on 2026-12-16. Who: **operator** (at a console) or **gc-06** (from the controller).

| Time | Who | Action | Result |
|---|---|---|---|
| — | operator | Booted s-01 from a plain NixOS installer stick, Ethernet connected | `192.168.178.41` answers ping from gc-06 |
| — | operator | Committed and pushed all changes | `64cea8c3`, working tree clean, in sync with origin |
| — | operator | Read the installer host key at the s-01 console with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` | `SHA256:d2YwGfSHlIdCssBDWnpjiF243V/zUfdPNwT0gHdkoO0` |
| — | operator | Set a temporary root password on the live installer | Stored nowhere; gone at reboot |
| 19:53 | gc-06 | Scanned the installer key and compared it with the console value | Match. Pinned in `~/.ssh/known_hosts.s-01-installer` only, not in the normal `known_hosts` |
| 19:53 | gc-06 | Key login test as root | Refused (no key installed yet) |
| 19:58 | operator | `ssh-copy-id -o UserKnownHostsFile=~/.ssh/known_hosts.s-01-installer -o StrictHostKeyChecking=yes -i ~/.ssh/id_ed25519.pub root@192.168.178.41` | gc-06 admin key accepted for root on the live installer |
| 19:59 | gc-06 | Read the hardware record over SSH: `/sys/firmware/efi`, `product_uuid`, `lsblk`, `/dev/disk/by-id`, `swapon --show`, mounts | UEFI present. No swap active. Disks: `/dev/nvme0n1` Lexar SSD NM6A1 512GB, serial `NKS108Q006595P111D`, 512110190592 bytes, not mounted, by-id link matches `disks.nix`; `/dev/sda` installer stick (USB). 30 GB RAM, live store 16 GiB |
| 19:59 | gc-06 | Wrote a new private profile `~/s-01.yml` (mode 600, outside the checkout): `installation: disposable`, `source_retention: discard-approved`, one disk as above. The hardware UUID was copied from s-01 into the file without being printed | `luxnix install --check-profile`: valid profile for s-01 (disposable), disk count 1 |
| 20:00 | gc-06 | Created a clean release worktree with `git worktree add --detach ~/dev/luxnix-s01-release 64cea8c3` and pointed the profile's `checkout` at it | Bundle preparation requires a clean checkout before and after the build. The worktree keeps that independent of updates to this log in the main checkout |
| 20:00 | gc-06 | `devenv shell luxnix install --profile ~/s-01.yml` | Finished 20:01. Bundle `/nix/store/3kqzl0a818rxsk96bgb3c076w90x64af-luxnix-install`, 3,847 store paths, 19.1 GiB |
| 20:02 | gc-06 | Inspected the bundle | Plan `fresh-install-plan.json`: host s-01, `disposable`, disk serial `NKS108Q006595P111D`, revision `64cea8c3bef28c0a4ba8dca3ae6100592f234adb`. System `nixos-system-s-01-26.05.20261202.02c2b5b` has no `resume=` kernel parameter |
| 20:00 | gc-06 | `mount -o remount,size=24G /nix/.rw-store` on s-01 (RAM tmpfs only) | Live store 24 GiB, 329 MiB used |
| 20:01 | gc-06 | `nix copy --to ssh-ng://root@192.168.178.41 <bundle>` with `NIX_SSHOPTS` pinned to the installer key | **Failed** 20:05: `cannot add path …-postgresql-and-plugins-16.16 because it lacks a signature by a trusted key`. Over `ssh-ng` the target's `nix-daemon` treats the client as untrusted, so locally built paths need a signature. Paths with upstream signatures were imported; the bundle was incomplete. Signature checks were not disabled |
| 20:06 | operator | Closed the custody stick on gc-06 and plugged it into s-01 | |
| 20:06 | gc-06 | `lsblk` on s-01 | Custody stick is `/dev/sdb1`, `crypto_LUKS`, UUID `dafb8aca-3715-4656-8c39-88d7f8a435b4`, 14.6 GB. Target `/dev/nvme0n1` still holds the first installation (ESP plus LUKS partition) |
| 20:06 | gc-06 | Created a one-off signing key `s-01-ssh-installer-2026-12-16` in `~/.local/share/luxnix-s01-ssh-signing/` (directory 700, secret key 600, outside the repository; the secret key never leaves gc-06). Public key: `s-01-ssh-installer-2026-12-16:sRWe8c8kPCtI6tLEfwpzHjgRh6WNU3bVFMfAwc5JhrU=` | |
| 20:06 | gc-06 | `nix store sign --key-file <secret.key> -r <bundle>`, then `nix store verify -r --sigs-needed 1 --trusted-public-keys <public key> --no-contents <bundle>` | 3,847 signatures added; every path verified against the one-off key |
| 20:06 | gc-06 | On s-01: wrote the public key to `/root/s-01-ssh-installer.pub` and a wrapper `/root/nix-daemon-signed` that runs `nix-daemon` with `extra-trusted-public-keys` set to that key and `require-sigs = true`. The installer's global Nix configuration is unchanged | Both live in the installer's RAM and disappear at reboot |
| 20:06 | gc-06 | `nix copy --to "ssh-ng://root@192.168.178.41?remote-program=/root/nix-daemon-signed" <bundle>` | **Failed** after 2,919 paths: `hash mismatch importing path …-luxnix-root-guard-source`. The target's integrity check rejected it |
| 20:07 | operator | Unlocked and mounted the custody stick on s-01: `cryptsetup open /dev/disk/by-uuid/dafb8aca-… custody`, mounted at `/media/custody` (in `ssh -t`) | |
| 20:07 | gc-06 | Checked the custody mount on s-01 | ext4 UUID `74805f3c-aadc-4c4e-b303-4d186abee744` (same filesystem as on gc-06). `custody/`, `custody/credentials/` and `state/` are `root:root` 700. Admin hashes from the first installation present at both required paths (600 root); they will be verified, not regenerated. Old journal `state/install-state` left untouched; this attempt uses `state/install-state-ssh` |
| 20:10 | gc-06 | `nix store verify` on the mismatched path and then on the full closure (contents) | gc-06's own store was damaged, not the transfer: `luxnix-root-guard-source` (`8yp49q5j…`) and `operator-storage-migration` (`abz4mf3q…`) each contained an extra writable `__pycache__/` with `cpython-313` bytecode, written 2026-12-16 11:09 as root. gc-06's journal has no entries between 2026-12-15 16:51 and its boot at 11:14, so they were written while gc-06 ran another environment with a writable store (likely the migration/live environment running Python from these paths). `/nix/store` is read-only on the running gc-06 |
| 20:11 | gc-06 | `nix build --repair --no-link '<drv>^*'` for both derivations (`aaff8802…-luxnix-root-guard-source.drv`, `ghqs0ap3…-operator-storage-migration.drv`) | Both rebuilt to their recorded hashes; `__pycache__` gone. The repair also replaced `bash-5.3p9` |
| 20:11 | gc-06 | Full closure verification (contents), re-signed the closure with the one-off key, verified again with `--sigs-needed 1` | Three repaired paths had lost their signature and were re-signed; all 3,847 paths verified for contents and signature |
| 20:12 | gc-06 | Resumed `nix copy` through `/root/nix-daemon-signed` | Finished 20:14, exit 0 |
| 20:15 | gc-06 | Compared `nix-store -qR <bundle>` on gc-06 and s-01; ran `nix-store --verify-path` on the whole closure on s-01 | 3,847 paths on both sides, identical. Contents verified on s-01. Live store 21 of 24 GiB used |
| 20:15 | gc-06 | Preview on s-01 (no terminal, changes no disks): `luxnix-install --state /media/custody/s-01-installation/state/install-state-ssh --credentials /media/custody/s-01-installation/custody/credentials` | `Target verified. No changes made; add --apply to install.` Exit 0. The new state directory is not created by the preview |

## Remaining steps

1. Run `--apply` in `ssh -t`. Erasure approval and disk passphrase are typed
   by the operator.
2. First boot at the console, then register the permanent SSH host key.
3. Clean up on gc-06: remove `~/.ssh/known_hosts.s-01-installer` (the live installer key is
   temporary), the one-off signing key `~/.local/share/luxnix-s01-ssh-signing/` and the release
   worktree (`git worktree remove ~/dev/luxnix-s01-release`).
