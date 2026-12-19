# Endpoint scanner coverage and evaluation

Route discovery and metadata quality are measured separately. Corpus field counts show how often the scanner filled a field; they do not, by themselves, establish correctness.

## Endpoint benchmark

I reran the Express and Flask apps from `~/dev/aletheore-benchmarks-work/endpoint_benchmark`. Their checked-in truth files contain 19 Express and 23 Flask routes. Parameter syntax and trailing slashes were normalized for comparison; Express `ALL` is the scanner's `ANY` method. Flask's implicit `HEAD /health` is the sole extra scanner candidate.

| App | Predicted | Truth | Correct | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| Express | 19 | 19 | 19 | 100% | 100% |
| Flask | 24 | 23 | 23 | 95.8% | 100% |

The benchmark truth labels routes, not auth, status codes, or payload types. The Express fixture's source declares `express.json()` as the shared middleware; the scanner carried that declaration to 19/19 routes (100% source-declaration precision). Neither app produced auth, status, request-type, or response-type claims, so precision for those fields is undefined on this benchmark, not 100%.

## 46-repository RealWorld corpus

The local corpus at `~/dev/endpoint-realworld-corpus` contains 46 repositories. A fresh `map_api_endpoints` pass completed on all 46 without scan exceptions and returned 1,276 candidates. Filled field counts are 126 auth, 144 middleware, 94 status-code lists (159 individual codes), 336 request types, and 249 response types.

The following checks inspect the code evidence, rather than treating absent gold labels as negative examples. Auth policy evidence and middleware evidence are present in the corresponding repository source for 126/126 and 144/144 claims. All 159 individual status values were source-checked. Handler signatures corroborated 336/336 request-type and 249/249 response-type values after removing untyped parameter names and empty parameter-list artifacts. These are source-grounded extraction checks, not runtime authorization tests or independently curated semantic gold labels; they do not measure recall. In particular, only 51 routes claim `auth.required: true`, and this corpus audit does not establish that all runtime auth behavior is captured.

| Field | Corpus claims checked | Source-supported | Precision on checked claims | Scope |
|---|---:|---:|---:|---|
| Auth policy | 126 | 126 | 100% evidence-location check | Does not establish runtime enforcement or recall; `required` is true on 51, false on 14, unknown on 61 records |
| Middleware | 144 | 144 | 100% evidence-location check | Declaration and inherited evidence are present; not a runtime execution check |
| Status codes | 159 values | 159 | 100% source check | Declared/returned values, not all possible runtime statuses |
| Request type | 336 | 336 | 100% signature check | Handler parameter annotations/declarations |
| Response type | 249 | 249 | 100% signature check | Handler return annotations/declarations |

These percentages are precision on source-checkable positive claims only. They are not a corpus-wide benchmark: the corpus has no independent labels for omissions, and a source declaration does not guarantee runtime behavior. Auth remains the highest-risk field; downstream consumers should use `field_provenance` and treat unknown as unknown.

## Framework coverage in this corpus

Each cell after “routes” is the number of records where that metadata field is populated. A zero means no values were found in this corpus pass. It does not establish lack of parser support; fixture coverage is a separate question.

| Framework | Routes | Auth | Middleware | Status | Request type | Response type |
|---|---:|---:|---:|---:|---:|---:|
| Actix | 20 | 0 | 0 | 0 | 1 | 1 |
| ASP.NET attribute | 38 | 24 | 34 | 0 | 34 | 34 |
| Axum | 44 | 0 | 8 | 0 | 30 | 30 |
| CakePHP | 52 | 0 | 0 | 0 | 0 | 0 |
| Django | 20 | 0 | 0 | 0 | 0 | 0 |
| Drash | 28 | 0 | 0 | 0 | 0 | 0 |
| Echo | 19 | 0 | 0 | 0 | 0 | 0 |
| Express | 86 | 4 | 7 | 1 | 7 | 0 |
| Flask | 21 | 0 | 0 | 0 | 0 | 0 |
| Flask or FastAPI (ambiguous label) | 45 | 11 | 19 | 0 | 42 | 39 |
| Fastify | 20 | 17 | 17 | 11 | 0 | 0 |
| Flask-RESTful | 0 | — | — | — | — | — |
| Go gin | 90 | 0 | 0 | 62 | 64 | 0 |
| Go chi | 0 | — | — | — | — | — |
| Gorilla mux | 34 | 0 | 0 | 0 | 0 | 0 |
| GraphQL schema | 18 | 0 | 0 | 0 | 0 | 0 |
| Hapi | 19 | 15 | 0 | 0 | 0 | 0 |
| http4k | 24 | 0 | 0 | 0 | 0 | 0 |
| http4s | 5 | 0 | 0 | 0 | 0 | 0 |
| Javalin | 29 | 0 | 0 | 0 | 0 | 0 |
| JAX-RS | 56 | 0 | 0 | 6 | 34 | 38 |
| Ktor | 19 | 17 | 17 | 0 | 0 | 0 |
| Laravel | 43 | 0 | 0 | 0 | 7 | 0 |
| Masonite | 19 | 0 | 0 | 0 | 0 | 0 |
| Micronaut | 7 | 7 | 7 | 0 | 4 | 7 |
| Moleculer | 14 | 0 | 0 | 0 | 0 | 0 |
| NestJS | 42 | 0 | 4 | 1 | 32 | 23 |
| OpenAPI | 192 | 0 | 0 | 0 | 0 | 0 |
| Phoenix | 29 | 0 | 0 | 0 | 0 | 0 |
| Play | 21 | 0 | 0 | 0 | 0 | 0 |
| Rails | 28 | 19 | 19 | 9 | 0 | 0 |
| Rocket | 19 | 0 | 0 | 0 | 19 | 17 |
| Slim | 20 | 0 | 0 | 0 | 7 | 0 |
| Spring Boot | 60 | 0 | 0 | 4 | 39 | 41 |
| Symfony | 19 | 12 | 12 | 0 | 16 | 19 |
| Vapor | 20 | 0 | 0 | 0 | 0 | 0 |
| Yii2 | 56 | 0 | 0 | 0 | 0 | 0 |
| Koa | 0 | — | — | — | — | — |
| Sinatra | 0 | — | — | — | — | — |
| Quarkus | 0 | — | — | — | — | — |
| Tornado | 0 | — | — | — | — | — |
| aiohttp | 0 | — | — | — | — | — |
| Starlette | 0 | — | — | — | — | — |

## Payload size

Compact UTF-8 JSON projection over the same 1,276 route records. The baseline contains the original route identity fields (`method`, `path`, `framework`, `file`, `line`, `handler`, `note`, `confidence`); the upgraded view is the full compact record with empty values omitted. This is a per-record payload comparison, not a whole AIR file comparison.

| View | Bytes | Bytes per endpoint |
|---|---:|---:|
| Original route fields | 269,838 | 211.47 |
| Full records with populated metadata and provenance | 803,623 | 629.80 |

The extra populated data adds 533,785 bytes (+197.8%) on this projection. MCP query results have a 20,000-character page budget. The full-profile tool-definition test uses a separate 29,900-character limit and measured 29,880 characters locally (20 characters of slack); the 27,600 figure mentioned in review is not the limit currently encoded by that test.
