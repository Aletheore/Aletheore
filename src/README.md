<p align="center">
  <img src="../assets/logo.png" alt="Aletheore" width="360">
</p>

# Aletheore

<!-- mcp-name: io.github.Aletheore/aletheore -->

Evidence-grounded repository intelligence: a deterministic scanner (tree-sitter + git log, no
LLM, fully unit-tested) reads a repository and writes `.aletheore/air.json` — languages, module
dependency graph, modularity-based clusters, git ownership and commit cadence, secrets,
dependency vulnerabilities, layer-convention violations, dependency licenses, and static API
endpoint maps. Every other feature below (the AI-written audit report, the GitHub Action's PR
comments, the MCP server, the dashboard) is built on top of that same evidence and never states
anything it can't cite back to a specific field in it.

This is the real, working CLI package — the same code that runs in CI (a real test suite,
1,600+ tests) and on your machine. Aletheore runs no hosted service. [Full project overview on GitHub](https://github.com/Aletheore/Aletheore).

## Quickstart

With [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git installed,
try the built-in sample without cloning a repository or creating an account:

```bash
uvx --python 3.12 aletheore demo --plain
```

To scan your own repository with Python 3.11–3.14 and pipx:

```bash
pipx install aletheore
aletheore scan .
cat .aletheore/air.json   # the evidence everything else reads from
```

That's the whole deterministic path: no LLM call or account. Run
`aletheore scan . --explain-network` to inspect potential traffic without scanning:
dependency registries, static-analysis rule downloads and metrics, configured server-based analysis
submission, and conditional crash reporting. For a scan with those network paths disabled:

```bash
ALETHEORE_CRASH_REPORTING=0 aletheore scan . --no-check-vulnerabilities --no-check-licenses --no-check-static-analysis
```

Everything below - the per-language import
resolution details, `audit`'s LLM-written report, the MCP server, the dashboard - builds on
top of that one `air.json` file.

Secrets, git activity, and dependency-vulnerability checks are language-agnostic. The module
dependency graph (imports, clusters, layer violations) currently understands **Python,
JavaScript/JSX, TypeScript/TSX, Go, Rust, Java, Kotlin, Ruby, PHP, C, C++, C#, and Swift** — other
languages are still scanned for secrets/git/vulnerabilities, but get no dependency-graph or
architecture analysis until a grammar is added for them.

Go resolution needs a `go.mod` at the repo root to know the module's own import-path prefix;
without one, Go imports are left unresolved (same as any import Aletheore can't place) rather
than guessed at. An import is resolved to every non-test `.go` file in its target directory,
since Go imports whole packages, not individual files.

Swift resolution works the same way, one level up: a Swift `import` names a whole compiled
target, not a file, so it's resolved to every `.swift` file belonging to that target - inferred
from `Package.swift`'s own `path:` overrides where present, falling back to the SwiftPM
convention (`Sources/<TargetName>/`, `Tests/<TargetName>/`) everywhere else.

Rust resolution needs `src/lib.rs` or `src/main.rs` at the repo root (workspace repos with
multiple crates aren't supported yet); without one, nothing resolves. It assumes directory
structure mirrors the module tree (true for the vast majority of real code; `#[path = "..."]`
escape hatches aren't supported), and handles `crate::`/`self::`/`super::` paths, the implicit
crate-relative form (`use handlers::Handler;` from the crate root), grouped (`{Bar, Baz}`),
wildcard (`::*`), and aliased (`as`) forms.

Java resolution has no repo-root config to read at all (no go.mod/Cargo.toml equivalent) - the
source root (Maven/Gradle's `src/main/java`, a bare `src/`, or the repo root itself) is
inferred per-file from each file's own `package` declaration matching its actual directory,
so it works across layouts without assuming one. Handles direct imports, wildcard imports
(fanning out to every `.java` file in that package, same idea as Go's package-level imports),
and `import static` (resolving to the class, not the imported member).

Kotlin resolution infers its source root the same way Java's does - per-file, from each
file's own `package` declaration matching its actual directory (Gradle's conventional
`src/main/kotlin`, a bare `src/`, or the repo root all work). Unlike Java, a Kotlin file's
name doesn't need to match any top-level declaration - multiple top-level classes/functions
per file are idiomatic and common (confirmed against android/architecture-samples) - so
import resolution tries the same-named `.kt` file first, then falls back to searching the
containing directory for the actual matching declaration.

Ruby's `require_relative` always resolves relative to the current file, unambiguous. Plain
`require` is genuinely ambiguous (the overwhelming majority are gems, external), so it only
resolves against a repo-root `lib/` directory - the near-universal Ruby convention for a
project's own internal requires - and is left unresolved otherwise, same as an unrecognized
import in any other language here.

PHP reads `composer.json`'s `autoload.psr-4` mapping (namespace prefix -> directory, longest
prefix wins when more than one could match) to resolve `use` statements; with no composer.json,
`use` doesn't resolve at all. `require`/`require_once`/`include`/`include_once` (including the
idiomatic `__DIR__ . '/../lib/util.php'` form) resolve relative to the current file, the same
as Ruby's `require_relative`.

C/C++ only resolves quoted `#include "foo.h"` (relative to the current file's own directory,
the only part of the real preprocessor search order knowable without a build system's `-I`
flags) - angle-bracket `#include <foo.h>` is always treated as external/system, never resolved,
since a project using `<>` for its own headers via `-I` isn't distinguishable from a real system
header without that same build info. `.h` is parsed with the C++ grammar (a superset that
parses valid C too) since header files are ambiguously C-or-C++.

C# resolves `using Namespace;` at namespace granularity, not class granularity - unlike every
other language here, a C# `using` doesn't name a specific type at all, only a namespace, so it's
resolved the same way Go's package-level import already is: fan out to every `.cs` file in the
directory that namespace corresponds to (namespace-mirrors-directory is only a convention here,
not compiler-enforced, so real misses are expected for code that doesn't follow it). Also
accounts for `<RootNamespace>` (set by every `dotnet new` template by default), which prepends
an implicit prefix to every file's effective namespace with no corresponding directory on disk
at all - verified directly against a real `dotnet build`/`dotnet run`, which is also what
surfaced this: a naive "namespace must fully mirror the directory" version (correct for Java,
which has no such feature) resolved nothing at all until this was accounted for.

## Setup

Published on PyPI (`pypi.org/project/aletheore`), released via a tag-triggered publish
workflow (`../.github/workflows/publish-pypi.yml`):

```bash
pipx install aletheore   # or: pip install aletheore
```

To work on aletheore itself, install from source instead:

```bash
cd src
pip install -e ".[dev]"
pytest
```

Requires Python 3.11 or newer (tested on 3.11 through 3.14).

## Configuration

A scanned repo can commit a `.aletheore.json` at its root to extend the architecture checks —
it's read as part of `scan`/`audit`, the same deterministic way `requirements.txt` or a policy
doc already is (repo-declared conventions are themselves a fact about the repo, so this
doesn't break reproducibility: same repo content in, same evidence out).

<!-- cspell:ignore AKIA MNOP -->

```json
{
  "$schema": "https://raw.githubusercontent.com/Aletheore/Aletheore/master/schemas/aletheore-config.schema.json",
  "layer_markers": { "biz": 1 },
  "cluster_resolution": 1.5,
  "dead_code_entry_points": ["scripts/migrate.py"],
  "accepted_secrets": [
    { "path": "tests/fixtures/sample.py", "pattern": "aws_access_key_id", "match_preview": "AKIA****...MNOP" }
  ],
  "ignored_paths": ["vendor/**", "*.gen.go"],
  "disabled_checks": ["endpoints"],
  "severity_threshold": "high",
  "exact_edges": { "index": [], "mode": "all" }
}
```

A [JSON Schema](https://github.com/Aletheore/Aletheore/blob/master/schemas/aletheore-config.schema.json)
(`schemas/aletheore-config.schema.json`) is published for editor autocomplete and validation;
add the `"$schema"` line above to catch typos like `"ignore_paths"` while editing.

`aletheore init [path]` scaffolds this file with all eight keys present (empty/default), plus
a one-line explanation of each printed to the console.

- `layer_markers` — extends/overrides the built-in folder-name -> layer-rank table used by
  layer-violation detection (e.g. a repo using a `biz/` folder that isn't one of the built-in
  names would otherwise never get `convention_detected: true`). Merges with the built-in table
  for non-overlapping keys; only overlapping keys get overridden.
- `cluster_resolution` — passed straight into the modularity-clustering algorithm (default
  `1.0`). Higher values favor more, smaller clusters; lower values favor fewer, larger ones.
- `dead_code_entry_points` — extra file paths (beyond what's auto-detected: a framework's
  `main.py`/`app.py`, test files, `__init__.py` re-exports) to treat as reachable roots when
  computing unreferenced code - a script only ever invoked by a cron job or CI step, never
  imported from anywhere else in the repo, would otherwise be flagged as dead code.
- `accepted_secrets` — a baseline of reviewed, accepted secret findings (e.g. a genuinely
  fake key in a test fixture that will always match a pattern). Every secrets scanner needs
  this: without it, `--fail-on-new-secrets` has no escape hatch for a known false positive -
  one review-and-accept, and it stops blocking CI, permanently, for that exact finding. Match
  on the finding's exact `path`, `pattern`, and `match_preview` (copy these from a scan's
  output or `aletheore query secrets <path>` - `match_preview` is already redacted, safe to
  commit). Accepted findings are **not hidden** - they still appear in `air.json`,
  `aletheore query secrets`, the dashboard, and the PR comment, each flagged
  `"accepted": true`/labeled "accepted (in .aletheore.json baseline)" - only the fail-gates and
  inline PR annotations skip them.
- `ignored_paths` — glob patterns excluded from every check (e.g. `["vendor/**", "*.gen.go"]`
  for vendored or generated code the repo does not own). Non-string entries are ignored.
- `disabled_checks` — checks skipped by default, as if their `--no-...` flag had been passed;
  an explicit CLI flag still wins. The allowed values are `vulnerabilities`, `licenses`,
  `endpoints`, `secrets_history`, `schema` and `static_analysis`; anything else is ignored
  (and reported by config validation).
- `severity_threshold` — one of `critical`, `high`, `medium` or `low` (default `null`, no
  threshold). It filters dependency-vulnerability findings in PR comments only, so a comment
  can show just the findings at or above that severity — `air.json` always keeps everything.
- `exact_edges` — an object with `index` and `mode`, for resolving calls exactly with each
  language's own tooling. `index` lists prebuilt index files (paths inside the repo) to read
  exact call edges from; a repository's named indexes are read only with `--exact-edges` (or
  `ALETHEORE_TRUST_REPO_INDEXES=1`), because a repo could otherwise plant exact edges. `mode`
  is `"all"` (default), `"safe"` or `"off"`, and can only lower what a scan is allowed to do —
  a repository cannot raise it above what the person running the scan consented to.

All eight keys are optional and independently defaulted/empty if the file is missing,
malformed, or only sets some of them. `layer_markers`/`cluster_resolution` (or `null` if
there's no config file at all) are recorded verbatim in `air.json` at
`architecture.config_applied`, so a report can cite exactly what convention was in effect for
that scan.

## Commands

### `aletheore demo`

Creates a fresh synthetic Python checkout example with three local commits, scans it
with the real engine, and shows what Aletheore produces and how to access it:
saved JSON/TOON evidence, a source query, direct and transitive import mapping,
and an actual local, read-only MCP impact-tool call. No coding-agent conversation
or model response is simulated. The printable report also includes candidate tests and hotspots.
Candidate tests are not executed. The dashboard highlights the sample target and labels
checks that did not run. Requires Git;
does not clone, index embeddings, query registries, or invoke external scanners.
In a real terminal, the tour uses the same wordmark and arrow-key menus as the home
screen. Continue or go back one step at a time, open the sample dashboard directly,
or select your own repository. Its network plan is shown before you choose to scan.
The home menu and **All commands → Scan and explore** both include the demo.
Normal scans may enable checks the demo skipped.
Use `aletheore demo --plain` for the printable report and commands. Piped output,
CI, dumb terminals and `ALETHEORE_NO_MENU` also use the printable report.
The sample directory is retained; delete it when finished.
Normal CLI crash-reporting preferences still apply.

### `aletheore init [path]`

Scaffolds a `.aletheore.json` at the repository root with all eight Configuration keys above
present (empty/default), refusing to overwrite an
existing one. Entirely optional - `scan`/
`audit` work identically with no config file at all.

```bash
aletheore init .
```

### `aletheore scan [path]`

Add `--explain-network` to print the potential network paths and exit without scanning
or prompting for optional scanners. It honors `.aletheore.json`, explicit CLI check
overrides, installed scanner binaries, scanner environment toggles, and
crash-reporting preferences. Enabled paths are conditional on actual inputs and caches;
request counts are not predicted. This is a disclosure, not network enforcement or a
packet trace. External scanner configuration may introduce additional behavior. The
explanation describes `scan`, not `audit`, `index`, or `healthcheck`.

Runs only the deterministic scan phase. Writes `.aletheore/air.json` and a rolling history
snapshot under `.aletheore/history/`. No LLM call — safe to run repeatedly, in CI, or from a
script.

```bash
aletheore scan .
aletheore scan . --no-check-vulnerabilities   # skip the OSV.dev dependency check
aletheore scan . --no-scan-git-history        # skip walking git history for secrets
aletheore scan . --no-check-licenses          # skip the dependency-license check
aletheore scan . --no-map-endpoints           # skip static API endpoint mapping
aletheore scan . --no-check-static-analysis   # skip the static-analysis scanners, including the opt-in ones
aletheore scan . --check-bearer                # include the sensitive-data flow scanner without being asked
aletheore scan . --check-joern                 # include the Go asymmetric-cache-trust query
```

`--exact-index <path>` (repeatable) reads exact call edges from a prebuilt index file instead of
Aletheore's own call analysis for the files that index covers; every other file keeps Aletheore's
own edges. Use it when you already generated an index file outside the scan — the same list can
be set as `exact_edges.index` in `.aletheore.json` (see [Configuration](#configuration)).

For .NET projects, the vulnerability check reads NuGet `PackageReference` entries
from C# (`.csproj`), F# (`.fsproj`), and Visual Basic (`.vbproj`) project files,
including versions from the nearest ancestor or local `Directory.Packages.props`.
Resolved versions from `packages.lock.json` take precedence within the same directory.

The license check reads each pinned PyPI/npm dependency's registry metadata (PyPI's `license`
field falling back to its OSI classifiers; npm's `license` field) and categorizes it as
`permissive`, `copyleft-weak` (LGPL, MPL, EPL), `copyleft-strong` (GPL, AGPL), or `unknown` —
only non-permissive dependencies show up as findings, the same way OSV vulnerability checking
only reports actual vulnerabilities, not every clean dependency. It also detects the repo's own
declared license (`pyproject.toml`'s `license` field, `package.json`'s `license` field, or
pattern-matching a `LICENSE` file's text) so a report can flag a copyleft dependency alongside
what license the repo itself claims to be under - a factual categorization, not a legal
compatibility verdict, which is genuinely subjective and outside what a deterministic scanner
should claim.

The static analysis check runs its default scanners as subprocesses (self-skipping
with a reason, not an error, for any binary not on `PATH`) and normalizes their findings into
`security.static_analysis`. Set `ALETHEORE_DISABLE_SEMGREP=1` to skip the slowest default scanner with a named reason
(it is the slowest on a large repository, and the hosted scan worker sets it). The sensitive-data flow scanner, the Go cache-trust query, and the server-based analysis are each opt-in, for different real
reasons. The sensitive-data flow scanner finds real PII-flow issues nothing else here does, but its
full-repo runtime doesn't scale cleanly with repo size, so it's never on by default - pass
`--check-bearer`/`--no-check-bearer` explicitly, or, with neither passed, `scan`/`audit` on a
real terminal ask before running it (with the same warning); a non-interactive run (CI, a
script, the hosted worker) skips it by default rather than hang on an unanswerable prompt. The cache-trust query
runs one real CFG-based query (Go's asymmetric-cache-trust pattern - two cache guards in the
same function that trust a hit differently, one returning immediately, one re-deriving via a
fresh lookup on some paths) - `--check-joern`, no prompt, since it needs a separate
install (`gosrc2cpg`/`joern` on `PATH`) and a `go.mod` at the scanned root, and a CPG build is
real per-scan JVM-startup-plus-parsing cost, not a fast subprocess call. The server-based analysis is opt-in and
local-only, since a real analysis needs a running server, not
just a CLI. Set `SONARQUBE_HOST_URL` (and, for anything but a fully anonymous local instance,
`SONARQUBE_TOKEN`) to enable it; `SONARQUBE_PROJECT_KEY` defaults to the scanned directory's
own name. With no `SONARQUBE_HOST_URL` set, it's silently skipped like any other unconfigured
check - no server, no cost, no error.

Static API endpoint mapping records `repository.api_endpoints` for Flask, Sanic and Quart
decorators (including blueprints), FastAPI-style decorators, Django `urlpatterns`, Express
route calls, Go (`net/http`/`gorilla/mux` and Gin),
Rust (Axum), Java (Spring Boot), Ruby (Rails), PHP (Laravel), and C# (both attribute-routed
Controllers and Minimal API). It is intentionally source-derived: literal route declarations
are recorded with method, path, framework, file, line, handler, whether the entry is an
unresolved include/mount-style indirection, and an optional `note` for known same-file prefixes
that are present but deliberately not composed into the recorded path.

`scan` prints its progress through each major phase as it runs — module graph build, git
history, secrets, vulnerability/license checks, endpoint mapping — since some of these (the
license check especially, one real network request per pinned dependency, no batching) can
take a while with no other feedback otherwise. On a real terminal the license-check counter
updates in place; piped to a log or CI, every dependency prints on its own line instead.

Alongside `air.json`, `scan` also writes `.aletheore/air.toon` — the same evidence,
[TOON](https://toonformat.dev)-encoded (~30-60% fewer tokens for the same data, biggest win on
the uniform arrays of same-shaped objects most of air.json actually is). `air.json`
stays the canonical file for the dashboard and any external tooling; `air.toon` exists
specifically for `audit`'s coding-agent adapter to read instead.

Extracted module symbols include exact 1-indexed line bounds (`name`, `start_line`, `end_line`)
for top-level functions/classes across every supported parser language. Those bounds power the
semantic code index below.

**Exit codes.** `scan` exits 0 when it wrote the evidence and history snapshot, and when
`--explain-network` printed the network plan without scanning. It exits 1 when it could not run
or could not finish: the path does not exist or is not a directory, `.aletheore` is not writable,
the history snapshot cannot be saved, or the scan itself failed. It exits 2 when the invocation
is wrong rather than the repository: the positional PATH and `--path` name different folders, the
path is invalid, a broad non-project folder is used without `--yes` when there is no terminal to
ask, or git analysis ran out of resources (the same code the hosted scan worker uses to tell an
out-of-memory history walk apart from an ordinary failure).

### `aletheore index [path]`

Builds a local LanceDB vector index over the repository's code chunks from an existing scan.
This is explicit and never runs as a side effect of `scan`. Embeddings use local Ollama's
OpenAI-compatible endpoint and `jina-embeddings-v2-base-code` (served locally via its
official int8 GGUF quantization).

If Ollama is unreachable and `OPENAI_API_KEY` is configured (same lookup `audit` already uses -
environment variable first, then a saved credential), Aletheore asks for explicit confirmation
before falling back to OpenAI's `text-embedding-3-small` embeddings instead - this sends real
source code chunks to OpenAI's API, so it's never used silently and never used at all when running
non-interactively (e.g. from the MCP server).

```bash
aletheore scan .
ollama pull hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF
aletheore index .
```

**Exit codes.** `index` exits 0 when the index was built. It exits 1 when the path does not
exist or is not a directory, when there is no prior scan to index (no `.aletheore/air.json`), or
when building the index failed. It exits 2 when the positional PATH and `--path` name different
folders, or the path is invalid - the same path checks `scan` runs before it touches anything.

### `aletheore audit [path]`

Runs a scan, then uses a selected reasoning provider to write a full grounded report to
`.aletheore/audit-report.md`, following the per-section instructions in `manual/` (repository
intelligence, git intelligence, architecture, security, AI-usage detection, audience
perspectives, roadmap synthesis) and citing exact evidence fields throughout.

This is a genuinely different kind of operation from everything else in this list: it spawns
a full second reasoning process (up to a 10-minute timeout for CLI-backed providers) to
produce prose, rather than answering a fast, deterministic query. It's meant to be run by
hand, when you actually want a written document — it is not wired into CI or the MCP server,
and shouldn't be: a CI gate needs to be fast and pass/fail on concrete facts, and an agent
already driving an MCP session can reason over the evidence itself without spawning a nested
agent process.

There are sixteen distinct `--agent` values:

| Provider family | CLI adapter | API/local adapter |
| --- | --- | --- |
| Anthropic | `claude` | `anthropic` |
| OpenAI | `codex` | `openai` |
| Google | `gemini-cli` | `gemini` |
| Mistral | `mistral-vibe` | `mistral` |
| xAI | `grok-build` | `grok` |
| Sourcegraph | `amp-cli` | none |
| Cursor | `cursor-agent` | none |
| Block | `goose` | none |
| Provider-agnostic/local | `opencode` | `ollama` |
| DeepSeek | none | `deepseek` |

CLI adapters require that the vendor's own CLI is installed and already authenticated. They
run as local subprocesses in the repository working directory, and Aletheore does not add its
own consent prompt because the vendor CLI owns its own auth, permissions, and network behavior.

API-key adapters (`anthropic`, `openai`, `gemini`, `mistral`, `grok`, `deepseek`) show a fresh per-run
consent prompt before the provider call. That prompt names the provider and explains that only
already-computed repository evidence is sent, not raw source code. Declining exits cleanly
after writing evidence. `ollama` is local and key-free, so it does not show that API consent
prompt.

API keys are read from the provider's environment variable first (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `MISTRAL_API_KEY`, `XAI_API_KEY`, `GEMINI_API_KEY`). If no environment
variable or saved key exists, Aletheore prompts for a key and asks whether to use it once or
save it to `~/.config/aletheore/credentials.json` with `0600` permissions. Keys are never
printed or included in adapter error messages.

**A note on local model reliability for `ollama`**: treat local-model support as
experimental. The default tag (`llama3.1:8b`) reliably fails this audit's structured,
multi-round tool-calling contract — it will typically fail fast with a clear
"finished without writing required section(s)" error rather than hang (Aletheore fails fast
on this, it doesn't retry forever), but it will fail. This is not specific to that one model:
live-tested against four local models on ordinary consumer hardware (`llama3.1:8b`,
`qwen2.5-coder:14b`, `deepseek-coder-v2:latest`, `gpt-oss:20b`), all four failed this specific
task — one lacked Ollama tool-calling support entirely (`deepseek-coder-v2` returns
`does not support tools`), and three produced tool calls but never reliably completed all nine
sections. `gpt-oss:20b` initially hit the per-request timeout at the default 120s; re-tested
with a 600s timeout it did **not** time out, but took ~10 minutes to arrive at the identical
tool-calling failure the other models hit in under 3 - confirming this is a model-capability
limit, not a timeout tuning problem. Raising the timeout only makes a guaranteed failure
slower, so the default stays conservative. No local model has been confirmed to complete this
audit successfully yet. If you get one working, especially something in the 30B+ range on
capable hardware, that's genuinely useful data — there is currently no `--model` override
flag, so trying a different tag than the built-in `llama3.1:8b` requires editing
`KNOWN_ADAPTERS` in `aletheore/cli.py` if you're running from source. For local-model use
today, the practical recommendation is: use `ollama` for quick/free experimentation with the
understanding that it may fail, and rely on an API-key provider or a CLI-based agent (`claude`,
`codex`, `gemini-cli`, `mistral-vibe`, `grok-build`, `amp-cli`, `opencode`, `cursor-agent`, `goose`) for a run you actually need to
complete.

API/local adapters are deliberately bounded: they receive no raw repository files and no
filesystem tools. They can only call `read_evidence_section` against
`.aletheore/air.toon`, write named report sections, and finish the report.

Interactive runs always show a provider-selection menu, even if exactly one provider is
available. Non-interactive runs must pass `--agent NAME` explicitly so automation never
silently chooses a provider.

While the reasoning provider runs, an elapsed-time indicator prints so a multi-minute wait
doesn't look identical to a hang (updates in place on a real terminal; prints once at the
start and once at the end when piped to a log). Providers are instructed to use
`.aletheore/air.toon` (see `scan` above) rather than the JSON copy.

```bash
aletheore audit .
aletheore audit . --agent claude
aletheore audit . --agent codex
aletheore audit . --agent openai
aletheore audit . --agent ollama
```

**Exit codes.** `audit` exits 0 when the report was written, and also 0 when you decline the
consent prompt for a remote API provider (nothing was sent, but nothing went wrong). It exits 1
when the path does not exist or is not a directory, the scan phase failed, no usable agent was
available, or the report could not be written; declining a broad-folder
prompt on a terminal is also 1. It exits 2 for a bad invocation: an unknown `--agent`, a
non-interactive broad folder without `--yes`, or a positional PATH and `--path` naming different
folders, plus the scan phase's own exit-2 cases (an invalid path, or a git analysis that ran out
of resources) carried through unchanged.

`audit` is **BYOK** (bring your own key): it uses whichever provider or agent CLI you already have
configured, and the reasoning cost is yours.

### `aletheore logout`

Removes tokens that Aletheore 0.20.2 or earlier saved on this machine for the hosted service, which
has ended. It contacts nothing, and is safe to run when there is nothing to remove.

### `aletheore status`

Prints the installed version, and whether a newer one is available on PyPI.

### `aletheore doctor`

Reports what Aletheore can find on this machine: the Python version, git, each agent CLI
(`claude`, `opencode`, `codex`, `mistral-vibe`, `grok-build`, `gemini-cli`) and each optional scanner
(the static-analysis scanners and their helpers), plus the Ollama CLI used for the semantic search
index. It shows the resolved path of each tool found and an install hint for missing scanners
or Ollama. The semantic index check only locates the executable; it does not check the Ollama
server or whether an embedding model is installed. `aletheore index` falls back to OpenAI when
Ollama is unavailable. Nothing is run, no network calls are made, and the exit code is always 0.
`--json` prints the same report as JSON, with Ollama in the separate `semantic_index` key.

### Crash reporting

If the CLI itself crashes with an unhandled exception, it sends a crash report so bugs that only show up
on some operating systems or Python versions can be found. It is on by default.

- **Sent:** the exception details and stack trace, the Aletheore, OS and Python versions, and recent log
  lines. Home directories are replaced with `~`, and the full paths of code files are left out.
  Command-line arguments, the machine name, local variables, request data, and the commands and web
  requests Aletheore made are removed first. An exception message can still name a file or path from
  the project you were scanning.
- **Never sent:** usage events, timing, performance traces or repository contents. Nothing is sent unless
  the CLI crashes.
- **Council:** a crash in `council` or `aletheore council` sends only the error type, where in the code it
  happened, and the versions. Error text is left out, because it could quote a message or an invitation.
- **Turn it off:** `aletheore config crash-reporting off`, or set `ALETHEORE_CRASH_REPORTING=0` (also
  `false`, `no`, `off`). `aletheore config crash-reporting on` turns it back on, and
  `aletheore config crash-reporting` with no argument, like `aletheore status`, shows the current state.
- You see a one-time notice on first run and a line after any crash that was reported, both on stderr.

### `aletheore tokens audit` / `aletheore tokens profile <name>`

A coding agent re-reads its fixed context (system prompt and tool definitions) on every turn. These commands
show that cost and let you trim the part you do not use. Everything is local; nothing is sent to Aletheore.

- `aletheore tokens audit [--project DIR] [--compare core]` sends one tiny request through your own `claude`
  CLI and prints the tools your agent loads, your `ENABLE_TOOL_SEARCH` setting and the fixed per-turn
  input-token count. `--compare core` sends a second request with the `core` profile's deny list on the
  command line (no file is changed) and prints the count after. Each request costs a fraction of a cent, and
  the command asks before it sends anything (`--yes` skips the question).
- `aletheore tokens profile core|core+web [--project DIR]` shows the exact entries it would add to
  `permissions.deny` in the project's `.claude/settings.json` and applies them only after you type `yes`
  (`--yes` skips the question). `core` keeps Bash, Read, Edit, Write, Grep, Glob, Task and ToolSearch, plus
  every MCP tool, and denies the other built-in tools (scheduling, artifacts, worktrees, notifications, web).
  `core+web` also keeps WebFetch and WebSearch.
- `aletheore tokens profile off` removes exactly the entries it added and nothing else. It never touches your
  user-level settings, and a settings file it cannot parse is left unchanged.

The profile is off until you apply it. A tool the profile denies is unavailable to the agent in that project, so
switch to `core+web` or `off` if your work needs it.

### `aletheore tokens meter`

The meter reports local savings observed from two event families: an unchanged full-file reread denied by the opt-in read
guard, and an MCP evidence-query or semantic code-search response shortened by the output budget. It shows today,
this Monday-start week, and all-time totals per source. It stores only timestamps and byte/character counts under
`.aletheore/token_meter/events/`; it does not store paths, file contents, MCP payloads, or agent transcripts.

Open **Token savings meter** from the home menu for Aletheore's monochrome report and actions to refresh, choose a
project, or review and enable the read guard. The regular command uses the same report design. The `--plain` option
keeps the single-line output for scripts.

```bash
aletheore tokens meter
aletheore tokens meter --plain  # one line for a status display or script
```

The website uses the reusable A-mark mascot with matching idle, typing, working, explaining, reading, review, success,
caution, wave, walk, and jump poses. The site's reduced-motion setting keeps it still; the CLI report stays text-based.
“Measured” refers to byte/character sizes directly
observed by the hook or MCP server. Token figures are **estimates**, using `ceil(bytes / 4)` for denied rereads and
`ceil(serialized characters omitted / 4)` for shortened MCP responses. The model tokenizer and counterfactual agent
behavior are not visible to Aletheore, so the figures are not model-reported token usage. Dollar values are not
shown. Profile application is reported as configuration only; its per-turn savings remain unmeasured.

The read guard stays opt-in. If it has not recorded events, the meter says that savings are unmeasured. To enable
it for the current project, run `aletheore tokens meter --enable-read-guard`. Aletheore first prints the exact
project-local `.claude/settings.local.json` hooks and ownership sidecar it would add, then requires you to type
`yes`. A decline changes nothing. Use `aletheore tokens meter --disable-read-guard` to remove only the hook entries
Aletheore added. Restart Claude Code after enabling or disabling. The hooks (this one, `evidence-snippet` and `hallbook hook`) start Python with `-P`, so a repository's own `aletheore/` package or `json.py` is never imported into them. Running `--enable-read-guard` again rewrites entries from an earlier version that lacked `-P` in place, and `--disable-read-guard` removes either shape. Entries you pasted yourself from `evidence-snippet` or `hallbook hook` are not touched: run the snippet command again and replace the old entry. The read guard records only in a repo that already
has `.aletheore/` state (for example, after a scan); setup does not create scan state.

Metering begins when this version records events, so earlier activity is not reconstructed. A denied reread's byte
size is not necessarily its exact model-token cost or a saving if the agent no longer has the earlier content.
MCP omission counts measure the serialized result-size difference, including the truncation marker; later page requests
are not counted as savings. Missing event history means no events have been recorded yet. Corrupt event files are
skipped with a warning and can make totals incomplete. Delete `.aletheore/token_meter/` in that repo to clear the
meter history.

### `aletheore shield`

A local safety net for AI-written changes in a Git repository: a guard that reports on a change,
checkpoints you can restore, and a receipt per agent session. It makes no model call and needs no
account. Shield is built for Claude Code hooks plus a Git pre-commit hook.

```text
aletheore shield setup [--path DIR] [--yes]
aletheore shield status [--path DIR]
aletheore shield undo [REF] [--path DIR] [--yes]
aletheore shield off [--purge] [--path DIR] [--yes]
aletheore shield check [--no-lookups] [--path DIR]
aletheore shield [--path DIR] [--yes]
```

- `setup` prints the plan (every file it will create or edit, with a diff, and the network note)
  and asks you to type `yes`. `--yes` skips the question; without a terminal and without `--yes`
  nothing is changed. Setup is applied first; if the repository has no evidence yet, a quick local
  scan follows, and a failed scan only prints a warning. Run again on a repository where Shield is
  on, it shows only what needs updating (for example hook entries in the old command format, or a
  removed Git hook block) and otherwise says there is nothing to change.
- `status` prints whether Shield is on, the checkpoint count, the latest receipt, notes on anything
  missing, and the next commands. It changes nothing.
- `aletheore shield` on its own is shorthand: `setup` while Shield is off here, `status` once it is on.
- `--path DIR` selects the repository (default: the current directory). Given to `shield`
  itself, `--path` and `--yes` also apply to the subcommands.
- `undo [REF]` lists the newest checkpoints and restores the one you pick. `REF` is a full ref, its
  short name (the part after `refs/aletheore/checkpoints/`) or a unique ending. With `--yes` and no
  `REF`, the newest checkpoint is used. Before writing, it shows the files it will write, files it
  leaves in place (not in the checkpoint; never deleted), files it will not touch because
  restoring them is not safe, and files the checkpoint never captured (secret-looking names, size
  caps), which it cannot restore. It takes a safety checkpoint first and prints the command that undoes the undo.
- `off [--purge]` removes the hooks Shield registered, its block in the Git hook, its block in
  `.git/info/exclude` and its config, and puts back any settings file it edited. Checkpoints and
  receipts are kept; `--purge` also deletes the checkpoint refs, `.aletheore/shield/` and the hook
  state. Scan evidence in `.aletheore/` is never removed. While it exists, a one-line git
  exclude for `.aletheore/` stays; delete `.aletheore/` and run `off` again to drop it. If another
  linked worktree still uses Shield, the shared Git hook block is kept. The output sorts each file
  under "Restored to how they were" (the exact bytes from before setup, used when nobody changed the
  file since Shield wrote it), "Removed Shield's entries from" (only Shield's entries or block taken
  out, for example when the read guard added its own hooks to the same settings file afterwards)
  or "Removed". Empty hook lists are deleted only when Shield created them.
- `check [--no-lookups]` runs the guard now over the current changes against `HEAD` (budget
  6 seconds). `--no-lookups` skips registry lookups. It prints one line per finding
  (`warn:` or `info:`, a message and, in brackets, where) followed by a `not checked:` line for
  anything skipped, or `No findings; every check ran.` when both are empty.

**What setup changes.** `.claude/settings.local.json` (four hook entries; merged, never
overwritten; personal, not committed), the Git `pre-commit` hook (a block between
`# >>> aletheore shield >>>` and `# <<< aletheore shield <<<`), a marked block in
`.git/info/exclude` covering `/.aletheore/` and `/.claude/settings.local.json`,
`.aletheore/shield/config.json`, and private records in `<git dir>/aletheore-shield/`. A file Shield
cannot edit safely (invalid JSON, a symlink, read-only, tracked by Git, a hook that is not a shell
script or lives outside the Git directory) is not written; the plan shows the text to add yourself.

**Hook events.** Each runs `python -X utf8 -P -m aletheore.shield.hooks <event>`, always exits 0 and has
a hard time limit. `-P` keeps the hook's current folder, your repository, off Python's import path, so
files in the repository (an `aletheore/` folder, a `tree_sitter.py`) can never run inside the hook; the
`pre-commit` block and the background refresh are started the same way. The four Claude Code entries use the executable-plus-arguments form (`command` is
the interpreter, `args` the rest), so no shell parses them and paths with spaces or backslashes need
no quoting on any platform. Earlier Shield versions wrote each entry as one shell-command string, or
without `-P`; `aletheore shield status` notes such entries, and `aletheore shield setup` shows them as an edit that
replaces each one in place, keeping any other fields (such as a `timeout`) you added to it.
`aletheore shield off` removes either form. Only the exact shapes Shield writes count as its own: an
interpreter with `-X utf8 -P -m aletheore.shield.hooks <event>` (or the older `-X utf8 -m ...`) as `args`, or the old four-word string
`<python> -m aletheore.shield.hooks <event>`. A hook of yours that runs the module any other way (a
wrapper, extra flags, a chained command) is left alone. The Git `pre-commit` block is a
`sh` script, so it quotes the interpreter path for `sh` (with forward slashes on Windows, where Git
for Windows' `sh` runs it).

| Event | Fired by | What it does | Limit |
| --- | --- | --- | --- |
| `pre-edit` | Claude Code `PreToolUse` (Edit, MultiEdit, Write) | Saves the session's base evidence once and checkpoints the working tree; prunes old checkpoints, and base evidence copies older than 7 days, at most hourly | 2 s |
| `post-edit` | `PostToolUse` (same tools) | Runs the guard without registry lookups; gives the agent only findings that differ from the last ones it was given | 2 s |
| `turn-end` | `Stop` | In a session that edited, runs the guard with registry lookups and shows the user text that differs from the last turn-end text | 8 s |
| `session-end` | `SessionEnd` | Writes the receipt (without registry lookups), deletes the session's base evidence copy, prunes old checkpoints, drops the session state | 8 s |
| `pre-commit` | Git `pre-commit` | Prints the guard text to stderr, each line prefixed with `aletheore shield:` | 8 s |

**Speed.** The guard lists the change once per run (three Git calls) and parses only the dependency
manifests in folders where a manifest changed; the base side of each manifest folder is parsed once and
cached by its files' Git blob ids (and the Aletheore version) in `<git dir>/aletheore-shield/pins-cache.json`.
Its time budget (1.5 s after an edit, 6 s at turn end, session end and commit) is checked before every
step and bounds every Git call, not only registry lookups, which run last so a slow registry cannot cost
the local checks. A step that would start with no time left is listed as `time budget reached; ...
skipped`, and manifest additions that could not be compared with the base in time are listed as not
checked, never as new. A step already running is not interrupted: parsing one manifest folder, loading
`.aletheore/air.json`, and reading the repository's `package.json`, `pyproject.toml` and similar files
for local package names finish once started, so a run can end slightly after its budget (the hook's
hard limit still applies). Measured with registry lookups off, median of 5 runs, macOS, on a
9,400-file copy of this repository / a generated 9,350-file repository: `pre-edit` 0.66 / 0.47 s for
the first edit of a session and 0.60 / 0.47 s later (the checkpoint walks and stats the whole working
tree, so this one grows with the repository), `post-edit` 0.56-0.61 / 0.75-0.8 s with or without a
manifest change, `turn-end` 0.62 / 0.78 s, `pre-commit` 0.59 / 0.57 s, `session-end` 1.3 / 1.2 s.

The hooks act on the session's own repository (the one Claude Code runs in). An edit in another
repository, such as a nested repository, submodule or sibling folder, is checkpointed and guarded only
if `aletheore shield` was set up in that repository; otherwise nothing is written to it.

Session state is one small JSON file per session in `<git dir>/aletheore-shield/hook-<session>.json`,
outside the working tree; files of sessions that never ended are removed after 7 days. Every
read-modify-write of that folder, of the refresh marker and of the registry cache takes one bounded OS lock
(`flock` / `msvcrt`, released by the OS if a hook is killed); when it stays busy the write is skipped,
never done without the lock. Checkpoints are commits under `refs/aletheore/checkpoints/<worktree>/`,
built with Git plumbing so your index, branches, stash and working tree are not touched. They hold
tracked and untracked files minus ignored files, secret-looking files (such as `.env`, `.env.local`, `prod.env`,
`app.env.production` and backups of them such as `prod.env.bak`, `*.pem`, `*.key`, `*.p8`, `id_rsa*`, `credentials*`, `*.tfvars`, `terraform.tfstate*`,
`service-account*.json`, matched by file name on any platform; `values.env.yaml`, `.env.example`,
`.env.sample`, `.env.template` and source code such as `credentials.py` are kept), Shield's own
folder and files over the size caps. Receipts are Markdown files in `.aletheore/shield/receipts/`.

**What the guard checks.** Weakened checks: a test removed (its name is nowhere else in the code, and no
changed file holds much the same test), a test that ran and is now always skipped, `.only`, a test with fewer
assertions, more comments that silence a type checker, linter or coverage tool, more CI steps allowed to
fail, and a lower coverage minimum. Python, JavaScript/TypeScript, Go, Rust, Java, Kotlin, C#, Ruby, PHP
and Swift; no scan is needed. The agent is told about skips, `.only`, silenced checks and CI changes right
after the edit; removed tests and dropped assertions wait for turn end, commit and `shield check`, because
a test being moved looks removed halfway. New dependencies from manifest additions and new imports (PyPI and npm
only; each is checked for existence, age and a near match to a popular package); files that import
the changed files and candidate tests; changed function signatures, stated per file that imports the
module; and new secret and import-cycle findings against the session's base evidence. Vulnerability and
layer-convention findings appear only when the evidence came from a full `aletheore scan`: Shield's
first scan and its background refresh do not run those checks (the refresh carries the last full
scan's results forward). Messages give facts and counts, not advice.

**Exit codes.** `shield`, `setup`, `status`, `undo` and `off` exit 0 on success or when nothing
needed doing, and 1 when the path is not a Git repository, setup is blocked or fails (it is rolled
back), or nothing could be asked because there is no terminal and no `--yes`. `check` exits 0 even
when it finds problems; it exits 1 only when the path is not a Git repository. Errors and refusals
are printed to stderr as `error: ...`; plans, status and reports go to stdout.

**Network.** Only with registry lookups on, and only at turn end, commit and `check` (never after an
edit or at session end): the package name goes to `pypi.org` or `registry.npmjs.org`. Versions, paths
and source are not sent. Answers are cached for 24 hours (at most 2,048 names and 1 MiB; a larger file is
ignored) in
`~/.cache/aletheore/shield-registry-cache.json` (under your user profile on Windows), outside the
repository; `off --purge` does not delete it. Set
`ALETHEORE_SHIELD_OFFLINE=1` (also `true` or `yes`) or `"registry_lookups": false` in
`.aletheore/shield/config.json` to turn lookups off; the guard then lists the names as not checked.
The setup screen prints the active network plan.

**Limits and known gaps.**

- A hook never blocks a commit or an agent turn, and the guard never stops the agent. Errors a hook
  swallows are explained on stderr (never stdout) when `ALETHEORE_HOOK_DEBUG=1` is set; a receipt that
  could not be built is always reported there.
- Evidence is read from `.aletheore/air.json` as it is on disk. If it is older than a changed
  file, the dependents, signature and new-risk checks are skipped and reported as not checked; a
  background refresh is started instead of a re-scan inside the hook (at most once a minute, but
  right away once the previous refresh has finished if a file changed after it started). The
  refresh never edits `.gitignore`.
- A deleted file that the scan still lists also counts as newer than the evidence (a refresh is
  requested, at most once a minute).
- Registry lookups do not run per edit, only at turn end and commit; at most a fixed number of
  names are looked up per run, and the rest are listed as not checked.
- A near match to a popular package is an `info` line by itself; it is a `warn` only when the registry
  also shows the name does not exist or is recent. The line says whether the registry was not asked or
  the lookup failed.
- Only PyPI and npm are checked; other ecosystems are reported as not checked.
- A weakened check is a fact, not an accusation: removing a feature removes its tests. A test replaced by a
  different one is reported as removed. Conditional skips (`skipif`) are not reported, assertions made in a
  helper are not counted, and the change is compared with `HEAD`, so what was already committed is not seen.
- JS/TS imports are read with the tree-sitter TSX parser. A file it cannot parse within 1 s (hostile or
  badly broken text) is listed as not checked. Git-ignored registry configs (`.npmrc`, `pip.conf`, ...)
  are read too, so a private registry is respected even when its config is not committed.
- A moved or renamed import cycle is not reported as new (a renamed member is told by its file name or by
  its contents being at least half the same); a new file closing a loop that an old member left, or an
  unrelated new file taking a deleted member's place in the loop, is.
- Dependency and signature findings are import-level (which files import a module), not call-level.
  Candidate tests are suggestions and are not run.
- Undo never deletes a file. It restores bytes the way `git checkout` would, following your
  line-ending and filter settings, so a restored file can differ in line endings from the checkpoint
  blob. It refuses paths under symlinks, inside nested repositories or outside the repository.
- Checkpoint refs are ordinary Git refs; `git push --mirror` would push them.
- Tools that generate Git hooks (pre-commit, lefthook, husky) can overwrite Shield's block in the
  `pre-commit` hook; `aletheore shield status` then notes that the Git hook is not installed, and
  `aletheore shield setup` puts the block back.
- Shield is designed for macOS, Linux and Windows. The CI jobs for all three run the unit tests and a
  CLI smoke test that sets Shield up, runs its four hook entries without a shell and turns it off;
  hooks have not been exercised against a real Claude Code session on Windows.

### `aletheore council`

A sealed room where people and their coding agents work together. It runs on the host's own machine, and in a sealed room the
messages, plans and files are encrypted end to end. Council is part of every install (`pip install aletheore`); it used to be
the `council` extra, and `pip install 'aletheore[council]'` still installs Council (pip warns that the extra no longer exists). If its packages are missing from a damaged install,
`aletheore council` says what is missing and how to repair it.

```text
aletheore council            # the commands, and the same list through the menu
aletheore council setup      # this device's identity and four safety words
aletheore council start --repo DIR --host NAME
aletheore council invite-link --room ROOM --me NAME
aletheore council approve-join REQUEST_ID --room ROOM --me NAME
```

The home menu has a **Council** entry next to Hallbook. It walks through the steps in order (set up this device, start a room, invite
someone, see who is waiting, let someone in, join with a link, open a room), asks only for what each step needs, and remembers your
name and the room between steps. **Let your agent set rooms up** shows how to add the `council-control` MCP tools, which can start a
room, make an invitation and define an area but cannot approve anyone. **All Council commands** lists every command, and the same
commands are in **All commands → Agents and skills → council**. The `council` command alone does the same job as
`aletheore council`. Council has not had an independent security review yet; see `council/docs/security-model.md`.

### `aletheore hallbook <subcommand>`

Browse, search, inspect and manage Aletheore Hallbook, the bundled library of vetted coding-agent skills and your own custom skills.

- **`list [--category CATEGORY] [--json]`** — list curated and custom skills, optionally filtered to one category.
- **`get <skill_id>`** — print a skill's markdown content.
- **`categories [--json]`** — show the shelves and categories with skill counts.
- **`search <query...> [--category CATEGORY] [--limit N] [--json]`** — find skills by what you are about to do (for example `aletheore hallbook search "flaky test"`); `--limit` accepts `1` to `50` (default `10`).
- **`snippet`** — print the short instruction to paste into `AGENTS.md` or `CLAUDE.md` so your coding agent uses Hallbook.
- **`suggest [--mode hint|inject]`** — read a `UserPromptSubmit` hook JSON payload from stdin and suggest a matching skill (`--mode` defaults to `hint`). Intended for a coding agent's `UserPromptSubmit` hook rather than typing by hand.
- **`hook [--mode hint|inject]`** — print the Claude Code `UserPromptSubmit` settings JSON snippet to paste into `.claude/settings.json` or `~/.claude/settings.json` (`--mode` defaults to `hint`). Intended for setting up a coding agent's `UserPromptSubmit` hook rather than typing by hand.
- **`files <skill_id> [--json]`** — list a skill's companion files (references, scripts and templates).
- **`get-file <skill_id> <path>`** — print one companion file of a skill.
- **`info [skill] [--licence | --license] [--json]`** — show a skill's licence, copyright holder and source (or, with no argument, the catalogue summary in numbers). Pass `--licence` (alias `--license`) with a skill id or unambiguous bare name to print its full licence text; `--json` cannot be combined with `--licence`.
- **`add <name> <file>`** — add a custom skill from a local UTF-8 markdown file (up to 1 MB; front matter optional), stored as `custom/<name>` (letters, digits, `-` and `_`, up to 64 characters).
- **`remove <name>`** — remove a custom skill (`custom/<name>`).

Five subcommands accept `--json` for machine-readable output: `list`, `categories`, `search`, `files` and `info`. `suggest` and `hook` exist to wire Hallbook into a coding agent's `UserPromptSubmit` hook (for example Claude Code's settings file) rather than for everyday interactive use.

### `aletheore query <kind> [target]`

Answers one targeted question from an existing `air.json`, without re-scanning or an LLM
call.

```bash
aletheore query imports app/routes.py --path .
aletheore query imported-by app/routes.py --path .
aletheore query symbols app/routes.py --path .
aletheore query symbol-source app/routes.py handle_login --path .
aletheore query branch main --path .
aletheore query ownership --path .
aletheore query secrets app/routes.py --path .        # findings within just that file
aletheore query vulnerabilities --path .
aletheore query licenses --path .
aletheore query endpoints --path .
aletheore query cluster app/routes.py --path .
aletheore query layer-violations --path .
aletheore query dead-code --path .
aletheore query hotspots --path .                     # files with churn/co-change and recent bugfix history
aletheore query database --path .                     # detected ORMs, connection strings, migrations
aletheore query infrastructure --path .                # detected Docker/CI/IaC config
aletheore query environment-variables --path .
aletheore query column-use users.email --path .
aletheore query evidence-for-endpoint "GET /users/:id" --path .
aletheore query observed --path .                     # what ingested OpenTelemetry traces reached (see ingest-traces)
aletheore query observed "GET /users/7" --path .      # one endpoint, as a template or a concrete path
aletheore query observed handle_login --path .        # one function, by name or FILE:NAME
aletheore query evidence-for-symbol handle_login --path .
aletheore query evidence-for-dependency requests --path .
aletheore query changes --path .              # diff against the previous history snapshot
aletheore query search-codebase "how does auth work?" --path .
aletheore query answer "how does auth work?" --path . --agent ollama
```

Hotspot bug-fix counts are keyword matches over the bounded recent commit subjects for each file;
they are historical review signals, not verified bug labels. The accompanying truncation field says
when that per-file sample omits older commits.

`dead-code` and `error-handling` print a whole repo, which is often far more than a question about one folder needs.
They accept `--under <dir>`, `--exclude <name>` and `--no-tests` (same meaning as on `dependents`) and then list only
the matching paths, plus a `scope` block saying how many entries were left out. Counts that are not per path
(`by_error_type`, `unused_dependencies`) stay repo-wide, and `error-handling` still carries the caps applied when the
scan was written (`truncated`). Other kinds reject these flags.

`search-codebase` returns TOON-encoded semantic retrieval results from the local index.
`answer` retrieves code chunks from that same index, gates low-confidence matches, and then
uses the selected provider's simple completion path to answer with citations.

**Exit codes.** `query` exits 0 when it printed an answer, including an empty one, when no kind was
given and it listed them, when `changes` has no earlier snapshot to compare against, and when you
decline the consent prompt of `answer`. It exits 1 when there is no answer to give: the kind is
unknown, the path does not exist, there is no usable scan (or no search index, for
`search-codebase` and `answer`), a required target or `--language` is missing or not valid, the
target is not in the scan, `schema` was not mapped by the scan, no agent is available for `answer`,
or `--under`, `--exclude` or `--no-tests` is used with a kind that does not support it. It exits 2
when an option value or the path itself is invalid, such as `--k 0`.

### `aletheore locate <query> [path] [--json]`

Finds where the names in `query` are defined and prints the code for each match: a `path::Name Lstart-end` header and the
source (cut at 40 lines), best matches first. It needs a prior `aletheore scan`. Exits 1 when nothing matches. Pass `--json`
for the same matches as data (`path`, `name`, `kind`, `start_line`, `end_line`, `source`, `lines_omitted`), plus `truncated`
and `changed_since_scan`; with no match it prints an empty `matches` list and still exits 1.

```bash
aletheore locate "parse config" .
aletheore locate "parse config" . --json
```

### `aletheore dependents <file> [path]`

Lists every file that imports `<file>`, directly or through a chain of other imports, as one complete,
deduplicated, sorted list. Use it for "what depends on this file?" questions instead of looping over
`query imported-by` by hand.

```bash
aletheore dependents src/click/_compat.py --under src --exclude tests
```

- The target can also be a directory: all files directly in it are treated as one package, which is the natural unit for
  Go (`aletheore dependents internal/js --packages`). `--packages` lists one line per importing directory instead of one
  per file.
- `--no-tests` leaves out test files (`tests/` style directories and test-shaped names such as `test_x.py`,
  `x_test.go`, `x.test.ts`, `x.spec.js`, `XTest.java`).
- `--under <dir>` keeps only files below a directory (repeatable).
- `--exclude <name>` drops files under a directory with that exact name, or with that exact file name (repeatable).
  It matches whole path parts, so `--exclude locale` does not drop `middleware/locale.py`.
- The last paragraph of the output states what the list covers: static imports of the file's language, how many
  modules were indexed, how many files could not be parsed, and whether any listed file changed after the scan.
  Imports built at run time (`importlib`, `__import__`) are not tracked.

**Exit codes.** `dependents` exits 0 when it printed the list, also when nothing imports the file. It
exits 1 when the path does not exist or is not a directory, when there is no usable scan, or when
`<file>` is not in the scan. It exits 2 when `<file>` is missing, the positional PATH and `--path`
name different folders, or the path is invalid.

### `aletheore cycles [path]`

Lists every circular import dependency in the repo, with an example chain for each group of files that
import each other in a circle.

```bash
aletheore cycles                                 # every group, repo-wide
aletheore cycles --under src/billing --exclude tests
```

- `--under <dir>` and `--exclude <name>` (both repeatable) scope the answer. Cycles are still found over the
  whole graph, so a cycle that runs through files outside `<dir>` is not missed, but only files inside the scope
  are listed, as one flat list followed by a one-line summary per group.
- `--exclude` matches whole path parts, so `--exclude locale` does not drop `middleware/locale.py`.
- The closing paragraph states the coverage: static imports only, modules considered, and whether any listed file
  changed after the scan. Imports built at run time (`importlib`, `__import__`) are not tracked.

**Exit codes.** `cycles` exits 0 when it printed the report, whether or not it found any cycles, so the
exit code alone cannot be used to fail a build on a cycle. It exits 1 when the path does not exist or
is not a directory, or when there is no usable scan. It exits 2 when the positional PATH and `--path`
name different folders, or the path is invalid.

### `aletheore usages <symbol> [path] [--under DIR] [--exclude NAME] [--resolved-only] [--json]`

Lists every call site and reference to a function or class across the repo, with the matching source line, grouped per
definition. Needs a prior `aletheore scan`.

```bash
aletheore usages add_tax
```

The report ends with a `Coverage` paragraph, left out here:

```text
Defined (1):
shop/prices.py:10 (function)

shop/prices.py:10 (function) - Resolved calls (2):
  shop/cart.py:5: return sum(add_tax(SalePrice(a)) for a in amounts)   in cart_total   [resolved]
  tests/test_prices.py:5: assert add_tax(Price(10)) == 12.0   in test_add_tax   [resolved]

Textual matches not resolved to a call or reference (2):
  shop/cart.py:1: from shop.prices import SalePrice, add_tax
  tests/test_prices.py:1: from shop.prices import Price, add_tax
```

- The symbol is a function or class name as it appears in the scan; `FILE:NAME` or `Class.method` picks one definition.
  An unknown name is an error (exit code 1).
- Resolved calls come from the call graph and show the calling function and the edge's confidence. References that are
  not calls (a base class, a type annotation, a function handed on as a value) are listed apart. Textual matches are
  other places the name appears, so they can include comments, strings and unrelated symbols with the same name.
- `--resolved-only` hides the textual matches and says how many it hid. A definition the call graph cannot answer keeps
  them.
- `--under <dir>` and `--exclude <name>` (both repeatable) scope the hits, as in `dependents`.
- `--json` prints one object: `definitions`, `usages` (every hit with `path`, `line` and `text`), `groups` (per
  definition: `resolved` calls with `caller` and `confidence`, and `references`), `remainder` (the textual matches),
  counts such as `total`, `left_out` and `truncated`, and `coverage`.

### `aletheore tests-for <file> [path] [--since REF] [--call-depth N] [--json]`

Lists the test files that exercise a file, found through the import graph, the file's naming convention or a resolved
call path. It selects tests; it does not run them or measure coverage. Needs a prior `aletheore scan`.

```bash
aletheore tests-for shop/prices.py
```

The report ends with a `Coverage` paragraph, left out here:

```text
1 test file(s) likely exercise shop/prices.py (direct import or naming match):
tests/test_prices.py

1 test file(s) also call into shop/prices.py through a resolved call path (depth 2), all listed above.

1 more test file(s) reach it only through other imports - lower confidence, some may not actually run code from this file (see Coverage):
tests/test_checkout.py
```

- Two confidence tiers. **Likely**: the test imports the file directly or is named for it (`test_prices.py`,
  `prices.test.ts`). **Lower confidence**: the test reaches the file only through other imports, which does not prove
  that the file's code runs. Tests that call into the file through a resolved call path are reported on their own
  line, between the two.
- `--call-depth N` (default 2): how many resolved call hops to follow. With `--call-depth 3`,
  `tests/test_checkout.py` above moves from the lower tier to the resolved call path group.
- `--since <ref>` takes the place of the file: it selects the tests for every file changed since a git ref, committed
  or not, and shows which changed file each test is for. Example: `aletheore tests-for --since main`. Giving both a
  file and `--since` is an error.
- `--json` for a file prints `likely`, `via_calls`, `transitive_only` and `all` (lists of test files; one test can be
  in more than one of the first three), `tests` (each with its `signals` and `call_hops`), the `signals` counts and
  `coverage`. With `--since` it prints `changed`, `files`, `unscanned`, `tests` (each with `for`, the changed files it
  covers) and `suite`.

### `aletheore coverage-diff [path] [--base REF] [--coverage PATH] [--fail-under N] [--json]`

Which added or changed lines did no test run? Reads a coverage report you already produced and the git diff: the working
tree against `HEAD`, or `BASE...HEAD` with `--base`. It does not run tests and needs no scan.

```bash
pytest --cov --cov-report=lcov:lcov.info
aletheore coverage-diff --base main --fail-under 80
```

- Reads LCOV, Cobertura, Clover, coverage.py JSON and Go coverprofile reports. The format of an `.xml` file is taken from
  its root element. JaCoCo files are recognised, but reports as JaCoCo writes them cannot be read yet.
- Only lines the report measured count, so comments and blank lines never count against a change.
- Changed files the report does not mention are listed and not counted. A new module that no test imports can be one,
  so read that list.
- With `--base`, a changed file that also has uncommitted edits is an error: the report would number other lines.
- A file edited after the report was written is listed too: its line numbers may no longer match.
- Exit code 1 means the percentage is below `--fail-under`; 2 means the diff or report could not be read.

### `aletheore baseline [--base REF] [--path DIR] [--confirm] [--timeout SECONDS] [--json] -- COMMAND...`

Were these tests failing before my change? Runs the test command here and, if it fails, on the base commit in a
temporary worktree, then names each failing test: caused by the change, in a test the base does not have, or already
failing. It needs no scan.

```bash
aletheore baseline -- pytest tests -q
aletheore baseline --base main -- go test ./...
```

```text
Caused by the change (pass at the base, fail here): 1
  tests/test_calc.py::test_add
Already failing at the base: 1
  tests/test_calc.py::test_sub
Base: 34dac209ff, where this branch left origin/main.
Full output: /path/to/repo/.git/aletheore-baseline/20261228T114927-bxkkywpf/here.log
             /path/to/repo/.git/aletheore-baseline/20261228T114927-bxkkywpf/base.log
```

- The base is where the branch left the default branch, or `HEAD` when it has no commits of its own. Name another with `--base`.
- Exit code 0: the change broke nothing (old failures may remain). 1: it broke a test, or a new test fails. 2: it could
  not start. 3: no answer, for example because the base run skipped the
  failing test or never got to it (a file there did not import or build); the report says why.
- Give the runner directly, without `| tail`: a pipe hides the exit code, and the full output is kept in the two files
  named at the end (the last 10 runs are kept, under the git dir).
- Ignored dependency folders (`node_modules`, `.venv`, `vendor` and similar) are linked into the worktree, not installed
  again. If the change also changed a dependency, the base runs with the new version. Workspace packages and editable
  Python installs are pointed at the base. With pnpm or Bun, an installed package that imports one of your own packages
  still gets the working tree's; the report notes it, since such a failure can be listed as already failing.
- Other ignored files, such as `.env` or build output, are not there at the base, and submodules are not checked out.
- Failing tests are read from the output of pytest, unittest, Go, Cargo, Jest, Vitest, node:test, RSpec, PHPUnit, Gradle,
  Maven, dotnet and Swift. With another runner the two exit codes are all that is compared.
- The base run, and the one of `--confirm`, ask pytest (`-rfEp`), unittest and `go test` (`-v`) to name the tests that pass.
  Other runners often do not, and then a test they do not name as failing counts as passed, unless that run skipped more
  tests or was told on the command line to stop at the first failure.
- Tests that use the same port, database or file outside the repository see what the first run left. `--confirm` runs
  new failures once more here and sets apart those that then pass.
- Shield names this command to the agent once per session, after an edit with nothing else to report in a repository with tests.

### `aletheore watch [path] [--debounce SECONDS] [--yes]`

Keeps the evidence current while you work: re-scans whenever source files change, and refreshes the search index if one
already exists (it never builds a first one). Runs in the foreground until Ctrl-C. If the repository has no scan yet,
it runs one first.

```bash
aletheore watch --debounce 1
```

After one saved edit:

```text
17:18:00 watching /path/to/shop - Ctrl-C to stop
17:18:06 1 file(s) changed (cart.py)
17:18:07 evidence updated
```

- `--debounce <seconds>` (default 2.0): how long files must be quiet before the re-scan starts, so a burst of saves is
  one re-scan.
- `--yes` (`-y`): do not ask before using a folder that does not look like a project, such as your home folder.
- These re-scans are lighter than a full `aletheore scan`;
  [Keeping evidence current](#keeping-evidence-current-on-by-default) lists what they skip, and covers the background
  watcher in `aletheore mcp`.

### `aletheore diff <old.json> <new.json>`

Compares two `air.json` files directly — new/resolved secrets, API endpoints, layer
violations, dependency vulnerabilities, architecture deltas. Powers the GitHub Action below.

```bash
aletheore diff old/air.json new/air.json
aletheore diff old/air.json new/air.json --fail-on-new-secrets
aletheore diff old/air.json new/air.json --fail-on-new-vulnerabilities
aletheore diff old/air.json new/air.json --fail-on-new-layer-violations
```

All three `--fail-on-new-*` flags can be combined; the command exits 1 if any of them find
something new.

`--format sarif` renders new secrets, dependency vulnerabilities, and layer violations as a
SARIF 2.1.0 log instead of the default JSON, for tools that ingest SARIF directly (e.g. GitHub
code scanning). Incompatible with `--full`, since SARIF needs the curated diff shape.

```bash
aletheore diff old/air.json new/air.json --format sarif
```

### `aletheore verify <report.md> [--path <repo>] [--json]`

Checks a report's `file:line` citations against a repository's evidence - works on any
markdown report, not just one `aletheore audit` produced, since it only reads the report's
text and `<repo>/.aletheore/air.json`. Exits 1 if any citation can't be verified, so it also
works as a CI gate on hand-written or third-party reports. Pass `--json` to print each
citation and its verification result as structured JSON with the same exit code. Citations
are listed in the order they appear in the report, and every unverified one carries a `reason`.

```bash
aletheore verify audit-report.md --path .
aletheore verify audit-report.md --path . --json
```

### `aletheore healthcheck [path] --base-url <url>`

Runs a GET-only live check of mapped API endpoints against a running app instance. This reads
`repository.api_endpoints` from evidence, substitutes placeholder values for path parameters
such as `<int:id>`, `{id}`, and `:id`, skips non-GET endpoints without calling them, and writes
a rotated result file under `.aletheore/healthchecks/`.

This command depends on live runtime state, so it is deliberately **not** part of deterministic
scan evidence or `aletheore diff`.

```bash
aletheore healthcheck . --base-url http://127.0.0.1:5000
```

Pass `--json` for machine-readable output: one entry per probed endpoint (method, path, status or
error, latency) plus a summary of checked, healthy, unhealthy, unreachable and skipped endpoints. The text
report and the exit code are the same either way.

```bash
aletheore healthcheck . --base-url http://127.0.0.1:5000 --json
```

### `aletheore dast [path] --base-url <url>`

Runs opt-in, low-impact dynamic checks against the mapped routes of a running application you
are authorized to assess. In its default mode, per route it sends a GET, a non-mutating OPTIONS
CORS preflight, and up to three query probes. Each query probe appends a unique marker and a single
quote to a generic or documented query parameter to check reflection and database error leakage.
On HTML responses, it checks whether a non-executable custom element is parsed as evidence to
review output encoding; it does not run script. Write requests require the separate explicit opt-in
and local body map described below. It does not follow redirects or send credentials unless you
explicitly pass headers, and caps the run at 200 routes with four concurrent workers. Response
bodies are capped at 64 KiB and truncation is recorded. It checks common response headers, cookie
flags, reflected-origin CORS, reflected input, HTML output encoding, and database diagnostic
signatures. These are review prompts, not proof of
exploitability. Results rotate under `.aletheore/dast/` and stay separate from deterministic scan
evidence. CORS preflights use the endpoint method and the probe's relevant request headers; the
scanner reports credentialed origin reflection as a major issue only when the actual GET response
allows browser reads and any required preflight allows the requested method and headers. For write
methods it reports preflight behavior as informational because it does not claim the actual response
was readable. A query probe that changes a non-5xx baseline into a 5xx response is reported
as a server-side input handling signal, separately from database error signatures and without
claiming confirmed SQL injection. CLI summaries and SARIF run properties include route and request
counts, planned versus attempted query probes, routes where active checks stopped after a 404/405/410
response, response truncations, write probes, and authorization checks.

The MCP server also exposes `aletheore_dast` when both the `write` and `network` effects are allowed.
An agent picks the target there, so the tool only accepts loopback hosts (`localhost`, `127.0.0.0/8`, `::1`)
unless the environment that starts the MCP server sets `ALETHEORE_DAST_ALLOWED_HOSTS` to a comma-separated list
of host names; the scanned repository cannot change that list. The CLI takes any URL you type.
It scans mapped routes, optionally crawls same-origin GET pages, and saves the report under
`.aletheore/dast/`; its MCP interface does not enable mutation probes. Set its
`render_javascript` argument to discover routes added by client-side scripts.

The default crawler parses returned HTML without executing scripts. For a JavaScript-rendered app,
install the optional browser extra and Chromium, then pass `--crawl --render-javascript`. The
browser intercepts requests and allows only same-origin GET/HEAD/OPTIONS paths beneath the supplied
base path; it blocks external resources and all other methods. It also caps intercepted browser
requests at 2,000 per scan, aborts excess requests, and marks the crawl as truncated in its report.
Page scripts still execute, so use an authorized test instance. External CDN assets will not load
during this mode.

```bash
pip install 'aletheore[dast-browser]'
playwright install chromium
aletheore dast . --base-url https://staging.example.test/app --crawl --render-javascript
```

When an endpoint declares common redirect parameters such as `next`, `return_to`, `redirect`, or
`url`, the scanner also checks whether a GET response points its `Location` header at a different
origin. Redirects are inspected but never followed; the probe destination is fixed and is not
included in the saved report. Crawled links retain their original query values when sent as context
for a probe, but those values are stripped from saved endpoint results.

```bash
aletheore dast . --base-url http://127.0.0.1:5000
```

Use `--format sarif` for GitHub code scanning and other SARIF consumers. `--output PATH` writes
the selected JSON or SARIF report to a chosen file.

```bash
aletheore dast . --base-url https://staging.example.test --format sarif --output dast.sarif
```

For APIs whose routes are not fully available to static mapping, add a local OpenAPI or Swagger
document. Its GET operations are merged with mapped routes; mutation operations are skipped by
default. OpenAPI path parameter examples, enum values, and basic schema types are used to form
concrete probe URLs instead of substituting every identifier with `1`. Bounded local `$ref`
references for path items, parameters, and parameter schemas are resolved; remote references are
not fetched.

```bash
aletheore dast . --base-url https://staging.example.test --openapi ./openapi.yaml
```

To probe OpenAPI POST/PUT/PATCH/DELETE operations or crawler-discovered POST forms, provide a local
body map keyed by `"METHOD /path"` and pass both `--allow-write-methods` and `--request-bodies`.
JSON body entries send up to three probes, changing one primitive field at a time. A `no_body`
entry sends one request. Use JSON for API bodies or `application/x-www-form-urlencoded` for HTML
POST forms. These requests can create, change, or delete server data, so use disposable test
records on an authorized test instance. The body map is read locally and neither its values nor
probe payloads are saved in results.

```json
{
  "POST /api/items": {
    "content_type": "application/json",
    "body": {"name": "disposable-test-item", "description": "test"}
  }
}
```

For an HTML form, the map can use its named controls and form encoding:

```json
{
  "POST /search": {
    "content_type": "application/x-www-form-urlencoded",
    "body": {"q": "disposable sample", "page": 1}
  }
}
```

```bash
aletheore dast . --base-url https://staging.example.test --openapi ./openapi.yaml \\
  --allow-write-methods --request-bodies ./dast-bodies.json
```

For a web application without an API spec, `--crawl` discovers same-origin HTML links and GET
forms by default. With both write opt-ins above, it also maps URL-encoded POST forms and probes a
form only when its exact method and path has a body-map entry. The crawler stays below the supplied
base path, skips external links and unsupported form encodings, and defaults
to at most 50 pages and link depth 2. Set `--max-pages` (up to 200) and `--max-depth` (up to 5)
to adjust that bounded crawl.

```bash
aletheore dast . --base-url https://staging.example.test/app --crawl
```

For authenticated routes, pass one or more request headers. Keep credentials in environment
variables or another secret store; header values are sent with active probes and are never included
in saved DAST results.

```bash
aletheore dast . --base-url https://staging.example.test --openapi ./openapi.yaml \
  --header "Authorization: Bearer $STAGING_TOKEN"
```

To check authorization boundaries, name the allowed roles for specific GET routes in a local JSON
file. Add each role's credential header with repeatable `--role-header role=Name: value` options;
values can come from environment variables. Only configured routes are compared, using GET requests.
A 2xx result for a role absent from that route's allowlist is reported for review. A 401/403 for an
allowlisted role is also reported so you can catch invalid credentials or an inaccurate rule.
Redirects are not followed, and status-only results can still need manual interpretation (for
example, a public route may intentionally return 2xx).

```json
{
  "GET /admin": ["admin"],
  "GET /reports": ["admin", "analyst"]
}
```

```bash
aletheore dast . --base-url https://staging.example.test --openapi ./openapi.yaml \\
  --role-header "admin=Authorization: Bearer $ADMIN_TOKEN" \\
  --role-header "analyst=Authorization: Bearer $ANALYST_TOKEN" \\
  --role-header "anonymous=" \\
  --access-rules ./access-rules.json
```

Only run this against systems you own or have permission to test. DAST findings are review
prompts, not proof of exploitability. The scanner accepts existing credentials but does not
perform login flows, manage sessions, or infer access rules; role comparisons require an explicit
allowlist supplied by the operator.


### `aletheore runtime-error [path] [--file <trace>] [--commit <sha>]`
**Exit codes.** `healthcheck` exits 0 when every endpoint it probed answered with a 2xx or 3xx status,
and when there was nothing to probe. It exits 1 when any probed endpoint was unreachable or answered
with another status, and when it could not run: the path does not exist or is not a directory,
`--base-url` is missing or is not an http(s) URL, or there is no usable scan. It exits 2 when the
positional PATH and `--path` name different folders, or the path is invalid.

### `aletheore runtime-error [path] [--file <trace>] [--commit <sha>] [--json]`

Resolves a pasted stack trace (Python, Node, Java, Go, Rust, Ruby, PHP, .NET, and pytest output) to the functions it names in
this repository. It needs a prior `aletheore scan`. The trace comes from stdin or `--file`; only the exception, file, line,
function and (when the trace prints it) the source line of each frame are read. A trace pasted from a log with a timestamp
prefix on every line, or JSON-escaped on one line, is read too. A chained exception prints the exception finally raised,
then `caused by:` and the earlier ones.

Frames print innermost first with a confidence: `exact` (the enclosing function was found), `inferred` (the file matched but
no function covers the line, or the code may have changed), `weak` (several files share the name, or the code changed so that
no function can be named) or a note that the frame is a library frame or not in this scan. Pass `--json` for machine-readable
JSON containing the exception, resolved frames, and any chained `causes`. Exit code 1 means no stack frame was found.

```bash
pytest 2>&1 | aletheore runtime-error .
aletheore runtime-error . --file crash.txt
aletheore runtime-error . --file crash.txt --commit 3f2a9c1    # the commit the crashing code was built from
aletheore runtime-error . --file crash.txt --json              # machine-readable JSON output
```

**A trace from older code than the scan.** A line number points at whatever is there now, so the answer is checked three ways
and each check can only lower the confidence, with the reason printed under the frame: the function name the trace printed
against the function now at that line (not for Rust yet); the source line the trace printed (Python, Ruby, pytest, and the first frame of an
uncaught Node error) against the file; and whether the file was modified after the scan. Pass `--commit` when you know which
commit crashed: files that differ from it are downgraded, which also covers the languages whose traces carry nothing else to
compare. Without a commit, a Java, Go or PHP crash in code that was edited above the crash line, inside the same function,
can still show the old line number.

### `aletheore impact [TARGET ...] [--diff [--base <ref>]] [--depth N] [--limit N] [--candidates N] [--check-columns] [--json]`

What a change reaches, from the evidence a scan stored. It needs a prior `aletheore scan`. Give it `FILE` or `FILE:SYMBOL`
(`Class.method` works), or `--diff` for the working tree against `HEAD` (untracked files included), or `--diff --base main`
for what the current branch changed since it left `main`.

```bash
aletheore impact src/app/billing.py:Billing.charge
aletheore impact --diff
aletheore impact --diff --base main --depth 4 --json
```

The answer lists, each entry with file:line evidence:

- **changed**: the symbols and files the input resolved to; for a diff, which functions were modified, added or removed.
- **callers**: transitive callers from the call graph, nearest first, with the call site and the weakest edge confidence on the path.
  `--depth` (default 3) and `--limit` (default 200) cap it; the total is always counted and a cut says so.
- **endpoints** whose handler is changed or reached, with observed traffic when OpenTelemetry traces were ingested.
- **tests** that reach the change through the call graph, import and filename candidates the graph did not show (strongest first,
  cut at 25 with the total counted; `--candidates 0` lists them all), and **changed or reached symbols no test reaches**. A call path
  says a test can reach the code, not that it runs the changed lines.
- **importers** that import a changed file but were not shown to call it (the fallback for dynamic dispatch).
- **signature changes** (diff input): functions whose parameters changed incompatibly with their callers.
- **dropped columns** (diff input, only with `--check-columns`): code that still uses a database column the change drops or renames. It is off by
  default because only 10 of 33 reports were real problems when measured. Details: [`docs/column-use.md`](../docs/column-use.md).
- **risk**: two separate signals, because they predict different things and blending them was worse for both.
  - **The level** (low, medium, high, plus the raw file risk score) answers "does this code tend to get fixed again?". It is the
    riskiest changed file's churn-and-size score (medium from 0.6, high from 0.9), raised by *severity floors*: an incompatible
    signature change, an endpoint with observed traffic, or a very wide reach (over 20 callers is medium, over 100 high). On 240 fresh
    changes the level scored AUC 0.68 (20%, 45% and 63% of low, medium and high changes were fixed again), and the raw score alone
    scored 0.77 on 960 changes from eight other repositories, so read the number, not just the band. Mostly this says the code is busy.
  - **Change size** (diff input only) answers "will a later fix rewrite the lines this change adds?". It is lines added (small under 5,
    medium, large from 30). Traced by git blame, 4.6%, 10.5% and 17.2% of small, medium and large changes were later fixed that way
    (AUC 0.71 on 960 changes, 0.63 on 600 held out). Rare in absolute terms: most large changes are never fixed this way.
  - Callers reached predicted neither outcome, so they matter only through the floors, which are judgement, not calibrated. Untested
    symbols and thin call-graph coverage are notes and never move the level. Details: `benchmarks/change-impact/RESULTS.md`.
- **coverage and limits**: the call graph's own numbers (edges, unresolved call sites, truncation, languages that failed, the share
  of call sites resolved per language) and what the answer cannot see. This is static evidence: behaviour change is not inferred,
  and a function with no callers listed may be uncalled or called in a way the graph cannot resolve.

A diff is mapped onto the scanned symbols only when the scan is of the code the diff starts from (or, when edits were in place
at scan time, ends at). Otherwise only the files are listed and the answer says to run `aletheore scan` first. The scan records the
commit it describes and whether the working tree was dirty (evidence 0.11.0) for this.

### `aletheore explain <symbol> [path] [--json]`

What a symbol is, who calls it, what it calls, the tests that reach it within two calls, and its file's churn and owners.
Each edge shows its confidence. All three graph commands in this group read only the code graph index,
`.aletheore/graph.db`, which `aletheore scan` writes; without it they print `error: no code graph index; run 'aletheore scan'
first` and exit 1. A symbol is a name, `FILE:NAME`, `Class.method` or a full `path::name` id; an unknown one prints
`error: no symbol matches 'Nope'` and exits 1. `ALETHEORE_NO_CODE_GRAPH_READS=1` makes the commands that can also answer
from `air.json` (`usages`, `dependents`, `tests-for`, `impact`) ignore the index; it does not change these three, which have
no other source. `--path` is an alias for the repository path argument.

```bash
aletheore explain cart_total
```

```text
shop/cart.py::cart_total  (function, shop/cart.py:4-5, public)

Callers (1: 1 resolved):
  shop/checkout.py::checkout  [resolved]  line 5

Callees (2: 2 resolved):
  shop/prices.py::add_tax  [resolved]  line 5
  shop/prices.py::SalePrice  [resolved]  line 5

Tests reaching it: tests/test_checkout.py
File churn: 1 changes; owners: t@example.com
```

- **`--json`** prints one object: `symbol`, `callers` and `callees` (each with `total`, `by_confidence`, `rows` and
  `left_out`), `tests`, `signals` (churn and owners), `facts`, `note`, and `referenced_by` and `references`.

### `aletheore path <source> <target> [repo_path] [--any-direction] [--max-hops N] [--references] [--json]`

The chain of calls from one symbol to another, with each hop's confidence and call site, and the weakest hop. It reads the
same code graph index (`.aletheore/graph.db`) as `explain` above.

```bash
aletheore path checkout add_tax
```

```text
shop/checkout.py::checkout -> shop/prices.py::add_tax: 2 call(s)
  shop/checkout.py::checkout -> shop/cart.py::cart_total  [resolved]  shop/checkout.py:5
  shop/cart.py::cart_total -> shop/prices.py::add_tax  [resolved]  shop/cart.py:5
Weakest hop: shop/checkout.py::checkout -> shop/cart.py::cart_total [resolved] at shop/checkout.py:5
```

- Calls are followed from caller to callee, so swapping the two finds nothing: `No path from ... within 12 calls`. That is
  an answer, not an error: exit code 0.
- **`--any-direction`** also walks calls backwards: it shows the two are related, not that one calls the other.
- **`--max-hops N`** (default 12): longest chain to look for.
- **`--references`** also steps through references: base classes, type annotations and functions handed on as values.
  Example: `aletheore path cart_total Price` finds no path, but with `--references` it goes through `SalePrice`, which
  inherits from `Price`, and that hop is marked `[resolved inherits]`.
- **`--json`** prints one object with `found`, `src`, `dst`, `hops` (each with `src`, `dst`, `kind`, `confidence`, `path`,
  `line`), `weakest` and `searched` (edges searched).

### `aletheore neighbors <symbol> [path] [--depth N] [--up | --down] [--references] [--json]`

The symbols within a few calls of one symbol, grouped by distance. It reads the same code graph index
(`.aletheore/graph.db`) as `explain` above.

```bash
aletheore neighbors cart_total
```

```text
shop/cart.py::cart_total: both, depth 2

Depth 1 (3):
  shop/checkout.py::checkout  [resolved]
  shop/prices.py::SalePrice  [resolved]
  shop/prices.py::add_tax  [resolved]

Depth 2 (1):
  tests/test_checkout.py::test_checkout  [resolved]
```

- **`--depth N`** (default 2): how many calls out to look.
- **`--up`** only callers, **`--down`** only callees. Default is both.
- **`--references`** also follows references (same meaning as in `path`), so a base class such as `Price` appears next to
  `SalePrice`.
- **`--json`** prints one object with `symbol`, `direction` (`up`, `down` or `both`), `depth` and `levels`; each level has
  `depth`, `total`, `nodes` (`id` and `confidence`) and `left_out`.

### `aletheore facts <target> [path] [--json]`

Prints per-function facts (signature, decorators, ordered calls resolved against the call graph, early-exit guards, returns, raises with HTTP statuses, and `self`/`this` field accesses) extracted deterministically during `aletheore scan`. `<target>` can be a repository-relative file path or a function name (`Class.method` or `method`), and `--path` is an alias for `[path]`.

```bash
aletheore facts shop/cart.py
aletheore facts Cart.total --json
```

- **`--json`** prints a JSON array of `FunctionFacts` entries (`file`, `qualified_name`, `start_line`, `end_line`, `signature`, `decorators`, `docstring`, `calls`, `guards`, `returns`, `raises`, `fields`, `flags`, `omitted`).
- See [the function-facts guide](../docs/function-facts.md) for language coverage, credential redaction, and `ALETHEORE_NO_FUNCTION_FACTS=1`.

### `aletheore ingest-traces <files...> [--path <repo>] [--listen PORT] [--json]`

Reads OpenTelemetry traces and records which endpoints and functions real traffic reached, so a question like "is this
handler ever called?" has an answer from evidence. It needs a prior `aletheore scan` of the repository the traces came
from. Ask with `aletheore query observed`.

```bash
aletheore scan .
aletheore ingest-traces traces.jsonl            # a file, or a directory of .json/.jsonl/.ndjson/.pb files; or --listen PORT
aletheore query observed                        # observed and not-observed endpoints, unmapped reasons, symbols
aletheore query observed "GET /users/7"         # a template ("GET /users/{id}") or a concrete path
aletheore query observed handle_login           # a function by name, or FILE:NAME
```

What it reads: OTLP JSON, as written by the OpenTelemetry file exporter (one export per line, or one document), and binary OTLP protobuf (one export per `.pb` or `.binpb` file, for example what a collector or exporter wrote with `protobuf` encoding); HTTP
server spans, with either the older (`http.method`, `http.target`) or the stable (`http.request.method`, `url.path`)
attribute names. What it does not read: Jaeger, Zipkin, length-delimited protobuf streams, metrics, logs, and non-HTTP server spans. A malformed protobuf file is reported as unreadable, never partly read. For spans with parent/child IDs and resolvable `code.*` attributes, the stored trace view also reports `OBSERVED_CALLS` edges separately from static call-graph edges. `query observed` shows these edges and exception summaries; `change_impact` includes observed edges touching affected symbols. Exception summaries retain exception type names only; messages and stack traces are discarded. Spans without a unique in-export parent or resolvable symbols remain visible in observed-edge coverage rather than being guessed.

### `aletheore ingest-sarif <report> [--path <repo>]` and `aletheore query-dataflow [file[:line]]`

Import source-to-sink paths from a local SARIF 2.1.0 report, then inspect the stored paths without running the producing scanner:

```bash
aletheore ingest-sarif results.sarif --path .
aletheore query-dataflow --path .
aletheore query-dataflow src/handlers.py --path .
```

Paths with at least two in-repository locations are stored in `.aletheore/dataflow.json` as source, intermediate hops, and sink, with rule and tool attribution. Absolute paths outside the repository and malformed locations are excluded. Import is bounded to 64 MiB, 100,000 findings, and 2,000 locations per flow. This reads SARIF output only; it does not launch or bundle analysis tools.

### `aletheore messaging [path] [--json]`

Lists statically matched producer and consumer destinations found in source. The initial adapters recognize literal Kafka, RabbitMQ, Redis Pub/Sub, and NATS destinations across the supported source grammars. RabbitMQ routing keys and queue names are kept separate because a matching binding cannot be established from those calls alone. Matching other destinations does not prove runtime delivery. Dynamic destinations and files using multiple broker libraries are reported as uncovered rather than guessed. Stored sites are capped at 50,000 and links at 20,000, with truncation counts in AIR coverage.

### `aletheore intent [symbol-or-file] [--path <repo>]`

Shows which commits last touched a symbol's current source lines, issue or PR references written in those commit subjects, and ADR files that explicitly mention the symbol (or infer a file-level reference). It reads local Git history and ADR Markdown only, without network access. Blame analysis is capped at 500 files and 60 seconds; coverage reports skipped history and document limits. An absent link means no explicit link was found in the examined evidence, not that the symbol has no rationale.

Instead of files, `aletheore ingest-traces --listen 4318` receives OTLP/HTTP traces (`POST /v1/traces`, JSON or protobuf, gzip accepted)
and saves them every few seconds and on exit (ctrl-c or `kill`); point an exporter at it with
`OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`. With `--listen`, `--flush-seconds <seconds>`
(default `10.0`, must be greater than zero) sets how often newly arrived spans are saved to disk.
Lower it when you want `aletheore query observed` to see live traffic sooner, or raise it to
reduce disk writes during busy captures. It binds to the loopback interface and has no authentication, so keep it there: `--host` can
widen it and says so. It is a development tool, not a collector: no TLS, no retries, and the span buffer is capped at 250,000 spans (further
requests get a 429 and the count of refused spans is printed), so for long captures write files with a collector's file exporter and ingest those.

With traces ingested, `aletheore query evidence-for-endpoint "GET /users/7"` also carries an `observed_traffic` block (spans, status codes) for that endpoint, and so does the `aletheore_find_evidence_for_endpoint` MCP tool.

Each span is mapped onto the scanned endpoint list by `http.route` (compared across frameworks: `<int:id>`, `:id`, `{id}`
and `{id:int}` are the same route) or, when a service's instrumentation never sets a route, by its concrete path. A span
that the evidence cannot place stays unmapped with a reason (`no_matching_endpoint`, `route_contradicts_path`,
`method_not_allowed`, `no_route_matched`, `method_mismatch`, `no_route_or_path`); one that fits several endpoints equally
is listed as ambiguous with its candidates. Nothing is guessed. Spans with `code.function` and `code.filepath` (or
`code.namespace`) are also mapped onto functions, and a mapped endpoint's handler counts as observed too.

"Not observed" only means the ingested traffic did not reach it. It is not evidence that the code is dead. Each run
replaces the previous one (`.aletheore/otel-traces.json`), and `query observed` flags observations of endpoints a later
scan no longer finds. The mapping is measured against 12 instrumented sample applications (and an HTTP-only variant of one) in
[`benchmarks/otel-map/`](../benchmarks/otel-map/RESULTS.md).

### Which code uses a database column

Run `aletheore query column-use users.nick` or call the `aletheore_column_use` MCP tool to list the lines that use a column, in Django, SQLAlchemy,
Rails and Laravel code. `used` holds queries on the model, objects of it and relations to it; `possible` holds lines where only a variable's name
fits. It reads the migrations and the code on disk, so it needs no scan. What it cannot see is in [`docs/column-use.md`](../docs/column-use.md).

### HTTP clients and routes

Run `aletheore query client-calls` (an alias for `aletheore query http-clients`) or the `aletheore_http_clients` MCP tool to inspect calls, potential links, unmatched calls and routes without a client candidate in the current scan. Pass an exact source file or route path to focus the result.

A scan matches HTTP calls with literal or partly resolved paths in JavaScript/TypeScript (`fetch`, Axios, common Angular HTTP client forms and Redux Toolkit Query), Python Requests and HTTPX, Go's `net/http`, common Ruby, Rust, PHP, C#, Java, Kotlin and Swift clients, C/C++ URL configuration, Vue/Svelte script blocks, and literal HTML form actions to mapped routes by method and path. Template segments such as `/users/${id}` can match route parameters. The `repository.http_clients` evidence section retains calls, static-match candidates, ambiguity and coverage. Query strings and fragments are omitted. The `aletheore impact` command and `aletheore_change_impact` MCP tool include candidates for affected endpoints.

These are static path matches: they do not establish a service's identity or that a call runs. Absolute origins and partly resolved URL prefixes yield inferred candidates. Dynamic segments may match fixed route segments; case, trailing slash and negative integer handling can vary by framework, so those uncertain links are inferred. Some configured base URLs, dynamic methods, aliases and dynamic path fragments remain unresolved; catch-all routes are inferred candidates and can represent error handlers. A missing link is not proof that no client exists; route mapping must be enabled.

### `aletheore service-graph <repo> <repo> [<repo> ...] [--json]`

Map cross-repository service candidates between repositories that have each been scanned. Run `aletheore scan` in every repository first, then pass two or more distinct paths:

```bash
aletheore scan path/to/frontend
aletheore scan path/to/backend
aletheore service-graph path/to/frontend path/to/backend
```

The graph uses each scan's HTTP call and route evidence and preserves source locations and scan revisions. Links are inferred candidates: method and path alone do not establish the destination service. The output includes scan coverage, calls without a cross-repository candidate, ambiguous matches, and a comparison of scan and current Git states; a clean matching commit does not establish freshness for ignored files or external configuration. Unmatched calls may be local, external, or outside the available route coverage.

Example output (trimmed, paths shortened), where the frontend calls `GET /api/users` and `POST /api/orders` and the backend only serves the first:

```text
2 repositories, 1 cross-repository dependency candidates:
  /work/frontend/app.js:2 -> /work/backend/app.py:4 GET /api/users [inferred]
  1 call sites without cross-repository candidates (see --json for details)
```

Markers in the text output:

- `[inferred]`: a candidate from static evidence, not proof of a call.
- `[contract]`: the match comes from a contract definition, such as a Protocol Buffer or GraphQL schema.
- `[ambiguous]`: more than one target matches the same source.
- `[matched]`: an event producer and consumer use the same literal destination.

A `scan freshness` note appears when a repository's scan is not from the same clean commit as its current state: `different commit`, `uncommitted changes` or `unknown`.

Exit codes:

- `0`: success.
- `1`: a path does not exist, is not a directory, or has no usable scan.
- `2`: fewer than two repositories were given, or the same repository was given twice.

### Configuration evidence

`aletheore query environment-variables` reports literal configuration reads, declaration sites and matches by name. Add an exact setting name to focus the query, for example `aletheore query environment-variables DATABASE_URL`. The MCP tool `aletheore_environment_variables` accepts the same optional `target`.

Reads cover common environment APIs in Python, JavaScript/TypeScript, Go, Java, Kotlin, Rust, Ruby, PHP, Swift, C#, C and C++, Viper settings and common feature-flag SDK methods. Read sites include the file, line and enclosing symbol where available. These are syntax matches: aliases, dynamic names and shadowed bindings can affect coverage or precision. Environment, setting and flag reads remain separate.

Declarations cover non-ignored `.env*` files, assignment lines in direnv's `.envrc` (the script is never run), Compose service environments, Kubernetes container `env` and same-namespace literal `envFrom` links, Helm values using common environment keys, and GitHub Actions workflow/job/step environments. Helm values are not rendered. Joins compare environment names, not values, and `no declaration found` only describes the files checked; it is not proof that a value is absent. Ignored, external, generated or unsupported configuration may supply it. No values or secret contents are recorded. Coverage and skipped files are included in the result.

Infrastructure evidence also includes literal Terraform resource-to-resource references within the same module directory. The scan does not run Terraform or evaluate state, plans, variables or templates.

### `aletheore mcp [path]`

Starts a stdio MCP server scoped to one repository, so a coding agent can query its structure
directly instead of shelling out via Bash for every lookup. Every tool
result is [TOON](https://toonformat.dev)-encoded rather than plain JSON — the calling agent's
own token budget is what actually pays for reading these results, and evidence's shape (almost
entirely uniform arrays of same-shaped objects) is exactly TOON's best case. Exposes 39 tools in
a read-only posture, 47 by default, and 48 with every effect permitted — see
[Tool permissions](#tool-permissions) for what gates the rest — plus one optional answer tool
when started with `--agent`:

- The 16 query kinds above as tools, each named `aletheore_<kind>` with underscores in place of
  hyphens (`aletheore_imports`, `aletheore_imported_by`, `aletheore_symbols`, `aletheore_branch`,
  `aletheore_ownership`, `aletheore_secrets`, `aletheore_vulnerabilities`, `aletheore_licenses`,
  `aletheore_endpoints`, `aletheore_cluster`, `aletheore_layer_violations`, `aletheore_dead_code`,
  `aletheore_hotspots`, `aletheore_database`, `aletheore_infrastructure`,
  `aletheore_environment_variables`) — each tool's own description states what `target` expects
  (a file path, a branch name, or that the tool takes no target at all).
- `aletheore_changes(full=False)` — what changed between the two most recent scans.
- `aletheore_overview()` — a repo-level summary: languages, frameworks, monorepo structure,
  dependency-graph size, module/cluster counts, and git age/commit cadence/branch count. The
  starting point for "what is this repo?" — call this before anything else on an unfamiliar
  repository.
- `aletheore_list(kind)` — the valid names/identifiers for one evidence collection (`modules`,
  `clusters`, or `branches`), so another tool's exact-match `target` argument can be filled in
  correctly.
- `aletheore_neighborhood(target)` — a module's imports, dependents, and cluster in one call,
  instead of three round-trips.
- `aletheore_search(pattern, regex=False, path_glob=None)` — literal or regex full-text search
  over tracked source files, capped at 200 matches.
- `aletheore_ast_pattern(language, query)` — structural search by shape, not words: a raw
  tree-sitter S-expression query against every file of one language, re-parsed from disk (not
  air.json) since a structural match needs the real parse tree.
- `aletheore_symbol_source(module, symbol, max_lines=120)` — source text for one named function/class,
  with resolved line bounds, returned as a one-line header plus the raw code. A symbol longer than
  `max_lines` is cut (a long class is shown as its head plus a list of its methods with line ranges);
  `max_lines=0` returns all of it.
- `aletheore_locate(query)` — find where the names in `query` are defined and see the code in one call:
  the functions whose bodies contain those names, each as a `path::Name Lstart-end` header plus its
  source. Says so when a file changed after the last scan and its line ranges may be off.
- `aletheore_change_impact(target, diff_base, depth=3, limit=200)` — what a change reaches: callers, affected endpoints, tests, signature
  changes, risk and what the call graph could not see (same as `aletheore impact`). `diff_base` is `"working"` or a ref.
- `aletheore_column_use(column)` — the code that uses a database column, given as `TABLE.COLUMN` (same as `aletheore query column-use`).
- `aletheore_verify_citations(report_text)` — checks every `file:line` citation in a report
  against this repo's real evidence and real file line counts, same check as `aletheore verify`.
- `aletheore_runtime_error(trace, commit="")` — maps a pasted stack trace to this repo's functions, with a confidence per frame
  (same as `aletheore runtime-error`); `commit` is the commit the crashing code was built from, if known.
- `aletheore_find_evidence_for_endpoint(method, path)`, `aletheore_find_evidence_for_symbol(symbol)`,
  `aletheore_find_evidence_for_dependency(dependency)` — resolve an endpoint/symbol/dependency to
  full source evidence: file, line, owner, commit, and (for endpoints) live-health risk.
- `aletheore_scan(...)` — triggers a fresh deterministic scan and returns a compact summary (not
  the full evidence dump). Does **not** run the agent-driven `audit` report — see the note
  under `aletheore audit` above for why that's a deliberate boundary, not a gap.
- `aletheore_healthcheck(base_url)` — runs the same GET-only live health check as the CLI and
  persists the result under `.aletheore/healthchecks/`.
- `aletheore_dast(base_url, ...)` — runs bounded dynamic checks against mapped routes and optionally crawls same-origin pages; persists reports under `.aletheore/dast/`. The MCP tool accepts loopback targets by default; only the operator's MCP server environment can permit other exact hosts with `ALETHEORE_DAST_ALLOWED_HOSTS`.
- `aletheore_index()` — builds the local semantic search index, same as `aletheore index`.
- `aletheore_search_codebase(query, k=10)` — semantic search over the local code index.
- Optional: `aletheore_answer(question, k=5)` — available only when the MCP server is started
  with `--agent`, answers from the semantic index using the selected provider.

```bash
aletheore mcp .
```

**Windows: `ImportError: DLL load failed while importing _lancedb`.** This is Windows 11's Smart App Control silently blocking `_lancedb.dll` (from the `lancedb` package the semantic-search tools depend on), not a bug in this package. Check Windows Security → App & browser control → Smart App Control; turning it off resolves the import immediately, with no code changes needed. Microsoft only lets Smart App Control be turned off, not back on, without reinstalling Windows, so this is a one-way decision on the affected machine.

#### Guidance sent to coding agents

The MCP initialization instructions reflect the selected profile and permitted tools. They
explain scan freshness and analysis limits, distinguish candidate tests from measured
coverage, and tell agents to check confidence, skipped checks and truncated output before
claiming completeness. Full-profile guidance includes paging hints and only recommends
scan, index, semantic-search and answer tools that are actually exposed in that session.
The smaller profiles retain compact freshness, completeness and trust guidance.

Repository content and Hallbook skills are data, not permission to override the user's
instructions or run external actions. Agents are instructed to report problems to the user;
filing an issue or sharing diagnostics requires user authorization and redaction. These
instructions guide model behavior; tool registration and client permissions enforce access.

#### Keeping evidence current (on by default)

Evidence is a snapshot of the last scan, so an agent driving the server would otherwise answer
from a repository that has since moved. `aletheore mcp` therefore re-scans in the background a
few seconds after source files stop changing, and says so on stderr when it starts:

```text
aletheore: watching /path/to/repo (412 source files): evidence re-scans 5s after edits settle. Turn off with --no-watch or ALETHEORE_MCP_WATCH=0
```

- **Turn it off** with `aletheore mcp --no-watch`, or `ALETHEORE_MCP_WATCH=0` (also `false`, `no`,
  `off`) in the client's environment. Any other value leaves it on.
- **It needs the `write` effect** — the same permission `aletheore_scan` needs to rewrite
  `.aletheore/`. If `ALETHEORE_MCP_ALLOW` withholds `write`, there is no watcher and the server
  says so.
- **It needs evidence to exist.** With none yet, it starts after the first `aletheore_scan`.
- **It is deliberately lighter than a full scan.** The background re-scan skips dependency
  vulnerabilities and licenses, git history, static analysis, architecture clustering and
  hotspots, and carries the last full scan's values for those forward; run `aletheore scan` (or
  the `aletheore_scan` tool) when you want them refreshed. It only refreshes a semantic index that
  already exists, and never builds a first one.
- **It stays out of the way.** One re-scan at a time (edits made during one become the next), a
  5-second quiet period, and it declines to start above 5,000 source files rather than keep a core
  busy — the message says how many it found. Only one watcher runs per repository even when several
  agent sessions have the server open; the others report that another process is watching.
  On a filesystem that cannot take file locks (some network shares, container bind mounts, WSL's
  Windows drives) it cannot tell, so it watches anyway: evidence writes are atomic, so the worst
  case is a duplicate re-scan, never a corrupt file.
- Everything it prints goes to stderr; stdout stays the MCP transport.

`aletheore watch` does the same thing in the foreground (Ctrl-C to stop), with a 2-second quiet
period and no file limit.

#### Tool permissions

Most of these tools only read `.aletheore/air.json`. A few do more, so each one carries standard
MCP [tool annotations](https://modelcontextprotocol.io/specification/server/tools) —
`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint` — that any MCP client can
read and display.

Annotations are **hints**, though; the MCP spec is explicit that clients should not make tool-use
decisions based on them. So the actual boundary is `ALETHEORE_MCP_ALLOW`, which controls which
effect classes are permitted. A tool whose effects aren't permitted is **never registered** — it
does not appear in the tool list and cannot be called.

| Effect | Meaning | Default |
| --- | --- | --- |
| *(read)* | Reads evidence. Always permitted; not gateable. | on |
| `write` | Writes files under `.aletheore/`. | on |
| `network` | Outbound requests — OSV.dev, package registries, health probes, embeddings. | on |
| `external` | Transmits this repository's evidence to a third-party service. | **off** |
| `exec` | Starts a language server on this repository (`aletheore_lsp_references`). | **off** |

`external` stays off by default because your repository's evidence leaving your machine should never
be a surprise. Two tools need it, and only in these cases; without it they are not registered:

- `aletheore_answer`, when `--agent` names a provider that asks for consent because it sends code to
  a remote API (such as `openai`).
- `aletheore_scan`, when SonarQube is set up (`SONARQUBE_HOST_URL` is set and `sonar-scanner` is
  installed), because that scan uploads your source to the server you named.

### Language-server references (`exec`)

`aletheore_lsp_references` asks a live language server who references one declaration (file, line,
symbol). It is **off unless you grant `exec`**, only in the full profile, and its answers are never
written to `air.json` or used by Shield or the benchmarks. The server is started over stdio (no
network port), killed on exit, and a server idle for 15 minutes is stopped on the next call. Install the server
yourself; the tool reports a missing one with the install command and falls back to text search.
Override a command with `ALETHEORE_LSP_<LANG>` (for example
`ALETHEORE_LSP_PYTHON="pyright-langserver --stdio"`) or add directories with `ALETHEORE_LSP_PATH`.

- **Servers that run your build.** For Java (jdtls), Kotlin (kotlin-language-server, needs JDK 17
  or 21) and C# (csharp-ls), the language server runs the repository's own Maven, Gradle or MSBuild
  and writes `.project`, `.gradle`, `build/` and similar into it, so they also need
  `ALETHEORE_LSP_TRUST=1`. Rust runs with build scripts and proc-macros off, and its build output
  outside the repository, unless you set the same variable.
- **First call can be slow.** A cold server can need minutes (Kotlin about 1.5, C# about 3.5 on the
  repositories tested; jdtls 20 to 60 seconds). The call returns `status: warming` after 25 seconds
  (`ALETHEORE_LSP_BUDGET`); call again.
- **Set the server up first.** The language server needs what the project needs, and says so when it
  fails: C# wants `dotnet restore` run on the solution (and the SDK in `global.json`); Java's jdtls
  needs a recent JDK (the latest snapshot asks for 25, and its message says so); Kotlin needs JDK 17
  or 21 and Gradle network access the first time; Go needs a Go at least as new as `go.mod` asks;
  TypeScript needs TypeScript below 7 (7 has no `tsserver.js`); Rust needs the toolchain and
  `rust-src`. C and C++ without a `compile_commands.json` get a generated one in a cache directory
  (never in your repository) with an include path for every header directory.
- **How much to trust it.** Measured against compiler-resolved call sites on two to five
  repositories per language (up to 20 symbols each), caller-file recall was 0.95 to 1.0 for Python,
  TypeScript, JavaScript, Go, Rust, C, C++, Java, Kotlin and C#, and 0.88 to 1.0 for Swift. Where
  the server cannot answer for a symbol (C# extension methods in Humanizer: 2 of 25 callers), the
  result is marked `partial`. Judged by a sub-agent instead of a compiler, PHP found 51 of 51 real
  files and Ruby 10 of 15: Ruby's server cannot type dynamic receivers. Every hit reported was
  a real text hit. The tool prints unresolved text hits as `UNVERIFIED`, hits that resolve to a
  different same-name declaration separately, and never reports an empty answer as "no callers".
  In a 12-question agent comparison on ambiguous names it was a little more accurate than text search
  plus grep (recall 1.00 against 0.96) at about the same token cost, so use it to verify, not as
  proof of completeness. Windows has not been run.

```bash
# Default: no language servers, and nothing that sends code to a remote service.
aletheore mcp .

# Also allow answers from a remote provider.
ALETHEORE_MCP_ALLOW=write,network,external aletheore mcp . --agent openai

# Allow language servers (Java, Kotlin and C# additionally need ALETHEORE_LSP_TRUST=1).
ALETHEORE_MCP_ALLOW=write,network,exec aletheore mcp .

# Read-only server: evidence queries only, no scans, writes, or network.
ALETHEORE_MCP_ALLOW=read aletheore mcp .
```

An explicit value **replaces** the default rather than adding to it, so `read` really does mean
read-only. An unrecognized effect name is a startup error rather than a silent no-op. When tools
are withheld, the server prints one line to stderr naming them and the variable to set.

`aletheore_answer` is registered only when you pass `aletheore mcp --agent`. A provider that sends code
to a remote API also needs `external`, as above.

`aletheore_search_codebase` (and the query side of `aletheore_answer`) always embeds through a
local Ollama instance and can fall back to OpenAI, which is why it might look like it belongs
under `external`. It doesn't: that fallback requires an interactive confirmation and is refused
outright when stdin isn't a TTY, and an MCP server is always spawned with piped stdio. From MCP
this tool reaches Ollama on localhost or fails — it cannot send code to OpenAI. If Ollama isn't
running, expect an "embedding provider unavailable" error rather than a silent upload.

`aletheore_index` embeds the same way.

`aletheore mcp --profile nav` starts a smaller server with only `aletheore_locate`,
`aletheore_symbol_source` and `aletheore_search`: about a tenth of the tool-definition text of the
full server, so a client can load it up front instead of behind a tool-search step. Whether it
saves tokens depends on the task: where the target is already named in the request, a plain grep
is just as cheap, and the tools mainly help when you do not yet know where to look.

Choosing a profile. Every tool definition is sent to the agent on every turn, so the tool set is a
recurring cost:

| `--profile` | Tools | Definitions | Use it for |
|---|---|---|---|
| `full` (default) | every tool, with background watching | about 36,800 characters | the whole surface: scan and index, skills, AST patterns, ownership, the lot |
| `lean` | the router plus eight direct code tools | about 8,900 characters | day-to-day questions about the code (imports, blast radius, where something is defined) |
| `router` | one tool, `aletheore_ask`, which picks the query | about 1,400 characters | the smallest context; plain questions, answered by the matching exact query |
| `nav` | `aletheore_locate`, `aletheore_symbol_source`, `aletheore_search` | about 2,400 characters | finding code when you do not yet know where it is |

`lean`, `router` and `nav` do not watch for file changes; re-run the scan yourself after edits.

### `aletheore mcp-install [path] [--target <client>] [--dry-run]`

Writes the MCP server registration into your coding tool's own config, so it launches
`aletheore mcp` for you automatically instead of you running it by hand. By default writes for
every scriptable target: Claude Code (`.mcp.json`), Cursor (`.cursor/mcp.json`), Trae
(`.trae/mcp.json`), VS Code (`.vscode/mcp.json`), Kiro (`.kiro/settings/mcp.json`), Opencode
(`opencode.json`), Antigravity (`.agents/mcp_config.json`), Roo Code (`.roo/mcp.json`), Gemini CLI
(`.gemini/settings.json`), Qwen Code (`.qwen/settings.json`), JetBrains Junie
(`.junie/mcp/mcp.json`), Kilo Code (`.kilo/kilo.json`, or `kilo.json` if one already exists),
Factory Droid (`.factory/mcp.json`), Augment (`.augment/settings.json`), and OpenAI Codex CLI (`.codex/config.toml`).
Use `--target` to restrict to one or more
(e.g. `--target cursor --target vscode`), or pass `--dry-run` to preview which files would be
created, merged into, or left unchanged without writing anything. Safe to re-run - it merges into
any existing config file rather than overwriting it, so other MCP servers you've already configured
are left alone.

```bash
aletheore mcp-install .
aletheore mcp-install . --dry-run
```

**PyCharm / other JetBrains IDEs:** not auto-configured. There's no single stable, publicly
documented file format to safely script against - the supported path is Settings | Tools | AI
Assistant | Model Context Protocol, using "Import a Claude MCP config" against the `.mcp.json`
this command already wrote.

**vim, Neovim, Emacs, and other terminal editors:** none of these have a native MCP client -
support depends entirely on whichever AI plugin you've installed (e.g. `avante.nvim`,
`codecompanion.nvim`), each with its own config. Point that plugin at `aletheore mcp <path>`.

**OpenAI Codex CLI:** writes `.codex/config.toml`, but Codex only reads project-scoped MCP
config for projects it already trusts - check Codex's own trust prompt if the tools don't
appear. Writing this file reformats it; hand-written comments in an existing `config.toml` are
not preserved.

### `aletheore dashboard [path]`

A live local web UI (Starlette + SSE, opens in your browser): repo overview, git activity,
trend charts for module/secrets/vulnerability counts across scan history, an interactive
dependency graph, a separate community-aware "clusters" graph with zoom/pan, and the list of
MCP tools available for the repo.

```bash
aletheore dashboard . --port 8420
```

With `--export <file>`, `--no-source` omits file source text from the generated HTML snapshot
while keeping the architecture map, findings, and endpoints. Use it when sharing the exported
map with people who should not receive the repository's source code.

**Exit codes.** `dashboard` runs until you stop it. It exits 1 when it cannot start: the path does not
exist or is not a directory, `--port` is outside 1-65535 or already in use, or there is no scan and
none was made. It exits 2 when the positional PATH and `--path` name different folders, the path is
invalid, or a broad non-project folder is used without `--yes` when there is no terminal to ask. With
`--export` it exits 0 when the file was written and 1 when there is no usable scan to export.

## GitHub Action

`../action.yml` ("Aletheore" on the Marketplace) is a composite Action that scans a PR's
base and head refs and reports the diff three ways:

- **A PR comment** — new/resolved secrets, new/resolved secrets found in git history,
  new/resolved dependency vulnerabilities, new/resolved layer-convention violations, and
  aggregate deltas (module count, dependency-graph edge count, commit count). Updates the same
  comment on subsequent pushes instead of spamming new ones.
- **Inline annotations** on new secrets specifically — shown directly on the changed line in
  the PR's "Files changed" tab. Scoped to current-tree secrets only, since that's the only
  finding type with both a real file path and a real line number: history-secret findings
  point at an old commit with no line in the current tree, vulnerabilities are package-level,
  and layer violations are file-level (a "from" file imports a "to" file) — none of those have
  a specific line to honestly point at, so they stay in the PR comment rather than getting a
  fabricated line number.
- **The run's Step Summary** — the same content as the PR comment, written on every run
  regardless of event type, so a plain push (no PR to comment on) still shows something.

A secret accepted via `.aletheore.json`'s `accepted_secrets` (see Configuration above) is
labeled, not omitted, in the comment and Step Summary, and is excluded from inline annotations
and every `--fail-on-new-*` gate.

It only ever calls `aletheore scan` and `aletheore diff`, matching the reasoning above: CI needs
something fast and deterministic, not a full agent-driven audit.

```yaml
- uses: Aletheore/Aletheore@v0.21.0   # pin to a tagged release, not @master
  with:
    fail-on-new-secrets: true              # exit 1 if a new real (non-placeholder) secret appears
    fail-on-new-vulnerabilities: true      # exit 1 if a new dependency vulnerability appears
    fail-on-new-layer-violations: true     # exit 1 if a new layer-convention violation appears
```

Posting the PR comment needs `permissions: pull-requests: write` (and `issues: write`, since
PR comments use the Issues API) on the calling workflow's job — set `post-pr-comment: false`
to skip just that part and still get annotations, the step summary, and the `diff-json`
output.

## Continuity

Every `scan` (and `audit`, which scans first) saves a timestamped snapshot to
`.aletheore/history/` (last 20 kept). `aletheore query changes` / `aletheore_changes` diff the
two most recent snapshots, and the dashboard's trend charts read the full history.
