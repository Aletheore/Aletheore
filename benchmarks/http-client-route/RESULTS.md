# Results

Scored against the pinned revisions and reviewed source files in `corpus.txt` on 2026-12-16.

| Project | Language | Reviewed sites | Exact | Call precision / recall | Route-candidate recall | Extra compatible candidates |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| React Redux RealWorld | JavaScript | 22 | 22 | 1.000 / 1.000 | 1.000 | 2 |
| Drash RealWorld | JavaScript | 15 | 15 | 1.000 / 1.000 | 1.000 | 0 |
| Gin RealWorld | Go | 80 | 80 | 1.000 / 1.000 | 1.000 | 7 |
| Masonite RealWorld | Python | 2 | 2 | 1.000 / 1.000 | 1.000 | 0 |
| Micronaut RealWorld | Java | 1 | 1 | 1.000 / 1.000 | 1.000 | 0 |
| Node Express RealWorld | TypeScript | 1 | 1 | 1.000 / 1.000 | 1.000 | 0 |
| **Total** | **5 language families** | **121** | **121** | **1.000 / 1.000** | **1.000** | **9** |

The Gin sample's table-driven request at line 674 expands to 20 distinct method/path pairs from literal rows in the local anonymous-struct slice. The other 23 dynamic Go URLs in this source file are resolved to inferred path templates from `fmt.Sprintf` or string concatenation. Dynamic or computed table rows remain unresolved.

The benchmark scores only the manually reviewed source files. It uses synthetic route sets built from the independently labeled expected routes, so these figures measure call extraction and matching against known method/path pairs; they do not measure server-route extraction completeness, and the extra-candidate count is limited to that reviewed route set. Several samples are integration tests that invoke the service in-process. Matching those calls to routes does not prove a cross-service connection.

This is an expanded, reproducible sample of 121 reviewed request labels across six projects and five language families, not a statistically representative estimate across all 30 supported language families or all client libraries. Existing per-language adapter fixtures check suffix and dynamic-path coverage; add more pinned projects before generalizing these repository scores.
