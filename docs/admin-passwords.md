# Admin Password Creation and Rotation

## Before Vault is available

**Already running LuxNix on `gc-02`? Skip the installer.** Activation reads
`/var/lib/luxnix-account/admin-password.hash` locally. Keep a working login
and [check the existing hash](#activate-on-the-same-machine) if activation
fails. For a `clientCredential` error, [restore the client hash](#restore-a-missing-client-boot-hash).

**Fresh installation on disks you intend to erase?** From the checkout on
the trusted controller, start or resume with one command.

```bash
devenv shell luxnix install
```

[Press **+** and register the new host](getting-started.md#continue-a-fresh-installation).
If you already applied the inventory changes, select its name to resume.
If **Prepare administrator credentials** appears, press **s** to set the
password later in the live installer. The guide skips this prompt if it
finds both controller files. Their presence alone does not stage a hash.
The guide builds the installer and prints the exact command to run on the
target. [Set the first password there](#6-install-on-a-new-machine) before
approving disk erasure. No running Vault service is needed.

After setting a password locally, follow [steps 1–4](#controller-workflow)
on the controller before syncing secrets. Use step 5 only for a deliberate
remote password change.

### Which file does activation read?

These are the evaluated paths for `gc-02`. [Check your host](#1-select-the-host-and-establish-recovery)
before using them. Hosts with a different `user.admin.passwordFile` may read
their configured source directly.

| Location | Role |
| --- | --- |
| `/var/lib/luxnix-account/admin-password.hash` | Persistent boot hash on the target. Available before separately encrypted application storage is unlocked. |
| `/etc/shadow` | Live Linux login database. For an existing account, the boot hash must match its entry exactly. |
| `/etc/secrets/vault/SCRT_local_password_admin_password_hash` | Local source file on the target. The word `vault` in the path does not imply a network request. A valid existing boot copy takes precedence. |
| `~/.lxv` on the controller | Encrypted [Ansible Vault store](vault-setup.md) for managed distribution. Keep its master key off the target. |

[HashiCorp Vault](vault-hub-machine-enrollment.md) handles separate service
credentials. The admin login password is also separate from the disk unlock
passphrase, SSH keys and VPN certificate.

### Activate on the same machine

On an **already installed** host, keep an independently authenticated root
console or SSH session with working sudo open. If you have neither, recover
privileged access first. Knowing a new password cannot grant sudo.

For `gc-02`, check the file metadata without displaying the hash. Run the
evaluation from a reviewed checkout for the generation you intend to activate.

```bash
admin_host=gc-02
hash_file=$(nix eval --raw ".#nixosConfigurations.${admin_host}.config.user.admin.passwordFile") &&
  sudo stat -c '%U %a %s bytes %n' -- "$hash_file"
```

- **Present and accepted by the credential checks** — keep it. A nonempty
  root-owned file with mode `0400` or `0600` is necessary. `stat` alone cannot
  verify its contents or its match with the live account.
- **Missing and you need to keep the current password** — restore the exact
  matching hash from trusted encrypted custody to the evaluated path with the
  ownership and mode above. A newly salted hash of the same password can
  differ from the live entry. Do not copy another machine's hash.
- **Missing or mismatched and you intend to change the password** — use the
  local tool below. If you cannot restore a matching hash and cannot authorize
  a change, stop before activation and retain the recovery session.

The following command **immediately changes the existing admin login** and
writes its matching persistent hash. Run it on the target only after confirming
the account and destination. Use the installed command if the running generation
has the intended account and hash path.

```bash
sudo luxnix-admin-password
```

If the installed tool is missing or targets a different hash path, use
[the reviewed generation's tool](#when-the-installed-tool-is-missing) instead.

Enter the new password twice (at least 12 bytes) and save it securely. Verify
a fresh local login and sudo while keeping the recovery session open. Retry
the [normal activation workflow](deployment-guide.md) only after the account
checks pass. Before the next secret sync, record the same password on the
controller using steps 1–4. **Do not run step 5 to record an existing password.**

### When the installed tool is missing

If the tool is missing or the new configuration changes the hash path, build
the reviewed target generation **without activating it**. For example, on
`gc-02` use the following build, then verify the printed store path.

```bash
system=$(nix build --no-link --print-out-paths '.#nixosConfigurations.gc-02.config.system.build.toplevel') &&
  printf '%s\n' "$system"
```

Only after a successful build, use that generation's tool **instead of** the
installed command. This is the password-changing step.

```bash
sudo "$system/sw/bin/luxnix-admin-password"
```

## Controller workflow

Run the following commands on the trusted controller from the repository root.
Replace angle-bracket arguments with the selected host and operator paths.
`--local-hostname` names the **controller**. The private YAML key and the
rotation command's `--limit` name the **target**. They coincide only when the
controller manages itself.

## 1. Select the host and establish recovery

Record the inventory hostname, verified SSH identity/address, repository commit,
`flake.lock` revision and operator. Select one host for each live rotation.
Use a trusted, reviewed durable checkout and control machine; after a breach,
contain access and establish trust in the target before delivering replacements.

For an existing machine, keep an independently verified SSH-key session with
working privilege escalation or a trusted root console open. Do not close it
until acceptance completes. SSH password authentication stays disabled where
configured; do not enable it to test a password change.

Discover the configured hosts and inspect the selected account contract. This
read-only example selects `gc-02`; change `admin_host` to another listed host as
needed. `<host>` is a documentation placeholder, not a flake attribute:

```bash
nix eval --json '.#nixosConfigurations' --apply builtins.attrNames
admin_host=gc-02
nix eval --raw ".#nixosConfigurations.${admin_host}.config.user.admin.name"
nix eval --raw ".#nixosConfigurations.${admin_host}.config.user.admin.passwordFile"
```

The YAML workflow catalog represents these commands as
`nix eval --raw '.#nixosConfigurations.<host>.config.user.admin.name'` and
`nix eval --raw '.#nixosConfigurations.<host>.config.user.admin.passwordFile'`.
Substitute the selected hostname for `<host>` before running those templates.

The supported rotation playbook requires the account name `admin`, the canonical
vault-file hash path and SHA-512 crypt hashes. SOPS, renamed accounts and other
live hash formats require a separately reviewed source-specific migration;
do not bypass the playbook guard. The NixOS activation guard also accepts
protected yescrypt files, but that does not make them supported by this playbook.

For a new host, first add canonical inventory/host YAML, validate Autoconf,
regenerate and review derived configuration using [Getting Started](getting-started.md).
Do not use `--skip-sync` until that host exists in the local vault inventory.

## 2. Create the private password input

If the installer or local tool already set the password, enter that exact
password here. For a planned rotation, generate a fresh unique password in
the approved password manager and retain it in the protected recovery record.
Never reuse another host's password or a breached password. The importer
generates its own salted hash. Do not copy that hash over the live boot file.

Create a private YAML input outside the checkout on operator-owned tmpfs. Its
structure is a top-level `admin_passwords` mapping from exact inventory hostname
to a nonempty string password. Include only the intended host for rotation.
The value passed to `--admin-passwords` must be this private YAML input; it must
not be the deployed target-side secret path such as
`/etc/secrets/vault/SCRT_local_password_admin_password` or a symlink to one.
Those paths contain deployed secret material, not the YAML input consumed by
`vault-bootstrap`.

Enter the password twice, preserving spaces, capitalization and punctuation.
The script prints only the private input path.
Use a secure editor with swap, backup and session recording disabled, or this
hidden-input snippet from an interactive terminal:

```bash
umask 077
uv run python - <<'PYINPUT'
import getpass
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import warnings
import yaml

runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
info = runtime.lstat()
if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700):
    raise SystemExit("Use an operator-owned mode-0700 runtime directory")
if subprocess.check_output(
    ["findmnt", "-n", "-o", "FSTYPE", "--target", str(runtime)], text=True
).strip() != "tmpfs":
    raise SystemExit("The runtime directory must be on tmpfs")
warnings.simplefilter("error", getpass.GetPassWarning)
with open("/dev/tty") as terminal:
    print("Inventory hostname: ", end="", flush=True)
    host = terminal.readline().strip()
if (not re.fullmatch(r"[a-z0-9-]{1,63}", host)
        or not host[0].isalnum() or not host[-1].isalnum()):
    raise SystemExit("Invalid inventory hostname")
password = getpass.getpass("Admin password to import: ")
if password != getpass.getpass("Repeat admin password: "):
    raise SystemExit("Mismatched password; no file written")
fd, filename = tempfile.mkstemp(prefix="luxnix-admin-", suffix=".yml", dir=runtime)
with os.fdopen(fd, "w") as stream:
    yaml.safe_dump({"admin_passwords": {host: password}}, stream)
print(f"Private input file: {filename}")
PYINPUT
```

Use the printed path as `<admin-passwords-file>` below. The file is mode `0600`;
only its path is printed. Never pass a password through shell arguments,
`--extra-vars`, environment variables, logs or Git. Keep swap encrypted or
disabled. Remove the plaintext input after acceptance and recovery-record
verification; after a failure, retain it only while needed in protected tmpfs.
A process crash can leave private staging files requiring cleanup.

## 3. Import the paired credential

Use the same explicit vault directory, master key and control-host identity on
every invocation. Back up the existing encrypted vault, metadata, host PSKs and
master key under the custodian's protected backup policy before modifying them.
Master keys and input files must be private regular non-symlink files.

Local ciphertext uses the `luxnix-master` identity; host exports use registered
host PSKs. A wrong/missing key fails closed. For an older vault, complete the
[explicit legacy-key migration](vault-setup.md#migrate-legacy-ciphertext-before-running-the-updated-bootstrap)
first. Never create a replacement master key beside existing ciphertext.

For a fresh vault or a newly added inventory host:

```bash
devenv shell vault-bootstrap \
  --vault-dir ~/.lxv --vault-key ~/.lxv.key \
  --local-hostname <control-host> \
  --admin-passwords <admin-passwords-file>
```

For rotation of an existing host already registered in the vault:

```bash
devenv shell vault-bootstrap \
  --vault-dir ~/.lxv --vault-key ~/.lxv.key \
  --local-hostname <control-host> --skip-sync \
  --admin-passwords <admin-passwords-file>
```

Fresh bootstrap generates the master key if absent, syncs the configured generated
inventory, creates/reuses PSKs and updates `conf/ansible.cfg`. `--skip-sync` avoids
inventory/template synchronization but still loads the vault and ensures the
control-host PSK. Neither command above exports or contacts a target.
The input changes only the listed admin pairs; inventory synchronization can
create other baseline secrets. Inspect scope before running it.

The importer stores encrypted plaintext and its encrypted SHA-512 crypt hash
under `secrets/password/local/admin@<host>/`. It writes the pair sequentially.
After any failure, stop distribution, correct the cause and complete a successful
paired import and validation. `scripts/update_secret.py` refuses paired login
credentials and must not be used for admin rotation.

## 4. Validate, then export

```bash
devenv shell validate-admin-passwords \
  --vault-dir ~/.lxv --vault-key ~/.lxv.key \
  --admin-passwords <admin-passwords-file> --vault-id luxnix-master
```

A zero exit code verifies the stored plaintext and hash against every host in
the input. A nonzero result blocks deployment. Export the validated state without
reimporting or regenerating the pair:

```bash
devenv shell vault-bootstrap \
  --vault-dir ~/.lxv --vault-key ~/.lxv.key \
  --local-hostname <control-host> --skip-sync --export
```

Export covers registered clients, not just the host in the password input.
Review the resulting host bundle list. Host-encrypted files are under
`~/.lxv/deploy/<host>/`, with admin targets
`SCRT_local_password_admin_password` and
`SCRT_local_password_admin_password_hash`. Ansible must have the matching PSK
and inventory paths from the generated configuration. Do not print decrypted
exports to inspect them.

Serialize import, validation, export and delivery: the export lock does not
cover other writers or Ansible readers. Missing PSKs and encryption errors fail
the export and retain prior output. Publication uses two renames, not a
crash-atomic transaction. If `.deploy-previous` remains after interruption, stop
and have the custodian reconcile it with `deploy` against the intended revision.
Do not blindly delete the recovery marker or distribute a partial export.

## 5. Apply to an existing machine

Use the dedicated consumer workflow after paired import, validation and export:

```bash
devenv shell check-connectivity <host>
devenv shell rotate-admin-passwords --limit <host> \
  -e admin_rotation_recovery_confirmed=true
```

Before any credential write, the command validates the prepared pair and opens
an interactive prompt on the control machine's terminal:

```text
This password will only be shown once during this run. Store it in a safe place.
Machine: <host>
Admin password to import: (the validated replacement is displayed here)
Activate new admin password for machine <host>? [y/n]:
```

Store the displayed password in the protected password manager/recovery record,
then type `y` and Enter to activate that exact replacement on the named machine.
Type `n` or press Enter to cancel before password files or the account are changed.
Other answers prompt again without redisplaying the password. A pipe, CI job or
missing controlling terminal cannot approve the operation; there is no automatic
confirmation flag. The earlier local import/export remains prepared after cancellation.

The password is displayed once **per invocation**, directly to the terminal device selected by the wrapper, outside
Ansible stdout, stderr and logs. It remains in the encrypted vault and can be
shown again by a later invocation. Terminal scrollback, session recorders and
screenshots can retain it; use a private, unrecorded terminal. The approved pair
is held as one in-memory snapshot through activation, so later export-file changes
do not substitute a different password after approval.

This prompt protects this rotation workflow. Direct playbook invocation without
the wrapper-provided interactive terminal fails closed.
It does not prevent root changes, general secret deployment or NixOS activation
from changing an account through the other configured password paths.

The `admin_rotation_recovery_confirmed=true` argument records that a separate SSH key session with working privilege
escalation, or a trusted root console, has been verified. Run from the reviewed
durable checkout and with the registered host PSK available to Ansible. Never
pass password values using `--extra-vars`. The playbook accepts one host, checks
its evaluated admin hash path, validates the exported plaintext/hash pair locally,
rejects reusing the current password, requires terminal approval, persists root-owned files,
updates the live account and verifies the resulting shadow hash. Secret-bearing
tasks suppress logs and diffs; SSH host-key checking stays enabled.
The wrapper requires private controller tmpfs for Ansible's temporary plaintext
files and removes its staging on ordinary success or failure. Keep swap encrypted
or disabled; a crashed process can leave private runtime staging requiring cleanup.

This workflow supports the canonical vault-file `admin` account and SHA-512 crypt
hashes generated by the importer. On operator-storage hosts, `user.admin.passwordFile`
is a boot account copy such as `/var/lib/luxnix-account/admin-password.hash`,
which activation provisions once from the vault file and never refreshes. The
workflow accepts such a copy only when
`luxnix.storage.operatorUnlocked.migration.accountHashes` declares the canonical
vault file as its source, and replaces it together with the vault file before
updating the live account. SOPS-backed, renamed or other hash-format
accounts fail with an explicit migration requirement. If any step fails, keep
access contained and rerun with a fresh validated pair; never restore a breached
password. A successful rerun with the already-installed hash is idempotent.
Password rotation does not end existing sessions: terminate compromised
sessions separately from the verified root console/independent account, then
check new login acceptance and old login rejection. Do not terminate the only
active recovery connection. Database and application sessions have separate
owners and are not changed by this account workflow.

## 6. Install on a new machine

Start or resume the [guided install command](#before-vault-is-available) on the
controller. **On the target, run the printed live wizard command.**
It belongs to the reviewed release and hardware profile. You do not need a checkout on the live system.

1. The guide lists the required credentials and identifies the admin paths.
   [Import the complete bundle](boot-storage-quickstart.md#transfer-the-installer)
   in the NixOS live session. Prepare [persistent state and encrypted credentials](boot-storage-quickstart.md#stage-the-required-credentials)
   outside the installation target.
2. To choose the first password at installation, leave **all** those admin
   paths absent under the credential directory. Keep the directory even if
   empty. Stage every other required input, including a separate client hash
   when listed. The installer cannot generate those from the admin password.
3. At the target's live root console, verify the state and credential paths.
   In the [live wizard](boot-storage-quickstart.md#live-installation-wizard),
   press Enter to check the media and staged credentials. Compare the host,
   revision and every disk, then press **c** to proceed. Enter a unique
   password of at least 12 bytes twice. Save it in your password manager.
   The installer verifies the second entry and writes the same salted hash
   to each admin path on the encrypted media with mode `0600`. It saves no
   plaintext password.
4. **Disk erasure still requires separate confirmation.** Cancelling here
   leaves the staged hashes available for retry. After approved disk setup,
   the installer copies the credentials onto the encrypted target before
   installing the system. First activation can now read the local hash.
5. After boot, test local login and sudo. Before the first managed secret
   sync, [record the same password on the controller](#controller-workflow)
   through step 4. The controller cannot recover it from the installer hash.

For example, if the bundle lists both `gc-02` admin paths and you selected
`--credentials /custody/credentials`, the installer creates these files on
the encrypted media when you choose the first password:

```text
/custody/credentials/var/lib/luxnix-account/admin-password.hash
/custody/credentials/etc/secrets/vault/SCRT_local_password_admin_password_hash
```

The second path is a file on the same media. You do not need to start Vault
to create it. Never delete existing files to force the first-password prompt.

If you already have a prepared hash, supply identical bytes at **every**
listed admin path on the encrypted media. The installer checks the password
against that hash. A partial set or differing copies stop installation.
If staging was interrupted, restore the missing copy from the verified one
on encrypted media. Never generate or replace a hash during `--resume`.

### Explicit replacement and activation safety

Pre-switch checks validate the selected file before switching. They do
not run the boot-copy initialization step. If a check reports a missing file,
[resolve it on the target first](#activate-on-the-same-machine). Activation never
prompts for a password or rotates one.

The local admin tool also updates separate host Vault files when their storage
is unlocked and encrypted. It does not update the controller's encrypted store.
The tool asks twice, requires at least 12 bytes, rejects the retired password,
and allows three attempts. Without a terminal, answer its systemd password agent
within five minutes using `sudo systemd-tty-ask-password-agent`.

`migration.accountHashes` initializes an **absent** boot copy from a private,
validated source; an existing copy is authoritative and is never refreshed from
Vault during activation. All selected hashes are validated before any absent
copy is published. A missing or retired source for an absent copy fails preparation
without publishing any selected copy. The shared admin/client validator also
compares each valid file with the existing local shadow entry. Any difference (including a locked
account) stops boot staging and activation; sync, SOPS refresh, source replacement
or a rebuild cannot implicitly change the password. New accounts may consume
explicitly provisioned credentials. Direct user-password overrides and disabling
validation for a configured client password file are rejected.

`passwd` is an explicit password-entry operation, but changes only shadow. A later
rebuild refuses the mismatch instead of undoing that choice. Reconcile the
persistent hash through the approved rotation/recovery workflow before rebuilding.
Never delete a boot copy to resolve a stale Vault export: that would reinitialize
it from the stale credential.

After a local rotation, reconcile the controller using the paired import,
validation and export procedure above. General secret synchronization can update
the host's Vault copies, but cannot replace the persistent boot credential.
The explicit rotation playbook updates both sources before shadow. Keep a separate
recovery session until a fresh local login and a subsequent activation succeed.
Both desktop accounts use the normal SDDM chooser fleet-wide. Client credentials
follow the same initialize-once boot-copy and no-implicit-change rules; client
password rotation must explicitly update its selected private hash and live
account together. It does not modify LUKS keyslots or KWallet.

For root encryption, use the [in-place workflow](boot-storage-quickstart.md).
Preserve the existing boot password hashes and independently verify credential
recovery before conversion. Access preparation must not replace an existing
identity or password. Never use a fresh installation to repair a login.

For a separate recovery credential, configure the existing password-file option
to a unique, protected runtime file. Keep hashes and plaintext out of Nix
and inventory YAML. Preserve independent SSH-key access and verify sudo or
root-console recovery before deployment. Missing, malformed or over-permissive files stop
activation before account mutation; they never restore the old shared password.

## 7. Verify and close the rotation

Record each result without password or hash values:

- The playbook verified that the running account adopted the exact exported hash.
- A separate SSH-key login and privilege/console recovery still work.
- The new password succeeds and the retiring password fails on an already-enabled
  password-consuming path. A fresh local console login is suitable; an existing
  authenticated shell or cached sudo authorization is not proof. Keep the
  recovery session open and account for login lockout limits.
- After a breach, compromised sessions are terminated through the independent
  root console/account. Password changes do not revoke SSH keys, sudo timestamps,
  application sessions or database connections; handle affected credentials with
  their owners before lifting containment.
- The protected recovery record and encrypted backup reflect the replacement,
  and temporary plaintext input/installer staging has been removed.

Record host/revision, operator, validation and adoption results, plus timestamps
for containment, rotation and old-credential rejection. Mark unreachable or
unverified hosts pending; repeat the one-host workflow for each affected host.
Do not declare a fleet rotation complete from an export or a single host result.

## Failure and recovery

On any failure, keep access contained and use the independent recovery path.
Correct inventory, permissions, key identity or consumer configuration, then
reimport and validate a fresh pair before retrying delivery. The live playbook
is idempotent when its replacement hash is already installed; it rejects a new
hash that merely reuses the current password.

Do not restore a breached password as rollback. Restore encrypted snapshots only
when their credentials are uncompromised and the custodian has reconciled any
changes already adopted by live accounts. Keep retiring encryption keys while
retained backups depend on them; encryption-key migration is a separate operation.

### Restore a missing client boot hash

If `clientCredential` reports a missing hash and the client account already has
a working local password, run this on the affected host from an authenticated
recovery session:

```bash
sudo luxnix-admin-password --restore-client-hash
```

If the running generation lacks this option, build the selected host's system
closure and run its `sw/bin/luxnix-admin-password --restore-client-hash` with
`sudo`. The command validates the local shadow hash and installs a root-only
copy at the configured client boot hash path, normally
`/var/lib/luxnix-account/client-password.hash`. It preserves the live password
and refuses an existing destination, including an empty file. If the account
has no usable local hash, use the independent recovery session to reconcile
the live account and boot copy with the credential from trusted custody before
retrying activation.

The source review and remaining controlled acceptance requirements are recorded
in `secrets-management.yml` at the repository root. Local tests do not establish
production login rejection, session termination or measured recovery time.
