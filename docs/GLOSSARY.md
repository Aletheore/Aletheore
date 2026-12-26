# Glossary

Terms the README, `src/README.md` and `docs/AIR-SCHEMA.md` use without stopping to define them,
in alphabetical order. Each entry links to the file or section that explains it in depth.

- **Adapter** — the code inside Aletheore that connects to one agent: a vendor's coding-agent CLI
  (such as `claude` or `codex`) or an API or local model provider (such as `anthropic` or
  `ollama`). The adapter is the connector and the agent is what it connects to. See the adapter
  table in [`aletheore audit`](../src/README.md#aletheore-audit-path).
- **Agent** — the model or coding tool that does the reasoning, in two separate roles. With
  `audit`, it is the provider you choose with `--agent`, and Aletheore reaches it through an
  adapter. With the MCP server, it is the coding agent (Claude Code, Codex and so on) that asks
  Aletheore for evidence. Only the first role involves an adapter. See
  [`aletheore audit`](../src/README.md#aletheore-audit-path) and
  [`aletheore mcp`](../src/README.md#aletheore-mcp-path).
- **AIR** — Aletheore's evidence document, the structured result of a scan. It is a versioned
  public contract, so its keys do not change without a version bump. See
  [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
- **`air.json`** — the file a scan writes to `.aletheore/air.json` in the scanned repository. It
  holds the AIR for that repository at that moment. See [`AIR-SCHEMA.md`](AIR-SCHEMA.md) and
  [`schemas/air.schema.json`](../schemas/air.schema.json).
- **Audit** — `aletheore audit`: runs a scan, then has the agent you selected, through its
  adapter, write a grounded prose report to `.aletheore/audit-report.md`. Unlike a scan it is not
  deterministic, it can take minutes, and it is meant to be run by hand rather than in CI. See
  [`aletheore audit`](../src/README.md#aletheore-audit-path).
- **Baseline** — the reviewed, accepted findings recorded in a repository's `.aletheore.json`
  (today the `accepted_secrets` list), so they are marked as accepted instead of being reported as
  new. The same file also holds the other repository settings, such as `layer_markers` and
  `dead_code_entry_points`. See [Configuration](../src/README.md#configuration).
- **Blast radius** — the files that could be affected when one file changes: those that import it,
  directly or through a chain of other imports. `aletheore dependents <file>` lists them. See
  [`aletheore dependents`](../src/README.md#aletheore-dependents-file-path).
- **Call edge** and **edge confidence** — a call edge is one recorded call from a symbol to another in
  the code graph index, stored with a confidence. `resolved` means the target follows from scoping
  and imports alone; `inferred` means it also needed a light type step (such as `x = Foo()` and then
  `x.run()`); `exact` means a compiler-grade SCIP index produced the edge rather than tree-sitter.
  `aletheore path` prefers the strongest hops and reports the weakest hop of the chain, so a path
  is only as trustworthy as that hop. See [`call_edges`](../src/aletheore/call_edges/__init__.py).
- **Code graph index** — `.aletheore/graph.db`, the database `aletheore scan` writes next to
  `air.json`: files, symbols, typed edges and facts, which `explain`, `path`, `neighbors`, `usages`
  and `tests-for` query. It is not the **Index** below, which serves semantic search. See
  [`code_graph`](../src/aletheore/code_graph/__init__.py) and
  [`aletheore scan`](../src/README.md#aletheore-scan-path).
- **Cycle** — a group of files that import each other in a circle. `aletheore cycles` lists each
  group with an example chain. See [`aletheore cycles`](../src/README.md#aletheore-cycles-path).
- **Dead code** — files nothing else in the repository imports and that are not recognized entry
  points. `aletheore query dead-code` lists them, and `dead_code_entry_points` in
  `.aletheore.json` adds entry points the scanner cannot detect. See
  [`aletheore query`](../src/README.md#aletheore-query-kind-target) and
  [Configuration](../src/README.md#configuration).
- **Diff** — `aletheore diff <old.json> <new.json>`: compares two `air.json` files and reports new
  and resolved secrets, endpoints, layer violations, vulnerabilities and architecture changes. It
  powers the GitHub Action. See
  [`aletheore diff`](../src/README.md#aletheore-diff-oldjson-newjson).
- **Evidence** — the facts a deterministic scan extracts from a repository (imports, symbols,
  ownership, secrets, vulnerabilities and so on), stored in the AIR. Every later feature cites
  evidence instead of guessing. See [`aletheore scan`](../src/README.md#aletheore-scan-path) and
  [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
- **Function facts** — deterministic per-function records (signatures, calls, guards, returns, raises, and field accesses) plus type and config records extracted during `aletheore scan` and queried with `aletheore facts`, `aletheore_explain`, or `aletheore_ask`. See [function-facts.md](function-facts.md).
- **Hallbook** — the bundled catalog of coding-agent skills, searched with
  `aletheore hallbook search`. Each skill has its own instructions and license. See the tools
  table under [What you can use](../README.md#what-you-can-use) in the README.
- **Index** — `aletheore index`: builds a local vector index of the repository's code chunks from
  an existing scan, for semantic search. It never runs as part of `scan`. Not to be confused with
  the **Code graph index** above, the `.aletheore/graph.db` written by `scan`. See
  [`aletheore index`](../src/README.md#aletheore-index-path).
- **Layer violation** — an import that goes against the layer order the scanner infers from folder
  names (an inner layer importing an outer one). `layer_markers` in `.aletheore.json` adds your
  own folder names. See [Configuration](../src/README.md#configuration).
- **MCP server** — the Model Context Protocol server that lets a coding agent query a
  repository's evidence directly. Set it up with `aletheore mcp-install`. See
  [`aletheore mcp`](../src/README.md#aletheore-mcp-path) and
  [`aletheore mcp-install`](../src/README.md#aletheore-mcp-install-path).
- **Reference edge** — a non-call edge of the code graph index: `inherits`, `type_ref` (a type
  annotation or reference) and `value_ref` (a function or value handed on). `--references` makes
  commands such as `aletheore path` follow them too, and each hop then reports its kind. See
  [`code_graph/model.py`](../src/aletheore/code_graph/model.py).
- **Scan** — `aletheore scan`: the deterministic pass (tree-sitter and git history, no language
  model) that reads a repository and writes its `air.json`. See
  [`aletheore scan`](../src/README.md#aletheore-scan-path) and [`AIR-SCHEMA.md`](AIR-SCHEMA.md).
- **Symbol** — a function, method, class or module the code graph index knows about, stored as
  `path::Qualified.name`. The commands that take a symbol accept a bare `name`, `Class.name`,
  `file:name` or the full id, and an ambiguous name matches every definition of it. See
  [`code_graph/queries.py`](../src/aletheore/code_graph/queries.py).
