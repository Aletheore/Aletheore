# Results

Pinned client revision: `ee72eba4056392c95a27bc48d385d3f54ba38a18`.

| Measure | Result |
| --- | ---: |
| Reviewed HTTP call sites | 22 |
| Exact extracted call sites | 22 / 22 |
| Call-site precision / recall | 1.000 / 1.000 |
| Calls with at least one contract candidate | 22 / 22 |
| Candidate links | 24 |
| Unresolved calls | 0 |
| Skipped files | 0 |

Two additional compatible candidates remain: `GET /api/articles/feed` can also fit the parameterized article route, and `GET /api/articles/{slug}` can also fit the literal feed route. The static matcher retains both because source alone does not establish framework dispatch precedence. These candidates do not show that the client communicates with any particular backend.

This single pinned JavaScript client is a repeatable baseline, not a representative precision/recall estimate across supported client languages or frameworks. Extend the reviewed corpus before generalizing from this score.
