"""Exact call edges for every supported language. A call is resolved only when the evidence proves its target:
  1. a bare call whose name is defined once in the caller's own class or file, or else once among the files it can see
     (what it imports plus the other files in its directory, which share a package or module in most languages);
  2. `this.f()` / `self.f()` / `super.f()` resolved inside the enclosing class, then its file;
  3. `Type.f()` / `Type::f()` where `Type` is a class defined once in sight, resolved to a member of that class;
  4. `new Type(...)` / `Type(...)` resolved to the class definition.
Anything else (a call through a variable, a chain, a name defined in several places) is left unresolved and counted, never
guessed. Python keeps its richer resolver (`aletheore.scanner.py_calls`)."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

from aletheore.scanner.call_sites import call_sites

SIDECAR = "call-edges.json"
VERSION = 1
_PARENT = {"super", "base", "parent"}
_SELF = {"this", "self", "cls", "static"}


class _Defs:
    """Definitions by name, and the class (type) ranges that contain members, built once from the scan's symbols."""

    def __init__(self, modules: dict[str, dict]):
        self.modules = modules
        self.by_name: dict[str, list[tuple[str, int, int, str]]] = defaultdict(list)    # name -> (path, start, end, kind)
        self.dir_files: dict[str, list[str]] = defaultdict(list)
        for path, m in modules.items():
            self.dir_files[path.rsplit("/", 1)[0] if "/" in path else ""].append(path)
            syms = m.get("symbols") or {}
            for f in syms.get("functions") or []:
                self.by_name[f["name"]].append((path, f["start_line"], f["end_line"], "function"))
            for c in syms.get("classes") or []:
                self.by_name[c["name"]].append((path, c["start_line"], c["end_line"], "class"))

    def sight(self, path: str) -> list[str]:
        """Files a call in `path` can reach by bare name: itself, what it imports, and its directory."""
        m = self.modules.get(path) or {}
        seen = {path, *(m.get("imports") or [])}
        seen.update(self.dir_files.get(path.rsplit("/", 1)[0] if "/" in path else "", ()))
        return list(seen)

    def inside_class(self, path: str, d) -> bool:
        classes = (self.modules.get(path) or {}).get("symbols", {}).get("classes") or []
        return any(c["start_line"] <= d[1] and d[2] <= c["end_line"] and (c["start_line"], c["end_line"]) != (d[1], d[2]) for c in classes)

    def enclosing_classes(self, path: str, line: int) -> list[tuple[str, int, int]]:
        classes = (self.modules.get(path) or {}).get("symbols", {}).get("classes") or []
        hit = [(c["name"], c["start_line"], c["end_line"]) for c in classes if c["start_line"] <= line <= c["end_line"]]
        return sorted(hit, key=lambda c: c[2] - c[1])

    def enclosing(self, path: str, line: int):
        """(innermost function, innermost class) containing `line` in `path`, as (name, start, end) or None."""
        syms = (self.modules.get(path) or {}).get("symbols") or {}
        def inner(items):
            best = None
            for s in items:
                if s["start_line"] <= line <= s["end_line"] and (best is None or s["end_line"] - s["start_line"] < best[2] - best[1]):
                    best = (s["name"], s["start_line"], s["end_line"])
            return best
        return inner(syms.get("functions") or []), inner(syms.get("classes") or [])


def _unique(cands):
    # Overloads and declaration/definition pairs in one file are the same place; two files or two kinds are not.
    spots = {(p, k) for p, _s, _e, k in cands}
    if len(spots) != 1:
        return None
    return sorted(cands, key=lambda c: c[1])[0]


def resolve_file(path: str, source: bytes, defs: _Defs) -> list[dict]:
    """Every call in one file. `how` says how far the target is proven: "exact" (the language's own scoping rules give
    one answer: the enclosing types, this file's top-level functions, `Type.member`, `new Type`) or "inferred" (the name
    is defined once in a file the caller can see, or once among sibling types of its file)."""
    out = []
    for call in call_sites(path, source):
        fn, _klass = defs.enclosing(path, call["line"])
        caller = fn[0] if fn else "<module>"
        name, recv = call["name"], call["recv"]
        target, how, reason = None, None, None
        cands = list(defs.by_name.get(name, ()))
        if not cands:
            reason = "external or not defined in this repository"
        elif recv in _PARENT:                                   # super.f() / base.f(): defined in a parent type, never this one
            visible = set(defs.sight(path)) - {path}
            pool = [d for d in cands if d[0] in visible and d[3] == "function"]
            target, how = (_unique(pool), "inferred") if pool else (None, None)
            reason = None if target else "inherited member not found in a visible file"
        elif recv == "" or recv in _SELF:
            pool = []
            for outer in defs.enclosing_classes(path, call["line"]):      # innermost type first, then the types around it
                pool = [d for d in cands if d[0] == path and outer[1] <= d[1] and d[2] <= outer[2] and d[3] == "function"]
                if pool:
                    break
            if pool:
                target, how = _unique(pool), "exact"
            if target is None and recv in _SELF:
                pool = [d for d in cands if d[0] == path and d[3] == "function"]
                target, how = (_unique(pool), "inferred") if pool else (None, None)
            if target is None and recv == "":
                own = [d for d in cands if d[0] == path]
                top = [d for d in own if not defs.inside_class(path, d)]
                if top:
                    target, how = _unique(top), "exact"
                elif own:
                    target, how = _unique(own), "inferred"      # a member of a sibling type: inheritance or a test base class
                if target is None:
                    visible = set(defs.sight(path)) - {path}
                    pool = [d for d in cands if d[0] in visible]
                    target, how = (_unique(pool), "inferred") if pool else (None, None)
            if target is None:
                reason = "defined in several places or not visible from this file"
        elif recv != "?":
            owner = _unique([d for d in defs.by_name.get(recv, ()) if d[3] == "class"])
            if owner is not None:
                members = [d for d in cands if d[0] == owner[0] and owner[1] <= d[1] and d[2] <= owner[2] and d[3] == "function"]
                target, how = (_unique(members), "exact") if members else (None, None)
            reason = None if target else ("member not found on that type" if owner is not None else "receiver type unknown")
        else:
            reason = "receiver type unknown"
        if call.get("new") and target is None:
            owner = _unique([d for d in cands if d[3] == "class"])
            if owner is not None:
                target, how, reason = owner, "exact", None
        out.append({"caller": caller, "caller_line": fn[1] if fn else 0, "line": call["line"], "name": name,
                    "callee": f"{target[0]}::{name}" if target else None, "callee_line": target[1] if target else None,
                    "resolved": target is not None, "how": how, "reason": reason})
    return out


def build_call_edges(evidence: dict, repo_path: Path, *, skip_tests: bool = False) -> dict:
    """{"version", "edges": [...resolved only...], "coverage": {language: {"calls","resolved","external"}}}."""
    from aletheore.scanner.py_calls import _Index, resolve_calls

    repo_path = Path(repo_path)
    modules = {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}
    defs = _Defs(modules)
    py_sources = {}
    py_index = None
    edges, coverage = [], defaultdict(lambda: {"calls": 0, "resolved": 0, "external": 0})
    for path, m in sorted(modules.items()):
        language = m.get("language") or "unknown"
        try:
            source = (repo_path / path).read_bytes()
        except OSError:
            continue
        if len(source) > 1_500_000:
            continue
        if path.endswith(".py"):
            if py_index is None:
                class _Lazy(dict):
                    def get(self, k, default=None):
                        return self[k]

                    def __missing__(self, k):
                        try:
                            v = (repo_path / k).read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            v = ""
                        self[k] = v
                        return v
                py_sources = _Lazy()
                py_index = _Index({p: modules[p] for p in modules if p.endswith(".py")}, py_sources)
            found = [{**c, "callee_line": None} for c in resolve_calls(path, source.decode("utf-8", "ignore"), py_index.modules, py_sources, py_index)]
            for c in found:
                if c["callee"]:
                    cf, _, cn = c["callee"].partition("::")
                    sym = next((d for d in defs.by_name.get(cn.split(".")[-1] if cn.split(".")[-1] != "__init__" else cn.split(".")[0], ()) if d[0] == cf), None)
                    c["callee_line"] = sym[1] if sym else None
        else:
            found = resolve_file(path, source, defs)
        cov = coverage[language]
        for c in found:
            cov["calls"] += 1
            if c["resolved"]:
                cov["resolved"] += 1
                edges.append({"from": path, "caller": c["caller"], "line": c["line"], "to": c["callee"], "to_line": c["callee_line"],
                              "how": c.get("how") or "exact"})
            elif c["reason"] and c["reason"].startswith("external"):
                cov["external"] += 1
    return {"version": VERSION, "edges": edges, "coverage": dict(coverage)}


def save_call_edges(evidence: dict, repo_path: Path) -> None:
    repo_path = Path(repo_path)
    data = build_call_edges(evidence, repo_path)
    target = repo_path / ".aletheore" / SIDECAR
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, target)


def load_call_edges(repo_path: Path) -> dict | None:
    try:
        data = json.loads((Path(repo_path) / ".aletheore" / SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == VERSION else None
