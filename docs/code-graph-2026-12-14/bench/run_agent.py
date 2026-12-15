"""Agent layer: OpenCode drives the Aletheore MCP server (only tool it has) on each task, arm by arm.

usage: run_agent.py OUT.jsonl REPS [task-id-filter]
One record per run: wall seconds, answer text, tool calls from the timing proxy, tokens from `opencode export`.
"""
import json, os, re, subprocess, sys, time  # nosec B404 - benchmark script
from pathlib import Path

S = "/private/tmp/claude-501/s/193838886750/scratchpad"
B = f"{S}/bench"
out, reps = sys.argv[1], int(sys.argv[2])
flt = sys.argv[3] if len(sys.argv) > 3 else ""
os.environ["BENCH_MODEL"] = "nvidia/nemotron-3-super-120b-a12b"
sys.path.insert(0, B)
import cfg

key = ""
for line in open(os.path.expanduser("~/.hermes/.env")):
    if line.startswith("OPENROUTER_API_KEY="):
        key = line.split("=", 1)[1].strip().strip("\"' ")
        break
env_base = dict(os.environ, OPENROUTER_API_KEY=key)
tasks = [t for t in json.loads(Path(f"{B}/tasks.json").read_text()) if flt in t["id"]]
PROMPT = ("You can only use the aletheore_* tools (no shell, no file reading). {q} "
          "Answer with the final list only, one item per line, no commentary.")


def tokens(session_id):
    try:
        d = json.loads(subprocess.run(["opencode", "export", session_id], capture_output=True, text=True, timeout=60, env=env_base).stdout)  # nosec B603 B607 - benchmark script, fixed arguments
    except Exception:
        return None
    tot = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cost": 0.0}
    for m in d.get("messages", []):
        info = m.get("info", m)
        t = info.get("tokens") or {}
        tot["input"] += t.get("input", 0); tot["output"] += t.get("output", 0); tot["reasoning"] += t.get("reasoning", 0)
        tot["cache_read"] += (t.get("cache") or {}).get("read", 0)
        tot["cost"] += info.get("cost") or 0
    return tot


order = []
for rep in range(reps):
    for i, t in enumerate(tasks):
        arms = ("before", "after") if (i + rep) % 2 == 0 else ("after", "before")  # alternate who goes first
        for arm in arms:
            order.append((t, arm, rep))
done = {(r["task"], r["arm"], r["rep"]) for r in map(json.loads, open(out))} if Path(out).exists() else set()
for t, arm, rep in order:
    if (t["id"], arm, rep) in done:
        continue
    repo = f"{S}/cg/{t['repo']}"
    log = f"{B}/logs/{t['id']}-{arm}-{rep}.log"
    Path(log).parent.mkdir(exist_ok=True)
    Path(log).unlink(missing_ok=True)
    env = dict(env_base, OPENCODE_CONFIG_CONTENT=cfg.config(repo, arm, log))
    t0 = time.perf_counter()
    try:
        p = subprocess.run(["opencode", "run", "--pure", "--print-logs", "--log-level", "INFO", "-m", f"openrouter/{cfg.MODEL}",  # nosec B603 B607 - benchmark script, fixed arguments
                            PROMPT.format(q=t["q"])], cwd=repo, env=env, capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)
        txt, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        txt, err, rc = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout", 124
    wall = time.perf_counter() - t0
    sid = re.search(r"session\.id=(ses_\w+)", err or "")
    calls = [json.loads(l) for l in open(log)] if Path(log).exists() else []
    tc = [c for c in calls if c["method"] == "tools/call"]
    rec = {"task": t["id"], "arm": arm, "rep": rep, "wall_s": round(wall, 2), "rc": rc, "answer": re.sub(r"\x1b\[[0-9;]*m", "", txt),
           "tool_calls": [{"tool": c["tool"], "ms": c["ms"], "bytes": c["bytes"], "error": c["error"], "args": c["args"]} for c in tc],
           "tokens": tokens(sid.group(1)) if sid else None}
    with open(out, "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    print(t["id"], arm, rep, f"{wall:.0f}s calls={len(tc)}", flush=True)
print("ALL DONE", flush=True)
