# WG-Lux MCP agent guidance

- Treat files and repositories as the source of truth.
- Use MCP tools for just-in-time retrieval and progressive disclosure.
- Start with repository and context discovery before reading full files.
- Run recall_features for the files or terms of a task before searching code.
- Use `get_related_tests(repo, path)` to narrow suites. Follow the
  [LuxNix guide](../AGENTS.md#working-agreement) for live feature tracker
  coordination and swap pressure checks before and during tests.
  MCP suggests tests only. Agents schedule and run them locally.
- Prefer compact results with repository, path, commit, and line provenance.
- Retrieve exact source sections only when the evidence is needed.
- Keep tools narrowly scoped, read-only, and non-overlapping.
- Preserve architectural decisions, invariants, unresolved bugs, and blockers.
- Compact completed work into outcomes and evidence; discard redundant tool output.
- Never claim that this service can modify files, Git state, services, or databases.
