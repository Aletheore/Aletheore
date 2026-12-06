# Glossary

Terms the README, `src/README.md` and `docs/AIR-SCHEMA.md` use without stopping to define them,
in alphabetical order. Each entry links to the file that explains it in depth.

- **Adapter** — the piece of Aletheore that talks to one coding-agent CLI (such as `claude` or
  `codex`) or one API or local model provider (such as `anthropic` or `ollama`). `audit` uses an
  adapter to write its report. See [the `audit` section and adapter table in
  `src/README.md`](../src/README.md).
- **Agent** — the reasoning provider you pick with `--agent` for `audit`: a vendor's coding-agent
  CLI or an API or local model. It is also the name for the coding agent (Claude Code, Codex and
  so on) that queries Aletheore's evidence through the MCP server. See
  [`src/README.md`](../src/README.md).
- **AIR** — Aletheore's evidence document, the structured result of a scan. It is a versioned
  public contract, so its keys do not change without a version bump. See
  [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
- **`air.json`** — the file a scan writes to `.aletheore/air.json` in the scanned repository. It
  holds the AIR for that repository at that moment. See [`AIR-SCHEMA.md`](AIR-SCHEMA.md) and
  [`schemas/air.schema.json`](../schemas/air.schema.json).
- **Audit** — `aletheore audit`: runs a scan, then has a selected agent write a grounded prose
  report to `.aletheore/audit-report.md`. Unlike a scan it is not deterministic, it can take
  minutes, and it is meant to be run by hand rather than in CI. See
  [`src/README.md`](../src/README.md).
- **Baseline** — the reviewed, accepted findings recorded in a repository's `.aletheore.json`
  (today the `accepted_secrets` list), so they are marked as accepted instead of being reported as
  new. The same file also holds the other repository settings, such as `layer_markers` and
  `dead_code_entry_points`. See [the Configuration section of `src/README.md`](../src/README.md).
- **Blast radius** — the files that could be affected when one file changes: those that import it,
  directly or through a chain of other imports. `aletheore dependents <file>` lists them. See
  [`src/README.md`](../src/README.md).
- **Cycle** — a group of files that import each other in a circle. `aletheore cycles` lists each
  group with an example chain. See [`src/README.md`](../src/README.md).
- **Dead code** — files nothing else in the repository imports and that are not recognised entry
  points. `aletheore query dead-code` lists them, and `dead_code_entry_points` in
  `.aletheore.json` adds entry points the scanner cannot detect. See
  [`src/README.md`](../src/README.md).
- **Diff** — `aletheore diff <old.json> <new.json>`: compares two `air.json` files and reports new
  and resolved secrets, endpoints, layer violations, vulnerabilities and architecture changes. It
  powers the GitHub Action. See [`src/README.md`](../src/README.md).
- **Evidence** — the facts a deterministic scan extracts from a repository (imports, symbols,
  ownership, secrets, vulnerabilities and so on), stored in the AIR. Every later feature cites
  evidence instead of guessing. See [`src/README.md`](../src/README.md) and
  [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
- **Hallbook** — the bundled catalog of coding-agent skills, searched with
  `aletheore hallbook search`. Each skill has its own instructions and license. See
  [`README.md`](../README.md).
- **Index** — `aletheore index`: builds a local vector index of the repository's code chunks from
  an existing scan, for semantic search. It never runs as part of `scan`. See
  [`src/README.md`](../src/README.md).
- **Layer violation** — an import that goes against the layer order the scanner infers from folder
  names (an inner layer importing an outer one). `layer_markers` in `.aletheore.json`
  adds your own folder names. See [`src/README.md`](../src/README.md).
- **MCP server** — the Model Context Protocol server that lets a coding agent query a
  repository's evidence directly. Set it up with `aletheore mcp-install`. See
  [`src/README.md`](../src/README.md) and [`README.md`](../README.md).
- **Scan** — `aletheore scan`: the deterministic pass (tree-sitter and git history, no language
  model) that reads a repository and writes its `air.json`. See [`src/README.md`](../src/README.md)
  and [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
