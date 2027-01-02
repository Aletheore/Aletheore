# Changelog

Notable changes to Aletheore, by release. The working code lives in `src/` — see
[`src/README.md`](src/README.md) for the full command reference.

## Unreleased

- Improved: endpoint records now omit empty metadata and carry per-field provenance; auth booleans require explicit policy/configuration, while name-only hints leave the requirement unknown. FastAPI router dependencies, Express app/router mounts, Rails callback filters and base-controller callbacks, Laravel route-group middleware, and Spring exception-advice statuses now flow to applicable routes. Default evidence, map, query, dashboard, CLI and MCP route lists exclude test routes. Coverage and evaluation limits are documented in [Endpoint scanner coverage](docs/ENDPOINT-SCANNER-COVERAGE.md).

- Added: the secrets scan recognizes 31 more vendor token shapes with a fixed prefix, taken from the MIT-licensed gitleaks catalog: Databricks, RubyGems, Pulumi, Sentry, PlanetScale, Brevo, Perplexity, Notion, Heroku, age, Alibaba Cloud, Dynatrace, Doppler, Clojars, Cloudflare Origin CA, Atlassian, Artifactory, Slack app tokens and webhook URLs, Vault, Terraform Cloud, eight more GitLab token types, Stripe restricted keys, New Relic, Scalingo, Fly.io, AWS Bedrock and DigitalOcean OAuth tokens. They run only on lines that contain a known prefix. On 85,824 files from third-party repos they produced no findings, and the secrets-scan benchmark is unchanged.

- Added: a local dependency inventory (packages, versions, manifests) in the evidence, `aletheore query dependencies`, the dashboard and MCP, and Conan manifests are now read. Conan packages are reported as not checked for vulnerabilities.

- Fixed: a repository can no longer silently hide findings from the scan. `.aletheore.json` suppression (broad `ignored_paths`, disabled security checks, `accepted_secrets` covering live secrets) is reported in `config_warnings` and, for a PR, in a "Scan configuration changed" section; a repo `.semgrepignore` or `.gitignore` no longer removes files from Semgrep directory scans.
- Fixed: the secrets scan has no file-size cap (large files are mapped rather than read whole) and now includes committed files under skipped build-output directories such as `dist/`, `build/` and `node_modules/`.
- Fixed: PR comments neutralize repository-controlled text (links, mentions, HTML, images); Rust, C and C++ sources that read files outside the repository are not handed to the compiler and are reported instead; a source file nested past what an extractor can follow is reported as skipped instead of crashing the scan.

- Tightened Rust header/log taint reporting: validated `HeaderValue::from_str` and `from_bytes` construction is no longer called a header-injection sink, and the rule checks tainted values in formatted tracing/log arguments.

- Removed the native CSP scanner's 1,000,000-byte file cap. A regression verifies a weak policy after the former limit is still analyzed and reported.

- Added optional Maven-Lockfile support to dependency scanning. Configured modules recognize JSON and frozen POM lockfiles, including custom JSON names, and report missing per-module locks without requiring a lockfile for ordinary Maven projects.

- Improved native SQL flow recognition for common CTE, `MERGE`, `TRUNCATE`, stored procedure, and SQLite `PRAGMA` query forms across supported languages, with prose controls to keep plain-text calls quiet.

- Fixed: Aletheore-native file scanners now use the shared per-file content-hash cache. Entries are invalidated by scanner code and tree-sitter grammar versions; changed files and malformed-file skip reasons are recomputed and reported correctly.

- Added: Aletheore's native path-sensitive SQL guard proof now suppresses a Semgrep SQL hint only when both findings identify the same file, line, and column. Unknown or unguarded flows, missing locations, and other sinks on the same line remain visible.

- Added: a native tree-sitter and AST file-read-in-loop hint for Python, JavaScript/TypeScript, Go, Rust, and Ruby. Matching Semgrep reports corroborate the native finding instead of adding a duplicate.
- Added: a native Python whole-file-read hint for unbounded `Path.read_text`, `Path.read_bytes`, zero-argument stream reads, full CSV loads, and zero-length memory maps. A prior same-path size check that rejects oversized input and bounded stream reads stay quiet; matching Semgrep results corroborate the native finding.
- Added: a native Python check for parent-relative `Path(...).parent / ref` keys converted to POSIX text without normalization. `posixpath.normpath`, imported aliases, and unrelated `as_posix()` calls are handled as controls.
- Added: a native multiline-regex portability hint for Python, JavaScript, and Go patterns whose unescaped `$` anchor lacks `\r?`. Escaped dollars, character classes, non-multiline regexes, and CRLF-tolerant controls stay quiet.
- Added: a native Python subprocess portability check for `text=True` or `universal_newlines=True` without `encoding`. Calls with explicit encodings and false or dynamic text-mode values stay quiet.
- Added: a native Python mutable-default check for container literals, nested mutable defaults, and imported `list`, `dict`, `set`, `deque`, and `defaultdict` factories. Immutable defaults stay quiet.
- Added: a native Python AST check for parser error handlers that omit `RecursionError`; bounded JSON/YAML/TOML parse calls with parse-error-only handlers produce a low-confidence reliability hint, while recursion-aware and broad-handler controls stay quiet. Same-rule Semgrep results merge into the native finding.
- Added: Aletheore's native Python graph taint follows request-derived values across resolved helper calls into response-header setters and mapping assignments, including `response.headers.set/add/append`, `response` or `resp` `set_header/add_header`, and `response.headers["X"] = value` or `response["X"] = value`. Complete literal CR/LF removal chains stay quiet, and response-header findings carry CWE-113 while logger findings retain CWE-117.

- Added: Aletheore's native C/C++ graph taint follows external input across resolved helper calls into `syslog`, `fprintf(stderr, ...)`, and `fputs(..., stderr)`, plus `%s` substitutions in literal CGI response-header blocks before the header/body delimiter. Ordinary stdout and body-only values are excluded. Findings map to CLI header/log injection paths as low-confidence CWE-117/CWE-113 candidates. Direct C++ `std::regex_replace` removal of both CR/LF and C `strcspn` truncation with a NUL terminator are recognized, including resolved one-argument helpers with one proven sanitized return; conditional-only cleanup, later writes, and deeper wrapper chains remain unproven.
- Added: Native C/C++ graph taint follows external XML input across resolved helper calls into libxml2 in-memory parser APIs when DTD or entity processing flags are enabled. `XML_PARSE_NO_XXE` is a quiet control; `XML_PARSE_NONET` alone does not suppress the finding. Findings carry CWE-611 and map to `external-input-to-xxe`.
- Added: Aletheore's native Java graph taint follows route input across resolved cross-file calls into logger methods and response headers. Chained literal replacements that remove both CR and LF stay quiet, and findings map to `request-input-to-header-log-injection` with CWE-117 or CWE-113.
- Added: Aletheore's native PHP graph taint follows route input across resolved calls into `error_log`, recognized logger methods, and non-redirect `header` values. Literal `str_replace` calls that remove both CR and LF stay quiet; findings map to the CLI header/log category with CWE-117 or CWE-113.
- Added: Aletheore's native Kotlin graph taint follows route input across resolved calls into logger methods and response-header builders. A complete chained literal `replace` removing both CR and LF stays quiet; findings map to the CLI header/log category with CWE-117 or CWE-113.
- Added: Aletheore's native Swift graph taint follows route input across resolved calls into named logger methods and response header builders. Chained literal `replacingOccurrences` calls removing both CR and LF stay quiet; findings map to the CLI header/log category with CWE-117 or CWE-113.
- Added: Aletheore's native Rust graph taint now inspects `log` and `tracing` logging macros on resolved cross-file request flows. It requires literal `.replace` chains to remove both CR and LF before treating a logged value as safe; ordinary metrics macros stay outside the logger model.
- Added: Aletheore's native C# graph taint follows mapped request input across resolved calls into `ILogger` methods and ASP.NET response-header writes. It treats `logger.Log`'s level argument as metadata and proves a complete literal `Replace` chain removes both CR and LF; route-reachable paths use the CLI header/log category.

- Added: Aletheore's native Go graph taint follows request input across resolved cross-file calls into standard and named logger methods and `http.ResponseWriter` header writes. It proves chained literal `strings.ReplaceAll` calls remove both CR and LF and maps route-reachable results to the CLI's header/log dataflow category.

- Added: Aletheore's native JavaScript and TypeScript graph taint follows request input across resolved cross-file calls to recognized logger methods and response-header APIs. It checks complete literal `replaceAll` chains that remove both CR and LF, ignores the level argument to `logger.log` when a message follows, assigns CWE-117/CWE-113 by sink, and exposes findings in the CLI dataflow paths.

- Added: Aletheore's native Python graph taint follows mapped request input across resolved cross-file calls into recognized logger methods. A complete chained `replace` that removes both CR and LF stays quiet; `logger.render` is not treated as a logging sink. Route-reachable findings are emitted as `request-input-to-header-log-injection` CLI dataflow paths and remain low-confidence candidates until route context is established. For
`logger.log`, the level argument is excluded while positional and named message
values remain checked.
- Fixed: Ruby header/log taint sinks now restrict logger calls to logging methods and explicitly recognize event-stream writes in stream blocks and connection fan-out. Native Ruby graph taint follows route request input through resolved cross-file calls to response headers and logger methods, plus SSE writes, with whole-value CR/LF removal checks for `delete`, `gsub`, and `tr`. The integration test verifies route-reachable findings receive the existing MEDIUM-confidence native-flow promotion. On the saved Sinatra cohort the Semgrep-backed rule removes 15 unrelated method-call candidates while retaining the request-derived SSE write for review.
- Fixed: native graph findings are now marked as test code when their flow starts in or passes through test, fixture, spec, or fuzzing paths, even if the sink is in a production file or no module graph is available. Fuzz harness directories are recognized as test paths.
- Fixed: native request-to-sink findings in test, fixture, and spec paths are now marked as test code and kept as hints. Route reachability cannot promote those findings as production flows.
- Added: Java endpoint mapping now recognizes class-level `@WebServlet` literal `value` and `urlPatterns`, and links them to `doGet`/`doPost` and the other HTTP handler methods. Dynamic annotation paths remain visible as unresolved endpoints instead of being guessed.
- Fixed: the Java native graph-taint pass now applies its proven-dead-input proof to all supported security sinks, including response writers, instead of only SQL. Live request flows remain candidates; constant-dead branches and proven-safe collection values are filtered.
- Fixed: native graph-taint source and sink modeling now rejects unclassified FastAPI parameters, method receivers, and response helper types; React `dangerouslySetInnerHTML` only follows a top-level `__html`; and ASP.NET endpoint roots include their containing controller so same-named methods in another class cannot stand in for a route.
- Fixed: bounded YAML validation now rewinds seekable streams before checking parser-event budgets, so a caller's cursor position cannot make the validator inspect a different document from the one the loader parses.
- Fixed: empty or partly dynamic Java `@WebServlet` patterns stay unresolved instead of being reported as a resolved `/` route; Servlet endpoints now carry qualified class and method identity for graph roots.
- Fixed: the internationalization scanner commits source lookups only after a file decodes completely, so invalid UTF-8 late in a large file cannot leave partial translation findings behind.
- Fixed: source files that disappear or become empty during AST mapping no longer crash duplicate-code or error-handling scans; affected paths are reported in `tools_skipped`, and zero-length files are detected from the opened file descriptor.
- Added: Java's native route-to-sink graph now follows request-derived text through cross-file helpers into parsed MongoDB document queries. Scalar `Filters.eq` values remain quiet, and the resulting path is mapped to the CLI's `request-input-to-nosql-injection` category.
- Improved: Java's native NoSQL graph recognizes MongoDB `replaceOne`, `findOneAndUpdate`, and `findOneAndDelete` document-filter sinks, with cross-file request-flow and scalar-filter controls.
- Improved: Java NoSQL graph coverage now includes `findOneAndReplace`, Spring Data `updateFirst`/`updateMulti`, and request-controlled parsed update documents. Scalar filter controls remain quiet.
- Fixed: C/C++ path traversal analysis now uses a separate path-taint model across resolved helper calls. `std::filesystem::path(...).filename()` and basename sanitizers clear path taint in safe returns, while mixed safe and unsafe return paths remain candidates.
- Fixed: native graph taint preserves path-specific taint and sanitizer summaries across resolved cross-file helper calls in Python, JavaScript, Go, Java, Kotlin, C#, PHP, Ruby, Rust, and Swift. Safe-helper controls stay quiet while mixed-return flows remain findings.
- Fixed: Swift Kitura graph taint now seeds typed `RouterRequest` handler parameters before cross-file helpers, while excluding response objects.
- Fixed: Swift Vapor graph taint now seeds typed `Request` handler parameters before cross-file helper calls, while excluding response objects.
- Fixed: Rust graph taint now seeds Actix `HttpRequest` parameters before cross-file helper calls, while keeping `HttpResponse` objects out of request sources.
- Fixed: PHP graph taint now seeds typed Laravel and Symfony request objects before cross-file helper calls, while excluding response objects.
- Fixed: C# graph taint now seeds ASP.NET `HttpRequest` handler parameters before cross-file helper calls, while excluding response objects.
- Fixed: Kotlin graph taint now seeds Spring `HttpServletRequest` parameters before cross-file helper calls, and shared Kotlin request models recognize servlet parameter/header reads while excluding response objects.
- Fixed: Java graph taint now seeds `HttpServletRequest` parameters in Spring, Servlet, and JAX-RS handlers before cross-file helper calls, while excluding response objects.
- Fixed: Go graph taint now seeds typed Gin, Echo, and Fiber contexts plus `net/http` request objects before cross-file helper calls, while keeping a response writer out of request sources.
- Fixed: cross-file graph taint seeds JavaScript request objects passed through Express, Fastify, Koa, and Hono handlers, while response and continuation parameters are not treated as request input.
- Fixed: cross-file Python graph taint now seeds FastAPI scalar/body handler parameters and Django request parameters as request input, while leaving FastAPI `Depends`/`Security` injections and response helpers untainted.
- Added: cross-file data-flow edges for the code graph in all 13 graph languages: each resolved call lists the exact argument-to-parameter, receiver and return-to-caller edges with call-edge provenance and the binding rule, and anything not static (ambiguous or unresolved dispatch, spreads, keyword splats, arity or label mismatches, multi-value calls) is an explicit `unknown` with its candidates instead of a guessed edge. `aletheore dataflow-edges` lists and filters them and follows values across functions with `--from FILE:LINE`. Guard facts now carry a check across a call only through an exact binding and record each hop's bindings, which also appear on the hops of graph-taint data-flow paths (see docs/graph-dataflow-edges.md). Overloads are bound by the arguments they fit, calls inside lambdas bind to the inner call, constructors with no body (Kotlin primary constructors, Rust tuple structs, Swift memberwise initializers) get edges, and C/C++ macro calls are reported instead of bound. Checked on 12 open-source projects across the languages.
- Fixed: C and C++ `.h` files are parsed as C++ when C cannot read them, so header templates and classes reach the graph-taint function index, and C return values compared by node identity were wrongly reported as not modeled.
- Improved: cross-file graph taint now uses the shared exact argument binder when a call is fully understood, so named arguments and labels reach their declared parameters instead of being flattened by position. Uncertain bindings retain conservative propagation so spreads and malformed calls do not silently hide a possible flow.
- Fixed: repository walks now stay iterative even outside cached scan scopes, so deep hostile directory trees cannot exhaust Python's recursion limit. OpenAPI contract inventory also reports recursion-limit failures from its own `os.walk` instead of crashing, while retaining specs already found.
- Added: graph-taint findings in all eleven languages now carry a path-sensitive `guard` fact (`proven` / `unguarded` / `unknown`). Each sanitizer check is linked to the exact value or alias it validates, with whether it dominates the sink, branch and overwrite effects, and the check followed down the reported cross-file call path; `split_by_guard` promotes only proven flows and leaves the rest as candidates. Helper validators are summarized across resolved calls in every language: throwing validators, boolean predicates, Go error and Rust Result returns, value-returning sanitizers and methods that validate fields, with an `export_guard_summaries` export (see docs/graph-guard-facts.md). The Python and JavaScript method-call, C++ `->`/`::` and Kotlin/Swift `!f(x)` call-edge lookups were fixed so those helpers resolve.
- Improved: graph taint now follows return values and aliases across resolved calls in all eleven graph-taint languages (Python, JavaScript/TypeScript, Java, Kotlin, C#, Go, PHP, Ruby, Rust, Swift, C/C++) through one shared engine. A helper's returned request source, returned parameters, sanitizer returns and out-parameter, field and container writes are summarized per taint class, so helpers that ignore or sanitize their argument stay quiet while helpers that return or store request data are caught; unresolved and recursive callees keep the previous conservative rule. Object state is tracked field by field across method calls (setter/getter pairs, builders returning `this`, constructors, struct and composite literals, factories, overwrite clearing) in every language with instances; recursion cycles are solved by fixpoint iteration and same-arity constructor overloads are told apart by argument type; only callees with no call-graph edge keep the conservative rule (see the doc). A `graph_taint_return_export` helper and `docs/graph-return-flow.md` describe the summary schema, with fixtures for every language.
- Fixed: return/alias flow is integrated with current graph models: caller-visible writes through object parameters, NestJS decorated request parameters, Java LDAP filters, and the call-site-scoped C/C++ numeric validation proofs remain active in the shared engine.
- Fixed: the Semgrep lock now satisfies its declared minimum and pins 1.190.0, including the newer JavaScript/TypeScript parser fallback. A replay of the four previously partial-parsed Vue files still reports those same four syntax gaps; this update corrects the toolchain mismatch but does not claim those files are fully parsed.
- Fixed: the C# BinaryFormatter rule now recognizes `scoped` formatter parameters (including scoped `ref`/`in`/`out` forms); a fixture that stopped matching under Semgrep 1.190.0 is retained as a positive regression case.
- Improved: conventional test-source detection now has positive path and filename cases plus `contest` false controls across all 13 supported languages; findings remain visible but are marked as collapsed hints.
- Improved: unbounded-pagination fixtures now mark capped page loops as explicit quiet controls in all 13 supported languages; the full deterministic Semgrep gate verifies the bound does not trigger the hint.
- Improved: dependency lockfile consistency checks now compare exact declarations in Pipenv, Dart, Elixir, and CocoaPods manifests against their resolved package versions, with both mismatch and matching controls. Maven POM dependencies continue through the advisory scanner because Maven has no standard lockfile.
- Improved: known-vulnerability checks include released versions of public GitHub-sourced CocoaPods and explicitly report partial coverage for registry pods that cannot be mapped to advisory source coordinates; unsupported pods no longer look like a clean vulnerability scan. Scan output and CLI/MCP descriptions refer to the generic advisory check rather than its backing service.
- Fixed: the main repository scan now attaches its bounded network-access ledger, so configured dependency-advisory, license, and static-analysis services are visible in evidence.
- Fixed: route-authorization sibling hints recognize handler-scoped FastAPI `Depends`/`Security` authentication and examine only decorators attached to that handler, preventing protected handler names from making neighboring routes look protected.
- Fixed: Django ORM lookup-field parsing no longer uses a nested underscore regex that could backtrack heavily on long lookup chains; the parser still maps nested lookups to their leading model field.
- Improved: C and C++ SQL injection taint rules now model libmicrohttpd and Crow request parameters as sources; concatenated SQL flows are positive and SQLite bind-parameter flows remain quiet.
- Improved: shared-mutable-state hints now cover Python module-level list append/extend, JavaScript/TypeScript module objects mutated after an `await`, and name-linked Go package maps written inside goroutines; Go fixtures include mutex and unrelated-activity safe controls.
- Fixed: upload-review hints no longer treat comments as proof of file type, size, or filename validation. Safe filename cues include Go `filepath.Base`, Java `Path.getFileName`, Kotlin `fileName`, and Swift `lastPathComponent`, with positive and safe-handler coverage across all 13 supported languages.
- Improved: unbounded-retry hints now keep statically fixed-count loops quiet across all 13 supported languages, including Python `range`, Kotlin `until`, Ruby exclusive ranges, and Swift half-open ranges.
- Added: a separate low-confidence retry-backoff hint flags bounded retry loops without a nearby common delay call; all 13 supported languages include no-backoff positives and delayed safe controls.
- Added: a low-confidence Kubernetes security hint for container manifests that explicitly set `runAsUser: 0`, with a non-root safe control.
- Added: a low-confidence Kubernetes security hint for an explicit `seccompProfile.type: Unconfined`, with a `RuntimeDefault` safe control.
- Added: a low-confidence Kubernetes security hint for manifests that explicitly enable ServiceAccount token automounting, with a `false` safe control.
- Improved: Java SSRF taint coverage now recognizes Spring WebClient `get`/`post` URI chains through `retrieve().bodyToMono()` and `bodyToEntity()`, with request-derived and fixed-URL fixtures.
- Improved: Java SSRF source coverage now includes Spring MVC `@RequestBody` values flowing into outbound WebClient requests, with a fixed-URL safe control.
- Improved: Django REST Framework parsed-body access through `request.data` is modeled as an input source for SQL/NoSQL injection, command injection, SSRF, path traversal, XSS and header/log injection, with positive and safe controls.
- Improved: Python path-traversal taint now recognizes `Path(...).open/read_text/write_text/read_bytes/write_bytes` sinks as well as `pathlib.Path(...)` forms, with safe fixed-path controls.
- Added: a low-confidence Thymeleaf XSS hint for template variables rendered through `th:utext` or unescaped `[(...)]` in standard templates; escaped `th:text` and `[[...]]` stay quiet.
- Fixed: Kubernetes hardening hints now recognize nested overlay and Helm chart template paths for host access, privilege escalation, root UID, missing limits, and missing probes.
- Added: `aletheore scan` and `aletheore audit` accept `--cloud-posture-report PATH` to import bounded, redacted JSON-OCSF posture checks into optional AIR `security.cloud_posture` evidence. Imports never access cloud credentials or call cloud APIs; imported failures remain hints and omit resource/account identifiers. AIR evidence schema is now 0.25.0, and prior additive versions remain readable.
- Added: `aletheore cloud-report PATH --output FILE` writes the same normalized, redacted posture report as a standalone artifact.
- Added: `aletheore dast --template-report FILE` imports bounded, same-origin JSONL template matches into DAST reports without contacting targets during import; `--extended-http-checks` can run the optional local template engine with strict request and time limits.

- Added: a `binary_artifacts` scanner for committed executables, bytecode and archives (see `docs/hostile-repository-scanning.md`). Files are found by magic bytes, so renamed ones are caught, and parsed in a resource-limited subprocess: ELF/PE/Mach-O, .NET, JVM classes, `.pyc`, wasm, dex, phar, and zip, tar, 7z and RAR members with path-traversal, symlink, bomb, encryption and depth limits. Gradle and Maven wrapper jars are checked against published hashes, refreshed weekly by a workflow. Payloads hidden with XOR, ADD, repeating-key XOR, RC4 or AES are recovered where the key sits in the binary, and an optional Zword decompiler recovers stack-built strings. The optional `aletheore[binary]` extra adds richer parsing. Measured on 397 real malicious PyPI and npm packages: 70% and 59% caught at MEDIUM or above from content alone.
- Added: three deterministic, offline scanners for hostile repositories. `build_hooks` finds code that runs at build, install or open time in all 13 languages plus repo-level hooks (npm lifecycle scripts, `setup.py`, `build.rs`, Gradle, MSBuild, Composer, Gemfile, `Package.swift`, Makefile, devcontainer, git hooks), including committed `node_modules` and virtualenv hooks; `source_integrity` finds Trojan Source bidi controls, tag characters, invisible characters, homoglyph identifiers, NUL bytes and whitespace padding; `source_payloads` flags decode-and-run, download-and-run, reverse shells and out-of-band callbacks in ordinary source. A hook on its own is INFO; payload signatures decide MEDIUM or HIGH.
- Added: Shield reports when a change weakens the checks that judge it: tests removed or now always skipped, `.only`, tests with fewer assertions, new comments that silence a type checker, linter or coverage tool, CI steps allowed to fail and a lower coverage minimum. It covers ten languages, needs no scan and calls no model. See `benchmarks/weakened-checks/`.
- Added: `aletheore baseline -- <test command>` says which failing tests a change caused, which already failed and which are new. It runs the command here and on the base commit in a temporary worktree, with dependency folders linked in. It keeps both full outputs, and says when it does not know. Shield tells the agent about it once per session.
- Added: environment reads in Rust include `env!`, `option_env!` and `dotenvy::var`. `CARGO_*` names in `env!` and `option_env!`, which Cargo sets at build time, are not reported (#2572).
- Fixed: in a `.env` file, the lines inside a quoted value that spans several lines (such as a PEM key) are no longer reported as declared variables. A base64 line of a key could be reported as a variable name, which put part of the value in the output.
- Added: configuration declarations include the variables set in direnv's `.envrc`. The file is read line by line and never run, and no values are recorded.

## 0.21.0 - 2026-12-29

- Removed: everything that needed Aletheore's hosted service, which is ending earlier than the 15 January 2027 date given before. Aletheore is now only free, open-source software that runs on your own machine. Gone are `aletheore login`, `aletheore audit --managed` and `--token`, the MCP tool `aletheore_managed_audit`, hosted embeddings for `aletheore index`, and copying custom skills to an account. `ALETHEORE_API_TOKEN` and `ALETHEORE_PERSONAL_TOKEN` are no longer read. Custom skills saved on this machine are not touched.
- Changed: `aletheore index` embeds with Ollama on your machine, or with your own OpenAI key if you agree to it. An index built with hosted embeddings is rebuilt on the next `aletheore index`.
- Changed: `aletheore logout` removes tokens an earlier release saved on this machine and contacts nothing; `--all-devices` is gone. `aletheore status --json` no longer has login fields.
- Changed: Council no longer offers a free tunnel. `council serve` works on one machine or network as before; to reach a room from elsewhere, run your own tunnel or Tailscale and set `COUNCIL_PUBLIC_ADDRESS`. A tunnel registry you run yourself still works through `COUNCIL_REGISTRY` and `COUNCIL_REGISTRY_KEY`. An invitation link whose address is out of date can no longer be redirected without one.
- Improved: Python HTTP client extraction recognizes directly imported requests/httpx/aiohttp APIs, keyword URL/method arguments and aliased constructors; aiohttp base paths join according to RFC 3986; directly imported names are resolved conservatively in their lexical scope; mapping reads with path-shaped keys are excluded. Unresolved Python HTTP calls retain optional method/client metadata (AIR 0.26.0). `aletheore query client-calls` aliases the existing HTTP-client evidence query (#1543).
- Added: the vulnerability check reads `gems.locked`, the name Bundler gives the lock file of a project that uses `gems.rb` in place of `Gemfile`. A folder with both `Gemfile.lock` and `gems.locked` has both read, and a gem pinned the same way in each is listed once.
- Added: `aletheore mcp-install` can set up Trae, selectable with `--target trae`.
- Added: framework detection names Starlette, Sanic, Tornado, Litestar, aiohttp, Quart, Bottle, Pyramid and Streamlit.
- Fixed: a repository's own license is read from the classifiers in `pyproject.toml`.
- Fixed: Python method parameter defaults are resolved in the enclosing class scope.
- Fixed: Council rejects oversized sealed objects before reading them into memory, and leaves a task unchanged when cancelling it with an invalid replacement.
- Fixed: Council stops reading a room when a page does not move forward, instead of looping.
- Fixed: Council, `verify`, the wiki, symbol intent and trace evidence handle more malformed values (such as `null`, `true` where a number belongs, or invalid JSON) instead of crashing or reading them as real ones.

## 0.20.2 - 2026-12-28

- Fixed: `tree-sitter-swift` is held below 0.7.5, with which the code graph missed calls to a Swift method named `each`.
- Fixed: Council reports or ignores malformed config, registry, inbox, outbox and resume data (such as `null`, a non-object, or `true` where a number belongs) instead of crashing or reading it as a value.
- Fixed: Council checks the size of bundles, blobs, attachments and clipboard images before reading them into memory.
- Fixed: Council closes lock files and releases wake locks when taking or releasing a lock fails.
- Fixed: a shallow-history count or commit time that git returns unreadable no longer stops the decisions reader.
- Fixed: the code graph ignores `true` or `false` given as a line number, and the graph diff accepts a module with no imports list.
- Fixed: a report rewritten quickly is noticed, and a failed Windows junction check no longer raises.

## 0.20.1 - 2026-12-27

- Added: `coverage-diff` and `scan` read Go coverprofiles (`go test -coverprofile`), and find `coverage.out` or `cover.out` at the repository root. The reader takes the execution count from each record; it took the statement count, so code that never ran could read as covered.
- Added: framework detection names Svelte, Angular, Nuxt, NestJS, Fastify, Hono, Koa, Astro and SolidJS.
- Fixed: `tests-for` recognizes C and C++ test files such as `foo_test.cc`, `foo_unittest.cc` and `test_foo.cpp`.
- Fixed: the Functional Source License (`FSL-1.1-MIT` and the like) is reported as unknown, not as the permissive license it turns into later.
- Fixed: `healthcheck` drops an Express parameter's pattern and modifier from the probed URL, so `/users/:id(\d+)` is probed as `/users/1` and no longer reported unhealthy.
- Added: `aletheore mcp-install` now also writes a Factory Droid target (`.factory/mcp.json`), selectable with `--target factory`.
- Removed: `aletheore scan` and `aletheore audit` no longer end with an invitation to install the GitHub App. The hosted app is closed to new installs and new plans, and its PR reviews end on 15 January 2027. The CLI, MCP server and GitHub Action are not affected.

## 0.20.0 - 2026-12-27

- Added: endpoint evidence includes Go Huma and Java Servlet routes.
- Fixed: licenses written with an attached version, such as `GPLv3`, `MPLv2` or `Apache2`, are recognized.
- Fixed: a large set of smaller bugs, mostly crashes or wrong results on unusual input, in scanner report parsing, route and API contract extraction, trace and coverage reading, call edges, the MCP server, the site scripts and Council. Council also gained fixes for a path traversal, snapshot decompression limits and storage quota races.
- Fixed: the MCP `aletheore_search` tool's `path_glob` reads `**` as any number of folders. `src/**/*.py` searched only files exactly one folder below `src`, without saying the rest was left out. `{a,b}`, a folder name and paths with brackets such as `app/[id]/*` work too.
- Fixed: file and folder arguments written as `./src/app.py` or as an absolute path work in every query. `query secrets` and `query ownership` answered that there was nothing, and blast radius, symbol path and import cycle answers were wrong.
- Fixed: `aletheore locate` and `usages` find code in files not yet added to git, and no longer lose their results when git is set to `color.ui=always`.
- Fixed: hotspots, ownership and churn include files with non-ASCII names. Existing data is rebuilt once on the next scan.
- Fixed: `aletheore verify` accepts citations of files such as `app/(auth)/login/page.tsx`, `src/routes/+page.svelte` and `routes/$id.tsx`. They were reported as unverified, some as outside the repository.
- Fixed: `tests-for` matches tests named after a class in Java, Kotlin, C#, PHP and Swift (`UserServiceTest.java`, `CartTests.cs`), and `user_spec.rb`, `util_tests.py` and Jest's `__tests__/foo.ts`.
- Fixed: framework, AI and database detection reads requirements such as `django~=4.2`, `uvicorn[standard]==0.30` and `openai<2`, and `.env.example` lines that start with `export`.
- Fixed: error-handling evidence no longer lists a variable (`raise e`, `throw e`) as an error type, and finds TypeScript abstract classes, Kotlin objects, Ruby `Mod::Error` and `Class.new(StandardError)`, Python exception groups, C++ `throw T{...}` and Rust `anyhow::bail!`.
- Fixed: `diff --format sarif` writes file locations as valid URIs when a path has a space, `#` or `%`.
- Fixed: `impact`, `usages`, `tests-for` and the MCP calls and change-impact tools keep their callers after an edit during `aletheore watch` or an MCP session. The first automatic rescan used to drop the call graph, so a function with callers was shown with none until the next full scan. The calls now stay from that full scan, follow functions that moved, and the answer says how old they are.
- Added: `aletheore query column-use TABLE.COLUMN` and the `aletheore_column_use` MCP tool list the code that uses a database column, in Django, SQLAlchemy, Rails and Laravel. On eight apps not used to write the rules, 98 of 99 sampled lines were right. See `docs/column-use.md`.
- Added: `aletheore impact --diff --check-columns` lists code that still uses a column the change drops or renames. Off by default: 10 of 33 reports were real problems when measured.
- Fixed: the database map no longer keeps a Django foreign key column after the field is removed or renamed, and reads more of the ways Rails and Laravel migrations drop columns. The rollback half of an SQL migration is no longer applied.
- Fixed: the database map finds Rails migrations in a subfolder, such as `backend/db/migrate` or `plugins/chat/db/migrate`, not only at the root.
- Fixed: Alembic migrations are read in revision order, not by file name. In one app with random file names, 16 columns were missing before.
- Fixed: `ALTER TABLE users DROP nick`, without the word COLUMN, is read in SQLite migrations.
- Fixed: the database map of a Rails app now reads `db/schema.rb`, so tables whose old migrations were deleted or squashed are found (43 tables instead of 5 in one app). Migrations newer than that file are applied on top. Tables with `id: :uuid` keep their `id` column, and generated, enum and other database-specific column types, multi-column `t.index` and `t.check_constraint` are no longer dropped. If the file is damaged or says a table could not be written to it, every migration is read as well. A foreign key on several columns no longer stops the database map, and `remove_index` finds an index by its columns, whatever its name.
- Fixed: crash reports could show your user name in a file path when an error was logged rather than raised, or when the home directory in use was not the one the code is installed under. Every text field is now cleaned, absolute code paths are left out, and so are the commands and web requests Aletheore made. Reports also no longer let Sentry look up an approximate city from the sender's network address.
- Added: `council` and `aletheore council` report their own crashes, under the same `aletheore config crash-reporting off` switch. A report holds the error type, where in the code it happened and version numbers; the error's text is left out because it could quote a message or an invitation. The tunnel registry can do the same when `COUNCIL_REGISTRY_SENTRY_DSN` is set.
- Added: the VS Code extension reports its own unexpected errors, with no file paths, symbols or code. `aletheore.crashReporting`, VS Code's telemetry setting and the CLI's switch each turn it off.
- Fixed: more Go calls get an edge: on channel receives, type-switch cases, named slice types and the results of function-typed fields ([#1344](https://github.com/Aletheore/Aletheore/issues/1344)).
- Fixed: a license lookup that failed (offline, rate limited, registry down) is tried again on the next scan. It was saved as "unknown" for 30 days.
- Added: `aletheore query decisions FILE` and the `aletheore_decisions` MCP tool list why a file is built the way it is, from ADR files, commit messages that state a reason and `WHY`/`NOTE`/`DECISION` comments, and flag decisions the file has moved on from ([#1545](https://github.com/Aletheore/Aletheore/issues/1545)). No model is called. Extraction accuracy has not been benchmarked.
- Fixed: Packagist packages get their license for every version. Only the newest version, or one where the license changed, had it, and versions tagged with a `v` (`v6.4.0`) were never found.
- Fixed: C call edges are no longer lost for functions in a header with an include guard, or for calls written `(name)(x)`; a function with one definition under `#ifdef` now gets an inferred edge ([#1531](https://github.com/Aletheore/Aletheore/issues/1531)).
- Fixed: a private key stored on one line, as in a Google service-account JSON file or an `.env` file, is reported. It was marked as a placeholder and left out of the dashboard, map and scan diffs.
- Fixed: NuGet packages with many versions, such as Serilog, get their license. The registry splits their version list into pages, which were not read.
- Fixed: more C++ calls get an edge: through namespace aliases and `using a::b;`, on type aliases, `make_shared`/`make_unique` results, casts, vector elements and lambda parameters, and written `(name)(x)` ([#1530](https://github.com/Aletheore/Aletheore/issues/1530)).
- Fixed: license expressions with parentheses and `AND` are read as SPDX defines them. `(MIT OR Apache-2.0) AND GPL-3.0-only` was reported as permissive and is strong copyleft.
- Fixed: more Kotlin calls get an edge: after `!!`, on list elements and `first()`, inside `with(x) { }`, through type aliases and bounded type parameters, and infix calls ([#1528](https://github.com/Aletheore/Aletheore/issues/1528)).
- Fixed: the vulnerability check works for projects with more than 1,000 dependency pins. OSV.dev rejects larger requests, so the check was skipped with "unreachable"; the pins are now sent in groups.
- Fixed: more Swift calls get an edge: after `if let a` and `guard let`, on static properties, array and dictionary subscripts, `first`/`last`, type aliases, bounded generics, ternaries and `??` ([#1529](https://github.com/Aletheore/Aletheore/issues/1529)).
- Fixed: `scan --scan-git-history` names the right file for a secret in a file with a space, a quote or a non-ASCII character in its name, and no longer depends on the user's git diff settings. With `color.ui=always` it found nothing.
- Added: `aletheore coverage-diff` lists the added or changed lines that no test ran, from a coverage report and the git diff, with `--fail-under` for CI.
- Fixed: coverage from another machine is matched to the right file when a package has the repository's name. `/home/runner/work/shop/shop/shop/settings.py` was read as `settings.py`.
- Added: with a symbol, the `aletheore_get_blast_radius` MCP tool also lists the functions that reach it through resolved calls, up to 3 deep, with call sites and confidence.
- Fixed: the vulnerability and license checks read npm packages installed inside a workspace (`packages/web/node_modules/lodash`). Only the copies in the root `node_modules` were checked.
- Changed: the dead-code scan no longer reports a file that nothing imports when a resolved call reaches it from a file in use; such files are listed under `reachable_by_call`. A finding whose only callers are inferred stays, and names one ([#1537](https://github.com/Aletheore/Aletheore/issues/1537)).
- Fixed: a Python stack trace whose message goes over several lines, such as a Pydantic `ValidationError`, gives the exception's type. It gave a field name from the message.
- Fixed: a scan of a C# repository with long method chains (about 20 or more linked calls, common in database queries and mapping setup) no longer hangs while building the call graph. The edges found are the same.
- Fixed: `aletheore watch` and the MCP server's watcher rescan after an edit to a dependency manifest (`package.json`, `requirements.txt`, `go.mod` and others), and after an edit in a source folder named `build`, `out`, `dist` or `release`. Build output that git ignores is still left alone, and such a folder is noticed as soon as it is made.
- Fixed: in a watch session, an edit to a manifest or lock file runs the vulnerability and license checks again, if the last scan ran them. A fixed version stayed reported, and a new package was not checked, until the next full scan. Offline, or when the MCP server has no `network` permission, findings for versions no longer named are dropped and the result says that it is out of date.
- Fixed: a `requirements.txt` saved as UTF-16, as `pip freeze > requirements.txt` in Windows PowerShell 5.1 writes it, is read as pip reads it. Its packages used to turn into one-letter names, so vulnerability, license and unused-dependency checks never saw them. A UTF-8 byte order mark no longer hides the first package.
- Fixed: a manifest that parses but has an unexpected shape, such as `"dependencies": "models"` in `package.json` or an empty `services:` in `docker-compose.yml`, no longer stops the scan.
- Fixed: Shield reads a UTF-16 requirements file the same way. The packages it declares count as declared, and an `--index-url` or `--extra-index-url` line in a file whose name starts with `requirements` marks the private index.
- Fixed: frameworks, AI libraries and database ORMs are found in every package of a monorepo, such as `backend/requirements.txt` or `apps/web/package.json`. Only manifests in the root folder were read. Manifests under `examples/`, `tests/` and `docs/` are not counted.

## 0.19.1 - 2026-12-24

- Changed: `aletheore path --max-hops` and `aletheore neighbors --depth` now reject values below 1 with a usage error.
- Fixed: `aletheore facts --path` rejects a path that is not a directory, and the "not indexed yet" message goes to stderr.
- Added: the VS Code extension has a Show Function Facts for This File command. It needs Aletheore 0.19.0 or later and says so when the installed CLI is older. The extension is not part of the PyPI package.
- Added: `TROUBLESHOOTING.md` covers errors from `facts`, `verify` and `mcp-install`, and function facts are in the docs index and glossary.
- Fixed: the test suite no longer writes test server entries into the real Claude Desktop and Windsurf configs of the machine running it ([#2091](https://github.com/Aletheore/Aletheore/issues/2091)).

## 0.19.0 - 2026-12-23

- Added: the Go rule `go-template-html-request` also reports request data converted to `template.URL`, which skips the `javascript:` scheme check. A conversion that starts with a fixed literal such as `"/search?q=" + x` is not reported ([#2086](https://github.com/Aletheore/Aletheore/issues/2086)).
- Fixed: `aletheore healthcheck` no longer ends in a traceback when an endpoint is unreachable or answers with an error status. The text report now prints how many of each there were; `--json` was not affected.
- Added: function facts. Every scan now records, for each function in 12 languages (Python, TypeScript/JavaScript, Java, Kotlin, C#, Go, Rust, PHP, Ruby, Swift, C, C++), the calls it makes in source order (resolved to their definitions where the call graph knows them), the guards that make it stop early and what they do, what it returns and raises with HTTP statuses (named constants such as `HTTP_404_NOT_FOUND` folded to numbers), and the `self`/`this` fields it reads and writes. It also records types with their fields, defaults and constraints, and the literal constants in a file. No model is involved. `aletheore facts <file or function>` prints them, `aletheore_explain` returns the card, and open-ended questions to `aletheore_ask` get a facts pack when the router has no rule for them. A card says what it leaves out (`…(N more calls not shown)`, unresolved calls, partial parses). The pass adds about 6% to a scan of 824 Python files with the worker pool `aletheore scan` uses, 16% in one process; `ALETHEORE_NO_FUNCTION_FACTS=1` turns it off. See `docs/function-facts.md`.
- Changed: function facts read C and C++ more completely. A header in a repository that has C++ sources is read as C++ (it used to be read as C, so the functions of a C++ header were not found), decoration macros and unbalanced conditional blocks no longer break a parse, `switch` cases and the action of a branch are recorded, and a call to a throwing helper (`throw_format_error(...)`, `FMT_THROW(...)`, a `fatal` or `die` function) counts as an exit with its message kept. Ranking stems words and matches error messages, and a how, what or why question is no longer treated as a location question.
- Changed: a function fact's call shows the branch it sits in (`Remove(favorite)  [only if favorite != null]`). Guards record only early exits, so a call under a non-exit `if` used to read as unconditional and a reader claimed a check was missing.
- Added: configuration, constant and view data in function facts. Top-level values (Kotlin, Python, TypeScript, Go, Rust, Swift, PHP config arrays), Ruby model macros, `Devise.setup`-style blocks and jbuilder views, C and C++ enums, `#define` constants and constant tables, PHP class constants, and the fields of anonymous Go structs with their binding tags are now recorded, and a question about a port, a secret, a password rule or an exit code finds the matching line. Long functions keep four times as many calls and guards, and a card picks the ones that match the question. Stored facts are now versioned, so an upgraded scanner re-reads files that did not change. C#, Kotlin and PHP field extraction had defects (a C# field's default was its own name) that are fixed.
- Added: function facts record what the code sets: assignments, local values and options. `client.timeout = 30`, `Client(timeout=30)` and `{timeout: 30}` all give the same key and value, in all 13 languages. Text that is cut to fit keeps a hash of the whole, so a change past the cut is still seen. A value handed to a credentials constructor (`BasicAWSCredentials("...", "...")`) is stored as `[redacted]`.
- Added: function facts cover code that runs outside a named function. File-level statements, static blocks and initialized globals are recorded under `<module>`; property accessors, initializer blocks, destructors, operators and indexers in Kotlin, C#, Swift, PHP and Java get entries of their own (`User.name.get`). Class annotations are kept in every language that has them, a file's only constant is kept, and Rust macros that act (`error!`, `query!`) and PHP's `exit` are recorded.
- Added: function facts record every condition (`if`, ternary, loop, `switch` and its cases), not only the ones whose branch leaves, in a form that formatting does not change. Reads by key (`env["X"]`) and deletes are recorded as well.
- Added: function facts say what becomes of an error: raised, returned as a value (Go, Rust, C), swallowed, turned into another, passed on, retried or handled.
- Added: function facts list what a function returns without a `return`: the last expression in Ruby, and one-expression bodies in JavaScript, TypeScript, Kotlin, C# and Swift.
- Added: function facts read the code inside Vue and Svelte components, ERB, Razor, JSP and Blade templates, and notebooks, on its real lines. This includes component markup and `<script>` blocks in server-side pages.
- Added: function facts list the files that were not read (too large, minified, unreadable, failed) and mark functions whose calls are worked out at run time. `aletheore facts FILE` says why a file has none.
- Added: function facts keep everything around a call (conditions, loops, transactions, locks, cleanup), whether it is awaited, and async calls nobody waits for.
- Fixed: a Go call in `if err := g(); err != nil` was marked as running only in the else branch. It always runs.
- Fixed: a Ruby `raise ApiError, "gone"` is recorded with its error and message. It was recorded as `raise`.
- Fixed: function facts hide a credential wherever it is in a value (`env("DB_PASSWORD") || "..."`, `String::from("...")`, `password ??= "..."`), also when the text is cut, and leave it out of the stored hash.
- Added: function facts record asserts, `yield`, Go channel sends and receives, PHP `echo` and `include`, constants set in a Ruby class, and the code inside Rust macros such as `assert!` and `vec!`.
- Changed: every record in function facts has a hash of its whole text that reformatting the code does not change, and `model.compared()` and `model.paired()` compare two versions of a file.
- Changed: a function without a name is named by where it is written (`f.<returned>`, `router.post('/users')`), no longer by its line, so adding a line above does not rename it.
- Changed: a call to a function that was passed in (`callback(x)`) marks its function as dynamic. It was listed as a call to a library.
- Fixed: function facts hide credentials that only their place gives away: `login("admin", "...")`, `"..." == password`, `props.put("password", "...")`, connection strings, `--password=...` in a command, and what `get_password()` returns.
- Changed: a Ruby call in function facts includes the text of its heredoc blocks, so a change in an SQL statement shows.
- Fixed: a private key quoted in code is redacted whole in function facts. Only its header line was, so the start of the key was stored.
- Added: `benchmarks/answer-quality/`, a harness that measures how well a model answers questions about a repository from different evidence packs, with 64 questions (56 with verified gold facts) and a model-free pack-recall screen. On that screen the facts pack holds as much of the gold answer as raw source at the same size (0.78 each, against 0.61 for the scan evidence alone). Judged answer quality has not been measured yet.
- Added: `aletheore mcp-install` writes config for Kilo Code, Junie and Qwen Code, and `--dry-run` says which files it would write without writing anything.
- Added: the vulnerability check reads `cabal.project.freeze` (Haskell), `deno.lock` (npm pins), `rebar.lock` (Erlang) and Gleam's `manifest.toml`, and follows `-r`/`--requirement` includes in `requirements.txt`.
- Added: `--json` on `runtime-error` and `ingest-traces`.
- Added: `aletheore doctor` reports whether Ollama is installed.
- Added: a JSON Schema for `.aletheore.json`, at `schemas/aletheore-config.schema.json`, and `aletheore init` now writes `exact_edges` into the file it creates.
- Added: the secrets check detects DSA, encrypted PKCS#8 and PGP private key headers.
- Improved: the license check recognizes more permissive SPDX IDs, reads the repository license from `[tool.poetry]` and `setup.cfg`, and finds `LICENCE`, `COPYING`, lower-case and `LICENSE-MIT`/`LICENSE-APACHE` files.
- Improved: event messaging output shows file locations and says when a check did not run.
- Improved: OCaml, Nim, Crystal, Gleam, Elm, Groovy, Solidity and VB.NET files are reported as unsupported instead of being passed over.
- Fixed: the Kotlin deserialization rule no longer misses a case where the input filter is null, or set and later reset to null.
- Fixed: diffs made with `diff.noprefix` or `diff.mnemonicPrefix`, and renames, keep real `a/` and `b/` directories in their paths.
- Fixed: error messages go to stderr, `ingest-sarif`, `query-dataflow` and `ingest-traces --listen` reject invalid input clearly, and `runtime-error` says it is waiting for input instead of sitting silent on a terminal.
- Fixed: a default `aletheore mcp-install` no longer exits 1 when `.gemini/settings.json` has comments or is not valid JSON. The file is skipped with a note, as for Zed; `--target gemini-cli` still reports it as an error ([#1914](https://github.com/Aletheore/Aletheore/issues/1914)).
- Fixed: a comment inside a Gradle `include` in `settings.gradle(.kts)` no longer hides subprojects from the vulnerability and license checks, and a commented-out `include` is no longer read ([#2080](https://github.com/Aletheore/Aletheore/issues/2080)).
- Fixed: the vulnerability check reads an aliased npm package in `package-lock.json` (`"old": "npm:lodash@4.17.20"`) under its real name, as it already did for pnpm and Yarn. Git and local-file packages in that file are no longer looked up on npm.
- Added: the vulnerability check reads PEP 735 `[dependency-groups]` from `pyproject.toml`, the table `uv add --dev` writes, and uv's older `[tool.uv] dev-dependencies` list ([#2021](https://github.com/Aletheore/Aletheore/issues/2021)).
- Fixed: a Rust workspace's own crates, path and git dependencies and private-registry crates in `Cargo.lock` are no longer looked up on crates.io, where a published crate with the same name gave them advisories that do not apply.
- Added: the vulnerability check reads `renv.lock`, so R projects are checked on their pinned CRAN packages. GitHub, local, Bioconductor and other non-CRAN sources are skipped ([#1978](https://github.com/Aletheore/Aletheore/issues/1978)).
- Fixed: the vulnerability and license checks read a NuGet version written as a child element (`<Version>1.0.0</Version>` inside `<PackageReference>`), which was skipped, and use `VersionOverride` over the central version.
- Added: a static analysis rule for Kotlin `ObjectInputStream` reading a Ktor or Spring request body or upload (`kotlin-object-input-stream-untrusted`, [#1922](https://github.com/Aletheore/Aletheore/issues/1922)).
- Fixed: the vulnerability and license checks read every Gradle subproject. An `include ':app', ':lib'` without parentheses, the usual Groovy form, was not read at all, and only the first project of `include(":app", ":lib")` was.
- Added: a static analysis rule for Ruby request data flowing into `constantize`, `safe_constantize`, or `const_get` (`ruby-constantize-request`).
- Fixed: a bare URL or path in `requirements.txt` (`git+https://...`, `./local`) is no longer read as a package named `git`, `https` or `.` and looked up on PyPI.
- Fixed: the vulnerability and license checks read a version 1 `Package.resolved`, which Swift 5.5 and earlier write; every pin in it was skipped. Packages added by SSH URL (`git@github.com:apple/swift-nio.git`) are now looked up by the right name too.
- Added: a static analysis rule for PHP request data from superglobals (`$_GET`, `$_POST`, `$_REQUEST`, `$_COOKIE`) flowing into `mysqli_query`, `mysql_query`, or PDO `query`/`exec` SQL calls (`php-sql-user-input`).
- Fixed: the vulnerability and license checks read Maven modules that take a dependency's version from their parent's `dependencyManagement` or properties, the usual layout of a multi-module project. Those dependencies were skipped.
- Added: the vulnerability check reads Julia's `Manifest.toml` next to a `Project.toml`, so pinned Julia packages are checked for known vulnerabilities. Standard-library and path entries are skipped ([#1980](https://github.com/Aletheore/Aletheore/issues/1980)).
- Fixed: a precompiled gem in `Gemfile.lock` (`google-protobuf (3.25.1-x86_64-linux)`) is looked up by its version alone, once. The platform was sent as part of the version, which then read as a pre-release older than 3.25.1.

- Added: routes are now listed for 40 more frameworks: CherryPy, web2py, Total.js, tRPC, Qwik City, Nitro/h3 file routes, Encore, Sapper, Struts, Vaadin, Armeria, Restlet, Grails, Wicket, Blade, Finatra, Tapir, Cask, ZIO HTTP, ServiceStack, Giraffe, Saturn, Suave, Goa, Fuego, Huma, Kratos/grpc-gateway HTTP bindings, Nickel, Thruster, Rouille, Roda, Padrino, Cuba, FuelPHP, Zend/Laminas config, Silex, Spiral, API Platform, Yii2 controller actions, Dart Frog, Serverpod and Perfect. Where a framework decides the verb inside the handler, or a prefix is set elsewhere, the route says so instead of guessing. Auditing every auth claim these readers make on 47 real repositories found and fixed seven wrong or missing results (Qwik sign-in pages read as guards, Tapir `securityIn(stringBody)` read as auth, Tapir `"a" / "b"` paths truncated, Padrino filters leaking between blocks, Laminas optional segments and old `array()` config, Nickel guards on mounted routers); `benchmarks/endpoint-frameworks` keeps 22 hand-read real routes as a regression check, and no repository crashed a reader or took over 30 s. Checked against real repositories (cask, finatra, ServiceStack examples, roda, dart_frog, giraffe samples, goa examples, huma, fuego, cherrypy, web2py, Total.js examples, tRPC, Nitro, struts-examples, armeria-examples, zio-http, tapir, Saturn, Suave, Thruster, nickel, rouille, padrino, cuba, API Platform demo, Silex and Yii2 skeletons, Spiral, Laminas). Auth is read for them too: ServiceStack `[Authenticate]`, Vaadin `@PermitAll`/`@AnonymousAllowed`, Grails `@Secured`, Wicket `@AuthorizeInstantiation`, Total.js `+`/`-` route flags, Encore `auth`, tRPC protected procedures, Tapir `securityIn`, ZIO HTTP auth aspects, Giraffe/Suave auth combinators, Goa `Security`/`NoSecurity`, Huma `Operation.Security`, API Platform `security`, Spiral `#[Guarded]`, Serverpod `requireLogin`, Dart Frog auth middleware, Yii2 `AccessControl`, Silex access rules, Roda/Padrino/Cuba authentication calls, and project filters or decorators (Armeria, Finatra, Cask, Thruster, Struts interceptors) resolved to their definitions. Verbs are narrowed where the source names them (CherryPy dispatch, Grails `allowedMethods`, Restlet resource classes, Dart Frog `switch`, Zend `verb`, Yii `VerbFilter`), Hertz routes are labelled Hertz, and convention routes (web2py, Grails) are marked unresolved when the application rewrites them.
- Improved: endpoint metadata is more accurate and measured. `request_type` is now the request payload type (not path or query scalars or framework context types), `response_type` is the declared body type with wrappers such as `ActionResult<T>` and `ResponseEntity<T>` unwrapped, and `middleware` lists clean names without routing, documentation or access-control attributes. Auth is read from recognised framework constructs (`login_required`, `permission_classes`, `AuthGuard`, `auth:sanctum`, `authenticate_user!`, `IsGranted`, FastAPI security schemes, Hapi `auth`, Ktor `authenticate`) and from user-named middleware whose definition in the repository rejects unauthenticated requests. A name alone, an optional-auth variant, or a definition that cannot be found stays unknown. On the 83-route planted fixtures auth is 100% precise at 98% recall; on the RealWorld spec routes auth recall rose from 7.5% to 94.8% (458 of 483 required routes) at 98.6% precision. Auth is also read from controller constructors (Laravel), Slim, Yii2, Nest `consumer.apply().forRoutes()`, Spring Security request rules, JAX-RS annotations, Go group and wrapper middleware, Rust request guards, DRF class permissions, Javalin roles, http4k filters, http4s `AuthedRoutes`, Phoenix plugs, Play action builders, Vapor and Masonite middleware, Moleculer and Drash services, and aspect-enforced annotations. JVM handlers that reach an authentication gate through service calls (Thorntail) and OpenAPI-style `security=[...]` decorators or `user: User = API.user_config` parameters (UtilMeta) are read too. Left unknown because the source does not say: CakePHP (auth comes from the CakeDC Api plugin's defaults), and routes where the implementation itself skips auth the spec asks for (Drash create/update, gominchao, two Phoenix actions, Slim feed). Fixed: Symfony routes took auth from any `IsGranted` later in the file, Laravel middleware leaked between neighbouring routes, Express routes with middleware took their handler from the first middleware, and Echo listed the handler as middleware. Method and measurement: [benchmarks/endpoint-metadata](benchmarks/endpoint-metadata/README.md).

## 0.18.1 - 2026-12-18

- Added: a static analysis rule for Go request data converted to `template.HTML`, `template.JS` or `template.HTMLAttr`, which turns off `html/template` escaping (`go-template-html-request`).
- Added: `--json` on `locate`. It prints each match with its file, name, kind, line range and source code, and says when the results were cut short or a file changed since the last scan. If nothing matches, it prints an empty list and exits with code 1, as before. The text output is unchanged (`src/tests/test_cli_json.py`, #1919).
- Added: `--json` on `verify`, listing each citation with its result and summary counts ([#1920](https://github.com/Aletheore/Aletheore/issues/1920)).
- Added: `--json` on `healthcheck`, listing every probed endpoint with its status, latency and a summary of checked, healthy, unhealthy, unreachable and skipped endpoints ([#1933](https://github.com/Aletheore/Aletheore/pull/1933)).
- Improved: infrastructure findings carry a severity. Checks for open admin ports, public storage, wildcard permissions and similar are critical or major; on a sample of 791 findings 22 are critical, 96 major and 673 minor (all were minor before). (#1931)
- Fixed: `aletheore scan` no longer crashes with a segmentation fault (exit 139) when the parser library is tree-sitter 0.26.0. That one release is now excluded; 0.25.x, 0.26.1 and 0.27 are fine. If you hit it before upgrading: `pipx inject aletheore "tree-sitter==0.26.1" --force`. (#1934)
- Fixed: the interactive scan question and the MCP static-analysis tool description no longer name the third-party analyzers. The question now reads "Include the sensitive-data flow scan?". (#1935)
- Fixed: a scan of a large Java repository (Apache Camel) no longer dies in HTTP client extraction. Two crashes: a JDK `HttpClient.send` whose request is built elsewhere, and a bare `get(...)` call in a file that imports JAX-RS. (#1926)
- Fixed: the Python call-edge scan could run for minutes on a string type annotation (an exponential regex). (#1915)
- Improved: call edges for Java (overloads that a known argument type cannot fit are ruled out), Kotlin (return types and constructors whose header spans lines) and Swift (values bound with `try` keep their type). (#1916, #1917, #1918)
- Fixed: the Go data-flow paths (HTTP input to command execution) could never run: the query had a syntax error and, once fixed, used properties current analyzers do not have. On 17 hand-built Go programs it now finds 11 of 12 real flows with 1 false flow of 5; it also treats `mux.Vars` and `Header.Get` as inputs. (#1932)
- Fixed: event messaging. It reads Go calls that take a context first, NATS request and queue subscriptions, same-file string constants as destinations, and no longer reports builder calls such as `.consumer().name("x")` as consumers. On 745 hand-labelled sites: Go NATS literal destinations 48% to 96%, Python NATS 87% to 100%, RabbitMQ precision 69% to 97%. (#1927)
- Fixed: service catalogs with more than 100 files (Backstage has 257) are read whole, and Pact files are found outside a folder named `pacts`. (#1929)
- Fixed: GraphQL directive arguments on a root field (`@deprecated(reason: ...)`) no longer appear as operations. (#1930)
- Fixed: `aletheore intent`
  - on a shallow clone (the GitHub Action's default checkout) no longer credits every symbol to the one boundary commit; coverage reports `shallow_history`;
  - finds ADRs in `doc/adr`, `docs/decisions` and `docs/architecture-decisions`;
  - uses `class` as the label for classes;
  - labels classes `class` (correcting the earlier label);
  - no longer reads a color like `#000000` in a commit message as issue 0;

  - uses `class` as the label for class symbols;
  - no longer reads a CSS color such as `#000000` in a commit message as issue 0;
  - scans the files changed in the last year first, 8 at a time, and prints a "Partial coverage" line when a time or size limit cut it short; `aletheore intent <file>` computes a file the stored scan missed. On Apache Camel (89k commits): 28 s instead of a 60 s time-out, 19,163 symbols linked instead of 1,943. (#1936)

## 0.18.0 - 2026-12-18

- Added: `aletheore scan` also writes a persistent code graph index to `.aletheore/graph.db` (files, symbols and typed edges with a confidence and a call-site line), and three new commands read only that index: `explain` (what a symbol is, who calls it and what it calls), `path A B` (every hop between two symbols, with the weakest hop's confidence) and `neighbors`, all with `--json`. `air.json` is unchanged. `usages`, `dependents`, `tests-for`, `impact` and the MCP tools (including a new `aletheore_explain`) read the index when it describes the same scan and fall back to `air.json` otherwise; `ALETHEORE_NO_CODE_GRAPH_READS=1` turns the index reads off. The index also stores `inherits`, `type_ref` and `value_ref` edges for all twelve call-graph languages, so a subclass, a type annotation or a function passed as a value now shows up in `usages`, `impact` and `tests-for` (`explain` lists them apart from callers; `neighbors` and `path` follow them with `--references`).
- Added: exact call edges from each language's own tooling, on by default. `aletheore scan` resolves calls exactly where the language's compiler or indexer can (TypeScript, Python, Go, Ruby, C and C++ with `compile_commands.json`, Java, Rust, C#) and keeps Aletheore's own call analysis everywhere else, merged per call site; resolved edges carry the new `exact` confidence. The tools are pinned with vendor checksums and downloaded once into `~/.aletheore/indexers` after a one-time question in a terminal (with no terminal, such as CI, only tools already downloaded are used), and they run in an operating-system sandbox with no network. `--exact-edges` and `--no-exact-edges`, `ALETHEORE_NO_EXACT_EDGES=1` and `ALETHEORE_NO_INDEXER_DOWNLOAD=1` control it, and `--explain-network` lists the downloads.
- Added: coverage reports. `aletheore scan` reads an LCOV, Cobertura or coverage.py JSON report (`--coverage PATH`, or a conventional report it finds itself) into the evidence, and `aletheore query coverage FILE` prints a file's coverage. Malformed, truncated or oversized reports are rejected with a clear message. Coverage is not in the index or the MCP tools yet.
- Added: `aletheore impact` and the `aletheore_change_impact` MCP tool say what a change reaches: the transitive callers of a symbol, a file or the working-tree diff, the endpoints and tests they reach, importers the call graph did not show and incompatible signature changes, from the stored evidence only.
- Added: `aletheore runtime-error` and the `aletheore_runtime_error` MCP tool resolve a pasted stack trace (Python, Node, Java, Go, Ruby, PHP and pytest) to the functions it names in the scanned repository, with `exact`, `inferred`, `weak` or `unavailable` per frame.
- Added: `aletheore dashboard` opens on an interactive architecture map built from the scan (subsystems, import arrows, lenses for risk, hotspots, dead code, endpoints and changes since the last scan, a blast radius for any file and a compare against a branch or an earlier scan). The earlier page is at `/classic`.
- Added: `aletheore mcp-install` writes config for Windsurf, Roo Code, Zed and Gemini CLI. During a default run a Zed `.zed/settings.json` that has comments is skipped with a note instead of failing the command; `--target zed` still reports it as an error.
- Improved: call edges find far more calls in ten languages (against compiler truth: C .93, Java .96, TypeScript .95, Go .92, C# .89, Python .82, Rust .73, Kotlin .72, Swift .57), Python calls outside any function get a `<module>` caller, and PHP and Ruby have call-edge extractors.
- Improved: `usages` answers per definition from the call graph, with resolved calls and textual matches in separate groups, so two functions with the same name no longer share one list.
- Added: static analysis rules for Ruby shell commands built from request data (`ruby-shell-command-request`), JavaScript `eval` and `Function` from Express input, Go `exec.Command` with a shell `-c` and PHP shell execution.
- Added: the secrets check recognizes Shopify, Linear, Postman and Grafana tokens.
- Fixed: `aletheore mcp-install` skips an existing config file that is nested so deeply it overflows the JSON parser, with the usual "not valid JSON" message, instead of crashing.

- Added: `aletheore hallbook files <skill> --json` prints the skill id, its companion files and the true total, so a script can tell when the list was cut.
- Added: `--json` on `status`. It prints the installed version, the update check result, crash reporting (`enabled`, `env_override`), managed-audit login (`logged_in`, `verified`, `account_login`, `plan`) and Hallbook login (`logged_in`). Tokens are never included, and the text output is unchanged (`src/tests/test_cli.py`, #1687).
- Added: Recognize Node `undici.request` calls through namespace and named imports, including explicit methods in options objects.
- Added: Recognize direct Rust `surf` and `isahc` HTTP verb functions with literal targets; dynamic URLs remain unresolved.
- Improved: Resolve Axios `baseURL` through a unique local config object and structured-config accessors, then compose it with request paths.
- Fixed: Keep GraphQL schema definition blocks out of client-operation extraction while preserving operation documents and fragment expansion.
- Improved: Resolve URL config keys passed to common accessors such as `getProperty`, `getString`, and `GetValue` across supported languages, including Go configuration libraries.
- Improved: Resolve known base settings inside Python, Ruby, Swift, Kotlin and C# interpolated request URLs while retaining unknown path expressions as route parameters.
- Improved: Resolve unique URL-like scalar settings from repository-local JSON, YAML, TOML, INI, properties and `.conf` files when source code reads the setting by key; conflicting config values remain unresolved.
- Improved: GraphQL client operations resolve uniquely named fragment definitions across local documents, including `gql`/`graphql` tags; duplicate fragment names remain unresolved and are reported.
- Added: Recognize imported JavaScript and TypeScript `got`, `ky`, and `superagent` verb calls, including ES module aliases and CommonJS `require` bindings; computed targets remain unresolved.
- Added: Recognize Python Tornado `HTTPClient` and `AsyncHTTPClient.fetch` calls with explicit methods and literal request paths; computed destinations remain unresolved.
- Added: Recognize C# Flurl URL extension calls with literal receivers and explicit HTTP verbs, including JSON helpers; computed receivers remain unresolved.
- Added: Recognize Ruby HTTParty class-level requests and calls from classes that explicitly include the HTTParty module.
- Added: Recognize Apache HttpClient 4.x/5.x `execute(new HttpGet(...))` style calls when the client type, request type, verb, and path are statically identifiable. Dynamic request destinations remain unresolved.
- Added: Recognize C# RestSharp `Execute`/`ExecuteAsync` calls with literal `RestRequest` paths and explicit method enums.
- Added: Recognize Go `fasthttp` package verb helpers, including import aliases, and join their literal URL arguments to route candidates.
- Added: Resolve supported environment URL reads from checked-in example dotenv files in the tree-sitter-backed language families. Values remain inferred and origins are discarded; live environment files are not read.
- Added: Recognize unique repository-wide literal URL constants across supported source families when the local call passes the constant by name; mark those cross-file joins inferred because import and scope binding are not established.
- Added: Recognize Rust `ureq`, Ruby `Faraday`, and Symfony HttpClient interface calls alongside the existing adapters; only explicit methods and static targets are joined.
- Improved: gRPC client-to-contract candidates use recognized generated client receiver types to narrow services that share an RPC method name. Untyped or dynamic receivers remain ambiguous; runtime destinations are not claimed.
- Added: HTTP client calls can resolve named imports of literal URL constants from repository-local JavaScript, TypeScript, and Python modules, including imported client base URLs. Runtime configuration and nonliteral expressions stay unresolved or inferred.
- Added: GraphQL documents resolve bounded repository-relative `#import` fragment chains, including nested and cyclic references; unresolved or excluded imports are reported with their reason.
- Added: HTTP client extraction recognizes Python `urllib3.PoolManager`, `http.client` connections, and `urllib.request.urlopen` alongside existing clients. Only literal request targets and explicit methods are joined; destination origins are discarded.
- Added: a Semgrep rule, `js-open-redirect-express`, for JavaScript code that passes Express request data (`req.query`, `req.body`, `req.params`, `req.headers`) to `res.redirect` (with or without a status) or `res.location`, including string concatenation and template literals. A literal relative-path prefix written in the redirect argument (`"/home/" + id`; `` `/${x}` `` is reported), a literal target, and a value checked with an allow-list (`includes`, `has`, `indexOf`), a `startsWith("/") && !startsWith("//") && !startsWith("/\\")` test (without the backslash clause it is reported, since browsers read `/\` like `//`; only the guarded branch of an `if` or ternary is sanitized, so the `else` branch is still reported) or a parsed-URL origin comparison are not reported (CWE-601).
- Added: a Semgrep rule, `csharp-process-start-command-injection`, for C# code that passes ASP.NET Core request data (`Request.Query`, `Request.Form`, `Request.Headers`, or an action parameter marked `[FromQuery]`, `[FromForm]`, `[FromBody]`, `[FromHeader]` or `[FromRoute]`) to `Process.Start` or to the `FileName` or `Arguments` of a `ProcessStartInfo`, including string concatenation and interpolation.
- Fixed: `query endpoints` reads Hyperf. Its routes were not listed at all, whether declared in `config/routes.php` (`Router::addRoute`, `Router::get` and the other verbs, under `Router::addGroup` prefixes, which Hyperf concatenates as written) or by controller annotations, as PHP 8 attributes or Hyperf 2 docblock annotations (`Controller` with `GetMapping` .. `RequestMapping`, and `AutoController`, whose public methods are routes). Paths follow the framework's `DispatcherFactory`: a relative mapping path under the controller prefix, a prefix derived from the class name when none is given, FastRoute optional tails as one route each. A prefix or method list that is not a literal leaves the route unresolved. On nine real projects scored once before their code was read, every route declaration is listed but those Hyperf itself ignores (a mapping on an `AutoController` method) and those in a trait; the public methods an `AutoController` takes from a trait or parent class are not read (`benchmarks/endpoint-realworld/RESULTS.md`).
- Added: `tests-for` and change impact recognize Mocha's default folder. Mocha collects every `.js`, `.cjs` and `.mjs` file directly under `test/`, so `test/app.js` is now a test when a script in that package's `package.json` runs Mocha on the default folder. Without such a script (a Jest project's `test/setup.js`), or when the script or the Mocha config chooses its own files, nothing changes.
- Extract local AsyncAPI 2.x and 3.x send/receive operations as event contract evidence, with exact channel/code candidates and cross-repository broker destination matches kept separate from HTTP routes.
- Read local Backstage catalog entities, ownership, systems and explicit dependencies into Aletheore evidence; cross-repository graph edges preserve declared provenance and do not resolve remote catalog locations.
- Import Pact consumer interactions as contract-only API evidence and keep them out of server-route matching.
- Map GraphQL schema fields and Protocol Buffer service methods as contract endpoints, with explicit protocol tags to keep them separate from HTTP routes and avoid assuming a transport from the IDL alone.
- Add an opt-in local infrastructure policy scan to the normalized Aletheore findings. It emits repository-relative, exclusion-filtered findings and skips scanner-managed secrets, dependency, image, and Terraform-plan frameworks; downloaded policy data is disabled.
- Add structured Go HTTP-input-to-command-execution paths from Joern to the queryable local data-flow evidence store. The current catalog is explicitly scoped; it does not claim complete Go taint coverage.
- Added: `aletheore intent` connects current symbols to the commits that last shaped their lines, explicit issue or PR references in commit subjects, and named ADRs. It uses local Git history, performs no network requests, and reports its file, symbol, ADR, and time caps.
- Added: standard scans map literal Kafka, RabbitMQ, Redis Pub/Sub, and NATS producer/consumer destinations across supported source grammars; exact-name links remain static candidates, Kafka aliases may be inferred, RabbitMQ routing keys stay separate from queues, and dynamic or ambiguous cases remain in coverage. `aletheore messaging` shows the evidence.
- Changed: `--help`, the scan prompt and the READMEs describe the static-analysis scanners without naming them. Flag names (`--check-bearer`, `--check-joern`) and environment variables are unchanged.
- Fixed: Kotlin and Swift call edges miss far fewer calls. Both grammars put a function parameter's default value beside the parameter, so every function with defaults was treated as needing all its arguments and a call that left one out was dropped. Also resolved now: a bare call to a Kotlin extension function on the implicit receiver, calls inside `init` blocks, a Kotlin constructor call where several constructors fit (an `inferred` edge to the class), a file-private top-level Kotlin function no longer makes an import ambiguous, Kotlin files that tree-sitter cannot parse (constructor on the line after the class name, `inline = true`), a Swift trailing closure filling a parameter, and Swift enum cases with payloads. Against compiler truth the share of call sites matched rose from .37 to .66 (kotlinpoet), .46 to .62 (mordant), .25 to .43 (Alamofire) and .47 to .52 (swift-argument-parser), with site precision at .985 or better on every repository.
- Fixed: JavaScript, TypeScript, C, C++ and C# call edges miss far fewer calls. CommonJS `require` forms resolve (`const { A } = require(...)`, `module.exports = fn or class`, `exports.name = function`), plain JavaScript reads JSDoc `@param`, `@returns`, `@type` and `this`, arrays of a class type type their loop variables and `forEach`/`map`/`filter` callbacks, C and C++ files that the grammar rejects are re-read with decoration macros blanked and macro type arguments treated as identifiers, C# files broken by `#if` branches are re-read with the directives blanked, a C# `using` inside a namespace resolves relative to it, Python calls in parameter defaults and annotations (`x: str = typer.Option(...)`) count, Go element types of maps and slices carry through indexing, `range` and comma-ok lookups, a Go `type T = interface{...}` alias resolves its methods, Java calls inside nested classes are walked (the nested type's name was built without its dot, so none were), Java overloads see array types and caught exception types, and Rust types the elements of `Vec<T>`, slices, maps and consts so loops, closures, indexing and `first()` resolve their method calls. C# extension methods on literals, primitives and library types (`"x".Pluralize()`, `3.Megabytes()`) and top-level statements (`Program.cs`) now produce edges (Humanizer .59 to .81). A C call to a function-like macro (`lua_pop(L, 1)`) now gets `inferred` edges to the functions the macro body calls (lua .67 to .94, zlib .65 to .87). C++ calls now resolve through `std::shared_ptr`/`unique_ptr` parameters, range-for over `vector`-like members and params, local `auto` lambdas, function-like macro bodies, and headers with bare statement-like macro lines (clangd-checked on cxxopts .29 to .61, fmt .23 to .37). Swift calls now resolve inside subscript accessors, through `super.`, across byte-identical copies of a file, and among same-label overloads by argument type, falling back to an inferred edge to the first overload (Alamofire .38 to .55, swift-log .39 to .70). Swift also resolves `any`/`some` types, closure parameters typed from the declared function type, and library types the repo extends (Alamofire to .72, swift-argument-parser .50 to .60). Kotlin now walks property getters, setters and `by` delegates, `f(a) { ... }` calls, `super.` calls, supertype constructor calls, extension-function receivers and `!a.f()` (kotlin-logging .58 to .76, mordant .64 to .72, kotlinpoet .68 to .75, clikt .55 to .61). Kotlin also links extension functions on library receivers by name (kotlinpoet to .80). Python loop variables take the element class of annotated iterables (`list[X]`, `Sequence[X]`, through `reversed`/`sorted`/`list`), `Result[T]` returns resolve to `Result`, and closures see the typed names of their enclosing function (pluggy .54 to .69). TypeScript namespace members (`errorUtil.errToObj()`), objects that spread namespace imports (`const z = { ...a, ...b }`) and `X.init()` on a factory-made const resolve (zod .72 to .95). Java and C# calls to overloads that argument types cannot tell apart (and C# named arguments, generic parameters, `nameof`) get an `inferred` edge to the first overload (Java .91 to .96, C# .82 to .89). Against compiler truth the share of call sites matched rose from .00 to .70 (fastify) and .24 to .76 (commander.js) from .02 to .82 (CLI11), .51 to .90 (typer), .44 to .96 (viper), .59 to 1.00 (testify) and .47 to .80 (FluentValidation), Java overall .79 to .91 (gson .59 to .85, codec .59 to .85) and hyperfine .56 to .74, with site precision at .985 or better.
- Fixed: a scan lists each directory once, not once per stage. The scan walked the repository from its root fourteen times (language detection, the module graph, manifests, secrets, schema, source roots and others), each pruning its own way; the shared walker (`aletheore.tree_walk`) keeps one listing per directory for the duration of a scan and every stage still filters it as before, so results are unchanged: the complete evidence for Apache Camel (140 MB) is byte-identical to the previous version's. A second walk of Camel costs 0.05 s instead of 1.1 s. Dead-code analysis also no longer indexes every `.kt` and `.java` file before looking for an `AndroidManifest.xml` that most repositories do not have (9 s on Camel). Together with the endpoint change, a `watch` rebuild after a one-line edit on Camel went from 106 s to 52 s.
- Fixed: endpoint mapping no longer parses and walks every Java file that cannot hold a route. Each Java extractor is gated on text it must contain (a Spring annotation name, a framework package, or a route rule's gate), and a file with none of it is now skipped before parsing. On Apache Camel (24,500 Java files, 390 endpoints) the result is identical to before, edge for edge, and the stage dropped from 40 s to 14 s on every rebuild, so a `watch` rebuild after a one-line edit went from 106 s to 74 s.
- Fixed: the dashboard's History tab no longer parses every saved snapshot on every request, and no longer freezes the dashboard while it does. On Apache Camel (snapshots of 220 MB, up to twenty kept) each `/api/history` request took 2.5 to 3.4 s for three snapshots and ran on the event loop, stalling the live-refresh stream. Each snapshot's summary is now stored beside it (`.aletheore/history/.summaries.cache`, written at save time and keyed by file size and modification time), the request costs a directory listing (0.00 s once warm), and the work runs off the event loop. Re-indexing also keeps reused vectors as one float32 block instead of Python lists (307 MB retained for 123 MB of vectors; it was about 1 GB).
- Fixed: the scan no longer parses every saved snapshot in full to rotate them, and MCP results are cheaper to size. A snapshot of a big repository is 150 MB or more (Apache Camel: 220 MB), and every scan ended by parsing up to twenty of them just to read each one's `scanned_at`, which is now read from the file header. Snapshots are written as compact JSON like `air.json` (0.8 s instead of 3.4 s on Camel, and 30% smaller). The MCP token budget measured sizes with the round-trip check that guards delivered text, which decoded every large intermediate result; sizing now skips it, and the text actually delivered is still verified (`aletheore_static_analysis` on Camel: 3.1 s to 1.0 s; `aletheore_changes`: 5.1 s to 2.7 s).
- Fixed: a mistyped path or symbol in `tests-for`, `dependents`, `usages` and `query` no longer takes about ten seconds to produce its "did you mean" list on a repository of 24,000 files. The suggestions come from a new `aletheore.fuzzy.close_matches`, which returns exactly what `difflib.get_close_matches` returns (checked against it on randomized input) but stops scoring candidates that cannot enter the top three.
- Changed: module clustering (the subsystems in `query cluster` and the dashboard) now uses seeded Louvain instead of greedy modularity. The old algorithm is pure Python and took 183 seconds on the 11,700 non-test modules of Apache Camel; Louvain takes about a second there and scores higher modularity (0.61 against 0.55). The clusters are different from before (about 84% of module pairs are grouped the same way), the result is the same on every scan of the same graph, and cluster ids are ordered largest first. Kotlin imports are also resolved through the per-scan source-root index (a 1,000-file multi-module build went from 30 s to 1.3 s), and `benchmarks/scan-scaling/` measures how the scan scales with repository size in twelve languages.
- Fixed: a scan of a repository with many Java source roots no longer takes hours. Resolving each import probed the filesystem under every source root, and ranking candidates compared each against every root, so the cost grew with imports times roots (Apache Camel, with about 1,100 roots and 213,000 import lines, ran over 54 minutes without finishing). Roots are now listed once per scan and an import is a dictionary lookup. On Camel the module graph takes 139 seconds and the whole scan 18.7 minutes; on a 2,580-file subset the dependency graph is identical edge for edge to the old one (5,630 edges).
- Fixed: `query endpoints` reads Gin's `HEAD(..)`, `OPTIONS(..)` and `Handle("METHOD", path, ..)`. They were dropped, and `Handle("MOVE", "/dav/*path", h)` was listed by the net/http matcher as a route whose path is `MOVE`. On ten real projects all 48 such calls are now listed and the 16 misread routes are gone (`benchmarks/endpoint-realworld/RESULTS.md`).
- Fixed: `query endpoints` reads Echo's `Add(method, path, ..)` and `Match([]string{..}, path, ..)`, and Fiber's `Add(method, path, ..)` and v3 `Add([]string{..}, path, ..)`, with the methods as strings in capitals or as `http.Method*` / `fiber.Method*` constants. These routes were dropped. On ten real projects all 132 such methods are now listed (`benchmarks/endpoint-realworld/RESULTS.md`).
- Added `aletheore_lsp_references`, an opt-in MCP tool that asks a live language server who references one
  declaration. It exists only when the operator grants the new `exec` effect (`ALETHEORE_MCP_ALLOW=...,exec`), only in
  the full profile, and its results never enter `air.json`, Shield or benchmark scoring. It covers the thirteen
  languages the scanner supports, needs the language server installed, and reports a missing one instead of failing.
  Java, Kotlin and C# servers run the repository's own build and also need `ALETHEORE_LSP_TRUST=1`. See
  [`src/README.md`](src/README.md#language-server-references-exec) for measured accuracy and limits.
- Added: `--json` on `cycles`. It prints each circular-import group as a list of file paths with one example chain, plus the coverage (static imports only, modules considered, what is not tracked) and the staleness (`fresh`, `stale` or `unknown`, with the files changed since the scan) that the text report's footer states, from the new `cycles_data`. `--under` and `--exclude` apply as in the text report, and the text output is unchanged. `count` is the number of groups found, so `count == len(cycles) + truncated` (groups past the display cap are only counted); when scoped, `count` covers the groups with a file in scope and `repo_count` carries the repo-wide total (`src/tests/test_cli_json.py`, #1648).
- Added: `--json` on `dependents`, `tests-for` and `usages`. Each prints the structured answer the text report renders from (`dependents_data`, `tests_for_data`, `usages_data`), so a caller no longer re-parses prose: file and package lists with the counts the footer states, the two `tests-for` confidence tiers with the signal counts, and the definition and hit lists with the truncation count. The text output is unchanged and both modes are covered in `src/tests/test_cli_json.py` (#1542).
- Fixed: `query endpoints` reads a Go route whose path is a raw string (in backticks), such as ``r.HandleFunc(`/redirect/{n:[\d]+}`, h)``, and no longer cuts a path at its first escape (`"/ratings/{id:\\d+}"` was listed as `/ratings/{id:`). This applies to the net/http, gorilla/mux, Gin, Echo, Fiber, chi and httprouter readers. On nine real projects it lists 104 routes more and repairs 27 cut paths (`benchmarks/endpoint-realworld/RESULTS.md`).
- Added: `aletheore ingest-traces` reads OpenTelemetry OTLP trace files (JSON, or binary protobuf with no new dependency) and maps their HTTP server spans onto the scanned endpoints and, through `code.*` attributes and endpoint handlers, onto functions; `aletheore query observed` answers whether an endpoint or function was reached by that traffic, and `query evidence-for-endpoint` (CLI and the `aletheore_find_evidence_for_endpoint` MCP tool) carries the same traffic summary. `aletheore ingest-traces --listen PORT` receives OTLP/HTTP traces (JSON or protobuf) on the loopback interface and saves them as they arrive. The endpoint scanner now applies aiohttp `add_subapp` prefixes to `RouteTableDef` routes reads Laravel `->where('x', '.*')` catch-alls, keeps the digit-only and catch-all constraints of Tornado regex groups, reads Actix `.guard(guard::Get())` methods and Hono `:id{regex}` parameters, and does not take a root `/*` route at its word when an instrumentation reports nothing else. The scanner also now lists FastAPI `api_route`, Rails `match ... via:`, Django `include(<same-file list>)` and Fastify `register(plugin, { prefix })` routes, which the benchmark showed it was missing. Spans the evidence cannot place stay unmapped with a reason instead of being guessed. Measured against 22 instrumented sample apps (and an HTTP-only variant of one) in `benchmarks/otel-map/` (Flask, Django, FastAPI, Starlette, aiohttp, Falcon, Tornado, Express, Fastify, Koa, NestJS, Next.js, Hono, Gin, Echo, Fiber, Spring Boot, ASP.NET Core, Rails, Sinatra, Laravel, Actix Web): 0 wrong of 960 mapped, against 3.2% wrong for exact matching (24 of 761). The first held-out runs were not all clean (3 wrong on FastAPI, 1 on Starlette, 4 real ones among 54 as scored on the fifth set (Tornado) and, on the sixth, a scanner gap (Actix guards), a parser bug (Hono `:id{[0-9]+}`) and an instrumentation that reports `/*` for every request (Hono), each before a fix); `benchmarks/otel-map/RESULTS.md` says how.
- Fixed: `query endpoints` now finds routes it missed on real RealWorld ("Conduit") implementations, found by scoring the scanner against 46 open-source repositories (`benchmarks/endpoint-realworld/`): Javalin `ApiBuilder` handler-only verbs inside nested `path()` blocks (`get(controller::list, Role.X)`); Kotlin JAX-RS resources, with `@Path` constants and `$CONSTANT` templates resolved across files (an unresolvable one is listed as unresolved, not guessed), and Java `@Path(Constants.X)`; Symfony docblock `@Route` annotations and invokable controllers; Fastify plugins that take their prefix at registration (`options.prefix + 'x'`, listed as partly unresolved, and never matched to a trace by path); Lumen routes written on `$router`; gorilla/mux `Methods("GET").Path("/x")` chains; Play `conf/routes`; Phoenix routers (scopes, `resources`, `only`/`except`); koa-router `del`; Hapi route objects; Adonis route groups; Fastify plugin prefixes; Django `include()` and Rails `match`. Routes are also found from OpenAPI/Swagger contract files (labelled `openapi`, noted as coming from the contract), and for Blink, Tapak, Yii-style URL rules (Yii2, Luya), Spock, IHP, Zotonic, Jetzig, Tokamak, Kara, Xitrum, ZKWeb, Grapevine, Simplify.Web, Cutelyst, Frappe, Marten, Spider-Gazelle, Coast, Kelp, Volt, Alpas, kweb, Pakyow, Sihl, Martini, Macaron, Goji, Pippo, Rapidoid, Ninja, Nutz, webman, ThinkPHP, go-zero, Loco, Nova, Pedestal, Lor, Fullmoon, Opium, HappyX, Ambiorix, GCDWebServer, web.py, wfrest, cinatra, Alchemy, Prolog (SWI-Prolog), Pascal (Horse), Ada (AWS), Visual Basic .NET attribute routes, Haskell Servant, Perl Catalyst, Perl (Mojolicious, Dancer2), Crystal (Kemal, Lucky, Amber), Nim, Julia, R (plumber), Haskell (Scotty, Yesod), OCaml (Dream), Erlang (Cowboy), Clojure (Compojure, reitit), Lua (Lapis), Zig (httpz), C (mongoose), Yii2, CakePHP, Vapor tables, C++ (cpp-httplib, Crow, oat++, Drogon, Pistache), Scalatra, Akka HTTP, Ratpack (Groovy), Dart shelf_router, Fat-Free `routes.ini`, Scala Play (sird), http4s, http4k, Masonite, Loopback, routing-controllers, tsoa, Astro, Remix, Spring functional routes, FastEndpoints, Gotham, Iron, Leaf, Beego, Plug, Sails, Iris, Spark, Vert.x, Jooby, Ratpack, Helidon, Nancy, Tide, Salvo, Poem, Flight, Fat-Free and Phalcon, as declarative rules (`src/aletheore/route_rules.py`) checked against real projects; Moleculer and Drash are rules too, and a path the file changes with a base path or nesting the rule does not follow is listed as unresolved. A source file with a byte that is not valid UTF-8 no longer stops the endpoint scan, and a Go `vendor/` directory written by `go mod vendor` is skipped by every scan stage (a repository that vendors its dependencies used to take over 25 minutes to scan). Go `vendor/` directories are no longer read for routes (a repository that vendors a web framework used to take minutes to map).
- Fixed: `query endpoints` reads a Go route whose method is a net/http constant: gorilla/mux `.Methods(http.MethodGet)`, chi `Method(http.MethodPut, ..)`, httprouter `Handle`, `Handler` and `HandlerFunc(http.MethodGet, ..)`. These routes were dropped. chi `MethodFunc` is now read too, with a literal or a constant. On ten real projects it lists 234 routes more (`benchmarks/endpoint-realworld/RESULTS.md`).
- Fixed: `query endpoints` now finds routes it missed on real RealWorld ("Conduit") implementations, found by scoring the scanner against 46 open-source repositories (`benchmarks/endpoint-realworld/`): Javalin `ApiBuilder` handler-only verbs inside nested `path()` blocks (`get(controller::list, Role.X)`); Kotlin JAX-RS resources, with `@Path` constants and `$CONSTANT` templates resolved across files (an unresolvable one is listed as unresolved, not guessed), and Java `@Path(Constants.X)`; Symfony docblock `@Route` annotations and invokable controllers; Fastify plugins that take their prefix at registration (`options.prefix + 'x'`, listed as partly unresolved, and never matched to a trace by path); Lumen routes written on `$router`; gorilla/mux `Methods("GET").Path("/x")` chains; Play `conf/routes`; Phoenix routers (scopes, `resources`, `only`/`except`); koa-router `del`; Hapi route objects; Adonis route groups; Fastify plugin prefixes; Django `include()` and Rails `match`. Routes are also found from OpenAPI/Swagger contract files (labelled `openapi`, noted as coming from the contract), and for Blink, Tapak, Yii-style URL rules (Yii2, Luya), Spock, IHP, Zotonic, Jetzig, Tokamak, Kara, Xitrum, ZKWeb, Grapevine, Simplify.Web, Cutelyst, Frappe, Marten, Spider-Gazelle, Coast, Kelp, Volt, Alpas, kweb, Pakyow, Sihl, Martini, Macaron, Goji, Pippo, Rapidoid, Ninja, Nutz, webman, Nova, Pedestal, Lor, Fullmoon, Opium, HappyX, Ambiorix, GCDWebServer, web.py, wfrest, cinatra, Alchemy, Prolog (SWI-Prolog), Pascal (Horse), Ada (AWS), Visual Basic .NET attribute routes, Haskell Servant, Perl Catalyst, Perl (Mojolicious, Dancer2), Crystal (Kemal, Lucky, Amber), Nim, Julia, R (plumber), Haskell (Scotty, Yesod), OCaml (Dream), Erlang (Cowboy), Clojure (Compojure, reitit), Lua (Lapis), Zig (httpz), C (mongoose), Yii2, CakePHP, Vapor tables, C++ (cpp-httplib, Crow, oat++, Drogon, Pistache), Scalatra, Akka HTTP, Ratpack (Groovy), Dart shelf_router, Fat-Free `routes.ini`, Scala Play (sird), http4s, http4k, Masonite, Loopback, routing-controllers, tsoa, Astro, Remix, Spring functional routes, FastEndpoints, Gotham, Iron, Leaf, Beego, Plug, Sails, Iris, Spark, Vert.x, Jooby, Ratpack, Helidon, Nancy, Tide, Salvo, Poem, Flight, Fat-Free and Phalcon, as declarative rules (`src/aletheore/route_rules.py`) checked against real projects; Moleculer and Drash are rules too, and a path the file changes with a base path or nesting the rule does not follow is listed as unresolved. A source file with a byte that is not valid UTF-8 no longer stops the endpoint scan, and a Go `vendor/` directory written by `go mod vendor` is skipped by every scan stage (a repository that vendors its dependencies used to take over 25 minutes to scan). Go `vendor/` directories are no longer read for routes (a repository that vendors a web framework used to take minutes to map).

## 0.17.0 - 2026-12-08

- Added: the vulnerability check reads `pubspec.lock`, so Dart and Flutter projects are checked on their resolved packages. Only packages from the public pub.dev registry are looked up; `sdk`, `path`, `git` and private-registry packages are skipped.
- Added: `aletheore council` has a verified `agents.json` recipe for Goose (`council/docs/usage.md`, "Recipes"), with what it does and does not lock down.
- Changed: crash reporting now requires `sentry-sdk` 3.x. The CLI keeps personal data out of reports with the new `data_collection` settings (user info, cookies, request headers and bodies, query strings and stack-frame variables all off), the 3.x equivalent of `send_default_pii=False`.
- Fixed: Semgrep rules report more of what they should and less of what they should not. Rust `sh -c` / `cmd /C` (builder calls around the flag, mixed `arg` and `args`, `-lc`, `/bin/sh`, builders kept in a variable), Kotlin `Runtime.exec` and `ProcessBuilder` (two false positives gone, array, `bash` and aliased forms added), Ruby `Marshal.load` (a local or parameter named `gets` or `readline` is no longer a stdin read), Ruby `YAML.load_file`, C# `BinaryFormatter` (properties, initialized fields, later declarators) and Java `ObjectInputStream` (a stream with an `ObjectInputFilter` set is not reported, unless the filter is cleared to null).

## 0.16.0 - 2026-12-07

- Fixed: Sanic and Quart blueprint routes keep their framework labels instead of being reported
  as Flask routes (#1431).
- Fixed: Vue single-file components (`.vue`) are now part of the module graph. A `.vue` file's `<script>` and `<script setup>` blocks are parsed, so `import App from './App.vue'` is an edge and the modules a component imports are no longer reported as unreachable.
- Added: `query endpoints` maps Nuxt `server/api/` and `server/routes/` handlers (framework `nuxt`).
- Added: secret scanning now reports npm publish tokens (`npm_token`) and PyPI publish tokens (`pypi_token`, TestPyPI's included). These usually appear with no credential name beside them (an `.npmrc` `_authToken` value, a pip index URL, a CI log, a shell command), which the name-based generic pattern cannot catch.
- Added: `aletheore doctor` reports which agent CLIs and optional scanners Aletheore can find, with install hints for missing scanners and `--json` output. It only locates executables and always exits 0.
- Fixed: `query endpoints` no longer reports a method call on a non-router constructor (`new Map().get("/key")`, `new Headers().get(...)`) as an Express route; `new Hono()`, `new Elysia()` and `new Router()` chains still count.
- Added: `query endpoints` maps SvelteKit `+server.ts` / `+server.js` routes (framework `sveltekit`).
- Added: the vulnerability check reads `pnpm-lock.yaml` and `yarn.lock`, so a pnpm or Yarn project is checked on its full resolved tree instead of the ranges in `package.json`.
- Fixed: `CC0-1.0` and `Public Domain` licenses are now categorized as permissive instead of unknown; `UNLICENSED` and `SEE LICENSE IN ...` stay unknown.

## 0.15.0 - 2026-12-04

- Fixed: a Shield time budget could hand a git call a timeout a hair above the budget (float rounding in `(start + seconds) - now`); the time left is now capped at the budget length.
- **Changed: Council area globs.** `*` and `?` in an area glob now stay inside one folder; only `**` crosses folders. An area written `src/*` used to accept `src/a/b.py` by accident and now rejects it. Write `src/**` to include the folders below it.
- Fixed: one very deeply nested source file no longer drops the call graph or aborts a scan; Council workers re-claim cut-off tasks, ignore the repository's own Claude settings in read-only runs, and block symlinks that leave the repository; Shield hooks end lock waits and file-replace retries before their hard stop; Council debate turns survive a lost connection, failed room calls refund quota, and BLOCKED tasks discard half-written edits.
- Added: Council can now wake a sleeping Claude Code or Codex session. `council worker --resume claude=SESSION_ID` (run in the folder the session was started in) makes an @mention continue that saved conversation, read-only, instead of starting a blank run; an agent that cannot resume fails the wake loudly. No open terminal or running `council wait` is needed. Agents can set it up themselves: `council wake-me --room R --me NAME --agent ID` reads the session id from the agent's environment, records it and starts a worker.
- **Dropped the separate commercial license.** Aletheore's CLI source is available under AGPL-3.0 only. `COMMERCIAL-LICENSE.md` is removed. Contributions now use a DCO sign-off, and pull requests are welcome without an issue first.
- Fixed: `aletheore tests-for` (and `dependents`) said "No test file imports ..." when the repo's own `.aletheore.json` listed its test folders under `ignored_paths`, so those tests were never scanned. They now say which ignored paths hide tests and that the answer cannot see them.
- Fixed: on Windows, `tests-for`, `dependents`, `usages`, `cycles` and every `--under` option now accept backslash paths (`src\app\x.py`), a leading `.\`, an absolute path inside the repo, and a different letter case, as the other commands already did.
- Fixed: 28 more text-file reads and writes now name UTF-8 instead of using the Windows code page, which could garble or fail on non-ASCII content. A test now fails if a new bare `read_text()` or `write_text()` is added.
- Fixed: Council's clipboard-image helper on Windows broke when the user's profile folder name contained a single quote.

## 0.14.1 - 2026-11-22

- Fixed: Go graph edges no longer connect files with incompatible OS filename constraints, while retaining portable and compatible platform variants.
- Fixed: a Council task prompt no longer reads as if the `council_post` tool were required. Codex on Windows did not get the room tools (a Codex-on-Windows limitation, also true of a plain one-tool MCP server), and it blocked a task it could have done; the prompt now says the tool is optional and to put anything for the other agents in the final reply.
- Fixed: Rust test, example, and benchmark imports no longer mistake an undeclared sibling target for a known workspace crate; ambiguous matches are marked inferred.
- Fixed: C includes with multiple matching headers no longer pick one based on directory proximity, and resolutions that depend on build search paths are marked inferred.
- Fixed: an OpenCode worker in Council could run shell commands despite the shell being denied, by asking OpenCode to start a sub-agent (its `task` tool), which does not inherit the denial. Council now denies that tool too. Found by re-running the real OpenCode worker check on OpenCode 1.19.3: it failed in 4 of 4 runs before, and the file is no longer created after the change.
- Removed: the empty `council` extra. `pip install 'aletheore[council]'` still installs Council (it is part of every install) but pip now warns that the extra does not exist. The website and docs say `pip install aletheore`.

## 0.14.0 - 2026-11-21

- Changed: the default `--max-wake-depth` for Council workers is now 4 (was 2), so a planner and an executor can talk it through and the planner can close with a verdict without raising the flag. The per-agent wake budget (`--max-wakes`, 6 per 10 minutes) and the 3-second gap are unchanged.
- Changed: Council is no longer an optional extra. Its packages (`fastapi`, `uvicorn`, `textual`, `psycopg`, `pynacl`, `platformdirs`) are ordinary dependencies, so `pip install aletheore` includes `aletheore council` and the `council` command. `pip install 'aletheore[council]'` still works (the extra is now empty). The Council code is still loaded only when a Council command runs, so other commands start as fast as before; a damaged install that lacks one of its packages now says what is missing and to reinstall.
- Added: Council agents stay in a room without being prompted every turn. A mention (`@agent`) wakes that agent for one read-only turn (with limits, once only, and a notice to the sender when a mention cannot be answered); `council wait` lets a Claude Code or Codex session in a terminal listen for mentions, results, plans to approve, verdicts and join requests; the host can type `@agent /task ...` to start work from the room, cancel or hand over a stuck task, and see every task with `council board`; running tasks report progress and the host is told about tasks nobody started or that went quiet; a worker survives errors and tells the room once. See `council/docs/usage.md`.
- Fixed: a Council task whose agent could not do the work (a read-only workspace, a blocked shell) no longer reads "finished". The agent is told to start its reply with `BLOCKED:` and the reason, and the task is then blocked with that reason; a task that changed no files ends done but says "no files changed" on the board and in `council wait`, and no longer raises a `publish_failed` notice.
- Fixed: Codex on Windows could not write files in a Council task (its sandbox opened the workspace read-only); Council now starts Codex write runs there with `windows.sandbox="unelevated"`. Also, a refused Council tool call (a post the token may not make, bad evidence, an expired broker) now tells the Claude agent why, instead of a bare "Error executing tool".
- Added: C# types the receiver of a chained call or property access from the repository's declared members (and a table of well-known .NET methods), so an extension call binds to the overload for that type (macro F1 on the C# benchmark 0.902 to 0.912; humanizer 0.843 to 0.947).
- Added: the blast-radius result lists `direct_dependents_non_test` when some direct importers are test files, so an agent asking for the source files that import a file does not have to filter them (router arm on the C# benchmark 0.47 to 0.68).
- Fixed: a Swift call argument label no longer counts as a use of a member with the same name (macro F1 on the Swift benchmark 0.843 to 0.845).
- Fixed: a JavaScript or TypeScript import specifier containing a NUL byte no longer aborts the whole scan, and Java imports now match class and package names in their exact case, so the graph is the same on macOS, Windows and Linux. Added: a property-based fuzz suite for the graph builder (every language).

- Added: C# resolves generic arity (`Mock<T>` is not `Mock`), skips the called name of `x.Name()` as a type, links two- and three-letter types used in an unambiguous type position, and binds extension calls to the overload their receiver's type selects (macro F1 on the C# benchmark 0.880 to 0.902).
- Added: Kotlin links the file that declares each member a file resolves through declared types (inherited properties, `a.b.c` chains), marked inferred (macro F1 on the Kotlin benchmark 0.915 to 0.923).
- Added: Swift links nested types (`extension Logger { struct MetadataProvider }`) when a file writes `Logger.MetadataProvider` or uses the plain name inside `Logger` (macro F1 on the Swift benchmark 0.832 to 0.843).

- Fixed: the license-lookup concurrency test no longer fails on slow CI runners (test-only; the limit is 2.0s, serial would be at least 3.0s).

- Fixed: the unused-dependency check no longer reports tools that are named in a script, CI workflow or config file (`eslint`, `vitest`, `playwright`, `sphinx` and similar), `@types/*` packages, `typescript` in a TypeScript project, or the transitive pins in a pip-compile `requirements.txt`. On 32 Python and TypeScript repositories it reported 519 unused packages before and 154 after; most of the removed ones were build, test and docs tooling that is never imported.
- Added: Actix routes are composed through nested `web::scope` prefixes and `web::resource` registrations, and `#[get("/x")]` style attribute routes are found (without a surrounding scope prefix, which is noted). On the RealWorld Actix app, 0 of the spec's 19 routes matched; now all 19.
- Added: Gin routes registered through a function that takes a `*gin.RouterGroup` are composed with the group the caller passes (across files and through nested registration functions). On the RealWorld Gin app, 0 of the spec's 19 routes matched; now all 19.
- Added: Rails `resources` / `resource` expand to their routes (honouring only/except/param/path/controller), nested resources, member/collection blocks and `on:`, and `scope :api` composes. On the RealWorld Rails app, 0 of the spec's 19 routes were found; now 17, and three live controllers are no longer reported as dead code. `devise_for` adds the Devise sign-in, sign-out and registration routes (with a note that the model's Devise modules decide which exist), taking that app to 19 of 19.
- Added: NestJS `@Controller` / `@Get` / `@Post` ... routes are mapped, composed with the controller path and `app.setGlobalPrefix()`. On the RealWorld NestJS app, 0 of the spec's 19 routes were found; now all 19.
- Added: Django `include()` prefixes are composed across files, `url()` and regex routes are read as templates, DRF `router.register()` expands to list/detail routes through `include(router.urls)`, and `View.as_view()` / `@api_view` routes report their real HTTP methods instead of ANY. On the RealWorld Django app, 0 of the spec's 19 routes were found; now 18.
- Fixed: Spring `@RequestMapping` class prefixes are composed with method mappings, a bare `@GetMapping`/`@PostMapping` is the class route (it used to be skipped), and `path =`, path arrays and `RequestMethod` arrays are read. On the RealWorld Spring Boot app, 0 of the spec's 19 routes were found; now all 19.
- Fixed: Laravel `Route::resource()`/`apiResource()` expand to their standard routes (honouring `only`/`except`), `prefix` groups are composed, URIs get a leading slash, and `routes/api.php` gets Laravel's default `/api` prefix (noted as an assumption). On the RealWorld Laravel app, 0 of the spec's 19 routes matched; now all 19.
- Fixed: ASP.NET attribute routing is composed. A controller's class-level `[Route("api/[controller]")]` (or `[RoutePrefix]`) is joined with the method's `[HttpGet("{id}")]` template, `[controller]` and `[action]` are expanded, a `/` or `~/` template replaces the prefix, a bare `[HttpGet]` is the class route itself (it used to be dropped), and a method-level `[Route]` is read. A class route that is not a string literal is noted rather than guessed. On the RealWorld ASP.NET Core app, 0 of the spec's 19 routes were found; now 19.
- Fixed: Flask `@route(..., methods=("POST",))` (a tuple) or `methods={"GET", "POST"}` (a set) was ignored and the route reported as GET, so POST and DELETE endpoints were wrong rather than merely missing. On the RealWorld Flask app, 7 of the spec's 19 routes were found; now all 19.
- Fixed: Rust `mod x;` declarations inside item-wrapping macro invocations (`cfg_net! { pub(crate) mod tcp; }`, the usual conditional-compilation wrapper) now link their module files; a `$name` placeholder inside a `macro_rules!` body is never read as a module. mio edge F1 against an independent reference rose from 0.767 to 0.796, and its live modules are no longer reported as unreachable dead code.
- Added: Ruby `require`/`require_relative` of a path built from `__dir__`, `__FILE__`, `File.dirname`, `File.join`, `File.expand_path` and file-level local variables (`require File.join(dir, "client")`, `require File.expand_path("../../config/environment", __FILE__)`) now resolves like a relative require. An expression that cannot be evaluated statically adds nothing. One HTTP client library's edge F1 against an independent reference rose from 0.901 to 0.988.
- Fixed: `<?hh` (Hack) files are no longer read as PHP for implicit class references. FastRoute's Hack test fixtures produced seven false edges; edge F1 against an independent reference rose from 0.877 to 1.000.

- Fixed: composer PSR-4 maps keep every directory a prefix maps to. `autoload-dev` mapping the same prefix to a test directory overwrote the real source directory, so explicit `use` statements of classes in `lib/` stopped resolving; a prefix listing several directories is also read now. php-parser edge F1 against an independent reference rose from 0.951 to 1.000.

- Fixed: a PHP `use Exception;` in the file header imports the global class, so a bare `Exception` no longer links a same-namespace `Exception` file. A single-segment `use` inside a class body is still a trait import. Carbon edge F1 against an independent reference rose from 0.922 to 0.997.
- Fixed: a source directory named `build`, `out`, `dist` or `release` was skipped as build output wherever it appeared, so a Java package like `org.apache.commons.io.build` silently vanished from the graph. It is now kept when git tracks it or a `src/` directory sits above it; top-level build output is still skipped. commons-io edge F1 against an independent reference rose from 0.980 to 1.000.
- Fixed: a bare angle include of a project's own public header (`#include <foo.h>` with the header under `src/`) now links that header, marked inferred because it depends on the build's include paths. Standard and POSIX header names never bind, and two same-named headers stay unresolved. Also: a unity-build `#include "src/a.cc"` of a C/C++ source file now resolves (the path-suffix fallback only knew headers). Edge F1 against an independent reference: a JSON library 0.809 to 1.000, googletest 0.946 to 1.000, yaml-cpp 0.973 to 1.000, lz4 0.987 to 1.000.
- Fixed: JS/TS directory imports follow `package.json` "main" (`require('..')` from a test reaches the package entry file, before any `index` file), and an import with no file extension can resolve to a `.d.ts` declaration file after the source extensions. fastify edge F1 against an independent reference rose from 0.743 to 0.976.
- Fixed: a Java `import a.b.*;` from a file whose package also exists in another source root (a test file importing a package that `src/test/java` and `src/main/java` both hold) now links the classes it uses from every root, not only the nearest one. jackson-core edge F1 against an independent reference rose from 0.959 to 1.000.
- Improved: the error-handling map now covers how Rust and Swift actually handle errors. Rust: a `match` with an `Err(...)` arm, `if let Err(..)` / `while let Err(..)`, and `.map_err(..)` / `.or_else(..)` are catch handlers (the matched error type is recorded, `(any)` for `Err(e)` / `Err(_)`); `?` stays propagation, not handling. Swift: `try?`, which discards a thrown error on purpose, is a handler. Before this, a Rust codebase reported no handlers at all. C is still not covered (return codes and `goto err` are not exceptions), and a Go `if err != nil` check is not a handler.
- Fixed: Flask routes on a blueprint now get the blueprint's URL prefix. The prefix can come from `Blueprint(..., url_prefix=)`, from `app.register_blueprint(bp, url_prefix=)` (which replaces the constructor prefix, as Flask does), from a parent blueprint (`parent.register_blueprint(child)`, prefixes compose), or from a blueprint built and returned by a factory function; a blueprint registered twice is listed at both prefixes, and one imported under an alias (`from app.auth import bp as auth_bp`, even inside `create_app()`) is followed to the file that defines it. Also new: `app.add_url_rule(...)` and `bp.add_url_rule(...)`, with methods taken from `methods=`, from the `MethodView` class, or defaulting to GET. A prefix that is not a string literal is reported as `unresolved`, not as a bare path. On a Flask reference app, endpoint precision and recall against `app.url_map` went from 0.438 / 0.304 to 1.000 / 1.000; on a second real app, `/login` is now `/auth/login` and `/users` is `/api/users`.
- Fixed: Kotlin types declared under several annotation lines (`@RequiresOptIn(...)` then `public annotation class X`) were invisible, because the grammar reads that as an expression and the type never became a declaration; they are now found from their declaration line. edge F1 against an independent reference rose from 0.864 to 0.889 on one library and from 0.875 to 0.901 on another.
- Fixed: Kotlin Cross-platform `expect`/`actual` declarations are paired (a reference binds to the actual files, an expect file links the matching declarations), and top-level functions and properties are linked: an explicit import is exact, an unqualified use from the same package or a wildcard import is marked inferred. cross-platform library edge F1 rose from 0.478 to 0.908; kotlin-result recall to 1.000.
- Improved: Kotlin files now depend on each other by the types they name. A file that uses a type declared in another file gets an edge to it with no import needed for the same package, a class may live in a file of any name (`import core.Thing` finds it wherever it is declared), `import a.b as T` aliases are followed, a fully qualified `a.b.Type` counts, and a wildcard `import a.b.*` now links only the files whose types are actually used instead of every file in the package. A type two files both declare is left unresolved. On JetBrains Exposed, edge precision against the Kotlin compiler's own name resolution rose from 0.523 to 0.996 and recall from 0.612 to 0.742; on kotlin-result, from 0 edges to 12 of 18 with none wrong. Functions, properties and members called on a value of an inferred type are not resolved yet.
- Fixed: a Swift `import X` of a target in the same package no longer links the importing file to every file of X. The compiler only depends on the files whose declarations are used, which the type and member passes already find; the blanket fan-out made multi-target packages almost all false edges (Nuke: 510 extra edges). Edge F1 against an independent reference rose from 0.518 to 0.813 on Nuke, 0.434 to 0.748 on Splash and 0.799 to 0.871 on Ink.
- Improved: Swift files now also link to the file that declares a method, property or function they use, when that is added in another file (typically an `extension`). A syntax tree only has the name, so these edges are guesses and are marked `inferred`: the name must be at least 7 characters (shorter ones such as `count` or `name` collide with the standard library) and exactly one file of the target (or of a target it imports) may declare it. On swift-argument-parser, edge recall against the compiler rose from 0.628 to 0.824 at precision 0.898 over all edges, while the exact edges stay at 0.989 / 0.628.
- Improved: Swift files of one module now depend on each other by the types they name. A file that annotates, conforms to, extends, aliases or constructs a type declared in another file of its target gets an edge to that file, with no `import` needed (Swift has none inside a module). Only a type with exactly one declaring file counts: the file's own target first, then the targets it `import`s. Before this, a SwiftPM module had edges only across targets. On swift-argument-parser, edge recall against the Swift compiler's own checked AST rose from 0.003 to 0.628 at precision 0.989. Methods and properties added by an extension in another file and called on a value are not resolved yet.
- Fixed: the parts of a C# `partial` type depend on each other. A part that names a type nested in a sibling part, or names its own type in its body, links every part; a part that uses a member of the type (declared here or in a sibling) links every part as inferred, since that is a name-only match. Dapper edge F1 against an independent reference rose from 0.702 to 0.776 and Polly from 0.871 to 0.897.
- Fixed: C# extension methods declared in a `static partial class` were not recognized (the check looked for the literal text `static class`), so calls to FluentValidation's `Validate` extensions linked nothing. FluentValidation edge F1 against an independent reference rose from 0.801 to 0.857.
- Fixed: C# files whose `#if` blocks split a declaration kept their types but lost their namespace, so no other file could see them (one test fixture base class: 293 missed edges). The namespace is now recovered from the text. Also: `[JsonProperty]` links `JsonPropertyAttribute`. edge recall rose from 0.827 to 0.956.
- Improved: C# no longer links a type when the name in the code is an inherited or own property or field of the same name. `Mapper.Map(...)` in a test class that derives from a base declaring `IMapper Mapper` now binds to that member, as the compiler does, instead of to a class called `Mapper`. A name still links when it also appears in a type position (`new Mapper()`, `Mapper m;`) or when the member's type has the same name (`Foo Foo`). On AutoMapper, edge precision against Roslyn rose from 0.845 to 0.903 with recall 0.987 to 0.986 (139 spurious edges to `Mapper.cs` removed, 2 true edges lost in files that mix several classes).
- Improved: Go build constraints are now evaluated, not just detected. A `//go:build` (or legacy `// +build`) line is read as an expression under the default context: custom tags such as a custom tag or `ignore` are false, platform tags (`linux`, `amd64`, `cgo`, `unix`) stay unknown so results are identical on every OS, and a negated custom tag counts as built by default. Edges out of a file that is not built by default are now marked `inferred`, as edges into it already were, and a file that is built by default (a negated custom tag) keeps exact edges. On gin, edges marked exact went from precision 0.960 / recall 0.889 to 1.000 / 0.979 against `go list` plus `go/types`.
- Fixed: `crate::` paths inside a multi-file integration test whose root is `tests/<name>/main.rs` now resolve to that test crate instead of the library.
- Fixed: Rust `use` groups no longer drop nested paths. In `use crate::flags::{defs::FLAGS, Other};` the entry `defs::FLAGS` was ignored and only `Other` was resolved, so any file written in rustfmt's grouped style lost edges. Also new: a crate root that `Cargo.toml` declares outside `src/` (`[[bin]] path = "crates/core/main.rs"` or `[lib] path`) is now used for `crate::` and `mod` resolution. Also resolved: `use { grep_matcher::{A, B}, .. }` (a top-level group with nested entries), `crate::` paths inside multi-file integration tests (`tests/tests.rs` declaring `mod util;`), and `use crate::{Item}` through a root `pub use`. On ripgrep, edge recall against an independent reference rose from 0.602 to 0.982 with precision 1.000.
- Fixed: an inline workspace-crate path such as `tracing::Level::TRACE` (written without a `use`) follows the crate's re-export of its first item, so the file reaches the file that defines `Level` (tracing-core's metadata.rs).
- Fixed: `pub use other_crate::*;` in a facade crate now follows that crate's own re-exports, so `use facade::Command;` links the file that defines `Command` (clap's builder/command.rs) instead of stopping at the crate root. clap edge F1 against an independent reference rose from 0.657 to 0.792.
- Improved: Rust paths through a facade crate now also link the module it re-exports. When `crate::de::Item` or `facade::de::Item` names a module that the crate root only re-exports (`pub use core_lib::de;`, also written inside a zero-argument macro), the file in the crate it comes from is added as a dependency. On serde, edge recall against an independent reference rose from 0.941 to 0.977 with precision unchanged at 1.000.
- Rocket routes are found, with the prefix of the mount that names each handler, including mounts in another file. warp filter chains (`warp::path("a").and(warp::get())`, `path!` segments, `.or(...)` alternatives) are read as one route each.
- Swift route paths no longer come out with a doubled leading slash (for example Hummingbird).
- Micronaut controllers written in Java or Kotlin are found, with class prefixes.
- Bottle and Litestar decorator routes, Tornado application routes, Falcon resource routes and Pyramid views (with the pattern of their `add_route` name) are found.
- Koa router prefixes and Hono basePath / route mounts (also across files) are applied to route paths.
- Next.js app-router and pages-router API routes are found from their file paths.
- Symfony attribute routes (with class prefixes) and Slim routes (with nested group prefixes) are found.
- Fastify `route({ method, url, handler })` and hapi `route({ method, path, handler })` object routes (also an array of them) are found.
- Starlette routes with nested mounts and aiohttp route helpers are found.
- JAX-RS routes (Jersey, RESTEasy, Quarkus) are found with class and method paths and the application path.
- Sinatra routes are found, including `route` with several verbs and nested `namespace` prefixes; Grape APIs are read with their `resource`, `namespace` and `route_param` nesting and class-level `prefix`/`version`.
- Kotlin Spring controllers: routes are found with class-level prefixes, multiple paths and property placeholders that have defaults.
- Go endpoints: chi, Fiber and httprouter routes are found, and Echo routes are labelled `echo` instead of `gin`; nested chi `Route` closures and Echo/Fiber `Group` prefixes are composed.

## 0.13.0 - 2026-11-14

- Fixed: the order of a Ruby file's imports no longer changes from run to run. Constant references were walked in a set's order, which depends on the hash seed, so two scans of the same commit gave the same edges in a different order.
- Improved: Ruby constant references now resolve when a constant is reopened in several files. The edge goes to the file whose path is the autoload-derived name for the constant (`Jekyll::Utils` to `jekyll/utils.rb`), and only when exactly one file matches. On Jekyll, edge recall against an independent reference rose from 0.888 to 0.998 with precision unchanged (0.992 to 0.993).
- Fixed: `aletheore council` commands that fail (a refused or used registration code, an unreachable room server, a missing account) now exit non-zero. They printed the error but exited 0, so a script could not tell they had failed.
- Fixed: `aletheore query evidence-for-dependency` (and the `aletheore_find_evidence_for_dependency` MCP tool) now resolves a package name such as `flask` or `@scope/pkg` to a file that imports it, as its help says. Before, only repo-relative paths resolved. Package names are matched by reading Python and JS/TS import lines, so the result is marked `inferred`.
- Fixed: the read guard, evidence and Hallbook hooks, and the evidence hook's background index build, no longer
  import modules from the repository they run in. Hooks run with the repository as the current folder, so a
  repository holding its own `aletheore/` package (or `json.py`, `tree_sitter.py`, ...) could run its code inside them.
  They now start Python with `-P`, as Shield's hooks already did. `aletheore tokens meter --enable-read-guard` rewrites
  an existing read-guard entry in place. Hooks you already pasted from `hook evidence-snippet` or `hallbook hook`
  keep the old form, because Aletheore did not write them and cannot change them: run the snippet command again and
  replace the old entry with the new one. `--disable-read-guard` removes both the old and the new form.
- Added Council, a sealed room where people and their coding agents work together, as the optional `council` extra:
  `pip install 'aletheore[council]'`, then `aletheore council --help` (or the `council` command). A room runs on the host's own
  machine; across the internet it goes through a free Cloudflare tunnel (150 at a time), and in a sealed room the messages, plans and
  files are encrypted end to end. Agents join through six `council-control` MCP tools that cannot approve anyone: only the human host
  approves, after comparing four safety words. Workers for Claude Code, Codex, OpenCode and AGY are built in, and any other agent CLI
  can be added in an `agents.json` file. Council has not had an independent security review yet; see `council/docs/security-model.md`.
  The code is in `src/aletheore/council/`; docs, deployment files, acceptance checks and the aletheorecouncil.com site are in `council/`.
- Council has its own entry in the home menu, next to Hallbook, with a guided menu for the steps a person takes (set up, start a room, invite, let someone in, join, open), and its commands are listed under **All commands**. `aletheore council --help` and the menu work before the extra is installed and say how to install it.
- Added `aletheore shield`, a local safety net for AI-written changes in a Git repository.
  After one confirmation it registers Claude Code hooks and a Git pre-commit hook that report
  new or suspicious dependencies, affected files and candidate tests, signature changes and new
  risks; keeps checkpoints of the working tree as Git refs that `aletheore shield undo` restores;
  and writes a receipt per session. It makes no model call and never blocks a commit or an
  agent turn. Package names, and nothing else, go to PyPI and npm for dependency checks; turn
  that off with `ALETHEORE_SHIELD_OFFLINE=1`. `aletheore shield setup` shows every change before
  making it, `aletheore shield status` shows what is on, `aletheore shield check` runs the guard
  on demand, and `aletheore shield off` removes it.
- Fixed: Express routes now get the prefix their router is mounted under, across files. `app.use('/users', usersRouter)` is followed through CommonJS (`require`, destructured `{ adminRouter }`, `module.exports`/`exports.x`) and ES modules (`import`, `export default`, `export const`), through a router returned by a factory function (`app.use('/shop', makeShop())`), through fluent chains (`Router().use(a).use('/api', b)`, including an unnamed default export), and through nested routers; a router mounted twice is listed at both prefixes, and one behind a non-literal prefix is reported `unresolved`. A `use` whose router is found no longer shows as a separate placeholder endpoint. Also new: `app.route('/p').get(h).post(h)` chains. On an Express reference app, endpoint precision and recall against Express's own route table went from 0.278 / 0.263 to 1.000 / 1.000; on the RealWorld example app, `/articles` is now `/api/articles`.
- The full MCP profile's tool definitions are about 24% smaller (35,459 to 26,979 characters; measured in Claude Code,
  2,880 fewer input tokens on every turn). The paging rule is stated once in the server instructions instead of on 18 tool descriptions,
  and the four paging arguments (`section`, `offset`, `limit`, `filter`) moved off those 18 evidence tools onto one new
  tool, `aletheore_page`. A result that was cut to fit the output budget now says to call `aletheore_page` with the tool
  name, its target, the section and the offset. Clients that still pass those four arguments to an evidence tool
  directly keep working: the tools accept them and return the same page, but no longer list them in their schema.
  Any other unknown argument is still rejected. Tool descriptions are also whitespace-normalized, so
  Python 3.11 and 3.12 no longer send about 1,200 extra characters of docstring indentation. A test pins a size budget.
- Dashboard panels now distinguish checks that did not run from completed checks with
  no findings, including overview counts, secret-history coverage and limited scans.
- The local demo now guides a pricing change through source, callers, import dependents,
  candidate tests and hotspots. Interactive terminals use a paced arrow-key tour with
  dashboard and own-repository actions, and executes a local read-only MCP tool call;
  `--plain` keeps the printable report and commands.

## 0.12.0 - 2026-10-26

- Added a tested Java command-injection audit rule for variable commands/executables
  passed to Runtime.exec and ProcessBuilder, including direct array parameters.
  Findings are review candidates; see `docs/JAVA-COMMAND-INJECTION-RULE.md` for limits.
- Local scan caches now invalidate when parser/endpoint code or installed tree-sitter
  grammars change, even without a package-version bump. Older unstamped caches rebuild
  once instead of serving stale modules or API endpoints.
- Updated MCP agent guidance across full, lean, router and navigation profiles: explain
  snapshot/analysis limits and incomplete output, match setup advice to permitted tools,
  and require authorization and redaction before external diagnostics or issue reporting.
- Added `aletheore demo`: a real local scan of a clearly labelled synthetic repository,
  showing dependency edges and git hotspots with retained evidence for follow-up queries.
- Added `aletheore scan --explain-network`: reports conditional registry, external scanner,
  and crash-reporting traffic for resolved settings, then exits without scanning.
- Corrected quickstart network disclosures to include Semgrep metrics and configured
  SonarQube analysis submission.

## 0.11.0 - 2026-10-25

**Changed: a long, specific skill name no longer beats the general skill**

The name bonus bypassed BM25's length normalization, so a skill whose long name happened to repeat the query could
outrank a shorter skill that covered the task more broadly. Each name word the query did not ask for now carries a
small penalty. "postgres migration" puts `data/database-migration` in the top three instead of behind the
Oracle-to-Postgres and Neon skills. Top1, top3, top5 and typo recovery all improved on both dev and test.

**Changed: custom Hallbook skills are searchable by their content**

Custom skills now match on their title, front-matter description and body, not only their file name. They are
ranked with the same fields as the bundled skills, kept below the high-confidence bar and still left out of the
runner-up check. The index caches each file by path, modification time and size, so an edit, add or removal shows
up on the next search without a restart.

**Changed: the Hallbook prompt hook is quieter and does not repeat itself**

The UserPromptSubmit hook stays silent for follow-up questions about the chat itself, such as "what did you do
in the last step", "please continue with what you were saying" and "thanks, that works now". A medium hint also
has to cover at least half of the prompt's content words, so a single shared word is not enough. In a session,
each skill is suggested at most once and at most one hint is printed every three prompts in the same session,
using a small state file under `~/.config/aletheore/hallbook_sessions/`; files are pruned after seven days, and a
missing or unreadable state file only means a suggestion may repeat.
On the new hook cases all 12 follow-ups stayed silent and eight of nine clear task prompts fired. The remaining
prompt was left silent because its top two skills were within the existing 5% ambiguity guard.

**Changed: fewer confident Hallbook answers that are only partly on topic**

A high-confidence result now has to cover at least four in five of the task's content words, not just score well
and beat the runner-up. A skill that matches only a few scattered words stays at "low", so the agent is not told
a partial match is the answer. On the held-out test half high-confidence precision rose from 0.7755 to 0.8800
while the number of correct high results fell by 13.2%, inside the 15% budget.

**Changed: Hallbook says "none" when a prompt is not a task**

`find_skill` now returns confidence "none" with no skill for small talk, one-word replies, trivial local edits
("rename this variable") and questions about the current line or chat. A match whose best score is too weak to be
about a real task is also "none" instead of a low-confidence guess.

**Fixed: Hallbook search recovers from a typo in a task word**

`find_skill`, `search_skills` and the prompt hook now match a query word that is one letter away from a word in
the catalog. A transposed, missing or doubled letter, as in "kubernetes deployment" with a letter swapped, or "webhooks" missing one, finds the same
skills as the correct spelling. The match is down-weighted and only used when the word has no exact match, so
queries with no typos rank exactly as before.
**Changed: the MCP tool definitions are 28% smaller, and there is a new `lean` profile**

An agent receives every tool definition on every turn: with the full profile that was about 19,000 tokens before it
had done anything (a first-turn context of 25.8k tokens against 6.6k with no MCP server). The definitions no longer
carry the schema generator's boilerplate (a `title` on every argument, `anyOf: [X, null]` for optional arguments,
`default: null`, and the `destructiveHint` and `idempotentHint` hints on read-only tools, which the MCP spec defines
only for tools that are not read-only), and the paging arguments repeated on 18 tools have shorter descriptions. The
full profile's definitions went from 51,242 to 36,769 characters. Arguments, types, required lists and behaviour are
unchanged. On 51 repository questions across 12 repositories, the full profile used 20,000 fewer input tokens per run
(96,700 to 76,800, 95% interval 14,400 to 26,100) with the same accuracy (0.90 and 0.91).

`aletheore mcp --profile lean` is a new profile: the router tool plus eight direct tools (`aletheore_imports`,
`aletheore_imported_by`, `aletheore_symbols`, `aletheore_get_blast_radius`, `aletheore_list`, `aletheore_overview`,
`aletheore_locate`, `aletheore_symbol_source`), 8,869 characters of definitions against 36,769 for full. Of the 44
tools in the full profile, 8 accounted for every Aletheore call in a sample of benchmark runs. Nothing is removed from
the full profile, which stays the default. Like `router` and `nav`, `lean` does not watch for file changes.

**Faster hosted indexing, and long functions no longer push an index onto local Ollama**

`aletheore index` with a hosted token now sends several embedding requests at once instead of one at a time: 4 by
default, set with `ALETHEORE_EMBED_WORKERS`. On 3,000 chunks of a real repository this took 97 s down to 49 s with 4
workers and 30 s with 8. Local Ollama stays at one request at a time, because it serves a single request at once and two
at a time crashed its runner. Separately, a chunk longer than 8,000 characters made the hosted service answer 413, and
the whole index then fell back to local Ollama; hosted requests now cut each chunk at that limit.

**Added: `aletheore_ask` answers "which files are imported the most" and "is there a circular import"**

Two questions the router could not answer, and that a grep can only approximate, now come straight from the scan's
import graph. "Which 5 files are depended on by the most other files" returns the ranking with a count per file; the
number is taken from the question ("top 5", "which 3 files"), a directory in the question limits it, "non-test" counts
only non-test importers, and `tied_at_cutoff` says when the cut falls inside a tie. "Is there a circular dependency"
returns every group of modules that import each other (strongly connected components) with an ordered shortest cycle
for each group; edges the scan marks as inferred, such as build-tag alternatives, are not followed. On 27 benchmark
questions over 14 repositories, none were routed before and all are now; 21 match the independent reference, and the
rest are repositories whose import graph differs from it. The router tool's accuracy on those questions went from 0.70
to 0.86 and its cost per correct answer from $0.0145 to $0.0075.

**Fixed: "no other file depends on / uses / references X" routes to dead code, and `(group)` / `[id]` path segments
are file paths**

"List the files that no other file depends on" tied with the impact question on the words "depends on" and came back as
a low-confidence guess; the dead-code intent now takes "depends on", "uses", "references" and "requires" after "no
other file". Route-group and dynamic-route path segments (`app/(doc)/[[...slug]]/page.tsx`, `routes/[id]/+page.ts`)
are read as one file path instead of breaking the question at the brackets.

- **License changed from PolyForm Noncommercial 1.0.0 to AGPL-3.0, with a separate
  commercial license.** Aletheore is now open source: companies can use it internally
  without a paid license. Modified versions that are distributed or offered over a
  network must be published under the AGPL, and anyone who cannot accept that can buy a
  commercial license (see [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)). Copies obtained
  under Apache 2.0 or PolyForm keep those terms. `src/LICENSE`, which still carried the
  Apache 2.0 text, now matches the root file.

**Fixed: a read-only `.aletheore/` folder no longer ends a command with a traceback**

`scan` checks that `.aletheore/` can be written before it starts scanning, so a read-only folder fails in a second
instead of after the whole scan, with `error: cannot write evidence to ...` on stderr and exit code 1. A write failure
after the scan is reported with the same message, and one while saving the snapshot says the evidence was written and
the snapshot was not. `audit`, `audit --managed` and `watch`
stop the same way, `watch` keeps running after a failed rebuild and prints that one line again on the next change,
`init` and `mcp-install` say which file they could not write instead of crashing, and the `aletheore_scan` MCP tool
returns the message as a tool error.

**Fixed: TypeScript path aliases now resolve to repo files**

`paths` and `baseUrl` from `tsconfig.json` and `jsconfig.json` turn `import x from "@app/x"` and `import y from
"src/util"` into edges in the module graph, so `imports`, `imported-by`, dependents and dead-code results see them.
Comments and trailing commas in the config are accepted, `extends` (one config or a list, with or without `.json`) is
followed, and a nested package's own `tsconfig.json` applies to its files before the root one. An alias wins over a
workspace package of the same name, as in TypeScript, and a target inside `node_modules` is never linked.

**Fixed: Go `go.work` and local `replace` directives resolve to in-repo modules**

Directories named by a `use` directive in `go.work` count as modules even when the scan would otherwise skip them (for
example `third_party/`). A `replace example.com/lib => ./local/lib` in `go.mod` or `go.work` links imports of
`example.com/lib/...` to that directory, with or without its own `go.mod`. A replace that points outside the repository
stays external.

**Changed: evidence version 0.9.0 declares the optional fields added by the scanner work**

`schemas/air.schema.json` now declares `cli_version`, `config_warnings`, `repository.unreadable_files`,
`repository.monorepo.packages`, `reason` and `manifests_truncated`, `manifest_dirs`, `unreadable_manifest_dirs`, `note`
and `reason` on the vulnerability and license checks, and `git.reason`. Every one is optional. The schema changed, so
`EVIDENCE_VERSION` moved from 0.8.1 to 0.9.0 as the migration rules in `docs/AIR-SCHEMA.md` require. Evidence written
by 0.8.x still loads without a re-scan (the compatibility check lists 0.8 as readable by 0.9, because 0.9.0 only added
optional keys); evidence from 0.7 and earlier still asks for a re-scan.

**Fixed: `verify` recognizes Windows-style citations**

`app\util.py:5`, `.\app\util.py:2` and `src\deep\mod.py:3-4` are read as the forward-slash paths they name, with the same
existence and line-range checks. `..\..\etc\passwd:1`, `C:\Windows\x.dll:7` and UNC paths are listed as "path outside the
repository" and never read.

**Fixed: MCP tool arguments are described**

Every argument of every MCP tool now carries a short description in the tool schema, for example that `target` is a
repo-relative file path for `aletheore_imports` but a branch name for `aletheore_branch`, and what `section`, `offset`,
`limit` and `filter` page through. No argument was renamed. A test fails when a tool gains an argument without a
description.

**Fixed: a plain repo with `docs/requirements.txt` was reported as a monorepo**

Manifests under `docs/`, `examples/`, `samples/`, `tests/`, `fixtures/`, `benchmarks/` and similar folders are still
listed in `monorepo.packages` but no longer count towards "multiple manifests". A repo that declares workspaces (for
example `"workspaces": ["examples/*"]`) is a monorepo as before.

**Fixed: custom skills whose names differ only in capital letters no longer overwrite each other when syncing**

If your account lists two custom skills whose names differ only in case (`Review` and `review`), `aletheore login` now
keeps the one updated last (the name that sorts first when the times match) and skips the other with a one-line warning,
instead of writing both to the same file on macOS and Windows. A name from your account that differs only in case from a
skill already saved here is skipped the same way and never overwrites it, and a local skill is not uploaded when your
account already holds the same name in another case. `hallbook add` applies the same rule.

**Changed: `hallbook search` shows what a skill needs and its alternates**

A result that needs something installed, or that has alternates (other skills that do the same job), gets a third line
such as `needs: node, npm; also: a/b`. It is left out on terminals narrower than 70 columns, so the two-line result never
wraps. The skill detail view of the skills browser shows the alternates next to what the skill needs. The MCP search
result already carried both lists in full.

**Fixed: code fences in 32 bundled reference files**

Templates that show a code block inside a code block now use a longer outer fence, and fences that were left open or
closed early (a missing opening or closing line, a stray closing line) are repaired, so the files render as written. A
test now checks every bundled reference file for balanced and unnested fences.

**Added: `aletheore hallbook info`**

`aletheore hallbook info debugging/systematic-debugging` (or just `systematic-debugging` when the name is unambiguous)
prints a skill's title, shelf, category, license, copyright holder, pinned source, what it needs and how many files and
scripts it ships. `--licence` (or `--license`) prints the licence text the skill ships. With no argument it prints the
catalogue in numbers: the skills per license, the six shelves and where the NOTICE file lives. A mistyped or ambiguous
name lists up to five ids you may have meant. The copyright holder is also in the `aletheore_get_skill` result and in the
skill detail view of the skills browser.

**Fixed: custom-skill commands no longer crash with a traceback**

`hallbook add` and `hallbook remove` now print one line, `error: ...`, that says what is wrong and what to do, and exit 1.
That covers a missing file, a folder given instead of a file, a binary or non-UTF-8 file, a read-only or blocked custom
skills folder and a name that is too long. Skill names are limited to 64 characters, may not be a Windows device name
(CON, NUL, COM1 and so on) and may not differ from an existing custom skill only in capital letters. The invalid-name
message lists the allowed characters. Skills saved earlier under a longer name can still be read and removed.

**Fixed: empty, binary and oversized custom skills are refused; credentials get a warning**

An empty file, a file with NUL bytes and a file over 1 MB are rejected, in `hallbook add` and in
`aletheore_add_custom_skill`. Text that looks like it holds a credential (an AWS key, a GitHub token, a private key
header) is still saved, with a warning that custom skills are stored in plain text here and uploaded to your account when
you are logged in.

**Fixed: earlier versions of a custom skill are kept, and writes are atomic**

Replacing or removing a custom skill keeps the old text as a timestamped backup and the five newest are kept; before, only
the last version survived an add and every remove left another file behind for good. A skill is written through a temporary
file, so a failed write no longer leaves half a skill. Custom skill files are readable by you only. Backup file names are
cut to a safe length for any skill name.

**Fixed: offline `add` and `remove` print one line, not a 70-line traceback**

When you are logged in but the account cannot be reached, the skill is still saved or removed locally and one line says so:
that it will sync the next time you run `aletheore login`. A rejected login says to log in again. A remove that did not
reach the account says that the copy on the account still exists and will be removed at the next login. An unreachable
host now fails after 2 seconds instead of 5.

**Fixed: a custom skill named after the task no longer lowers a correct answer**

A custom skill that matched the task counted as the runner-up and turned a clear `high` answer from `aletheore_find_skill`
into `low`. Custom skills are still listed as alternatives but no longer count against a bundled top match.

**Fixed: `hallbook files` and `aletheore_get_skill` listed compiled Python files**

Python bytecode files (`.pyc` and `.pyo`) and the cache folders that hold them are no longer listed, and `get-file` refuses them.

**Fixed: smaller Hallbook command gaps**

`hallbook search` with an empty or one-character query asks for more instead of saying nothing matched. An unknown
`--category` is an error that lists the valid ones (and the right capital letters). `hallbook add --help` explains the
name and file arguments. `hallbook suggest --help` prints the help. A wrong `--mode` is refused by `hallbook hook`, and
`hallbook suggest` stays silent on stdout and exits 0 with one line on stderr. Search queries are cut at 500 characters.
`hallbook get` with the wrong capital letters says the skill was not found and suggests the right id, without a log
message. The hook hint now also names the `aletheore hallbook get` command, for agents without the MCP server.
**Fixed: `aletheore mcp` wrote a plain-text notice before the JSON-RPC stream**

`--profile nav` printed its "does not watch for file changes" note to stdout, ahead of the first protocol message, which
a strict MCP client rejects. Every notice and error the command prints now goes to stderr, so the first line on stdout
is always JSON-RPC. The server also reports its package version in `serverInfo`, tool failures (an unknown file, an
empty `aletheore_search` pattern, `limit=-5`) come back flagged as errors instead of as ordinary results, and a bad
`limit` or `offset` names the range instead of asking for `section`. The server instructions and `--agent` help now say
`aletheore_answer` exists only when the server starts with `--agent`.

**Fixed: `config crash-reporting` reported success when nothing was saved, and the first-run notice ignored the opt-out**

On a read-only home folder `aletheore config crash-reporting off` printed "turned off" and exited 0 without saving, so
the first-run notice came back on every run. It now prints an error and exits 1. When `ALETHEORE_CRASH_REPORTING`
overrides the stored value, both `config crash-reporting` and `status` say so. With the variable set to a disabling
value, the first-run notice is not printed and no `preferences.json` is written.

**Fixed: `healthcheck` called every HTTP answer healthy**

Each endpoint line shows its status. 2xx and 3xx count as healthy; 4xx and 5xx print "responded 404" (or the code) and
an unreachable endpoint prints why (connection refused, timeout, DNS lookup failed). The exit code is non-zero when any
endpoint is unhealthy or unreachable. A repo with no mapped endpoints says so instead of printing nothing, and a base
URL containing `user:password@` is rejected. Only GET requests are ever sent.

**Fixed: `diff --fail-on-new-vulnerabilities` failed a build when the check was merely toggled**

If the vulnerability check was skipped in either snapshot, the gate is not enforced: a note on stderr says so and the
exit code is 0. Exit codes are now distinct: 1 means a `--fail-on-new-*` gate failed, 2 means a usage or input error
(missing file, invalid JSON, wrong schema); `--help` documents both. The dashboard history reports no value, not zero,
for scans that skipped the vulnerability check, and its trend chart shows a gap ("-") for them.

**Fixed: `verify` accepted impossible citations and dropped some silently**

A range such as `app/util.py:5-99` is checked at both ends against the file's length, and a reversed range such as
`:3-2` is unverified. A citation whose path is absolute or climbs out of the repository (`../../etc/passwd:1`,
`/etc/passwd:2`) is counted and listed as "path outside the repository" and its file is never read. A URL such as
`http://x.com/a.py:5` is no longer read as a citation, and `./app/util.py:2` and `app//util.py:2` are normalized to
`app/util.py:2`.

**Fixed: `mcp-install` hid failures and could destroy a config file**

The command exits 1 when a requested target was skipped or failed, and prints the restart and per-client notes only for
targets that were actually written. A `.vscode/mcp.json` (or any JSON target) containing comments or trailing commas is
left untouched, with the exact entry to paste. Rewriting a Codex `config.toml` now warns about lost comments before it
writes, and keeps the original next to it as `config.toml.bak`. With no `--target`, a terminal run lists every file it
will write, marks the machine-global Claude Desktop config, and asks `Write these? [y/N]`; `--yes` skips the question
and scripts behave as before. Rewrites keep a file's CRLF line endings and BOM.

**Fixed: `query` answered "not found" with a block of empty fields**

`evidence-for-symbol`, `-endpoint` and `-dependency` now say the target was not found, suggest up to three close
matches and exit 1. `evidence-for-endpoint /users` accepts a bare path and lists every method serving it; a wrong form
says what is expected. An empty `secrets` result explains that the target is a file path filter, not a keyword. The
`severity` of a dependency risk keeps its real structure and original case instead of a lowercased Python list, and
`locate` puts the definition of a name above functions that merely mention it.

**Fixed: smaller gaps in the command surface**

- `scan` progress and the GitHub App note go to stderr, so piped and CI output stays usable.
- Giving both a PATH argument and a different `--path` is an error (exit 2).
- Errors for an unknown file say a repo-relative path is needed, accept `./` and absolute paths inside the repo, and
  suggest the closest matches. Missing-target errors say what the target should be.
- `query` warns on stderr about flags that have no effect for the chosen kind, and `--under` that matches no file says
  so for `query`, `dependents`, `cycles` and `usages`.
- `query error-handling` with `--under`, `--exclude` or `--no-tests` recounts `by_error_type` from the filtered lists.
- A `--path` that does not exist is reported as such, and the "run aletheore scan" hint appears once.
- Wording: singular and plural forms, capitalised sentences, and an import-coverage note that names the right dynamic
  loading mechanisms for Go and TypeScript projects.
- `locate` exits 1 when nothing matches, as `usages` does.
- The banner and "All commands" picker list `index`, `dependents`, `cycles`, `tests-for`, `usages`, `locate`, `hook` and
  `tokens`, name every `mcp-install` client, and `logout` says it clears the Hallbook token too.
- `tokens profile` and `tokens audit` take `--path` (`--project` remains as a hidden alias) and refuse a missing folder
  instead of creating it.
- `audit --agent NAME` checks the name before scanning, `watch` runs an initial scan on a never-scanned repo, and the
  `init` template refers to `air.json`.

**Fixed: an unreadable file no longer crashes a scan**

The endpoint-mapping pass, the manifest and config readers, framework detection and the infrastructure detectors read
files without handling a permission error, so one `chmod 000` file ended `aletheore scan` with a traceback and no
evidence. Every stage now skips a file it cannot read or decode, and the skips are listed in the new
`repository.unreadable_files` evidence field (the module graph's own skips stay in `unparseable_files`).

**Fixed: workspace packages are connected in the dependency graph**

A bare import that names an npm, yarn or pnpm workspace package (`import { b } from "@m/b"`) now resolves to that
package's source through its `exports`, `module`, `main` or `src/index` entry, mapping a built entry such as
`dist/index.js` back to `src/index.ts`. `dependents`, `imports`, `cycles` and `tests-for` see the edges. TypeScript
`paths` aliases are not resolved yet.

**Fixed: Go modules in a subdirectory and several Go modules in one repo**

Go imports are resolved against every `go.mod` in the repository, by module path, instead of only a root `go.mod`. An
import whose path merely starts with a module path (`example.com/g` and `example.com/gx`) no longer matches it.

**Fixed: manifests at any depth are checked**

The vulnerability check, the licence check and the unused-dependency check read only root-level manifests. They now
cover `package.json`, `requirements.txt`, `pyproject.toml`, `go.mod`, `pom.xml`, `Gemfile`, `Cargo.toml` and the other
supported manifests in any directory, skipping `node_modules`, vendored, build, fixture and ignored paths and capping
the search at 200 manifest directories with a note. A dependency declared in several manifests is checked once. Findings
gain a `manifests` list, unused dependencies in a nested manifest gain a `manifest` field, and each check reports the
`manifest_dirs` it covered. An unused dependency is judged against the code under its own manifest's directory. A nested manifest with no indexed source under it is skipped rather than reported as entirely unused.

**Fixed: monorepo detection**

`monorepo.detected` is now true for a repo with project manifests in two or more directories, and for `go.work` and
Lerna, Nx or pnpm workspaces. The new `monorepo.packages` lists every package root with its manifests, ecosystems and
name, and `monorepo.reason` says why it was detected.

**Fixed: `scan` honours `.gitignore`**

In a git repository the scanned file set now comes from git itself (tracked files plus untracked files that no
`.gitignore` ignores), so a file under an ignored `built/` or a nested `gen/` no longer appears in `modules` or as
unreachable dead code. A tracked file is always scanned even if a pattern matches it. `.aletheore.json` `ignored_paths`
and the built-in skips still apply. A folder that is not a git repository is scanned as before, and the secrets scan
still looks at ignored files.

**Fixed: a read-only folder gives a clear error**

Scanning a folder that cannot be written to now raises `EvidenceWriteError` (an `OSError`) with the message "cannot
write evidence to <path>/.aletheore: permission denied" instead of a raw `PermissionError`.

**Fixed: an invalid `.aletheore.json` is reported**

Malformed JSON, a non-object file, an unknown key, a wrong-typed value, a bad `severity_threshold` or
`cluster_resolution` and an unknown `disabled_checks` value are each printed as a warning on stderr and recorded in the
evidence as `config_warnings`. The scan still continues with the defaults, and valid settings such as `ignored_paths`
keep working. A non-string entry in `disabled_checks` no longer raises.

**Fixed: smaller evidence correctness gaps**

A module's `imports` list no longer repeats a file (and the dependency graph no longer repeats the edge). A Python file
with a syntax error is listed in `unparseable_files`. `static_analysis.tools_run` lists only the tools that ran; a tool
with nothing to analyze, such as PMD in a repo with no Java, is listed under `tools_skipped`. The `git` section says
why it is unavailable ("not a git repository" or "no commits yet"). The evidence has a new `cli_version` field next to
`aletheore_version`, which remains the evidence schema version, and the incompatible-evidence message now says
"evidence schema".

**Added: a skills browser in the home menu**

"Find a Hallbook skill" is now a small submenu instead of a prompt followed by a wall of text. "Search by what you are
doing" asks for the task and shows the best matches in an arrow-key list. "Browse by shelf" goes from the shelves (with
their skill counts) to the categories to the skills, each level with a Back row. Every skill row shows its id and title
with the description trimmed to one line of your terminal's width. Enter opens a detail view with the title, shelf and
category, license, the upstream source link, the full description, the files the skill ships and "Read SKILL.md", which
opens the file in your pager so a long skill does not flood the terminal. Back returns to the same row of the same list.

**Added: "All commands" is a picker**

The static list is replaced by an arrow-key picker, grouped by task: Scan and explore, Agents and skills, Dashboard and
watch, Account. Each row carries the command's one-line description, taken from the same table as the plain `aletheore`
banner so the two cannot drift. Enter runs commands that need nothing (`scan`, `status`, `login`, ...), reuses the
Explore, Connect, Audit and Hallbook flows, asks for the arguments `diff` (two evidence files), `verify` and `healthcheck` need,
and shows the `--help` text for `mcp`, `watch` and `config`. The plain `aletheore`, `aletheore --help` and
`ALETHEORE_NO_MENU=1` output is unchanged.

**Fixed: `aletheore hallbook search` wrapped and left a stray ".." after every result**

Each result's description was cut at a fixed 140 characters, so on a wide terminal the line wrapped and left a row of
dots. Results now take two lines each, the id and title and then one line of description, cut with an ellipsis at the
terminal's width (100 columns when there is no terminal). `hallbook list` is cut the same way in a terminal and is
unchanged when piped. Exit codes and the absence of color are unchanged.

**Changed: every menu row fits the terminal, and long lists scroll**

Menu labels and hints are cut with an ellipsis at the terminal's width instead of wrapping, and a list taller than the
window scrolls around the highlighted row with "more above" and "more below" markers. The home screen also shortens a
deep folder path from the left, so the version line no longer wraps.

**Changed: the screen is cleared before the home menu is drawn again**

After an action and "Press any key to return to the menu", the earlier output used to stay stacked above a new logo.
The screen is now cleared first, in a real terminal only; a pipe, a log or CI never receives clear-screen codes. The
"All commands" picker returns to the home menu after a command for the same reason.

**Fixed: `aletheore audit` offered "ollama" when no coding agent was installed**

The provider list showed Ollama whenever something answered on its local port, even with no `ollama` command and no
coding agent installed. Only usable providers are offered now: an agent CLI must be on your `PATH`, and Ollama also needs
its command installed. With none, the audit prints one message saying no coding agent was found and how to install or
configure one, keeps the evidence it just wrote, and exits with code 1 as before. `--agent NAME` is unchanged.

Cleanup of the bundled Hallbook skill catalogue, from a QA pass over 0.10.2. The count stays 1,129 skills across the same six shelves.

**Fixed: garbled characters and broken code fences in bundled skills**

Four files carried a corrupted character (the Unicode replacement character): three section headings in `data/postgresql-optimization`, a line in `devops/cloudflare-deploy`'s Cache Reserve notes, and the emoji example in `design/break-ui`. The headings lost the broken glyph, the Cache Reserve line has its arrow back, and the `break-ui` example now writes it as an escape sequence. Five skills (`data/data-quality-frameworks`, `platforms/cloud-monitoring-chart-generation`, `planning/update-specification`, `infrastructure/az-cost-optimize`, `reliability/azure-resource-health-diagnose`) had a code fence that never closed and swallowed the rest of the page. In `data/data-quality-frameworks` the cut-off end of a code sample had also been left in the skill body; it is back in `references/details.md` where it belongs. Every change is recorded in the skill's `adapted` provenance.

**Fixed: complete metadata for the two seed skills, and accurate script flags**

`brainstorming/open-ended` and `code-review/security-focused` now carry `name` and `shelf` like every other skill, and link to the upstream file at a pinned commit instead of `main`. Twenty-five skills that ship script files (for example `debugging/systematic-debugging` and `ai-engineering/claude-api`) were marked as having none, and two marked as having scripts had none; `has_scripts` and the matching `scripts` entry in `requires` now follow the files. Three one-line descriptions (`git-workflow/pr`, `documentation/create-readme`, `planning/structured-autonomy-plan`) now say what the skill does.

**Changed: readable skill titles**

Titles are written out of the skill name, and acronyms and product names came out as plain words. 380 titles now read as intended: "SQL Code Review", "API Breaking Change Detector", "ASP.NET Core", "GitHub Actions Security Review", "MCP Implementation Security Review", "Oracle to Postgres". Skill ids, names and search ranking are unchanged.

**Changed: fewer near-identical results in Hallbook search**

Seven of the eight Oracle-to-PostgreSQL migration skills now sit under `data/creating-oracle-to-postgres-master-migration-plan`, five Qdrant data-volume skills that duplicate sections of `platforms/qdrant-scaling` sit under it, and `marketing/marketing-ideas-phuryn` sits under `marketing/marketing-ideas`. They are listed as alternates of the main skill and can still be loaded by id.

**New: keyword search works while `aletheore index` is still embedding**

`aletheore index` now writes a keyword-only copy of the chunks before it starts embedding, so `search-codebase` answers
from exact-text matches within seconds instead of failing until the whole index is built. On a 13,000-chunk repository
the first result came back 1.6 s after the build started. Those results are marked `keyword_only`, the CLI prints
`keyword-only: embeddings still building`, and no embedding service, token or consent prompt is needed for them. When the
build finishes the temporary copy is removed and search is hybrid again. If a build fails partway, keyword search keeps
working.

## 0.10.2 - 2026-10-22

Fixes for signing in and out, found by logging in again after logging out. Replacing a machine's earlier token on a
repeat login is done by the server and already applies to every CLI version; the logout and error-message changes need
this release.

**Fixed: `aletheore logout` now revokes the CLI token on the server**

Logging out only removed the token from your machine, so every login and logout cycle left one more active token on
your installation until the token limit blocked the next login. `aletheore logout` now revokes the saved managed-audit
token on the server as well. If that call fails (for example offline), the token is still removed locally and a
one-line warning says it can be revoked in the dashboard at <https://aletheore.com>.

**Fixed: logging in again from the same machine replaces its previous token**

A repeat `aletheore login` from the same machine now revokes that machine's earlier token instead of adding another
one beside it. Tokens from different machines still count toward the limit.

**Fixed: `aletheore login` shows the server's reason when the token limit is reached**

A refused login used to print an `HTTPStatusError` with a "check your connection" hint. It now shows the server's
message, explains that you have reached the limit of active CLI tokens, and says to revoke old ones in the dashboard
or log in from a machine where you are already logged in. The connection hint is kept for real connection errors.

## 0.10.1 - 2026-10-22

Fixes for the local dashboard and the home menu, found by trying 0.10.0 in fresh folders.

**Fixed: the dashboard opened empty, with no explanation, when the folder had never been scanned (#1102)**

`aletheore dashboard`, and the home menu's "Open the dashboard", started the server and opened a blank page. It now
says there is no scan for the folder and, in a terminal, asks "Scan it now?" and scans first. Answering no prints the
`aletheore scan` command to run, and Ctrl-C aborts as it does at any prompt (#1103). With no terminal (a pipe or CI)
it prints the command and exits 1 without starting the server.

**Fixed: the dashboard showed a blank page for a folder with no git history (#1103)**

A folder that is not a git repository, or a repository with no commits yet, scans without any history fields, and
the dashboard's API answered 500 on them. The page now loads, and the Git activity card says there is no git
history to read.

**Changed: the dashboard says so when its scan file goes missing (#1104)**

If the scan is removed while the dashboard is running, the API now answers 404 with a message instead of 500, and
the page shows "No scan found for this folder" and refreshes by itself when a scan appears.

**Changed: Enter on the first row of the home menu's "Connect your coding agent" configures one agent (#1103)**

"All of them" was pre-selected, so a single Enter wrote the MCP config for all eight agents, including Claude
Desktop's global config outside the folder. The agents are listed first (Claude Code on top), and "All of them" now
sits below them and says it includes that global config.

**Changed: crash reporting no longer sends a closed-connection error from the dashboard server (#1104)**

h11's `LocalProtocolError` ("state=CLOSED"), which the local dashboard logs when a client drops a connection, is
not a crash of Aletheore and is no longer reported. Every other error is still reported.

## 0.10.0 - 2026-10-22

**Added: Hallbook, a bundled library of 1,129 vetted agent skills (#1070)**

Hallbook is a shelf of ready-made skills (specialist instructions for debugging, code review, testing, planning,
security, API and platform integrations, SEO, design and more) that your coding agent can look up while it works.
New installs include the whole catalogue inside the package, so the wheel grew to about 25 MB. Each skill keeps
its upstream licence (MIT, Apache-2.0, BSD or ISC only), and `NOTICE.md` in the package records the source and
pinned commit of each one. Every skill and every file it ships goes through a vetting check in CI before release.

- `aletheore hallbook categories` shows the shelves and categories with skill counts, `list` lists every skill,
  `search "flaky test"` finds skills by what you are about to do (`--category`, `--limit`), `get` prints a skill,
  and `files` / `get-file` read the references, scripts and templates a skill ships with.
- Agents reach the same library through MCP: `aletheore_find_skill` takes a one-sentence task description and
  returns one skill when the match is clearly good, and says so when it is not. `aletheore_search_skills`,
  `aletheore_list_skills`, `aletheore_get_skill` and `aletheore_get_skill_file` cover browsing and loading.
  `aletheore hallbook snippet` prints a short instruction to paste into `AGENTS.md` or `CLAUDE.md` so your agent
  uses it.
- Custom skills: `aletheore hallbook add <name> <file>` and `remove <name>` (or the `aletheore_add_custom_skill`
  and `aletheore_remove_custom_skill` MCP tools) keep your own skills next to the bundled ones, stored under
  `~/.config/aletheore/custom_skills`.
- Optional sync: after `aletheore login`, custom skills sync to your Aletheore account, so they follow you to
  another machine. A skill you add is pushed, a removal is deleted from the account, and login merges the account
  copy with what is on disk. When both sides changed, your local edit wins and the account copy is saved next to
  it as a `.bak` file; nothing is overwritten without a backup. Custom skills are stored on the server in plain
  text once you are logged in. `aletheore logout` now also clears the Hallbook token, and
  `aletheore logout --all-devices` revokes every personal token on the server.
- Prompt hook: `aletheore hallbook hook` prints a Claude Code `UserPromptSubmit` settings snippet to paste in.
  The hook (`aletheore hallbook suggest`, with `--mode hint` or `--mode inject`) stays silent unless one skill is
  a clear match for your prompt, then adds one line pointing at it (or the skill text, in `inject` mode). It
  always exits 0, so it cannot break a prompt.

What Hallbook does not do: it never writes into your agent's skill folders, it only returns skill text when asked,
and bundled scripts run only if your agent chooses to run them. Searching needs no network and no login.

**Changed: a black-and-white look, a logo banner, and an arrow-key home menu (#1083)**

Running `aletheore` with no command in a real terminal now opens a menu you move through with the arrow keys:
scan, explore the evidence, audit, find a Hallbook skill, connect a coding agent, dashboard, account, and all
commands. It shows the block-letter ALETHEORE logo, the version and the folder you are in. With no terminal (a pipe, CI,
`TERM=dumb`) or with `ALETHEORE_NO_MENU=1`, it prints the plain command list as before. Output uses no color,
only bold, dim and reverse video, so it reads on dark and light themes; `--help` is plain too. No commands or
flags changed.

**Added: a guard against scanning the wrong folder (#1083)**

`scan`, `audit`, `watch`, `init`, `mcp`, `mcp-install` and `dashboard` now stop and ask when the folder is your
home folder, Desktop, Documents, Downloads or the filesystem root and it holds no project files (`.git`,
`package.json`, `pyproject.toml` and similar). A real project is never questioned, even under Documents. Pass
`--yes` / `-y` or set `ALETHEORE_ASSUME_YES=1` to skip the question; without a terminal the command refuses with
a hint and exit code 2.

**Added: `dependents`, `usages`, `tests-for` and `cycles`, each a complete answer in one call (#1058, #1060, #1061, #1062, #1063, #1065)**

These return the finished list instead of pointers you have to open and merge, and each ends with a short note on
what it covers and what it cannot see (static imports only, textual matches, unparseable files, files changed
since the scan).

- `aletheore dependents <file>` lists every file that imports a file, directly or through other imports, as one
  deduplicated list. `--under DIR` and `--exclude NAME` (both repeatable) narrow it, `--no-tests` drops test
  files, `--packages` prints one line per importing directory, and a directory can be the target, which treats its
  files as one package.
- `aletheore usages <symbol>` lists every definition of a function or class name plus every other whole-word
  reference to it, each with the matching source line, capped at 200 hits, with `--under` and `--exclude`. It uses
  `git grep` in a git checkout. The match is literal text, so dynamic dispatch and renamed imports are not
  tracked.
- `aletheore tests-for <file>` lists the test files that exercise a file, by the import graph and by naming
  convention (`test_x.py`, `x_test.py`, `x.test.*`, `x.spec.*`).
- `aletheore cycles` lists every circular import group, with a concrete example chain for each, and takes
  `--under` and `--exclude`. Cycles are still found over the whole graph, so one running through files outside
  your scope is not missed.
- `aletheore query dead-code` and `query error-handling` accept `--under`, `--exclude` and `--no-tests`, and
  report how many entries were left out (#1066). Counts that are not per path stay repo-wide.
- `aletheore query imports` and `imported-by` now list each file once; before, a file imported in ten places
  appeared ten times (#1058).

**Added: `aletheore locate`, a lean MCP profile and smaller MCP results (#1049, #1050)**

- `aletheore locate 'write_usage HelpFormatter'` finds where names are defined and prints the matching code, and
  is also available as the `aletheore_locate` MCP tool.
- `aletheore mcp --profile nav` exposes three tools (`aletheore_locate`, `aletheore_symbol_source`,
  `aletheore_search`), small enough for an agent to load up front. It turns background re-scanning off and says
  so. `--profile full` (the default) is unchanged.
- MCP tool results no longer scale with the size of the repository. `aletheore_symbol_source` shows at most 120
  lines by default (a long class shows its header and a method list with line ranges), `aletheore_neighborhood`
  lists the 20 most connected neighbors per direction, `aletheore_list` takes a `filter` and returns at most 200
  items, and `aletheore_changes` caps its lists at 200. The repo-wide tools (`aletheore_database`,
  `aletheore_error_handling`, `aletheore_environment_variables`, `aletheore_static_analysis`,
  `aletheore_endpoints`, `aletheore_dead_code`, `aletheore_hotspots`, `aletheore_infrastructure`) stay within a
  20,000-character budget. Each cap has a parameter to lift it (`max_lines=0`, `max_items=0`) and reports when it
  trimmed. The CLI is not capped. Each result is also sent once instead of twice, and symbol source is no longer
  double-escaped.
- `aletheore tokens audit` sends one tiny request through your own `claude` CLI and reports the tools it loads
  and the fixed token cost per turn; it asks first. `aletheore tokens profile core|core+web` shows the
  `permissions.deny` entries it would add to the project's `.claude/settings.json` for built-in tools most coding
  tasks never use, and applies them only after you type `yes` (or pass `--yes`). `tokens profile off` removes
  exactly what it added. Nothing is applied automatically, and user-level settings are never touched.

**Added: an opt-in read-once guard for Claude Code (#1064, #1094)**

With `ALETHEORE_READ_GUARD=1`, `aletheore hook pre-read` and `aletheore hook post-read` (a `PreToolUse` and
`PostToolUse` hook pair for `Read`) deny a full re-read of a file that is unchanged on disk since the agent read
it in full in the same session. The message says the file is unchanged and leaves the choice to the agent; a
read with `offset` or `limit` is never denied. A file that a whole-file read only showed in part (past 2,000
lines, or with lines cut at 2,000 characters) is no longer recorded as read in full. The hooks are a silent no-op
unless the variable is set.

**Fixed: a repository could shadow a scanner or agent binary through a relative `PATH` entry (#1046, #1093)**

If `PATH` held a relative entry, a scanned repository could put an executable with the same name as a scanner
or coding-agent binary in its own tree and have it run. The seven scanner wrappers (bandit, semgrep, gosec, pmd,
bearer, sonarqube, trivy), the six local coding-agent adapters and the `git` calls made inside a scanned
repository now resolve to an absolute path before the working directory changes. Two MCP fixes from the same
review: `aletheore_answer` now needs the `external` consent when the chosen agent reaches a third-party API, and
the background watcher passes your actual `external` setting to re-indexing instead of always allowing hosted
embedding.

**Fixed: scanner and CLI correctness**

- `aletheore scan` on large repos no longer skips `air.toon` with "Expected N items, but got M" (#1052).
  `python-toon` 0.1.x read `[1]` inside a quoted docstring as an array header. The requirement is now
  `python-toon>=0.2.0,<0.3`.
- Python imports resolve case-sensitively (#1054). On macOS, `from pkg.vector import Point` matched a file
  `point.py` and attached the import to the wrong file; it now falls back to the package, as Python does.
- Orphaned `.worktrees` folders are excluded from scans (#1051); one whose `.git` link was gone had its files
  counted twice.
- Running any command from a deleted working directory now exits 1 with a clear message instead of a traceback
  and a crash report (#1053).
- `aletheore mcp-install` exits non-zero when it refuses to write a config because the path escapes the repo
  through a symlink (#1057). It printed the warning but exited 0.
- `aletheore usages` decodes `git grep` output and files as UTF-8, so non-ASCII file names and lines are correct
  on Windows (#1096).

**Changed: faster CLI startup (#1055, #1059)**

`import aletheore.cli` went from about 1.2 seconds to about 0.3 seconds by loading the Anthropic and OpenAI SDKs,
`httpx`, `sentry_sdk` and `networkx` only when used, and crash reporting no longer loads about 100 optional
framework integrations at startup (3.5 seconds to 0.05 seconds in isolation). Crash capture and scrubbing are
unchanged. A missing or broken dependency now shows at first use instead of at startup.

## 0.9.27 - 2026-10-14

**Changed: `aletheore index` now tells you when it sends your source code to Aletheore (#1024)**

Saving an Aletheore token (with `aletheore login`, or by setting `ALETHEORE_API_TOKEN`) quietly switches
`aletheore index` from the local embedder to Aletheore's hosted embedding service, which is the one place the CLI
sends source code anywhere. It now says so:

- at `aletheore login` and at the managed-audit token prompt, right where the token is obtained;
- once per run, on stderr, when an index build actually uploads code chunks (so a token set only through the
  environment is covered, and the MCP server's stdout is never touched). The notice does not depend on how many
  chunks there are, and searching an index, which sends only your question, stays silent.

The chunks are embedded and returned, not stored. `aletheore logout` (or unsetting `ALETHEORE_API_TOKEN`) keeps
indexing on your machine.

**Changed: the hosted embedding service now returns 1024-dimension vectors (was 768).** If you built an index
with a token before this change, run `aletheore index` once to rebuild it; until then a search says the index and
the query have different dimensions. Indexes built locally are not affected.

**Changed: the PHP parser range is wider (#1028).** `tree-sitter-php` may now be 0.24 up to (not including) 0.26.
Scanning two real PHP repositories (132 and 125 PHP files) with 0.24.1 and 0.25.1 produced identical symbols,
imports, security findings and architecture.

No other user-visible changes; the rest of this release is comment and internal cleanup (#1023).

## 0.9.26 - 2026-10-09

**Fixed: semgrep never ran from a pip install (#1007)**

The published wheel left out `static_analysis/semgrep_rules/*.yaml` and the Joern query file, because the
package-data list in `pyproject.toml` did not name them. `check_semgrep` still passed that missing folder to
semgrep with `--config`, so semgrep exited with an error and the whole semgrep step was reported as "did not
run", including the registry rules. This affected every `pip install` of the CLI since the custom rules were
added on 2026-09-21. Running from a source checkout was not affected.

- The rules and the Joern query now ship in the wheel, and a test fails if any data file under
  `src/aletheore` is missing from the package-data list.
- If the rules folder is ever missing or empty, semgrep now runs with the registry rules alone and logs a
  warning, instead of failing.
- New switch: `ALETHEORE_DISABLE_SEMGREP=1` skips semgrep and reports it as disabled.

**Hosted scans are unchanged.** Semgrep measured about 270 seconds on a large repository and its timeout
scales up to 30 minutes, so the hosted worker keeps it off and now says "semgrep disabled" instead of reporting
an error. Operators can opt in with `ALETHEORE_HOSTED_ENABLE_SEMGREP` set to `1`, `true`, `yes` or `on`; any
other value logs a warning that it is not understood and leaves it off.

## 0.9.25 - 2026-10-09

**Fixed: a capped git history could be reported as complete (#1002)**

Local scans keep a graph of git history in `.aletheore/graph.db`. Since 0.9.23 that graph stops at the latest
50,000 commits by default, and later scans never fill in older commits. But `history_depth_limited` was worked
out from the cap the current scan asked for, not from what the graph actually held. So after a capped scan, a
later scan with the cap raised or removed (`ALETHEORE_GIT_HISTORY_DEPTH_CAP=0`) reported the history as complete
while hotspots and ownership were still computed from the capped part. Reproduced on a 1,559-commit repository:
a graph built with a cap of 100 reported `history_depth_limited: false` on the next uncapped scan while holding
100 of the 1,559 commits.

It now compares the number of commits the graph really holds against the repository's total, so the flag stays
true until the graph is complete. To get full history after a capped scan, delete `.aletheore/graph.db` and scan
again with the cap removed. Repositories that were never capped, including ones with merge commits and bot
authors, report exactly what they did before.

**Changed: the in-memory file-hash cache has a size limit (#1002)**

The cache that remembers file hashes for the per-file result cache kept an entry for every path a process ever
scanned. A long-running process such as `aletheore mcp`, scanning changing checkouts, now keeps the most recent
200,000 entries and drops the oldest first. A repository under that size behaves as before, and a lookup that
races with another scan can no longer crash it.

## 0.9.24 - 2026-10-09

**Fixed: a killed parse worker no longer loses the whole scan, or hides a secret (#998)**

Large repositories are parsed by a pool of worker processes. If one of them was killed outright (the
out-of-memory killer, `SIGKILL`, a segfault) the scan used to abort with `BrokenProcessPool` and throw away
every result it had already collected. It now keeps what finished and retries only the unfinished files in a
fresh pool with half as many workers, which recovers the usual memory-pressure kill with a real result for every
file. If a single worker still keeps dying:

- the module graph lists the affected files as unparseable, which the output already shows;
- the secret scan and the error-handling scan stop with an error instead of carrying on.

That last point is deliberate. A first version of this fix reported the unfinished files as having no findings.
Those two stages cache their result per file, so a file whose worker died could be recorded as clean and stay
clean on every later scan, with a real secret in it. A scan that cannot finish now says so instead.

**Fixed: `find_secrets` with a relative repository path (#991)**

`find_secrets(Path("."))` dropped the first characters of the first file's path, which corrupted that file's
cache key and the `path` on its findings. It now resolves the path first. `aletheore scan` was not affected,
since it already passes an absolute path; this matters to anyone calling `find_secrets` directly.

**Also**

- Removed an unused `import re` from `cli.py` (#995).

## 0.9.23 - 2026-10-09

**Crash reporting, on by default, easy to turn off (#961, #984)**

When the CLI itself crashes with an unhandled exception, it now sends a crash report so bugs that only
show up on some operating systems or Python versions can be found and fixed. This is the first time the
CLI sends anything off the machine on its own, so, plainly:

- **What is sent:** the exception details and stack trace, the Aletheore, OS and Python versions, and
  recent log lines. Your home directory is replaced with `~`. Command-line arguments, the machine name,
  local variables and request data are removed before anything leaves the process.
- **When:** only on a crash. No usage events, no timing, no performance tracing, and no repository
  contents are attached. An exception message can still name a file or path from the project you
  were scanning, which is why it is easy to turn off.
- **Turn it off:** `aletheore config crash-reporting off`, or set `ALETHEORE_CRASH_REPORTING=0` (also
  `false`, `no`, `off`). `aletheore status` shows the current state, and `aletheore config
  crash-reporting on` turns it back on.
- **You are told:** a one-time notice on first run, and a line after every crash that was reported.
  Both go to stderr, so piped or redirected output stays clean.

**Faster scans on large repositories (#985, #922, #959)**

`aletheore scan` finds the same things, in the same order, in much less time on big repos. Measured
back to back on one machine with the same history caps on both sides:

| Repository | Cold scan | Re-scan | `air.json` |
| --- | --- | --- | --- |
| Linux kernel | 738s to 306s | 740s to 149s | 1.32 GB to 467 MB |
| vscode | 332s to 227s | 267s to 133s | 38% smaller |
| django | 69s to 40s | 62s to 29s | 56% smaller |
| thrift | about 50s to 25s | 38-53s to 12-17s | 50% smaller |
| prometheus | 98s to 80s | 50s to 37s | 49% smaller |
| spring-boot | 686s to 732s | 83s to 59s | 40% smaller |

spring-boot's first scan is the one case that got slightly slower; every re-scan got faster.

- **A per-file cache** (`.aletheore/file-cache.db`, keyed by content hash and code version) lets
  unchanged files reuse their secrets, error-handling and line-count results. Whole-history git facts
  are kept up to date incrementally in `.aletheore/git-meta.json`. Both are local-only: they are off in
  the hosted worker and whenever `ALETHEORE_DISABLE_LOCAL_SCAN_CACHE` is set.
- **Stages overlap**: git analysis, secrets history, vulnerability and license lookups now run alongside
  the parse, error handling and working-tree secrets run across cores, and the default static analyzers
  run side by side. Set `ALETHEORE_DISABLE_PARALLEL_PARSE` to keep everything sequential.
- **Smaller evidence**: `air.json` is written as compact JSON and symbol entries leave out empty
  fields (evidence 0.8.1, documented in `docs/AIR-SCHEMA.md`). Every reader checked gives the same
  output from both shapes.

**Changed: local scans now cap history by default (#985)**

A local scan used to walk the entire git history. It now stops at the latest 50,000 commits for
hotspots and ownership, and the latest 20,000 for the secrets-history sweep, the same caps the hosted
scanner already used. The Linux kernel has about 1.46 million commits, so this is what makes a first
scan finish. Evidence says so with `history_depth_limited` when a cap applied. **If you rely on finding
a secret committed long ago in a very large repository, remove the cap:** set
`ALETHEORE_GIT_HISTORY_DEPTH_CAP` and `ALETHEORE_SECRETS_HISTORY_DEPTH_CAP` to `0` or `none`.

**Added: error-handling evidence (#911)**

The scan now records how a codebase fails: the error types it defines, where they are raised or thrown,
and what catches them, each with a `file:line`, for Python, C/C++, JavaScript/TypeScript, Java, C#, PHP,
Kotlin, Ruby, Swift, Go and Rust (`repository.error_handling`, evidence 0.8.0, optional so older
`air.json` stays valid). It is available as the `aletheore_error_handling` MCP tool (35 tools by
default now) and as `aletheore query error-handling`.

**Cheaper `audit` runs (#909)**

A single read of a large evidence section could return about a million characters, and the model
re-sent the whole conversation every round, so one audit used 4.5 to 4.9 million input tokens. Sections
over 30,000 characters now come back as an outline or the first page of a list, with the exact path to
read next, and nothing becomes unreachable. Measured on the same repository: input tokens 4.5-4.9M to
0.8-0.9M, and about $0.50 to about $0.09 at list price per audit.

**Fixed: scan correctness**

- The C/C++ error-handling fallback rebuilt a set of every class once per file with a parse error. On
  the kernel it was projected at about 4.8 hours; it is now linear (#985).
- `history_depth_limited` was lost on warm and incremental scans, so a capped history looked complete
  (#985). `.ts` and `.tsx` files shared one parser cache entry and could lose a handler's function name
  or miscount throw sites (#985).
- Dependency scanning: nested npm lockfile dependencies were invisible (#934), a legacy npm lockfile v1
  was read as empty (#938), Maven property chains were resolved only one level deep (#939), and
  Composer dev dependencies were never scanned (#940).
- Git analysis: rewritten history no longer double-counts churn and ownership (#937), deleted files no
  longer rank as hotspots (#950), shallow clones no longer report a wrong repository age (#951), a
  renamed file keeps its history under its new name (#977), `stream_commit_touches` could deadlock when
  git wrote a lot to stderr (#956), and an unbounded read of a huge `.rb` file during architecture
  analysis is now bounded (#957).
- Citation checking: `host:port` strings no longer break verification (#935), and a citation to a real
  `.in`, `.test`, `.app` or `.dev` file is no longer dropped as a hostname (#979).
- Long random numeric tokens were misclassified as placeholders by the secret scanner (#936), Rails
  routes inside `namespace` and `scope` got the wrong URL path (#920), and unrelated CVEs were attached
  as risk context to endpoints that could not be resolved (#944).
- Regex search: the time budget no longer counts the worker's startup, and its ready signal can no
  longer be starved by the regex it is about to run, which caused an intermittent `KeyError: 'matches'`
  (#965, #970).
- Two MCP tool error paths: the `changes` snapshot blamed the wrong snapshot, and an empty `path_glob`
  crashed (#942). The OpenAI adapter leaked a spend reservation on a missing key and raised
  `IndexError` on an empty `choices` list (#941, and the same latent gap closed in the Anthropic adapter
  in #981).

**Fixed: command-line robustness (#914)**

A cross-platform audit of the CLI closed a long list of rough edges:

- A bad `PATH`, a file given as `PATH`, or a directory given as evidence now gives a one-line error
  instead of a traceback, across `scan`, `audit`, `init`, `watch`, `index`, `mcp`, `mcp-install`,
  `dashboard`, `healthcheck`, `verify` and `diff`.
- `dashboard` validates `--port`, binds exclusively on Windows and opens the browser only after the
  server is up. `mcp-install` handles BOM and JSONC configs, `aletheore.exe`, the MSIX Claude Desktop
  path and Windows symlinks, and warns that the files it writes hold machine-specific paths.
- A closed stdin (CI, pipes) no longer crashes consent prompts, and login and managed audit handle
  network errors (the managed-audit client timeout went from 5s to 60s).
- Credentials use `getpass` for key entry, keep a `.bak` of an unparseable file, no longer fail at
  import without a home directory, and honour `XDG_CONFIG_HOME`.
- `watch` no longer sets inotify watches under `node_modules`, `.git` or virtual environments, and
  says so clearly when the watch limit is hit.
- The update check can be turned off with `ALETHEORE_NO_UPDATE_CHECK`, no longer reports an update to
  a newer development build, and no longer crashes when run from source.

**Also**

- `aletheore verify` handles an unreadable or non-UTF-8 report file, evidence reads retry on a
  transient Windows `PermissionError`, and the remaining MCP tools catch evidence and query errors
  instead of crashing (#851, #852, #853, #847).
- The local dashboard uses the Aletheore mark as its favicon (#916).
- The `python-toon` requirement now allows `<0.3` (#926).

## 0.9.22 - 2026-09-27

**Python 3.13 and 3.14 are supported (#840)**

`pip install aletheore` failed on Python 3.14 (the default `python3` from Homebrew on macOS) with a
bare "No matching distribution found", because the package was capped below 3.14. The cap dated from
a tree-sitter crash in `aletheore_ast_pattern` that turned out to be probabilistic and not specific
to 3.14; running each batch of files in its own worker process contains it on every version, and the
cap was never lifted afterwards. It is now `>=3.11,<3.15`. Verified on Python 3.14 with repeated
searches over about 7,200 files, a real scan, and the whole test suite. CI now runs 3.11 to 3.14 on
Linux, 3.12 and 3.14 on Windows, and 3.12 and 3.14 on macOS.

**`aletheore mcp` keeps evidence current in the background (#841)**

Evidence is a snapshot of the last scan, so an agent driving the server used to answer from a
repository that had since changed. The server now re-scans a few seconds after source files stop
changing, and says so on stderr when it starts. It is on by default. Turn it off with
`aletheore mcp --no-watch` or `ALETHEORE_MCP_WATCH=0`.

- It needs the `write` permission (the one `aletheore_scan` needs) and existing evidence; the first
  `aletheore_scan` starts it otherwise.
- The background re-scan skips the slow checks (dependency vulnerabilities and licenses, git history,
  static analysis, architecture clustering, hotspots) and reuses the last full scan's values for them.
  Run `aletheore scan` to refresh those too.
- One re-scan runs at a time, after a 5 second quiet period. It does not start above 5,000 source
  files, and only one watcher runs per repository even when several agent sessions are open.
- On filesystems that cannot take file locks it still watches; evidence writes are atomic, so the
  worst case is a duplicate re-scan.
- Everything it prints goes to stderr, so stdout stays the MCP transport.

**Fixed: `air.json` could be read half-written**

Evidence was written by truncating the file and then filling it in, so a reader that opened it in
between (an agent's tool call, the dashboard, a second process) saw a truncated file and a JSON error
unrelated to the repository. It is now written to a temporary file and renamed into place. On Windows,
where an open reader blocks the rename, it retries for about a second and then falls back to writing in
place, so a scan never fails because of a reader.

**Docs**

The tool counts in the READMEs were out of date. `aletheore mcp` registers 34 tools by default, 30 with
every effect class withheld, and 35 with everything permitted (36 with `--agent`).

## 0.9.21 - 2026-09-26

**Evidence schema 0.7.0: re-run `aletheore scan` after upgrading**

`git.recently_updated` (files ranked by their most recent commit, repo-wide) is now part of the
evidence, and every hotspot entry carries a `last_commit_at`. This is a schema addition, so
`EVIDENCE_VERSION` moves from 0.6.0 to 0.7.0. An `air.json` written by an earlier release is
refused with a clear "re-run `aletheore scan`" message rather than being read half-way; one
re-scan refreshes it.

**New MCP tool: `aletheore_symbol_path` (#837)**

Answers "is there an evidence-backed path from symbol A to symbol B?". Within one file it checks
the calling symbol's own body for a call to the target and reports a confirmed answer. Across
files it finds the shortest chain of importing modules (bounded, and it says when it truncated).
Only a direct one-hop chain is call-confirmed; a longer chain proves the files are connected, not
that the two symbols are, and is reported as unconfirmed rather than guessed. The scanner does
not build a full symbol-level call graph, and the tool does not pretend it does.

**Fixed: same-file callers were invisible to blast radius (#835)**

`aletheore_get_blast_radius` only looked for confirmed calls from other files that import the
target, so a caller in the same file (for example a class's `__call__` invoking one of its own
methods) never appeared. Same-file callers are now checked and reported.

**Fixed: Windows scans and file I/O (#790, #794)**

Evidence, config, history, license and report files are now always read and written as UTF-8.
Before, a non-ASCII character in a scanned repository's own source could crash a scan on Windows
with a `UnicodeEncodeError` after part of the evidence had been written. Saving credentials no
longer crashes on Windows (`os.fchmod` does not exist there). A single file that cannot be read
during a scan (permission denied, removed mid-scan, or a path over the legacy Windows limit) is now
recorded as unparseable instead of aborting the whole scan, and the same applies to dependency
manifests that vanish between the existence check and the read.

**Fixed: static-analysis integrations (#786, #789)**

PMD exit code 5 (a recoverable parse error together with real violations) was treated as a hard
failure, which silently dropped every finding from the files PMD did parse. It is now handled like
exit codes 0 and 4. The Trivy secret preview hash was computed from the finding's path, line and
rule instead of the matched secret, so two different secrets flagged at the same spot produced
identical previews; it now hashes the real matched value.

**Fixed: `aletheore_search` line numbers (#785)**

The MCP search tool split files with `splitlines()`, which also breaks on characters such as form
feed. A file containing one shifted every later match, so the reported `file:line` was wrong. It
now splits on real newlines only.

**Docs**

Documented the Windows 11 Smart App Control gotcha that blocks the `_lancedb` DLL and makes
`aletheore mcp` fail with "DLL load failed" (#809). Turning Smart App Control off in Windows
Security fixes it; nothing in this package is at fault.

## 0.9.20 — 2026-09-23

**Security fix: ReDoS in `.csproj` license detection (GHSA-66qv-fmhr-gpj8)**

`aletheore scan` could be hung for minutes by a small, easily-crafted `.csproj`
file with an unclosed `<PackageLicenseExpression>` tag - the regex used to
extract the license expression had three overlapping quantifiers, causing
cubic-time backtracking on a long run of whitespace with no closing tag.
Reported responsibly via GitHub private vulnerability disclosure by
**Filip Kulisiewicz ([@KulFilip](https://github.com/KulFilip))**, with a
working proof-of-concept and a correct proposed fix. Fixed by removing the
overlapping quantifiers and trimming the captured value once, after
matching, instead of as part of the pattern - functionally identical
matching behavior, no more pathological backtracking.

## 0.9.19 — 2026-09-23

**Deterministic static-analysis scanning (#750, #763, #772)**

`aletheore scan` now runs Semgrep, gosec, Bandit, Trivy (secrets + misconfig), and PMD (Java)
always-on, normalized into one new `security.static_analysis` evidence category regardless of
which tool produced a finding. SonarQube is also wired in. Bearer and Joern (taint-flow analysis,
including a real Go asymmetric-cache-trust query) ship as opt-in scanners behind explicit CLI
flags rather than always-on: a controlled, twice-confirmed experiment found Bearer's accuracy
degrades sharply when it only sees a diff-scoped subset of a repo (11 false-positive
`os_command_injection` findings on this very codebase's own `jobs.py` that a full-repo scan
correctly suppresses via context a partial checkout can't provide).

**`aletheore diff` gains a `static_analysis` new/resolved category (#764)**

`history.py`'s curated diff computation now tracks static-analysis findings the same way it
already tracks secrets and vulnerabilities — identity keyed on `(tool, rule_id, path, line)`,
with the same moved-but-unchanged-finding caveat every other category already carries.

**Fixed: `splitlines()` vs `split("\n")` line-indexing bug (#739)**

`query.py`/`search_index.py` line-indexing used `splitlines()`, which treats rare control
characters (e.g. form feed) as line breaks that `split("\n")` doesn't — a real, if rare, off-by-N
bug in `evidence-for-symbol`/`evidence-for-endpoint` results on files containing them.

## 0.9.18 — 2026-09-13

**MCP server now asks agents to report real gaps (#708)**

The `aletheore` MCP server's own instructions (surfaced to every connecting agent in the MCP
`initialize` handshake) now tell an agent that hits a genuine tool-side gap — a call failing
unexpectedly, results clearly wrong or incomplete against the codebase's real state, a documented
capability not working as described — to file a GitHub issue rather than only working around it
silently. Scoped to exclude user error (a bad path, a skipped scan/index step), and asks for a
duplicate check plus a concrete repro so a filed issue is actionable. Real usage across many users and
agents is a far better bug-finding surface than one user occasionally relaying a problem by hand —
this just gives that surface somewhere durable to land.

## 0.9.16 — 2026-09-11

Two changes to `aletheore dashboard`, the local web dashboard `aletheore dashboard` serves for a
scanned repository.

**New: dependency licenses, vulnerabilities, and API endpoints (#661)**

The dashboard already collected license findings, vulnerability findings, and mapped API endpoints
into `air.json` on every scan, but never rendered any of it — Security showed only a bare
vulnerability count, and licenses/endpoints had no card at all. Adds three cards (Vulnerability
Findings, Dependency Licenses, API Endpoints) following the dashboard's existing card pattern,
verified against real scans across four ecosystems (Python, Ruby, Go, and a large multi-framework
Rails+Ember codebase) rather than just the fixture shape. Two real bugs caught during review before
shipping: `repository.api_endpoints` is `{checked, endpoints}`, not a bare list, and several
frameworks (Django `include()`, Express `app.use()`, Rails `resources()`, Go subrouters)
legitimately return a `null` method for router mounts, which the first draft would have rendered as
the literal word "null" instead of labeling distinctly. A follow-up review also caught that the new
endpoints card silently dropped the `checked`/`reason` distinction the sibling cards already had for
a skipped scan (`--no-map-endpoints` and friends) — fixed for all three cards at once.

**Fix: the dependency graph and cluster graph could not render on large repos (#662)**

Both of the dashboard's force-directed layouts ran a synchronous O(n²) all-pairs repulsion loop —
computationally infeasible on real large repos, not just slow. A 15,241-module repo is ~58 billion
operations for the dependency graph alone, which would not finish in any practical time. Replaced
with a Barnes-Hut quadtree approximation (O(n log n)), with iteration count and approximation
precision unchanged for graphs at or below 1,500 nodes (the size the original hand-tuning was
verified against — zero behavior change there) and scaled down above that threshold. The simulation
now yields periodically and shows live "Laying out N nodes..." progress on large repos instead of
an apparently frozen tab. A review caught a real, confirmed bug in the first version (the
opening-angle approximation could aggregate a region that geometrically contained the very node
being computed for, producing genuine self-repulsion) — fixed and re-verified with 500 randomized
adversarial trials showing zero self-inclusion. Verified end-to-end against a real, full clone of
a large open-source Ruby/Ember repository: both graphs now render completely in under two minutes
with the tab fully responsive throughout, versus not finishing before.

## 0.9.15 — 2026-09-10

24 real bugs found and fixed via a continued backward audit of recently merged PRs - no new
features this release, all correctness/security fixes across scanning, evidence resolution, the
managed-audit pipeline, and the CLI itself.

**Security and detection gaps:**

- The secret scanner missed `SECRET_KEY`/`*_TOKEN` assignments entirely - one of the most common
  real credential shapes (#595).
- A Maven `pom.xml` with no declared `xmlns` was totally invisible to vulnerability scanning (#599).
- The repo's own license went undetected for Rust, PHP, Ruby, C#, and Java (#598).
- `aletheore_ast_pattern` ignored `.aletheore.json` exclusions, and `mcp-install` could follow a
  symlink out of the repo (#603).

**Dead-code and entry-point detection:**

- Go/Rust/Java/C# compiled-language entry points were always flagged as dead code - unreachable to
  the detector by construction (#594).
- `find_blast_radius`'s `direct_dependents` was completely unbounded (#608).
- JVM co-located test files (`FooTest.kt` beside `Foo.kt`) were invisible to `_is_test_path` (#600).

**ORM, migrations, and framework parsing:**

- Rails migration parser silently dropped `t.index`/`t.foreign_key` and misread `dir.down` as
  forward-migration code (#593).
- Gin route groups silently dropped their `.Group()` prefix, producing wrong but plausible-looking
  endpoint paths (#597).
- Nested/nonstandard build-tool Dockerfiles and Symfony's `.env.dist` convention were both invisible
  to detection (#602).

**Evidence resolution and git intelligence:**

- Evidence resolution misattributed commits by whole-file recency and dropped risk findings on a
  package-name mismatch (#601).
- The git-intel field parser silently corrupted commits with a control character in the author
  name (#617).
- Snapshot rotation ordering and older-schema diffing each had a real bug (#614).
- `build_history_summary` crashed the whole History tab on one older-schema snapshot (#631).
- Runtime-event parsing could attribute one exception's message to a different exception's
  file:line (#632).
- An embedded newline in an LLM-proposed cluster name could inject a fake node into an AIRview
  diagram (#627).
- Docs export silently dropped orphan relations and produced colliding TOC anchors (#621).
- Unvalidated `layer_markers` rank could silently miss violations or crash a scan (#622).
- Regression Fence flagged additive signature changes as breaking when a new default was a
  comma-containing string (#618).

**Managed audits and the CLI:**

- The CLI's `aletheore audit` command never surfaced the signed report's verification link, even
  though every other managed-audit surface (the PR-comment path) already showed it (#637).
- The managed-audit HTTP client leaked a connection pool on every call (#620).
- `select_adapter` crashed on a mistyped interactive answer instead of reprompting (#629).
- Concurrent CLI invocations could silently lose a saved API key (#613).

**Product removal:** the public, unauthenticated "paste a repo" website demo was removed entirely
(#605) - the free CLI already covers what it offered, and it was the only unauthenticated
internet-facing attack surface in the system.

## 0.9.14 — 2026-09-08

Five real bugs found via a backward audit of recently merged PRs, all in the ORM-migration/schema
and dead-code detection paths:

- **`require.resolve('pkg')` was never recognized as a real import**, always flagging the package
  as unused - a real, common shape for webpack aliasing and worker entry points (e.g. `new
  Worker(require.resolve('./worker'))`). The import regex only matched the literal substring
  `require(`, not `require.resolve(`.
- **Module-namespaced Rails models were invisible to association clustering.** A model class
  wrapped in one or more `module` blocks (`module Admin; class User < ApplicationRecord; ...; end;
  end` - a common real Rails namespacing pattern) was silently treated as not a model at all,
  contributing zero association edges. Found and fixed twice this pass: the first fix (searching
  for the first class definition through nested modules) introduced its own real regression - if
  that first class lacked a superclass, the whole file was given up on instead of trying the next
  sibling class, the same way the original top-level-only loop already handled that case.
- **A Django migration's unsupported-operation citation fabricated its receiver.** The catch-all
  added to flag unmodeled Django operations (rather than silently drop them) hardcoded a
  `migrations.` prefix regardless of the call's actual receiver - a custom `Operation` subclass
  imported under its own module alias (common for `django.contrib.postgres.operations` and
  hand-rolled subclasses) got an invented prefix in a statement whose whole purpose is to be a
  real, grounded citation of what the migration file actually says.
- **`RunSQL`/`op.execute`/`execute` with a non-literal SQL argument silently vanished** instead of
  being flagged unsupported. All three are explicitly "modeled" raw-SQL escape hatches whose whole
  point is to never silently disappear - a module-level constant, local variable, f-string, or
  heredoc (all common, real styles for keeping migration files readable) instead of an inline
  string literal made a real schema-changing migration structurally indistinguishable from a
  no-op.
- **A Django field's `db_column` override was ignored, fabricating a wrong column name.**
  `db_column=...` is a common real Django idiom (legacy-database integration, gradual renames)
  that overrides the actual database column name - the extractor always used the Python field
  name instead, reporting a column that doesn't exist in the real database. Also fixed a narrower
  truthiness bug in the same fix: `db_column or field_name` treated an explicit `db_column=""` as
  if it had never been given at all.

## 0.9.13 — 2026-09-07

- **`aletheore index` no longer requires Ollama to be pre-installed and running for local
  embeddings.** Previously, local embedding setup meant manually installing Ollama, starting its
  server, and pulling the model before indexing would work at all - only the "server reachable but
  model not pulled" case was already automatic. Two new gaps closed in `search_index.py`'s existing
  exception-recovery chain: if the `ollama` binary isn't on `PATH`, an explicit y/N prompt offers to
  run Ollama's own official installer (nothing is installed silently); if the binary is present but
  the server isn't reachable, it's started detached so it outlives the current command (never
  auto-stopped - restarting it on every command would cost real latency on a repeatedly-indexed
  repo). Both chain straight into the existing auto-pull-model path if that's also needed. Windows
  uses the correct process-detachment flags (`CREATE_NEW_PROCESS_GROUP`/`CREATE_NO_WINDOW`) rather
  than the POSIX-only mechanism the initial pass used. Never runs against a remote `base_url` - a
  new loopback check gates the whole recovery path, so an unreachable remote Ollama falls straight
  through to the existing setup instructions instead of spawning a useless local server.
- Loosened the `click` dependency requirement from `<8.5.0` to `<8.6.0`.

## 0.9.12 — 2026-09-06

- **Real database schema extraction, on every plan.** `schema_map.py` was rewritten on top of
  `sqlglot` for multi-dialect SQL parsing, and a new `orm_migrations.py` module models
  Django/Rails/Alembic migrations natively - tables, columns, and foreign-key relations are
  extracted correctly instead of via a narrower regex-based pass. Previously gated behind a paid
  plan; that gate is now removed, so `aletheore query database` and the schema/endpoint sections in
  Docs export and AIRview work for everyone.
- **Flash Review and AIRview can now cite real schema and endpoint facts, not just import-graph
  structure** - a PR review or a generated architecture page can point at an actual table, column,
  or foreign-key relation, grounded the same way every other citation in this codebase is (see
  `citation_verifier.py`).
- **Fixed a real clustering gap for Rails codebases.** `architecture.build_clusters` only ever saw
  edges from literal import/`require` statements - Rails models relate to each other through
  declarative `belongs_to`/`has_many` associations that never produce one, so a real 382-file
  Discourse scan clustered as near-one-file-per-cluster despite obvious, real relationships between
  models. New `model_associations.py` resolves these (including walking transitive
  `ActiveRecord::Base` inheritance chains) into extra clustering edges, kept separate from the
  import-graph edges reported as real dependencies.
- **`aletheore mcp-install` gained Antigravity and Claude Desktop as targets**, on top of the
  existing Claude Code / Cursor / VS Code / Kiro / Opencode / Codex CLI support. Claude Desktop's
  config is architecturally different from every other target - a single file shared across every
  project on the machine rather than one scoped per repo - so its entries are keyed by a hash of the
  repo's full resolved path folded in alongside its name, not the trailing directory name alone
  (found and fixed same-session: two different repos sharing a basename, e.g. two independently
  cloned `backend` folders under different parents, would otherwise silently overwrite one another's
  entry in the one shared file).
- **`ast_pattern` batch isolation actually isolates now.** A prior fix only caught one failure mode
  (a worker segfault); any other exception in a batch still discarded every earlier batch's already-
  collected results, and a hung worker had no timeout at all. Both fixed.
- **Six real bugs fixed, found the way this project's real-repo audits keep finding them - testing
  against actual code, not just this project's own test fixtures:**
  - Scoped npm packages (`@scope/name`) and dotted package names (`normalize.css`, `chart.js`) were
    both always flagged as unused dependencies, due to two separate string-normalization mismatches
    - the same severity class of bug as 0.9.11's `unused_dependencies` fix, on a JS/TS-specific code
      shape that fix's own (Python-only) verification couldn't have caught.
  - The local embedding truncation cap (`MAX_EMBEDDING_CHARS`) was never revisited after the default
    local model switched to jina (8192-token context vs. the old model's 2048) - large real chunks
    were still being truncated at a boundary sized for a model no longer in use.
  - Three real license-detection gaps: BSD license bodies that never contain the literal word "bsd"
    (so unambiguously-BSD packages like Flask and gorilla-mux came back "unknown"), `LICENSE.rst`
    missing from the checked filename list, and Maven license lookup never following `<parent>` POM
    references.
  - Six real secrets-scanner gaps in placeholder detection: private-key-header suppression,
    generic-credential-assignment false-matching bare property references, missing truncation-
    marker/`"default"` placeholder recognition, and PEM boilerplate with no real key body.
  - A Markdown table-rendering bug in Docs export: a literal backtick in a column name broke out of
    its code span (backslash-escaping a backtick isn't valid inside a Markdown code span) - found by
    Aletheore's own Flash Review reviewing the PR that introduced it, fixed with a properly
    variable-length fence per the CommonMark spec.
  - The `ast_pattern`/tree-sitter segfault documented in 0.9.11 as "3.14-only" was confirmed to also
    reproduce on 3.12 at real scale (Django's ~2,930-file tree) - the docs and `requires-python`
    guard were corrected; the underlying `<3.14` cap from 0.9.11 was never wrong, just its stated
    reason.
- **Performance**: real token-based batching for hosted embedding indexing; local embedding now
  defaults to jina, matching the hosted model; `watch`'s incremental rebuild skips architecture
  analysis and hotspots recomputation on each debounced change (a deliberate trade-off) while still
  carrying the last full analysis forward rather than silently blanking it; prompt-cache hit-rate is
  now surfaced for LLM writing calls.
- **Fixed `watch`'s incremental rebuild also discarding real security findings**, not just the
  architecture-analysis skip above - a correctness bug, not a trade-off.
- **`aletheore_ast_pattern` (MCP tool and CLI) now caps its result count and doesn't crash on an
  unreadable file.**

## 0.9.11 — 2026-09-02

- **Added structural code search: `aletheore query ast-pattern` and the
  `aletheore_ast_pattern` MCP tool.** Find code by shape, not words - a
  raw tree-sitter query against every file of one language, re-parsed
  from disk (not from cached evidence, which never stores a full parse
  tree). Works across all 13 already-supported languages for free,
  since the matching mechanism doesn't depend on which grammar it's
  handed. Capped `requires-python` at `<3.14`: `tree_sitter`'s
  `Query`/`QueryCursor` (the first use of that API in this codebase)
  segfaults reliably on Python 3.14 once enough real files/matches
  accumulate for the cyclic garbage collector to touch the resulting
  object graph - reproduced directly against this project's own
  116-file source tree, confirmed absent on 3.12. Not fixable at the
  Python level; every other feature is unaffected.
- **Added `aletheore_get_blast_radius`, an MCP tool for coding agents**:
  one call returns a file's full transitive dependent set (a real BFS,
  not a single hop) plus, given a symbol name, which of its direct
  dependents actually call that symbol - confirmed against real file
  content, not just an import relationship.
- **The semantic-search index no longer reconnects to disk on every
  query.** `open_index()` previously reopened the LanceDB table on
  every single call, including from a long-lived process like the MCP
  server - now caches the opened handle per index path and refreshes
  it in place. Also added a rank penalty for barrel/re-export files
  (`packages/*/src/index.ts`-shaped files that import a large slice of
  a repo while adding little of their own), so they no longer
  outrank the real implementation they merely point at.
- **Fixed a real recursion-depth risk in endpoint detection**:
  Flask/FastAPI route extraction walked the parse tree recursively,
  risking a `RecursionError` on a deeply nested real file; now
  iterative, matching the scanner's own convention elsewhere.
- **Fixed six more real bugs**, found the same way the language-support
  fixes above were - re-verifying already-merged PRs against real
  repositories and real behavior, not trusting their own tests:
  - Kotlin local functions (declared inside another function's body)
    were incorrectly reported as public - Kotlin can't even attach a
    visibility modifier to one, so every local function fell through
    to the "no modifier means public" default. Every other supported
    language already excluded nested-in-function declarations from
    this same check; Kotlin's own visibility check never got the
    same guard when Kotlin support shipped.
  - A Rust `use` statement's nested-wildcard form
    (`use foo::{bar::*, Baz};`) was silently dropped from import
    resolution - the existing fix for nested scoped/aliased `use`
    groups was one tree-sitter node type short of complete.
  - A Ruby constant declared inside a conditional or
    `begin`/`rescue` block one or more levels below its enclosing
    class/module body (a `RUBY_VERSION` guard, a defensive fallback)
    was missed - exactly as idiomatic a class-body constant as the
    unwrapped case.
  - `requirements.txt` dependency lines without an exact `==` pin (a
    bare `requests`, or `requests>=2.0`) were silently dropped from
    both vulnerability scanning and license checking by a
    hand-rolled parser that only recognized exact pins - now reuses
    the project's own already-correct PEP 508 parser instead of a
    second, independently drifting implementation of the same
    grammar.
  - A secret-detection check for a credential assigned via
    bracket-subscript (`os.environ["API_KEY"] = "..."`,
    `config["SECRET"] = "..."`) was missing - only the equally
    common quoted-key form was covered.
  - A dependency-license check's own abandoned-thread timeout fix
    introduced a real race: a worker thread left running past the
    wall-clock timeout could still write to a shared cache dict while
    the main thread was serializing it, occasionally raising instead
    of degrading gracefully as intended. A lock now guards both sides.
  - An OpenAI-compatible adapter's reserved-token-budget release only
    fired from an exception handler - a 200 response with no `usage`
    field (a real shape from some gateways/proxies) hit neither the
    success nor the failure path, leaving the reservation stuck
    against zero real usage.

## 0.9.10 — 2026-08-31

- **Added Kotlin and Swift as fully supported scanner languages** (13
  languages total, up from 11). `.kt`/`.kts` and Swift source now parse
  into the same dependency graph, endpoint map, license scan, and
  vulnerability scan as every other language.
- **Fixed six real dead-code false-positive classes**, found by
  re-validating the new languages against real repositories rather than
  trusting the initial PRs' own tests: JVM test files and Android
  manifest/Hilt-Dagger DI wiring weren't recognized as reachable entry
  points; Swift files in the same build target implicitly see each
  other with no import, and a `Package.swift` string-interpolation
  pattern was silently truncating manifest parsing and merging distinct
  targets into one; Kotlin top-level functions and top-level `val`/`var`
  declarations were never resolved as import targets, only
  classes/interfaces/objects; Kotlin files in the same package
  implicitly see each other's declarations with no import, same as
  Java.
- **Capped dependency-license fetches to a real wall-clock timeout**, so
  one slow registry lookup can no longer stall an entire scan.
- **Deterministic symbol attribution for secrets findings** — CLI
  secrets findings now cite the exact enclosing symbol via the same
  evidence-resolution path used elsewhere, instead of leaving
  attribution to best-effort heuristics.

## 0.9.9 — 2026-08-29

- **Strengthened the CLI's free-tier install nudge, and added a support
  contact.** `scan`/`audit`'s prompt to install the GitHub App for free
  PR reviews used to lead with a hedge ("globally rate-limited and
  subject to availability") right at the call to action, and was styled
  fully dim - easy to skim past at the exact moment a real run had just
  demonstrated value. Reframed to lead with the value prop and a bold
  install link; the honest rate-limit disclosure is kept, just moved to
  a smaller trailing line rather than dropped. Also added a
  `support@aletheore.com` line to the banner shown on every bare
  `aletheore` invocation - previously the only in-CLI pointer for a bug
  report or suggestion was the GitHub repo link.

## 0.9.8 — 2026-08-28

- **Bounded the Java/C# scanner pre-pass's peak memory** (audit finding
  15). `java_pre_parsed`/`csharp_pre_parsed` used to hold every `.java`/
  `.cs` file's parsed tree-sitter `Tree` simultaneously once the source-
  root pre-pass finished, before the main loop had consumed any of them -
  trees run roughly 37x their source size, and the hosted scan-worker
  containers are capped at 1GB, so a large enough Java/C# repo could
  OOM-crash the whole scan right there, before any partial result
  exists to fall back to. Removed the cache entirely instead of shrinking
  its retention window: each file's tree now falls out of scope at the
  end of its own pre-pass iteration, and the main loop re-parses each
  file from scratch. Trades doubled tree-sitter parse CPU for never
  holding more than about one file's tree in memory at a time - measured
  directly on a 600-file synthetic Java repo: peak boundary memory
  dropped from ~406MB to ~3.3MB.
- **Fixed 8 real scanner import/endpoint-resolution bugs**, each
  independently reproduced against the real tree-sitter grammar before
  fixing: Rust `pub use` re-exports extracted the literal word `"pub"`
  instead of the real path; Rust nested `use` group items (`use
  std::{fmt, io::{self, Write}}`) below the first brace level were
  dropped; PHP grouped `use Foo\Bar\{ClassA, ClassB}` statements were
  skipped entirely; PHP `use Foo\Bar as Baz` aliases produced a phantom
  duplicate entry; Java `import static a.b.C.*` misparsed as a directory
  import; TypeScript `import foo = require('./foo')` (import-equals)
  silently produced zero imports; Django's `urlpatterns += [...]` routes
  were never extracted (only plain `=` assignment was); and Python/JS/TS
  files that imported themselves could defeat dead-code detection's
  unreachable-file check, unlike the other 7 language branches which
  already guarded against it.
- **Fixed the endpoint cache reusing a stale composed path across an
  incremental scan** when only a *different* file's `include_router(...,
  prefix=...)` call changed, not the router-defining file itself - a
  common FastAPI pattern (router defined in one file, mounted with a
  prefix in another) that silently corrupted endpoint evidence on every
  subsequent push/PR scan of the affected repo until the router file
  changed for an unrelated reason.
- **Fixed `OpenAICompatibleAdapter.invoke()`** (the tool-calling agent
  loop `aletheore audit`'s reasoning phase uses) never passing
  `extra_body` to the API, unlike `simple_completion()` - `gpt-5.6-luna`
  rejects function tools unless `reasoning_effort` is explicitly
  `"none"`, so any audit run routed to Luna crashed on its very first
  LLM call.
- **`aletheore_search`'s MCP result is now bounded by total character
  size, not just match count.** `_SEARCH_MATCH_CAP` bounded how many
  matches came back, but nothing bounded their combined size - 200
  matches of long lines (a minified bundle, a generated file, a single
  huge JSON line) could produce a result an MCP client rejects for
  exceeding its own size limit. Two independent guards: a per-line
  truncation and a total character budget that stops the search early
  and flags `truncated: true`, reusing the existing truncation signal.
- **Sharpened the MCP server's vocabulary guidance and documented two
  tools' actual parameter shapes**, both verified with real A/B subagent
  runs. `aletheore_search` (literal/regex) needed the same explicit
  sequencing guidance the semantic tools already had - a paraphrased
  query matches nothing at all there, not just "scores lower."
  `aletheore_symbol_source` and `aletheore_find_evidence_for_endpoint`'s
  docstrings never stated they take two separate arguments, not a single
  combined string - agents were burning 3-4 calls guessing the shape.
  Verified: a task that previously took 15-23 tool calls with 3
  parameter errors dropped to 13 calls with zero.

## 0.9.7 — 2026-08-28

- **The Anthropic adapter now retries transient errors** (auth hiccups,
  rate limits, connection drops, timeouts, 5xx) up to 3x with backoff,
  same as the OpenAI-compatible adapter already did - previously a
  transient error killed the whole `aletheore audit` run instantly instead
  of quietly recovering. Found by a second Claude session auditing the
  adapters for the same sibling-parity gap already found and fixed
  elsewhere this project. CLI-only (`aletheore audit` with an Anthropic
  key); no hosted-service exposure.
- **Import edges now carry an optional confidence tag** when their
  resolution wasn't a single deterministic outcome - `"inferred"` for a
  source-root/namespace-prefix/PSR-4-prefix tiebreak among genuinely
  multiple real candidates (Python, Java, PHP), `"ambiguous"` for a C#
  type-reference edge kept despite more than one file declaring that type
  name, which previously was **dropped silently** instead. Adapted from
  researching a competitor's own graph schema, then adjusted for
  Aletheore's token-cost constraints: omitted entirely for the common
  exact-resolution case and for the six languages whose resolvers are
  never ambiguous at all (js/ts, go, rust, ruby, c/cpp), so this costs
  nothing in evidence-packet size for the large majority of edges.
  Benchmarked against real, pinned per-language corpora - on the real
  AutoMapper (C#) corpus, 738 type-reference edges that used to vanish
  silently are now kept and honestly flagged. An ambiguous edge is
  excluded from the static wiki diagrams (a diagram reads as fact, a
  stronger claim than an uncertain edge should make) but shown dimmed
  and dashed in the CLI's own interactive dependency graph, matching how
  the competitor's own visualization handles lower-confidence edges.
  Also fixed a real correctness bug found while wiring this up: Java's
  multi-source-root tiebreak picked whichever root came first in raw
  filesystem walk order (not stable across runs/platforms) instead of a
  sorted, deterministic order like Python's roots already used.
  AIR schema bumped 0.4.0 → 0.5.0 (see `docs/AIR-SCHEMA.md`).
- **The MCP server now sends real getting-started guidance in the
  connection handshake itself** (`instructions`, not a resource an agent
  has to separately fetch) - covers the scan → index → search/answer
  ordering, that scan/index report live progress rather than hanging
  silently, and a benchmark-grounded note that phrasing a semantic
  question in the codebase's own vocabulary measurably beats a
  paraphrase (several corpora scored under 35% top-1 accuracy on
  vocabulary-avoiding phrasing in Aletheore's own published benchmark,
  recovering 20-47 points in the project's own terms).

## 0.9.6 — 2026-08-27

- **Parallel-parse worker count is now capped to the real available CPU
  quota, not raw `os.cpu_count()`.** In a CPU-limited container (CI runner,
  Docker `--cpus`, a Kubernetes pod), `os.cpu_count()` reports the host's
  total core count, not what the container is actually allotted, so the
  0.9.5 parallel-parse feature could over-spawn workers and thrash rather
  than speed anything up. `_available_parallelism()` now takes the minimum
  of `os.cpu_count()`, a cgroup v1/v2 CPU quota read, and
  `os.sched_getaffinity(0)` where available, overridable via
  `ALETHEORE_PARALLEL_PARSE_JOBS`. Verified against real Docker containers
  across quota/affinity combinations, and against a real CI runner failure
  this surfaced (a 4-affinity-core runner reporting 8 via `os.cpu_count()`).
- **The hosted scan-worker can now opt out of parallel parsing entirely**
  via `ALETHEORE_DISABLE_PARALLEL_PARSE`, set automatically on Aletheore's
  own memory-constrained hosted infrastructure without changing the default
  for local CLI users.
- **`aletheore index`'s local embedding setup no longer dead-ends** when
  Ollama is running but the embedding model isn't pulled yet. It now
  auto-pulls the model and shows real setup steps instead of a bare
  connection error.
- **FastAPI endpoint mapping no longer misses `include_router` calls that
  reference a router by module attribute** (`include_router(users.router,
  prefix="/users")`), only bare identifiers before. Confirmed this
  previously produced a real, reachable endpoint's path with its mount
  prefix silently dropped.
- **`git_intel`'s incrementally-synced `recent_commits` ordering was
  inverted** for every caller that feeds commits in real `git log` order
  (newest first): `fold()` iterated forward while building the list with
  `insert(0, ...)`, so the truncation after a busy file's 10-commit cap
  kept the oldest commits and dropped the genuinely recent ones. Anything
  reading `recent_commits[0]` as "the latest commit" (hosted health-check
  correlation, likely-owner inference) was pointing at stale data on
  high-churn files. Fixed by reversing the iteration order; four affected
  test fixtures (three built oldest-first, the mirror image of real git log
  output, which had been masking the bug) corrected to match reality.

## 0.9.5 — 2026-08-27

- **`aletheore scan` is up to 4.5x faster on large repos** — real, measured,
  not projected. Two separate fixes, discovered by profiling a real ~4-minute
  scan of ERPNext (~1M LOC) rather than guessing where the time went:
  - **Parsing is now parallelized** (`ProcessPoolExecutor`, one process per
    core) — `build_module_graph`'s tree-sitter parsing held the GIL under
    threading, so this needed real multiprocessing, with each worker
    returning plain dicts/lists since `Tree`/`Node` objects aren't picklable.
    Measured on ERPNext: parsing itself went from 10.47s to 7.18s (~30%
    faster) — real, but a small piece of the total.
  - **Dead-code detection's dotted-string reference check was the actual
    bottleneck** — 77% of total scan wall-clock, invisible until profiled.
    The old check compiled a fresh regex per unreachable-module candidate
    and scanned every other file's full source for it —
    O(candidates × files × avg file length). Replaced with a single-pass
    dotted-string token index (O(total source size) to build, O(1) per
    candidate lookup after) — same matching semantics, verified via parity
    tests against a deliberately naive reimplementation of the original
    algorithm, plus exact set-equality on real ERPNext output (not just
    matching counts).
  - Combined, real end-to-end effect on the same pinned ERPNext checkout:
    **236.02s → 52.41s total wall-clock scan time**, confirmed by actually
    running it before and after, not estimated.
  - A pre-release audit of this same rewrite caught and fixed a real
    correctness regression before it shipped: the new index treated the
    full captured quoted-string token as always boundary-valid, but the
    original per-candidate regex only accepted a `.` or a closing quote as
    the terminating boundary — a quoted string like `"pkg.mod completed
    successfully"` wrongly registered `pkg.mod` as referenced, which could
    silently "rescue" a genuinely dead module from being reported. Fixed
    (only the closing-quote case counts now); parity tests extended to
    cover this exact shape.
- **Secret scanner missed the single most common hardcoded-credential
  shape: a quoted key in JSON/YAML/dict-literal config** —
  `{"API_KEY": "sk-..."}`, `{'password': '...'}`, a docker-compose
  `environment:` block, a `terraform.tfvars` value. The keyword's own
  closing quote sat between it and the `:`/`=` separator, which the
  pattern's boundary classes couldn't skip over — completely invisible,
  not a partial miss. Same audit that caught the dead-code regression
  above, found by systematically checking other boundary-condition regexes
  in the codebase for the same class of gap. Fixed: left-boundary class now
  includes quote characters, an optional quote is consumed after the
  keyword, and `}`/`]` were added to the right-boundary lookahead alongside
  the existing whitespace/end-of-line/`,#;)` set.

## 0.9.4 — 2026-08-26

- **Fixed three real secret-scanner false positives**, all the same root
  shape: a value that should read as an obvious placeholder only got that
  treatment when it also lived at a path containing
  "test"/"example"/"fixture"/"mock" - contradicting the scanner's own
  stated intent that marker words are recognized "independent of where the
  file lives."
  - AWS's own documented example key (`AKIAIOSFODNN7EXAMPLE`) wasn't
    recognized outside a test-ish path - a student README pasting AWS's
    setup-docs example key verbatim would have triggered a false "new
    secret" PR comment.
  - A hand-typed or padded-out fake value built from a repeated unit (e.g.
    `abcdefghij1234567890` doubled) now gets caught by a new
    zlib-compression-ratio check - real credential generators don't
    produce repeated substrings, so a value that compresses well below its
    own length is an unambiguous signal on its own. Threshold picked
    empirically against 1,000 real random secrets.
  - Stripe's own published test key
    (`sk_test_4eC39HqLyjWDarjtT1zdp7dc`, from their docs) is now
    recognized directly via a small, exact-match known-vendor-values set.

## 0.9.3 — 2026-08-26

- **Fixed a real, silent TOON encoding/decoding bug**: certain nested-list
  shapes (a list value sitting alongside non-list siblings in the same
  array) encoded cleanly but then failed to decode - `to_toon()` now
  round-trip-verifies its own output before returning, so this class of
  corruption raises `ToonEncodingError` at write time instead of silently
  writing a broken `.aletheore/air.toon` that only fails later, confusingly,
  when `audit` tries to read it. Every call site (`write_evidence`, the MCP
  server, the managed-audit client, `query`'s TOON output, both coding-agent
  adapters) now degrades cleanly on a TOON failure instead of crashing.
  Also fixes a separate bug where `ToonDecodeError` isn't an `OSError`, so a
  malformed evidence file crashed the coding-agent adapters with a raw
  traceback instead of a clean error. Covered by a new seeded fuzz test
  (3,000 random nested shapes) alongside the targeted regression tests.
- Bumped the `anthropic` dependency floor to `>=0.40,<2.0`.

## 0.9.2 — 2026-08-25

- **`scan` and `audit` now point free-tier users at the GitHub App** after a
  successful run - a single line noting that Aletheore also does free,
  evidence-grounded PR reviews, with the install link. Only shown on
  success, and lives in the top-level command bodies rather than the
  shared scan helper, so it can't repeat on every cycle of `watch`'s
  internal re-scanning.
- **Corrected "during early access" framing on the pricing page.** Free AI
  PR reviews are routed across multiple providers' free tiers rather than
  depending on any single company's quota, so the real constraint is
  rate limits under load, not a fixed expiration date - the copy
  previously implied a countdown that isn't actually there.

## 0.9.1 — 2026-08-24

- **Three endpoint-mapping scoping bugs, all affecting the accuracy of "what's
  reachable" for a security review.** A router variable named inside an
  unrelated function (the idiomatic FastAPI name `router` reused in a
  factory) could silently overwrite the real module-level router's prefix.
  Two different files' routers both named `router` (also idiomatic) could
  cross-contaminate each other's mount prefixes, producing phantom endpoint
  entries. And a router mounted with `include_router(router)` (no explicit
  `prefix=`) had its own unprefixed endpoint dropped entirely whenever that
  same router also had a prefixed mount elsewhere - a real, reachable,
  unauthenticated-by-default endpoint invisible to the map.
- **Secret scanner missed dotted-attribute credential assignments** -
  `self.PASSWORD = ...`, `cfg.API_KEY = ...` - one of the most common
  hardcoded-credential shapes in object-oriented code, invisible because
  `.` wasn't in the scanner's left-boundary character class.
- **Schema mapper silently corrupted on ordinary SQL comments.** An inline
  `-- comment` inside a `CREATE TABLE` column list fused the following real
  column into a bogus one and dropped it with no trace; a stray `(` inside a
  comment could merge two tables into one and drop the second entirely; a
  `;` inside a `/* */` block comment ended a statement early.
- **Three crash bugs fixed**: one invalid UTF-8 byte anywhere in a repo
  aborted the entire scan; a chunk found by both retrievers in search's RRF
  fusion could lose its score entirely and crash `aletheore_answer` with a
  `TypeError`; AIRview's non-scanned-file wiki fallback called a function
  never imported into that module, a guaranteed `NameError` on every use
  that a bare `except` was silently swallowing.
- **Architecture clustering no longer counts test files toward
  subsystems.** A repo whose dependency graph is mostly test files (one
  real corpus was 82% by node count) fragmented into hundreds of
  near-singleton "subsystems" instead of a handful of meaningful ones -
  same fix already applied to retrieval, now shared with clustering too.
- **Local search index now detects an embedder swap even when vector
  dimensions match.** Two different embedding models can both produce
  768-dimension vectors from unrelated vector spaces; an index built under
  one and searched under the other passed the existing dimension check
  silently and returned coherent-looking but wrong rankings, with no error.
- **Three retrieval-quality regressions fixed**: a `.NET`-suffix test-path
  exclusion matched ordinary words ending in "tests" (`Contests`,
  `Protests`); the "in C" language-detection pattern matched inside
  `in C++`/`in C#` too; a Java/C# demotion rule kept demoting
  interface-plus-abstract-class files even though its own stated intent was
  "no concrete class alongside its interface."
- **Fixed an unpinned, marker-qualified dependency (e.g.
  `typing_extensions; python_version < "3.10"`) being silently dropped**
  from CVE scanning, license checking, and unused-dependency detection - a
  regression against an earlier fix's own stated intent.
- **Fixed the module-overview chunk boundary** using the textually-first
  symbol instead of the actually-first-by-line-number one - a class
  declared before a repo's first function had its entire body swallowed
  into the overview chunk, duplicating content already indexed separately.
- **`aletheore audit --no-map-schema` was parsed but never forwarded** to
  either call site, so it was completely inert despite being documented and
  already working on `aletheore scan`.
- **`aletheore login`'s whoami check no longer crashes on a malformed
  response body** (captive portal, misconfigured proxy, CDN error page) -
  it now degrades to "unknown" like every other failure mode instead of
  raising an uncaught `JSONDecodeError`.
- **The audit sponsor panel no longer claims nothing left the machine** on
  a run that actually sent evidence to a third-party API (with consent) or
  used an already-authenticated local adapter - it previously printed
  unconditionally, contradicting the consent prompt shown moments earlier
  in the same run.
- **`aletheore healthcheck` no longer exits 0 with no summary when every
  endpoint is unreachable** - a completely-down target looked identical to
  a healthy one to any script or CI job checking the exit code.
- **Bare `aletheore` invocation now surfaces an available update**,
  matching what `aletheore status` already showed - silent when already up
  to date or when the check fails, so nothing changes for anyone who
  doesn't need to see it.
- **`mcp-install` prints a copyable `claude mcp add` command for Claude
  Code** targets, and no longer prints setup guidance for targets it didn't
  actually configure (PyCharm/Codex notes shown regardless of `--target`).
  `aletheore login` also now tells you when a saved token already exists
  before replacing it, and `query --help`'s "one of the 23 query kinds"
  count is computed dynamically instead of the stale hardcoded number
  (there are 24, and counting).
- **Perf: Java/C# pre-parsed trees no longer stay pinned in memory for the
  whole scan.** Both languages need a whole-repo pre-pass before the main
  loop can infer a source root; the cache holding those parses now releases
  each entry as soon as the main loop consumes it, instead of holding all
  of them until the entire scan (every file, every language) finishes.

## 0.9.0 — 2026-08-21

- **CLI now tells you when the first scan or index will be slower.** A first
  run (no cached evidence yet) takes longer than an incremental one - the CLI
  says so up front instead of leaving you wondering if it's stuck.
- **Fixed dead-code false positives on RQ-style string-dispatched entry points
  and pytest's `conftest.py`.** Code invoked via `queue.enqueue("module.func",
  ...)` or reached only through pytest's filename-based auto-discovery was
  invisible to static import analysis and got flagged as unreachable.
- **`aletheore_ownership` (MCP) can now be scoped to a single file** -
  previously repo-wide only, even though the underlying query already
  supported a per-file target.
- **Fixed a secrets-detection gap**: newer Google AI Studio API keys
  (containing a literal `.`) were silently dropped instead of flagged,
  because the value pattern's character class didn't include it.
- **`aletheore_answer` (MCP) now correctly honors withheld external-
  transmission consent** - it previously ignored the operator's decision on
  this one tool and could send content to a hosted endpoint regardless.
- **Fixed a rare embedding-batch duplication bug**: when a hosted embedding
  call failed on the very first batch of a run, the local fallback could
  double-embed that batch, silently misaligning the search index for an
  unknown subset of chunks.

## 0.8.13 — 2026-08-19

- **License changed from Apache 2.0 to the [PolyForm Noncommercial License
  1.0.0](LICENSE).** Aletheore remains free for personal, noncommercial use -
  individual developers, research, hobby projects, evaluation. Using it for or
  within a company or other organization (including as internal tooling at a
  company you work for) is a commercial use and requires a separate commercial
  license. This is not retroactive: anyone who obtained a copy under the prior
  Apache 2.0 license (every release through 0.8.12, and any clone or fork made
  before this change) keeps their Apache 2.0 rights for that copy. Only new
  releases and new distributions from this point forward are under the new
  terms. See the [Licensing](README.md#licensing) section of the README.
- **Removed the CLI's anonymous usage ping.** Every completed scan used to send a single
  fire-and-forget event (`scan` + a random per-machine ID, respecting `DO_NOT_TRACK`/
  `ALETHEORE_TELEMETRY_DISABLED`) to a hosted endpoint - it carried no repo name, code, or account
  info, but any HTTP request necessarily carries the caller's IP, and the endpoint itself was
  unauthenticated (the CLI has no account to authenticate with), making it the single most exposed
  write path in the hosted service. Removed end to end: nothing is sent, no flag needed. Adoption
  is now tracked from public PyPI download stats instead.

## 0.8.12 — 2026-08-15

- **C# repositories had almost no dependency graph, because C# does not need
  imports.** Measured on `AutoMapper/AutoMapper`: 512 `.cs` files, 11 of them
  (2%) with any recorded dependency, 187 edges, and community detection
  returning **474 clusters for 513 modules** — one per file, which makes the
  generated wiki's subsystem pages meaningless and leaves `rank_files_by_importance`
  with no in-degree signal. This was not a parsing bug: the `using` resolver is
  correct, 507 of 512 files declare a namespace, and all 74 internal `using`
  directives resolve. The cause is that **419 of 512 files contain no `using` at
  all** — a type in the same namespace needs no import, and AutoMapper puts most
  of its files in `namespace AutoMapper`. There was nothing to parse; the
  dependency lives in the body, where a type is named. Edges are now also derived
  from type references: a type declared in exactly one file in the repository and
  named as a whole word in another. Deliberately conservative, because a false
  edge invents a relationship the wiki then explains — ambiguous names contribute
  nothing, names under four characters are ignored, a file's own types are
  excluded, and edges are capped at 40 per file. Result on AutoMapper: **2% → 77%**
  of files with dependencies, 187 → **2,140** edges, 0.36 → **4.18** edges per
  module (flask is 3.80), clusters **474 → 120**, and the top of the importance
  ranking becomes `MapperConfiguration.cs` and `Mapper.cs` — the actual core.
  Scan cost is +1.6s on 513 files. Downstream on the comprehension benchmark:
  subsystems 473 → 119, generation output tokens 2.56M → 1.15M (~55% cheaper),
  and file-page selection improves from 59% to 40% test/spec files. The judged
  comprehension score itself is flat (+0.04, p=0.88) — this ships for the graph,
  the cost and the ranking, not for the score. No other language is affected:
  the change is inside the C# branch of the extractor.

## 0.8.11 — 2026-08-13

- **A question naming a language was answered in a different one.** In a polyglot
  repository the same concept is implemented once per language — `apache/thrift` defines
  `TBinaryProtocol` in C++, Java, Python, Ruby, PHP, Go and C# — so "where is
  TBinaryProtocol implemented in the C++ library" has one correct answer and six
  near-identical wrong ones. `search_index` already accepted a `language` pre-filter that
  resolves this, but nothing ever populated it, so the language named in the question
  competed only as ordinary text. Measured on thrift: five of six cross-language failures
  returned a different language's file entirely, C++ missing all three of its questions.
  The language named in a query is now detected and passed to that filter — cross-language
  top-3 60.0% → 73.3% and top-5 60.0% → **93.3%**, general-regime top-5 40.0% → 53.3%.
  Detection is deliberately conservative, because a wrong pre-filter removes the correct
  answer from the candidate pool rather than merely ranking it lower: an unambiguous name
  (`golang`, `typescript`, `c++`) matches alone, while a name that is also ordinary English
  or a prefix of another language (`go`, `c`, `java` inside `javascript`) needs a cue such
  as "library" or "in Go", and a query naming two languages is declined. Across the 356
  single-language benchmark questions it fires on two, both in `pallets/flask` naming
  Python, and flask's results are byte-identical to three decimal places of MRR.

## 0.8.10 — 2026-08-13

- **A file mixing an interface with its own concrete implementation was demoted wholesale
  on the strength of the interface alone.** `_is_declaration_only_file` flagged an entire
  Java or C# file as pure contract if it contained an `interface` line anywhere, with no
  check for whether real implementation sat alongside it — AutoMapper's `Mapper.cs` and
  `Configuration/MapperConfiguration.cs` each pair a small interface with the actual
  concrete class, and gson's `internal/bind/TypeAdapters.java` trips the same rule on one
  interface nested 900 lines deep inside an otherwise fully-implemented registry class. Now
  a file is declaration-only only if it has no concrete class alongside the interface, and,
  separately, an embedded interface's own chunk carries the demotion on its own terms even
  in a file the file-level check no longer flags — the two AutoMapper files above still
  correctly demote their one interface-shaped chunk apiece. Measured on all 12 benchmark
  corpora, both regimes, master ef3b137, re-scanned and re-indexed from scratch: 10 of 12
  are byte-identical, both regimes — no PHP, Go, Rust, Python, Ruby, TypeScript, JavaScript,
  C or C++ side effects. AutoMapper top-3 gains 6.7 points (13.3% → 20.0%) with top-5 fully
  recovered to baseline (26.7% → 33.3%) and nothing else moved, while gson top-3 gives back
  the same 6.7 points (73.3% → 66.7%) it had gained from the same underlying misclassification
  bug — not a defect in this fix: `TypeAdapters.java` is a genuine registry of real
  `TypeAdapter` implementations, not a misclassified interface, and now legitimately competes
  with `TypeAdapter.java` on lexical/topical grounds the same way Slim's PHP siblings already
  do. That's the open follow-up — a separate, already-scoped near-duplicate-crowding problem
  with its own baseline, not a next step on this branch.

## 0.8.9 — 2026-08-13

- **.NET test projects were being indexed as implementation.** `_is_test_path` matched only
  the exact lowercase segments `tests`, `test`, `spec`, `__tests__` and `testing`, so .NET's
  universal conventions — `src/UnitTests/`, `AutoMapper.DI.Tests/`, `IntegrationTests/` —
  were never excluded, and neither was any Java or C# project following the same naming.
  Measured on `AutoMapper/AutoMapper`: every one of 15 location questions returned
  `src/UnitTests/` files ahead of the implementation, for **0.0% top-1**. Matching is now
  case-insensitive and also covers a segment ending in `tests` or `.test`, which lifts
  AutoMapper to 6.7% top-1 and 33.3% top-5 with no change to any other corpus. Deliberately
  matched on the plural: a `test` suffix would swallow ordinary words like `latest`.

## 0.8.8 — 2026-08-13

- **Java visibility ignored Java's own access modifiers.** `is_public` was computed as
  `not _is_nested_in_function(node)` — a fair proxy for Python, which has no access
  modifiers, but simply wrong for Java, which states visibility in a `modifiers` node.
  `docs_reference.py` filters the generated API reference on that flag, so every `private`
  and `protected` Java method was being published as public API. Now read from the
  modifiers, with the absent-modifier case handled correctly: a member of an interface or
  annotation type carries no `modifiers` node at all and is implicitly public by Java's
  rules, so treating "no `public` keyword" as private would have hidden `google/gson`'s
  `TypeAdapterFactory.create` — a worse error than the one being fixed. Measured on
  `google/gson`: 69% of extracted symbols are public, where previously 100% were reported
  as such. Retrieval is unchanged on all eight benchmark corpora — this fixes generated
  documentation, not search.

## 0.8.7 — 2026-08-13

- **A FastAPI router mounted at more than one prefix silently lost one of its mount points.**
  `include_router(router, prefix="/api")` in one place and `include_router(router,
  prefix="/admin")` in another are both real, independently reachable mount points for every
  route on that router — but `_extract_flask_fastapi_routes` chained the two prefixes onto a
  single path instead of emitting one endpoint per mount, producing a single wrong compound
  path (`/api/admin/...`) and dropping the other mount's endpoint entirely. Each mount prefix
  now composes independently with the router's own constructor prefix into its own endpoint.
  Caught by Aletheore's own Flash review, running on `gpt-5.6-luna`, on the PR that introduced
  the surrounding prefix-composition logic (#230) — verified against the real code before
  fixing, not taken on faith.

## 0.8.6 — 2026-08-13

- **Documentation, demos and benchmarks competed with the library for answer slots.** Asked
  where something is implemented, retrieval returned the docs site that describes it or the
  benchmark that times it. Measured across eight corpora: `colinhacks/zod` spent 28% of its
  top-5 slots outside `packages/zod` and `google/gson` 21% outside `gson/src/main`
  (`proto/`, `metrics/`, `extras/`), against 0-7% for single-module repositories. Files under
  a documentation, example, demo or benchmark directory are now demoted — a rank penalty, not
  an exclusion, so an `examples/` directory is still reachable when it is the only match, the
  same treatment interfaces already get. `google/gson` top-1 33.3% → 40.0%, top-5 66.7% →
  80.0%; `pallets/flask` top-1 68.8% → 71.9%. No corpus regressed on any metric; across all
  137 questions top-1 44.5% → 46.0% and top-5 73.7% → 75.2%.

- **Dependency, secret and endpoint scanning missed real findings** (#230, released here — it
  carried no changelog entry of its own). `_parse_pep508_dependency` silently dropped any
  dependency using a compound PEP 440 range (`>=X,<Y`), the `~=` operator, or no version at
  all — on this repository's own `pyproject.toml`, 15 of 17 runtime dependencies were
  invisible to CVE scanning, licence checking and unused-dependency detection alike, since
  all three share that parser. `_extract_javascript` matched only ES `import`, so CommonJS
  `require()`, re-export barrels and dynamic `import()` were invisible to the dependency
  graph, producing false dead-code positives. `generic_credential_assignment` required a
  quoted value, missing unquoted `.env`, docker-compose, shell-export and YAML assignments,
  and scanned each line with `search()` rather than `finditer()`, so a second match on the
  same line was dropped; ASIA session tokens and `github_pat_` fine-grained PATs are now
  covered. `_extract_flask_fastapi_routes` never composed `APIRouter(prefix=...)` or
  `include_router(..., prefix=...)` into the extracted path, so FastAPI's standard
  multi-file layout produced systematically prefix-less routes with no signal anything was
  missing.

## 0.8.5 — 2026-08-13

- **The `[file]` context was spent on every symbol, and mostly diluted them.** It exists to
  break ties between near-identical chunks, but it was attached to every symbol in a file
  whether or not that symbol had a tie to break — so the same sentence was repeated across
  every chunk of the file, and each symbol's own text carried proportionally less weight.
  It now goes only to symbols whose name is declared in more than one file, which is the
  collision it was built for: `serde` declares `deserialize` in 57 files, `slimphp/Slim`
  declares `__invoke` in four. Measured across four corpora and 77 questions, against 0.8.4:
  `pallets/flask` top-1 65.6% → 68.8%, `serde-rs/serde` top-1 46.7% → 53.3%,
  `gin-gonic/gin` top-3 93.3% → 100%, `slimphp/Slim` top-5 60.0% → 66.7%. No corpus
  regressed on any metric; total top-1 across all 77 questions rose 57.1% → 59.7% and MRR
  improved on all four.

- **`aletheore --version` and `aletheore status` reported 0.7.2 on every 0.8.x release.**
  Both read `importlib.metadata.version("aletheore")`, which comes from
  `src/pyproject.toml`, and that file was never bumped past 0.7.2 while `__version__` moved
  to 0.8.4 — so the metadata version and the declared version had drifted five releases
  apart. It also meant no 0.8.x artefact could be published at all, since 0.7.2 was already
  taken on PyPI, which is why `pip install aletheore==0.8.0` does not work today. Both are
  now 0.8.5, and a test asserts they cannot drift again.

## 0.8.4 — 2026-08-13

- **A header-less file lost retrieval ties it should have won.** `slimphp/Slim`'s
  `CallableResolver.php` — the correct answer to "how is a callable given as a string turned
  into something invokable?" — goes straight from `declare(strict_types=1)` to `namespace` to
  `use`, with no header comment at all, while its four lexical competitors (`__invoke` methods
  in sibling files, matching "invokable" on "`__invoke`") all sit in files with a header
  docblock. The `[file]` context feature meant to disambiguate near-identical chunks was
  disambiguating backwards: every wrong answer got a hint, the right one got none. Fixed with a
  fallback, used only when a file has no header comment of its own: the docstring of the class
  or interface the file is named after (PHP/Java/C#/TypeScript's one-type-per-file convention).
  Matched by name against the file's own stem, not "the first symbol in the file," so it can't
  reintroduce the bug the file-header comment logic already guards against (stapling one
  symbol's docstring onto every other symbol in the file).
- Correction to 0.8.3's licence-banner fix: it was real and worth keeping (it was wasting
  embedding budget on 372 chunks), but it was not the cause of PHP's stuck 26.7% top-1 -
  uniform noise across every chunk mostly cancels in relative ranking. This `__invoke`
  collision is the actual cause.

## 0.8.3 — 2026-08-13

- **Licence-banner text was leaking into `[file]` context, actively harming retrieval.**
  `_LEGAL_NOISE` caught licence/copyright lines but not the project banner line that precedes
  them (no legal keyword of its own), and `_file_header_comment` never stripped a trailing
  comment terminator or a leftover bare doc tag. `slimphp/Slim`'s files all open with a banner
  whose `"Slim Framework (https://slimframework.com)"` line survived the filter and whose
  "@api */" line leaked both the tag and the comment closer. Measured: 372 of 455 chunks
  carried a `[file]` context, but only 17 distinct strings across the whole repo - 121 chunks
  shared the identical string, actively diluting every symbol's own body instead of
  disambiguating it. Fixed in three layers: `_LEGAL_NOISE` widened to catch bare
  `@author`/`@package`/`@link`/`@copyright`/`@api` tags and bare URL lines, plus a new
  `_PROJECT_BANNER` regex for "name (https://...)" banners; a trailing comment terminator is
  now stripped unconditionally from any C-style comment line; and, as the durable backstop,
  `build_chunks` now tallies how often each distinct context string recurs across the repo and
  drops any shared by more than `_BOILERPLATE_MIN_REPEAT_COUNT` files, whether or not any regex
  anticipated its shape.

## 0.8.2 — 2026-08-12

- **TypeScript type and interface declarations were never extracted.** `_extract_javascript`
  handled function/class declarations and assigned function expressions, but not
  `type_alias_declaration` or `interface_declaration` - in TypeScript those ARE the public API
  surface, especially for a type-centric library. `colinhacks/zod` has 972 `export type`/
  `export interface` declarations in its core src; 39 files with zero other symbols contained
  210 of them, entirely invisible to the index (`enumUtil.ts`, for example, is entirely type
  declarations inside a namespace). Now extracted into `classes`, the same way Java's and C#'s
  own `interface_declaration` already was - including declarations nested inside a
  `namespace`/`module` body, which zod uses.
- **Declaration-only files (interfaces, `.d.ts`, headers with only prototypes) were crowding
  out implementations in retrieval.** A pure-contract file has rich doc-comments describing
  behaviour with no implementation to dilute them, which makes it unusually attractive to an
  embedder for "how does X work" - measured on `slimphp/Slim`: interfaces were 17 of 72 PHP
  files (24%) and took 18 of 75 top-5 slots (24%), displacing the correct answer on 4 of 6
  misses. Fixed as a demotion, not an exclusion - unlike a test path, an interface is
  legitimately the answer to "where is the contract for X defined?" - via a rank penalty in
  the retriever's reciprocal-rank fusion, detected by path convention (`Interfaces/`,
  `Contracts/`) or per-language content (PHP `interface`, Java/C# `interface`, a Rust `trait`
  with no default bodies, a C/C++ header with only prototypes, a TypeScript file with type/
  interface declarations and no implementation). These two had to ship together: extracting
  TypeScript types without demoting them would have made the crowding-out problem worse.

## 0.8.1 — 2026-08-12

- **Ruby constants were never extracted.** The 0.8.0 module-constants extraction required
  file scope (`is_top_level`), but Ruby constants are idiomatically declared inside a module
  or class body, not at file scope - a real repo scan (`sinatra/sinatra`) found 10 constants
  indented inside module/class bodies and 0 at true top level, so scanning all 147 modules
  yielded a single constant, from a test file. Now accepts a capitalised assignment nested
  directly in a `class`/`module` body (`Sinatra::Base::DROP_BODY_RESPONSES`) in addition to
  true top level; a capitalised assignment inside a `def` body stays excluded as a
  method-local.

## 0.8.0 — 2026-08-12

Scanner coverage across every supported language, plus the retrieval and wiki work that
depends on it. Measured, with the harness and raw results published at
[Aletheore/aletheore-benchmarks](https://github.com/Aletheore/aletheore-benchmarks).

**Three languages had no working dependency graph.** Everything downstream — clustering,
subsystem naming, importance ranking, AIRview, layer violations — consumes that graph, so
their output was structurally wrong while looking normal.

- **CommonJS produced an empty graph.** Only ESM `import` was extracted, never `require()`.
  `expressjs/express` scanned as 141 modules with 0 resolved imports, so community detection
  emitted one cluster per file. Now 125/141 modules, 159 edges, 27 clusters.
- **Rust failed two ways, silently.** `serde-rs/serde` scanned as 208 modules with 0 edges:
  Cargo workspaces were unsupported (only `<repo>/src/lib.rs` was checked), and `mod foo;` —
  how a crate declares its module tree — was not treated as an edge.
- **C#** resolved nothing for flat projects whose namespace comes from `<RootNamespace>`
  with no mirroring directories.
- **JavaScript missed assigned function expressions.** Express defines its whole surface as
  `app.use = function use(fn) {...}`; 102 of its 141 files had no symbols at all.
- **Module-level constants are now extracted in all 11 languages**, not just Python. A file
  can export a public API with no function or class — Flask's `signals.py` is ten
  assignments exporting ten public signals, and was invisible to every consumer of the
  evidence. `symbols.constants` is present on every module.

**Retrieval.** Each symbol chunk now carries its file's header comment, which disambiguates
near-identical symbols in trait-heavy code — serde defines `deserialize` in 57 different
files. Rust top-5 went 60.0% → 73.3%, Python top-3 93.8% → 96.9%. Constants are indexed only
for files that define nothing else, so declaration-only files become findable without
diluting files that already have code.

**Ranking.** File importance now counts symbol size and public-API surface, not just
in-degree — entry points sit at the top of the import tree so almost nothing imports them,
which had `requests`' `api.py` (its entire public API) ranked 17th behind `compat.py`, a
compatibility shim. Symbols shown to a writing model are ordered public-first by source span
rather than concatenated by kind and truncated, which had left Flask's `app.py` showing 15
symbols, all functions, with the `Flask` class itself invisible.

## 0.7.1 — 2026-08-07

- Closed 3 known vulnerabilities (PYSEC-2026-3552/3553/3554) by bumping the `cryptography`
  dependency.
- Round-1 hardening from the internal audit report: local `aletheore audit` now runs the same
  citation-verification path as the hosted managed audit (previously duplicated, now shared via
  `aletheore.citation_verifier`); the git-history secret scan is now watchdog-bounded against
  multi-minute hangs on large histories; a report is now clearly marked when it falls back to raw
  agent output instead of silently presenting it as contract-compliant; a secret finding now
  requires real value-shape evidence (entropy + placeholder markers), not just file path, before
  being downgraded to a likely placeholder; production dependencies now have pinned upper bounds
  and are split from test-only deps.
- Enforced evidence schema-version compatibility on every CLI read path
  (query/index/diff/healthcheck/verify), not just the MCP server — closing the gap left by the
  same fix landing MCP-only in 0.7.0.
- Fixed Flash Review discarding real findings about **deleted code**: a citation landing just past
  a deletion-only hunk's collapsed boundary was rejected before its content could be checked,
  silently turning a true positive into "No issues found."
- Fixed Flash Review repeating the same zero-grounded-findings message twice in one comment.
- Fixed `mcp-install` writing the bare command name `"aletheore"` into every coding-tool config
  instead of an absolute path — silently broken whenever the launching tool's subprocess PATH
  doesn't include wherever `aletheore` was actually installed (the common case for a
  pip-installed-in-a-venv install launched by a GUI coding tool). Now resolves to the exact
  install that ran `mcp-install`.
- Three hosted-audit hardening fixes: a fail-closed collaborator permission check before running a
  triggered audit, credential stripping on reused checkouts, and Docker socket isolation via a
  narrow-purpose sidecar (verified live against production).
- Reworked the AIRview diagram zoom into a real pan/zoom toolbar, and polished the hosted
  dashboard, pricing, and developers pages.
- Routine dependency updates: GitHub Actions runners, `rq`, `psycopg`, `tree-sitter`, `typer`,
  `pytest`, `pytest-asyncio`, `cspell`, `prettier`, `markdownlint-cli2`.

## 0.7.0 — 2026-07-31

- Added **Regression Fencing**: flags a changed function signature when a real caller wasn't
  updated in the same PR, distinguishing a genuinely breaking change from an additive,
  backward-compatible one (e.g. a new required parameter vs. a new optional one with a default).
  Posts a signed Check Run a repo can require in branch protection.
- Systematic audit of the grounding system across Flash Review, AIRview, and the Managed Audit
  report: citations in the Managed Audit report are now verified against real evidence before
  signing (previously prompt-based only); every grounding rejection is now logged with its
  file:line and reason instead of failing silently; AIRview no longer deletes an entire
  subsystem over one unverified sentence (retries once, then keeps the deterministic diagram/file
  list with just the prose withheld); Flash Review discloses when a PR was too large to fully
  review instead of reporting "No issues found" identically either way; citations against files
  with no extension (`Dockerfile`, `Makefile`) are now checked instead of silently ignored; a
  citation at line 0 is now rejected.
- Fixed Flash Review dropping correct findings about **deleted code**: a deletion-only diff hunk
  collapses to just its context lines, so a finding about the removed code was rejected as
  "outside the diff" before the content check could weigh in.
- Fixed the AIRview diagram zoom overlay on genuinely large Mermaid graphs: it scaled via CSS
  `transform: scale()`, which grows the painted appearance but not the scrollable layout size,
  leaving large sections of a big diagram permanently unreachable by scroll.
- Completed the AIR paid-tier feature set: real Microsoft Teams alert support (Slack's classic
  webhook format was retired; now auto-detects and sends the current Adaptive Card format), a
  "send test notification" button for the alert webhook, real per-seat Paddle billing, an
  endpoint health history/trend view, and push-triggered incremental rescans.
- Disabled forced `tool_choice` for the `deepseek` adapter — `deepseek-v4-pro` runs in thinking
  mode by default, which rejects `tool_choice="required"`.
- Fixed three CLI output bugs found dogfooding the actual install → first-run path: the no-args
  banner and `init`'s config-key descriptions wrapped long text back to the terminal's left edge
  instead of staying indented under their column; `scan`/`audit` completion messages could get a
  real newline inserted mid-filename by the fixed-width result box, corrupting a copied path.

## 0.6.1 — 2026-07-28

- Fixed `aletheore_search_codebase`/`aletheore_answer` telling an MCP-connected agent to run
  `aletheore index <path>` (a shell command it can't execute) when the semantic index hasn't been
  built yet, instead of pointing it at the `aletheore_index` tool it actually has.

## 0.6.0 — 2026-07-28

- Gave the CLI its own on-disk incremental-scan cache (content-hash keyed) plus on-disk
  license/vulnerability registry-lookup caches, so a repeat `scan`/`audit` on an unchanged repo
  skips re-parsing and re-querying work it already did.
- Hardened the module-graph builder against relative-import path escapes in Ruby, PHP, C/C++,
  Java, and C# (a coincidentally-matching package/namespace and directory name could previously
  crash the scan with an unhandled `ValueError`), fixed Java/C# files being parsed twice per
  scan, and made repo walks skip symlinked files and directories instead of following them.
- Verified LLM-claimed citation lines against real file content instead of just file existence,
  closing a grounding gap in audit output.
- Regenerated MCP tool docs from the actual server registry, gave each dynamic MCP query tool
  its own description, routed the MCP managed-audit tool through the shared credential store,
  added an `aletheore_index` tool to build the semantic search index on demand, and cached
  parsed evidence in-process so repeated MCP queries against the same evidence file don't
  re-read and re-parse it.
- Added a durable, incrementally-updated code graph (files/symbols/edges/endpoints) backing the
  hosted service, with a persistent-checkout + skip-unchanged-files fast path, anonymous CLI scan
  usage telemetry, and Sentry-compatible runtime event ingestion for zero-hop debugging.
- Added a DeepSeek adapter, parallelized dependency license checks instead of running them
  serially, and fixed the GitHub Action workflow's git worktree/submodule exclusion and
  first-commit-lookup performance.
- Hardened the hosted GitHub App: automatic GitHub access-token refresh for long-lived sessions,
  fixed several dashboard issues (401 reload loop, missing security findings, endpoint display,
  AIRview/Live Wiki sections, Mermaid graph rendering), and added a monthly scanned-repos cap.
- Gave the CLI real spinner animation (in place of a static arrow) on long-running phases and
  wrapped scan/audit/managed-audit completion messages in a bordered panel, matching the
  existing banner/sponsor panel style.

## 0.5.0 — 2026-07-23

- Launched the redesigned Aletheore marketing website with clearer positioning, pricing,
  developer documentation, social links, sitemap coverage, and mobile navigation fixes.
- Added the hosted GitHub App foundation and hardening: PR scan workers, managed audit
  plumbing, health monitoring, public health APIs, deployment documentation, security
  workflows, SBOM/image scanning, and operational runbooks.
- Expanded evidence grounding across alerts, reviews, audits, and queries so product output
  can resolve back toward concrete code evidence such as file, line, symbol, owner, commit,
  dependency, and risk.
- Added deeper repository intelligence, including API endpoint mapping, multi-language
  endpoint support, database and infrastructure detection, threat-model perspective work,
  dependency manifest fallbacks, embedding fallbacks, evidence packet caching, and
  deterministic enrichment foundations.
- Improved the developer experience around the CLI, MCP server, query commands, AIRview,
  status/login flows, provider adapters, release checks, and prelaunch CI.

## 0.4.0 — 2026-07-18

- Extended dependency vulnerability/license checking to cover manifests as well as lockfiles,
  so a project isn't silently reported as "0 findings" (indistinguishable from a clean scan)
  when its dependencies are declared somewhere the lockfile-only parsers didn't read - verified
  against real repos before and after: Django (no root `requirements.txt` - declares deps in
  `pyproject.toml`), `spring-petclinic` (Spring Boot's BOM-inherited dependency versions),
  `apache/dubbo` (57-module multi-module repo), `serde`/`guzzle` (popular libraries that ship no
  lockfile at all), and Microsoft's `eShopOnWeb` (.NET Central Package Management). Python now
  additionally parses `pyproject.toml` (PEP 621 and Poetry); npm prefers the resolved version
  from `package-lock.json` over `package.json`'s declared range when a lockfile is present; Rust,
  PHP, Ruby, and C# each fall back to their manifest (`Cargo.toml`, `composer.json`, `*.gemspec`,
  `.csproj`/`Directory.Packages.props`) when no lockfile exists; Maven now resolves
  `${property}`-style versions and same-file `dependencyManagement`-inherited versions, and
  recurses into every module listed in a multi-module `pom.xml` - while also fixing a
  over-counting bug where the old lookup incorrectly pulled in profile-only and
  dependencyManagement-only entries as if they were the project's real active dependencies
  (confirmed on `dubbo`: 6 real dependencies vs. 46 falsely matched).
- Added vulnerability/license checking for six more ecosystems beyond Python and JavaScript: Go
  (`go.mod`, via the official `pkg.go.dev` v1beta API), Rust (`Cargo.lock`, crates.io), Java
  (`pom.xml`, Maven Central), Ruby (`Gemfile.lock`, RubyGems), PHP (`composer.lock`, Packagist),
  and C# (`packages.lock.json`, NuGet) - live-verified against a real Kubernetes scan (206 Go
  dependencies, 9 vulnerability findings, 40 license findings).
- Added `aletheore status`: reports the installed version, whether a newer release is available
  on PyPI, and current login state.
- Added `aletheore login`: GitHub OAuth device-flow authentication (no client secret needed,
  no browser redirect - a device code is shown, approved on github.com, and the CLI polls until
  approved).
- Added local semantic code search and retrieval-grounded Q&A: `aletheore index` builds a
  LanceDB index over symbol-bounded code chunks using local Ollama embeddings
  (`nomic-embed-text`), `aletheore query search-codebase` returns TOON-encoded semantic
  matches, and `aletheore query answer` reuses the provider adapter infrastructure for cited
  answers with a distance-based confidence gate. Extracted symbols now include exact
  1-indexed `start_line`/`end_line` bounds across supported languages.
- **Fixed `aletheore audit` hanging or running away when an API-based provider's model stopped
  calling tools mid-report.** The tool-calling loop used to silently retry (up to all 20
  rounds) whenever a model responded with plain text instead of a tool call - live-verified
  against a real local Ollama run that burned 250s+ across 4 rounds without writing a single
  section. Now caps consecutive no-tool-call rounds at 2, with a corrective nudge on the first
  miss and a fast, clear failure on the second. Also forces `tool_choice` (`"required"` for
  OpenAI-compatible providers, `{"type": "any"}` for the native Anthropic adapter) on providers
  that support it, preventing the no-tool-call response from happening at all rather than just
  reacting to it - made opt-in per-adapter after live-verifying that Ollama's own `/v1`
  OpenAI-compat endpoint does not support this parameter (a direct request with it never
  returned at all; the identical request without it returned normally in ~5s).
- Expanded `aletheore audit` to full CLI + API coverage across every major provider: Claude
  (`claude` CLI / `anthropic` API), OpenAI (`codex` CLI / `openai` API), Google (`gemini-cli`
  CLI / `gemini` API), Mistral (`mistral-vibe` CLI / `mistral` API), and xAI (`grok-build` CLI
  / `grok` API), alongside the existing `opencode` CLI and local, key-free `ollama`. Twelve
  `--agent` values total. CLI-based adapters never touch Aletheore's own network code (the
  vendor's own CLI manages its own auth and network calls), so they skip the consent prompt;
  every API-key-based adapter still shows it every single time.
- Added multi-provider support to `aletheore audit`: OpenCode, OpenAI, Mistral, xAI Grok,
  Ollama (local), and Gemini alongside the existing Claude Code adapter. Interactive runs
  always show a provider-selection menu, even with only one available; non-interactive runs
  require `--agent` explicitly. Every run using an API-based provider shows a fresh consent
  prompt naming the exact provider before any data leaves the machine - never remembered,
  every single time. API keys are checked from each provider's standard environment variable
  first, with an explicit prompt-and-choose-to-save-or-discard flow if missing. The API-based
  providers can only ever read this repository's already-computed evidence, never raw source
  files - a hard architectural boundary, not a setting.

## 0.3.0 — 2026-07-16

- Added live progress reporting to `scan`/`audit` — every major phase (module graph build,
  git history, secrets, vulnerability/license checks, endpoint mapping) prints as it starts,
  and dependency-license checking (a real, sequential, one-request-per-dependency network
  call — the least visible part of a scan) reports per-dependency progress. On a real
  terminal the per-dependency counter updates in place; piped to a log or CI, every message
  prints on its own line instead, since `\r` only means "return to start of line" on an
  actual TTY. `audit`'s wait on the coding-agent subprocess now shows an elapsed-time
  indicator too, so a multi-minute run doesn't look identical to a hang.
- Switched the MCP server's tool results and the file the `audit` command's coding-agent
  adapter reads from JSON to [TOON](https://toonformat.dev) (Token-Oriented Object Notation)
  - a lossless, more token-efficient re-encoding of the same data (~30-60% fewer tokens,
    confirmed directly against Aletheore's own evidence shape). `.aletheore/evidence.json`
    stays the canonical on-disk format (the dashboard and any external tooling still need
    real JSON); a second `.aletheore/evidence.toon` file is written alongside it
    specifically for the audit flow, and the manual's operating instructions now explain the
    TOON syntax briefly for the agent reading it.
- **Fixed a real, actively misleading bug in `aletheore dashboard`**: it printed "Dashboard
  running" and opened a browser tab *before* actually trying to bind the port, so if the port
  was already taken (e.g. a dashboard left running for a different repo), the browser silently
  connected to that other, unrelated process instead — a reload looked like a working live
  dashboard while actually showing a completely different repo's data. Now checks the port
  first and fails with a clear message, without opening the browser, if it's already in use.
- Migrated the CLI from `argparse` to [Typer](https://typer.tiangolo.com) + [Rich](https://rich.readthedocs.io):
  every subcommand now gets a properly formatted, colored `--help` automatically (previously
  only the top-level `--help` had any real formatting - every subcommand showed argparse's bare
  default). The colorful `ALETHEORE` banner on a bare `aletheore` invocation is now a real Rich
  panel. Every existing flag name and behavior is preserved exactly (`--no-check-vulnerabilities`,
  `--base-url`, etc.); the only user-visible addition is that flags like `--no-check-licenses`
  now also have an explicit positive counterpart (`--check-licenses`) for free, from Typer's
  `--flag/--no-flag` pair syntax.

## 0.2.1 — 2026-07-16

- **Fixed `aletheore audit` being completely broken on every real `pip install`.** `manual/`
  (the operating instructions the coding-agent adapter reads to write a grounded report) was
  never included in the packaged wheel, and even if it had been, `MANUAL_DIR`'s path
  computation (`parent.parent`) only resolved correctly in the dev repo's layout, not an
  installed one. Fixed by moving `manual/` inside the `aletheore` package itself (next to
  `static/`, which already worked correctly), fixing the path computation to match, and adding
  it to `package-data`. Verified by downloading the actual broken `0.2.0` wheel and confirming
  `manual/` was absent from it, then building and installing a real wheel with the fix and
  running a full `aletheore audit` end-to-end against it.
- Added a proper first-run CLI experience: running bare `aletheore` (or `aletheore --help`)
  now shows a bordered banner explaining what the tool is and a one-line summary of every
  command, instead of a bare `usage:` line with no context.

## 0.2.0 — 2026-07-16

- **Renamed the project from Veridion to Aletheore** (package, CLI command, MCP tool prefixes,
  `.veridion/` → `.aletheore/` config convention, GitHub repo) and moved the repo from the
  personal `ArihantK15` account into the new `Aletheore` GitHub organization. Everything below
  this point reflects the new name; the `0.1.1` and `0.1.0` entries are left as a historical
  record under the name that was actually live at the time, not rewritten.
- Added `.github/workflows/tests.yml` — the test suite now actually runs in CI on every
  push/PR, across Python 3.11 and 3.12. Previously nothing ran it automatically.
- Added real PyPI packaging (full metadata in `prototype/pyproject.toml`) and
  `.github/workflows/publish-pypi.yml`, which publishes via trusted publishing whenever a
  GitHub Release is published. Not live yet — needs the PyPI-side trusted-publisher
  registration first.
- Added a secrets baseline: `.aletheore.json`'s new `accepted_secrets` key lets a known,
  reviewed finding (e.g. a fake key in a test fixture) stop blocking `--fail-on-new-secrets`
  permanently, without hiding it from evidence, queries, the dashboard, or the PR comment.
- The module dependency graph now understands seven new languages beyond the original
  Python/JavaScript/TypeScript: **Go**, **Rust**, **Java**, **Ruby**, **PHP**, **C/C++**, and
  **C#** — each with its own import-resolution model (package-directory fan-out, `crate`/
  `self`/`super` path walking, per-file source-root inference, `require`/`require_relative`,
  PSR-4 autoloading, quoted `#include`, and namespace-directory fan-out with `RootNamespace`
  handling, respectively), verified against real compiled/executed code in each language
  (`cargo build`, `javac`, `ruby`, `php`, `clang++`, `dotnet run`) rather than hand-written
  fixtures alone.
- Added dependency license checking, alongside secrets/vulnerabilities: every pinned PyPI/npm
  dependency's registry-declared license is categorized as permissive, copyleft-weak, or
  copyleft-strong, with only non-permissive ones surfaced as findings. Also detects the repo's
  own declared license. New `aletheore query licenses` / `aletheore_licenses` MCP tool (14
  tools, up from 13), `--no-check-licenses` flag on `scan`/`audit`.
- Added static API endpoint mapping for Flask, FastAPI-style decorators, Django, and Express
  as a new `repository.api_endpoints` evidence block, with a `aletheore query endpoints` /
  `aletheore_endpoints` MCP tool (15 deterministic/query tools, up from 14), a
  `--no-map-endpoints` flag, and tracking of added/removed endpoints in `aletheore diff`.
- Extended static API endpoint mapping to 8 more frameworks across 6 languages: Go (stdlib
  `net/http`/`gorilla/mux`, and Gin), Rust (Axum), Java (Spring Boot), Ruby (Rails), PHP
  (Laravel), and C# (both attribute-routed Controllers and Minimal API) - 10 frameworks total
  now, up from 4. Endpoint entries gain a `note` field for same-file prefixes that aren't
  composed into the recorded path (Spring Boot's class-level `@RequestMapping`, C#'s `[Route]`
  template, Laravel's `Route::group` prefix), alongside the existing `unresolved` flag for
  distinct mount/include-style indirection (Go's `.PathPrefix().Subrouter()`, Axum's `.nest`,
  Rails' `resources`, C#'s `MapGroup`).
- Added `aletheore healthcheck --base-url <url>` and a matching `aletheore_healthcheck` MCP tool:
  a GET-only live check of an app's mapped endpoints against a running instance. Deliberately
  kept outside the deterministic evidence/diff model, since it depends on live runtime state,
  not just repo content. The full MCP surface is now 16 tools including healthcheck.

## 0.1.1 — 2026-07-16

- The `Veridion Diff` GitHub Action now posts its findings as a PR comment (updating the same
  comment on later pushes) instead of only exposing a `diff-json` step output.
- Added `fail-on-new-vulnerabilities` and `fail-on-new-layer-violations` inputs (and matching
  `veridion diff` CLI flags), alongside the existing `fail-on-new-secrets`.
- Dependency-vulnerability checking is now actually enabled in the Action's scan steps — it
  was previously skipped via `--no-check-vulnerabilities`, which would have made the new
  vulnerabilities fail-gate permanently dead.
- Added inline Checks-API annotations for new secrets, landing on the exact changed line in
  a PR's "Files changed" tab.
- The Action now writes to the run's Step Summary on every run, not just `pull_request` events,
  so a plain push still shows results somewhere.

## 0.1.0 — 2026-07-16

- First tagged release. Published as the `Veridion Diff` GitHub Action on the Marketplace: a
  composite Action that scans a PR's base and head refs and diffs them — new/resolved secrets,
  secrets found in git history, dependency vulnerabilities, layer-convention violations, and
  aggregate deltas (module/edge/commit counts).
- Everything the Action builds on already existed in the CLI before this release: `veridion
  scan`/`audit`/`query`/`diff`, an MCP server (13 tools), and a local live dashboard.
- Added: Recognize Apache HttpClient 4.x/5.x `execute(new HttpGet(...))` style calls when the client type, request type, verb, and path are statically identifiable. Dynamic request destinations remain unresolved.
- Added: low-confidence cache-growth review hints for cache-like storage across all 13 supported languages, with bounded-cache controls in the deterministic fixture suite.
