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

## Remaining steps

1. Install gc-06's public key on the live installer with `ssh-copy-id` (operator, root password).
2. Read the hardware record over SSH and write a new private profile `~/s-01.yml` on gc-06.
   The first profile was lost with the old disk.
3. Check the profile, then build the bundle from `64cea8c3`.
4. Enlarge the live store and copy the bundle with `nix copy --to ssh-ng://`, then compare closures.
5. Move the custody stick to s-01, unlock it, and use a new state directory.
6. Run the preview, then `--apply`, in `ssh -t`. Erasure approval and disk passphrase are typed
   by the operator.
7. First boot at the console, then register the permanent SSH host key.
