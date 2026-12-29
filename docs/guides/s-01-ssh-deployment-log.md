# s-01 reinstallation over SSH: deployment log (2026-12-16)

> Dated operator log for a second fresh installation of s-01, this time driven over SSH
> from gc-06 instead of from USB cache media. The general procedure is the
> [fresh installation quickstart](https://github.com/wg-lux/luxnix/blob/main/docs/boot-storage-quickstart.md#fresh-installation).
> Where they differ, follow it. The first attempt is logged in
> [s-01 fresh installation](s-01-installation-steps.md).

## Status

| Item | State (2026-12-19) |
| --- | --- |
| Installation | Done from `64cea8c3`; boots with zram swap, 0 failed units |
| SSH | Over the VPN (`172.16.255.11`) and, temporarily, the local network (`192.168.178.0/24`) |
| Permanent host key | `SHA256:bkn5U2…LKM`, confirmed at the console 2026-12-19 and registered in `conf/ssh-host-keys/known_hosts` |
| AGLNet VPN client | Enrolled 2026-12-19: `172.16.255.11`, certificate serial `8FA3A06F363D17D86605BE03E80FE884` ([issue #177](https://github.com/wg-lux/luxnix/issues/177), [PR #199](https://github.com/wg-lux/luxnix/pull/199)) |
| LX-Annotate | Configuration active since 2026-12-19 (`7f4f6efa`); service inactive: no application master key (host-local, step 1a), no `keycloak.env` and no `hub-pki` files (both come from the HashiCorp Vault on gs-02 through hub enrollment, step 7). Data lives on the encrypted root (boot-LUKS layout) |
| CI runner | Container configured and enabled; skipped until a registration token exists (step 9) |
| Managed secrets | Not synced. `managed-secrets-setup` fails at the LX-Annotate master key. See [plan revision 2026-12-21](#plan-revision-2026-12-21-two-vaults) for which vault delivers what |
| Client account | `client-user` created 2026-12-19; the password was chosen by the operator and its hash staged at the console |
| Fleet summary | [Deployment log](https://github.com/wg-lux/luxnix/blob/main/docs/deployment-log.md) |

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

## Action log 2026-12-16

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
| 20:15–20:36 | operator | `ssh -t … luxnix-install --state …/state/install-state-ssh --credentials …/custody/credentials --apply`: admin password verified against the existing hashes, hostname `s-01` and serial `NKS108Q006595P111D` checked before typed erasure approval, new disk passphrase set | Installation reported successful by the operator. Installer output and journal were not copied into this log |
| 20:37 | gc-06 | SSH to `192.168.178.41` | Timed out: s-01 has left the live installer. The bundle, `/root/nix-daemon-signed` and the installer key on s-01 were in RAM and are gone |

## Outcome

- s-01 is installed from revision `64cea8c3` with the fixed boot configuration (no `resume=`,
  zram swap). Cold-boot acceptance is still open (task 1 below).
- Installing over SSH works with the supported installer. Compared with the USB method it needs:
  a verified temporary SSH identity, a one-off signing key for locally built paths (the target
  daemon treats `ssh-ng` clients as untrusted), and enough live RAM for the whole closure.
- The target's hash check found damaged paths in gc-06's own store before anything was
  installed. Cause and fix are tracked separately: Python tools write `__pycache__` into store
  paths when they run on a writable store. Proposed fix: start them with `python3 -B`.
- Journal of this attempt: `s-01-installation/state/install-state-ssh` on the custody stick.
  The first attempt's journal `state/install-state` is kept unchanged.

## Action log 2026-12-17

Times are CET. All steps so far are read-only.

| Time | Where | Action | Result |
| --- | --- | --- | --- |
| 00:05 | gc-06 → s-01 (LAN) | SSH after the console rebuild with `ssh.network.lanSources` (generation `system-2`). Task 1.1 checks over SSH: `/proc/cmdline`, `swapon --show`, `systemctl --failed`, `ip -4 addr` | No `resume=`, one 6.2 GiB `zram0`, 0 failed units, `eno1` 192.168.178.41/24. No `/etc/openvpn` and no `~/dev/luxnix` yet |
| 00:05 | gc-06 | Compared s-01's host key with gc-06's `known_hosts` | `SHA256:bkn5U2SjfJW0vEaxnYnDlodf/3tOJvcaeldbW1WfLKM` in both. **Console confirmation (task 1.2) still open** |
| 00:06 | gc-06 → gs-02 (VPN) | Read controller state | Checkout `~/dev/luxnix` on branch `lx-annotate_ollama` (`bd4f692c`), clean, `.env` present. **No `~/.lxv` and no `~/.lxv.key` on gs-02.** Correction 2026-12-19: the controller vault exists on gc-06 (`~/.lxv`, key from 2025-10-12), with PSKs and deploy folders for all 18 inventory hosts including s-01 |
| 00:08 | gc-06 → h-01 (VPN) | SSH to `172.16.255.1` | Refused: host key changed. gc-06's entry for that address is old s-01's (it held `172.16.255.1` before). Not accepted |
| 00:09 | gc-06 | `ssh-keyscan` of h-01 over the public address `178.104.136.182` and over the VPN | Same key over both paths: `SHA256:HaTXNIWy1SMJMwJom85oEOgjVHaCJ79zk+x+P6URgYk`. h-01 is not in `conf/ssh-host-keys/known_hosts`. **Hetzner console confirmation still open** |
| 00:10 | gc-06, gs-02 | Searched for an EasyRSA PKI (user-readable paths) | None. gs-02's `/var/lib/luxnix-vault-pki` is the Vault TLS PKI, not AGLNet |
| 00:12 | gs-02 | Read the public parts of gs-02's VPN client files | Client `CN=gs-02`, issuer `CN=agl-root`, valid to 2034-12-15. CA `CN=agl-root`, SHA256 `72:D4:25:9B:21:A9:FC:ED:D9:5B:52:E1:26:2E:33:69:46:0A:36:71:DF:F1:CD:55:CD:14:0B:CE:2C:CD:2C:7A`, valid to 2034-12-09. `ta.key` equals `tls.pem`. `openvpn-aglnet` active |
| 00:20 | operator | Where is the AGLNet CA? | On a separate drive (operator). Enrollment follows [AGLNet VPN certificates, step by step](aglnet-vpn-certificates.md) |

Before any change: confirm both host keys at their consoles, decide which revision gs-02's
checkout uses (it is on another branch, possibly someone's work), and create the controller
vault on gs-02 (task 2.3, operator confirmation).

## Action log 2026-12-19: AGLNet enrollment

Times are CET. Steps follow [AGLNet VPN certificates, step by step](aglnet-vpn-certificates.md)
and task 4 below. Before this, #193 gave h-01 its own server certificate, revoked old s-01's
server certificate and changed `ccd/s-01` to `172.16.255.11`.

| Time | Where | Action | Result |
| --- | --- | --- | --- |
| 16:02 | s-01 | Checkout `~/luxnix` switched to `prototype` (`9b4cc7be`); local log notes stashed. Wizard **5 → request** | `/etc/openvpn/key.key` and `s-01.req` created. CSR SHA256 `37047a354af4d523ab29beb6354d8823be0187f4c05546a8c4066485a62d1cdf` |
| 16:10 | gc-06 | Request copied over LAN SSH into the agl-root PKI (`~/aglnet-ca/pki`) | The DER SHA256 of the PKI copy equals the value read on s-01 |
| 16:11 | gc-06 | Wizard **6 → sign** (CA SHA256 `72d4259b…2c7a`) | `CN=s-01`, issuer `CN=agl-root`, serial `8FA3A06F363D17D86605BE03E80FE884`, TLS Web Client Authentication only, valid to 2036-12-16 |
| — | h-01 | **Reserve not run.** h-01 has no checkout, and the wizard refuses its admin-owned `/etc/openvpn`. `ccd/s-01` was set in #193 to the exact bytes `reserve` writes | `ifconfig-push 172.16.255.11 255.255.255.0` |
| 16:12 | h-01 → s-01 | `tls.pem` copied with `scp -3` through gc-06; the temporary copy on h-01 was deleted | s-01 `~/tls.pem` 0600 |
| not recorded | s-01 | `crt.crt` and `ca.pem` from the PKI, staged root-only in `/etc/openvpn/incoming`; wizard **5 → install** | Installed |
| not recorded | s-01 console | `git switch feature/s-01-aglnet-client` (`c848d1c1`), `sudo nixos-rebuild switch --flake .#s-01`, wizard **5 → connect** and **7** | `tun0` 172.16.255.11 |
| after | gc-06 | Ping and SSH to `172.16.255.11`; `ssh-keyscan` first | 0% loss, about 18 ms. Host key `SHA256:bkn5U2…LKM`, same as on the LAN. `openvpn-aglnet` active, 0 failed units, s-01 reaches `172.16.255.1` |
| later | s-01 console, gc-06 | `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` at the console; key added to `conf/ssh-host-keys/known_hosts` (step 2) | Console shows `SHA256:bkn5U2SjfJW0vEaxnYnDlodf/3tOJvcaeldbW1WfLKM`, same as over SSH. The host-key guard activates with the next s-01 build |

## Action log 2026-12-19: switch to prototype

Times are CET.

| Time | Where | Action | Result |
| --- | --- | --- | --- |
| before 19:54 | s-01 console | `git switch prototype && git pull --ff-only` (`7f4f6efa`, clean); `nh os switch .` | Refused before activation by the pre-switch check `clientCredential`: no hash for the new account `client-user` (created by the `endoreg-client` role from #181) |
| before 19:54 | s-01 console | Operator chose the `client-user` password; `mkpasswd -m yescrypt` into `/var/lib/luxnix-account/client-password.hash`, copied to `/etc/secrets/vault/SCRT_client_user_password_hash`, both root 0400 | Hash staged; the password was not recorded here |
| 19:54 | s-01 console | `nh os switch .` | Activated `lj2m5vk6…`; ended with status 4 (failed units) |
| 19:55 | s-01 console | `sudo nixos-rebuild switch --flake .#s-01` | Same system, generation `system-4` (boot default); status 4 again |
| after | gc-06 → s-01 (VPN) | Read-only checks: running system and revision, failed units, service states | Revision `7f4f6efa`. Failed: `managed-secrets-setup`, which refuses to generate `lx_annotate_master_key` on this boot-LUKS host. `lx-annotate` inactive (dependency). `container@ci-runner` skipped: no `/var/lib/luxnix-ci-runner/registration-token`. `/var/lib/luxnix-app-storage` does not exist (expected on boot-LUKS, see below). `/etc/secrets/vault` has no `keycloak.env` and no `hub-pki/`. `openvpn-aglnet` and `sshd` active, `tun0` 172.16.255.11 |
| after | operator, gc-06 | Decided how s-01 gets the missing pieces | Master key: created once by hand at the console ([step 1a](#step-1a-first-lx-annotate-application-master-key-console-prepared-2026-12-19-not-run)); sops is not used. Opened [issue #203](https://github.com/wg-lux/luxnix/issues/203) (create `luxnix-secrets` and `luxnix-app-storage` on s-01; closed the same day: boot-LUKS hosts do not use these containers, the data lives on the encrypted root) and [issue #204](https://github.com/wg-lux/luxnix/issues/204) (documented path for first-time credentials on installed hosts) |
| later | gc-06 | Checked gs-02 for a controller vault, then gc-06 | gs-02 has no `~/.lxv`; it runs the HashiCorp Vault server, which is unrelated. gc-06 holds the controller vault (`~/.lxv`, key from 2025-10-12) covering all 18 inventory hosts including s-01. Step 6.2 is on hold: `vault-bootstrap` on gs-02 would create a second vault |

gc-06's running generation does not have s-01's new `known_hosts` entry yet. The checks over
the VPN pinned the key already verified for the LAN address (`HostKeyAlias=192.168.178.41`,
`SHA256:bkn5U2…LKM`).

## Plan revision 2026-12-21: two vaults

The earlier plan treated "the controller vault" as one thing and put the
LX-Annotate blockers behind moving it to gs-02 (step 6.2, on hold). LuxNix has
two independent secret systems, and they deliver different things:

| System | Where | Delivers to s-01 | Needs |
| --- | --- | --- | --- |
| Ansible Vault (`~/.lxv`, `~/.lxv.key`) | gc-06 only ([vault setup](https://github.com/wg-lux/luxnix/blob/main/docs/vault-setup.md)) | Admin password hash, Ansible PSK, role passwords through `sync-secrets` | SSH to s-01, operator confirmation |
| HashiCorp Vault (`vault.service`) | gs-02, `https://vault.endo-reg.net:8200` over AGLNet ([hub enrollment](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md)) | AppRole credentials and `vault-server-ca.pem` in `/etc/secrets/vault/hub-pki/`, the `NetworkNode` secret, the mTLS client certificate, the shared Keycloak client secret (`keycloak.env`, if `keycloakSecretViaVault` is on), the Würzburg center identity salt, any secret published with `luxnix-vault-publish-secret` ([hub secret delivery](https://github.com/wg-lux/luxnix/blob/main/docs/hub-secret-delivery.md)) | Site in inventory and in gs-02's receiver nodes, gs-02 unsealed, a 30-minute enrollment token from the Vault custodian |
| Neither | s-01 only | LX-Annotate application master key | Created by hand (step 1a), backed up offline ([#204](https://github.com/wg-lux/luxnix/issues/204)); never part of enrollment |

What changes:

1. **LX-Annotate is not blocked by the `~/.lxv` move.** Its missing
   `keycloak.env` and `hub-pki/*` come from hub enrollment, which gs-02 can run
   as controller today: s-01 is in `hub_enrollment_admin_access`, so gs-02's
   restricted admin key (`from="172.16.255.22"`) reaches it, and enrollment
   needs no `~/.lxv`.
2. **"gs-02 as controller" has two parts.** For hub enrollment it already is
   one. For Ansible Vault work (admin password, `sync-secrets`) the controller
   stays gc-06 until the vault move in
   [#207](https://github.com/wg-lux/luxnix/issues/207) is decided. s-01 is in no
   role group that reads an Ansible role password, so this part is not urgent.
3. **gs-02's update ([#213](https://github.com/wg-lux/luxnix/issues/213)) is now
   a prerequisite.** gs-02 must run a configuration that contains s-01 as a
   receiver node before s-01 is enrolled, and its reboot needs the storage
   passphrase and Vault unseal holders present.
4. **s-01 must look like a site to the tooling.** `enroll-reachable-hub-sites`,
   `deliver-hub-enrollment`, `rotate-hub-enrollment` and
   `scripts/vault/site_enrollment_preflight.py` accept only hosts in
   `active_clients`, `gpu_client` and `endoreg_client`, and the site defaults
   (Vault client, mTLS transfer, node provisioning, `allowOffline`) live in
   `group_vars/gpu_client.yml` next to the NVIDIA and NVENC settings. s-01 has
   AMD graphics only. **Resolved 2026-12-29:** the site defaults moved to the
   GPU-independent `lx_annotate_site` group, which the tooling now selects.
5. **The center salt is shared.** `university_hospital_wuerzburg` is in gs-02's
   `vault.server.hubPki.sharedIdentityCenters`, and gc-02, gc-06, gc-09 and
   gc-10 fetch it with `centerIdentitySalt: "true"`. s-01 must fetch the same
   salt from Vault and never generate a local one, or its pseudonyms will not
   link with the other Würzburg sites.
6. **`tls.pem` and `ca.pem` stay in the Ansible Vault** (decision D2 in the
   [deployment process review](https://github.com/wg-lux/luxnix/blob/main/docs/deployment-process-review.md)). HashiCorp
   Vault is only reachable over AGLNet, so it cannot deliver the VPN's own
   bootstrap files.

Answers (2026-12-21):

- **Keycloak client secret:** already in the HashiCorp Vault (Max, via the
  operator). s-01 sets `keycloakSecretViaVault: "true"`. Verify on gs-02 before
  enrollment, without printing it:
  `vault kv metadata get lx-hub-secrets/oidc/endoregdb-api`.
- **zram swap:** acceptable. gs-02 (the Vault server) and the enrolled gc-02
  both run RAM-only zram; the requirement excludes swap on an unencrypted disk.
  s-01 has no disk swap (`fresh-layout.nix`).
- **Vault access:** Max gave the operator a credential for gs-02's Vault. Still
  to confirm with Max: is it an **unseal share** (typed into
  `vault operator unseal`) or a **Vault token**, and if a token, its policy and
  lifetime. Enrollment needs both kinds at different moments: a share only
  when Vault is sealed (after every gs-02 reboot or Vault restart, so for
  #213), and a non-renewable enrollment token of at most 30 minutes, issued
  under a named policy that also allows `auth/token/lookup-self` and
  `auth/token/revoke-self`
  ([issue an enrollment token](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md#issue-a-short-lived-enrollment-token)).
  A root token must not be used for enrollment. Also confirm the share
  threshold and who else holds shares.

## Next steps (updated 2026-12-17, revised 2026-12-21)

Target state for s-01:

- AGLNet VPN client at `172.16.255.11`; SSH only over the VPN again.
- Enrolled in the HashiCorp Vault on gs-02 (hub PKI, Keycloak client secret,
  center salt); hub enrollment and `safe-switch` driven from gs-02.
- Admin password and Ansible secrets from the Ansible Vault (gc-06 until it moves).
- LX-Annotate for the `university_hospital_wuerzburg` center (wheel mode, CPU
  video encoding; s-01 has AMD graphics only).
- Self-hosted CI runner in an isolated container ([CI](https://github.com/wg-lux/luxnix/blob/main/docs/ci.md#self-hosted-runner-on-s-01)).

Steps marked **console** need someone at s-01. Record each step in the
[deployment log](https://github.com/wg-lux/luxnix/blob/main/docs/deployment-log.md).

**Progress 2026-12-19:** steps 3–5 (VPN) are done; see the
[action log](#action-log-2026-12-19-aglnet-enrollment). Only `check-connectivity`
from step 5 is open. s-01 runs the build from PR #199, without LX-Annotate and
the runner, so step 1 is next. The checkout is `~/luxnix`, the configured
`configurationPath`.

### Step 1. Activate the new s-01 configuration (console) — done 2026-12-19; LX-Annotate still blocked, see the action log

The configuration with LX-Annotate and the runner container is on `prototype`
once its pull request is merged. LAN SSH stays enabled.

```bash
cd ~/luxnix
git fetch origin && git switch prototype && git pull --ff-only
git status --short                      # must be empty
nh os switch .
systemctl --failed
systemctl is-active lx-annotate.service
systemctl status container@ci-runner    # "condition failed" is expected: no token yet
```

s-01's checkout follows `feature/s-01-aglnet-client`, which was merged and
deleted (#199); the commands above move it to `prototype`. A stash named
`s-01 log notes` (2026-12-19) holds local edits to this log; review it before
dropping it. If LX-Annotate units fail, read them with
`journalctl --namespace=lx-annotate -u <unit> -b` and stop here.

### Step 1a. First LX-Annotate application master key (console) — prepared 2026-12-19, not run

Decision 2026-12-19 (operator): s-01 gets its first application master key by hand.
s-01 has never run LX-Annotate, so there is no existing key to restore. On boot-LUKS
hosts the configuration refuses to generate one on purpose, so that a disk migration
never replaces a key that encrypts existing data. The sops route
([sops application secrets](https://github.com/wg-lux/luxnix/blob/main/docs/sops-application-secrets.md)) is not used yet. A
documented first-key path is tracked in
[issue #204](https://github.com/wg-lux/luxnix/issues/204).

s-01 uses the boot-LUKS layout: `/etc/secrets/vault` and `/var/lib/lx-annotate` live
directly on the encrypted root (`cryptroot`). The `luxnix-secrets` and `luxnix-app-storage`
containers in the configuration only apply to the legacy container layout and are not
created on this host.

1. Check the preconditions. Stop if any check fails:

   ```bash
   findmnt -n -o SOURCE --target /etc/secrets/vault   # must be /dev/mapper/cryptroot
   sudo test ! -e /etc/secrets/vault/lx_annotate_master_key && echo "no key yet"
   sudo find /var/lib/lx-annotate -mindepth 1 -maxdepth 1 | head   # expect no application data
   systemctl is-active lx-annotate.service       # must not be active
   ```

   If a key already exists, or `/var/lib/lx-annotate` holds data, do not create a key:
   restore the existing one instead.

2. Create the key with the same generator other hosts use automatically. It never
   appears on screen or in shell history:

   ```bash
   sudo sh -c 'umask 077; openssl rand -base64 32 | tr -d "\n" > /etc/secrets/vault/.lx_annotate_master_key.new'
   sudo chown endoreg-service-user:endoreg-service /etc/secrets/vault/.lx_annotate_master_key.new
   sudo chmod 0600 /etc/secrets/vault/.lx_annotate_master_key.new
   sudo mv -n /etc/secrets/vault/.lx_annotate_master_key.new /etc/secrets/vault/lx_annotate_master_key
   sudo test ! -e /etc/secrets/vault/.lx_annotate_master_key.new && echo "key in place"
   ```

   `mv -n` never overwrites an existing key. If the last command prints nothing, a key
   appeared in the meantime: stop and remove only the `.new` file.

3. Check it without printing it:

   ```bash
   sudo stat -c '%U:%G %a %s' /etc/secrets/vault/lx_annotate_master_key   # endoreg-service-user:endoreg-service 600 44
   sudo systemctl restart managed-secrets-setup.service
   systemctl is-active managed-secrets-setup.service                       # active
   ```

4. Back up the key **before any real data is imported**. Losing it later makes the
   encrypted application data unreadable. The documented `credential-backup` needs a
   current boot plan; the path for s-01 is open in issue #204. Until it is backed up,
   do not import patient data.

5. Record the time, the result and the backup location (never the key) in this log and
   in the [deployment log](https://github.com/wg-lux/luxnix/blob/main/docs/deployment-log.md).

### Step 2. Confirm s-01's host key and register it (console, then gc-06) — 2.1 and 2.2 done 2026-12-19 (PR #200)

1. At the console: `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
   It must show `SHA256:bkn5U2SjfJW0vEaxnYnDlodf/3tOJvcaeldbW1WfLKM`, the key
   gc-06 sees over SSH. If not, stop: someone else answers on that address.
2. Add `s-01,s-01.intern,172.16.255.11 ssh-ed25519 <key>` to
   `conf/ssh-host-keys/known_hosts`
   ([SSH host identity](https://github.com/wg-lux/luxnix/blob/main/docs/ssh-host-identity.md#register-a-new-machine)),
   check it with `ssh-keygen -F s-01 -f conf/ssh-host-keys/known_hosts -l`,
   and open a pull request. This also activates the host-key guard on s-01
   (the build currently warns that it is inactive).
3. Clean up on gc-06: `rm ~/.ssh/known_hosts.s-01-installer`,
   `rm -r ~/.local/share/luxnix-s01-ssh-signing`,
   `git worktree remove ~/dev/luxnix-s01-release`; move `~/s-01.yml` (it holds
   the hardware UUID) to the custody stick or delete it.

### Step 3. Create the VPN key and request (s-01) — done 2026-12-19

The private key is made on s-01 and never leaves it. Do this before the CA
owner signs anything:

```bash
cd ~/luxnix && devenv shell luxnix wizard network
# 5  Join this machine to the VPN  →  1  request
```

This writes `/etc/openvpn/key.key` (stays) and `/etc/openvpn/s-01.req`. Send
`s-01.req` and its printed SHA256 to the CA owner. Detailed commands:
[AGLNet VPN certificates, step 2](aglnet-vpn-certificates.md#2-create-the-key-and-request-s-01).

### Step 4. Where to copy the VPN files — done 2026-12-19

You need three files. None of them is the private key.

| File you receive | What it is | Copy to s-01 as | Final location (made by the wizard) |
| --- | --- | --- | --- |
| `s-01.crt` | s-01's certificate, signed by the CA from `s-01.req` | `~/crt.crt` | `/etc/openvpn/crt.crt` |
| `ca.crt` | AGLNet CA certificate (`CN=agl-root`) | `~/ca.pem` | `/etc/openvpn/ca.pem` |
| `tls.pem` | Shared TLS key of the VPN, from h-01 | `~/tls.pem` | `/etc/openvpn/tls.pem` |

Copy them over SSH from gc-06 (LAN address until the VPN works):

```bash
scp s-01.crt admin@192.168.178.41:crt.crt
scp ca.crt   admin@192.168.178.41:ca.pem
scp tls.pem  admin@192.168.178.41:tls.pem
```

Then on s-01, stage them root-only and let the wizard install them:

```bash
sudo install -d -m 0700 -o root -g root /etc/openvpn/incoming
for f in crt.crt ca.pem tls.pem; do sudo install -m 0600 -o root -g root ~/$f /etc/openvpn/incoming/$f; done
rm ~/crt.crt ~/ca.pem ~/tls.pem
cd ~/luxnix && devenv shell luxnix wizard network
# 5  Join this machine to the VPN  →  2  install
```

Compare the printed CA SHA256 with
`72:D4:25:9B:21:A9:FC:ED:D9:5B:52:E1:26:2E:33:69:46:0A:36:71:DF:F1:CD:55:CD:14:0B:CE:2C:CD:2C:7A`.
The wizard refuses a certificate that does not match `key.key`.

If you are handed a **private key** together with the certificate, it was
created somewhere else. Do not install it: ask the CA owner to sign the
request from step 3 instead. `tls.pem` is shared by the whole VPN; delete every
temporary copy after use.

On the VPN server, the address must be reserved before s-01 connects
(h-01, wizard 6 → reserve; [step 4 of the guide](aglnet-vpn-certificates.md#4-reserve-the-address-h-01-vpn-server)).

### Step 5. Enable the VPN client and connect (console) — done 2026-12-19, except 5.3

1. In `ansible/inventory/host_vars/s-01.yml`, remove
   `aglnet.client.enable: "lib.mkForce false"`, regenerate, evaluate and
   build, then merge through a pull request.
2. At the console, from the merged `prototype`: `nh os switch .`, then wizard
   **5 → connect** and **7 → check** (pings `172.16.255.1`).
3. From gc-06: `devenv shell check-connectivity s-01`.

### Step 6. Prepare gs-02 and the inventory for s-01's hub enrollment (revised 2026-12-21)

1. **Update gs-02 first** ([#213](https://github.com/wg-lux/luxnix/issues/213)):
   checkout moved to `~/luxnix` on `prototype`, `safe-switch gs-02 --action boot`,
   attended reboot with the storage passphrase and Vault unseal holders, then
   the [restart checklist](https://github.com/wg-lux/luxnix/blob/main/docs/vault-maintainer-operations.md#after-a-host-or-service-restart).
2. **Make s-01 a site without a GPU** — done 2026-12-29 (decided by the
   operator): the site settings moved from `group_vars/gpu_client.yml` into the
   GPU-independent `lx_annotate_site` group; `gpu_client` keeps only NVIDIA,
   NVENC and the workstation roles. The playbooks, preflight and wizard select
   `lx_annotate_site`. The generated configurations of the gc-* hosts did not
   change.
3. **Inventory for s-01** — in the same pull request, regenerated with Autoconf:
   - s-01 is in `lx_annotate_site`, not in `gpu_client`.
   - `host_luxnix`: `vault.client.auth.deferUntilProvisioned: "true"` until the
     bundle is installed.
   - `host_vars/gs-02.yml`: receiver node `s-01`, center
     `university_hospital_wuerzburg`, secret
     `/etc/secrets/vault/hub-pki/s-01-source-node-secret`.
   - After enrollment, one more change sets `deferUntilProvisioned` to `"false"`
     and enables `luxnix.lxAnnotateLocal.django.centerIdentitySalt: "true"` and
     `luxnix.lxAnnotateLocal.django.keycloakSecretViaVault: "true"` (the secret
     is in Vault, confirmed 2026-12-21). They wait so that `managed-secrets-setup`
     does not fail on s-01 before it can reach Vault.
   - Build both hosts; deploy gs-02 first, then s-01, from the same revision.
4. **Ansible Vault part (gc-06, not blocking).** Import the s-01 admin password
   typed at installation, then `validate-admin-passwords` must exit 0
   ([controller workflow](https://github.com/wg-lux/luxnix/blob/main/docs/admin-passwords.md#controller-workflow)). Do not
   run `vault-bootstrap` on gs-02 until #207 decides how `~/.lxv` moves.

### Step 7. Hub enrollment from gs-02 (revised 2026-12-21)

Run on gs-02 from the clean `prototype` checkout, following
[Enroll a configured site](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md#enroll-a-configured-site):

```bash
devenv shell vault-site-preflight s-01 --controller
devenv shell check-connectivity s-01
devenv shell check-connectivity gs-02
# Vault custodian unseals if needed and hands over a 30-minute enrollment token
devenv shell enroll-reachable-hub-sites --site s-01 --ask-sudo-password
```

Then on s-01:

```bash
sudo systemctl restart managed-secrets-setup.service
sudo luxnix-vault-enrollment-status          # must print ready
systemctl is-active lx-annotate.service
sudo systemctl start lx-annotate-acceptance.service
```

Set `deferUntilProvisioned` back to `"false"`, enable `centerIdentitySalt` and `keycloakSecretViaVault` (step 6.3), and switch again. Complete the
[verification](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md#verify) and
[readiness record](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md#readiness-record).
Do not import patient data until the master key from step 1a is backed up.

`sync-secrets --limit s-01` from the Ansible Vault controller (gc-06 today)
follows when s-01 needs role secrets; it is no longer on the LX-Annotate path.

### Step 8. SSH only over the VPN (gs-02)

Remove `ssh.network.lanSources` from `host_vars/s-01.yml`, merge, then from
gs-02: `devenv shell safe-switch s-01`. From now on s-01 is activated only
this way. Check that `ssh admin@192.168.178.41` is refused and
`ssh admin@172.16.255.11` works.

### Step 9. Register the CI runner

Follow [CI: self-hosted runner](https://github.com/wg-lux/luxnix/blob/main/docs/ci.md#self-hosted-runner-on-s-01).
It needs a one-hour registration token from the repository settings and
internet access, not the VPN, so it can also be done right after step 1.

Context for all tasks: s-01 used to be the AGLNet OpenVPN server (`172.16.255.1`) and the
gateway of the `L1` site network (`192.168.179.1`). That role moved to h-01 in a quick
migration (`5c4207a8`, "Re-implement the h-01 Hetzner server migration"). The new s-01 is a
different machine with a different purpose. It is a VPN **client** at `172.16.255.11`
(enrolled 2026-12-19). Every fact the inventory still
carries from the old s-01 must be checked before it is trusted. gs-02 becomes the controller.

Rules that apply throughout (from `CLAUDE.md` and the linked docs):

- OpenVPN certificates are **not** distributed by the controller vault. The vault lists
  `openvpn_cert` as a client secret type, but refuses to generate it. The only supported path
  is `devenv shell luxnix wizard network`, run on the machine each step names. It never copies
  credentials between hosts; move files yourself over an authenticated, encrypted channel.
- Remote activation only with `devenv shell safe-switch <host>`. Run
  `devenv shell check-connectivity <host>` before any remote change. Activations that can cut
  SSH (starting the VPN client) need console access.
- `vault-bootstrap`, `validate-admin-passwords` and `sync-secrets` change sensitive state and
  need operator confirmation each time.
- **Temporary LAN SSH (added 2026-12-16 evening).** The installed s-01 answered ping on
  `192.168.178.41`, but port 22 was dropped: the shared SSH module opens it only on the VPN
  interface (`tun0`), and `aglnet.client` is still off, so s-01 had no SSH path at all.
  `host_vars/s-01.yml` now sets `ssh.network.lanSources: ["192.168.178.0/24"]`, applied by a
  rebuild at the s-01 console. gc-06's admin key is already authorized on s-01. Revert it in
  step 8 (see `docs/tasks/todo.md`, "Revert s-01 LAN SSH"). Also seen: gs-01
  (`172.16.255.21`) was not reachable over the VPN from gc-06; h-01 and gs-02 were.

### Background: what the quick h-01 migration left behind (read-only first)

1. **Find the AGLNet CA.** Every signing step needs the existing EasyRSA PKI (`ca.crt`,
   `private/ca.key`, `issued/`, `reqs/`), run by its owner. The repository does not record
   where it lives. If it was on old s-01, it is gone with that disk; look for the PKI backup.
   **If the CA key is lost, stop.** Do not create a replacement CA to join the existing VPN
   ([network architecture](https://github.com/wg-lux/luxnix/blob/main/docs/network-architecture.md#enroll-a-vpn-client)). A new CA means
   re-enrolling every client and is a separate, planned change.
2. **Inspect h-01's server identity** (read-only, over the VPN or the Hetzner key from
   `group_vars/hetzner_server.yml`): `sudo openssl x509 -in /etc/openvpn/crt.crt -noout
   -subject -issuer -enddate -ext extendedKeyUsage -fingerprint -sha256`, the CA fingerprint of
   `/etc/openvpn/ca.pem`, `sudo ls /etc/openvpn/ccd`, whether `/etc/openvpn/crl.pem` exists,
   and `systemctl status openvpn-aglnet`. Record whether h-01 runs with a certificate copied
   from old s-01 (subject `CN=s-01`).
3. **Expect a naming conflict for `s-01`.** In the CA, check `<pki>/issued/` for an existing
   `s-01.crt`. If old s-01's certificate is there, especially its server certificate, the wizard
   cannot help: `sign` stops with "Client already issued. Use renew", `renew` needs the old key
   (lost with the disk), and `revoke` accepts only client-only certificates. Resolving it needs
   a manual EasyRSA revocation by the CA owner, after a PKI backup, followed by
   `generate-crl` and `publish` (wizard option 8). Check
   [`scripts/manual-operations.yml`](https://github.com/wg-lux/luxnix/blob/main/scripts/manual-operations.yml)
   first and record the operation there.
4. **If h-01 uses old s-01's server certificate**, plan a dedicated `h-01` server certificate
   with the CA owner, then revoke the old one and publish the CRL. Clients check
   `remote-cert-tls server` and the CA, not the name, so this can follow s-01's enrollment
   without blocking it. Enforcing revocation needs `aglnet.host.checkRevocations: "true"` on h-01
   and a safe-switch with console access.
5. **Stale inventory facts about old s-01** (`group_vars/all/30-nix.yml`, `host_vars/s-01.yml`,
   `hosts.ini`):
   - `s_01.ip_local: 192.168.179.1` and `s_01.network_cluster: L1` describe the old gateway.
     Hosts in `L1` (s-02, s-03) trust that address in their early-boot firewall rules
     (`modules/nixos/luxnix/network-access`) and resolve s-01 to it. Set them to s-01's real
     site and address, or remove both.
   - `s_01.syncthing_id` is old s-01's device. Replace it after the new identity exists, or turn
     Syncthing off for s-01.
   - Review s-01's groups against its new purpose: `base_server`, `tmux_hosts`,
     `high_rmem_wmem`, `hub_enrollment_admin_access`, `managed`, `operator_unlocked_secrets`,
     `active_clients`. Review its roles as well: `desktop`, `wg-lux-mcp`, `postgres`, the cloud
     package bundle, and the SSH key restricted to gs-02.
   - The `hosts.ini` comment "s-01 moves to its own address in a later change" is done (s-01 is
     `172.16.255.11`). Remove it.
   - Not s-01, but from before h-01: `traefikHostIp` points at s-02, and s-02 still carries the
     `nginx`, `cloud` and `keycloak` domains. Check them against `serviceHosts` (nginx and
     keycloak are on h-01).
   - Regenerate with `devenv tasks run autoconf:check` and `autoconf:generate`, then evaluate,
     build and commit.

## Appendix: review findings from PR #167 (checked 2026-12-16)

[PR #167](https://github.com/wg-lux/luxnix/pull/167) (`server-migration` into `feature/installation-and-operations`) has an automated
review from Graphify and Copilot (18 inline comments) and a GitGuardian scan. Its h-01 work is
already on this branch as `5c4207a8`. Each finding was checked against this branch
(`feature/hetzner-h01-migration`).

**Applies to this branch**

| Finding | Status on this branch | Action |
|---|---|---|
| Copilot #12 (Keycloak bind address on s-02), together with #11 (domains stay on s-02) | Keycloak binds to `network.keycloak.vpnIp`, which follows `serviceHosts.keycloak` and is now h-01 (`172.16.255.1`). s-02 still enables `keycloakHost` (and `nginxHost`), so on its next activation Keycloak on s-02 would try to bind an address s-02 does not own. s-02 also still carries the `nginx`, `cloud` and `keycloak` domains, and `traefikHostIp` still points at s-02 | **Before any s-02 deployment from this branch**: decide whether Keycloak and nginx have moved to h-01 for good. Then disable both roles on s-02 and move the domains, or keep s-02 as service host |
| Copilot #2 (Keycloak needs the bootstrap file) | By design on h-01: `keycloak-prepare-admin-env` fails if `adminInitialPasswordFile` is missing, and Keycloak does not start. s-02 does not set the file and is not affected | Keep the file deployed on h-01 after the first bootstrap, or make the service skip once an admin exists. Document it with the h-01 runbook |
| Copilot #1 (Nextcloud 33 skips a major) | `nextcloud_host` selects `pkgs.nextcloud33`. The comment assumes the installation already runs 32 | Before deploying s-03, check the running Nextcloud version (`occ status`). Upgrade one major at a time |

**Only in PR #167, not on this branch**

These files exist only in the PR: `scripts/lx-secrets.py`, `scripts/migration/*.sh`,
`scripts/hetzner-remote-install.sh` and the old `group_vars/all.yml`. Fix the findings before
any of them is ported:

- Security: `lx-secrets.py` import can write outside the secrets stick through crafted
  usernames or `_pub` names (#3). Plaintext password files are briefly readable before `chmod`.
  `keycloak-migrate.sh` pipes the sudo password into a root shell when sudo is passwordless (#4).
  `hetzner-remote-install.sh` runs an unpinned `nixos-anywhere` flake as root.
- Correctness: the Nextcloud migration uses remote-to-remote `rsync` (#6), omits the object
  store (#7) and `config.php` (#5), and checks the public domain before the DNS change (#17).
  The Keycloak migration treats a failed `keycloak-db-setup` as success, leaves the realm export
  in `/tmp` on s-02, and checks the public domain early (#16). `vpn-client-rollout.sh` stops
  `172.16.255.1`, which is h-01 after the cutover (#8). `vpn-certs-copy.sh` nests `ccd` on
  reruns (#18). `lx-secrets.py` writes an unused group file (#13), keys the export by user where
  bootstrap expects hosts (#14), and misdetects Ansible Vault headers (#15). `.envrc` overrides
  `LX_SECRETS_STICK` (#9). New developer SSH keys are overridden by older group variables (#10).
- Policy: the Keycloak and Nextcloud scripts run `nixos-rebuild switch` on remote hosts.
  Current policy allows only `devenv shell safe-switch`.

**GitGuardian: 3 "generic password" alerts (false positives)**

- `e699afec` `scripts/lx-secrets.py`: the flagged value is the name of the password file, not a
  password.
- `823da4ed` `scripts/migration/keycloak-migrate.sh` (two alerts): `read -rsp` prompts that ask
  for the sudo passwords at runtime.

Mark them as false positives in GitGuardian. No credential has to be rotated because of them.

**Earlier review comment by maxhild (2026-12-15):** do not merge directly (73 conflicts; the
target has 748 commits this branch lacks), and port needed parts in small commits. The firewall
hardening is ported as `3b0c3764` on `fix/vpn-only-keycloak-postgres` (not merged yet). This
branch contains the same hardening in `5c4207a8`.
