# Maintaining documentation

Keep documentation in the same change as the behavior it describes so each
branch or commit has matching instructions.

## Choose a home

- Put maintained operator and contributor guides in `docs/`.
- Keep one canonical procedure per topic and link to it elsewhere.
- Add guides to `mkdocs.yaml` and [Documentation Home](index.md).
- Align commands, effects, and risk labels with root `luxnix.yml` and
  `devenv/commands.yml`.
- Edit `mkdocs.yaml` for navigation; `TABLE_OF_CONTENTS.md` is generated.
- Put dated host records (the fleet deployment log, installation logs, repair
  notes for one machine) in the private docs vault `wg-lux/docs` under
  `docs/hosts/luxnix/`, not here. This repository is public; see the hub's
  decision record 0004 on host details.

## Keep host details out

The shared docs check warns about home-directory paths and private (RFC 1918)
addresses. Write public pages generically:

- Paths: `~/luxnix` or a placeholder such as `<checkout>`, not `/home/<user>/...`.
  Nix examples use `/home/${config.user.admin.name}/...`.
- Host addresses: placeholders such as `<gs-02-vpn-ip>` or `<s-01-lan-ip>`.
  The values live in `ansible/inventory/hosts.ini` and
  `ansible/inventory/group_vars/all/20-network.yml`.
- Example configuration: the documentation ranges `192.0.2.0/24`,
  `198.51.100.0/24` and `203.0.113.0/24`.

## Write for the reader

State the task, audience, and outcome first. Use clear headings, short
paragraphs, numbered procedures, and bullets for choices. Define unfamiliar
terms on first use.

For an operational procedure, include:

1. **Prerequisites:** tools, access, source revision, target, and required inputs.
2. **Scope:** where each command runs and which files or machines it changes.
3. **Steps:** canonical commands, with every placeholder explained before use.
4. **Verification:** expected output or state and what constitutes success.
5. **Failure handling:** when to stop, which logs to retain, and the applicable
   rollback or recovery procedure.

Link to canonical command, secret, installation, and recovery procedures
instead of duplicating them or omitting prerequisites. Distinguish implemented
features from deployed or independently verified ones.

## Make information accessible

Use relative links, descriptive link text, and language labels on code blocks.
Do not communicate required steps through color, icons, or screenshots alone.
Explain diagrams in text and give images useful alt text. Prefer text diagrams
for terminal and offline use; see [Architecture](architecture.md).

Markdown works in the repository and local checkouts. MkDocs defines site
navigation; publishing is a separate deployment. Check long commands and
tables at narrow widths and in print preview. Never include credentials, host
facts, or sensitive logs in screenshots.

## Validate a change

From the repository root, regenerate the table of contents after navigation
changes:

```bash
devenv tasks run docs:toc-generator
```

Then validate links and review the diff:

```bash
devenv tasks run docs:check
git diff --check
git diff --stat
```

Both checks should pass. Review generated navigation with the change. These
checks cover repository contracts and local links, not external links, command
behavior, or reader comprehension. Verify examples against current scripts,
templates, and tests. Do not run installation, activation, or secret changes to
test prose.

## Test with a first-time reader

For new or substantially changed workflows, ask an unfamiliar colleague to:

1. Start at the README and find the relevant guide without a direct link from you.
2. Explain the prerequisites, command location, placeholders, and expected outcome.
3. Follow the read-only steps in an appropriate environment. For state-changing
   steps, describe the intended action and stop before execution unless a
   separately authorized test environment and target are available.
4. Identify how to recognize success, where to find errors, and when to stop.
5. Record confusing wording, missing steps, the repository revision, and which
   steps were actually tested in the review or pull request.

Revise the guide and repeat affected steps. Record when no independent reader
was available; automated checks do not replace this review.

## Keep guides current

When commands, options, ownership, or recovery behavior change, review related
guides and search for old references. Remove obsolete instructions or state
their compatibility scope and link to replacements. Record verification and
open gaps in the change review. Use the existing feature tracker for readiness
work; do not create another checklist.
