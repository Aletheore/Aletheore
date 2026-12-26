"""Transparent stdio proxy for an MCP server: forwards every line both ways and logs tool-call latency and size.

usage: mcp_proxy.py LOGFILE -- command args...
"""
import json, subprocess, sys, threading, time  # nosec B404 - benchmark script

log_path = sys.argv[1]
cmd = sys.argv[sys.argv.index("--") + 1:]
proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, bufsize=0)  # nosec B603 - benchmark script, runs the command line it is given
t0 = time.perf_counter()
pending: dict = {}
log = open(log_path, "a", buffering=1)


def emit(rec):
    rec["t"] = round(time.perf_counter() - t0, 4)
    log.write(json.dumps(rec) + "\n")


def pump_in():
    for line in sys.stdin.buffer:
        try:
            m = json.loads(line)
            if "id" in m and "method" in m:
                pending[m["id"]] = (m["method"], (m.get("params") or {}).get("name"), time.perf_counter(), (m.get("params") or {}).get("arguments"))
        except Exception:  # nosec B110 - a log line must never break the proxy
            pass
        proc.stdin.write(line)
        proc.stdin.flush()
    proc.stdin.close()


threading.Thread(target=pump_in, daemon=True).start()
for line in proc.stdout:
    try:
        m = json.loads(line)
        if "id" in m and m["id"] in pending and "method" not in m:
            method, name, t, args = pending.pop(m["id"])
            emit({"method": method, "tool": name, "ms": round(1000 * (time.perf_counter() - t), 1), "bytes": len(line),
                  "error": bool(m.get("error") or (m.get("result") or {}).get("isError")), "args": args if method == "tools/call" else None})
    except Exception:  # nosec B110 - a log line must never break the proxy
        pass
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
