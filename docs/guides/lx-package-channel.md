# LX package channel

**Schema version:** 1

**Owner:** LuxNix maintainers

**Canonical topic:** Static, mTLS-protected LX package channel on the central hub

**Purpose:** Offer reviewed LX packages to site nodes from gs-02 without an
application runtime, web framework or upload API.

The channel is an **additional** package source. It does not replace:

- packages shipped inside the `lx_dtypes` wheel and hydrated at startup;
- ZIP sharing: editor ZIP export, direct ZIP or folder import in LX-Annotate,
  and the public [LX Terminology package host](lx-terminology.md) on s-02.

## Package kinds

Every channel package declares exactly one `package_kind`. Kinds are distinct
packages and are never mixed in one selector:

| Kind | Content |
| --- | --- |
| `terminology` | Clinical concepts: findings, classifications, examinations, units, interventions, indications |
| `report_templates` | Report templates, sections and validators; depend on terminology |
| `study` | Study metadata, presets and analyses |
| `application_data` | EndoReg application data: labels, genders, centers, workforce, hardware |

`lx_dtypes` owns the kind contract. LX-Annotate's reporting package selector
lists only `report_templates` packages.

## Deployment

**Host:** gs-02

**Module:** `modules/nixos/services/lx-package-channel/default.nix`
(`services.luxnix.lxPackageChannel`)

**Inventory:** `ansible/inventory/host_vars/gs-02.yml`, rendered into
`systems/x86_64-linux/gs-02/default.nix` by Autoconf.

**Endpoint:** `https://gs-02.intern:9444/channel.json`

**State:** `configured_in_inventory_not_deployed`

**Listener:** Nginx binds `0.0.0.0:9444` so a late VPN interface cannot stop
Nginx (which also serves LX-Annotate). The firewall opens the port only on
`firewallInterfaces` (default `tun0`), and Nginx accepts only
`allowedClientCidrs` (default: the LuxNix VPN subnet).

**TLS:** The host's Vault PKI server certificate
(`/var/lib/luxnix-vault-pki/server.crt`), valid for `gs-02.intern`.

**Client authentication:** `ssl_verify_client on` against the hub client CA
and CRL. On gs-02 these default to the hub transfer API values
(`/var/lib/lx-annotate/hub-pki/client-ca.pem`,
`/var/lib/luxnix-hub-crl/client-crl.pem`). Every site node already holds a
hub client certificate; a revoked node cannot fetch packages.

**CRL gate:** Without `/run/luxnix-hub-crl/ready` the channel answers `503`,
matching the hub transfer API.

**Methods:** `GET` and `HEAD` only. Everything except `channel.json` and
`packages/<sha256>.zip` returns `404`; directory listing is off.

**Persistence:** `/var/lib/lx-package-channel` (root-owned, `0755`; files
`0644`). Packages are reviewed reference content, not patient data, and must
never contain patient data.

**Backup:** Copy `channel.json` and `packages/` together after
`lx-package-channel-publish verify` succeeds. Published files never change.

### Prerequisites

- gs-02 runs the hub transfer API, so the client CA, CRL refresh service and
  readiness gate exist.
- The Vault PKI server certificate covers `gs-02.intern` and site nodes trust
  its CA.
- Review the LuxNix revision, build and fleet impact through the documented
  deployment workflow before activation. The module is opt-in; only gs-02
  enables it.

## Contract `lx-package-channel/1`

```text
/var/lib/lx-package-channel/
  channel.json
  packages/<sha256-of-zip-bytes>.zip
```

`channel.json` contains exactly `schema`, `channel`, `generated_at` and
`packages`. Each entry contains exactly `name`, `version`, `package_kind`,
`sha256`, `size`, `path` (`packages/<sha256>.zip`) and `published_at`.

**Immutable identity:** `(name, version)` is published once. Identical bytes
are a no-op; different bytes are refused. Increase the version instead.

**Package manifest:** A channel package ZIP has a root `lx-package.json`
(`schema` `lx-package/1`, `name`, `version`, `package_kind`) that matches the
root `config.yaml`, either at the ZIP root or inside one enclosing folder.
Legacy ZIPs without it cannot enter the channel; share them directly.

**Limits:** 64 MiB ZIP, 256 MiB expanded, 4096 entries, 64 KiB manifests.

**Validation boundary:** The publisher checks archive safety, the manifest
and identity consistency. Complete knowledge-base and graph validation stays
with the consuming application's existing package import.

## Publication

Publication is an operator step on gs-02. The publisher uses only the Python
standard library and LuxNix's shared atomic file helpers; it writes package
files atomically without replacing them, regenerates `channel.json`
atomically under an advisory lock, and logs one JSON line per result.

```bash
sudo lx-package-channel-publish publish /path/to/dgvs_reporting-0.2.0.zip
sudo lx-package-channel-publish verify
lx-package-channel-publish list
```

`verify` fails on missing, resized, altered, leftover temporary or unlisted
package files. Obtain ZIPs from the lx-terminology-editor export or from
`lx_dtypes.packages.export_package`, both of which write `lx-package.json`.

## Consumption

Site nodes fetch `channel.json` and package files **server-side** with their
hub client certificate; the browser never contacts gs-02. The consumer
verifies `size` and `sha256` before handing the bytes to the existing
validated import, and installing stays separate from activation.

## Plan and apply a study package rollout

In LX-Annotate, open **Administration → Studienpakete im Hub-Netzwerk**.
The panel shows study packages registered on the current host and links to the
study page and the authorized ledger exchange.

Declare shared pins in the LuxNix inventory group for participating hosts.
For example, this group configures one network and installs its prerequisites
before its study package. Use names and versions already published to the
selected channel.

```yaml
group_services:
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.baseUrl: '"https://gs-02.intern:9444"'
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.networks.example-study:
    - module: example_terms
      version: "1.0.0"
    - module: example_study
      version: "1.2.0"
```

The default channel name is `gs-02`. The installation service uses the
outbound hub certificate, key and CA configured for the target host. If the CA
file is absent, the installer uses the host trust store. Use a reviewed
LX-Annotate runtime with the `install-channel` registry command.

After rendering inventory with Autoconf, inspect the resolved plan for every
target host. This evaluation reads the desired pins without contacting the
channel or mutating the registry.

```bash
nix eval --json '.#nixosConfigurations.<host>.config.services.luxnix.lxAnnotateLocal.hub.studyPackageRollout.networks'
```

Apply the reviewed configuration with `safe-switch` as described under
**Safe remote activation** in the LuxNix Deployment Guide.
By default, run `systemctl restart lx-annotate-study-package-rollout.service`
on the target after deploying the configuration. This also applies a revised
plan after an earlier successful run. When ready to include package
installation in boot and activation, set
`luxnix.lxAnnotateLocal.hub.studyPackageRollout.applyOnSwitch` to `true` in the
selected inventory group. Check the unit result and the local Administration
package list before expanding the rollout.

To apply deployed pins to reachable study sites, use the Ansible rollout in
`packages` mode under **LX-Annotate rollout to study machines** in the LuxNix
Deployment Guide.

The installer registers each unique pin through the existing channel client in
order. A failed pin stops the unit. Earlier successful registrations remain
available, and restarting the unit retries the plan safely. Removing a pin
stops requesting it and retains the installed version for historical
examinations and cohorts. Active package selection and cohort YAML imports
remain explicit application operations. Network names group deployment intent.
Study ownership and evidence access continue to use the application's existing
permissions.

## Verification

**Publisher:** `python -m pytest tests/lx-package-channel -q`

**Rollout evaluation:**
`nix eval --impure --json --expr 'import ./tests/lx-annotate/study-package-rollout.nix {}'`

**Evaluation:** `nix eval '.#nixosConfigurations.gs-02.config.system.build.toplevel.drvPath'`

**Readiness:** Activation, certificate coverage, site-node fetch with a real
hub client certificate and revoked-certificate refusal remain operator checks.
