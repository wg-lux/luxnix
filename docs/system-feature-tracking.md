# System feature tracking

WG-Lux features are identified by `(provider, feature_id)`. Checkout,
virtualenv, Python, and Nix store paths are deployment details, not identity.

## Ownership and lifecycle

`lx-data-models`, `endoreg-db`, and `lx-annotate` own feature specifications.
Their derivations install assessment-free YAML under
`$out/share/<provider>/features`. Specifications define intent, owners,
invariants, requirements, acceptance criteria, and verification; they exclude
current work, status, evidence, and assessment history.

LuxNix owns deployment resolution and mutable state. The
`services.wg-lux-features` module generates `/etc/wg-lux/features/providers.json`
from configured derivations and creates
`/var/lib/wg-lux/features/{events,projections,assessments}`. Store paths record
provenance, not identity; rebuilds change the deployed subject while
`(provider, feature_id)` stays stable.

Append-only YAML events record feature and requirement identities, status,
evidence, assessor, timestamp, and available package/deployment provenance. The
atomic JSON projection holds current requirement state and work; rebuild it
deterministically from the event ledger.

## Resolution and progressive disclosure

Deployed resolution:

`provider -> NixOS registry -> package feature root -> feature_id -> YAML specification`

Assessment resolution is strictly:

`provider + feature_id -> system projection`

There is no checkout fallback. A `kind: development` provider is rejected by
deployed resolver calls. The compact status API returns identity, criticality,
state, invariants, requirement groups, objective, and next actions. Fetch full
specifications, individual requirements, evidence history, and deployed
subjects separately.

## Migration and recovery

`migrate_combined_tracker` splits a legacy tracker into an immutable
specification and assessment/current-work events, preserving IDs, statuses,
evidence, notes, assessors, timestamps, source documents, and available
deployment provenance. Keep the legacy file until both outputs are reviewed.

To recover state, retain the `events` tree, create an `AssessmentLedger` for
`/var/lib/wg-lux/features`, then call `rebuild_projection(provider, feature_id)`.
Projections are replaceable; event history is authoritative. Back up the state
root as persistent system data, never in a package output.

For deployment verification, confirm the generated descriptor's `feature_root`
is below the current `package_store_path`. Resolve a known feature, append an
assessment for that subject, rebuild its projection, and verify that a new
derivation changes provenance but not semantic identity.
