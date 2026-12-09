"""Rebuild truth (if missing) and score every benchmark repo; writes RESULTS.md.

usage: python run_all.py [--repos DIR] [--truth DIR]   (defaults: ~/dev/callbench/repos, ~/dev/callbench/truth)
Oracles needed: jedi (pip), Go toolchain, node+npm (ts_oracle), JDK, dotnet SDK. Build steps are in README.md.
"""
import os, re, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
arg = lambda k, d: Path(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else Path(os.path.expanduser(d))
repos, truth = arg("--repos", "~/dev/callbench/repos"), arg("--truth", "~/dev/callbench/truth")
truth.mkdir(parents=True, exist_ok=True)

# role: dev = misses were read; held = scored without reading misses (some later touched, see README); fresh = never inspected before scoring
SETS = {
    "python": ("py", "score_python.py", [("httpx", "dev"), ("click", "dev"), ("requests", "dev"), ("flask", "dev"), ("pluggy", "dev"), ("typer", "held"), ("attrs", "held"), ("rich", "held"), ("jinja", "fresh"), ("itsdangerous", "fresh"), ("tqdm", "fresh")]),
    "go": ("go", "score_go.py", [("cobra", "dev"), ("chi", "dev"), ("gin", "dev"), ("viper", "dev"), ("zap", "dev"), ("gitleaks", "held"), ("fzf", "held"), ("cli", "held"), ("logrus", "fresh"), ("testify", "fresh"), ("mux", "fresh")]),
    "typescript": ("ts", "score_ts.py", [("ky", "dev"), ("hono", "dev"), ("zod", "dev"), ("commander.js", "held"), ("fastify", "held"), ("axios", "held"), ("redux", "fresh"), ("uuid", "fresh"), ("turndown", "fresh")]),
    "java": ("java", "score_java.py", [("gson", "dev"), ("jsoup", "dev"), ("javapoet", "dev"), ("commons-cli", "held"), ("commons-codec", "held"), ("commons-csv", "held"), ("jackson-core", "fresh"), ("commons-io", "fresh"), ("commons-collections", "fresh")]),
    "rust": ("rs", "score_rust.py", [("fd", "dev"), ("mini-redis", "dev"), ("ripgrep", "dev"), ("bat", "dev"), ("anyhow", "fresh"), ("log", "fresh"), ("hyperfine", "fresh")]),
    "c": ("c", "score_c.py", [("lua", "dev"), ("cJSON", "dev"), ("zlib", "dev"), ("sds", "fresh"), ("inih", "fresh"), ("parson", "fresh")]),
    "cpp": ("cpp", "score_cpp.py", [("fmt", "dev"), ("spdlog", "dev"), ("CLI11", "dev"), ("cxxopts", "dev")]),
    "kotlin": ("kt", "score_kt.py", [("clikt", "dev"), ("kotlinx-cli", "dev"), ("mordant", "dev"), ("kotlinpoet", "dev"), ("kotlin-logging", "dev")]),
    "swift": ("sw", "score_swift.py", [("swift-log", "dev"), ("swift-argument-parser", "dev"), ("Alamofire", "dev"), ("SwiftyJSON", "dev"), ("KeychainAccess", "dev")]),
    "csharp": ("cs", "score_cs.py", [("FluentValidation", "dev"), ("Polly", "dev"), ("Humanizer", "dev"), ("AutoMapper", "held"), ("serilog", "held"), ("Newtonsoft.Json", "held"), ("Dapper", "fresh"), ("MediatR", "fresh"), ("GuardClauses", "fresh")]),
}
def _kt_cmd(r, out):
    lib = sorted(Path("/opt/homebrew/Cellar/kotlin").glob("*/libexec/lib"))[-1]
    jars = ["kotlin-compiler.jar", "kotlin-stdlib.jar", "kotlin-script-runtime.jar", "kotlin-reflect.jar", "trove4j.jar", "annotations-13.0.jar", "kotlinx-coroutines-core-jvm.jar"]
    cp = ":".join(str(lib / j) for j in jars) + ":" + os.environ.get("KT_ORACLE", "/tmp/kt_oracle")
    return ["java", "-Xmx6g", "-cp", cp, "KtOracle", str(repos / r), str(out), str(lib / "kotlin-stdlib.jar")]


BUILD = {
    "swift": lambda r, out: [sys.executable, str(here / "oracle_swift.py"), str(repos / r), str(out)],
    "kotlin": _kt_cmd,
    "c": lambda r, out: [sys.executable, str(here / "oracle_clang.py"), str(repos / r), str(out), "c"],
    "cpp": lambda r, out: [sys.executable, str(here / "oracle_clang.py"), str(repos / r), str(out), "cpp"],
    "rust": lambda r, out: [sys.executable, str(here / "oracle_rust.py"), str(repos / r), str(out)],
    "python": lambda r, out: [sys.executable, str(here / "oracle_python.py"), str(repos / r), str(out)],
    "typescript": lambda r, out: ["node", "--max-old-space-size=6000", str(here / "ts_oracle/oracle.js"), str(repos / r), str(out)],
    "csharp": lambda r, out: ["dotnet", str(Path(os.environ.get("CS_ORACLE", "/tmp/cs_oracle")) / "cs_oracle.dll"), str(repos / r), str(out)],
}
rows = ["# Call-edge results", "", "Precision is over edges the oracle judged; recall over the oracle's in-repo targets. `fresh` repos were scored once, before anything was tuned on them.", ""]
for lang, (pre, scorer, items) in SETS.items():
    rows += [f"## {lang}", "", "| repo | role | precision | recall | edges | external | unresolved |", "|---|---|---|---|---|---|---|"]
    for repo, role in items:
        tf = truth / f"{pre}_{repo}.json"
        if not tf.exists():
            if lang in BUILD:
                subprocess.run(BUILD[lang](repo, tf), check=False, capture_output=True)
            elif lang == "go":
                subprocess.run([os.environ.get("GO_ORACLE", "/tmp/go_oracle"), ".", str(tf)], cwd=repos / repo, check=False, capture_output=True)
            elif lang == "java":
                subprocess.run(["java", "-cp", os.environ.get("JAVA_ORACLE", "/tmp/java_oracle"), "Oracle", ".", str(tf)], cwd=repos / repo, check=False, capture_output=True)
        if not tf.exists():
            rows.append(f"| {repo} | {role} | n/a | n/a | | | |")
            continue
        out = subprocess.run([sys.executable, str(here / scorer), str(repos / repo), str(tf)], capture_output=True, text=True).stdout.splitlines()
        out = out[0] if out else ""
        m = re.search(r"edges (\d+).*precision ([\d.]+)\s+recall ([\d.]+)", out)
        sys.path.insert(0, str(here.parents[1] / "src"))
        from aletheore.call_edges import build_call_graph
        g = build_call_graph(repos / repo, [lang])
        rows.append(f"| {repo} | {role} | {m.group(2)} | {m.group(3)} | {m.group(1)} | {g.external} | {g.unresolved} |" if m else f"| {repo} | {role} | ? | ? | | | |")
        print(rows[-1], flush=True)
    rows.append("")
(here / "RESULTS.md").write_text("\n".join(rows) + "\n")
