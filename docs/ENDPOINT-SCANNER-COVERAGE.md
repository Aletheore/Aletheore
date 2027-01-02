# Endpoint scanner coverage and evaluation

Route discovery and metadata quality are measured separately. Corpus field counts show how often the scanner filled a field; they do not, by themselves, establish correctness.

## Endpoint benchmark

I reran the Express and Flask apps from `~/dev/aletheore-benchmarks-work/endpoint_benchmark`. Their checked-in truth files contain 19 Express and 23 Flask routes. Parameter syntax and trailing slashes were normalized for comparison; Express `ALL` is the scanner's `ANY` method. Flask's implicit `HEAD /health` is the sole extra scanner candidate.

|App|Predicted|Truth|Correct|Precision|Recall|
|---|---:|---:|---:|---:|---:|
|Express|19|19|19|100%|100%|
|Flask|24|23|23|95.8%|100%|

The benchmark truth labels routes, not auth, status codes, or payload types. The Express fixture's source declares `express.json()` as the shared middleware; the scanner carried that declaration to 19/19 routes (100% source-declaration precision). Neither app produced auth, status, request-type, or response-type claims, so precision for those fields is undefined on this benchmark, not 100%.

|Metadata field|Predictions|Source-supported predictions|Precision|
|---|---:|---:|---:|
|Auth|0|0|Not measurable (no predictions)|
|Middleware|19|19|100%|
|Status codes|0|0|Not measurable (no predictions)|
|Request type|0|0|Not measurable (no predictions)|
|Response type|0|0|Not measurable (no predictions)|

The benchmark source also contains no route-level auth enforcement, explicit response status, or typed request/response declarations. Those facts make omitted fields consistent with these two fixtures, but do not establish the scanner's precision on protected or typed routes.

## 46-repository RealWorld corpus

The local corpus at `~/dev/endpoint-realworld-corpus` contains 46 repositories. A fresh `map_api_endpoints` pass completed on all 46 without scan exceptions and returned 1,276 candidates. Filled field counts are 126 auth, 144 middleware, 94 status-code lists (159 individual codes), 336 request types, and 249 response types.

The checks below inspect source declarations rather than treating absent labels as negatives. The 126 populated auth fields break down into 51 `required: true` declarations, 9 `required: false` declarations, and 66 `required: null` candidates. The 60 boolean claims come from policy/configuration syntax; the 66 unknowns are name-based middleware or callback hints and are excluded from auth precision. Name-only hints such as `authenticate_optional` now stay unknown. All 159 individual status values were source-checked. Handler signatures corroborated 336/336 request-type and 249/249 response-type values after removing untyped parameter names and empty parameter-list artifacts. These are source-grounded extraction checks, not runtime authorization tests or independently curated semantic gold labels; they do not measure recall.

|Field / claim|Corpus claims checked|Source-supported|Precision on checked claims|Scope|
|---|---:|---:|---:|---|
|Auth `required: true`|51|51|100% source-policy match|39 decorator/attribute declarations and 12 required-auth configs; runtime enforcement and recall not tested|
|Auth `required: false`|9|9|100% source-policy match|7 anonymous/optional declarations and 2 explicit `required=False` dependencies; runtime behavior not tested|
|Auth `required: null`|66|—|Not scored|Name-based middleware/callback hints only; no protected/open boolean is asserted|
|Middleware|144|144|100% evidence-location check|Declaration evidence is present; independent runtime execution/attachment labels are unavailable|
|Status codes|159 values|159|100% source check|Declared/returned values, not all possible runtime statuses|
|Request type|336|336|100% signature check|Handler parameter annotations/declarations|
|Response type|249|249|100% signature check|Handler return annotations/declarations|

These checks measure source-level extraction precision on fields that have declarations to verify. They are not a corpus-wide runtime benchmark: the corpus has no independent labels for omissions, middleware execution, or policies supplied outside the repository. Auth remains the highest-risk field; downstream consumers should use `field_provenance` and treat unknown as unknown.

## Multi-framework fixture scan

I also scanned the source apps in `benchmarks/otel-map/apps/` with the current endpoint scanner, ignoring vendored/build directories and test routes. This checks parser reach and metadata population on these fixtures; it does not score metadata correctness. Each fixture has ten declared routes. The Express HTTP-only entry shares the Express app source.

|Framework fixture|Routes found|Auth|Middleware|Status|Request type|Response type|
|---|---:|---:|---:|---:|---:|---:|
|Actix|10|0|3|0|5|10|
|aiohttp|10|0|0|0|0|0|
|ASP.NET Core|10|0|8|0|5|8|
|Django|10|0|0|0|0|0|
|Echo|10|0|10|10|10|10|
|Express|10|0|0|0|0|0|
|Express HTTP-only variant|10|0|0|0|0|0|
|Falcon|10|0|0|0|0|0|
|FastAPI|10|0|0|1|5|0|
|Fastify|10|0|0|1|0|0|
|Fiber|10|0|0|0|0|0|
|Flask|10|0|0|0|0|0|
|Gin|10|0|10|10|10|0|
|Hono|10|0|0|1|0|0|
|Koa|10|0|0|0|0|0|
|Laravel|10|0|0|1|4|0|
|NestJS|10|0|0|1|5|0|
|Next.js|10|0|0|0|0|0|
|Rails|10|0|8|0|0|0|
|Sinatra|10|0|0|0|0|0|
|Spring Boot|10|0|0|1|5|10|
|Starlette|10|0|0|0|0|0|
|Tornado|10|0|0|0|0|0|

The zero cells mean that the scanner found no value for that field in this fixture's source. Frameworks absent from these sample apps are shown in the RealWorld corpus table below; a zero route count there is corpus absence, not proof of unsupported syntax. Auth is zero across these small OTEL apps, so the RealWorld auth declarations above provide the available positive source checks.

## Framework coverage in this corpus

Each cell after “routes” is the number of records where that metadata field is populated. A zero means no values were found in this corpus pass. It does not establish lack of parser support; fixture coverage is a separate question.

|Framework|Routes|Auth|Middleware|Status|Request type|Response type|
|---|---:|---:|---:|---:|---:|---:|
|Actix|20|0|0|0|1|1|
|ASP.NET attribute|38|24|34|0|34|34|
|Axum|44|0|8|0|30|30|
|CakePHP|52|0|0|0|0|0|
|Django|20|0|0|0|0|0|
|Drash|28|0|0|0|0|0|
|Echo|19|0|0|0|0|0|
|Express|86|4|7|1|7|0|
|Flask|21|0|0|0|0|0|
|Flask or FastAPI (ambiguous label)|45|11|19|0|42|39|
|Fastify|20|17|17|11|0|0|
|Flask-RESTful|0|—|—|—|—|—|
|Go gin|90|0|0|62|64|0|
|Go chi|0|—|—|—|—|—|
|Gorilla mux|34|0|0|0|0|0|
|GraphQL schema|18|0|0|0|0|0|
|Hapi|19|15|0|0|0|0|
|http4k|24|0|0|0|0|0|
|http4s|5|0|0|0|0|0|
|Javalin|29|0|0|0|0|0|
|JAX-RS|56|0|0|6|34|38|
|Ktor|19|17|17|0|0|0|
|Laravel|43|0|0|0|7|0|
|Masonite|19|0|0|0|0|0|
|Micronaut|7|7|7|0|4|7|
|Moleculer|14|0|0|0|0|0|
|NestJS|42|0|4|1|32|23|
|OpenAPI|192|0|0|0|0|0|
|Phoenix|29|0|0|0|0|0|
|Play|21|0|0|0|0|0|
|Rails|28|19|19|9|0|0|
|Rocket|19|0|0|0|19|17|
|Slim|20|0|0|0|7|0|
|Spring Boot|60|0|0|4|39|41|
|Symfony|19|12|12|0|16|19|
|Vapor|20|0|0|0|0|0|
|Yii2|56|0|0|0|0|0|
|Koa|0|—|—|—|—|—|
|Sinatra|0|—|—|—|—|—|
|Quarkus|0|—|—|—|—|—|
|Tornado|0|—|—|—|—|—|
|aiohttp|0|—|—|—|—|—|
|Starlette|0|—|—|—|—|—|

## Endpoint metadata accuracy

`request_type`, `response_type`, `middleware`, `status_codes` and `auth` are scored against planted truth in 17 framework fixtures and,
for auth, against the RealWorld spec. Definitions: `request_type` is the request payload type; `response_type` is the declared body
type with transport wrappers removed and `none` for void, error and framework response classes; `middleware` excludes routing,
documentation and access-control attributes (those are `auth`). `auth.required` is `true` or `false` only when a framework construct
or the body of a repository-defined middleware states it; otherwise it is `null`. Results and limits are in
[benchmarks/endpoint-metadata/README.md](../benchmarks/endpoint-metadata/README.md). Known gaps: auth set by global security
configuration, route groups or controller constructors outside the route file (Spring family, most PHP frameworks, Axum, Actix, Rocket,
Gin, Echo), and flag-selected dependency factories.

## Payload size

Compact UTF-8 JSON projection over the same 1,276 route records. The baseline contains the original route identity fields (`method`, `path`, `framework`, `file`, `line`, `handler`, `note`, `confidence`); the upgraded view is the full compact record with empty values omitted. This is a per-record payload comparison, not a whole AIR file comparison.

|View|Bytes|Bytes per endpoint|
|---|---:|---:|
|Original route fields|269,838|211.47|
|Full records with populated metadata and provenance|803,636|629.81|

The extra populated data adds 533,798 bytes (+197.8%) on this projection. MCP query results have a 20,000-character page budget. The full-profile tool-definition test uses a separate 29,900-character limit and measured 29,880 characters locally (20 characters of slack); the 27,600 figure mentioned in review is not the limit currently encoded by that test.
