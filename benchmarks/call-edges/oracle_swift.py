"""Ground truth for Swift call edges from sourcekit-lsp (`textDocument/definition` at every call-site name).

usage: oracle_swift.py <repo> <out.json>       (the repo must build with SwiftPM: run `swift build` first)
Every call_expression's callee name is looked up; targets outside the repo (and under .build) are dropped.
"""
import json, os, subprocess, sys, threading, time
from pathlib import Path
from urllib.parse import unquote, urlparse

import tree_sitter_swift as tss
from tree_sitter import Language, Parser

repo = Path(sys.argv[1]).resolve()
out_path = sys.argv[2]
proc = subprocess.Popen(["sourcekit-lsp"], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
lock = threading.Lock()
pending: dict[int, dict] = {}
events = {}
next_id = [1]

def reader():
    buf = proc.stdout
    while True:
        headers = {}
        line = buf.readline()
        if not line:
            return
        while line.strip():
            k, _, v = line.decode().partition(":")
            headers[k.strip().lower()] = v.strip()
            line = buf.readline()
        body = buf.read(int(headers["content-length"]))
        msg = json.loads(body)
        if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
            with lock:
                pending[msg["id"]] = msg
                ev = events.get(msg["id"])
            if ev:
                ev.set()
        elif "method" in msg and "id" in msg:
            send({"jsonrpc": "2.0", "id": msg["id"], "result": None})

def send(obj):
    data = json.dumps(obj).encode()
    proc.stdin.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
    proc.stdin.flush()

def request(method, params, timeout=60):
    rid = next_id[0]; next_id[0] += 1
    ev = threading.Event(); events[rid] = ev
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    if not ev.wait(timeout):
        return None
    return pending.pop(rid, {}).get("result")

threading.Thread(target=reader, daemon=True).start()
request("initialize", {"processId": os.getpid(), "rootUri": repo.as_uri(), "capabilities": {}, "workspaceFolders": [{"uri": repo.as_uri(), "name": "r"}]}, 120)
send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
time.sleep(3)

parser = Parser(Language(tss.language()))
skip = {".build", ".git", "Pods", "Carthage"}
# One entry per real file, recorded under its real path: the extractor skips symlinks, so truth listed under a symlinked
# path (KeychainAccess's Sources/Keychain.swift) could never be matched. The symlinked path is still the one opened,
# because it is the one the SwiftPM target compiles.
files = {}
for p in sorted(repo.rglob("*.swift"), key=lambda p: (p.is_symlink(), p)):
    real = p.resolve()
    if set(p.relative_to(repo).parts) & skip or not real.is_relative_to(repo):
        continue
    if p.is_symlink() or real not in files:
        files[real] = p
results = []
for real, f in sorted(files.items()):
    src = f.read_bytes()
    root = parser.parse(src).root_node
    sites = []
    stack = [root]
    while stack:
        n = stack.pop(); stack.extend(n.children)
        if n.type != "call_expression" or not n.children:
            continue
        c0 = n.children[0]
        name = None
        if c0.type == "simple_identifier":
            name = c0
        elif c0.type == "navigation_expression":
            suf = c0.child_by_field_name("suffix")
            if suf is not None:
                name = suf.child_by_field_name("suffix") or (suf.named_children[-1] if suf.named_children else None)
        if name is not None:
            sites.append(name)
    if not sites:
        continue
    uri = f.as_uri()
    send({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": uri, "languageId": "swift", "version": 1, "text": src.decode(errors="ignore")}}})
    rel = str(real.relative_to(repo))
    for name in sites:
        line, col = name.start_point
        # LSP columns are UTF-16 code units
        text_line = src.split(b"\n")[line].decode(errors="ignore")
        ucol = len(src.split(b"\n")[line][:col].decode(errors="ignore").encode("utf-16-le")) // 2
        res = request("textDocument/definition", {"textDocument": {"uri": uri}, "position": {"line": line, "character": ucol}}, 30)
        locs = res if isinstance(res, list) else ([res] if res else [])
        tg = []
        for loc in locs:
            u = loc.get("uri") or loc.get("targetUri")
            r = loc.get("range") or loc.get("targetSelectionRange")
            if not u or not r:
                continue
            p = Path(unquote(urlparse(u).path)).resolve()
            try:
                trel = str(p.relative_to(repo))
            except ValueError:
                continue
            if ".build" in Path(trel).parts:
                continue
            tg.append([trel, r["start"]["line"] + 1, "function"])
        results.append({"file": rel, "line": line + 1, "col": col, "targets": tg})
    send({"jsonrpc": "2.0", "method": "textDocument/didClose", "params": {"textDocument": {"uri": uri}}})
json.dump(results, open(out_path, "w"))
print(len(results), "call sites;", sum(1 for x in results if x["targets"]), "resolve in-repo")
try:
    request("shutdown", None, 5); send({"jsonrpc": "2.0", "method": "exit"})
except Exception:
    pass
