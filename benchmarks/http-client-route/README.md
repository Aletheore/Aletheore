# HTTP client route benchmark

This benchmark measures client-call extraction against a manually reviewed set of request call sites in one pinned, real application. The expected method, source line, normalized path, and matching API operation are recorded in `truth.json`; the client and truth file must point at the same pinned revision.

Run it with an existing checkout:

```bash
PYTHONPATH=src python benchmarks/http-client-route/score.py \
  --repo /path/to/react-redux-realworld-example-app \
  --json /tmp/http-client-route-results.json
```

Without `--repo`, the script fetches the pinned commit into `~/dev/http-client-route-corpus/`. `ALETHEORE_SRC` can point at a frozen scanner source tree while the benchmark is running.

Call precision and recall are exact at the checked-in call-site line and normalized method/path. Contract-candidate recall asks whether each labeled call receives at least one path/method candidate. Extra candidates are listed for review: a dynamic path can be compatible with more than one route shape, and the benchmark does not claim runtime dispatch or service identity.

This is a reproducible baseline, not a representative estimate across all supported languages or client frameworks. Grow it only with additional pinned clients and independently reviewed labels; do not treat inferred route candidates as proven service connections.
