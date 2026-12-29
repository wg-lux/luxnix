# Network Architecture

LuxNix keeps network inputs declarative and derives host resolution from the
same inventory used by Autoconf. This page explains ownership and data flow;
it does not duplicate the current host/address table.

For exact name-resolution behavior and troubleshooting, use
[Network Resolution](./network-resolution.md). Agents can inspect the compact
[network source map](./network-topology.md).

## Source ownership

| Information | Canonical source |
| --- | --- |
| Managed hosts, groups, and VPN addresses | `ansible/inventory/hosts.ini` |
| OpenVPN metadata not derived from inventory | `ansible/inventory/group_vars/all/20-network.yml` |
| Shared aliases, clusters, and service-host mappings | `ansible/inventory/group_vars/all/30-nix.yml` |
| Host-specific network overrides | `ansible/inventory/host_vars` |
| Autoconf path and subnet options | `autoconf/config.yml` |
| Generated `/etc/hosts` policy | `modules/nixos/luxnix/generic-settings/network/default.nix` |
| Client allowlists (management, services, early boot) | `modules/nixos/luxnix/network-access/default.nix`, validated by `lib/network-access/default.nix` |
| Public and local-only name policy | `docs/network-resolution.md` |

Generated files below `systems/x86_64-linux/` consume these inputs but are not
the place to maintain the shared topology.

## Data flow

```text
ansible/inventory/hosts.ini
  + group_vars and host_vars
  -> Autoconf validation and generation
  -> luxnix.generic-settings.network.hosts
  -> networking.hosts on each NixOS host
```

Autoconf derives each host's `ip-vpn` from its inventory `ansible_host` value.
The group and host variables add metadata that cannot be inferred from the
inventory, such as internal aliases, local addresses, and network clusters.

## Shared service endpoints

`luxnix.generic-settings.network.serviceHosts` selects service hosts by inventory
name. PostgreSQL clients use `network.psqlMain.vpnIp` and `network.psqlMain.port`;
the shared Redis server and remote LX-Annotate clients use `network.redis.vpnIp`
and `network.redis.port`. Redis's Traefik backend follows the effective server
port. Set shared ports through these network options so both ends change together;
a forced server-only override does not reconfigure remote hosts.

Keep these references in group variables instead of copying inventory addresses
into database hosts, broker URLs or bind addresses. Explicit host policy retains
precedence: for example, gs-02's local database and local broker stay local.
The separate application-managed Redis instance is not the shared Redis service.
No active host uses the shared Redis service at the moment: its host, s-04, is
inactive, and the GPU servers run a host-local broker.

### LX-Annotate hub URL

The managed hub sites offer [gs-02](https://gs-02.intern) in the remote
machine selector. With outbound transfer and node provisioning enabled,
`remoteAccess.machines` defaults to the provisioned `central_hub` entries
from `ansible/inventory/group_vars/lx_annotate_site.yml`. An explicit list replaces
that default. Set it to `[ ]` to suppress the selector. The browser navigates
to the hub and authenticates there. Transfer credentials stay on the site node.

Keep the hub URL aligned with `django.hostname` in
`ansible/inventory/host_vars/gs-02.yml`, the server certificate DNS names,
the Keycloak redirect allowlist and the inventory alias in `30-nix.yml`.
The default Django base URL and trusted HTTPS origin follow the hostname.
Run `python -m pytest -q tests/lx-annotate/test_lx_annotate_remote_access.py`
before rollout.

After activation, run these checks on **each browser machine** connected to
AGLNet, including workstations using an SSH tunnel to a site node.

```bash
getent ahostsv4 gs-02.intern
ip route get "$(getent ahostsv4 gs-02.intern | awk 'NR == 1 {print $1}')"
curl --connect-timeout 5 --max-time 15 --fail --silent --show-error \
  --output /dev/null --write-out '%{remote_ip} %{http_code}\n' https://gs-02.intern/
```

Expect the inventory VPN address on the tunnel and a successful response
or login redirect. Verify the browser trusts the approved issuing CA and
complete a Keycloak login from the selector. A site's transfer CA file does
not establish browser trust. Stop rollout on a certificate error, an
unexpected route or a redirect back to the local site.

## Network service lifecycle

NetworkManager uses the upstream NixOS restart trigger for its configuration.
The AGLNet client shares that trigger when NetworkManager is enabled and
`autoStart` and `restartOnSwitch` are true (both default to true).
NixOS also handles changes to each service's own unit. An unchanged generation
no longer requests either restart. Dry activation reports planned service
changes without restarting services.

On reboot, the upstream units start automatically through `multi-user.target`.
OpenVPN starts after NetworkManager when enabled; this ordering does not mean
the VPN peer is reachable. The boot module does not create a hard-coded VPN
unit or override a client's `autoStart = false` policy.

### Reconnecting after a lost uplink

Remote hosts must come back without help after a Wi-Fi or cable outage:

- NetworkManager retries every profile forever
  (`[main] autoconnect-retries-default=0` from `hardware.networking`). The
  upstream default tries four times and then blocks autoconnect for five
  minutes. A profile with an explicit `connection.autoconnect-retries` keeps
  its own value.
- The AGLNet client uses its own `keepalive` (`roles.aglnet.client.keepalive`,
  default `10 60`): it pings every 10 seconds and reconnects after 60 seconds
  without traffic. `pull-filter ignore "ping"` drops the server's pushed
  `10 1200`, which would leave a client on a dropped uplink offline for 20
  minutes. OpenVPN itself runs with `Restart=always` and infinite
  `resolv-retry`.
- A NetworkManager dispatcher hook runs
  `systemctl try-restart openvpn-<networkName>` whenever a non-tunnel interface
  comes `up`, so the tunnel reconnects at once on the restored uplink instead
  of waiting for the keepalive timeout.

Live switches that restart a network service can briefly interrupt networking
and VPN access. Use console access or an independently supervised activation
when applying such changes over SSH/VPN.
After a switch or reboot, verify `systemctl status NetworkManager` and
`systemctl status openvpn-aglnet` (substitute the configured network name),
then confirm VPN reachability. An unavailable VPN peer can delay the switch
while OpenVPN retries; service startup alone is not proof of tunnel readiness.

## Flake topology visualization

The `topology` flake output passes the exported `nixosConfigurations` into
`nix-topology`. Its local module, `topology/default.nix`, intentionally contains
no static hosts or networks. Add durable network data to inventory-backed NixOS
configuration rather than maintaining a second diagram-only topology.

## VPN overlay

The `aglnet` roles own the OpenVPN overlay:

- `roles.aglnet.host` provides the VPN host role.
- `roles.aglnet.client` provides the client role.
- Inventory groups decide which machines receive those roles.

The VPN server address comes from `network.serviceHosts.openvpn`, while the
proxy route comes from `network.nginx.vpnIp`. Server routes and client acceptance
filters use those same inputs. Client subnet, netmask and local-domain defaults
inherit `roles.aglnet.host`; set shared overrides in global inventory variables,
not only on the VPN server. Explicit client overrides remain supported.

The current service host is selected declaratively in the inventory. Do not
copy a host address into documentation or a second topology file; inspect the
inventory instead.

### Enroll a VPN client

For a worked, command-by-command walkthrough (CA on a separate drive), see
[AGLNet VPN certificates, step by step](guides/aglnet-vpn-certificates.md).

Run `devenv shell luxnix wizard network` on the machine named in each step.
The wizard uses the standard AGLNet subnet topology, service and file paths.
It reads the checkout's inventory and `aglnet_conf`. Reconcile any overrides
before using it. Each write shows its scope and requires a typed phrase.
Use trusted local consoles and an authenticated, encrypted channel for file
handoffs. The wizard never copies credentials between hosts.

During a server migration, check that exactly one `openvpn_host` matches
the configured service host and has a unique address. With duplicate servers
or server addresses, only **5 → request** is available on clients. Resolve
the inventory before continuing.

1. **Inventory**. Keep the address reserved during installation or use
   option 2 to reserve a unique address. Confirm the
   machine has `aglnet.client.enable` through its inventory groups or set
   `aglnet.client.enable: "true"` under `host_roles`. For a deferred server,
   remove the host's `aglnet.client.enable: lib.mkForce false` override
   once the four client files are ready. Complete steps 2 through 5 up to
   credential installation before enabling the service. Follow the usual
   [generation and deployment workflow](deployment-guide.md). The installed
   hostname must match inventory. Verify the destination subnet and address
   are free of competing static assignments and dynamic pool leases.
2. **Client, 5 → request**. Generate the private key in
   `/etc/openvpn/key.key` or reuse the existing key. Transfer only
   `/etc/openvpn/<host>.req` to the CA operator. Keep the key on the client.
3. **CA, 6 → sign**. Use the existing EasyRSA 3.2 PKI as its owner, outside
   the checkout, with a protected backup. The PKI and private directory
   must be owner-only. Stage the request at `<pki>/reqs/<host>.req`.
   Confirm the requested identity with the machine owner and compare the
   CSR SHA256 with the client independently before signing. Deliver
   `<pki>/issued/<host>.crt` to the server and client. If the fleet uses
   another authority, have its operator sign the request for TLS client
   authentication. Never create a replacement CA to join an existing VPN.
4. **Server, 6 → reserve**. Stage the certificate as `<host>.crt` in
   `/etc/openvpn/incoming`. On both server and client use a real root-owned
   directory with mode `0700` and root-owned files with mode `0600`.
   Verify the CA fingerprint and review the proposed `ifconfig-push` before
   creating `/etc/openvpn/ccd/<host>`. Existing conflicting entries stop
   registration. A reservation takes effect on connection. The server's
   dynamic pool remains unchanged.
5. **Client, 5 → install**. Stage the signed certificate as `crt.crt` in
   the client's incoming directory. For missing trust files obtain `ca.pem`
   and the shared `tls.pem` from the VPN operator over the protected channel.
   Verify the CA SHA256 independently before installation. Keep transport
   copies under the same protection as the installed files.
6. **Client, 5 → connect**, then **7**. Starting or restarting
   `openvpn-aglnet.service` may interrupt SSH. Use a local console. Allow time
   for the tunnel to come up. Check the service log if option 7 reports an
   error. A failed ping can also mean the server filters ICMP.

### Renew or revoke VPN access

Use option 8 as the CA owner. Back up the PKI first. EasyRSA can archive
requests and certificates and remove inline and PKCS exports. Verify the CA,
client name and serial before confirmation. If interrupted, inspect the CA
index before retrying. Never restore an old index over recent revocations.

- **renew** uses the retained request and the same key. Deliver the later
  certificate as `incoming/crt.crt`. Repeat client steps 5 and 6. Once the
  replacement works, **retire** revokes only the retained previous serial.
- **revoke** invalidates the issued serial and any retained previous serial
  in the CA database. Use it for a lost machine or compromised key. Renewal
  reuses that key and is unsuitable for a compromise.
- Both revocation actions generate `<pki>/crl.pem`. **generate-crl** also
  creates the initial list, refreshes it before expiry, or retries generation
  after a completed revocation. Transfer the signed list to the server as
  `/etc/openvpn/incoming/crl.pem` and use **publish** there. Review any
  missing serial or stale list with the CA operator.

**Publication alone does not enforce revocation.** After publishing a valid
list, opt in on the VPN server with
`aglnet.host.checkRevocations: "true"` under `host_roles`. Regenerate, review
and deploy with [safe remote activation](deployment-guide.md#safe-remote-activation)
and independent console access. The server then requires a nonempty
`/etc/openvpn/crl.pem` at startup. Keep it readable, current and signed by the
VPN CA. Verify `crl-verify` in the active configuration, confirm that a revoked
client cannot reconnect, and address existing sessions separately. The wizard
does not disconnect peers or restart the server. See the
[OpenVPN manual](https://openvpn.net/community-docs/community-articles/openvpn-2-6-manual/).

## Resolution boundaries

The network module chooses a local address only when both hosts share an
explicit network cluster and that local address exists. Otherwise it uses the
VPN address.

Two additional rules prevent ambiguous or unsafe aliases:

- public suffixes such as `.endo-reg.net` remain DNS-owned and are excluded
  from generated `/etc/hosts` entries;
- aliases listed in `localOnlyDomains`, such as `lx-annotate.local`, are emitted
  only for the current host.

A reviewed service-specific override may intentionally pin a public hostname
to a private or loopback address. Keep such exceptions next to the service or
host that requires them and continue to authenticate TLS independently.

## Client allowlists

`luxnix.networkAccess` derives who may reach a host from its trust tier and
the inventory host map, so allowlists are not copied into each service.
Roles choose the tier with `lib.luxnix.networkAccess.mkTierDefault`:

| Tier | Set by | Management sources | Service sources |
| --- | --- | --- | --- |
| `follower` | `roles.endoreg-client` | operators and leaders | same as management |
| `leader` | `roles.base-server` (servers, central hub) | operators only | VPN subnet |

The leader priority (900) outranks the follower default (1000), so the hub
stays a leader although its profile also enables `endoreg-client`. A plain
host or inventory assignment overrides both.

Inputs, set in shared inventory variables:

- `operatorHosts` and `leaderHosts`: inventory host names, resolved through
  `generic-settings.network.hosts`. An unknown name or a host without a VPN
  address fails evaluation.
- `extraManagementSources`: defaults to `adminVpnIp/32`.
- `extraEarlyBootSources`: LAN networks for operator machines outside the
  inventory.

Derived outputs and their consumers:

- `serviceSources` is the default for
  `services.luxnix.lxAnnotateLocal.remoteAccess.restrictToVpn.allowedClientCidrs`.
- `earlyBootSources` is the default for
  `luxnix.storage.operatorUnlocked.remoteUnlock.allowedSources`. Early boot runs
  before the VPN, so it contains only `ip-local` addresses of trusted hosts in
  this host's `network-cluster`. When none qualify, remote unlock refuses to
  evaluate instead of opening a wider range.

Every list uses one validated CIDR type: IPv4 `/16` to `/32` or IPv6 `/48` to
`/128`, with no host bits set. `0.0.0.0/0`, `10.0.0.0/8`, `172.16.255.5/24` and
bare addresses are rejected; `lib.luxnix.networkAccess.hostCidr` turns a single
address into `/32` or `/128`. The Traefik dashboard list and the legacy nginx-host
configuration do not use this module yet.

## SSH forwarding

sshd forwarding is off on every host. The only exception is
`services.luxnix.lxAnnotateLocal.remoteAccess.sshTunnel.enable`, which sets
`services.ssh.forwarding.permitOpen` to the host's own lx-annotate virtual host
on port 443 for the [remote annotation tunnel](lx-annotate-remote-tunnel.md).
The SSH host contract test rejects any other forwarding configuration.

## Change and verification workflow

1. Change `ansible/inventory/hosts.ini` for host membership or VPN addresses.
2. Change group or host variables for aliases, clusters, and service metadata.
3. Validate and regenerate:

   ```bash
   devenv tasks run autoconf:check
   devenv tasks run autoconf:generate
   ```

4. Evaluate the affected host before deployment:

   ```bash
   nix eval ".#nixosConfigurations.<host>.config.networking.hosts" --json
   ```

5. After an authorized deployment, compare NSS and DNS results as described in
   [Network Resolution](./network-resolution.md#verification).

Optional services such as monitoring or reverse proxies have their own module
options. Their presence in `modules/nixos/services/` does not mean they are
enabled on every host; inspect the selected host configuration before relying
on an endpoint.
