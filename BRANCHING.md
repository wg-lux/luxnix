# Branching strategy

This policy is shared by the `wg-lux` module repositories: `lx-data-models`,
`endoreg-db`, `lx-anonymizer`, `lx-ai-core`, `lx-ai`, `lx-annotate`,
`lx-terminology-editor`, `lx-report-parser` and `lx-report-generator`. Keep the
copies identical.

`luxnix` follows the same branches and pull request rules, but publishes no
wheel and has no package version. Hosts upgrade only to a reviewed commit, so
pushing a branch does not change a running machine. Under "Releases", replace
the version and wheel steps: add a dated entry to `docs/changelog.md` on
`prototype`, and tag the merge commit on `main` as `v<YYYY.MM.DD>`, adding
`.1`, `.2` for later releases on the same day. The tag names the reviewed
commit that hosts may upgrade to.

## Branches

| Branch | Purpose | Starts from | Merges into |
| --- | --- | --- | --- |
| `main` | Released, deployable code | - | - |
| `prototype` | Integration of finished work | `main` | `main`, by release pull request |
| `feature/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>` | One focused change | `prototype` | `prototype` |
| `release/<X.Y.Z>` | Optional stabilization while `prototype` moves on | `prototype` | `main`, then `prototype` |
| `hotfix/<topic>` | Urgent correction of a released version | `main` | `main`, then `prototype` |

`main` and `prototype` are permanent. Delete all other branches after merging.
Do not push directly to `main`, and never force-push `main` or `prototype`.

## Everyday changes

```bash
git fetch origin
git switch -c feature/<topic> origin/prototype
# commit, then:
git push -u origin feature/<topic>
```

Open a pull request against `prototype`. Merge it when the checks pass and a
maintainer has reviewed it. Prefer squash merges here. Keep branches short-lived
and update them from `prototype` often.

## Releases

1. On `prototype` or `release/<X.Y.Z>`, set the version and update the changelog,
   if the repository has one.
2. Open a pull request against `main`. Use a **merge commit**, not a squash or
   rebase, so that `main` and `prototype` keep a shared history.
3. Tag the resulting commit on `main` as `v<X.Y.Z>`. The tag must match the
   package version. Never move or reuse a published tag.
4. Build and publish the wheel from that tag, following the repository's
   release instructions.
5. Merge `main` back into `prototype`.

Release dependencies before the packages that use them. Consumers pin published
versions, not branches.

## Hotfixes

Branch from `main`, raise the patch version, and open a pull request against
`main`. Release it as above, then merge `main` back into `prototype` so that the
next release keeps the correction.

## Enforcement

The `Branch policy` workflow rejects pull requests to `main` unless they come
from `prototype`, `release/*` or `hotfix/*` in this repository. Dependabot
branches are also accepted, because security updates target the default branch.

The workflow cannot block direct pushes. Maintainers must also protect `main`
and `prototype` in the GitHub repository settings: require a pull request and
passing checks, and disallow force pushes and deletion.
