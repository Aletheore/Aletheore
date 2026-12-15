# HTTP client-to-route matching: initial audit

Date: 2026-12-14. This is a deliberately small, hand-checked set, not a representative estimate of project-wide recall. Five existing full-stack checkouts were scanned. The Juice Shop and NodeGoat checkouts had a modified `.gitignore`; the other three were clean. Results depend on the files visible under those ignore rules.

| Repository | Commit | Mapped routes | Detected calls | Emitted matches | Hand-checked matches |
| --- | --- | ---: | ---: | ---: | ---: |
| Juice Shop | `717f5efa886b0417eeecb52378b03cf10567b7e2` | 448 | 3 | 2 | 2 / 2 |
| NodeGoat | `c5cb68a7084e4ae7dcc60e6a98768720a81841e8` | 20 | 5 | 5 | 5 / 5 |
| Mastodon | `4dff13d48694e302d1a161b3d0795284a512b482` | 129 | 3 | 0 | 0 / 0 |
| Tokamak | `dc869a5640a7ca3c29175adec5089e77f19370cb` | 15 | 5 | 1 | 1 / 1 |
| Frappe | `eac3aee2e4ebbd222be88249f9d4f891a08f81c0` | 889 | 3 | 0 | 0 / 0 |

The eight emitted candidates were checked against the client and route source: 8/8 were correct in this sample. An initial matcher incorrectly linked three calls to catch-all routes; those were removed by excluding catch-all matches, with a regression test. This does not establish a general precision rate.

A small labelled set was constructed from those eight matches plus three manually located misses: Mastodon's `GET /api/v1/emails/check_confirmation` and `POST /api/v1/markers` (declared in `config/routes/api.rb` but absent from the endpoint list), and Frappe's `POST /api/method/upload_file` (handled through dynamic RPC routing). On this selected 11-pair set, recall was 8/11. The set was selected after inspecting results and is not an unbiased recall benchmark. Mastodon's missing endpoint mappings and Frappe's dynamic RPC dispatch are not resolved by this implementation. Juice Shop had 39 files and Frappe 607 files marked partial/unparseable by the client scan, predominantly because the current JS/TS parsers cannot parse complete framework component files. Dynamic or non-root-relative calls were also excluded and counted in coverage.

## Follow-up

The three labelled misses were rechecked against the same local checkouts after adding Rails drawn-route resolution and Frappe shorthand dispatch detection. The scan found both Mastodon API routes in `config/routes/api.rb` and the Frappe upload route in `frappe/handler.py`. The Frappe endpoint is explicitly marked inferred because it relies on a legacy dispatch convention. Thus all 11 previously selected pairs were found after these changes; the set remains selected after inspecting the original results and does not measure general recall or guarantee correctness in other repositories. Unit tests cover nested and cyclic route draws, ignored files, incremental rescans, and shorthand dispatch evidence.

The later partially resolved URL support was separately measured on the same Juice Shop checkout: it found 86 calls and 95 candidate links, 93 labeled inferred. Several are ambiguous between the actual server and code examples; these candidates were not included in the earlier eight-match precision count and have not been independently scored.

After integrating additional structural client patterns, a new exploratory scan of the same checkouts produced 134 calls / 175 links for Juice Shop, 95 / 95 for Mastodon, and 606 / 446 for Frappe. Almost all new links are marked inferred and have not been manually scored; the totals do not establish precision or recall. Their client-analysis times in this run were approximately 3.0, 2.7, and 25.5 seconds respectively, in addition to endpoint mapping. Component files whose templates may contain unexamined expressions remain reported as partial.

The matcher now retains all compatible route shapes instead of selecting only the most specific. Catch-all routes are included as inferred candidates with an explicit warning that they can be fallbacks or error handlers. Earlier match counts in this report predate that change and should not be interpreted as current precision measurements.

## Separate frontend and backend comparison

On 2026-12-15, the 22 HTTP call sites in `src/agent.js` of the RealWorld frontend at `ee72eba4056392c95a27bc48d385d3f54ba38a18` were compared with route maps produced from separate RealWorld backend checkouts. This comparison treats each source call site separately, including four calls to the articles list with different query strings. It is a compatibility probe between independent implementations, not evidence that these deployments communicate or a representative precision/recall benchmark.

| Backend | Revision | Client sites with at least one path/method candidate | Notable result |
| --- | --- | ---: | --- |
| Flask | `4b95fb2227dfeb5dd1a45d89b2bf48630b93fd28` | 22 / 22 | `/articles/feed` and `/articles/{slug}` create ambiguous candidates, which are retained. |
| Django | `29c9d42831fa0cfc5a4aa7561f674396eacf20a2` | 21 / 22 | DELETE on an article has no candidate; the checked viewset does not define a destroy action. |
| FastAPI | `029eb7781c60d5f563ee8990a0cbfb79b244538c` | 0 / 22 | The application mounts the API router with `settings.api_prefix`; its settings default is `/api`, but this dynamic mount is not composed into mapped routes. |

The FastAPI result is a confirmed extraction gap, not an absence of routes. The setting can be overridden, and the router is nested through multiple files, so a default-derived prefix must be labeled inferred and must not be treated as the effective deployment configuration. The method/path candidates were inspected against the visible route declarations; no requests were made to these applications, no host identity was verified, and candidate counts alone do not measure precision.

A follow-up added nested FastAPI router composition and inferred candidates from unambiguous literal settings-class defaults. Repeating the scan against the **unmodified** FastAPI checkout produced at least one inferred candidate for each of the 22 call sites. The setting may be overridden and the field-name association is heuristic; neither the effective prefix nor service identity was verified. Conflicting settings defaults are not selected. The earlier 0/22 result describes the pre-fix scan.

The same frontend was checked against the ASP.NET RealWorld checkout at `0b3599256ed4acbf839f10d5cc265f09f942135e`. Before adding convention-prefix candidates, none of the 22 call sites matched: controller paths omitted the configurable API prefix. The repository's controller convention defaults that prefix to `api`; after the change all 22 sites have inferred candidates. This is a source-based comparison, not proof of deployment configuration, service identity or general accuracy. The convention can be configured differently, and project scope is not resolved by the candidate extractor.

For the Rust backend checkout at `248e6f82f713487a89a65e33351ad1fa59b89835`, the first comparison found 0/22 client sites because its routers are nested by calling builder methods in other files. Associating unique builder definitions with literal mounts produced inferred candidates for 22/22 sites. Module identity is not compiler-resolved, and the result does not establish service identity or execution.

A separate Java checkout at `c3db51391d5365ad2795dff4a38f9ab3da1775df` includes a Swagger contract with a leading comment. After adding comment-aware contract parsing, 21 of the 22 frontend call sites have contract candidates; the contract does not list the remaining POST `/api/users` route. These are contract claims, not evidence that code registers those routes or that the frontend reaches this backend. Another Java checkout explicitly documents a root-level API, so its failure to match this frontend's `/api` paths was not treated as an extraction miss.

## Integrated regression checks

The working branch passed 506 tests covering HTTP clients, API endpoints, service graphs, Rails draw and Frappe route handling, change impact, AIR schema, route rules and shared route matching. The full evidence test file separately passed 90 tests, and 30 selected CLI tests covering impact, endpoint mapping, scan options and query behavior passed. These checks exercise implementation and integration; they do not estimate arbitrary real-world route recall. Split contract references, optional and middle wildcard segments, and partial-segment client interpolation now have regression coverage.

## Source-language coverage audit

On 2026-12-15, the HTTP client extractor's extension table was compared directly with Aletheore's scanner `LANGUAGE_BY_EXTENSION` table. The sets match exactly across 13 named language families: C, C++, C#, Go, Java, JavaScript, Kotlin, PHP, Python, Ruby, Rust, Swift and TypeScript. Vue and Svelte script blocks use the TypeScript grammar; JavaScript and TypeScript have separate extension mappings. A regression test now fails if either table gains or loses an extension without the other.

The endpoint mapper now also handles C server registrations from CivetWeb, libevent, Kore and Onion, plus Mongoose URI guards in C and C++ files. Registered paths use `ANY` with a note that callback method checks are unresolved; Mongoose guards are marked inferred, including wildcard normalization. C++ route regression coverage exercises cpp-httplib, Crow, oat++, Pistache, Drogon, wfrest and cinatra; the client mapper recognizes cpp-httplib `Client` and `SSLClient` calls separately from server instances, literal `cpr::Get/Post/...` URL arguments and C++ raw string URL forms. Java and Kotlin client mapping also recognize executed or enqueued OkHttp requests built from literal URLs, with unresolved evidence for dynamic URLs and methods. Go client mapping now recognizes Go Resty clients created by resty.New() and New().R() request chains, typed Resty clients, supported verbs, and Execute(method, url); unknown verbs stay unresolved, and unrelated .R() methods are ignored. Swift client mapping handles Alamofire `AF.request`, verb shortcuts and `Session.default.request`, surfacing dynamic methods as unresolved. Default-scan probes mapped a CivetWeb route and joined a TypeScript `fetch` call, matched a Mongoose URI guard as an inferred candidate, and joined a Kotlin OkHttp call to a FastAPI route without a separate feature flag.

This language parity check proves that no scanner-recognized source extension is silently excluded from HTTP client parsing. It does not prove complete recall across every framework, dynamic dispatch style, generated route table or runtime configuration. Unsupported or unresolved constructs must remain visible as coverage gaps or unresolved evidence; path candidates alone do not prove runtime reachability or service identity.

After these additions, the scoped endpoint, HTTP client, runtime-route, query, map and service-graph regression selection passed 674 tests; the dedicated HTTP MCP query test also passed. `node --check` and `git diff --check` passed. A broader repository run excluding the MCP server module did not pass: it produced failures and setup errors outside this focused selection and included a timeout in the live-trace tests, so it is not counted as a green full-suite result.

## Final focused regression audit

On 2026-12-15, the expanded focused route-intelligence selection passed 883 tests across endpoint extraction and framework rules, Rails and Frappe routing, HTTP clients, runtime-route evidence, query/map integration, service graphs, AIR schema, and the HTTP client MCP tool. The audit added compatibility coverage for repositories without OpenAPI contracts, preserved incomplete status when local OpenAPI references cannot be resolved, and corrected Mongoose `#` and `*` wildcard normalization to distinguish catch-all paths from one-segment parameters. This is a focused selection, not a full-repository green run.

## Cross-service follow-up

The later expansion added local AsyncAPI 2.x and 3.x channel operations as event-contract evidence. Exact protocol, direction and destination matches produce separate contract-to-code candidates; exact producer/consumer destinations across supplied repository scans produce event edges in `service-graph`. These remain static candidates, with ambiguity retained when multiple target repositories subscribe to the same destination. Backstage catalog declarations also contribute explicit cross-repository dependency edges. None of these records are merged into HTTP route matches or represented as proof of runtime communication.

This was the initial validation snapshot: the HTTP client and event-site extractors then used the same 28 scanner-recognized source extensions across 13 language families. The later language-parity work extended HTTP client extraction to every route-supported source suffix, including conservative text adapters for suffixes without a grammar. Extension parity does not establish recall for every client library or wrapper. Focused tests cover the adapter matrix and protocol links; a representative real-repository precision/recall benchmark remains absent. A full scan was unavailable in this checkout because `tree_sitter_hcl` was not installed, so no full-suite result is claimed.
