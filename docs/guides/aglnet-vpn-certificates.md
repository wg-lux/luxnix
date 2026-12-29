# AGLNet VPN certificates, step by step

This guide enrolls one machine as an AGLNet OpenVPN client: create its key,
have the CA sign it, reserve its address on the VPN server, install the
credentials, and connect. The examples use **s-01** (client, `<s-01-vpn-ip>`),
**h-01** (VPN server, `<h-01-vpn-ip>`) and **gc-06** (the machine the CA drive
is plugged into). Replace them for another machine. Placeholders such as
`<s-01-lan-ip>` stand for the addresses in `ansible/inventory/hosts.ini`. The background and the
rules behind each step are in
[network architecture](https://github.com/wg-lux/luxnix/blob/main/docs/network-architecture.md#enroll-a-vpn-client).

## What you need

**People and machines**

| Role | Where | Does |
| --- | --- | --- |
| Client | s-01, console or SSH as `admin` | Creates the key, installs the certificate, connects |
| CA owner | gc-06 with the CA drive | Signs the request; keeps the CA key on the drive |
| VPN server | h-01, SSH as `admin` | Reserves the client's address |

**On all three machines:** the admin's LuxNix checkout, at the **same
reviewed revision**. It lives at `~/luxnix` (s-01, h-01) or `~/dev/luxnix` on
gc-06; see
[where the checkout lives](https://github.com/wg-lux/luxnix/blob/main/docs/best-practices.md#where-the-luxnix-checkout-lives). Each needs a working `devenv shell` (`.env` as in
[Getting Started](https://github.com/wg-lux/luxnix/blob/main/docs/getting-started.md#start-on-bare-metal)). The wizard reads
the inventory from the checkout and refuses to continue if the VPN server or the
client address is ambiguous.

**Verified SSH host keys.** Copy files only over SSH connections whose host key
you compared with the machine's console or the
[host-key registry](https://github.com/wg-lux/luxnix/blob/main/docs/ssh-host-identity.md). Never send credentials by chat,
e-mail or an unencrypted stick.

**The AGLNet CA.** EasyRSA 3 PKI with `ca.crt`, `private/ca.key`, `issued/`,
`reqs/` and `index.txt`. Its certificate is `CN=agl-root`, SHA256 fingerprint:

```text
72:D4:25:9B:21:A9:FC:ED:D9:5B:52:E1:26:2E:33:69:46:0A:36:71:DF:F1:CD:55:CD:14:0B:CE:2C:CD:2C:7A
```

**Never create a new CA** to get a machine onto the VPN. A new CA means
re-enrolling every client and is a separate, planned change.

**The files involved**

| File | Created by | Secret? | Ends up in |
| --- | --- | --- | --- |
| `key.key` | client (step 2) | **yes**, never leaves the client | client `/etc/openvpn/key.key` |
| `s-01.req` | client (step 2) | no | CA `<pki>/reqs/s-01.req` |
| `s-01.crt` | CA (step 3) | no | server `incoming/s-01.crt`, client `crt.crt` |
| `ca.pem` | the CA's `ca.crt` | no, but verify its fingerprint | client `/etc/openvpn/ca.pem` |
| `tls.pem` | shared by the whole VPN | **yes** | client `/etc/openvpn/tls.pem` |
| `ccd/s-01` | server (step 4) | no | server `/etc/openvpn/ccd/s-01` |

## 1. Prepare the CA drive (gc-06)

1. Plug in the CA drive. If it is encrypted, unlock and mount it:

   ```bash
   lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS      # find the partition, e.g. /dev/sdb1
   udisksctl unlock -b /dev/sdb1                    # LUKS only; asks for the passphrase
   udisksctl mount -b /dev/dm-N                     # the unlocked device it printed
   ```

   Note the mount point, for example `/run/media/admin/agl-ca`. Below, `PKI` is the
   PKI directory on it:

   ```bash
   PKI=/run/media/admin/agl-ca/pki                  # adjust to the real path
   ```

2. **Check ownership and permissions.** The wizard runs as `admin` and requires
   the PKI directory, `private/` and `private/ca.key` to be owned by `admin`
   with no group or other access. The filesystem must store ownership (ext4,
   btrfs or LUKS with one of them); FAT and exFAT cannot pass.

   ```bash
   stat -c '%U %a %n' "$PKI" "$PKI/private" "$PKI/private/ca.key"
   # expected: admin 700 …/pki, admin 700 …/private, admin 600 …/ca.key
   ```

   If needed, and only on this drive: `chmod 700 "$PKI" "$PKI/private"` and
   `chmod 600 "$PKI/private/ca.key"`.

3. **Check that this is the AGLNet CA** and that the key belongs to it:

   ```bash
   openssl x509 -in "$PKI/ca.crt" -noout -subject -enddate -fingerprint -sha256
   # subject=CN=agl-root and the fingerprint above, otherwise stop
   diff <(openssl x509 -in "$PKI/ca.crt" -noout -pubkey) \
        <(openssl pkey -in "$PKI/private/ca.key" -pubout) && echo "key matches"
   ```

   The second command asks for the CA key passphrase if the key is encrypted.

4. **Back up the PKI** to a second encrypted medium before any change:

   ```bash
   tar -C "$(dirname "$PKI")" -czf /path/to/second-encrypted-medium/agl-pki-$(date +%F-%H%M).tar.gz "$(basename "$PKI")"
   ```

5. **Check for an existing certificate with this name.** Old s-01 was the VPN
   server and may still have a certificate called `s-01`:

   ```bash
   ls -l "$PKI/issued/s-01.crt" 2>/dev/null
   grep '/CN=s-01$' "$PKI/index.txt"                # V = valid, R = revoked
   openssl x509 -in "$PKI/issued/s-01.crt" -noout -subject -serial -enddate -ext extendedKeyUsage 2>/dev/null
   ```

   If a **valid** `s-01` certificate exists, stop here and follow
   [Name already issued](#name-already-issued). The wizard refuses to sign a
   second one.

## 2. Create the key and request (s-01)

1. Get the checkout, at the same revision as the other machines:

   ```bash
   git clone https://github.com/wg-lux/luxnix.git ~/luxnix
   cd ~/luxnix && git switch prototype               # or the reviewed branch
   # create .env as in Getting Started
   ```

2. Run the wizard and create the request:

   ```bash
   devenv shell luxnix wizard network
   # 5  Join this machine to the VPN  →  1  request  →  type "request s-01"
   ```

   It creates `/etc/openvpn/key.key` (stays on s-01) and
   `/etc/openvpn/s-01.req`, and prints the **CSR SHA256**. Write it down; you
   compare it with the CA in step 3.

3. Make the request readable for the copy (it is public):

   ```bash
   sudo install -m 0644 -o admin /etc/openvpn/s-01.req ~/s-01.req
   ```

## 3. Sign the request (gc-06, CA owner)

1. Copy the request into the PKI:

   ```bash
   scp admin@<s-01-lan-ip>:s-01.req "$PKI/reqs/s-01.req"
   ssh admin@<s-01-lan-ip> rm s-01.req
   ```

2. Sign it with the wizard, from the checkout:

   ```bash
   cd ~/dev/luxnix
   devenv shell luxnix wizard network
   # 6  Register a VPN client  →  1  sign
   # Client hostname: s-01
   # Existing trusted EasyRSA PKI directory: the absolute value of $PKI (no symlinks, outside the checkout)
   ```

   The wizard prints **"Compare CSR SHA256 with the client"**. Compare it with
   the value from step 2, read on s-01 itself (console or a separate SSH
   session), not from a copied file. Only if they match, type `sign s-01`.
   EasyRSA asks for the CA key passphrase.

3. Check the result:

   ```bash
   openssl x509 -in "$PKI/issued/s-01.crt" -noout -subject -issuer -serial -enddate -ext extendedKeyUsage
   # subject=CN=s-01, issuer=CN=agl-root, TLS Web Client Authentication only
   ```

4. Copy the two public files you need later, then put the drive away:

   ```bash
   cp "$PKI/issued/s-01.crt" "$PKI/ca.crt" ~/            # public; ca.crt becomes ca.pem
   udisksctl unmount -b /dev/dm-N && udisksctl lock -b /dev/sdb1
   ```

   Make a fresh backup (step 1.4) first if this was the first signing of the day.

## 4. Reserve the address (h-01, VPN server)

The VPN server must have the same checkout revision, because `reserve` runs
locally on it.

1. Copy the certificate and stage it root-owned:

   ```bash
   scp ~/s-01.crt admin@<h-01-vpn-ip>:s-01.crt            # from gc-06
   ssh -t admin@<h-01-vpn-ip> '
     sudo install -d -m 0700 -o root -g root /etc/openvpn/incoming &&
     sudo install -m 0600 -o root -g root ~/s-01.crt /etc/openvpn/incoming/s-01.crt &&
     rm ~/s-01.crt'
   ```

2. On h-01:

   ```bash
   cd ~/luxnix
   devenv shell luxnix wizard network
   # 6  Register a VPN client  →  2  reserve  →  Client hostname: s-01
   ```

   Check that the printed **CA SHA256** is the `agl-root` fingerprint and the
   proposed `ifconfig-push` address is `<s-01-vpn-ip>`, then type
   `reserve s-01`. It creates `/etc/openvpn/ccd/s-01`
   (`sudo cat /etc/openvpn/ccd/s-01`). The reservation takes effect when s-01
   connects; the server is not restarted.

## 5. Install the credentials (s-01)

1. Get `tls.pem` from the VPN server. It is the shared TLS key of the whole VPN:
   copy it only server-to-client through gc-06's memory and delete the
   temporary copy:

   ```bash
   ssh -t admin@<h-01-vpn-ip> 'sudo install -m 0600 -o admin /etc/openvpn/tls.pem ~/tls.pem'
   scp -3 admin@<h-01-vpn-ip>:tls.pem admin@<s-01-lan-ip>:tls.pem
   ssh admin@<h-01-vpn-ip> rm tls.pem
   ```

2. Copy the certificate and the CA certificate from gc-06:

   ```bash
   scp ~/s-01.crt admin@<s-01-lan-ip>:crt.crt
   scp ~/ca.crt   admin@<s-01-lan-ip>:ca.pem
   rm ~/s-01.crt ~/ca.crt
   ```

3. On s-01, stage the three files root-owned and install them:

   ```bash
   sudo install -d -m 0700 -o root -g root /etc/openvpn/incoming
   for f in crt.crt ca.pem tls.pem; do sudo install -m 0600 -o root -g root ~/$f /etc/openvpn/incoming/$f; done
   rm ~/crt.crt ~/ca.pem ~/tls.pem
   cd ~/luxnix && devenv shell luxnix wizard network
   # 5  Join this machine to the VPN  →  2  install
   ```

   Compare the printed **CA SHA256** with the `agl-root` fingerprint, then type
   `install s-01`. It also checks that `crt.crt` matches `key.key` and is a
   client-only certificate from that CA.

## 6. Enable the VPN client in the inventory

1. In `ansible/inventory/host_vars/s-01.yml`, remove
   `aglnet.client.enable: "lib.mkForce false"`.
2. Regenerate and check:

   ```bash
   devenv tasks run autoconf:check && devenv tasks run autoconf:generate
   nix build '.#nixosConfigurations.s-01.config.system.build.toplevel' --no-link
   ```

3. Commit and push the change on a branch, and pull it on s-01.

## 7. Activate and connect (s-01 console)

Starting the VPN client changes network units, so the switch must run at the
**local console** of s-01; the activation guard refuses it over SSH. The
controller cannot use `safe-switch` yet because it reaches s-01 only through
the VPN.

```bash
cd ~/luxnix
sudo nixos-rebuild switch --flake .#s-01
devenv shell luxnix wizard network      # 5 → 3  connect, then 7  check
```

Option 7 pings `<h-01-vpn-ip>` through the tunnel.

## 8. Verify and record

```bash
ip -4 addr show tun0                    # on s-01: <s-01-vpn-ip>
sudo journalctl -u openvpn-aglnet -n 50 # on h-01: s-01 connected, no TLS errors
devenv shell check-connectivity s-01    # on gs-02, over the VPN
```

Record in the deployment log, without secrets: the CSR SHA256, the certificate
serial and expiry, the CA fingerprint you compared, and who did each step. From
now on, activate the machine with `devenv shell safe-switch <host>`.

## Name already issued

`sign` stops with "Client already issued. Use renew." when `issued/<host>.crt`
exists. For a machine that was reinstalled with a new key, `renew` cannot help
(it needs the old key), and the wizard's `revoke` accepts only client-only
certificates. Old s-01's server certificate needs a manual revocation:

1. Stop and agree on it with the CA owner and whoever runs h-01. Check whether
   h-01 still uses that certificate as its server identity
   (`sudo openssl x509 -in /etc/openvpn/crt.crt -noout -subject -serial` on
   h-01). If it does, h-01 first needs its own `h-01` server certificate;
   revoking it now would break the VPN.
2. Back up the PKI (step 1.4). Record the operation in
   `scripts/manual-operations.yml`.
3. `easyrsa --pki-dir="$PKI" revoke s-01` (confirm the serial it shows matches
   the old certificate), then `easyrsa --pki-dir="$PKI" gen-crl`.
4. Publish the CRL on h-01: stage `crl.pem` as `/etc/openvpn/incoming/crl.pem`
   and use wizard **8 → publish**. Enforcing it needs
   `aglnet.host.checkRevocations: "true"`; see
   [renew or revoke VPN access](https://github.com/wg-lux/luxnix/blob/main/docs/network-architecture.md#renew-or-revoke-vpn-access).
5. Continue with step 3 (sign).

## Common wizard errors

| Message | Cause and fix |
| --- | --- |
| `Check type, ownership and permissions of …` | A PKI or `incoming` path has the wrong owner or mode, or is a symlink. See steps 1.2, 4.1, 5.3. |
| `Use an absolute PKI path outside the checkout without symlinks` | Give the full mount path, not `~`, a relative path or a symlink. |
| `Already enrolled. Use renewal.` | `/etc/openvpn/crt.crt` exists on the client. Use option 8 → renew instead of a new request. |
| `Expected a client-only certificate` | The certificate also allows server use or is a CA; sign client requests only with option 6 → sign. |
| `Ambiguous VPN server inventory` | More than one `openvpn_host` or a duplicate address in the inventory. Fix the inventory first. |
| `Use devenv shell luxnix wizard network for local OpenVPN operations` | Run the wizard through `devenv shell`, not directly. |
| `VPN server did not answer the tunnel ping` | Check `journalctl -u openvpn-aglnet` on both sides, the reservation in `ccd/`, and whether the server filters ICMP. |
