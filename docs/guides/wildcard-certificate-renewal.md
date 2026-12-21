# Renew the *.endo-reg.net wildcard certificate

This guide replaces the public `*.endo-reg.net` certificate and key before they
expire. It covers re-issuing, checking the new files, rolling them out one host
at a time, and the fallback if something goes wrong. The tracking issue is
[luxnix#182](https://github.com/wg-lux/luxnix/issues/182).

## What uses the certificate

The wildcard is a file-based certificate. Nothing in the Nix store contains it,
so **renewal needs no NixOS rebuild and no `safe-switch`**.

| Stage | Path | Owner in code |
| --- | --- | --- |
| Operator source (gitignored) | `secrets/ssl/ssl_cert` (full chain), `secrets/ssl/ssl_key` | `ansible/roles/nginx_host/vars/main.yml` |
| Host drop location | `/etc/secrets/vault/ssl_cert`, `/etc/secrets/vault/ssl_key` | `generic-settings.sslCertificatePath` and `sslCertificateKeyPath` |
| nginx copy | `/etc/nginx-host/ssl_cert`, `/etc/nginx-host/ssl_key` | `nginx-sync-certificates` path unit and 6 h timer, reloads nginx (`modules/nixos/roles/nginx-host/`) |
| Keycloak copy | `<keycloak homeDir>/tls.crt`, `tls.key` | `keycloak-sync-materials` path unit and 6 h timer, restarts Keycloak (`modules/nixos/roles/keycloak_host/`) |

**Hosts that serve it today: h-01** (nginx for `keycloak.endo-reg.net` and
`keycloak-intern.endo-reg.net`, and Keycloak itself). gs-02 is in the
`[nginx_host]` group but has no file-backed virtual host, so the rollout
playbook refuses it. s-02 also carries the role, but it is not physically
present (status 2026-12-20). Include it only after its reinstallation
([luxnix#183](https://github.com/wg-lux/luxnix/issues/183)).

Not affected: the hub and Vault PKI (`/var/lib/luxnix-vault-pki`,
`/etc/secrets/vault/hub-pki`), self-signed `lxSsl` certificates, ACME
certificates such as GLM's when `nginxHost.glm52.acme.enable = true`, and Traefik
(no host in the inventory uses it).

### The VPN is separate

AGLNet (OpenVPN) uses its own EasyRSA PKI under `/etc/openvpn/` (`ca.pem`,
`crt.crt`, `key.key`, `tls.pem`), and clients verify the server only with
`remote-cert-tls server`. Replacing the wildcard cannot invalidate VPN
credentials. The risk is operational: **h-01 is both the OpenVPN server and the
nginx and Keycloak host**, so the rollout changes only files there, never
`/etc/openvpn`, and fails if an OpenVPN unit restarts. The VPN certificates
have their own expiry dates; renew them with
[AGLNet VPN certificates](aglnet-vpn-certificates.md).

Clients trust the wildcard through the public CA bundle; no host pins it. They
need no file change, only the check in step 5.

## 0. Before you start (at least 10 days before expiry)

1. Note the expiry of the certificate in service:
   ```bash
   echo | openssl s_client -connect keycloak.endo-reg.net:443 -servername keycloak.endo-reg.net 2>/dev/null \
     | openssl x509 -noout -subject -issuer -enddate -fingerprint -sha256
   ```
2. Check the VPN certificates on h-01, which are independent:
   ```bash
   sudo openssl x509 -in /etc/openvpn/crt.crt -noout -enddate
   sudo openssl x509 -in /etc/openvpn/ca.pem -noout -enddate
   ```
3. Make sure you can reach h-01's console through the Hetzner console, and run
   `devenv shell check-connectivity h-01`.
4. Hosts check the expiry themselves: `nginx-certificate-expiry-check.timer`
   runs daily and its service fails 30 days before expiry
   (`roles.nginxHost.certificateExpiryWarningDays`). Look for it with
   `systemctl --failed` or `journalctl -u nginx-certificate-expiry-check`.

## 1. Re-issue

The certificate is bought through No-IP (RapidSSL/DigiCert DV). Use **Renew**
on the *SSL Certificates* page, or create a new certificate. *Reissue* in the
SSL history stays within the current order and does not extend its end date.
Public certificates issued since March 2026 are valid for at most 199 days, so
plan the next renewal about six months ahead.

First read the names the current certificate covers, and request exactly those.
If the names change, the provider revokes the old certificate within 72 hours of
issuing the new one, which leaves little time for the rollout.

```bash
echo | openssl s_client -connect keycloak.endo-reg.net:443 -servername keycloak.endo-reg.net 2>/dev/null \
  | openssl x509 -noout -ext subjectAltName
```

Create a new key for every renewal; do not reuse the old one. Work in your
checkout on your own workstation. No-IP's form rejects a CSR unless it uses a
2048- or 4096-bit RSA key, contains a two-letter country code, and lists only
the root domain as subjectAltName next to the wildcard common name. The issued
certificate then carries both `*.endo-reg.net` and `endo-reg.net`, as the one
in service in December 2026 does.

```bash
cd secrets/ssl && umask 077
openssl req -new -sha256 -newkey rsa:4096 -nodes \
  -keyout ssl_key.new -out endo-reg-net.csr \
  -subj "/C=DE/ST=Bayern/L=Wuerzburg/CN=*.endo-reg.net" \
  -addext "subjectAltName=DNS:endo-reg.net"
openssl req -in endo-reg-net.csr -noout -subject -text | grep -E "subject=|Public-Key|DNS:"
```

On No-IP, paste the CSR, click *Decode* and *Confirm*. Validation uses a DNS TXT
record, which No-IP adds itself when it hosts the zone; it can take up to 24
hours. Download the server certificate **and the intermediate certificates** in
PEM format. No-IP's *PEM Chain* download already holds the server
certificate, the RapidSSL intermediate and the DigiCert root in that order; the
checker only warns about the root. Check the order and the dates:

```bash
F=~/Downloads/__endo-reg_net.pem
openssl crl2pkcs7 -nocrl -certfile "$F" | openssl pkcs7 -print_certs -noout | grep -E "subject|issuer"
openssl x509 -in "$F" -noout -startdate -enddate -ext subjectAltName
```

`notBefore` must be the day the new certificate was issued. Until validation
has finished, the download menu still offers the **old** certificate. A file
with an old `notBefore` does not match your new key, and the checker in step 2
reports `private key does not belong to the first certificate in the file`. Wait for the
validation mail and download again.

## 2. Check the new files

Keep the old pair, then put the new files in place in your checkout:

```bash
command cp -p secrets/ssl/ssl_cert secrets/ssl/ssl_cert.prev-$(date +%F)
command cp -p secrets/ssl/ssl_key  secrets/ssl/ssl_key.prev-$(date +%F)
install -m 0600 "$F" secrets/ssl/ssl_cert
mv secrets/ssl/ssl_key.new secrets/ssl/ssl_key

uv run python scripts/check-wildcard-certificate.py \
  --certificate secrets/ssl/ssl_cert --key secrets/ssl/ssl_key \
  --previous secrets/ssl/ssl_cert.prev-$(date +%F) \
  --name '*.endo-reg.net' --name endo-reg.net
```

If `cp` is aliased to another tool on your shell (for example `xcp`, which
rejects `-p`), keep the `command` prefix. It runs the real `cp`.

The checker prints a JSON report and exits non-zero on any error. It checks that
the key belongs to the certificate, the key file is mode 0600, the names include
`*.endo-reg.net`, the certificate is already valid and lasts at least 30 more
days, the chain is in order and verifies against the system CA bundle, and that
the new certificate is newer than the previous one. Note the `sha256_fingerprint`.

A warning that the file ends with a self-signed root is harmless. Leave the
chain as downloaded.

A *Reissue* keeps the old end date, so it can have fewer than 30 days left. In
that case add `--min-days 14` here and `-e wildcard_min_days=14` to the
commands in steps 3 and 4, and renew properly before the end date.

## 3. Check the hosts

Run this on the controller or your workstation, from the checkout that holds
the new files:

```bash
SSH_ASKPASS_REQUIRE=never devenv shell deploy-wildcard-certificate --limit h-01 \
  --ask-become-pass \
  -e wildcard_expected_sha256=<sha256_fingerprint>
```

- `--ask-become-pass` asks once for the sudo password of the deploy user on the
  target. The swap runs as root.
- `SSH_ASKPASS_REQUIRE=never` keeps SSH from opening a graphical password
  dialog, which can crash in a devenv shell and hide the real error.

The default mode repeats the controller check, then reads each host: which
consumers it has, the certificate currently in place, and the OpenVPN units.
It changes nothing. A good run ends with a *Report the planned change* task that
shows `already_current: false`, the current and new fingerprints,
`nginx: true`, `keycloak: true` and the OpenVPN units it will watch, for
example `openvpn-aglnet.service`.

## 4. Roll out

```bash
SSH_ASKPASS_REQUIRE=never devenv shell deploy-wildcard-certificate --limit h-01 \
  --ask-become-pass \
  -e wildcard_expected_sha256=<sha256_fingerprint> \
  -e wildcard_certificate_mode=deploy
```

Keep a second SSH session to h-01 open while it runs. For each host, one at a
time, the playbook:

1. pauses the path watchers, so nginx and Keycloak never see a new certificate
   with the old key;
2. keeps the current files as `/etc/secrets/vault/ssl_cert.prev` and
   `ssl_key.prev`;
3. installs the new pair with the current owner and mode;
4. starts `nginx-sync-certificates` and `keycloak-sync-materials`, which reload
   nginx and restart Keycloak;
5. requires nginx on `127.0.0.1:443` to serve the new fingerprint for each name
   in `wildcard_probe_names` (default `keycloak.endo-reg.net`), and Keycloak to
   be active again;
6. resumes the path watchers and requires every OpenVPN unit to have the same
   start time as before.

A successful run ends with `failed=0` in the play recap and five changed tasks
per host: pause the watchers, keep the backup, install the files, start the
sync services and resume the watchers. *Require OpenVPN to be untouched* must
pass.

A host that is already on the new certificate is left alone, so the command can
be repeated. Override `wildcard_probe_names` or `wildcard_probe_address` with
`-e` for other hosts.

## 5. Verify

On the host, as a second check of what the playbook already asserted:

```bash
sudo openssl x509 -in /etc/secrets/vault/ssl_cert -noout -fingerprint -sha256 -enddate
sudo cmp /etc/secrets/vault/ssl_cert /etc/nginx-host/ssl_cert && echo "nginx copy current"
ls -l /etc/secrets/vault/ssl_cert.prev /etc/secrets/vault/ssl_key.prev
systemctl is-active nginx keycloak nginx-sync-certificates.path keycloak-sync-materials.path
systemctl show -p ActiveEnterTimestamp openvpn-aglnet.service
```

The fingerprint must be the one from step 2, the `.prev` files must exist with
mode 0600, every unit must be `active`, and the OpenVPN start time must be older
than the rollout.

From your workstation, check what the internet sees:

```bash
echo | openssl s_client -connect keycloak.endo-reg.net:443 -servername keycloak.endo-reg.net 2>/dev/null \
  | openssl x509 -noout -fingerprint -sha256 -startdate -enddate
```

Then from one GPU client and one study computer, over the VPN:

```bash
curl -sv https://keycloak.endo-reg.net/realms/master/.well-known/openid-configuration -o /dev/null 2>&1 \
  | grep -E "expire date|issuer|SSL certificate verify"
```

Expect `SSL certificate verify ok` and the new expiry date. Repeat with
`keycloak-intern.endo-reg.net` on the study computer. Then log in once to
LX-Annotate. If a client reports an unknown issuer, the
provider changed its intermediate certificate: fix the chain in
`secrets/ssl/ssl_cert` and deploy again. Do not add trust anchors to clients.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Host key verification failed` when Ansible connects to h-01 | Ansible connects to h-01 by its public address, but the host-key registry `conf/ssh-host-keys/known_hosts` only listed the name | [PR #237](https://github.com/wg-lux/luxnix/pull/237) adds the address to the registry. The registry reaches your workstation's system known_hosts only after its next rebuild; until then add `-e "ansible_ssh_extra_args='-o HostKeyAlias=h-01'"`. Never turn host-key checking off. |
| A `ksshaskpass` or other askpass crash | SSH tried a graphical password prompt | Prefix the command with `SSH_ASKPASS_REQUIRE=never` |
| `Failed to stop nginx-sync-certificates.path: Connection timed out` | The playbook ran as `admin` instead of root, so systemd waited for a polkit approval that never came | The playbook now sets `ansible_become_user: root` for the swap. Update your checkout, pass `--ask-become-pass` and run it again. The task fails before any file changes. |
| `private key does not belong to the first certificate in the file` | The download is the old certificate | See step 1: wait for validation and download again |
| `certificate expires in less than 30 days` | A reissue that kept the old end date | See step 2: `--min-days 14` and `-e wildcard_min_days=14` |
| No-IP: `Invalid CSR bitlength` | RSA key size other than 2048 or 4096 | Use `rsa:4096` as in step 1 |
| No-IP: `Invalid two character ISO-3166 country code` | No `C=` in the subject | Use the `-subj` from step 1 |
| No-IP: `Wildcard certs may only include the root domain as a Subject Alternative Name` | The CSR lists `*.endo-reg.net` or another name as SAN | Set the SAN to `DNS:endo-reg.net` only |

## 6. Fallback

- **Automatic:** when nginx does not serve the new certificate or Keycloak does
  not come back, the playbook restores the `.prev` files, hands them back to
  nginx and Keycloak and stops before the next host.
- **Manual,** for a problem found later:
  ```bash
  sudo cp -p /etc/secrets/vault/ssl_cert.prev /etc/secrets/vault/ssl_cert
  sudo cp -p /etc/secrets/vault/ssl_key.prev  /etc/secrets/vault/ssl_key
  sudo systemctl start nginx-sync-certificates.service keycloak-sync-materials.service
  ```
  The old certificate stays valid until its expiry date, which is why the
  rollout should start with margin.
- **VPN:** the swap changes files and reloads or restarts nginx and Keycloak
  only. Do not combine it with a rebuild of h-01. If a rebuild is needed, use
  `devenv shell safe-switch h-01`.
- **Last resort:** the Hetzner console for h-01.

## 7. Clean up and record

After seven days without problems, delete `*.prev` on the hosts and shred the
old key copies in `secrets/ssl/`. Record the new serial, fingerprint, expiry
date, provider, operator and date in the tracking issue, and set a reminder for
30 days before the new expiry date.
