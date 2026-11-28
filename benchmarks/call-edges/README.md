# Call-edge benchmark

Each call edge is scored against an independent oracle that shares no resolution code with the extractor:

| Language | Oracle | Truth builder | Scorer |
|---|---|---|---|
| Python | jedi `goto` (+ `infer` where goto stops at an import alias) | `oracle_python.py` | `score_python.py` |
| Go | the Go type checker (`golang.org/x/tools/go/packages`) | `go_oracle/main.go` | `score_go.py` |
| TypeScript / JavaScript | the TypeScript checker | `ts_oracle/oracle.js` | `score_ts.py` |
| Java | javac attribution (`com.sun.source`) | `java_oracle/Oracle.java` | `score_java.py` |
| C# | Roslyn semantic model | `cs_oracle/Program.cs` | `score_cs.py` |

Matching key: call-site file, line and column of the callee name, plus the callee's file and definition line.
Precision is over edges the oracle also resolved to an in-repo function or class ("judged"). Recall is over the oracle's
in-repo targets. Edges at positions the oracle never listed are reported as "unjudged" and left out of precision.

Known oracle gaps: jedi prefers `.pyi` stubs (stub-only targets are dropped); `go list ./...` skips nested modules;
the TypeScript oracle loads one program per repo.

Repos are pinned by the clone's HEAD at run time (`~/dev/callbench/repos`). Dev repos were read for misses.
Held-out repos were scored without reading their misses (typer, attrs, rich; gitleaks, fzf, cli; commander, fastify, axios; commons-cli, commons-codec, commons-csv; AutoMapper, serilog, Newtonsoft.Json).
