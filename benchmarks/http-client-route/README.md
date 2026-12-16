# HTTP client route benchmark

This benchmark measures client-call extraction against 121 manually reviewed request labels in pinned, real repositories. The corpus currently covers JavaScript, TypeScript, Python, Go, and Java, including a browser client, test clients, and a declarative Java client. Each `truth-*.json` records reviewed source files, exact call-site lines, methods, paths, and expected routes for its pinned revision. Test clients are labeled as in-process integration-test traffic where that is how the project uses them. A table-driven Go call contributes one reviewed request label for each distinct literal method/path pair in its local test-data table.

Run it with an existing checkout:

```bash
PYTHONPATH=src python benchmarks/http-client-route/score.py \
  --repo realworld-react-redux=/path/to/react-redux-realworld-example-app \
  --repo realworld-drash=/path/to/deno-drash-realworld-example-app \
  --repo realworld-gin=/path/to/golang-gin-realworld-example-app \
  --repo realworld-masonite=/path/to/masonite-realworld-example-app \
  --repo realworld-micronaut=/path/to/micronaut-realworld-example-app \
  --repo realworld-nodeexpress=/path/to/node-express-realworld-example-app \
  --json /tmp/http-client-route-results.json
```

Omit the `--repo` arguments to fetch all six pinned commits into `~/dev/http-client-route-corpus/`. Full checkouts must have the exact pinned `HEAD`; source-only checkouts must contain exactly the reviewed source files and match their pinned Git blob hashes. `ALETHEORE_SRC` can point at a frozen scanner source tree while the benchmark is running. The scorer scans each repository but scores only the reviewed source files, so unrelated test and application calls do not skew precision.

Call precision and recall are exact at the checked-in call-site line and normalized method/path. Route-candidate recall asks whether each labeled call receives at least one method/path candidate. Route parameter syntaxes such as `{slug}` and `:slug` normalize to the same segment. Extra candidates are listed for review: a dynamic path can be compatible with more than one route shape, and the benchmark does not claim runtime dispatch or service identity. Synthetic route sets come from the independently reviewed labels; this benchmark measures client extraction and matching, not server route extraction.

The corpus is broader than the original single JavaScript example, but it is still a small sample and does not estimate recall across every supported language or client library. Grow it with more pinned projects and independently reviewed labels; do not treat inferred route candidates as proven service connections.
