# Intelligence expansion: what is possible for Aletheore

Date: 2026-12-14. Originally a feasibility note; implementation status updated through 2026-12-16. Source: a pasted idea list (five gaps, about 50 upstream repos).

## How this was produced, and what is not verified

Done: read the current Aletheore code on `origin/master` (modules, docstrings, existing specs), and pulled each upstream
repo's licence, last push date and archived flag from the GitHub API on 2026-12-14.

Not done: no upstream tool was installed or run. `codeql`, `joern`, `checkov` and `opa` are not on this machine (`semgrep`,
`trivy`, `java` and `node` are). Capabilities of upstream tools below come from the pasted text and my background
knowledge, not from running them. Licence-terms claims marked **(verify)** need a read of the actual terms before any
product decision. The pasted text's claims about `code-graph-rag` were not checked.

## The short answer

- Two of the five gaps are **partly built already** (runtime, system/contracts). The paste does not know that.
- The three missing ones differ a lot in cost: configuration/IaC is cheap and fits our "no second engine" rule; data-flow is
  the highest value but the licence and cost picture is hard; intent is the most novel but least measurable.
- Several suggested repos are poor fits: archived, copyleft, no licence, or a full platform where we need one output file.
- Our own measurements say deeper context alone did not help (docs brief, repo map, context lookup, Repomix: flat on
  precision), while verification and investigation did. So every item below is gated on a before/after number, and the
  ones that **verify or contradict a claim** rank above the ones that **add more context**.

## Where Aletheore already stands, per gap

| Gap | What exists on master | What is missing |
| --- | --- | --- |
| 1. Runtime | `trace_evidence/` reads OTLP JSON and protobuf, maps HTTP server spans to endpoints and `code.*` attributes to symbols, stores `.aletheore/otel-traces.json`, `aletheore query observed`, `query_observed`-style lookups feed `change_impact`. `runtime_events.py` parses Sentry events. Stack-trace resolver planned (`docs/superpowers/plans/2026-12-11-runtime-ingestion.md`). | Non-HTTP spans (gRPC, messaging), exception span events, profiles, call-to-call observed edges (only endpoint and symbol hits today), reflective and injected edges. |
| 2. Cross-service | `contract_routes.py` reads OpenAPI and Swagger files as endpoints, `endpoints.py` maps routes for about 12 frameworks, `call_edges/` covers 13 languages, SCIP import designed (`2026-12-14-scip-exact-edges-design.md`). | Client-side calls (a `fetch("/api/users/1")` joined to a backend route), AsyncAPI and any event or queue link, gRPC and GraphQL, Pact, service catalog and ownership across repos. |
| 3. Data flow | Semgrep, Bandit, gosec, PMD, Bearer (opt-in), Joern (opt-in, one Go query), Trivy, SonarQube. Findings carry tool, rule, path, line. | A source-to-sink graph stored as evidence. Today a taint result is a finding, not a path you can query. |
| 4. Config and infra | Trivy misconfiguration findings, Dockerfile and Kubernetes and Terraform file detection (`scanner/detect.py`), an `environment_variables` slot in the AIR schema. | Reading env var and flag use in code, joining it to deploy files, effective-versus-declared values, "what changes if this setting changes". |
| 5. Intent | `git_intel/` (history, ownership, past fixes), CODEOWNERS use in `evidence_resolution.py`, docs reference checks (`docs_reference.py`). | ADRs, issue and PR links to code, "is this workaround still needed". |

## Verdict per gap

### 1. Runtime intelligence: extend, do not restart

Feasible and mostly an extension of `trace_evidence/`.

- **Do:** add the edge-kind split the paste proposes. We already refuse to guess, so `STATIC_CALLS` (call_edges) and
  `OBSERVED_CALLS` (new, from parent-child spans that both carry `code.*`) must be stored as separate edge sources with the
  same `source` field the SCIP design adds. Then `change_impact` can say "seen in traffic" without ever merging the two.
- **Do:** carry OTLP span exception events (the plan already lists this as the follow-up).
- **Maybe:** profiles. Pyroscope is AGPL-3.0 (we are AGPL too, so reading its output is fine, but we would not embed it).
  Parca is Apache-2.0. Both give "which functions are hot", which links to symbols the same way spans do. Worth it only if
  someone asks for performance questions; not now.
- **Skip:** Collector, Operator, Beyla, Frida as things Aletheore ships. We ingest what the user's own telemetry already
  produces. Auto-injecting instrumentation into someone's cluster is a different product with a trust problem (anti-goal in
  the engineering-intelligence spec). Frida is licensed NOASSERTION by GitHub: no clear grant.
- **Study, do not adopt:** `code-graph-rag` (MIT) for how it merges runtime and static edges. Read before designing; a
  reference, not a dependency.
- Rule kept from the paste, and already our policy: absence from traces never means dead code.

### 2. Cross-language and cross-service: highest payoff per effort

- **Frontend call to backend route (new, no upstream needed).** Extract string-literal URLs from `fetch`, `axios`, `requests`,
  `http.Client` and similar with tree-sitter, normalise `/users/${id}` to `/users/{id}`, and join to the existing endpoint
  list by method and path template. Mark every join `static-match` with the matched literal as evidence. This is what makes
  "which frontend breaks if I change this route" answerable, and `change_impact` already has the endpoint side.
- **OpenAPI as a join key, not just a route source.** `contract_routes.py` already reads the file. Add `operationId` and
  request/response schemas, and compare contract to code ("contract says it, code does not register it", and the reverse).
  A drift check like that is deterministic and verifiable.
- **AsyncAPI, Kafka, RabbitMQ, Redis pub/sub.** Nothing exists. Start from code, not contracts: producers and consumers are
  string topic names in `producer.send("orders")` and `@KafkaListener(topics=...)`. Contracts are rare; code is everywhere.
  Medium effort, per-framework like endpoints.
- **Pact.** Needs the user to already use it, and the Pact specification repo has had no push since 2024-04. Low priority.
- **Backstage.** Read `catalog-info.yaml` if present (Apache-2.0 format, trivial YAML) to get owners and system names.
  Do not embed Backstage. Multi-repo graphs need a multi-repo product decision first; flag it, do not build it yet.
- **SCIP.** Already designed. SCIP for TypeScript is Apache-2.0. **scip-python has licence NOASSERTION**: the design already
  holds it behind a licence check.
- **Tree-sitter, ast-grep.** Tree-sitter is already the parser. ast-grep (MIT) is a convenience over it; not worth a second
  pattern engine.

### 3. Data-flow intelligence: highest value, hardest, decide the licence first

- **CodeQL.** The query repo is MIT, but the CodeQL engine and CLI have separate terms that, as I understand them, restrict
  use on private code and commercial services to GitHub's paid offering **(verify)**. Aletheore's paid layer is private and
  hosted, so running CodeQL in the hosted product is likely off the table. A local, user-run opt-in that ingests a SARIF file
  the user produced with their own licence is the only safe shape. That is also cheap: SARIF import covers CodeQL, Semgrep
  Pro, Snyk and others in one parser.
- **Joern (Apache-2.0, active).** Already wired as an opt-in scanner with one Go query. It is the legally clean engine for a
  source-to-sink graph, but a CPG build is JVM startup plus real parse time, and its dataflow frontends vary in maturity per
  language. A benchmark per language comes first.
- **Semgrep taint mode.** Already installed and run. The paste says community cross-file taint is weak, which matches
  my background knowledge. Intra-file taint rules we can write today at no new cost.
- **Pysa (Pyre).** `facebook/pyre-check` is **archived** (last push 2026-06-26). Do not build on it.
- **Infer (MIT, active), FlowDroid, PhASAR.** Java/C/C++/Android and LLVM specific, each a heavy toolchain. Park them.
- **What to store.** A new evidence section of paths: `source -> [hops] -> sink`, each hop a symbol and line, with `tool` and
  `confidence`. The scan already normalises findings to `{tool, rule_id, severity, path, line}`; extend, do not replace.
- **Value test.** Does a stored path let our verifier drop false security findings? That ties to the security-scanning spec's
  triage goal and is measurable on its benchmark.

### 4. Configuration and infrastructure: cheap, on-brand, do early

- **Env var and flag reads in code.** Tree-sitter extraction of `os.environ[...]`, `os.getenv`, `process.env.X`,
  `System.getenv`, `viper.Get`, and of well-known flag SDK calls. Output: setting name to the symbol and line that reads
  it. Deterministic, no new dependency, fits the "no second scanner" rule.
- **Join to deploy files.** Parse `.env*`, `docker-compose.yml`, Kubernetes manifests, Helm values and GitHub Actions
  workflows for the same names, tagged `declared`. This answers "what code reads this setting" and "which settings are read
  but declared nowhere". Keep the paste's split: **declared, resolved, observed** are three different facts. We can only
  produce `declared` from files.
- **Checkov (Apache-2.0, active) and KICS (Apache-2.0, active).** Good as opt-in scanners that self-skip when absent, the
  existing pattern. Trivy already covers a lot of the same ground, so the real question is the gap Trivy leaves. Measure on the
  security-scan benchmark before adding either.
- **Terraform.** Read `.tf` files with a tree-sitter or HCL parser for resource-to-resource references. Do not run
  `terraform plan` (needs credentials and state).
- **OPA / Conftest.** Rules like "service handles sensitive data and encryption is off" need the whole graph to exist first.
  Premature. Revisit after config and data-flow evidence is stored.

### 5. Intent intelligence: valuable and novel, measure early or drop

- **Sources in order of reliability:** commit messages and PR descriptions linked by `git blame` (we have git history), then
  ADR files (`docs/adr/*.md`, MADR headings), then issue links in those messages (`Fixes #142`). Pulling GitHub issues needs
  the API and a token, which the local CLI does not have by default.
- **Build:** link a symbol to the commits that last shaped it and to any ADR or issue those mention, each link marked
  `explicit` (a reference in text) or `inferred`. The paste is right that a commit message is a claim, not proof.
- **The hard part is "is this workaround still needed".** That needs a judgement about an external fact (the provider fixed
  the limit). Without a model reading the linked issue it cannot be done, and an LLM claim here is exactly the confident
  unverified finding we call an anti-goal. Ship the link graph first. Treat "stale workaround" as an experiment with a hand-made
  test set, not a feature.
- **Structurizr (the DSL repo path in the paste returned 404, so find the right repo first), adr-tools (licence NOASSERTION,
  last push 2024-04).** Both are formats we can read ourselves; neither needs embedding. Architecture-as-code files are
  rare in the repos we scan, so test how many real repos have one before building a comparison.
- **Docusaurus, MkDocs.** Our `docs_reference.py` already checks docs against code. Extending it to versioned doc sites is
  low value; skip.

### Kotlin and Swift

The paste is right that parsers alone are not the fix, and our own gap analysis agrees: the misses are type inference, with a
unique-name fallback capped near 28% (Kotlin) and 14% (Swift). The practical routes are:

- Kotlin: the compiler-grade route is the Kotlin Analysis API or `scip-java` on a Gradle build. Both run the user's build,
  so local and opt-in only (same untrusted-build constraint as the SCIP design).
- Swift: `sourcekit-lsp` needs a built index store, so again a local opt-in. SwiftSyntax gives syntax, not types, so it adds
  little over tree-sitter.
- Framework-specific wiring (Koin modules, Hilt/Dagger, Swift property wrappers) can be done in tree-sitter as targeted
  resolvers and is where measurable gains are likely.

## Licence and maintenance table

Checked via the GitHub API on 2026-12-14. "Engine terms" means the licence on the repo may not be the licence that governs
the shipped binary.

| Repo | Licence | Last push | Note |
| --- | --- | --- | --- |
| github/codeql | MIT (queries) | 2026-12-14 | Engine/CLI terms differ **(verify)** |
| joernio/joern | Apache-2.0 | 2026-12-14 | Already integrated, opt-in |
| bridgecrewio/checkov | Apache-2.0 | 2026-12-13 | |
| Checkmarx/kics | Apache-2.0 | 2026-12-14 | |
| open-policy-agent/opa | Apache-2.0 | 2026-12-14 | |
| open-telemetry/opentelemetry-collector | Apache-2.0 | 2026-12-14 | |
| grafana/pyroscope | **AGPL-3.0** | 2026-12-14 | Read output only; do not embed |
| parca-dev/parca | Apache-2.0 | 2026-12-14 | |
| grafana/beyla | Apache-2.0 | 2026-12-14 | |
| vitali87/code-graph-rag | MIT | 2026-12-14 | Reference only |
| sourcegraph/scip | Apache-2.0 | 2026-12-14 | |
| sourcegraph/scip-typescript | Apache-2.0 | 2026-12-14 | |
| sourcegraph/scip-python | **NOASSERTION** | 2026-12-14 | No clear grant |
| pact-foundation/pact-specification | MIT | **2024-04-11** | Stale |
| backstage/backstage | Apache-2.0 | 2026-12-14 | Read catalog YAML only |
| facebook/pyre-check | MIT | 2026-06-26 | **Archived** |
| facebook/infer | MIT | 2026-12-10 | Heavy toolchain |
| ast-grep/ast-grep | MIT | 2026-12-14 | Redundant with tree-sitter |
| anchore/syft | Apache-2.0 | 2026-12-14 | |
| ossf/scorecard | Apache-2.0 | 2026-12-11 | |
| asyncapi/spec | Apache-2.0 | 2026-11-24 | |
| OAI/OpenAPI-Specification | Apache-2.0 | 2026-12-10 | |
| npryce/adr-tools | **NOASSERTION** | **2024-04-25** | Stale, no clear grant |
| frida/frida | **NOASSERTION** | 2026-12-12 | No clear grant |
| structurizr/dsl | not found at that path | n/a | Locate the right repo |

Not checked: Joern frontends' per-language maturity, whether each tool's SARIF or JSON output covers what we need, and any
trademark constraint. Hosted use of any of these on untrusted repos is a separate sandbox question (see the SCIP design's
non-goal on running target builds on our servers).

## Implementation status (2026-12-15)

The original ranking and open questions below describe the research state on `origin/master`; they are superseded by the
implementation and decisions recorded here. The user directed that multi-repository mapping be in scope, that the new
analysis work by default, and that it ship as Aletheore without third-party product naming. All ten ranked items have now
been implemented on `research/intelligence-expansion`; none remains queued as a deferred feature.

| Area | Implemented behavior | Evidence boundary |
| --- | --- | --- |
| Runtime | Separate observed span-to-span call edges and exception events; persisted trace evidence and query/impact integration. | Only supplied trace data is represented; absence does not imply dead code or an unobserved edge. |
| HTTP and service mapping | Default static clients for every source suffix supported by route extraction, including text adapters where a grammar is unavailable; JavaScript/TypeScript `undici`, `got`, `ky` and `superagent`; Python Tornado, `urllib3`, standard-library clients and `urljoin`; Go `fasthttp`; Java Apache HttpClient and JDK `HttpClient`; Rust `surf`, `isahc` and `ureq`; Ruby `Faraday` and HTTParty; C# Flurl, RestSharp, `IHttpClientFactory`, `WebClient` and Refit interfaces; Kotlin Ktor direct and builder-lambda calls; Symfony HttpClient interfaces; WebSocket clients; OpenAPI/Swagger contract drift; AsyncAPI 2.x/3.x send/receive operations and bounded local `$ref` resolution; Pact; GraphQL and Protocol Buffer operations and client links, including unique repository-wide fragments from GraphQL files and source templates and bounded repository-relative `#import` chains; local service catalog and cross-repository HTTP, WebSocket, gRPC, GraphQL, event and catalog-declaration candidates. | Coverage records skipped and unresolved evidence. Dynamic configuration, remote refs and runtime service identity are not guessed. Recognized generated gRPC receiver types and Go service constructors narrow same-method service candidates; untyped receivers remain ambiguous. Static links remain candidates. |
| Data flow | SARIF path import plus opt-in Joern Go source-to-sink paths. | Joern's current source/sink catalog is narrow; this checkout has no Joern binary, so live analysis was not verified here. |
| Configuration and infrastructure | Static environment reads and deployment declarations, name joins, Terraform resource references, and local opt-in infrastructure policy findings. | Effective runtime values, credentials and cloud state are not resolved. |
| Intent and language wiring | Blame-grounded symbol intent with ADR and issue/PR references; Kotlin Koin/Hilt and Swift property-wrapper dependency resolution improvements. | Commit text and declarations are evidence, not proof that a workaround remains necessary or a dependency is exercised at runtime. |

HTTP client coverage is kept in parity with every source suffix supported by route extraction, including Dart, Elixir,
and Scala adapters. Tree-sitter families use
syntax-aware extraction; additional route-supported suffixes use conservative pattern adapters and resolve direct
single-assignment literal URL aliases where the language syntax is covered. Dynamic or reassigned identifier targets in
these adapters remain visible as unresolved evidence rather than disappearing. JavaScript/TypeScript `ofetch` imports
and `.create({ baseURL })` instances resolve their URL and method options; imported `node-fetch`, `cross-fetch`,
`isomorphic-fetch`, and `undici` fetch aliases use the standard fetch URL/method shape; Wretch fluent `get`/`post`/`put`/`patch`/`delete`/`head`/`options` calls resolve literal factory and `.url(...)` targets, with dynamic targets left unresolved. JavaScript, TypeScript, and Python clients
also resolve named imports of repository-local literal URL constants. A unique repository-wide URL-like constant can be
resolved by name across supported source families, and common environment URL reads can resolve from checked-in example
dotenv files, including JavaScript/TypeScript `import.meta.env` properties and computed keys whose local string binding is
unique, aliased environment objects, and directly destructured environment keys. Unique URL-like scalar settings from
repository-local JSON, YAML, TOML, INI, properties and `.conf` files
can also resolve when source code reads the setting by key. Conflicting values remain unresolved. These remain inferred
because import, scope, and runtime configuration binding are not established; live environment files are not read, and
URL origins are discarded. Unique URL-named constants composed only of string literals and other known constants now
resolve through local module imports; duplicate declarations and computed runtime expressions remain unresolved.

Dart clients are now recognized through import-bound `package:http` calls, locally constructed Dio clients, and
`dart:io` `HttpClient.getUrl`/`openUrl` calls. Literal URI paths and simple interpolated path components are retained;
unbound `.get()` lookalikes and unsupported runtime URL expressions are not matched. This is a text adapter because
the route scanner supports Dart files without a bundled Dart grammar.
Dart `Platform.environment['KEY']` reads compose with request paths only when a unique matching value appears in a
checked-in example environment file; unknown or conflicting keys remain unresolved, and absolute origins are discarded.
Dio client paths also compose with a statically resolved `BaseOptions(baseUrl: ...)` value or the latest preceding
`dio.options.baseUrl` assignment. A dynamic base remains unresolved at each affected request site.
Elixir `.ex` and `.exs` files now recognize direct Req, HTTPoison and Tesla verb calls plus Req/Tesla keyword-style
requests, including explicit `alias` bindings and anchored interpolated paths. Runtime-only URLs remain unresolved.
Scala `.scala` files now use a bounded text adapter for executed scalaj-http and sttp requests; sttp request
definitions are included only when followed by `.send(...)`. Play WS calls require a locally typed `WSClient` receiver,
and Akka HTTP requests are linked only when an inline `HttpRequest` is passed to `singleRequest`. The suffix parity
regression includes source files without a bundled grammar as well as tree-sitter language suffixes.
bases are composed through common interpolated URL strings in Python, Ruby, Swift,
Kotlin and C#; JavaScript `new URL(path, base)` and Python `urljoin(base, path)` are also resolved. Common property
accessors such as `getProperty`, `getString` and `GetValue` resolve by key. Unknown interpolation expressions are
retained only as path parameters. Java's JDK `HttpRequest` builders and Ktor request lambdas retain their statically
declared methods and paths as candidates.
Python HTTPX `Client` and `AsyncClient` calls through parameters annotated with an imported HTTPX client type are
recognized; untyped `client.get(...)` calls remain lower-confidence candidates with binding uncertainty stated.
Go `fmt.Sprintf` URL formats and literal-plus-dynamic URL concatenations retain the literal route structure and mark
dynamic segments as inferred parameters. Table-driven `http.NewRequest` calls expand over literal method and URL fields
in a local anonymous-struct slice; computed rows and nonliteral method or URL values remain unresolved.
Across every tree-sitter client language family, literal string concatenation with request data likewise keeps the
statically anchored path and marks unknown values as inferred parameters; dynamic values containing slashes can still
change the runtime route, so these are candidates rather than proven matches.
Explicit Java static imports and Kotlin aliased imports can resolve package-qualified URL constants across files,
including when multiple packages define the same constant name. Unimported duplicate constants stay unresolved.
Go package imports also resolve local module constants by import path, including nested modules; conflicting package values
remain unresolved.
Rust crate-local `use` imports resolve constants by module path, including aliased imports; unresolved or conflicting
module references remain candidates without a guessed base.
C# namespace and class aliases, static imports, and namespace imports can resolve package-qualified URL constants while
leaving ambiguous same-name values unresolved.
PHP class aliases and imported namespace constants resolve through their explicit namespace; unrelated same-name classes
remain unresolved.
Ruby module-scoped URL constants resolve only when the source explicitly requires the local file that defines them.
C and C++ constants resolve by namespace only when their defining local header is included.
SwiftPM `Sources/<Module>` constants resolve only for modules imported by the client, with conflicting imported values left unresolved.
Axios instances also compose `baseURL` from a unique local config object and recognized settings reads; reassigned,
spread, computed, or conflicting configuration remains unresolved. C libcurl and C++ HTTP wrappers are resolved when
the helper is declared in an included local header, its method and URL configuration are unambiguous, and the helper
call supplies a statically resolvable URL. Named .NET `IHttpClientFactory` clients compose request paths with an
unambiguous `AddHttpClient` `BaseAddress`, including supported checked-in URL settings; conflicting or runtime-only
bases leave relative calls unresolved. Dynamic call-site URLs remain visible as unresolved evidence.
The supported-language suffix parity is enforced by `test_every_text_route_suffix_has_an_http_client_adapter`, with
per-language literal and single-assignment adapter fixtures. Library recognition remains pattern-based; custom wrappers,
arbitrary source execution and runtime service identity cannot be established from source alone.
FastAPI routes with explicit names are preserved as route evidence so a unique `app.url_path_for("name")` client target can
resolve to its declared path. Duplicate names or multiple mounted paths remain unresolved rather than selecting one.
Focused checks cover all adapters, AsyncAPI 2.x/3.x extraction and local references, contract-to-code matching, cross-repo
HTTP, WebSocket, gRPC, GraphQL and event candidates, catalog edges, ambiguity and AIR schema compatibility. The main
remaining accuracy limits are scoped/configuration-driven URL resolution, framework-specific library recall, and the small
size of the real-repository precision/recall sample. The default HTTP client query also emits bounded, inferred method-mismatch and near-path route candidates for unmatched calls; these remain hints because framework behavior, route ownership, and cross-service identity are not proved. Cross-repository freshness is reported when current scan states
are supplied; stale or incomplete inputs still limit the graph. A full default repository scan could not be run in this
checkout because `tree_sitter_hcl` is unavailable; no complete-suite result is claimed. These limitations are surfaced as
evidence boundaries rather than presented as proven absence.

Additional coverage now includes Java's JDK `HttpClient`, Kotlin Ktor URL-builder lambdas (including `encodedPath`), C# Refit
declarative interfaces and relative route paths, and generated Go gRPC clients disambiguated through matching protobuf
`go_package` imports when that metadata is unique. Generated Python gRPC clients use the matching imported `ServiceStub`
module, Java clients and Kotlin coroutine stubs use matching `java_package` imports, C# clients use `csharp_namespace` imports, Rust tonic clients
use their generated package module, and TypeScript clients use the imported generated client module to narrow duplicate
service and RPC names; Swift clients bind service-scoped generated clients when the service name is unique. C++ clients
use fully qualified protobuf namespaces, and Ruby clients use package-derived generated
modules for duplicate service names; PHP clients use generated service namespaces from `php_namespace`. JavaScript `new URL`
and Python `urljoin` follow their standard base/path resolution semantics;
gRPC method-only matches stay ambiguous even when only one local or remote contract shares the method; recognized
generated receiver types narrow candidates but still do not establish runtime service identity.
Each gRPC call and contract candidate exposes `service_identity`: method-only evidence is `not-established`, while a
recognized generated receiver type is labeled only as a candidate. A cross-language regression matrix checks that
method names alone never bind to a service.
Micronaut declarative Java interfaces marked with `@Client` resolve literal client prefixes or absolute bases and `@Get`/`@Post`/`@Put`/`@Patch`/`@Delete` methods; a unique checked-in `micronaut.http.services.<id>.url` or same-path `urls` list also resolves service ids, while runtime discovery and conflicting path prefixes remain unresolved.
Java `HttpURLConnection` calls are also matched when a local `URL` and request method are statically visible; dynamic
URLs and methods remain unresolved, and multiple response reads from one connection count as one call.
Jakarta and Javax REST client `Client.target(...).request().<verb>()` calls use the target's static URL and HTTP verb;
dynamic targets remain unresolved.
Java MicroProfile REST Client interfaces marked with `@RegisterRestClient` resolve JAX-RS `@Path` prefixes and `@GET`/`@POST`/`@PUT`/`@DELETE` methods; unique checked-in `configKey/mp-rest/uri` or `/url` settings compose into paths (`uri` takes precedence), while runtime-only configuration and dynamic paths remain unresolved.
Spring Cloud OpenFeign `url` placeholders resolve through unique checked-in properties or literal defaults; missing runtime-only and conflicting values stay unresolved.
Apache HttpComponents `URIBuilder` chains resolve literal `setPath` and `setPathSegments` values inside request
constructors; computed paths remain unresolved.
Kotlin Retrofit API interfaces resolve imported verb annotations and `@HTTP` method/path declarations; `@Url`
parameters and other runtime URL values remain unresolved.
Go's HashiCorp `go-retryablehttp` package calls and typed `Client` verb methods are recognized alongside `net/http`,
Resty and fasthttp; dynamic targets remain unresolved.
Rust Hyper clients resolve imported `Client::get` calls and `Client::request` calls backed by a local `Request::builder`
with static method and URI; dynamic request targets remain unresolved.
C# `HttpWebRequest` calls are matched when the `WebRequest.Create` URL and optional `Method` assignment are statically
visible; response and request-stream reads from one request count as one call, while dynamic URLs or methods remain
unresolved.
C# `UriBuilder` initializers and earlier local `Path` assignments compose with `Uri` consumers when the path is static;
runtime-computed paths remain unresolved.
Java `URI.resolve`, .NET `Uri` constructors, Go `url.JoinPath`, and Rust `Url::join` are also resolved, and
Ktor builder bases compose with appended path segments. Configured PHP URL concatenation is resolved from checked-in
example settings. Ktor `defaultRequest` URL bases also compose with relative client paths when resolved from a unique
checked-in URL setting; runtime-only bases remain unresolved. Python `requests`/`httpx`/`aiohttp` client `base_url`
arguments resolve through the same checked-in settings map as call-site URLs. Ruby HTTPX direct `HTTPX.<verb>` and `HTTPX.request(method, url)` calls are recognized only when the file requires the gem; configured runtime bases remain unresolved. Ruby Faraday instances compose a
statically resolved `url:` base with relative calls; runtime-only bases remain unresolved. JavaScript/TypeScript `ky.create({ prefixUrl })` and
`got.extend({ prefixUrl })` instances compose statically resolved prefixes with relative calls; spreads, computed keys,
and runtime-only prefixes stay unresolved. `superagent.agent()` instances retain direct request calls with the same
URL evidence as the imported client. Spring `WebClient` and `RestClient` base URL builders and
`RestTemplateBuilder.rootUri(...)` compose with relative paths when statically resolved; runtime-only bases stay
unresolved. PHP Guzzle `Client` `base_uri` settings and Symfony `HttpClient::createForBaseUri(...)` compose with
relative request paths when statically resolved, including unique checked-in environment examples; dynamic bases stay
unresolved. Typed PSR-18 clients match direct Guzzle, Nyholm, Laminas or Slim PSR-7 request constructions when both
the method and URI are static; dynamic request objects remain unresolved. Go Resty `SetBaseURL` settings compose with relative calls
when the base is statically resolvable; dynamic bases and paths remain unresolved. Only normalized paths are retained and absolute origins are discarded. Source-embedded GraphQL fragments,
including `graphql-tag` template documents composed with `${Fragment}` expressions, join standalone documents in the
uniqueness index. Named local JavaScript/TypeScript imports now scope fragment definitions to their defining module,
so they can disambiguate duplicate fragment names elsewhere in the repository, including named imports of standalone
`.graphql` documents and default imports when a standalone file contains exactly one fragment. Local named, default,
and wildcard ES module re-exports are followed within the repository under a bounded traversal; cycles, path escapes,
and conflicting exported definitions remain unresolved. Remote and dynamic module references are not followed.
Laravel's imported `Illuminate\Support\Facades\Http` facade supports direct verb calls and chained `baseUrl(...)->get(...)`
requests, including aliases; dynamic bases remain visible as unresolved evidence.

Python `urllib.request.Request` objects retain their explicit method when passed to aliased or direct `urlopen` calls.
Python `urllib3` module aliases and imported `PoolManager`/`ProxyManager` constructors resolve their `request(method, url)` calls; runtime-generated pools or URLs stay outside static matching.
Objective-C AFNetworking `AFHTTPSessionManager` and `AFHTTPRequestOperationManager` verb calls retain literal methods and paths; dynamic URL components are represented as inferred path parameters when a static path anchor remains, and origins are discarded.
R `httr2` request pipelines resolve literal URLs and statically chained `req_method` values through `req_perform`; computed URL arguments remain unresolved.
Clojure `clj-http`, Hato, and Aleph qualified verb calls resolve literal URLs through the text adapter, with origins discarded.
Perl LWP::UserAgent, HTTP::Tiny, and Mojo::UserAgent constructor-to-verb chains resolve static URLs and statically anchored concatenations; unknown components remain inferred path parameters.
Lua OpenResty `resty.http` clients resolve `request_uri` URLs and literal `method` options only after a matching module/client binding; computed targets remain unresolved.
All 16 text-adapted language families (Perl, Crystal, Nim, Julia, R, Haskell, OCaml, Erlang, Clojure, Lua, Zig, Objective-C, Pascal, Ada, Visual Basic, and Prolog) resolve recognized unique environment accessor aliases from checked-in example files; conflicting or runtime-only values remain unresolved.
Tree-sitter HTTP client adapters also resolve checked-in environment URL values through recognized accessors in JavaScript, TypeScript, Python, Go, Ruby, Rust, PHP, C#, Java, Kotlin, Swift, C, and C++.
The Prolog adapter recognizes SWI-Prolog `http_open/3` as a GET alongside `http_get/3` and `http_post/4`.
All 16 text-adapted language families preserve statically anchored path segments through both direct URL expressions and single-assignment aliases, using representative language-specific interpolation, formatting, builder, or concatenation forms. Dynamic components become inferred path parameters and remain candidates because they can contain slashes at runtime. Separate 16-language matrices cover both forms. Unsupported expressions, unanchored dynamic bases, and ambiguous settings remain unresolved.
Haskell `http-client` requests are reported only when a `parseRequest` value reaches an execution function such as `httpLBS`, `httpNoBody`, or `withResponse`, or is executed inline with `=<<`; request construction by itself is not treated as network traffic. Method prefixes supported by `parseRequest` are retained.
Visual Basic's `HttpClient` adapter also recognizes typed JSON/XML extension requests (`GetFromJsonAsync`, `PostAsJsonAsync`, `PutAsJsonAsync`, and `PatchAsJsonAsync`) and the string, byte-array, and stream GET variants, preserving the HTTP verb from the method name.
Text client adapters also statically compose checked-in environment bases with literal suffixes using each tested language's common string operators or builder form; ambiguous settings stay unresolved.
HTML form actions and links support common server and client template placeholders as inferred path parameters when a static route prefix remains; unsupported and unanchored templates remain visible as unresolved calls.
Direct nested environment expressions are also resolved for common R `paste0`, Perl concatenation, Lua concatenation, and Clojure `str` request arguments; unknown expression terms remain unresolved.
Same-file helpers and directly imported same-repository Python helpers with one direct `requests` or `httpx` call resolve
literal or statically resolved positional URLs at their call sites, including typed positional parameters and imported
aliases; keyword-only parameters and runtime-computed values remain unresolved. Exported JavaScript/TypeScript helpers
with direct supported HTTP calls resolve through local named imports and aliases when the call-site URL is static; dynamic
call sites remain unresolved. Same-file JavaScript object helpers that forward a URL to `superagent` or `axios` resolve at
their call sites, and helper-body client calls are suppressed to avoid duplicate unresolved evidence. Direct Go
`net/http` wrappers resolve within the same package or through local module imports,
with dynamic call-site evidence retained. Rust `reqwest` and `ureq` wrappers resolve through crate-local `use` imports,
with dynamic call-site evidence retained. Java Spring `RestTemplate` wrappers and Kotlin Ktor top-level wrappers resolve
through local imports. Ruby module wrappers that call a recognized Faraday, HTTParty, RestClient, or HTTP method resolve
through `require_relative`. Static call-site URLs are attributed to the caller; dynamic values stay visible as unresolved
evidence, and helper-body candidates are suppressed to avoid duplicates. PHP namespaced function imports and aliases
resolve when functions forward URL parameters through typed Guzzle or Symfony clients. SwiftPM module imports resolve
URLSession `data(from:)` wrappers that construct a URL from the forwarded string parameter. C# RestEase declarative
interfaces are recognized alongside Refit, and typed .NET `HttpClient` calls include the `System.Net.Http.Json`
extension methods. Imported C# static helpers that forward a URL to a typed `HttpClient` method resolve at the call
site; dynamic values remain unresolved. These are static candidates: arbitrary wrapper chains and runtime URL or
service identity still require evidence the source does not provide.

The pinned repository sample is in `benchmarks/http-client-route/`. It covers 128 manually reviewed request sites across
seven projects and six language families (JavaScript, TypeScript, Python, Go, Java, and C++): 121/121 statically
resolvable calls are exact, weighted precision and recall are 1.000, and all 121 have a route candidate. Ten additional
compatible candidates are retained in the reviewed route sets. A table-driven Go call expands to 20 literal method/path
variants from its local test table. Seven MinIO cpp-httplib request sites are recognized through smart-pointer/reference
aliases and retained as unresolved because their paths are runtime-computed (7/7 unresolved-evidence recall). This is
still a small selected sample, not a representative estimate across all 30 language families or client frameworks; it
does not measure server-route extraction completeness, and in-process test calls do not prove cross-service identity.

## Evidence model (agree with the paste, extend what exists)

The paste's table of edge properties is right, and most of it exists in spirit already (`source` on call edges, "stated
scope" blocks in module docstrings). Make it one schema across sections:

| Field | Values |
| --- | --- |
| `evidence_type` | `static`, `observed`, `contract`, `declared-config`, `history`, `doc` |
| `source` | tool or parser that produced it (`tree-sitter`, `scip`, `otlp`, `joern`, `openapi`, `git`) |
| `location` | file and line, symbol, or span id |
| `commit` | revision the evidence applies to |
| `confidence` | `exact`, `matched`, `inferred` (never a free-floating number) |
| `observed_at`, `environment` | runtime evidence only |

Rule that holds throughout: a different `evidence_type` is never merged into another to make a cleaner graph, and a result
reports what was and was not checked.

## Recommended order

Ranked by gain per effort, with the gate each one must pass.

| # | Item | Effort | Gate |
| --- | --- | --- | --- |
| 1 | Env var and flag reads in code, joined to deploy files (declared only) | small | Hand-checked precision on 5 repos |
| 2 | Frontend URL call to backend route join | medium | Precision/recall on 5 full-stack repos with known pairs |
| 3 | OpenAPI contract-versus-code drift | small | Real drift found on public repos |
| 4 | Observed call edges and exception span events (extend `trace_evidence/`) | medium | Needs a real OTel-instrumented sample app |
| 5 | SARIF import (CodeQL, Semgrep Pro, others) as stored taint paths | small to medium | Triage benchmark: does a path reduce false positives |
| 6 | Event and queue producer/consumer extraction (Kafka first) | medium | Same style of benchmark as endpoints |
| 7 | Commit, ADR and issue-reference links per symbol | medium | A hand-made test of "why does this exist" questions |
| 8 | Joern taint paths for one language | large | Per-language benchmark first |
| 9 | Kotlin/Swift framework wiring (Koin, Hilt, property wrappers) | medium | Call-edge recall on the 8 scored repos |
| 10 | Checkov or KICS opt-in | small | Only if it beats Trivy on the security benchmark |

Not recommended now: profiling integrations, eBPF or auto-instrumentation, Backstage-style multi-repo catalog, OPA rules,
Pysa, Infer, PhASAR, Frida, "stale workaround" detection.

## Open questions for the user

1. Is the hosted paid layer allowed to run only tools with clean licences (Joern, Semgrep OSS, Trivy, Checkov), leaving
   CodeQL to local user-supplied SARIF?
2. Is multi-repo (frontend and backend in separate repos) in scope? Items 2 and 6 are much weaker without it.
3. Do we have, or can we get, one real OTel-instrumented sample service? Runtime work cannot be validated without it.
4. Should items land in the public CLI (AGPL) by default? Items 1 to 7 all fit there; only hosted verification stays private.
