# Call-edge benchmark

Each call edge is scored against an independent oracle that shares no resolution code with the extractor:

| Language | Oracle | Truth builder | Scorer |
|---|---|---|---|
| Python | jedi `goto` (+ `infer` where goto stops at an import alias) | `oracle_python.py` | `score_python.py` |
| Go | the Go type checker (`golang.org/x/tools/go/packages`) | `go_oracle/main.go` | `score_go.py` |
| TypeScript / JavaScript | the TypeScript checker | `ts_oracle/oracle.js` | `score_ts.py` |
| Java | javac attribution (`com.sun.source`) | `java_oracle/Oracle.java` | `score_java.py` |
| Rust | rust-analyzer LSIF export (`brew install rust-analyzer`) | `oracle_rust.py` | `score_rust.py` |
| C / C++ | libclang (`pip install libclang`), targets matched by clang USR | `oracle_clang.py` | `score_c.py`, `score_cpp.py` |
| Kotlin | the Kotlin compiler's own K1 resolution (`kt_oracle/KtOracle.java`, Java so the deprecated K1 API can be called) | `kt_oracle/KtOracle.java` | `score_kt.py` |
| Swift | sourcekit-lsp `textDocument/definition` (repo must build with SwiftPM first; `Type(...)` resolves to the type itself) | `oracle_swift.py` | `score_swift.py` |
| C# | Roslyn semantic model | `cs_oracle/Program.cs` | `score_cs.py` |

Matching key: call-site file, line and column of the callee name, plus the callee's file and definition line.
Precision is over edges the oracle also resolved to an in-repo function or class ("judged"). Recall is over the oracle's
in-repo targets. Edges at positions the oracle never listed are reported as "unjudged" and left out of precision.

Known oracle gaps: jedi prefers `.pyi` stubs (stub-only targets are dropped); `go list ./...` skips nested modules;
the TypeScript oracle loads one program per repo.

Repos are pinned by the clone's HEAD at run time (`~/dev/callbench/repos`). Dev repos were read for misses.
Held-out repos were scored without reading their misses (typer, attrs, rich; gitleaks, fzf, cli; commander, fastify, axios; commons-cli, commons-codec, commons-csv; AutoMapper, serilog, Newtonsoft.Json).

## Reproducing

```sh
./fetch_repos.sh                                   # clones every repo in repos.lock at its pinned SHA
pip install jedi                                   # Python oracle
(cd go_oracle && go build -o /tmp/go_oracle .)     # Go oracle
(cd ts_oracle && npm install typescript@5.6.3)     # TypeScript oracle
javac -d /tmp/java_oracle java_oracle/Oracle.java  # Java oracle
# Kotlin oracle: javac -cp <kotlin lib jars> -d /tmp/kt_oracle kt_oracle/KtOracle.java
(cd cs_oracle && dotnet build -c Release -o /tmp/cs_oracle)  # C# oracle
python run_all.py                                  # builds missing truth, scores every repo, rewrites RESULTS.md
```

## Roles and honesty notes

- `dev`: misses were read and the extractor was tuned on them.
- `held`: scored without reading misses at first. Some were touched afterwards: attrs (the oracle was changed after it
  failed there) and Newtonsoft.Json (generic parser bugs were fixed after its wrong edges were shown). Treat their numbers
  as optimistic. commons-cli/codec/csv, AutoMapper, serilog, gitleaks, fzf, cli, commander, fastify, axios, typer and rich
  were not tuned on.
- `fresh`: added after the audit and scored once before any change. GuardClauses (C#, 0.957 on first run) and
  jackson-core (Java, 0.998) exposed two real bugs, both fixed afterwards: overloads that differ only by generic
  constraints, and comments inside argument lists being counted as arguments. Their current numbers are post-fix.
- Counters: `call_sites = edges + external + unresolved` up to edges shared by several sites. `external` means the target
  is provably outside the repo (non-repo import, builtin, external receiver type); `unresolved` is everything else.
- C# `#if` branches are evaluated with no symbols defined unless `csharp_defines` / `--csharp-define` is given.
