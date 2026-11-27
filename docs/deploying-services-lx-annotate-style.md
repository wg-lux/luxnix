# Deploying A LuxNix Service `lx-annotate`-Style

LuxNix can run a long-lived container using the same host-owned storage gate
as lx-annotate. Use `services.luxnix.protectedApps` for an application that runs
in the foreground and keeps its durable files in `/data`.

## Run an application on encrypted RAID storage

1. Select the application’s dedicated mount on the host. For boot LUKS, declare
   an encrypted filesystem, Btrfs subvolume, or bind mount in the host storage
   configuration. For the legacy layout, select a dedicated mount or bind from
   `luxnix.storage.operatorUnlocked`. Give the application UID/GID access to
   the mounted directory and keep its parent under administrator control.
   The host owns RAID assembly, member replacement, scrubs, unlock and mounts.
2. Add the following entries to the selected host’s inventory. Substitute the
   reviewed image reference including its registry manifest digest, the real
   data mount, and the numeric service identity. The image entrypoint must
   write persistent state to `/data`.

```yaml
host_services:
  luxnix.protectedApps.records.image: '"<registry>/<repository>@sha256:<manifest-digest>"'
  luxnix.protectedApps.records.dataMount: '"/srv/records"'
  luxnix.protectedApps.records.uid: 901
  luxnix.protectedApps.records.gid: 902
```

3. Use the normal Autoconf and host evaluation workflow. With the example name,
   NixOS generates `podman-records.service`. The host storage policy must be
   enabled. The service binds to its declared mount and requires a successful
   storage check before Podman starts. The container receives a nonrecursive
   writable bind at `/data`, runs with the specified UID/GID and a read-only
   root filesystem, and restarts on failure. Configure command arguments,
   environment file handles and loopback port publications through NixOS
   `virtualisation.oci-containers.containers.records` as needed. If secret
   files come from managed-secrets, order the service after their delivery
   and require that unit.
4. On a staging host, inspect `findmnt --mountpoint /srv/records` and
   `systemctl show podman-records -p Requires -p After -p BindsTo`. Verify
   that a record written through the application survives a service restart.
   In a maintenance window, exercise the storage-unavailable case and confirm
   that the application stays stopped. If the host uses operator-controlled
   startup, include the generated unit basename in its `startupServices` list.

For a multi-device Btrfs filesystem the existing storage verifier inspects
every member and rejects missing members or plaintext backing. The directory
name alone provides no evidence of encryption. Use a dedicated data mount
per application so the container cannot read sibling workloads. For Btrfs RAID,
`btrfs filesystem usage /srv/records` reports the data and metadata profiles,
and `btrfs scrub status /srv/records` reports the last scrub. For Linux MD,
inspect the active array in `/proc/mdstat` and follow the host’s recovery
procedure when a member fails. Before moving a writer, stop its web and
background units, back up its data and any external database at a consistent
point, and verify a restore using the same numeric ownership and application
keys. Start the writer only after its new mount passes the storage gate.
See the [encrypted storage contract](lx-annotate-encrypted-data.md).

Native systemd services and lx-annotate image staging can consume the same
storage boundary directly. Add each writer’s unit basename to
`luxnix.storage.operatorUnlocked.guardedServices` with its required paths.
For image staging, guard both `lx-annotate-image-prepare` and
`lx-annotate-image-web` and keep the required application preflight, secret
files and separate static directory. The staging archive hash and image
configuration ID serve a different release format from an OCI registry digest.

## Release and interpreter authority

For wheel deployments, select the release with `runtime.wheelPath` (including
the fetch hash). Its filename supplies the read-only `runtime.packageVersion`
and the shared service environment. Repo deployments derive the version from
`runtime.package`. The wheel metadata is checked before installation.
Installed runtime state must never silently select the release.

`runtime.pythonPackage` selects the interpreter and is referenced by the
system's runtime package, keeping it in the Nix closure. Under the installer
lock, an existing virtualenv is rebound to that interpreter when its target
changes or has been garbage-collected. Installed package metadata is retained
so downgrade checks still apply. Python major/minor changes fail explicitly
and require a separately provisioned, schema-compatible runtime migration.

For gc-10 recovery, build and persistently activate a reviewed configuration
whose wheel is compatible with the installed release and database. Restarting
the old booted configuration cannot select a newer release. Repository changes
alone do not repair a running host: privileged activation is still required.
Follow the [deployment guide](deployment-guide.md); do not disable downgrade
checks or delete the virtualenv to bypass them.

## Application listener port

`services.luxnix.lxAnnotateLocal.django.port` owns the application listener
port (default `8117`). The runtime and Nginx upstreams use this same value.
`roles.endoreg-client.api.port` is a compatibility alias, so setting either
name changes the same option. Use the service option for new configuration;
conflicting assignments through both names fail evaluation.

The former role default and central-hub inventory value `8118` were ignored
by the adapter. Removing that inventory value preserves the deployed default
`8117`; an explicit port assignment is now honored.

## Verify LX-Annotate Service Executables

Before deployment, build and check the configured `ExecStart` binaries without
running services (replace `<host>` with a known host, such as `gc-02`):

```bash
nix build --impure --file tests/lx-annotate/service-binaries.nix --argstr host <host> --no-link -L
```

This checks executable availability, not installed Python dependencies, database
readiness, or cleanup success. See the
[service guide](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/README.md#intake-and-manual-jobs)
for deployed-host checks and the distinction between legacy and Celery cleanup.

## What “`lx-annotate`-Style” Means

A service deployed `lx-annotate`-style follows this chain:

```text
vault-auth-setup.service
  -> managed-secrets-setup.service
    -> <service-specific secret or mount gate>
      -> <service runtime units>
```

In concrete terms:

1. LuxNix bootstraps Vault access for systemd services.
2. `managed-secrets` materializes local secret files.
3. A service-specific gate uses those files.
4. The application starts only after the gate succeeds.

For `lx-annotate`, LuxNix supplies storage guards and mount dependencies from
`luxnix.storage.operatorUnlocked`. The application consumes mounted paths; it
does not unlock devices.

## What Is Already Reusable

The following parts are already generic LuxNix building blocks:

### 1. Vault bootstrap

Use:

- `luxnix.vault.client`

This gives you:

- explicit systemd-managed Vault auth
- runtime Vault environment at `/run/luxnix/vault/vault.env`
- support for:
  - `tokenFile`
  - `approle`
  - predeclared `environmentFile`

### 2. Secret materialization

Use:

- `roles.managed-secrets.customSecrets`

This gives you:

- create-if-missing behavior
- refresh-on-boot behavior
- atomic rewrites
- consistent permissions and ownership
- service integration with `managed-secrets-setup.service`

### 3. Safety testing

Use:

- the [`nixtest` suite](https://github.com/wg-lux/luxnix/tree/main/tests/nixtest)

This already checks the common Vault and reachability contracts and should be extended whenever a new service adopts this pattern.

## What Is Still Service-Specific

The following part is not yet a generic LuxNix abstraction:

- the service-owned runtime gate

LuxNix supplies the encrypted mount gate. An application may also require:

- a decrypted data mount
- a generated TLS asset step
- a certificate fetch step
- a database credential rendering step
- a one-time bootstrap service

LuxNix does not yet provide a single generic option like:

```nix
services.<name>.vaultBackedRuntime.enable = true;
```

that would automatically create the whole chain for arbitrary services.

So the model today is:

- generic Vault bootstrap
- generic secret delivery
- service-specific runtime gate
- service-specific runtime wiring

That is good integration, but not yet full platform generalization.

## The Recommended Deployment Recipe

To deploy a new service `lx-annotate`-style, follow these steps.

### Step 1. Define a clear service boundary

Decide:

- which files or directories are sensitive
- which secrets must come from Vault
- whether the app needs a service-owned mount or unlock step
- which units must fail closed if those assets are missing

You should explicitly separate:

- code/runtime path
- data path
- secret material

`lx-annotate` does this by keeping:

- app code in the service-user-owned runtime path
- encrypted data outside the app path
- secret files in `/etc/secrets/vault`

### Step 2. Bootstrap Vault for systemd

Configure:

```nix
luxnix.vault = {
  enable = true;
  client = {
    enable = true;
    address = "https://vault.example.internal:8200";
    auth.method = "approle";
    auth.roleIdFile = /etc/secrets/vault/approle_role_id;
    auth.secretIdFile = /etc/secrets/vault/approle_secret_id;
  };
};
```

This ensures system services do not depend on an ambient shell environment.

### Step 3. Materialize node-scoped secrets through `managed-secrets`

Declare service-specific secrets as `customSecrets`.

Example:

```nix
roles.managed-secrets.customSecrets.my_service_secret = {
  path = "/etc/secrets/vault/my_service_secret";
  owner = "root";
  group = "root";
  permissions = "400";
  refreshOnBoot = true;
  description = "Vault-backed secret for my service";
  customScript = true;
  generator = ''
    VAULT_PATH="secret/data/nodes/${config.networking.hostName}/my-service"
    ${pkgs.vault}/bin/vault kv get -format=json "$VAULT_PATH" \
      | ${pkgs.jq}/bin/jq -er '.data.data.secret_field' \
      > "$TARGET_FILE"
  '';
};
```

Rules to follow:

- use `refreshOnBoot = true` for externally sourced secrets
- keep root-only permissions unless the service genuinely requires otherwise
- prefer hostname-scoped Vault paths for node-local assets

### Step 4. Create a service-specific runtime gate

This is the part `lx-annotate` adds on top of the generic stack.

For a new service, create a dedicated systemd unit that:

- runs after `managed-secrets-setup.service`
- requires `managed-secrets-setup.service`
- consumes the delivered secret files
- produces the runtime state the application needs
- fails closed if prerequisites are missing

Examples:

- write a rendered config file
- fetch a certificate bundle

For `lx-annotate`, storage gates belong to the shared LuxNix storage module.

### Step 5. Gate the application service on the runtime unit

Your runtime services should:

- `after = [ "<runtime-gate>.service" ]`
- `requires = [ "<runtime-gate>.service" ]`
- use `RequiresMountsFor` where mounted data paths are involved

This is the key fail-closed behavior:

- Vault failure blocks secret delivery
- secret delivery failure blocks the runtime gate
- runtime gate failure blocks the app

### Step 6. Propagate only the runtime contract, not raw Vault state

The application should not talk to Vault directly unless that is a deliberate design choice.

Prefer to pass in:

- local file paths
- mounted directories
- runtime environment variables that point at those files

For example, `lx-annotate` consumes:

- `LX_ANNOTATE_ENCRYPTED_DATA_DIR`
- `LX_ANNOTATE_MASTER_KEY_FILE`

It does not fetch the LUKS key from Vault itself.

That separation keeps the application simpler and keeps Vault trust concentrated in the system layer.

## Minimal Template

This is the smallest useful mental template for a new service:

```nix
{
  luxnix.vault = {
    enable = true;
    client = {
      enable = true;
      address = "https://vault.example.internal:8200";
      auth.method = "approle";
      auth.roleIdFile = /etc/secrets/vault/approle_role_id;
      auth.secretIdFile = /etc/secrets/vault/approle_secret_id;
    };
  };

  roles.managed-secrets.customSecrets.my_service_secret = {
    path = "/etc/secrets/vault/my_service_secret";
    owner = "root";
    group = "root";
    permissions = "400";
    refreshOnBoot = true;
    description = "Vault-backed secret for my service";
    customScript = true;
    generator = ''
      ${pkgs.vault}/bin/vault kv get -field=secret_field \
        secret/data/nodes/${config.networking.hostName}/my-service \
        > "$TARGET_FILE"
    '';
  };

  systemd.services.my-service-runtime-gate = {
    after = [ "managed-secrets-setup.service" ];
    requires = [ "managed-secrets-setup.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "/path/to/runtime-gate-script";
      RemainAfterExit = true;
    };
  };

  systemd.services.my-service = {
    after = [ "my-service-runtime-gate.service" ];
    requires = [ "my-service-runtime-gate.service" ];
    serviceConfig = {
      ExecStart = "/path/to/my-service";
    };
  };
}
```

## Safety Rules

If you want a new service to be truly `lx-annotate`-style, keep these rules:

### 1. Do not rely on ambient Vault access

Use `luxnix.vault.client` and systemd ordering.

### 2. Do not let the app start before secrets are materialized

Use `after` and `requires`.

### 3. Do not expose raw Vault secrets to the application unless necessary

Prefer local files or runtime gates.

### 4. Do not widen secret permissions casually

Start with:

- `root:root`
- `0400`

and only relax if a real runtime need exists.

### 5. Keep node-local assets hostname-scoped

Use a path template like:

```text
secret/data/nodes/{hostname}/my-service
```

### 6. Add `nixtest` coverage when you add a new service

At minimum, add:

- source-contract tests for secret delivery and service ordering
- reachability tests if boot failure could affect administrative access

## When To Generalize Further

If multiple LuxNix services start repeating the same structure, the next platform step would be to extract a reusable abstraction for:

- Vault-backed hostname-scoped custom secrets
- service-owned runtime gates
- standardized service dependency wiring
- standard `nixtest` fixture patterns

That would turn the current pattern from:

- “well integrated around `lx-annotate`”

into:

- “the standard LuxNix way to deploy secure Vault-backed services”

We are not fully there yet, but `lx-annotate` is now the reference implementation.

## Related Docs

- [lx-annotate Encrypted Data](lx-annotate-encrypted-data.md)
- [Nixtest Safety Suite](testing-nixtests.md)
- [Managed Secrets Role](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/roles/managed-secrets/README.md)
- [lx-annotate Service Module](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/README.md)

## Firefox trust for local LX-Annotate HTTPS

`lxSsl` generates a separate self-signed certificate on each machine. Firefox
must trust that actual certificate; the historical certificate under
`modules/home/browsers/certificates/` does not match a fresh deployment.
The Home Manager Firefox module now imports the root-owned public copy at
`/run/lx-annotate-ssl/lx-annotate-selfsigned.crt` through
`Certificates.Install`. This is the [Mozilla-supported certificate policy](https://firefox-admin-docs.mozilla.org/reference/policies/certificates/);
`ImportEnterpriseRoots` alone does not provide this trust on Linux.
The private key remains in the restricted server directory.

The generated server certificate explicitly uses `CA:FALSE` and `serverAuth`.
Older certificates marked `CA:TRUE` cause Firefox's
`MOZILLA_PKIX_ERROR_CA_CERT_USED_AS_END_ENTITY`. The generator replaces these
on its next start, even if their hostname and expiry are otherwise valid.
Activate the corrected service configuration through the reviewed deployment
workflow, then fully restart Firefox to import the replacement public certificate.

Deploy the updated Home Manager configuration as well as the service's NixOS
configuration using the normal reviewed deployment workflow. Once
`generate-lx-ssl.service` and Nginx have started, fully quit and reopen Firefox.
In `about:policies`, check that `Certificates.Install` names the runtime path
and that there is no certificate import error. Open `https://lx-annotate.local`
and verify there is no certificate warning or saved security exception.
After certificate regeneration, restart Firefox to import the new certificate.
Previously imported certificates can remain in the profile: remove obsolete
LX-Annotate authorities and old site exceptions in Firefox's certificate manager.
“No ownership information” is normal for this certificate and does not itself
indicate a broken TLS connection.

`browsers.firefox.certificateFiles` controls the Home Manager trust list. Set
it to `[]` on machines without `lxSsl`; when overriding
`django.sslCertificatePath` and `django.sslKeyPath`, set it to the actual
issuer's public CA certificate path instead (or `[]` for a publicly trusted
issuer). For a browser on another machine, provision the server's public
certificate through a trusted channel and configure its local path; the
browser machine's own generated certificate cannot authenticate another host.
Never distribute a private key or disable certificate validation. Importing a
certificate as an authority grants CA trust within that Firefox profile; only
use certificates controlled by the trusted deployment administrator.
