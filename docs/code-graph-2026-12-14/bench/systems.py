"""Systems layer, no model: spawn the Aletheore MCP server and time it, index arm against air.json arm.

usage: systems.py REPO OUT.json [--reps N]
Cold: a fresh server process each time; time to initialize, then to the first call of each tool (the first call is where
the evidence is loaded). Warm: the same process answers the whole question set; per-call latency by tool.
"""
import json, os, subprocess, sys, time, statistics  # nosec B404 - benchmark script
from pathlib import Path

S = "/private/tmp/claude-501/s/193838886750/scratchpad"
# BENCH_SRC and BENCH_PY point the benchmark at another checkout and interpreter; the defaults are the original machine's
SRC = os.environ.get("BENCH_SRC", "/Users/arihantkaul/dev/aletheore-wt-usages-index/src")
PY = os.environ.get("BENCH_PY", f"{S}/usagesenv/bin/python")
repo, out = sys.argv[1], sys.argv[2]
reps = int(sys.argv[sys.argv.index("--reps") + 1]) if "--reps" in sys.argv else 5
tasks = [t for t in json.loads((Path(__file__).parent / "tasks.json").read_text()) if t["repo"] == Path(repo).name]


class Server:
    def __init__(self, arm):
        env = dict(os.environ, PYTHONPATH=SRC)
        if arm == "before":
            env["ALETHEORE_NO_CODE_GRAPH_READS"] = "1"
        self.t0 = time.perf_counter()
        self.p = subprocess.Popen([PY, "-c", "from aletheore.cli import app; app()", "mcp", repo], stdin=subprocess.PIPE,  # nosec B603 - benchmark script, fixed arguments
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, bufsize=0)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "bench", "version": "1"}})
        self.p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')

    def rpc(self, method, params):
        self.n += 1
        t = time.perf_counter()
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}).encode() + b"\n")
        while True:
            m = json.loads(self.p.stdout.readline())
            if m.get("id") == self.n:
                return m, (time.perf_counter() - t) * 1000

    def call(self, tool, args):
        m, ms = self.rpc("tools/call", {"name": tool, "arguments": args})
        return ms, len(json.dumps(m)), bool(m.get("error") or (m.get("result") or {}).get("isError"))

    def close(self):
        self.p.stdin.close(); self.p.wait(timeout=20)


def calls_for(task):
    """Tool calls an agent would make for this task."""
    import re
    q = task["q"]
    if "callers" in task["id"] or "callees" in task["id"]:
        fn, f = re.search(r"function (\w+) defined in (\S+)\?", q) or re.search(r"does (\w+) in (\S+) call", q), None
        fn, f = fn.group(1), fn.group(2)
        return [("aletheore_calls", {"file": f, "symbol": fn, "direction": "callers" if "callers" in task["id"] else "callees"})]
    if "dependents" in task["id"]:
        return [("aletheore_imported_by", {"target": re.search(r"module (\S+?)\? List", q).group(1)})]
    if "hotspots" in task["id"]:
        return [("aletheore_hotspots", {})]
    if "deadcode" in task["id"]:
        return [("aletheore_dead_code", {})]
    return []


result = {"repo": repo, "reps": reps}
for arm in ("before", "after"):
    cold = []
    for _ in range(reps):
        s = Server(arm)
        init_ms = (time.perf_counter() - s.t0) * 1000
        first = s.call("aletheore_hotspots", {})[0]  # the first call loads the evidence
        second = s.call("aletheore_dead_code", {})[0]  # evidence already loaded
        s.close()
        cold.append({"init_ms": init_ms, "first_call_ms": first, "second_call_ms": second})
    s = Server(arm)
    s.call("aletheore_hotspots", {})  # warm the evidence cache
    per_tool: dict[str, list[float]] = {}
    sizes: dict[str, list[int]] = {}
    for rep in range(reps):
        for t in tasks:
            for tool, args in calls_for(t):
                ms, size, err = s.call(tool, args)
                per_tool.setdefault(tool, []).append(ms); sizes.setdefault(tool, []).append(size)
    s.close()
    med = lambda xs: round(statistics.median(xs), 2)
    result[arm] = {"cold": {k: med([c[k] for c in cold]) for k in cold[0]},
                   "warm_ms_median": {k: med(v) for k, v in per_tool.items()},
                   "warm_ms_p90": {k: round(sorted(v)[int(0.9 * (len(v) - 1))], 2) for k, v in per_tool.items()},
                   "response_bytes_median": {k: int(statistics.median(v)) for k, v in sizes.items()}}
Path(out).write_text(json.dumps(result, indent=1))
print(json.dumps(result, indent=1))
