# SSH Host Identity

## Server trust and user login are separate

| Key | What it proves | Where its public key belongs |
| --- | --- | --- |
| Server host key, normally `/etc/ssh/ssh_host_ed25519_key.pub` on the destination | You reached the intended machine | LuxNix's `conf/ssh-host-keys/known_hosts` registry and the connecting client's known-hosts trust |
| User login key, for example `~/.ssh/id_ed25519.pub` on the connecting machine | You may log in as the destination account | The destination's authorized keys; LuxNix configures admin access with `services.ssh.authorizedKeys` |

A `SHA256:...` fingerprint identifies a key; it is not the full public key and
cannot be pasted as an authorized-key or known-hosts entry. Never copy a client
private key to the server. Changing `ansible/inventory/hosts.ini` changes the
inventory address, not the destination's login permissions. It also does not
change a direct `ssh user@IP` invocation.

The LuxNix SSH module maps `services.ssh.authorizedKeys` to
`users.users.<admin-name>.openssh.authorizedKeys.keys`. The common role contributes
`luxnix.generic-settings.rootIdED25519`; SSH-access roles can contribute further
keys. Password and keyboard-interactive login are disabled, and root login is
disabled. Inspect the selected host's evaluated configuration rather than
assuming a locally available key is authorized.

## Diagnose an admin login failure

On the connecting machine, inspect the public-key fingerprints and offered keys:

```bash
ssh-keygen -lf ~/.ssh/id_ed25519.pub
ssh-add -l
ssh -v -o ConnectTimeout=10 admin@172.16.255.106
```

Here `gc-06` and `172.16.255.106` are examples; confirm the intended target in
the inventory before running them. The client trace's `loaded pubkey` line only
means a local key was found. Look later for `Offering public key` and
`Server accepts key` to determine what happened during authentication.

| Output | Meaning and next check |
| --- | --- |
| Stalls at `Connecting to ...` or times out | Authentication has not started. Check address, VPN route, firewall and whether SSH is listening. |
| `The authenticity of host ... can't be established` | Server identity is not yet trusted. Verify the host key independently before accepting it. |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The server key conflicts with trusted identity. Stop and investigate; do not delete trust entries merely to connect. |
| `Permission denied (publickey)` | The server was reached, but user authentication failed. Check account, offered key, effective authorized keys and server logs. Editing `known_hosts` cannot fix this. |

To select an existing client key explicitly:

```bash
ssh -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519 admin@172.16.255.106
```

Through a trusted console or an existing working administrative connection, the
destination operator can inspect failures without changing authentication:

```bash
sudo journalctl -u sshd --since '15 minutes ago' --no-pager
sudo sshd -T | grep -E '^(authorizedkeysfile|pubkeyauthentication|allowusers|passwordauthentication) '
```

Account-specific `Match` rules require evaluation for the actual connection
context as well. Compare the sender's full `.pub` key with the effective
authorized-key files; inspect ownership and permissions if the key is present.
Use `sshd -T` to discover file locations rather than assuming that only
`~/.ssh/authorized_keys` is used on NixOS.

For durable authorization, update the owning inventory input or SSH-access role
for the intended host scope, preserve existing recovery keys, regenerate managed
host output when applicable, then follow the evaluation, build and authorized
activation steps in [Getting Started](getting-started.md) and
[Deployment Guide](deployment-guide.md). Do not hand-edit generated host Nix
files. Keep console or an existing session available and verify a fresh login
before closing it. See [Access Management](access-management.md) for recovery.

### Recover admin access to s-01

The VPN address `172.16.255.1` belongs to h-01. While `hosts.ini` and the name
resolution still list s-01 there, `ssh admin@s-01` reaches h-01, and a
`Permission denied` comes from h-01. Give s-01 its own address in the inventory
first, and confirm which machine answers:

```bash
getent hosts s-01
ssh-keyscan -t ed25519 <s-01-address> | ssh-keygen -lf -
```

Compare the fingerprint with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`
on the s-01 console. Never register a key for s-01 that was read from
`172.16.255.1`: the host-key guard would stop sshd on s-01. For the same reason
the registry lists h-01 by name and by its public address `178.104.136.182`,
which Ansible and `safe-switch` use until the VPN cutover, but not by
`172.16.255.1`. Add `172.16.255.1` to its entry after s-01 has moved to its own
address.

If s-01 itself refuses the login after its host key matches, registering the
server key alone cannot grant access. The methods in the error describe the
running server. The reviewed LuxNix configuration disables keyboard-interactive
authentication, so check which generation is active.

On gc-02, compare the login key with the **proposed** admin keys and test a
fresh connection using only the intended identity:

```bash
ssh-keygen -lf ~/.ssh/id_ed25519.pub
nix eval --raw '.#nixosConfigurations.s-01.config.users.users.admin.openssh.authorizedKeys.keys' \
  --apply 'builtins.concatStringsSep "\n"' | ssh-keygen -lf -
ssh -v -o StrictHostKeyChecking=yes -o ControlPath=none -o IdentitiesOnly=yes \
  -i ~/.ssh/id_ed25519 admin@s-01 whoami
```

The host-specific `ssh_access.dev_01.enable` setting in
`ansible/inventory/host_vars/s-01.yml` adds gc-02's public key to the
`admin` account alongside the common key. The role name identifies the key
slot. Continue to log in as `admin`. Review the fingerprint again if the
role changes.

If no authorized login works, use the installed s-01 console. Check
`hostnamectl --static`, the installed host fingerprint and the SSH logs
above. Verify that the reviewed checkout on s-01 contains the inventory
change, regenerated system and verified registry entry. Review the revision,
locked inputs and other pending changes before building. Keep the console
open. Only from a local terminal on s-01, after approving the system change,
follow the [local activation workflow](getting-started.md):

```bash
nix build '.#nixosConfigurations.s-01.config.system.build.toplevel' --no-link
# After a successful build, at the physical console only
nh os switch . --accept-flake-config
readlink -e /run/current-system /nix/var/nix/profiles/system
```

Require both paths to match. From gc-02, repeat the fresh login above and
require `admin`, then run `devenv shell check-connectivity s-01`. If login
still fails, inspect the active `AuthorizedKeysFile` paths and sshd journal
from the console. Keep recovery access open until both checks pass.

## Host key registry

Luxnix treats SSH host keys as host identity. The public keys live in:

```text
conf/ssh-host-keys/known_hosts
```

Each entry maps a group of server names and addresses to one public host
key. A host matches an entry through its name or its inventory VPN address, so two
hosts must never share an address that appears in the registry.
LuxNix installs the registry as system-wide SSH client trust and uses its
Ed25519 pin to check the local server identity before sshd starts. Editing
the checkout leaves the running system and personal `~/.ssh/known_hosts`
unchanged.

Only public host keys belong in the repository. Private host keys must be kept in
an operator-controlled encrypted backup outside the target host root filesystem.
Do not encrypt that backup only with the host's own SOPS identity, because Luxnix
uses `/etc/ssh/ssh_host_ed25519_key` as the SOPS age identity.

## Register a new machine

The Nix warning `no registry-derived ed25519 key` means the checkout has
no matching entry. It says nothing about files on the machine. Evaluation,
local installation and local encryption can proceed. Until a generation
with the verified pin is active, the LuxNix guard cannot check the host
key when SSH starts. Keep strict client host-key checking enabled.

1. Boot the **installed system** and use its trusted console. Confirm the
   machine and its inventory address. Installer, RAM environment and
   initrd keys belong to separate environments. Never register them as the
   installed host's identity.

   ```bash
   hostnamectl --static
   sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   sudo cat /etc/ssh/ssh_host_ed25519_key.pub
   ```

2. **If the public file is missing**, stay local. On a fresh machine with
   SSH enabled, allow first-boot key generation to finish. Check
   `systemctl status sshd` and `sudo journalctl -b -u sshd --no-pager`
   for startup errors. A local-only machine can defer SSH setup. On an
   existing machine, investigate missing keys and check the
   [encrypted backup](#backup-private-host-keys) before considering
   [rotation](#rotate-a-host-key). Never overwrite an existing identity
   to clear the warning.

3. On the controller, run `devenv shell luxnix wizard --guide <host>` for
   the inventory aliases. Check all three against the registry and client
   trust. Stop if any points to another key. For first registration, add
   one line to `conf/ssh-host-keys/known_hosts` in this format, replacing
   the fields with the actual aliases and the first two fields of the
   installed `.pub` file. Use spaces between fields.

   ```text
   <host>,<host>.intern,<vpn-ip> ssh-ed25519 <base64-public-key>
   ```

4. Compare the new entry's SHA256 fingerprint with the trusted console.
   The wizard checks alias coverage and consistency only. A scan alone
   cannot establish trust. Never paste the fingerprint or a private key
   into the registry.

   ```bash
   ssh-keygen -F <host> -f conf/ssh-host-keys/known_hosts -l
   ```

5. Review and commit the verified entry. Copy that exact line into the
   controller's `~/.ssh/known_hosts` if needed, preserving other entries.
   Repeat the wizard guide, evaluate and rebuild the host, then follow the
   [deployment guide](deployment-guide.md) to activate the guard. Keep
   console access while testing a fresh admin login. Run
   `devenv shell check-connectivity <host>` before any remote changes or
   enrollment. [Back up the installed keys](#backup-private-host-keys).

## Verify A Host

Prerequisites: use a trusted console or already authenticated VPN path,
confirm the target hostname and address, and compare against the repository
registry before accepting any changed key. Keep the current known-good host
key and an operator-controlled encrypted backup available.

Collect the current host fingerprint:

`ssh-keyscan` collects candidate public keys; it does not authenticate them.
Compare their fingerprints against a trusted console or an independently
verified existing connection. VPN reachability alone does not authenticate an
SSH server.

```bash
ssh-keyscan -T 5 -t ed25519,rsa gc-05 gc-05.intern 172.16.255.105
ssh gc-05 'sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub'
ssh gc-05 'sudo stat -c "ed25519 mtime=%y birth=%w" /etc/ssh/ssh_host_ed25519_key'
```

Compare the public key with `conf/ssh-host-keys/known_hosts` before accepting a
changed key.

## Rotate A Host Key

1. Freeze rebuild, reinstall, and `disko` work for the host.
2. Verify the new public key over a trusted path, for example console or an
   already trusted VPN path.
3. Update `conf/ssh-host-keys/known_hosts` for every hostname and VPN IP alias.
4. Rekey SOPS secrets for the host if the ed25519 host key changed.
5. Rebuild the host.
6. Only after verification, remove stale client entries for the affected names
   and add the matching public host-key lines from the verified registry:

```bash
for name in gc-05 gc-05.intern 172.16.255.105; do
  ssh-keygen -R "$name"
done
```

Use an editor to copy the exact verified registry lines into `~/.ssh/known_hosts`,
preserving unrelated entries. Do not append unverified `ssh-keyscan` output.

Validate the rotation from a fresh connection: confirm the fingerprint of the
new key, verify the expected host identity and SSH service, and check that
SOPS secrets decrypt with the rekeyed identity where applicable. If the new
key is wrong or the host becomes unreachable, stop accepting connections,
restore the backed-up private/public host keys with root ownership and the
modes below, restart `sshd`, and remove/re-add the client entry only after the
fingerprint matches the trusted backup. If the host configuration itself
caused the outage, boot or switch the previous NixOS generation before
repeating the rotation.

## Backup Private Host Keys

After a trusted install, back up the private host keys to an encrypted operator
store such as:

```text
/home/admin/.lxv/host-ssh-keys/<host>/
```

The minimum files to preserve are:

```text
/etc/ssh/ssh_host_ed25519_key
/etc/ssh/ssh_host_ed25519_key.pub
/etc/ssh/ssh_host_rsa_key
/etc/ssh/ssh_host_rsa_key.pub
```

Keep permissions root-only on restore:

```bash
sudo chown root:root /etc/ssh/ssh_host_*_key*
sudo chmod 0600 /etc/ssh/ssh_host_*_key
sudo chmod 0644 /etc/ssh/ssh_host_*_key.pub
sudo systemctl restart sshd
```
