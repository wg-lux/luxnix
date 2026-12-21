# Deployment process review: lessons from s-01, plan for s-02

> Status: **proposal, 2026-12-20; D1, D2, D5–D8 decided the same day.** Nothing here is implemented yet. It reviews
> the [s-01 reinstallation log](guides/s-01-ssh-deployment-log.md) and the
> [first s-01 attempt](guides/s-01-installation-steps.md), and proposes two
> streamlined installation paths plus a simpler AGLNet enrollment. s-02
> ([issue #183](https://github.com/wg-lux/luxnix/issues/183)) is the first
> machine meant to use them. Decisions still open are listed at the end.

## Summary

Installing s-01 took four days (2026-12-16 to 2026-12-19), two full
installations and at least eight separate console sessions. The supported
installer itself worked: its checks caught a damaged controller store before
anything was written. Most of the time went into four gaps around it:

1. **Stale inventory** from the machine's earlier life hung the first boot.
2. **Moving the installer to the target** needed manual signing, a hand-written
   `nix-daemon` wrapper and 24 GiB of live RAM.
3. **No management path after installation.** SSH listens only on the VPN, the
   VPN was off until enrolment, so every change needed the console.
4. **VPN enrolment** involved three machines, about nine manual file copies, an
   inventory change, a pull request and a console switch.

s-02 has the same starting point as s-01, including the stale `resumeDevice`
setting that hung s-01. The proposal below closes these gaps with two installation options
that share one preparation step, and moves AGLNet enrolment into the
installation.

## What happened on s-01

| Day | Step | Console needed | Problem |
| --- | --- | --- | --- |
| 16 | First install from USB cache media | yes | Cache folder owned by root; locally built paths unsigned; one-off signing key by hand |
| 16 | First boot | yes | Hung waiting for `resume=/dev/disk/by-label/nixos`, a stale inventory fact |
| 16 | Second install over SSH: installer host key, temporary root password, `ssh-copy-id` | yes | All manual |
| 16 | `nix copy` over `ssh-ng` | no | Rejected: unsigned paths. Second one-off key plus a `nix-daemon` wrapper on the target |
| 16 | `nix copy` again | no | Rejected: `__pycache__` written into two store paths on gc-06 earlier |
| 16 | Live store remount to 24 GiB, custody stick unlock in `ssh -t`, `--apply` | yes (custody stick, passphrases) | 19.1 GiB closure must fit into RAM |
| 16 | First boot | yes | Disk unlock (expected) |
| 16 | Rebuild with `ssh.network.lanSources` | yes | Installed system had no SSH path at all |
| 17 | Controller and CA search | no | Vault assumed on gs-02, actually on gc-06; CA location not recorded |
| 19 | VPN request, install, inventory flip, `nixos-rebuild switch`, connect | yes | h-01 had no checkout, so `reserve` was done by hand; client switch refused over SSH |
| 19 | Host key confirmation | yes | New key after installation is unverified until confirmed at the console |
| 19 | Switch to `prototype` | yes | Refused: `client-user` hash missing. Then `managed-secrets-setup` failed: no LX-Annotate master key |

## Findings

Each finding names the evidence in the s-01 log, the root cause and the fix
proposed below.

### F1. Stale inventory from a host's earlier life

- **Evidence:** first install hung on `resume=/dev/disk/by-label/nixos`.
  `s_01.ip_local`, `network_cluster: L1`, `syncthing_id`, groups and roles all
  described the old s-01.
- **Cause:** a reinstalled or repurposed machine keeps its host vars. Nothing
  compares them with the measured hardware or the new purpose.
- **s-02:** `host_vars/s-02.yml` still has
  `resumeDevice: "/dev/disk/by-label/nixos"`, the `nginx_host`,
  `keycloak_host`, `postgres_host_main` and `ssl_cert` roles, the stale ingress
  comment and `ip_local: 192.168.179.2` in the old `L1` network. The evaluated
  configuration on `prototype` (`772e09e5`) has
  `resume=/dev/disk/by-label/nixos` on its kernel command line. Its old
  `disks.nix` uses `encrypted-layout.nix`, which does not reset `resumeDevice`
  the way `fresh-layout.nix` does, and labels the Btrfs root `nixos`. So the
  device exists, but it is the root file system, not swap. Whether that hangs
  or only delays boot was not tested; either way the setting is wrong.
- **Fix:** a *repurpose* check in the preparation step (P0.2, P1).

### F2. Locally built paths need a signature, added by hand twice

- **Evidence:** cache install and SSH install both needed a one-off key; the
  SSH install also needed a wrapper running `nix-daemon` with
  `extra-trusted-public-keys` on the live system.
- **Cause:** the target's daemon accepts only signed paths from an untrusted
  client. The procedure was correct and kept signature checks on, but it lived
  in the operator's head.
- **Fix:** the tool does it (P1).

### F3. The whole closure is copied into live RAM

- **Evidence:** 19.1 GiB bundle, live store remounted to 24 GiB, 21 GiB used.
  s-01 has 30 GB RAM.
- **Cause:** the bundle is imported into the live system's tmpfs store before
  the target disk exists.
- **Impact:** a machine with 16 GB RAM cannot be installed over SSH this way.
- **Fix:** Option 1 reads the closure from the stick (squashfs), not RAM. For
  Option 2, copy the closure into the target's `/mnt` store after formatting
  (P4); until then the tool checks RAM before it starts.

### F4. Damaged store paths on the controller

- **Evidence:** `__pycache__` with `cpython-313` bytecode inside two store
  paths on gc-06, written while it ran a live environment with a writable store.
- **Cause:** Python tools started from a writable store write bytecode next to
  their sources. The installer bundle itself runs `python -m` from the store on
  a live system, so it can cause the same damage.
- **Fix:** `PYTHONDONTWRITEBYTECODE=1` in the bundle and the migration
  environment wrappers, and `nix store verify -r` on the closure before every
  transfer (P0.1, P1).

### F5. Reaching the live installer is manual

- **Evidence:** read the host key at the console, set a temporary root
  password, run `ssh-copy-id`, pin the key in a separate `known_hosts` file.
- **Fix:** a LuxNix network-install image: fleet admin public keys for root,
  SSH only from the controller's address, and the host key fingerprint printed
  on the console. `conf/migration-environment.nix` already does all three for
  the RAM migration environment; reuse that pattern (P2).

### F6. The installed system has no management path

- **Evidence:** port 22 dropped on the LAN after installation; a console
  rebuild added `lanSources: ["192.168.178.0/24"]`.
- **Cause:** SSH opens only on `tun0`, and the VPN client was disabled until
  enrolment. Every later step (switch to `prototype`, VPN, master key) also
  ran at the console with `nh os switch` or `nixos-rebuild`, because
  `safe-switch` only knows the inventory (VPN) address.
- **Fix:** enrol the VPN during installation so the first boot is already on
  AGLNet (P3). If that is not possible, a declared bootstrap window: LAN SSH
  from the controller's `/32` only, set from the profile before installation,
  removed by a checked step after the VPN works, and `safe-switch --address`
  for that window (P2).

### F7. The new host key is unverified after installation

- **Evidence:** console confirmation and a registry pull request after first
  boot; meanwhile SSH pinned the LAN key with `HostKeyAlias`.
- **Fix:** the installer creates the installed system's host key in `/mnt`
  and returns its public key over the already pinned installer session
  (Option 2), or writes it to the journal medium (Option 1). It is registered
  in `conf/ssh-host-keys/known_hosts` before the first boot. Trust follows from
  the installer key that was verified at the console (P3).

### F8. VPN enrolment is the longest manual chain

- **Evidence:** request on s-01, copy to the CA on gc-06, sign, stage the
  certificate on h-01 for `reserve` (not possible: no checkout, done by hand),
  `scp -3` of `tls.pem` from h-01 through gc-06, copy `crt.crt` and `ca.pem`,
  stage as root, wizard install, inventory flip, regenerate, pull request,
  console switch, wizard connect.
- **Causes:**
  - Public material (`ca.pem`, the reservation in `ccd/<host>`) is moved and
    re-verified by hand for every host, although it is public and could be
    declared once.
  - `roles.aglnet.client` fails its unit when the credentials are missing, so
    the inventory has to keep it off (`lib.mkForce false`) until enrolment and
    flip it afterwards.
  - Only the shared `tls.pem` and the per-host key are secret, but they travel
    the same manual path as public files.
- **Fix:** see [AGLNet enrolment](#aglnet-enrolment) below.

### F9. Required credentials surfaced one switch at a time

- **Evidence:** `client-user` hash (pre-switch refusal), LX-Annotate master key,
  `keycloak.env`, `hub-pki`, CI registration token.
- **Cause:** installed from a feature branch; roles added later on
  `prototype` brought new required inputs.
- **Fix:** install only from a `prototype` revision that already has the
  final roles; print `--list-credentials` and the first-boot inputs of every
  enabled service during preparation, and stage them before installation.

### F10. Unclear controller, CA and checkout state

- **Evidence:** vault assumed on gs-02, actually on gc-06; CA location only
  known to the operator; gs-02 on someone's branch; h-01 without a checkout;
  s-01 left on a deleted feature branch.
- **Fix:** the profile names the controller; preparation checks that its vault
  exists and its checkout is clean on `prototype`; the installed checkout is
  set to `prototype`.

### F11. The log was assembled by hand

- **Evidence:** "installer output and journal were not copied", several times
  "not recorded".
- **Fix:** the installer writes a secret-free record (revision, disk serial,
  closure, host key and VPN certificate fingerprints, timestamps) to the
  journal medium; the deployment log entry is filled from it.

### What worked and stays

- Typed erasure approval, disk serial check, independent journal and encrypted
  custody media, `--resume` without reformatting.
- Signature checks were never disabled; the target's integrity check found the
  damaged store.
- The VPN key is created on the client and never leaves it; the CA stays
  offline on its own drive; CSR digests are compared.
- Remote activation only through `safe-switch` once a management path exists.

## Target process

Both options share one preparation step on the controller and end in the
same state: encrypted disk, verified host key in the registry, AGLNet client
connected, managed by `safe-switch`.

```text
                 ┌─ Option 1: installer stick (offline, console) ─┐
luxnix prepare ──┤                                                ├─► first boot on AGLNet
 (controller)    └─ Option 2: LAN SSH install (controller-driven) ┘    safe-switch from controller
```

### Preparation (both options)

One command on the controller, read-only on the target:

```bash
devenv shell luxnix install --profile ~/s-02.yml        # existing entry point, extended
```

It already renders the host, checks the profile and builds the bundle. The
extensions:

1. **Repurpose check** (F1): compare host vars with the measured hardware
   report and refuse a `resumeDevice` that is not a swap device created by the
   disk layout. List roles, groups and service
   hosts that name this host so the operator confirms each.
2. **Release check** (F9, F10): clean `prototype` revision, pushed; create the
   detached release worktree itself instead of asking for one.
3. **Inputs** (F9): list every required credential and first-boot input, and
   which are already staged on the custody medium.
4. **Store check** (F4): `nix store verify -r` on the closure.
5. **Controller and CA** (F10): confirm the controller vault exists here; ask
   whether the AGLNet CA drive is available for enrolment during installation.

### Option 1: installer stick

For sites without a controller on the same network, machines with little RAM,
or when the console is the natural place to work.

- Build: `luxnix install --profile <file> --iso` already builds a host-specific
  bootable image with the bundle inside. The closure is read from the stick,
  so live RAM is no limit (F3).
- At the target: boot the stick, plug in the journal and custody media, run
  `sudo luxnix-install --guide`. Unchanged: typed erasure approval, passphrases.
- New at the end of the installation, written to the journal medium:
  - the installed system's host public key (F7),
  - an AGLNet key created in `/mnt/etc/openvpn/key.key` and its signing
    request (the key never leaves the target),
  - the installation record (F11).
- Back at the controller: read the journal medium, register the host key, sign
  the request with the CA, deliver the certificate (see below). If the CA is
  brought to the site, signing can happen before the first boot.

### Option 2: LAN SSH install

For machines on the same network as the controller, as with s-01.

- Boot a reusable **LuxNix network-install stick** (F5): fleet admin keys for
  root, SSH only from the controller address given at build time, host key
  fingerprint on the console. A plain NixOS stick keeps working with the
  manual identity steps.
- On the controller, one command drives what s-01 did by hand:

  ```bash
  devenv shell luxnix install --profile ~/s-02.yml \
    --target 192.168.178.43 --installer-fingerprint SHA256:...
  ```

  1. Pin the installer key (compared with the console) in a private
     `known_hosts`.
  2. Read the hardware record and compare it with the profile.
  3. Check live RAM; sign the closure with a one-off key that never leaves the
     controller; start the copy through a `nix-daemon` that trusts only that
     key (F2).
  4. Compare closures on both sides; run the preview.
  5. Run `--apply` in `ssh -t`: the operator types the erasure approval and
     passphrases as today. Custody media can be unlocked on the target or, as a
     later option, stay on the controller.
  6. In `/mnt`: create the SSH host key and return its public key (F7); create
     the AGLNet key and request, and, if the CA is available, enrol (below).
  7. Delete the one-off signing key and the private `known_hosts`.
- Later (P4, F3): format first, then copy the closure straight into the target
  store under `/mnt`, so live RAM no longer limits the closure size.

### AGLNet enrolment

Goal: the first boot connects to the VPN, with no inventory flip, no pull
request and no console switch.

| Item | Today | Proposed |
| --- | --- | --- |
| `key.key` | Created on the client by the wizard | Created by the installer in `/mnt/etc/openvpn` on the target; never leaves it |
| Request | Copied by hand to the CA | Returned over the pinned installer session (Option 2) or the journal medium (Option 1) |
| Signing | Wizard on the CA machine | Same wizard code, called by the install tool on the CA machine; CSR digest shown once, CA passphrase typed by the CA owner |
| `crt.crt` | Copied by hand to server and client | Copied into `/mnt/etc/openvpn` by the install tool; optionally committed under `conf/aglnet/issued/` (public) |
| `ca.pem` | Copied and fingerprint-checked per host | Delivered in the controller's install bundle (below). The repository keeps only the pinned `agl-root` SHA256 fingerprint; the installer and the client module refuse any other CA (decision D8) |
| `ccd/<host>` reservation | Wizard `reserve` on h-01, needs a checkout there | Generated on h-01 from the inventory VPN address (`ansible_host` in `hosts.ini`, the same source `reserve` reads); duplicate addresses fail evaluation |
| `tls.pem` (shared secret) | `scp -3` from h-01 through the controller | Imported once into the controller vault (D2), delivered in the install bundle |
| Client unit | Fails without credentials, so kept off in inventory | `ConditionPathExists` on all four files: skipped until enrolled, enabled for every client from the start |

### Install bundle from the controller

The controller is the secret provider for a new machine. For one host it
assembles an **install bundle** from its vault: `ca.pem`, `tls.pem`, the admin
password hash and the host's service inputs (for s-02: Nextcloud, SMTP, object
storage). The installer takes the bundle in one of two ways (decision D7):

| Mode | How | Authentication | For |
| --- | --- | --- | --- |
| **File** | The controller writes the bundle onto the encrypted custody medium; `luxnix-install --credentials` already reads it from there | Custody medium passphrase | Option 1, any site, offline |
| **Pointer** | `luxnix install --target … --secrets-from <controller>`: the machine driving the install fetches the bundle from the controller over pinned SSH and streams it into the target's `/mnt`, never to its own disk | The admin's SSH key to the controller, plus the pinned installer key of the target | Option 2 |

A third mode, a single-use token that the target redeems itself, is deferred:
an unenrolled machine cannot reach the controller without a new public
endpoint. When the controller is also the machine driving the install (gc-06
today), Pointer reads the vault directly.

Without the CA at installation time, the host boots with LAN SSH from the
controller only (F6). Enrolment then runs from the CA machine in one command
over that path, for example `luxnix vpn enroll s-02 --via 192.168.178.43`,
reusing the same steps.

This changes one rule from the s-01 log: "the wizard never copies credentials
between hosts; move files yourself". The proposal keeps every protection that
rule served (key created on the client, offline CA, digest comparison, pinned
SSH only) and moves only the copying into the tool. Decided 2026-12-20: allowed
(decision D1).

## s-02 before installation

Independent of the tooling, these follow from the findings and from #183:

- **Inventory** (F1): remove `resumeDevice` or set it to `""`; remove the
  ingress, Keycloak and Postgres roles and the stale comment; add
  `nextcloud_host` and `smtp_cred`; fix `hosts.ini` groups,
  `serviceHosts.nextcloud`, `ip_local`, `network_cluster` and `syncthing_id`;
  decide on `lxTerminology`. Re-measure the hardware and write `disks.nix` from
  the measurement; prefer `fresh-layout.nix`.
- **Host key:** s-02 is not in `conf/ssh-host-keys/known_hosts`; it gets its
  key during installation (F7) or at first boot.
- **VPN:** `ccd`/inventory reserve `172.16.255.12`. Check the CA's `index.txt`
  for an existing valid `s-02` certificate first; the old s-02 most likely has
  one, which needs the manual revocation in
  [Name already issued](guides/aglnet-vpn-certificates.md#name-already-issued).
- **Inputs** (F9): Nextcloud admin password, object storage credentials, SMTP
  credentials, the Keycloak OIDC client secret and, if wanted, Collabora. Stage
  them before installation.
- **Controller:** gc-06, with its existing vault (decision D5; see
  [controller vault on gc-06](#controller-vault-on-gc-06)). gs-02 becomes the
  lead controller and secret provider later.
- **Secret sources:** see [two vaults](#two-vaults-revised-2026-12-21). The
  install bundle comes from the Ansible Vault; HashiCorp Vault on gs-02 can
  only serve s-02 after it is on AGLNet.

### Two vaults (revised 2026-12-21)

"The controller vault" in this review means the Ansible Vault (`~/.lxv`) on
gc-06. gs-02 runs a second, independent system: the HashiCorp Vault hub secrets
server ([hub enrollment](vault-hub-machine-enrollment.md),
[maintainer notes](vault-maintainer-operations.md),
[rebuild](vault-server-rebuild.md)). It already serves the enrolled GPU sites
and can serve any enrolled host through
[hub secret delivery](hub-secret-delivery.md). The s-01 log had called it
unrelated; it is unrelated to `~/.lxv`, but not to s-01 or s-02.

| s-02 input | Source | Why |
| --- | --- | --- |
| Admin password hash, `ca.pem`, `tls.pem` | Ansible Vault install bundle (D2, D7, D8) | Needed before s-02 is on AGLNet; HashiCorp Vault is reachable only over AGLNet |
| Nextcloud admin password, object storage and SMTP credentials | Ansible Vault via `sync-secrets` (current plan), or HashiCorp Vault as `--host s-02.intern` secrets (D9) | `nextcloud_host` reads its own role password today (decision 2026-12-21) |
| Keycloak OIDC client secret for Nextcloud | Either; HashiCorp Vault fits if s-02 is enrolled (D9) | Keycloak issues it; Vault would only distribute it, as it does for `endoregdb-api` |
| Collabora | No secret identified yet | |

If s-02 uses HashiCorp Vault, it enrolls with `vault.client.hubSite.enable`
and `vault.client.allowOffline: "true"`. Without `allowOffline`, Nextcloud
would wait for gs-02's Vault at every boot, and gs-02 starts sealed after each
restart until a custodian unseals it. s-02 is already in
`hub_enrollment_admin_access`. It is not an LX-Annotate site: it gets no
receiver node, no mTLS transfer and no center salt, so the GPU-site enrollment
playbook does not apply; it would use the token mode
(`luxnix-vault-issue-site-token`) or a host-scoped AppRole.

P5 (single-use token for the install bundle, provider gs-02) stays deferred:
the target is not on AGLNet during installation.

## Implementation plan

Each phase is one pull request into `prototype` with its own tests. Earlier
phases help s-02 even if later ones slip.

| Phase | Change | Helps | Size |
| --- | --- | --- | --- |
| P0.1 | `PYTHONDONTWRITEBYTECODE=1` in the installer bundle and migration environment wrappers | F4 | small |
| P0.2 | Evaluation check: `resumeDevice` must name a swap device the disk layout creates; `encrypted-layout.nix` hosts included | F1 | small |
| P0.3 | `roles.aglnet.client`: `ConditionPathExists` on the four credential files | F8 | small, fleet-wide module |
| P0.4 | Pinned `agl-root` fingerprint in the repository, checked by the client module and the VPN wizard; h-01 `ccd` generated from inventory | F8 | medium, touches the VPN server |
| P1 | `luxnix install --target`: pinned installer key, hardware compare, RAM check, store verify, one-off signing, copy, preview, `ssh -t` apply; install bundle in File and Pointer modes | F2–F4, F8–F10 | medium |
| P2 | Network-install image; bootstrap LAN SSH from the controller `/32` with a removal step; `safe-switch --address` | F5, F6 | medium |
| P3 | Installer creates host key and AGLNet key in `/mnt`; enrolment during installation; installation record on the journal medium; Option 1 exports the same to the journal medium | F7, F8, F11 | large, security review |
| P4 | Two-phase SSH install: format, then copy the closure into `/mnt` | F3 | medium |
| P5 | Single-use token mode for the install bundle, with gs-02 as provider | F8 | medium, new exposure |

Tests to extend: `tests/test_fresh_install.py`, `tests/test_install_wizard.py`,
the `boot-storage-fresh-*` VM tests (one at a time), and VPN wizard tests for
the new enrolment path. P3 needs a VM test in which the installed system boots
with a VPN key it did not have before installation.

## Decisions needed

| ID | Question | Recommendation |
| --- | --- | --- |
| D1 | May LuxNix tooling copy VPN files between hosts over pinned SSH, instead of the operator? | **Decided 2026-12-20: yes**, with the protections listed above |
| D2 | Where does `tls.pem` come from during installation? (a) imported once into the controller vault as a stored, never generated, value; (b) sops-nix, once a host uses it; (c) stay with `scp -3` from h-01 | **Decided 2026-12-20: (a)**, the controller vault; (b) may follow later |
| D3 | Commit issued client certificates under `conf/aglnet/issued/`? They are public; it enables expiry checks in CI | Yes |
| D4 | Is the CA drive brought to installations, or does enrolment always happen after the first boot? | Bring it when possible; keep the LAN bootstrap as fallback |
| D5 | Which controller installs s-02: gc-06 (has the vault) or gs-02 (after moving the vault)? | **Decided 2026-12-20: gc-06** with its existing vault, after a compatibility check (below); gs-02 later |
| D6 | Order: implement P0–P1 before installing s-02, or install s-02 with today's tools after the inventory cleanup? | **Decided 2026-12-20: P0 and P1 before s-02 is installed**; P2–P3 can follow |
| D7 | How does the installer get secrets from the controller? | **Decided 2026-12-20: File and Pointer** now; token mode later (P5) |
| D8 | Keep `ca.pem` in the repository? | **Decided 2026-12-20: no.** Deliver it with the install bundle; pin only its fingerprint |
| D9 | Do s-02's service secrets (Nextcloud, storage, SMTP, OIDC) come from the Ansible Vault via `sync-secrets` or from HashiCorp Vault on gs-02? | Ansible Vault for the first install (no new dependency on gs-02 being unsealed); move to HashiCorp Vault once gs-02 is updated (#213) and its custody is documented. Open, with Max |

## Controller vault on gc-06

Decision D5 uses the controller vault on gc-06 for s-02. The vault dates from
2025-10-12, so it was checked against the current vault code on 2026-12-20,
read-only, without printing any value. The rule agreed beforehand: if it is
not compatible, archive it, record where, and create a new vault, keeping
everything recoverable for a later merge or rebuild.

**Location:** gc-06, `/home/admin/.lxv` (metadata `vault.yml`, ciphertext under
`secrets/`, host PSKs under `psk/`, host exports under `deploy/`), key
`/home/admin/.lxv.key`.

| Check | Result |
| --- | --- |
| Metadata loads with the current `Vault` model; template validation | Pass. 152 secrets, 76 templates, 18 host PSKs; no unknown top-level keys |
| Secret records | Pass. All 152 files exist inside the vault; types `password` and `system_password` are current; no record holds a plaintext `value` |
| Decryption with the current code and the 2025 key | Pass. All 152 records decrypt (`$ANSIBLE_VAULT;1.2;AES256;luxnix-master`) |
| Admin password and hash pairs | Pass. Consistent |
| Hosts compared with the current inventory | Same 18 hosts |
| Templates compared with the current inventory | Drift. A sync would add 8 group templates (for example `endoreg_client`, `operator_unlocked_secrets`); 13 templates are no longer referenced (for example `openvpn_client`, `traefik_host`) |
| Host exports under `deploy/` | Stale. 514 files from 2025-10-12 with the old unlabeled `1.1` header; current exports use per-host labelled identities. The next export replaces them |
| Permissions | Too open. `vault.yml` is 0644 and the vault, `psk/` and `deploy/` directories are 0755. Secret files themselves are 0600 |
| Record field `validity` | Present in stored records, unknown to the current model; the next save drops it |

**Decision:** compatible. The vault is kept and used for s-02; no archive and
no new vault are needed. The drift is additive and handled by the normal
`vault-bootstrap` sync, which needs operator confirmation.

Before the first use for s-02:

1. Take an encrypted backup of `~/.lxv` and keep `~/.lxv.key` separately, so
   the 2025 state can be recovered, merged or rebuilt later. Record the backup
   location here.
2. Restrict permissions: vault directory and its subdirectories 0700,
   `vault.yml` 0600.
3. Run the template sync and a fresh export (`vault-bootstrap`, operator
   confirmation) and check that the 13 unreferenced templates belong to retired
   roles before anyone removes them.
4. The s-01 admin password in the vault predates the reinstallation; s-01's
   real password was typed at installation. Import it as in step 6.3 of the
   [s-01 log](guides/s-01-ssh-deployment-log.md) before using the vault for s-01.
5. Import `tls.pem` and `ca.pem` as stored, never generated, values (D2, D8).
