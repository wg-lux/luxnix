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

**Prepare the study ZIP before publication.** On the authoring machine,
use a version of lx-dtypes whose `lx-dtypes-package export --help` lists
`--bundle-shipped`. For a study using `lx_examinations`, run

```bash
lx-dtypes-package check my_study --shipped
lx-dtypes-package export my_study my_study.zip --bundle-shipped
```

The host validates each ZIP in isolation. `export --shipped` omits the shipped
dependencies and causes a 409 during `install-channel` even when the exact
versions are registered; publish only `--bundle-shipped` exports. For older clients with the Python
resolver, use `export_package(config, output, input_dirs=packaged_dependency_input_dirs(config))`
from `lx_dtypes.packages`. If the incomplete ZIP was already published, bump
the study version before re-exporting and update the rollout pins. Bundling
provides files for validation. Clinical reference projection remains a separate
database step.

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
package files. The lx-terminology-editor export and the Python API
`lx_dtypes.packages.export_package` also write `lx-package.json`.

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
This example registers a separate terminology package for clinical projection
and a self-contained study package on one network. Use names and versions already published to the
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

Inspect `studyPackageRollout.clinicalReferences` and
`studyPackageRollout.importPresets` the same way when clinical reference data
or presets are imported.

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
examinations and cohorts. Network names group deployment intent.
Study ownership and evidence access continue to use the application's existing
permissions.

Installing only registers packages; it never changes the active selection or
the database by itself:

- A `report_templates` package is activated in LX-Annotate under
  _Einstellungen → Terminologie_ (select the version, then _Terminologie laden_).
  It is the only kind that is activated.
- A `study` package is never activated. Its preset (centers, labels, genders,
  examination types and examinations) reaches the database only through
  `import_study_preset`, described below.
- Cohort setup YAML (`import_study_setup`) remains an explicit application
  operation.

### Import study presets after installation

To project selected study presets on every run of the rollout unit, list them
in `importPresets`. Default: empty, nothing is imported. Each entry must also be
a network pin or a pin of an enabled feature; evaluation fails otherwise.

List the clinical reference data those presets reference in
`clinicalReferences`: exact `terminology` or `report_templates` pins whose
clinical graph (examinations, findings, indications) is projected before the
presets. Normally these are the study's `terminology_requirements` pins.
Default: empty. Shipped identities are registered by
`lx-dtypes-kb-bootstrap.service`, which the rollout unit requires; pin custom
terminology in `networks` or an enabled feature as well. Evaluation does not
check entries against the wheel catalogue; an unregistered identity fails the
unit. A non-empty list needs at least one package pin, otherwise evaluation
fails.

```yaml
group_services:
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.clinicalReferences:
    - module: lx_examinations
      version: "0.1.0"
  luxnix.lxAnnotateLocal.hub.studyPackageRollout.importPresets:
    - module: example_study
      version: "1.2.0"
```

After every `install-channel` call has succeeded, the unit runs
`lx-annotate-manage import_clinical_reference_data --module <module> --module-version <version>`
for each `clinicalReferences` entry in the listed order. Then it runs
`lx-annotate-manage import_study_preset --module <module> --module-version <version>`
for each `importPresets` entry in the listed order. Both run as the LX-Annotate
service user with the deployed runtime and environment. With either list
configured, the unit is ordered after and requires `lx-annotate-migrate.service`.
It is also ordered after `lx-annotate-load-base-data.service` but does not start
that manual unit: base-data reconciliation (`--reconcile-legacy`) stays an
explicit operator step. The clinical projection supplies its own closure,
including `lx_units`. A failed install, projection or import fails the unit;
there is no silent skip.

Clinical projection plans first. When the plan has conflicts, such as an
existing legacy row that was never imported from a package, the command reports
the plan, fails with "Clinical reference reconciliation has conflicts; no rows
were changed" and the unit stops before any preset import. The unit never
passes `--adopt-existing` or `--dry-run`. Receipts are keyed by the exact module
and version. A rerun of an already projected, unchanged identity reuses the
recorded rows and writes nothing.

Each import is one database transaction. It reuses existing rows with equal
content and rolls back the whole preset when an existing row conflicts or a
referenced finding, indication or label is missing. Restarting the unit after
success is therefore a no-op for presets already projected; after a failure,
fix the cause and restart it.

**Prerequisite:** the findings and indications that the preset's examinations
reference must already exist. List the terminology (or report-template)
package they come from in `clinicalReferences`, so the unit projects its
clinical graph first. To review the plan, or to project a package outside the
rollout, run the commands described in the endoreg-db package-kinds host guide:

```bash
lx-annotate-manage import_clinical_reference_data --module example_terms --module-version 1.0.0 --dry-run
lx-annotate-manage import_clinical_reference_data --module example_terms --module-version 1.0.0
```

For the `my_study` example on a provisioned site, use
`--module lx_examinations --module-version 0.1.0` in both commands when
that is the approved clinical release. Review the dry run before applying
it. A bundled dependency has no separate registry entry on an empty site.
There, the installed `my_study@1.0.0` also contains the clinical graph.
Use that identity for projection only if the site approves that source.
Then import the preset with the study identity in either case.

List in `clinicalReferences` the same identity these commands would use. A
study ZIP exported with `lx-dtypes-package export --bundle-shipped` bundles the
shipped terminology it requires; that is the expected input for this rollout.

The rollout unit runs this projection without `--dry-run` and never with
`--adopt-existing`. The command plans first, so a conflict fails the unit with
no rows changed. To resolve it, review the `--dry-run` output above. If the site
approves binding the equivalent legacy rows, run the one-time adoption manually,
then restart the rollout unit:

```bash
lx-annotate-manage import_clinical_reference_data --module lx_examinations --module-version 0.1.0 --adopt-existing
sudo systemctl restart lx-annotate-study-package-rollout.service
```

Adoption is recorded in the exact module and version receipt. Later unit runs
reuse the adopted rows without the flag. Run these manual commands, like the
manual preset import below, with the LX-Annotate service identity and
environment (`endoreg-service-user`, `/var/lib/lx-annotate/.env.systemd` and
the unit environment shown by
`systemctl show lx-annotate-migrate.service -p User -p Environment -p EnvironmentFiles`).

On the target host, the operator command that projects the configured presets
is a restart of the rollout unit. It repeats the idempotent installs, projects
every `clinicalReferences` entry and then imports every `importPresets` entry:

```bash
sudo systemctl restart lx-annotate-study-package-rollout.service
systemctl status lx-annotate-study-package-rollout.service
sudo journalctl --namespace=lx-annotate -u lx-annotate-study-package-rollout.service -b --no-pager
```

The underlying application command, for a registered study package that is
not configured in `importPresets`, is:

```bash
lx-annotate-manage import_study_preset --module example_study --module-version 1.2.0
```

Prefer adding the pin to `importPresets` over one-off runs, so the selection
stays reviewable in inventory.

## Install local models and lx-dtypes packages

The optional `lux-assets` helper reconciles reviewed local inputs on the
LX-Annotate host. It uses the deployed application and its service account,
mount checks, database and key delivery. It works offline after the inputs
are staged. The gs-02 channel above remains available for shared releases.
Choose one source for each module and version.

### Prepare a release

Use the service's **actual** `LX_RUNTIME_ROOT`, derived from
`services.luxnix.lxAnnotateLocal.runtime.encryptedDataDir`. EndoReg resolves
the storage and intake paths through `get_runtime_paths()`.

| Input | Staging location | Installed state |
| --- | --- | --- |
| Model weights | `weights_import`, normally `$LX_RUNTIME_ROOT/import/model_weights` | Encrypted `ModelMeta.weights` under `$LX_RUNTIME_ROOT/storage/model_weights` |
| Unpacked lx-dtypes module with its dependencies | A child directory of `LX_DTYPES_TERMINOLOGY_IMPORT_ROOT`, normally `$LX_RUNTIME_ROOT/terminology/packages` | A verified `lux-<sha256>` snapshot under the same import root, registered in `LX_DTYPES_KB_REGISTRY` |
| Public report embeddings | Existing Nix package `report-embedding-model` | Immutable `ENDOREG_REPORT_EMBEDDING_MODEL_PATH` |

Stage only approved releases in the protected, service-readable intake.
Keep weights, licence-restricted data and credentials out of Git and the
Nix store. Finish writes before publishing the input name. The model input
is a plaintext file on the encrypted volume. Remove it through the site's
authorized retention workflow after verification. Never write directly
into managed model storage. Prefer safetensors and verify publisher
provenance before approving any model, particularly pickle-based formats.

Calculate pins on the reviewed release machine before transfer. A file
digest is standard SHA-256. A directory digest includes relative names,
entry kinds and file digests in lexical walk order. Empty trees, symbolic
links and special files are rejected. File modes and modification times
are excluded. Compare independently supplied release digests when available.

```bash
nix run .#lux-assets -- digest "$WEIGHTS_FILE"
nix run .#lux-assets -- digest "$PACKAGE_DIRECTORY"
```

In the desktop wizard, **AI models** lets you browse staged weights and
run the same Go helper. You can also run
`nix run .#lux-assets -- browse-weights` with an optional absolute directory.
It lists one directory at a time, skips links and only offers nonempty
`.safetensors`, `.pt` and `.pth` files. Browsing does not load checkpoints.

Generate an inventory entry for each input. The first command expects
a directory containing the training preset example and its dependencies.
The second takes a weights file, model name, model version, model type,
label set and numeric label set version. Supply the actual training metadata.

```bash
nix run .#lux-assets -- pin "$PACKAGE_DIRECTORY" training_preset 1.0.0
nix run .#lux-assets -- pin "$WEIGHTS_FILE" "$MODEL_NAME" "$MODEL_VERSION" \
  "$MODEL_TYPE" "$LABEL_SET" "$LABEL_SET_VERSION"
```

Paste the output into the inventory under `group_services` or the host's
service mapping. Combine entries of the same kind into one list. The
helper emits YAML-compatible mappings with the input basename, version
and digest. Keep that basename on the target. Each source must be a single
path component. See `runtime.assets.models` and `runtime.assets.dtypes`
in the service's `options/runtime.nix` for the field definitions.

For a new architecture, add the reviewed `application_data` package to
`dtypes` and set `importModelCatalog: true` **on that pin only**. EndoReg's
`import_reference_catalog` reconciles AI models, label sets and their
dependencies before weight registration. Review the catalogue and its
dependency closure first. Conflicting legacy rows need independent
reconciliation. Ordinary package registration leaves database projections
and the current terminology selection unchanged.

### Override the shared study vocabulary locally

The optional `runtime.assets.studyVocabulary` pin selects one reviewed YAML
file from `runtime.terminology.importRoot` on encrypted host storage. It applies
to the shared vocabulary before study assignment. A saved cohort can then
override individual fields through `study_metadata.vocabulary`. Precedence from
lowest to highest is the packaged baseline in `lx_dtypes/data/vocabularies/form_choices/`, this
deployment file and the selected cohort. A label change preserves the stored
identifier and its other translations.

The application catalogue in
`lx_dtypes/data/reference_data/endoreg_reference` owns reference rows including
genders, annotation labels, label sets and report reader flags. The typed
`DocumentType` contract defines report identifiers. Local presentation edits
are a separate study resource so a new label does not rewrite clinical rows,
mutate a published catalogue or replace an active knowledge base. Provision
new relational identifiers through the reference import workflow first.

Use the following shape for a local file such as `site.yml`.

```yaml
schema_version: '1.0'
groups:
  document_type:
    - value: histology_draft
      de: Vorläufige Histologie
  gender:
    - value: other
      de: Divers
```

1. Review the local file. Keep it free of patient data and secrets. Use UTF-8,
   at most 1 MiB, and a regular file with no symlink components.
2. Run `nix run .#lux-assets -- pin-vocabulary ./site.yml`. Place the exact
   reviewed bytes under the same basename in the host's governed import root
   through the authorized provisioning workflow. The pin contains only the
   basename and SHA-256 digest.
3. Use the printed singleton mapping in inventory. Set
   `luxnix.lxAnnotateLocal.runtime.assets.applyOnSwitch: true` and review all
   other asset pins because this setting reconciles the complete asset plan.
   Deploy compatible LX-Annotate, EndoReg and lx-dtypes versions together.
4. On activation the asset service validates the pinned bytes with lx-dtypes
   and atomically creates a private `lux-<sha256>.yml` snapshot. The shared
   `LX_DTYPES_STUDY_VOCABULARY_PATH` selects that snapshot. Web startup requires
   successful reconciliation. Verification runs again on replay and fails if
   the installed bytes changed. Editing the input alone leaves the active
   vocabulary unchanged.
5. To replace the local defaults, review the new file and deploy its new pin.
   To restore a previous snapshot, select its reviewed pin again. Removing
   the option selects the packaged defaults on the next deployment. Retained
   snapshots remain available for rollback.

### Release public terminology across sites

Use this route for shared site defaults and additive registration of
terminology or report templates. Cohort overrides, database imports and the
active clinical bundle remain under application control.

**Enroll once.** Set `luxnix.lxAnnotateLocal.runtime.assets.fleetTerminology: true`
in the approved inventory for participating sites, render through Autoconf
and deploy with the [guarded fleet procedure](https://github.com/wg-lux/luxnix/blob/main/docs/deployment-guide.md#release-to-reachable-machines).
The corresponding Nix option is
`services.luxnix.lxAnnotateLocal.runtime.assets.fleetTerminology`.
Remove conflicting static `studyVocabulary` and `dtypes` pins in the same
review. Keep the prior inputs available for recovery. Check compatible
application versions, migrations and a working HTTPS bundles endpoint first.
Subsequent terminology releases need no system rebuild.

**Prepare public inputs.** Set `LUX_TERMINOLOGY_PUBLIC_DIR` to an absolute,
durable directory dedicated to this release. Review its entire contents
before planning. Planning copies the directory into the **world-readable
Nix store**. Exclude patient data, credentials, private or licensed material,
hidden metadata, symlinks and unrelated files. The directory must contain
at least one of the following.

- `site.yml` holds the complete site override using the schema above.
  **Omitting this file restores wheel defaults** on every target. Include
  the existing file when a package update should preserve the site wording.
- Each `module@version/` directory holds one unpacked, validated package of
  kind `terminology` or `report_templates`, including all dependencies.
  Changing bytes requires a new version. The publisher computes file and
  tree SHA-256 pins using `lux-assets`.

From the clean LuxNix root, use the normal controller login.

```bash
devenv shell luxnix-release terminology status
devenv shell luxnix-release terminology plan
devenv shell luxnix-release terminology apply <plan-sha256> --ask-sudo-password
```

Check the proposed release ID, vocabulary digest, package versions, current
clinical selection and **every** destination. Scope includes all reachable
`active_clients` with the installed helper. Offline and unenrolled sites are
skipped. A failed health probe on an enrolled site blocks the plan.
Omit the password option only with existing noninteractive remote sudo.
The reviewed digest binds the source, lock, hosts, observed registry revisions
and input pins. Apply recomputes it, retains a controller GC root, copies
the public bundle and stages verified snapshots as the application account.
A preparation failure blocks publication across the fleet.

**Verify.** Each changed site registers packages without selecting them,
checks the selected vocabulary with Django and restarts `lx-annotate.service`.
Plan for simultaneous web interruption. Already running background workers
read the selection at their next start. The helper probes
`/dtypes-api/terminology/bundles` through local HTTPS, requires the requested
identities and checks that the active selection stayed unchanged. Repeat
`status` and verify the default label and saved identifier in the UI.
Status shows the last confirmed release and live registry, without rehashing
every installed file. Successful controller receipts and the retained
`bundle` link live under `~/.local/state/luxnix/terminology/<release-id>/`.

**Recover.** A failed post-publication check restores the previous environment
and attempts a web restart. Successful registrations and peers remain intact.
Inspect `lux-terminology-job.service` in the LX-Annotate journal on failures.
Restore service health before replanning. To replay a retained release from
the same controller, review the first command's fresh plan for today's
eligible hosts and use its digest in the second.

```bash
devenv shell luxnix-release terminology rollback <release-id>
devenv shell luxnix-release terminology rollback <release-id> <plan-sha256> --ask-sudo-password
```

Replay restores site defaults and ensures prior packages are available.
It preserves newer registry entries, clinical selections and study pins.
A first release has no earlier controller receipt. Retain the original
inventory and review a compensating release if necessary.

### Publish a saved study's vocabulary to VPN peers

Local provisioning selects a host's shared baseline. Publication sends the
saved study's overrides and its identity to authenticated peers. It leaves
their deployment pins, reference catalogues, patient records and other studies
unchanged. A receiver verifies the effective vocabulary digest against its
own configuration. Reconcile any incompatible baseline first. A pending
receipt means the target still needs the matching study definition.

Both directions are disabled by default. Configure `hub.nodeProvisioning` on
each participant and review the exact `NetworkNode` keys, center ownership,
HTTPS service origins and private credential handles. Use the existing Vault
and secret provisioning workflow. The remote browser selector does not grant
publication rights.

**Sender.** Set `runtime.assets.vocabularySourceNodeKey` to the local
provisioned key. Set `runtime.assets.vocabularyTargets` to a list of permitted
peer keys or the string `allProvisioned`. The latter includes every other
provisioned site or hub with a reviewed service URL. It never discovers
machines on the network. The rendered
`LX_DTYPES_STUDY_PUBLICATION_TARGETS` pins the corresponding HTTPS origins.
A database URL change alone cannot redirect a publication. Keep the optional
API mount at `/api` or `/endoreg-api`.

The sender needs `hub.outboundTransfer.requireMtls`, `clientCertificateFile`,
`clientKeyFile`, `caFile` and `sourceNodeSecretFile`. Keep private keys and
authentication secrets outside the Nix store. Automatic media transfer can
remain disabled. After saving the study, use the publication action with an
explicit subset or leave targets unspecified for all configured eligible
peers. Check each result individually and retry unavailable targets after
restoring their connectivity.

**Receiver.** Map each trusted source node key to its exact Vault client
certificate common name in `runtime.assets.vocabularyPublishers`. Provision the
publisher's `sharedSecretFile` on its local NetworkNode. Configure narrow
`remoteAccess.restrictToVpn.allowedClientCidrs` for the expected VPN sources
and the existing `hub.transferApi` client CA, CRL URLs and independent CRL
TLS trust anchor. Keep HTTPS and mTLS required. A site may receive vocabulary
updates with the media transfer API disabled.

Only the exact POST routes `/api/media/studies/vocabulary/receive/` and
`/endoreg-api/media/studies/vocabulary/receive/` admit this traffic. Nginx
checks the certificate chain, current CRL, VPN source, and the provisioned
node-key and certificate-subject pair. Certificates must have an exact
`CN=<configured name>` subject. Django checks the trusted publisher list,
proxy verification and the source node's authentication secret. Keep the
Django listener private behind this proxy.

### Apply, verify and recover

Render and review the inventory through Autoconf. Deploy a compatible
LX-Annotate release with the reviewed configuration. The service and CLI
are installed when at least one asset is declared. A custom registry
requires an application release that exports `LX_DTYPES_KB_REGISTRY` to
Django. The helper refuses divergent runtime or registry paths.

```bash
lux-assets apply
lux-assets status
journalctl --namespace=lx-annotate -u lx-annotate-assets.service
```

`apply` requests a systemd restart and requires the normal service-management
authorization. `status` reports the last unit state. Re-run `apply` to
recheck installed content. To reconcile on boot and configuration changes,
set `luxnix.lxAnnotateLocal.runtime.assets.applyOnSwitch` to `true`.
The default is manual. No switch starts the unit with an empty plan.

Package snapshots are published by same-filesystem rename. lx-dtypes
validates each package before registry publication. Weights retain their
format suffix. EndoReg authenticates stored plaintext and the helper compares
its SHA-256 with the pin before committing the model row. Registration
does not select an active model or prove inference compatibility. Verify
the training label order and run the site's approved inference acceptance
before selecting a version. The inventory model type identifies the EndoReg
catalogue entry. Confirm the inference configuration supplies the matching
backbone and ordered labels for safetensors. EndoReg's restricted PyTorch
checkpoint loader requires PyTorch 2.6 or later. A successful registration
alone cannot verify checkpoint contents or label order.

Each registration commits separately. If a later step fails, earlier assets
remain available. An interrupted write can leave an unregistered snapshot
or an unreferenced encrypted file. Inspect these through the site's storage
reconciliation process. Never repair a published version in place or
remove a referenced snapshot. Supply a new version for changed data and
reapply. Removing a pin stops managing it and preserves historical data.

### Local acceptance

From LuxNix, set `LX`, `ENDOREG` and `DTYPES` to the three source checkouts.
The cross-repository test uses the application's isolated test settings,
temporary credentials and disposable PostgreSQL. It needs the local
compiled EndoReg extension and the LX-Annotate test environment.

```bash
nix eval --impure --json --file tests/lx-annotate/assets.nix
export LUX_ASSETS_BIN="$(nix build .#lux-assets --no-link --print-out-paths)/bin/lux-assets"
export LX_DTYPES_EXAMPLE="$DTYPES/docs/examples/dtypes_packages/training_preset"
testfile="$PWD/tests/lx-annotate/test_runtime_assets.py"
cd "$LX"
PYTHONPATH="$ENDOREG:$DTYPES" .devenv/state/venv/bin/python -m pytest \
  -c pytest.ini --noconftest -n 0 -q "$testfile"
```

## Verification

**Publisher:** `python -m pytest tests/lx-package-channel -q`

**Rollout evaluation:**
`nix eval --impure --json --expr 'import ./tests/lx-annotate/study-package-rollout.nix {}'`

**Evaluation:** `nix eval '.#nixosConfigurations.gs-02.config.system.build.toplevel.drvPath'`

**Readiness:** Activation, certificate coverage, site-node fetch with a real
hub client certificate and revoked-certificate refusal remain operator checks.
