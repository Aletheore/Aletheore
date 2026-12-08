# OpenTelemetry trace mapping benchmark

Scores `aletheore.trace_evidence`, which maps OpenTelemetry HTTP server spans onto the endpoints and functions the scanner found
(`aletheore ingest-traces`, `aletheore query observed`). Results and the held-out protocol are in [RESULTS.md](RESULTS.md).

## How the truth is built

Twenty-two small applications (plus one variant) run under real OpenTelemetry instrumentation and are driven with a scripted request list
(`apps/*/requests.json`). Each app reports, in response headers, the route pattern and handler its **own framework** dispatched to
(`X-Truth-Route`, `X-Truth-Handler`): Flask's `url_rule`, Express's route string, Gin's `FullPath()`, ASP.NET's `RouteEndpoint`,
Spring MVC's best-matching pattern, Rails' `route_uri_pattern`, Django's `resolver_match`, FastAPI's `scope["route"]`,
Fastify's `routeOptions`, koa-router's `_matchedRoute`, Echo's `Path()`, Sinatra's `sinatra.route`, Laravel's `$request->route()`, Falcon's `req.uri_template`, Fiber's `c.Route()`, Hono's `matchedRoutes`, Actix's `match_pattern()`, Tornado's matched rule (a handler built from it), Next.js's route file, Starlette's `Route.handle`, aiohttp's `match_info`, Nest's interceptor `req.route`. The driver sends each request with a
fresh W3C `traceparent` and records the headers beside the trace id, so every request has a span and a truth that share no code with
the mapper. Spans are exported to `collector.py` over OTLP/HTTP and stored as OTLP JSON lines.

| App | Instrumentation |
|---|---|
| `flask_app` | `opentelemetry-instrumentation-flask` |
| `django_app` | `opentelemetry-instrumentation-django` |
| `fastapi_app` | `opentelemetry-instrumentation-fastapi` |
| `express_app`, `express_http_only` | `@opentelemetry/instrumentation-http` + `-express`; the variant has the HTTP instrumentation only (no `http.route`) |
| `fastify_app`, `koa_app` | `@opentelemetry/instrumentation-http` + `@fastify/otel` / `-koa` |
| `gin_app`, `echo_app` | `otelgin`, `otelecho` |
| `spring_app` | the OpenTelemetry Java agent, unmodified |
| `aspnet_app` | `OpenTelemetry.Instrumentation.AspNetCore` |
| `starlette_app` | `opentelemetry-instrumentation-starlette` |
| `aiohttp_app` | `opentelemetry-instrumentation-aiohttp-server` |
| `nest_app` | `@opentelemetry/instrumentation-http` + `-nestjs-core` |
| `falcon_app` | `opentelemetry-instrumentation-falcon` |
| `tornado_app` | `opentelemetry-instrumentation-tornado` |
| `fiber_app` | `otelfiber` |
| `hono_app` | `@hono/otel` |
| `actix_app` | `opentelemetry-instrumentation-actix-web` |
| `next_app` | Next.js's own server spans (`next start`), exported through a registered provider |
| `laravel_app` | `open-telemetry/opentelemetry-auto-laravel` with the `opentelemetry` PHP extension |
| `rails_app`, `sinatra_app` | `opentelemetry-instrumentation-rack`, `-action_pack` / `-sinatra` |

Laravel needs the native `opentelemetry` PHP extension, which is not a plain package install. Either `pecl install opentelemetry`, or build it
without touching your PHP config: `pecl download opentelemetry`, unpack, `phpize && ./configure && make`, then put
`extension=/path/to/modules/opentelemetry.so` in a file in a directory you name with `PHP_INI_SCAN_DIR=":/that/dir"` when you run `generate.py laravel_app`.
`composer install` needs `tbachert/spi` in `allow-plugins` (it is in the app's `composer.json`) or the instrumentation silently does nothing.

## Scoring

`score.py` gives the mapper every HTTP server span of an app plus the endpoint list the scanner extracted from the app's source
(`scan_endpoints.py`), then grades the span of each request's trace: *correct*, *wrong* (a different endpoint, or an endpoint although no
route served the request), or *missed* (unmapped although a route served it, split into "the scanner never listed that route" and "the
route is listed"). Route strings are compared with a normaliser private to the scorer (`score.py`), not the mapper's.
`mappers/baseline.py` is today's exact `resolve_endpoint`; `mappers/trace_evidence.py` is the feature.

## Reproducing

```sh
# committed data is enough to score (needs only the aletheore environment):
python score.py --mapper baseline
python score.py --mapper trace_evidence          # add --verbose to list every wrong or missed request
python results.py                                # rewrites RESULTS.md

# regenerating the traces needs each app's toolchain (python, node, go, java + maven, dotnet, ruby + bundler):
pip install flask django fastapi uvicorn opentelemetry-sdk opentelemetry-exporter-otlp-proto-http \
    opentelemetry-instrumentation-flask opentelemetry-instrumentation-django opentelemetry-instrumentation-fastapi
python generate.py [app ...]                     # runs the apps, drives them, rewrites data/<app>/{traces.jsonl,truth.json}
python scan_endpoints.py                         # rewrites data/<app>/endpoints.json from the apps' source
```

`generate.py` runs each app's `setup` commands (`npm install`, `go build`, `mvn package`, `dotnet build`, `bundle install`) itself.
`src/tests/test_otel_map_benchmark.py` re-scores the committed data in CI, so a mapper regression fails without running any app.

Fastify uses `@fastify/otel` (the maintained package), with `@opentelemetry/api` pinned to 1.10.0 through npm `overrides`: `@fastify/otel` 1.0.2 needs API 1.10 while `@opentelemetry/sdk-trace-node` 2.12 still declares `<1.10`, and the other apps stay on the 0.223 family for the same reason. Revisit when the SDK's peer range catches up.
