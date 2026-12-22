# Remote annotation tunnel

## Personal GPU server access

Each person needs a separate SSH key and their own LX-Annotate application
login. On a controller with VPN and Keycloak access, use your enrolled name.

```bash
devenv shell lx-annotate-tunnel gs-02 --user casey --check
devenv shell lx-annotate-tunnel gs-02 --user casey
```

Both SSH sessions use `lxui-casey` and the verified host pin. Load the key
into your SSH agent or use a default SSH identity file. The wrapper ignores
SSH aliases. Sign in through the existing HTTPS UI. Each user and host gets
its own Firefox profile, for example `lxui-casey@gs-02`. Application roles
govern which data and actions each person can access.

### Enroll or revoke a tunnel

No personal accounts are enabled by default. An operator must check the
server's verified Ed25519 pin in `conf/ssh-host-keys/known_hosts` first.
Merge the following into `ansible/inventory/host_vars/gs-02.yml` for the
approved names. Use lowercase letters, digits and hyphens, beginning with
a letter, up to 24 characters.

```yaml
host_roles:
  gpu_server.tunnelUsers: '[ "casey" "sam" ]'
```

Regenerate with [Autoconf](autoconf.md), review and follow the
[deployment guide](deployment-guide.md). Install each person's verified
public key in its own root-owned file, for example
`/etc/ssh/lx-annotate/lxui-casey` with mode `0644`. Keep keys out of Git.
Remove that file to deny new connections. End active sessions separately,
remove the name from inventory, and review application access independently.

The [OpenSSH match rules](https://man.openbsd.org/sshd_config#Match)
allow only local TCP forwarding to the server's LX-Annotate hostname on
port 443. They do not grant an interactive shell, agent forwarding or access
to the Ollama port. SSH commands return only the public TLS leaf.
`lx-annotate-tunnel-cert.service` exports it from the configured certificate
and its path unit watches for renewals. The client verifies the hostname,
validity and exact leaf before starting Firefox. A failed check stops the
session. Leave the separate admin forwarding option unchanged.

## Operator access on GPU clients

Omitting `--user` selects the configured administrator account.
Restricting forwarding destinations does not restrict that account's shell.
Never distribute an administrator key to reviewers. For routine access,
see [Windows and macOS deployment choices](virtualization-guide.md#using-lx-annotate-from-windows-or-macos).

Use the Linux controller wrapper to work in another host's lx-annotate:
review and edit videos, add annotations, and mark resources for hub export on
`gc-05` or any other GPU client, without sitting at that machine.

```bash
devenv shell lx-annotate-tunnel gc-05               # annotate videos
devenv shell lx-annotate-tunnel gc-05 --hub-export  # start on Hub Export
```

A Firefox window opens on the target's lx-annotate. Sign in with your own
Keycloak account, work as you would locally, and close the window to end the
tunnel. Run the command again with another host for a second, independent
window.

## Desktop icon

On a Linux controller desktop you can start the same wrapper from an icon.
Enable the launcher in that user's Home Manager configuration and list the
hosts it should offer:

```nix
programs.lx-annotate-tunnel = {
  enable = true;
  hosts = [ "gc-05" "gc-06" ];
};
```

For an inventory-managed home, put the keys in
`ansible/inventory/host_vars/home/<host>.yml` instead and regenerate with the
documented Autoconf workflow. Then apply the Home Manager configuration:

```yaml
host_home_editors:
  programs.lx-annotate-tunnel.enable: true
  programs.lx-annotate-tunnel.hosts: ["gc-05", "gc-06"]
```

This adds **LX-Annotate Tunnel** to the application menu and to the desktop
folder. The icon opens a terminal that lists the hosts. Type a number to run
`devenv shell lx-annotate-tunnel <host>`; with one host it connects without
asking. Right-click the icon and choose **Open on Hub Export** to start on
`/hub-export`. The terminal shows the wrapper's checks and the certificate
fingerprint for [first use](#first-use-on-a-host). It closes with the Firefox
window. After a failure it waits for Enter so the message stays readable.

| Option | Default | Effect |
| --- | --- | --- |
| `hosts` | none, required | Inventory hosts offered. Each needs [forwarding enabled](#one-time-enablement-per-host). |
| `repositoryPath` | `luxnix.generic-settings.flakePath`, the admin's checkout (`/home/admin/luxnix` unless the host declares another; see [best practices](best-practices.md#where-the-luxnix-checkout-lives)) | LuxNix checkout whose inventory, SSH pins and Devenv are used. |
| `desktopShortcut` | `true` | Also place the icon in the desktop folder. |
| `desktopDirectory` | `Desktop` | Desktop folder relative to the home directory (`XDG_DESKTOP_DIR`). |

The launcher stops with a message when the checkout is missing or `devenv` is
not on the desktop session's PATH. It does not change the wrapper's checks.

## Verify access before signing in

Run `devenv shell lx-annotate-tunnel gc-06 --check` with the intended site.
The wrapper uses the unique inventory IP, admin account and verified Ed25519
pin in `conf/ssh-host-keys/known_hosts`. Both SSH sessions ignore user aliases.
The check opens a temporary loopback tunnel, validates the HTTPS hostname and
certificate against the public certificate obtained over pinned SSH, then exits
without opening a browser. Missing pins require independent host verification.
This check does not exercise Keycloak, clinical permissions or playback.

## Windows and macOS operator access

The automated Firefox launcher uses Linux and XWayland. The following
manual procedure reproduces its proxy arrangement with an OpenSSH client
and Firefox. It has not been validated on native Windows or macOS.
It skips the wrapper's service and certificate checks.

1. Confirm the target has [forwarding enabled](#one-time-enablement-per-host).
    Obtain its SSH alias, pinned SSH host key, application hostname, TLS
    certificate fingerprint and Keycloak hostname through a trusted channel.
    Connect to the approved management network. Confirm the desktop can
    reach Keycloak directly. A first-time SSH trust prompt or a changed
    key requires independent verification.
2. In [Windows PowerShell with OpenSSH Client](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh-overview)
    or macOS Terminal, replace `TARGET` with the verified SSH alias. Use
    an unused loopback port and leave the terminal open.

        ssh -N -T -D 127.0.0.1:1080 -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 TARGET

    [OpenSSH dynamic forwarding](https://man.openbsd.org/ssh#D) provides a
    local SOCKS proxy. A listening port only confirms the local bind.
    Do not expose this proxy on the LAN.
3. In Firefox, use `about:profiles` to create a dedicated profile for this
    target. Under **Settings → Network Settings**, select manual proxy,
    SOCKS host `127.0.0.1`, port `1080`, SOCKS v5 and proxy DNS through
    SOCKS v5. Leave HTTP and HTTPS proxy fields empty. Put only the exact
    Keycloak hostname in **No proxy for**. Disable DNS over HTTPS for this
    profile. In `about:config`, set `network.proxy.failover_direct` and
    `network.proxy.allow_bypass` to `false`. Keep system proxy settings unchanged.
4. Open the target's original HTTPS URL, normally `https://lx-annotate.local/`.
    A localhost URL would change the browser origin and can break sign-in.
    Verify the certificate as described under [first use](#first-use-on-a-host).
    Stop on a mismatch. Sign in with your own account, confirm the center
    and test playback with approved test media.
5. Before real work, stop SSH with Ctrl+C and confirm a fresh, uncached
    application request fails. If another instance responds, stop and check
    proxy bypass and DNS settings. Reconnect for work. Sign out, close the
    dedicated profile and stop SSH when finished. Use distinct ports for
    simultaneous targets and keep each profile paired with its own target.

If desktop policy prevents this isolation, use the managed Linux controller.
The wrapper's `--no-browser` listener is local to the computer running it.
Running it inside a VM does not automatically connect a host browser.

## Why a tunnel is needed

GPU clients serve lx-annotate under the machine-local name
`lx-annotate.local`. That name resolves only on the host itself, and port 443
is closed on the VPN interface. The wrapper therefore lets the browser connect
from inside the target:

```text
Firefox profile for <host>  ->  SOCKS on 127.0.0.1  ->  ssh <host>
  ->  sshd opens lx-annotate.local:443 on <host>  ->  nginx  ->  lx-annotate
```

The address bar still shows `https://lx-annotate.local/`, so cookies and the
Keycloak callback are the same as for a browser on the host. Only the Keycloak
login page is loaded directly from the controller.

## One-time enablement per host

Admin TCP forwarding is disabled by default. A GPU client accepts this tunnel after it
runs a configuration with

```nix
services.luxnix.lxAnnotateLocal.remoteAccess.sshTunnel.enable = true;
```

The inventory sets this for the `gpu_client` group in
`ansible/inventory/group_vars/gpu_client.yml`. With it, sshd on that host uses
`AllowTcpForwarding local` and `PermitOpen <its lx-annotate name>:443`: the
module adds that destination to the [OpenSSH forwarding allowlist](https://man.openbsd.org/sshd_config#PermitOpen).
Review the effective list if other services also request forwarding.
Remote forwarding, agent forwarding and X11 forwarding stay off, and hosts
without the option keep `AllowTcpForwarding no`.

Activate the change on each target with the reviewed checkout, following the
[Deployment Guide](deployment-guide.md):

```bash
devenv shell check-connectivity <host>
sudo nixos-rebuild switch --flake '<checkout>#<host>'   # on the target
```

Until then the wrapper stops with `the tunnel cannot reach
lx-annotate.local:443`.

## What the wrapper does

1. Checks that the host is in `ansible/inventory/hosts.ini` and reads its
   lx-annotate name from the host variables (default `lx-annotate.local`).
2. Reads the public certificate over SSH and displays its SHA-256 fingerprint.
   The admin workflow also checks the application, nginx and hub transfer
   units. It stops for an inactive application and warns if transfer is down.
3. Opens the tunnel on a free loopback port and confirms that the host accepts
   the forward.
4. Starts Firefox with a private profile under
   `~/.local/state/luxnix/lx-annotate-tunnel/`, one per account and host.
   Firefox runs without the inherited `LD_LIBRARY_PATH`, so Devenv libraries
   cannot override its packaged runtime. A nonzero browser exit is reported as
   an error and the tunnel is closed.
5. Hard-reloads that window once it is visible (`xdotool`, Ctrl+Shift+R),
   matched by Firefox's PID so no other Firefox window is touched. Because
   `xdotool` reaches only X11 windows, the tunnel Firefox runs under XWayland
   (`MOZ_ENABLE_WAYLAND=0`); `DISPLAY` defaults to `:0`. If the reload fails,
   the wrapper prints a warning and keeps the tunnel open; press Ctrl+Shift+R
   yourself.

The wrapper itself changes nothing on the target. Annotations and hub-export
marking are made by the signed-in user in the application and audited there.

### First use on a host

GPU clients use a self-signed certificate, so Firefox shows a warning once per
host. Compare the SHA-256 fingerprint in the warning (**Advanced → View
Certificate**) with the one the wrapper printed. Accept the exception only when
they match. The profile remembers it; a later warning means the certificate
changed and must be checked again.

### Working on the right machine

The controller runs its own lx-annotate under the same name. The tunnel profile
has no direct route to that name: when the tunnel closes, pages stop loading
instead of silently switching to the controller's instance. Still confirm the
center shown in the application before annotating, and keep one window per
host.

## Starting a hub transfer

Open the host with `--hub-export`, then follow the daily workflow in the
[Clinical Hub Transfer Guide](clinical-hub-transfer-guide.md): check the
destination and privacy summary, select the intended resource and choose
**Für Hub markieren**. The target's own `hub_transfer` worker sends the data to
the hub over mTLS. Nothing travels through the controller or the tunnel except
the browser session.

If the wrapper warns that hub transfer services are not active, marking still
works but nothing is sent until an administrator restores them.

## Options

| Option | Effect |
| --- | --- |
| `--user <name>` | Use a personal tunnel account on a GPU server. |
| `--hub-export` | Start on `/hub-export`. |
| `--page <path>` | Start on another absolute path. |
| `--port <port>` | Use a fixed loopback port instead of a free one. |
| `--check` | Verify SSH, scoped forwarding and HTTPS, then disconnect. |
| `--no-browser` | Hold the tunnel open and print the SOCKS endpoint for a manually configured browser profile. |
| `--dry-run` | Print the resolved host, URL, SSH command and profile path without connecting. |

## Troubleshooting

LuxNix desktops default to locking the screen on lid closure, on AC power,
battery, and low battery. Plasma uses `whenLaptopLidClosed = "lockScreen"`;
the NixOS desktop role sets logind's three `HandleLidSwitch*` actions to `lock`
for sessions where Plasma does not handle the lid. These defaults can be
overridden per machine. Apply both system and Home Manager configuration to
update an existing laptop. In Plasma's Power Management settings, the equivalent
lid action is **Lock screen** for each power profile. Locking keeps the machine
running; separate automatic sleep and critical-battery actions still apply.

| Message | Meaning and next step |
| --- | --- |
| `SSH to <host> failed` | The host is off, asleep or not reachable in the VPN. Run `devenv shell check-connectivity <host>`. |
| `the tunnel cannot reach …:443` | The host does not run the tunnel configuration yet. Deploy it as described above. |
| `lx-annotate.service … not active` | The application is stopped, often because the data volume is locked. Run `sudo luxnix-operator-storage start` on the host. |
| Keycloak rejects the login | The account lacks the role for that center. Ask the administrator; do not share accounts. |
| Pages stop loading | The tunnel closed. Close the window and start the command again. |

The profile directory holds the session cookie of the signed-in user. It is
created with mode `0700`; delete it to remove the stored session and
certificate exception for a host.
