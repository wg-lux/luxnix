# LuxNix Cheatsheet

Use the [command catalog](devenv/commands.yml) for every Devenv wrapper and
task, including risk and confirmation metadata. Use the machine-readable
[project map](luxnix.yml) for repository paths and deployment workflows.

Run repository commands from the LuxNix root unless a section explicitly says
that it is a host-local command.

## Remote host activation (safe route)

Never switch a remote host over SSH by hand. From the controller checkout:

```bash
devenv shell check-connectivity <host>
devenv shell safe-switch <host>        # detached switch, rollback unless a fresh SSH login acknowledges
```

A plain switch that would restart SSH, network, VPN or firewall units is
refused when it comes over SSH or from inside tmux/screen. `nh os switch` in a
terminal on the machine itself passes. See
docs/deployment-guide.md#safe-remote-activation.

## System switch (this machine, at the console)

Canonical (passes the connectivity guard from a local terminal):

```bash
nh os switch . --accept-flake-config
```

`sudo nixos-rebuild switch --flake .#<host>` and the `nho` alias activate
through `systemd-run`. The guard cannot see the local terminal through that,
so it refuses them when network, VPN or SSH units restart. Use `nh` above, or
`sudo luxnix-allow-connectivity-switch` first.

## Home switch

Canonical:

```bash
nh home switch
```

Alias:

```bash
nhh
```

## Garbage collection

Inspect roots first:

```bash
nix-store --gc --print-roots
# alias
inspect-gcroots
```

Keep recent rollback generations:

```bash
nix-collect-garbage --delete-older-than 30d
sudo nix-collect-garbage --delete-older-than 30d
```

Aggressive cleanup removes old rollback generations:

```bash
nix-collect-garbage -d
# alias
cleanup
```

## Nix store verification and repair

Verify before attempting repair:

```bash
nix-store --verify --check-contents
```

Only after a reported integrity failure, repair the affected store through Nix:

```bash
sudo nix-store --verify --check-contents --repair
```

## VPN client service

```bash
sudo systemctl restart openvpn-aglnet.service
sudo systemctl status openvpn-aglnet.service
```

`nixos-rebuild switch` restarts the VPN client automatically (option
`roles.aglnet.client.restartOnSwitch`, default on), so a manual restart is
only needed outside a rebuild. Because this restarts the VPN, the connectivity
guard treats every live switch as access-affecting: use `safe-switch` for
remote hosts, or `sudo luxnix-allow-connectivity-switch` at the console.

## Autoconf / generated configs

Validate centralized options without writing generated files:

```bash
devenv tasks run autoconf:check
```

Generate configurations after validation:

```bash
devenv tasks run autoconf:generate
```

Alias:

```bash
devenv shell bnsc
```

## Vault helpers

```bash
devenv shell vault-bootstrap \
  --inventory ./autoconf/inventory.yml \
  --export

devenv shell validate-admin-passwords \
  --vault-dir ~/.lxv \
  --vault-key ~/.lxv.key \
  --admin-passwords ansible/secrets/admin-passwords.yml
```

## Connectivity check

```bash
devenv shell check-connectivity <host-or-group>
```

## Ansible changes

Preview the main playbook against one explicit host or group:

```bash
devenv shell run-ansible --check --diff --limit <host-or-group>
```

After reviewing the preview, remove `--check` to apply the authorized change.
Deploy secrets separately and only with explicit authorization:

```bash
devenv shell sync-secrets --limit <host-or-group>
```

Both mutating wrappers reject an omitted or empty `--limit`. Use `--limit all`
only for a deliberate full-inventory operation.
