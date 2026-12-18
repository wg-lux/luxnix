# Deploying A LuxNix Service `lx-annotate`-Style

## Choose an application

| Goal | Where to start |
| --- | --- |
| Install LX-Annotate at a study site | Start with [required root encryption](getting-started.md#choose-a-root-encryption-workflow). For new installations choose **study-client** in the [installation guide](getting-started.md#continue-a-fresh-installation). This role includes Nginx. |
| Add a foreground container to a registered machine | [Use the container wizard](#add-a-container-application). Choose local access, HTTPS or no published port. |
| Put Nginx in front of an HTTP service that already runs on the host | [Proxy an existing HTTP listener](#proxy-an-existing-http-listener). |
| Test a packaged LX-Annotate image on an isolated machine | Use [CPU image staging](#lx-annotate-image-staging). |

### LX-Annotate on a study workstation

**Before clinical use, verify LUKS2 root encryption.** Run
`devenv shell luxnix setup` on the installed target after a cold boot and
choose **2**. If the check fails, [resolve the storage issue](lx-annotate-encrypted-data.md#check-storage)
before starting clinical work.

Select the approved receiver and center in the [study checklist](getting-started.md#study-client).
The role configures Django and its Nginx virtual host together. Avoid creating
another proxy or container for that name. The default browser URL is
`https://lx-annotate.local/`. Nginx connects to the [local application port](#application-listener-port).

Before deployment, verify the site hostname, certificate trust, allowed hosts,
CSRF origins and Keycloak redirect URI agree. Complete the
[credential checklist](machine-secrets-checklist.md) and
[check the executables](#verify-lx-annotate-service-executables).
After activation, check `systemctl is-active lx-annotate-boot.service nginx.service`
for wheel deployments. Open the configured HTTPS URL and verify personal login.
For remote access use the [scoped SSH tunnel](lx-annotate-remote-tunnel.md).

## Add a container application

From the controller checkout run

```bash
devenv shell luxnix wizard
```

Choose **1 Edit an existing machine → hostname → 5 Add a container application**.
A newly registered host is available once you apply its inventory draft.
In the desktop wizard, start with **Edit inventory**. Type `:q` to cancel.
If the host has no dedicated application mount yet, [prepare storage](#prepare-application-storage)
before adding the app.

1. Choose a short name such as `records`. Supply the reviewed registry image
   as `registry/repository@sha256:…` using its full 64-character manifest
   digest. Remove any tag. Keep registry credentials out of the image name.
2. Enter a dedicated mount
   and the numeric UID and GID that can write there. The image must run in
   the foreground with a read-only root and keep durable files in `/data`.
   The wizard neither creates the mount nor changes ownership.
3. Choose how to reach the app.

   | Choice | What to enter | Result |
   | --- | --- | --- |
   | **1 No published port** | Press Enter | Background jobs or workers with no published listener |
   | **2 Local HTTP** | Container port and free host port | A loopback listener for local clients or a separate host proxy |
   | **3 Nginx HTTPS** | Same ports, DNS name, certificate chain path and private key path | A host Nginx site with HTTPS redirect and WebSockets |

   For example, if the app listens on `0.0.0.0:8080` **inside** the container,
   choose `8080` then `8100`. Podman publishes `127.0.0.1:8100` on the host.
   The wizard uses that same port for the Nginx upstream. Local users can
   reach the backend directly. Retain application authentication.

4. For HTTPS, provision the certificate and key on the target before activation.
   Enter paths only. Confirm DNS, access policy, firewall rules and any existing
   sites on ports 80 and 443. Enabling Nginx can expose the app through already
   open ports. The wizard adds no firewall rule, login policy or certificate issuer.
5. Review the diff for `ansible/inventory/host_vars/<host>.yml`. Approve the local
   edit, then the separate Autoconf prompt. Review all generated changes.
   [Evaluate and build the host](getting-started.md#manual-preflight) and follow
   the [deployment guide](deployment-guide.md#safe-remote-activation).
   For a fresh host, resume installation by name. To change an existing app,
   choose **Edit host YAML**.

### Verify the application

After activation, substitute your name, mount, ports and hostname in these
checks on the target. For a worker, skip HTTP and Nginx. For local HTTP,
skip the final two commands.

```bash
findmnt --mountpoint /srv/records
systemctl status luxnix-storage-check-podman-records.service podman-records.service
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8100/
systemctl is-active nginx.service
curl --resolve records.test:443:127.0.0.1 -sS -o /dev/null -w '%{http_code}\n' https://records.test/
```

Check for the expected response, such as a login redirect. If local HTTP fails,
check the service journal, image pull, mount permissions and in-container bind
address. For a 502, compare the Nginx upstream with the published host port.
For a TLS error, verify the hostname, certificate chain and trusted CA.
The build checks Nginx syntax using temporary certificates. Check the real
certificate separately. Verify intended access from an authorized client.

## Prepare application storage

A single encrypted system disk also works. Use a dedicated filesystem,
Btrfs subvolume or bind mount declared in the host's `fileSystems`.
For a new array, see [Storage arrays](storage-arrays.md). The storage policy
must be enabled. Check ownership on the mounted filesystem and keep its parent
under administrator control.

### Fresh single-disk installation

For a **new** host using the wizard's standard `fresh-layout.nix`, first
register it and declare the system disk. Before installation, use **Edit host YAML**
to merge the following under `host_nixos`. The installer creates a separate
Btrfs subvolume on `cryptroot`. The tmpfiles rule sets its owner and permissions
on boot. Use an unused subvolume name and mountpoint. Replace both numeric
IDs with the approved application IDs and reuse those IDs in the wizard.

```yaml
host_nixos:
  disko.devices.disk.system.content.partitions.root.content.content.subvolumes.records: >-
    { mountpoint = "/srv/records"; mountOptions = [ "compress=zstd" "noatime" ]; }
  systemd.tmpfiles.rules: '[ "d /srv/records 0750 901 902 -" ]'
```

This example changes ownership of the mount directory. Keep it off existing
data. On an installed machine, use a previously provisioned dedicated mount.
Editing a Disko declaration does not create a subvolume on an installed disk.

### Manual alternative to the container wizard

For manual setup, merge the relevant lines into the existing `host_services`
mapping. Replace all example values. Omit the final three lines for local HTTP,
or omit both HTTP and proxy settings for a worker.

```yaml
host_services:
  luxnix.protectedApps.records.image: '"<registry>/<repository>@sha256:<manifest-digest>"'
  luxnix.protectedApps.records.dataMount: '"/srv/records"'
  luxnix.protectedApps.records.uid: 901
  luxnix.protectedApps.records.gid: 902
  luxnix.protectedApps.records.http.containerPort: 8080
  luxnix.protectedApps.records.http.hostPort: 8100
  'luxnix.nginxProxies."records.test".port': 8100
  'luxnix.nginxProxies."records.test".sslCertificate': '"/run/tls/chain.pem"'
  'luxnix.nginxProxies."records.test".sslCertificateKey': '"/run/tls/key.pem"'
```

`podman-records.service` depends on the mount and receives a nonrecursive
writable bind at `/data`. On boot LUKS, the independent storage check is
**advisory**. A failed check can coexist with a running application. Verify
encryption and mount identity before storing sensitive data. Test persistence
across a restart on a staging machine. If startup is operator-controlled,
include the unit basename in `startupServices`.

For extra command arguments or environment file paths, use NixOS
`virtualisation.oci-containers.containers.records`. If files come from
managed-secrets, order the application after their delivery and require the
delivery unit. Keep secret values outside inventory and the Nix store.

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

## LX-Annotate image staging

The [staging module](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/image-staging.nix)
is an explicit opt-in for standalone CPU tests on x86_64 Linux.
It cannot coexist with the regular LX-Annotate service. Review the
[evaluation example](https://github.com/wg-lux/luxnix/blob/main/tests/lx-annotate/image-staging.nix)
for the option names. Its test archive and preflight cannot run a real deployment.

Supply a verified image archive, existing service identities, isolated encrypted
data, a separate public static directory, a real storage preflight and runtime
secret file handles. The staging web service uses host networking and listens on
`127.0.0.1:8118` by default. If using a [host proxy](#proxy-an-existing-http-listener),
use the staging port and serve only the separate public static directory.
Keep patient data out of staging.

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

## Select an LX-Annotate role and install features

On an enabled LX-Annotate host, set one inventory value under `host_services`.

```yaml
host_services:
  luxnix.lxAnnotateLocal.hub.state: '"site_node"'
```

Choose `site_node` for a site, `central_hub` for the central server, or
`standalone` for an isolated test deployment. The selector sets both
`hub.enable` and `runtime.deploymentRole`. Omit it to preserve the existing
settings. Remove conflicting role settings before switching. Inbound transfer,
outbound transfer, provisioning and backup keep their own enable switches.
Central hosts retain the secure transport and mTLS requirements.

Define named study features in group inventory and enable selected bundles
per host. This example uses the [package channel guide](guides/lx-package-channel.md)
pins. Replace them with versions published to your channel and list
dependencies first.

```yaml
group_services:
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.baseUrl: '"https://gs-02.intern:9444"'
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.features.reports.packages:
    - module: example_terms
      version: "1.0.0"
    - module: example_study
      version: "1.2.0"

host_services:
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.features.reports.enable: "true"
```

The installer reads `networks` first, then enabled features in name order,
keeping the first occurrence of each identical pin. Disabling a feature
stops requesting it and leaves installed packages in place. The wheel stays
unchanged. Configure the HTTPS `baseUrl` and outbound client certificate and
key paths as for network packages. The existing
`lx-annotate-study-package-rollout.service` is manual unless
`applyOnSwitch` is true. An empty plan creates no unit.

## Compose native application services

Select just the units your application needs. A worker host can omit nginx
and Beat. A proxy host can omit `nativeApps` entirely. An installer needs no
Celery configuration.

### Start with one worker

The following inventory example assumes a deployed application with an
existing `reports` account, Python environment, and broker configuration.
Use the real paths and queue names for the target host. Put shared values
under `group_services` and host-specific choices under `host_services`.

```yaml
host_services:
  luxnix.nativeApps.reports.user: '"reports"'
  luxnix.nativeApps.reports.workingDirectory: '"/srv/reports"'
  luxnix.nativeApps.reports.environmentFile: '"/run/keys/reports"'
  luxnix.nativeApps.reports.celery.executable: '"/srv/reports/bin/celery"'
  luxnix.nativeApps.reports.celery.application: '"reports:app"'
  luxnix.nativeApps.reports.celery.workers.ingest.queues: '[ "incoming" "retry" ]'
  luxnix.nativeApps.reports.celery.workers.ingest.concurrency: 2
```

This creates `reports.celery-worker.ingest.service`. Names for applications,
workers and jobs start with a lowercase letter or digit and may also contain
underscores and hyphens. Dots separate the components of a unit name.

All units in the same app use the non-root account and its primary group.
They run with `NoNewPrivileges` and a private temporary directory. The working
directory and environment file are optional. If supplied, both must exist
when the service starts. Provide secret values through the host's existing
runtime secret delivery. Use `requires` for external units that must start
first, such as a local broker or secret provisioner. The module adds both
`Requires` and `After`. The host owns storage guards and account creation.

### Match limits to the host

Keep the application under `group_services` and set limits per machine under
`host_services`. Unset limits leave the systemd defaults in place.

```yaml
host_services:
  luxnix.nativeApps.reports.resources.memoryMax: '"2G"'
  luxnix.nativeApps.reports.celery.workers.ingest.concurrency: 4
  luxnix.nativeApps.reports.celery.workers.ingest.resources.memoryMax: '"8G"'
  luxnix.nativeApps.reports.celery.workers.ingest.resources.cpuQuota: '"400%"'
```

`resources` accepts `memoryHigh`, `memoryMax`, `cpuQuota`, `cpuWeight` and
`ioWeight`. Application limits apply to each unit separately, not to their
total. A worker value replaces the application value for the same setting.
For `protectedApps`, set `memoryMax` (for example `"2g"`) and `cpus` on the
application. Podman enforces these on the container.

### Add a scheduler, manual worker or installer

Merge the desired keys into the same inventory mapping.

```yaml
luxnix.nativeApps.reports.celery.beat.enable: "true"
luxnix.nativeApps.reports.celery.workers.archive.queues: '[ "archive" ]'
luxnix.nativeApps.reports.celery.workers.archive.startAtBoot: "false"
luxnix.nativeApps.reports.installJobs.index.executable: '"/srv/reports/bin/install-index"'
```

| Generated unit | Activation and state |
| --- | --- |
| `reports.celery-worker.ingest.service` | Starts at boot and restarts on failure. Default concurrency is one and prefetch is one. |
| `reports.celery-worker.archive.service` | Manual. No boot target or automatic restart. |
| `reports.celery-beat.service` | Opt-in. Keeps its schedule in `/var/lib/reports.celery-beat/schedule`. Enable one scheduler per schedule across the fleet. |
| `reports.install.index.service` | Manual oneshot with a 15-minute timeout. Remains active after success. Restart to run again. |

Each worker must list at least one distinct queue. Optional positive limits
are `maxTasksPerChild`, `taskSoftTimeLimitSeconds` and
`taskHardTimeLimitSeconds`. The soft limit must be lower than the hard limit.

Use an executable script for an installer that needs arguments. Set
`installJobs.index.applyOnSwitch` only for repeatable jobs that should run
at boot and when their unit changes. In a Nix module, use `restartTriggers`
for additional package inputs. Workers and installers start independently.
A job required before startup needs explicit systemd ordering on its consumers.

### Proxy an existing HTTP listener

The quoted hostname is one Nix attribute. This independent example requires
a listener on `127.0.0.1:8100` and a provisioned TLS certificate and key.

```yaml
host_services:
  'luxnix.nginxProxies."reports.test".port': 8100
  'luxnix.nginxProxies."reports.test".sslCertificate': '"/run/tls/chain.pem"'
  'luxnix.nginxProxies."reports.test".sslCertificateKey': '"/run/tls/key.pem"'
```

Adding a proxy enables nginx, its recommended TLS and proxy settings, HTTPS
redirection and WebSockets on `/`. Review other nginx sites on the same host
before enabling global settings. This option creates no firewall rules or
authentication policy. Configure those separately before exposing an application.
The key and application environment file must remain outside the Nix store.

### Verify locally

Run `nix eval --offline --impure --json --file tests/native-apps.nix` with
the locked nixpkgs input cached. It evaluates real NixOS units and checks
invalid inputs without starting services. For inventory changes follow the
[Autoconf workflow](autoconf.md), then evaluate the target host and
inspect its generated systemd units and virtual hosts before activation.

### Optional Kubernetes processing for a shared site

A server can take a single task from the same Celery queue as a workstation.
Use only nodes authorized for the same site, release, broker with verified TLS,
database, encrypted shared media and master key. A reachable server alone
does not qualify. Independent site databases and media stores cannot share
these workers. Keep Kubernetes credentials off workstations.

Render an optional server CronJob locally with
`python kubernetes/lx-annotate/offload.py pipeline`. The other choices are
`inference` and `training`. Review the output separately from the base
Kustomization. Verify the release image supports Python, Celery prefork and
the selected workload, complete bootstrap, and validate the shared storage and
broker gates before activation. The repository's sample transport confirmation
is false. Verify the actual transport before changing it.

Jobs require a node labeled `luxnix.org/compute=server`. Training also needs
`luxnix.org/training=dedicated`, the NVIDIA device plugin, a CUDA-capable
image and one free GPU. Reserve those nodes for training. CPU requests favor
the web and media proxy, then imports, inference and finally training. Check
node capacity against the requests before scheduling. GPU allocation lasts
for the pod lifetime.

Each enabled pool checks once a minute with no overlapping Jobs. After
bootstrap a worker listens for 15 seconds, deselects the queue on its first
delivery and exits after Celery finishes that delivery. An empty poll exits
cleanly. Keep local consumers for continued processing when the server is
offline. Existing Deployments are independent consumers, so account for their
replicas when sizing capacity. A server may lose the race to a local worker.
Never resubmit on a timeout. Broker redelivery and task retries remain possible,
so verify idempotence and recovery with synthetic work before using clinical
queues. To withdraw capacity, suspend the CronJob and let active Jobs drain.
