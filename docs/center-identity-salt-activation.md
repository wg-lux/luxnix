# Center identity salt activation

This runbook activates a shared identity salt for every machine of one center.
It applies to any center key. Currently `university_hospital_wuerzburg` (gc-02,
gc-06, gc-09, gc-10) is the only opted-in center. All commands need an operator
who is authorized for the named host; remote or secret state changes are marked.

Never print salt values. The commands below show metadata, manifests (paths
only) and SHA-256 receipts, which are public admission pins.

## Variables

Set these in every shell used below. Replace the example values; never run a
literal placeholder.

```bash
CENTER=university_hospital_wuerzburg   # roles.endoreg-client.defaultCenterKey
SITE=gc-09                             # one host of that center
SITE_POLICY="lx-hub-site-$(printf '%s' "$SITE.intern" | tr '.-' '__')"
KV=lx-hub-secrets                      # luxnix.vault.*.hubPki.kvMountPath
```

The center key must match `[A-Za-z0-9][A-Za-z0-9_-]*` (at most 128 characters).
To list a center's hosts from the flake:

```bash
for h in $(nix eval --json '.#nixosConfigurations' --apply builtins.attrNames | jq -r '.[]'); do
  nix eval --raw ".#nixosConfigurations.$h.config.roles.endoreg-client.defaultCenterKey" 2>/dev/null \
    | grep -qx "$CENTER" && echo "$h"
done
```

## How a host gets its salt

No operator decides this, and nobody setting up a machine is asked about it. LX-Annotate's
salt unit always leaves a working keyring:

| Situation | What the host does |
| --- | --- |
| No usable salt, or only `default_salt` | Creates a random salt that only this host holds; `default_salt` stays a reader |
| A copy is missing | Restores it from any surviving copy |
| Copies disagree | Keeps the copy matching a receipt, otherwise the deployed one |
| An active center salt | Keeps it for good, whatever the inventory or Vault says |
| Configured for a center, not delivered yet | Uses its own salt until Vault can deliver the center salt |

Anything unusable is kept under a `.superseded-<id>` name rather than deleted, and the
journal names the file, never a value. During migration, the guided command restores any
salt file that custody still holds before the host could replace it.

A new salt cannot read records hashed with a salt that is truly gone, so those no longer
match their patients; the superseded files are what recovery would start from. The one
thing that still stops the unit is storage that is not encrypted, because a salt is never
written to plaintext.

The hub must not be able to reverse the pseudonyms it receives, and a center salt held in
gs-02's Vault would let its operator do that. Prefer the host's own salt. Whether a host
uses a center is an administrator's inventory setting (`centerIdentitySalt`), and machines
of a center then share patient identities. The rest of this page applies only to those.

## Opting a center in

Both sides are inventory changes, followed by `devenv tasks run autoconf:generate`:

1. `ansible/inventory/host_vars/gs-02.yml`: add the key to
   `vault.server.hubPki.sharedIdentityCenters`. Every site of the center must be in
   gs-02's `luxnix.lxAnnotateLocal.hub.nodeProvisioning.nodes` with
   `centerKey = "<center>"`, otherwise reconciliation grants nothing.
2. For each site of the center: set `endoreg_client.defaultCenterKey` to the key,
   `luxnix.lxAnnotateLocal.django.centerIdentitySalt: "true"` under
   `host_services`, and `vault.client.auth.deferUntilProvisioned: "false"` under
   `host_luxnix`. Evaluation fails if the host's Vault enrollment is deferred.

## What the configuration does

| Side | Behavior |
| --- | --- |
| gs-02 (Vault custodian) | Reconciling a site of a listed center creates `$KV/centers/$CENTER/identity` once with compare-and-set (`salt` field, 64 hex characters) and grants that site read access to this one path. |
| Center site | `managed-secrets-setup` waits for `vault-auth-setup`, fetches the salt into root-only `/etc/secrets/vault/lx_annotate_center_${CENTER}_identity`, then `lx-annotate-identity-salts.service` enrolls it. |

The provisioner (`scripts/provision-identity-salts.py`) never rewrites a salt file:

1. The established machine salt stays at `/etc/secrets/vault/lx_annotate_identity_active`
   with its recovery copies `active.salt` and receipts `enrolled` in
   `/var/lib/lx-annotate-identity-salts/` and `<data>/.identity-salt-recovery/`.
2. The center salt is written as a new generation,
   `/etc/secrets/vault/lx_annotate_identity_center_${CENTER}`, plus
   `center-${CENTER}.salt` and `center-${CENTER}.enrolled` in both recovery
   directories.
3. Only after all of these are durable is the keyring manifest
   `/etc/secrets/vault/lx_annotate_identity_keyring.yml` atomically switched. For
   `CENTER=university_hospital_wuerzburg` it reads:

   ```yaml
   active: /etc/secrets/vault/lx_annotate_identity_center_university_hospital_wuerzburg
   allow_legacy_default_salt: true
   center_id: university_hospital_wuerzburg
   generation: 1
   retiring:
   - /etc/secrets/vault/lx_annotate_identity_active          # previous machine salt
   - /etc/secrets/vault/lx_annotate_identity_legacy_default  # default_salt
   schema_version: 1
   ```

   A host without a previous machine salt has only the `default_salt` entry under
   `retiring`.

New identities and new hub pseudonyms use the center salt. The machine salt and
`default_salt` stay as read-only retiring readers for existing hashes.

The established copies win over Vault, and a missing Vault source never stops the
host; see [How a host gets its salt](#how-a-host-gets-its-salt).

## 1. Before deployment

- Every site of the center must be Vault-enrolled.
- Back up `/etc/secrets/vault/` and `/var/lib/lx-annotate-identity-salts/` on each
  site to protected storage, following the host backup procedure. These hold the
  only copies of each machine salt. The center salt is the only one that Vault can
  resupply.
- Record the outbound transfer state of each site (see *Hub records* below)
  before activation.
- Run the local checks:

  ```bash
  python -m pytest -q tests/lx-annotate/test_identity_salt_provisioning.py \
    tests/lx-annotate/test_identity_salt_enrollment.py
  nix eval '.#nixosConfigurations.gs-02.config.system.build.toplevel.drvPath'
  nix eval ".#nixosConfigurations.$SITE.config.system.build.toplevel.drvPath"
  ```

## 2. gs-02 first

1. Deploy the reviewed revision on gs-02 with the documented
   `rebuild-host-switch` workflow ([Deployment](deployment-guide.md)). This
   installs the reconcile tool that knows the center list.
2. Create the center salt and grant the site policies. Run the documented
   enrollment wrapper from the controller. It prompts once for the Vault
   enrollment token and once for the shared sudo password, then reconciles every
   reachable configured site in one run. This changes Vault and site state:

   ```bash
   devenv shell enroll-reachable-hub-sites --ask-become-pass
   ```

   The first reconciled site of the center creates the salt. Later sites only
   reuse it and add the read grant to their own policy. Existing site tokens pick
   up the grant immediately, because Vault resolves policies by name. The wrapper
   reports unreachable sites; rerun it once they are online. If the sites use
   different sudo passwords, use `--ask-sudo-password` instead. To limit the run
   to one site, add `--site "$SITE"`.
3. Verify on gs-02, without reading the value. Use a short-lived administrative
   token, as in [Machine Enrollment](vault-hub-machine-enrollment.md):

   ```bash
   vault kv metadata get "$KV/centers/$CENTER/identity"
   # Expect: current_version 1, no deletion time.
   vault policy read "$SITE_POLICY" | grep -A2 'centers/'
   # Expect: only data/centers/$CENTER/identity with ["read"].
   ```

   A site of another center, or of a center that has not opted in, must show no
   `centers/` path, or only its own center. `current_version` must stay `1`. A
   higher version means the salt was replaced outside this workflow. Stop:
   enrolled sites will refuse it.

## 3. Center sites, one at a time

1. `devenv shell check-connectivity "$SITE"`, then deploy with `rebuild-host-switch`
   (remote state).
2. On the site, check the startup chain:

   ```bash
   sudo systemctl status vault-auth-setup.service managed-secrets-setup.service \
     lx-annotate-identity-salts.service lx-annotate-runtime-env.service lx-annotate.service
   sudo journalctl -u managed-secrets-setup.service -u lx-annotate-identity-salts.service -b --no-pager
   ```

3. Check the switch, which displays only paths and fingerprints:

   ```bash
   sudo cat /etc/secrets/vault/lx_annotate_identity_keyring.yml
   sudo sh -c "stat -c '%a %U:%G %n' /etc/secrets/vault/lx_annotate_identity_*"
   sudo cat "/var/lib/lx-annotate-identity-salts/center-$CENTER.enrolled"
   ```

   The center receipt must be identical on every site of the center; that proves
   they share one salt. The machine receipt (`enrolled`) must be unchanged and
   differ per site.
4. Then move to the next site.

## 4. Identity migration of existing records

Enrollment supplies the keyring. Migration checks existing identities against its
readers and moves verified groups to the active generation, preserving primary keys.
The migration timer runs about ten minutes after boot and hourly thereafter.
Its `--apply --allow-partial` mode can commit verified groups even when the unit
fails. A running web service or successful Vault login says nothing about completion.

### Diagnose the latest attempt

Run locally on each host. The default journal shows systemd failures. The
`lx-annotate` namespace contains the application result. Extract only aggregate
counts from the latest invocation before sharing diagnostics.

```bash
unit=lx-annotate-identity-salt-migration.service
sudo systemctl list-timers lx-annotate-identity-salt-migration.timer
sudo systemctl show "$unit" -p Result -p ExecMainExitTimestamp
sudo journalctl --namespace=lx-annotate -b -u "$unit" -I -o cat --no-pager |
  grep -Eo '"(applied|rolled_back|patient_groups|metadata_rows|blocked_groups|pending_examiners|examiner_failures)" *: *(true|false|[0-9]+)'
```

No summary means completion is unverified. Check the unit dependencies, private
file permissions and both journals locally. Keep record identifiers and raw logs
inside the protected environment.

| Finding | Action |
| --- | --- |
| Incomplete source identity | Obtain the original evidence from the authorized source. Leave erased or placeholder records blocked until reviewed. |
| Persisted evidence does not authenticate the mapping | Verify center ownership, original inputs, linked examinations and retained generations. Stop on conflicts. |
| Pending examiners | Obtain separately reviewed examiner mappings, even when all patient groups passed. |
| Examiner failures | Reconcile the supplied evidence with the existing examiner and center before retrying. |

Check backend compatibility before requesting new source data. The original
`patient-identity-v1` writer encoded the center primary key as a JSON number.
A reader that only handles the string representation can reject a valid
historical fingerprint. The error alone cannot distinguish this case from
tampering. Require a verified legacy patient hash, a consistent salt generation
and a matching historical fingerprint in the backend. Use a reviewed release
and repeat the preview. Never clear a fingerprint or edit hashes in SQL.

### Preview reviewed evidence before applying

1. On a generation with the preview unit, set
   `services.luxnix.lxAnnotateLocal.django.automaticIdentitySaltMigration = false`
   before staging evidence. Verify the apply timer and service are inactive.
   This prevents an hourly run from consuming the file before review.
2. Configure `django.identitySaltMigrationReviewFile` under the same prefix with
   an absolute path on encrypted storage. Use a regular file owned by the service
   account, mode 0600. Keep it out of Git, inventory and the Nix store.
   Use the installed backend's validated YAML schema. The required `identities`
   list uses `sensitive_meta_id`, `first_name`, `last_name`, `dob` and, where needed,
   `examination_date`. The optional `examiners` list uses `examiner_id`, `first_name`
   and `last_name`. Both require `reviewed_by` and `review_reference` per entry.
   IDs are local to the database. Never reuse another host's file.
3. Run `sudo systemctl start lx-annotate-identity-salt-preview.service` and repeat
   the diagnostic block with `unit=lx-annotate-identity-salt-preview.service`.
   Preview has no timer and omits both write flags. Expect `applied=false`.
   Missing, invalid or incomplete evidence fails the unit. Do not retry with
   invented values or a replacement salt.
4. After authorization, re-enable automatic migration with the reviewed file
   unchanged. Allow the timer to run or start the migration service once.
   Confirm a fresh successful result with zero blocked groups, pending examiners
   and examiner failures. Preview again to verify no remaining eligible rows.
   Preserve retiring readers until replica and historical reference checks pass.

See [reviewed salt migration](database-ownership.md#reviewed-salt-migration-on-gc-02)
for the ownership contract.

## Recovering old videos and records

**On the site.** Old videos need no recovery step. The center salt does not
touch:

- Media encryption: the media master key is unchanged.
- Video content hashes: `raw_video_hash` is unsalted.
- Database foreign keys from videos to patients and examinations.

Historical patient hashes resolve through the retiring machine salt and
`default_salt`. The migration then moves verified groups to the center salt.

If salt files are damaged or lost:

| Situation | Recovery |
| --- | --- |
| One of the three copies of a generation is missing | `sudo systemctl start lx-annotate-identity-salts.service` restores it from the others. |
| Deployed center salt and both recovery copies lost | The host re-enrolls the salt from Vault, or uses its own until Vault can deliver it. |
| Machine salt lost in all three places | The host creates a new salt and sets its stale receipts aside. To read records hashed with the old one, restore it from backup. Vault cannot supply it. |
| Copies disagree | The host keeps the copy matching its receipt and sets the others aside under `.superseded-<id>`. |

Do not delete `lx_annotate_identity_active` or any `*.salt` recovery copy after
activation. They are required to read hashes created before activation.

**On gs-02 (hub records).** gs-02 never receives salts or identity hashes. Hub
records use a pseudonym `HMAC(active salt, local UUID, "gs-02")`
(`endoreg_db/services/hub/hub_pseudonyms.py`):

- Videos already on gs-02 stay intact under their old pseudonyms. Re-sent media
  is deduplicated by the unsalted `raw_video_hash`.
- After activation, a patient or examination that was transferred **before**
  activation gets a **new** pseudonym on its next transfer, for example a
  follow-up examination. gs-02 then shows it as a separate pseudonymous patient.
  gs-02 cannot relink this by itself.
- The site can still compute the old pseudonym, because endoreg-db accepts an
  enrolled retiring salt in `get_hub_record_pseudonym(..., salt=<retiring>)`. A
  reviewed old-to-new pseudonym alias migration has to be built in endoreg-db
  and applied on gs-02. It is **not implemented** in endoreg-db 1.6.1.

Until that alias migration exists, choose one per site:

1. Activate and accept that follow-ups of previously transferred patients are not
   linked on gs-02. Nothing is lost; old records remain recoverable.
2. Stop `lx-annotate-celery-hub-transfer-worker.service` on the activated site
   until the alias migration is available.

## Do not

- Disable `centerIdentitySalt` or change `defaultCenterKey` after activation, expecting
  a change. The host keeps its active center salt; there is no supported switch.
- Remove the center from `sharedIdentityCenters` while sites depend on it:
  reconciliation would drop their read grant, and the next boot's
  managed-secrets refresh would fail.
- Write, delete or re-create the Vault center secret. Enrolled sites keep their own
  copy, so a new value would split the center.
