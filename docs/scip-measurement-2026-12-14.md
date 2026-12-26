# SCIP exact edges: stage 1 measurement (2026-12-14)

Tree-sitter alone (`map_call_graph(repo)`) against tree-sitter plus a real SCIP index (`map_call_graph(repo, scip_paths=[...])`),
scored against compiler truth in `~/dev/callbench/truth` (non-test code). Indexers: scip-typescript 0.6.2, scip-go 0.2.10,
rust-analyzer 37721d1413 (2026-11-22). Indexes built in scratch copies of the repos.

"Site recall" = share of truth call sites where our edge at that line names the right callee file.
"P on shared sites" = of the sites where both we and the truth have an answer, how often the file agrees.

| Repo (language) | Site recall, tree-sitter | Site recall, merged | File-pair R / P, tree-sitter | File-pair R / P, merged | Def R / P, tree-sitter | Def R / P, merged | P on shared sites |
| --- | --- | --- | --- | --- | --- | --- | --- |
| hono (TS) | .77 | .77 | .81 / .99 | .82 / .98 | .89 / 1.00 | .90 / .99 | 1.00 |
| redux (TS) | .97 | .97 | .90 / .60 | .90 / .56 | .68 / .39 | .68 / .38 | 1.00 |
| uuid (TS) | 1.00 | 1.00 | 1.00 / 1.00 | 1.00 / .93 | .71 / 1.00 | .71 / .94 | 1.00 |
| chi (Go) | .97 | **1.00** | 1.00 / .38 | 1.00 / .37 | .96 / .72 | **1.00** / .70 | 1.00 |
| cobra (Go) | .94 | **1.00** | 1.00 / .97 | 1.00 / .97 | .96 / 1.00 | **1.00** / .96 | 1.00 |
| anyhow (Rust) | .85 | **.97** | .82 / 1.00 | **.91** / 1.00 | .64 / 1.00 | **.80** / .76 | 1.00 |

## Reading it

- **Recall is never below tree-sitter.** Go and Rust gain clearly (cobra and chi reach 1.00 site recall; anyhow .85 to .97).
  TypeScript is flat: scip-typescript marks arrow functions, class properties and object methods as Property or Variable
  kinds, so few of its references count as calls on their own, and tree-sitter's edges stay where the index is silent.
- **Precision on shared sites is 1.00 on every repo.** The raw precision columns dip a little on uuid (.93), cobra (.96)
  and anyhow (def .76) because merged graphs contain more edges at sites the truth set does not list. A hand check of
  anyhow's extra edges found function-pointer references (`object_ref: object_ref::<T>,`) and an implicit `deref`: a SCIP
  reference to a callable is not always a call. The spec's strict "precision never below tree-sitter" is therefore not
  met on those raw columns; whether this is acceptable is the open decision.
- **Time:** merging adds under 0.3 s on every repo except hono (9.3 MB index, 327 files): 1.5 s to 2.5 s.
- **kind reliability:** across all six indexes, zero method symbols had `kind` unset, so the descriptor-suffix fallback never
  fired. Position encoding: scip-typescript UTF-16, scip-go and rust-analyzer UTF-8.

## Update: after the precision fix and Java

A SCIP reference now becomes an edge only when the source reads as a call. Same six repos: recall unchanged, raw precision
restored (uuid file-pair .93 to 1.00, cobra def .96 to 1.00, anyhow def .76 to .98). Java added, indexed with `scip-javac`
(`-Xplugin:scip`) plus `scip-java aggregate` on JDK 21:

| Repo (language) | Site recall, tree-sitter | Site recall, merged | Def R / P, tree-sitter | Def R / P, merged |
| --- | --- | --- | --- | --- |
| commons-cli (Java) | .82 | **.98** | .78 / 1.00 | **.97** / 1.00 |
| commons-csv (Java) | .71 | **.88** | .77 / 1.00 | **.97** / .95 |

So 8 repos across 4 languages were scored. commons-csv was compiled with one dependency version off (one compile error);
the plugin still indexed 12 files.

## Not measured (superseded by the update above for Java)

- **Java via `scip-java index`.** It wrote no index for commons-csv, commons-cli (Apache parent POMs configure the compiler
  themselves) and fails on gson (`-Werror` under newer JDKs); it works on a plain Maven project. Gson was not scored.
- ky and axios: scip-typescript's inferred config indexed only declaration files (axios) or nothing (ky); not scored.

## Bugs real indexes found (fixed, each with a test)

1. Validation rejected every scip-typescript and rust-analyzer document: whole-file ranges end at `(line_count, 0)`.
2. Go interface calls were dropped: Go uses kind `MethodSpecification` (67), not `Method`.
3. Per-file replacement collapsed TypeScript recall (hono .77 to .03): replaced by per call site merging.

## Notes

- The SCIP indexers moved to the `scip-code` GitHub organization (`scip-go`'s module path changed); `sourcegraph/*` URLs redirect.

## Update: Python, C and C# (scored 2026-12-14, tools run from the shipped, pinned copies)

Same scorer and truth as above. Site(file) recall is the share of truth call sites whose callee file is found; "line" is the
share where the callee line also matches; Def P is precision on callee definitions.

| Repo (language) | Site recall own to merged | Site, line match | Def P own to merged |
| --- | --- | --- | --- |
| flask (Python) | .78 to .85 | .76 to .81 | .93 to .88 |
| click | .80 to .89 | .74 to .79 | .92 to .88 |
| requests | .90 to .92 | .83 to .80 | .93 to .89 |
| jinja | .88 to .97 | .84 to .92 | .90 to .88 |
| attrs | .79 to .84 | .74 to .79 | .93 to .91 |
| cJSON (C) | 1.00 to .98 | 1.00 to .98 | 1.00 to 1.00 |
| parson (C) | 1.00 to 1.00 | 1.00 to 1.00 | 1.00 to 1.00 |
| AutoMapper (C#) | .82 to .82 | .82 to .81 | .77 to .77 |
| Dapper | .88 to .88 | .88 to .86 | 1.00 to .99 |
| Polly | .86 to .85 | .86 to .81 | .75 to .73 |

- Python gains recall on every repo (up to +9 points) at a small cost in definition precision.
- C gains nothing: Aletheore's own C analysis already finds every call site in these two repos.
- C# is neutral to slightly worse: file-level recall is unchanged, and callee lines drift on some members.
- Ruby could not be scored: the benchmark has no Ruby ground truth.

Two bugs found while scoring and fixed: Python indexing failed on folders that are not git repositories, and a reference to
a type (`new Foo()`) replaced a constructor edge with the type's line (it now leaves a same-file edge alone).
