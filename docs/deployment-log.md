# Deployment log

One chronological record of activations, installations, releases and
incidents across the fleet, newest first. It answers "what was done to which
machine, from which revision, and did it work?". Long procedures keep their
own detailed log, linked from the entry.

Entries are history: correct mistakes, but do not rewrite an entry to match
later behavior. For the changes themselves, see the
[change notes](changelog.md).

## Add an entry

Copy this block to the top of [Entries](#entries) and fill in every field.
Write "not checked" instead of leaving a field out.

```markdown
### YYYY-MM-DD <host>: <what happened, in a few words>

- **Who and where:** <operator>, at the console / from <controller> over SSH
- **Source:** <branch> at <short commit>, clean checkout (yes/no)
- **Command:** `<exact command>`
- **Result:** success / failed / rolled back. <one or two sentences>
- **Checks after:** `systemctl --failed`: <result>; <service checks>
- **Follow-up:** <issue, PR or task, or "none">
```

Never paste passwords, private keys, tokens or full secret file contents. Host
key fingerprints and certificate fingerprints are fine.

## Detailed logs

| Log | Machine | Period |
| --- | --- | --- |
| [s-01 reinstallation over SSH](guides/s-01-ssh-deployment-log.md) | s-01 | 2026-12-16 to 2026-12-17 |
| [s-01 first fresh installation](guides/s-01-installation-steps.md) | s-01 | 2026-12-16 |
| [gc-02 boot repair](guides/gc-02-boot-repair.md) | gc-02 | 2026-11-04 |
| [gc-10 boot review](guides/gc-10-boot-applicability.md) | gc-10 | 2026-11-05 |
| [Vault rebuild ceremony](https://github.com/wg-lux/luxnix/blob/main/docs/vault-rebuild-ceremony-2026-08-11.md) | gs-02 | 2026-08-11 |

## Entries

### 2026-12-20 gc-06: controller vault checked for the s-02 installation

- **Who and where:** Claude Code for the operator, on gc-06, read-only.
- **Source:** `docs/deployment-process-review` at `812880c7`; vault code from
  `prototype` `772e09e5`.
- **Command:** Python checks with the repository's `Vault` model and
  `decrypt_secret`, in memory, printing counts and names only.
- **Result:** compatible. All 152 secrets decrypt and admin pairs are
  consistent; templates drifted (8 to add, 13 unreferenced); host exports in
  `deploy/` are stale (2025-10-12); `vault.yml` and the vault directories are
  readable by other users. Kept for s-02 (decision D5); no archive, no new vault.
  Details: [controller vault on gc-06](deployment-process-review.md#controller-vault-on-gc-06).
- **Checks after:** nothing changed on gc-06.
- **Follow-up:** encrypted backup, permissions, template sync and export, and
  the `tls.pem`/`ca.pem` import, each with operator confirmation (#183).

### 2026-12-19 gs-02: update to `prototype` stopped at the build

- **Who and where:** operator, on gs-02 (method not recorded).
- **Source:** `prototype` at `779ed331`, checkout `~/dev/luxnix`. gs-02 runs
  generation `system-81` (2026-11-20), built from revision `2cb5b7bd`, which is
  in neither GitHub nor gs-02's repository. Its source stays in gs-02's store
  as `/nix/store/scjqbskj…-source`.
- **Command:** not recorded.
- **Result:** failed before activation. `nginx-config-check-host-gs-02`
  rejected the configuration: `unknown directive "64}\.zip$"`. The package
  channel's location regex was unquoted. Nothing changed on gs-02.
- **Checks after:** gs-02 still on `system-81`. `systemctl --failed`:
  `lx-annotate-hub-backup` and `lx-annotate-identity-salt-migration`, both
  failing before the update attempt.
- **Follow-up:** fix in [PR #206](https://github.com/wg-lux/luxnix/pull/206),
  then retry the update. A comparison of the running and `prototype`
  configurations found PostgreSQL 16.15 → 16.16 (minor), kernel 6.12.115 →
  6.12.120 (needs a reboot), a new pre-switch check `lxAnnotateUnitOverrides`,
  stricter credential checks, and the new `lx-package-channel` site on port
  9444 (VPN interface only). Vault, Keycloak and SSH settings are unchanged.
  The diff of the `openvpn-aglnet` unit was not reviewed.

### 2026-12-19 s-01: switched to `prototype`; LX-Annotate waits for its secrets

- **Who and where:** operator, at the s-01 console; checks from gc-06 over the VPN.
- **Source:** `prototype` at `7f4f6efa` (#181, #189, #198, #199, #200), clean
  checkout `~/luxnix`.
- **Command:** first `nh os switch .`, refused by the pre-switch check
  `clientCredential`: the `endoreg-client` role (#181) creates the new account
  `client-user`, and its password hash did not exist. The operator chose the
  password and staged the hash with `mkpasswd -m yescrypt` at
  `/var/lib/luxnix-account/client-password.hash` and
  `/etc/secrets/vault/SCRT_client_user_password_hash` (root, 0400). Then
  `nh os switch .` at 19:54 and `sudo nixos-rebuild switch --flake .#s-01` at
  19:55.
- **Result:** activated, with failed units. Both runs activated
  `lj2m5vk6…-nixos-system-s-01` (generation `system-4`, the boot default) and
  ended with status 4 because `managed-secrets-setup` failed.
- **Checks after:** `systemctl --failed`: `managed-secrets-setup` only. It
  stops at `lx_annotate_master_key_local`. On hosts with the boot-LUKS layout
  the configuration refuses to generate an application master key on purpose
  ("restore the existing key before startup"). `lx-annotate` is inactive
  (dependency failed). `keycloak.env` and `hub-pki/*` are missing. `container@ci-runner` is
  skipped because there is no registration token yet (step 9).
  `openvpn-aglnet` and `sshd` active, `tun0` 172.16.255.11, `client-user` exists.
- **Follow-up:** the first application master key by hand (operator
  decision; steps prepared in the s-01 log, step 1a; a documented path is
  [#204](https://github.com/wg-lux/luxnix/issues/204)); secret sync from the
  controller; register the CI runner. Correction the same day: the missing
  `luxnix-app-storage` is expected. On boot-LUKS hosts the application data
  lives on the encrypted root, and the containers are not used (#203 closed).
  The controller vault exists on gc-06, not gs-02. The `clientCredential` check runs before activation
  copies the hash from the vault folder, so on a host that has never had a
  `client-user` account the hash has to be staged by hand. Details:
  [s-01 log](guides/s-01-ssh-deployment-log.md#action-log-2026-12-19-switch-to-prototype).

### 2026-12-19 s-01: joined the AGLNet VPN

- **Who and where:** operator. Request and install on s-01, signing on gc-06
  with the agl-root PKI, activation at the s-01 console.
- **Source:** `feature/s-01-aglnet-client` at `c848d1c1`
  ([PR #199](https://github.com/wg-lux/luxnix/pull/199)), `prototype` plus the
  removed `aglnet.client` override.
- **Command:** wizard 5 → request, 6 → sign, 5 → install;
  `sudo nixos-rebuild switch --flake .#s-01` at the console; wizard 5 → connect, 7.
- **Result:** success. Client certificate `CN=s-01`, serial
  `8FA3A06F363D17D86605BE03E80FE884`, client-only, valid to 2036-12-16; CSR
  SHA256 compared at s-01 and the CA. s-01 is at `172.16.255.11`.
- **Checks after:** from gc-06, ping and SSH over the VPN. Host key
  `SHA256:bkn5U2SjfJW0vEaxnYnDlodf/3tOJvcaeldbW1WfLKM`, same as on the LAN.
  `openvpn-aglnet` active, `systemctl --failed` empty, s-01 reaches h-01 through
  the tunnel.
- **Follow-up:** merge #199 and switch s-01 back to `prototype`;
  `check-connectivity s-01` from gs-02; register the host key; controller
  vault and first secret sync; then remove the temporary LAN SSH (#177).
  Details: [s-01 log](guides/s-01-ssh-deployment-log.md#action-log-2026-12-19-aglnet-enrollment).

### 2026-12-17 s-01: LX-Annotate and CI runner configured, not activated

- **Who and where:** maintainers, in the repository (no change on s-01 yet).
- **Source:** pull request into `prototype` from
  `feature/s-01-lx-annotate-ci-runner`.
- **Result:** s-01 joins `endoreg_client` with the center key
  `university_hospital_wuerzburg` (wheel mode, CPU video encoding) and gets the
  self-hosted CI runner in an isolated container. The configuration evaluates
  and builds; nothing is activated.
- **Checks after:** `nix build` of s-01; runner firewall rules exercised in a
  throwaway network namespace on gc-06.
- **Follow-up:** the step-by-step plan in the
  [s-01 log](guides/s-01-ssh-deployment-log.md#next-steps-updated-2026-12-17):
  activation at the console, host key, VPN files, controller vault on gs-02,
  secret sync, VPN-only SSH, runner registration.

### 2026-12-17 gc-06: lx-annotate downgrade refused

- **Who and where:** operator, at the gc-06 console (`nh os switch`).
- **Source:** `prototype` after the `v2026.12.17` release, which pinned
  LX-Annotate 1.9.3.
- **Result:** failed. The trial activation stopped every LX-Annotate unit:
  `lx-annotate-wheel-runtime` refused
  `shared-runtime downgrade: lx-annotate 1.9.4 -> 1.9.3`, and all dependent
  units failed with it. The boot entry stayed at generation 38.
- **Cause:** on 2026-12-16 gc-06 had been switched from the unmerged branch
  `gc06-lx-annotate-1.9.4-20261216` (generation 38). That installed
  LX-Annotate 1.9.4 and endoreg-db 2.0.0 into the shared runtime. The release
  branch did not contain that change. The guard worked as intended.
- **Fix:** the branch was merged into `prototype` as
  [PR #178](https://github.com/wg-lux/luxnix/pull/178) and deleted. gc-06 was
  then switched from a checkout that pins 1.9.4.
- **Checks after:** `systemctl --failed` and
  `systemctl is-active lx-annotate.service` on gc-06 (operator).
- **Follow-up:** deploy only from `prototype` or `main`
  ([best practices](best-practices.md#ten-rules)). The 1.9.4 pin reaches
  `main` with the next release; until then, hosts that already run 1.9.4 must
  not switch from `main`.

### 2026-12-17 s-01: SSH from the local network

- **Who and where:** operator, at the s-01 console.
- **Source:** `fix/s-01-temporary-lan-ssh`
  ([PR #175](https://github.com/wg-lux/luxnix/pull/175)).
- **Result:** success. s-01 accepts SSH from `192.168.178.0/24` until it is
  enrolled in AGLNet. gc-06 logs in over the LAN.
- **Checks after:** no `resume=` on the kernel command line, one zram swap
  device, 0 failed units (checked over SSH from gc-06).
- **Follow-up:** VPN enrollment and controller vault, paused for a team
  decision: [issue #177](https://github.com/wg-lux/luxnix/issues/177). Revert the
  LAN rule afterwards (`docs/tasks/todo.md`, "Revert s-01 LAN SSH").

### 2026-12-17 main: release `v2026.12.17`

- **Who and where:** maintainers, on GitHub
  ([PR #172](https://github.com/wg-lux/luxnix/pull/172)).
- **Source:** `prototype` merged into `main` with a merge commit, tagged
  `v2026.12.17`.
- **Result:** success. CI green on `main` and `prototype`.
- **Follow-up:** no host was switched by the release itself.

### 2026-12-16 s-01: reinstallation over SSH

- **Who and where:** operator at the s-01 console, and gc-06 over SSH.
- **Source:** `feature/hetzner-h01-migration` at `64cea8c3`, clean release
  worktree.
- **Command:** `luxnix-install --apply` from the bundle copied with `nix copy`.
- **Result:** success. The first attempt had hung at boot waiting for a resume
  device; this revision boots with zram swap.
- **Follow-up:** full log with every step:
  [s-01 reinstallation over SSH](guides/s-01-ssh-deployment-log.md).
