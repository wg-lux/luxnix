# s-01 fresh installation: log and remaining steps (2026-12-16)

> **Superseded.** This installation hung at first boot (it waited for a resume
> device). s-01 was reinstalled the same evening; see the
> [reinstallation log](s-01-ssh-deployment-log.md). The remaining steps below are
> kept as history and are not the current plan.

> Dated operator log for one fresh installation of s-01 onto its own system disk.
> The general procedure is the [fresh installation quickstart](https://github.com/wg-lux/luxnix/blob/main/docs/boot-storage-quickstart.md#fresh-installation)
> and [Getting Started](https://github.com/wg-lux/luxnix/blob/main/docs/getting-started.md#continue-a-fresh-installation). Where they differ, follow them.

## Scope

- **Target:** s-01. It is also the machine that prepared the installer, running a minimal NixOS
  with hostname `nixos`. Its only disk is wiped by this installation.
- **Release:** branch `feature/hetzner-h01-migration`, revision `1a107f80`, clean and pushed.
- **Installer bundle:** `/nix/store/g5ai937irxl9rpm0hb2xwac3dzllhmlw-luxnix-install`
  (3,844 store paths).
- **Media:**
  - *Cache media*: unencrypted ext4 USB stick holding the Nix cache and the public signing key.
  - *Custody media*: LUKS-encrypted USB stick holding `s-01-installation/custody/credentials`
    and `s-01-installation/state`.
- No controller vault exists yet (`~/.lxv` is empty and there is no `~/.lxv.key`).

## Completed steps

1. **Rendered s-01** with Autoconf through `devenv shell luxnix install`.
2. **Declared the system disk.** The guide only offers blank disks, and this disk was in use
   because the machine was running from it. `systems/x86_64-linux/s-01/disks.nix` was therefore
   written from the [manual template](https://github.com/wg-lux/luxnix/blob/main/docs/hardware-setup.md#fresh-installation-without-devenv),
   pointing at the Lexar NM6A1 512 GB whole-disk `/dev/disk/by-id/` link. The old disko file
   `_disks.nix` was removed.
3. **Skipped administrator credentials on the controller.** The vault was not bootstrapped,
   because this machine is wiped and would take the vault and its master key with it. The first
   admin password is set in the live installer instead.
4. **Committed and pushed the release** (`1a107f80`). Evaluated the host, measured the hardware
   and built the installer bundle.
5. **Copied the installer to the cache media.** `nix copy` could not create `luxnix-cache/`,
   because the ext4 media root is owned by root. Fixed by creating only that folder owned by
   `admin`. A later attempt used separate cache media, where the guide created `luxnix-cache/`.
6. **Signed the cache.** The bundle was built locally and had no signatures, so the live
   installer's `nix copy` would reject it. Signature checks were kept on:
   - A one-off key `s-01-installer-2026-12-16` was created at `~/.local/share/luxnix-s01-signing/`
     (mode 600, outside the repository). It is lost when the disk is wiped, which is intended.
   - A signed copy was written with
     `nix copy --to "file://<cache-media>/luxnix-cache-signed?secret-key=<secret.key>" <bundle>`.
   - The public key was saved as `<cache-media>/s-01-installer.pub`.
   - Verified: the closure of `luxnix-cache-signed` matches `nix-store -qR <bundle>` exactly, and
     `nix store verify -r --trusted-public-keys <public key>` passed for every path.
7. **Listed the required credentials** with `<bundle>/bin/luxnix-install --list-credentials`.
   Only the administrator hash is required, at two paths:
   - `/etc/secrets/vault/SCRT_local_password_admin_password_hash`
   - `/var/lib/luxnix-account/admin-password.hash`

   Both are left absent, so the installer asks for the first password during `--apply` and writes
   both hashes to the custody media. No other credential has to be created in advance; the VPN
   client was deferred (`aglnet.client.enable = lib.mkForce false`).
8. **Prepared the custody media** (run by the operator):

   ```bash
   C=<custody-media>/s-01-installation
   sudo chown -R root:root "$C/custody"
   sudo chmod 700 "$C/custody" "$C/custody/credentials"
   sudo install -d -o root -g root -m 0700 "$C/state"
   ```

## Remaining steps

### 1. Before rebooting

- Wait until `sync` on the cache media finishes, then unmount both USB sticks cleanly.
- Have a password manager entry ready for two separate secrets: the **admin password** and the
  **disk passphrase**. Store neither on either USB stick.
- Nothing else on this disk needs to be kept: the release is pushed and the vault is empty.

### 2. Live installer: import the bundle

Boot a NixOS live ISO in **UEFI** mode. In a root shell (`sudo -i`), identify both sticks with
`lsblk -f`, then:

```bash
# The bundle unpacks to 19.1 GiB; the live store is a RAM tmpfs (30 GB RAM on s-01).
df -h /nix/.rw-store
mount -o remount,size=24G /nix/.rw-store

mkdir -p /media/cache /media/custody
mount /dev/disk/by-uuid/5abee6c4-efca-4075-b223-1de022ec8c9e/media/cache
cryptsetup open /dev/disk/by-uuid/<custody-luks-uuid> custody
mount /dev/mapper/custody /media/custody

B=/nix/store/g5ai937irxl9rpm0hb2xwac3dzllhmlw-luxnix-install
nix copy --from file:///media/cache/luxnix-cache-signed \
  --option trusted-public-keys "$(cat /media/cache/s-01-installer.pub)" "$B"
diff <(nix-store -qR "$B" | LC_ALL=C sort) \
     <(nix path-info -r --store file:///media/cache/luxnix-cache-signed "$B" | LC_ALL=C sort) \
  && echo closure matches
```

Stop on any signature or trust error. Never use `--no-check-sigs`.

### 3. Live installer: preview, then install

```bash
S=/media/custody/s-01-installation
"$B/bin/luxnix-install" --state "$S/state/install-state" --credentials "$S/custody/credentials"
"$B/bin/luxnix-install" --state "$S/state/install-state" --credentials "$S/custody/credentials" --apply
```

During `--apply`:

1. Enter the new admin password twice (at least 12 bytes, unique). The installer writes the same
   salted hash to both admin paths under `custody/credentials` with mode 0600, and stores no
   plaintext.
2. Check the hostname `s-01` and the disk serial against the drive label before typing the
   erasure approval.
3. Set the disk passphrase when Disko asks.
4. After formatting, the installer copies the hashes to the encrypted target, installs the system
   and checks every credential against the custody media.

If anything fails, keep the state directory and follow
[Continue an interrupted fresh installation](https://github.com/wg-lux/luxnix/blob/main/docs/boot-storage-quickstart.md#continue-an-interrupted-fresh-installation)
(`--resume`, then `--resume --apply`). Never delete hashes or the journal to force a new attempt.

### 4. First boot

- Unlock the disk, log in as `admin` and test `sudo`.
- Complete the [cold boot checks](https://github.com/wg-lux/luxnix/blob/main/docs/getting-started.md#first-boot-and-registration) and register
  the SSH host key from the console ([SSH host identity](https://github.com/wg-lux/luxnix/blob/main/docs/ssh-host-identity.md#register-a-new-machine)).

### 5. Controller custody (before any managed secret sync)

- Choose a controller that lasts and bootstrap its vault there
  ([vault setup](https://github.com/wg-lux/luxnix/blob/main/docs/vault-setup.md#set-up-the-controller-vault)). Back up `~/.lxv.key` separately.
- Import the same admin password into the controller vault and validate it
  ([admin passwords](https://github.com/wg-lux/luxnix/blob/main/docs/admin-passwords.md#controller-workflow)). The controller cannot recover the
  password from the installer hash.
- Keep the custody media as the record of the installed hashes.
- Activate later changes only with `devenv shell safe-switch s-01`.
