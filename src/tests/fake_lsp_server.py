"""Tiny fake LSP server for tests. MODE env: ok | hang_refs | crash_after_init | stderr_flood | slow_init | request_flood."""
import json, os, sys, time
MODE = os.environ.get("FAKE_MODE", "ok")
def send(m):
    b = json.dumps(m).encode(); sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(b) + b); sys.stdout.buffer.flush()
def read():
    n = -1
    while True:
        l = sys.stdin.buffer.readline()
        if not l: sys.exit(0)
        if l in (b"\r\n", b"\n"): break
        if l.lower().startswith(b"content-length:"): n = int(l.split(b":")[1])
    return json.loads(sys.stdin.buffer.read(n))
docs = {}
backlog = []  # client requests that arrived while we were draining replies
LOG = os.environ.get("FAKE_LOG")
while True:
    m = backlog.pop(0) if backlog else read(); meth = m.get("method")
    if LOG:
        with open(LOG, "a") as f: f.write(json.dumps(m)[:300] + "\n")
    if meth == "initialize":
        if MODE == "slow_init": time.sleep(3)
        if MODE == "stderr_flood":
            for _ in range(20000): sys.stderr.write("x" * 200 + "\n")
            sys.stderr.flush()
        # server -> client requests that MUST be answered before we reply
        send({"jsonrpc": "2.0", "id": 900, "method": "workspace/configuration", "params": {"items": [{}, {}]}})
        r = read(); assert r.get("id") == 900 and r.get("result") == [None, None], r
        send({"jsonrpc": "2.0", "id": 901, "method": "client/registerCapability", "params": {"registrations": []}}); read()
        send({"jsonrpc": "2.0", "id": m["id"], "result": {"capabilities": {}}})
    elif meth == "textDocument/didOpen":
        docs[m["params"]["textDocument"]["uri"]] = m["params"]["textDocument"]["text"]
        if MODE == "crash_after_init": sys.exit(3)
        if MODE == "request_flood" and not docs.get("_flooded"):
            # Thousands of server->client requests written before the server reads a single reply. A client whose
            # reader thread writes replies synchronously fills our stdin pipe, stops reading, and deadlocks.
            docs["_flooded"] = ""
            for i in range(4000): send({"jsonrpc": "2.0", "id": 10000 + i, "method": "workspace/configuration", "params": {"items": [{}, {}]}})
            got = 0
            while got < 4000:
                x = read()
                if "method" in x: backlog.append(x)
                else: got += 1
    elif meth == "textDocument/definition":
        # every identifier resolves to the declaration file recorded in FAKE_DECL ("uri|line0")
        u, ln = os.environ["FAKE_DECL"].rsplit("|", 1)
        send({"jsonrpc": "2.0", "id": m["id"], "result": [{"uri": u, "range": {"start": {"line": int(ln), "character": 0}, "end": {"line": int(ln), "character": 1}}}]})
    elif meth == "textDocument/references":
        if MODE == "hang_refs": continue
        uris = [u for u, t in docs.items() if "target_fn" in t]
        send({"jsonrpc": "2.0", "id": m["id"], "result": [{"uri": u, "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 3}}} for u in uris]})
    elif meth == "shutdown": send({"jsonrpc": "2.0", "id": m["id"], "result": None})
    elif meth == "exit": sys.exit(0)
    elif "id" in m: send({"jsonrpc": "2.0", "id": m["id"], "result": None})
