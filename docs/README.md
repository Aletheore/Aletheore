# Docs

- `GLOSSARY.md` — what the terms used across the docs mean (AIR, evidence, scan versus audit,
  blast radius, Hallbook and more), each linking to where it is explained in depth.
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md) — common CLI failures, their causes, and fixes.
- [function-facts.md](function-facts.md) — per-function facts, types, and configs extracted during a scan (`aletheore facts`, `aletheore_explain`, `aletheore_ask`).
- [column-use.md](column-use.md) — which code uses a database column (`aletheore query column-use`), and what the answer cannot see.
- `AIR-SCHEMA.md` — the AIR evidence contract, its versioning, and the rules for changing it.
  Read this before touching anything `scan_repository` emits.
- `JAVA-COMMAND-INJECTION-RULE.md` — what the bundled
  `java-runtime-exec-command-injection` Semgrep rule covers, the shapes it deliberately leaves
  alone, and how to run its regression tests.
- `superpowers/specs/` and `superpowers/plans/` — design specs and implementation plans, written
  during development. Historical record of what was decided and why, not living documentation -
  read the code and `src/README.md` for current public CLI behavior.
- `audits/` — dated audit and evaluation write-ups (static analysis, prompt injection, rate and
  spend limits, scanner evaluation), each with the evidence captured alongside it in
  `audits/companion-evidence/`.
- `operations/` — current operational baselines: `operations/DATA-HANDLING.md` and
  `operations/BRANCH-PROTECTION.md`. Security disclosure policy lives in the repository's
  `SECURITY.md`, not here.
