"""Build the evidence pack each question is answered from.

Arms:
  floor     no evidence
  evidence  scan evidence only: routes, symbols, imports, call edges, client calls (the baseline retriever)
  source    evidence plus capped source of the top files
  digest    evidence plus the prototype per-function digest (digest_prototype.py; kept to reproduce the first table)
  facts     evidence plus the deterministic function-facts pack from `aletheore.function_facts`

usage: build_packs.py <arm> --work DIR [--questions DIR]
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
STOP = set("""a an the of to in on for and or is are was were be by with from at as it its this that these those which what who
how does do did if when where whose then than into out up down over under about any all each both other such only own same so
too very can will just should could would may might must not no nor via per use used uses using file files function functions
method methods class classes code repo repository""".split())
ARMS = ("floor", "evidence", "source", "digest", "facts", "repowise")


def toks(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        for part in re.split(r"_+", w):
            for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", part):
                p = p.lower()
                if len(p) > 2 and p not in STOP:
                    out.add(p)
    return out


_cache: dict[str, dict] = {}


def load_questions(questions_dir: Path = HERE / "questions", verified_only: bool = True) -> list[dict]:
    qs: list[dict] = []
    for f in sorted(questions_dir.glob("realworld-*.json")):
        qs += json.load(open(f))
    return [q for q in qs if q.get("verified", True)] if verified_only else qs


def load(work: Path, repo: str) -> dict:
    key = f"{work}/{repo}"
    if key not in _cache:
        _cache[key] = json.load(open(work / repo / ".aletheore" / "air.json"))["repository"]
    return _cache[key]


def score_modules(rep: dict, q: str) -> list[dict]:
    qt = toks(q)
    scored = []
    for m in rep["modules"]:
        text = m["path"] + " " + " ".join(f["name"] for f in m["symbols"]["functions"]) + " " + \
            " ".join(c["name"] if isinstance(c, dict) else str(c) for c in m["symbols"]["classes"])
        s = len(qt & toks(text)) + 1.5 * len(qt & toks(m["path"]))   # reward path-component hits over incidental symbol hits
        if s > 0 and not re.search(r"(^|/)(tests?|e2e|__tests__)(/|$)|\.spec\.|\.test\.", m["path"]):
            scored.append((s, m))
        elif s > 0:
            scored.append((s * 0.5, m))
    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored]


def fmt_symbols(m: dict) -> str:
    lines = []
    for f in m["symbols"]["functions"]:
        p = re.sub(r"\s+", " ", f.get("params", ""))[:200]
        lines.append(f"  fn {f['name']}{p} -> {f.get('return_type') or ''} [{f['start_line']}-{f['end_line']}]")
    for c in m["symbols"]["classes"]:
        lines.append("  class " + (json.dumps(c, separators=(",", ":"))[:240] if isinstance(c, dict) else str(c)))
    cs = m["symbols"].get("constants") or []
    if cs:
        lines.append("  consts " + ", ".join([c["name"] if isinstance(c, dict) else str(c) for c in cs][:12]))
    return "\n".join(lines)


def route_table(rep: dict) -> list[str]:
    return [f"  {e['method']} {e['path']} -> {e['handler']} @ {e['file']}:{e['line']}{' (unresolved)' if e.get('unresolved') else ''}"
            for e in rep["api_endpoints"]["endpoints"]][:80]


def client_section(rep: dict) -> list[str]:
    hc = rep["http_clients"]
    out = [f"  call {c['method']} {c['path']} via {c['client']} @ {c['file']}:{c['line']}" for c in hc.get("calls", [])[:40]]
    for m in hc.get("matches", [])[:40]:
        amb = " ambiguous" if m.get("ambiguous") else ""
        out.append(f"  match {m['call_file']}:{m['call_line']} {m['method']} {m['literal_path']} -> {m['endpoint_method']} "
                   f"{m['endpoint_path']} @ {m['endpoint_file']}:{m['endpoint_line']}{amb}")
    return out


def call_edges(rep: dict, files: list[str]) -> list[str]:
    cg, out, fs = rep["call_graph"], [], set(files)
    fl = cg["files"]
    for e in cg["edges"]:
        try:
            sf, sn, line, df, dn, dl = e[0], e[1], e[2], e[3], e[4], e[5]
        except Exception:  # noqa: BLE001 - a malformed edge row is skipped, not fatal  # nosec B112
            continue
        src = fl[sf] if isinstance(sf, int) and sf < len(fl) else str(sf)
        dst = fl[df] if isinstance(df, int) and df < len(fl) else str(df)
        if src in fs or dst in fs:
            out.append(f"  {src}:{sn} (line {line}) -> {dst}:{dn} (line {dl})")
    return out[:60]


def build(question: dict | str, arm: str, work: Path, question_text: str | None = None, top_k: int = 6, src_k: int = 3, src_cap: int = 5000) -> str:
    """The pack for one question. `question` is a question record (preferred) or an id string with `question_text`."""
    if isinstance(question, str):
        qid, text, repo = question, question_text or "", {"fastapi": "rw-fastapi", "spring": "rw-spring", "exr": "rw-combined"}.get(question.split("-")[0], "rw-" + question.split("-")[0])
    else:
        qid, text, repo = question["id"], question["question"], question["repo"]
    if arm == "floor":
        return f"Repository: {repo}. No evidence is provided."
    rep = load(work, repo)
    mods = score_modules(rep, text)[:top_k]
    paths = [m["path"] for m in mods]
    langs = ", ".join(l if isinstance(l, str) else l.get("name", "?") for l in rep["languages"])[:80]
    parts = [f"Repository: {repo}. Languages: {langs}."]
    if rep["api_endpoints"]["endpoints"]:
        parts.append("HTTP ROUTES (method path -> handler @ file:line):\n" + "\n".join(route_table(rep)))
    if qid.startswith("exr") and rep["http_clients"].get("calls"):
        parts.append("HTTP CLIENT CALLS AND MATCHES:\n" + "\n".join(client_section(rep)))
    for m in mods:
        imp, by = ", ".join(m["imports"][:10]), ", ".join(m["imported_by"][:10])
        parts.append(f"FILE {m['path']} ({m['language']})\n  imports: {imp or '-'}\n  imported_by: {by or '-'}\n" + fmt_symbols(m))
    ce = call_edges(rep, paths)
    if ce:
        parts.append("CALL EDGES touching these files:\n" + "\n".join(ce))
    root = work / repo
    if arm == "source":
        for m in mods[:src_k]:
            try:
                parts.append(f"SOURCE {m['path']}:\n{(root / m['path']).read_text(errors='ignore')[:src_cap]}")
            except OSError:
                continue
    elif arm == "digest":
        import digest_prototype as dg

        for m in mods[:src_k]:
            try:
                d = dg.digest_file(root / m["path"], m["path"], cap=src_cap)
            except Exception:  # noqa: BLE001
                d = ""
            if d:
                parts.append(d)
    elif arm == "facts":
        from aletheore.function_facts.render import render_pack

        parts.append("FUNCTION FACTS:\n" + render_pack(text, root, budget_tokens=3000))
    elif arm == "repowise":
        import repowise_pages as rp

        if not rp.available(repo):
            raise SystemExit(f"no saved Repowise index for {repo}")
        parts.append("REPOWISE WIKI PAGES:\n" + rp.pages(repo, text))
    return "\n\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("arm", choices=ARMS)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--questions", type=Path, default=HERE / "questions")
    ap.add_argument("--all", action="store_true", help="include questions whose gold facts are not verified")
    args = ap.parse_args()
    qs = load_questions(args.questions, verified_only=not args.all)
    sizes = [len(build(q, args.arm, args.work)) for q in qs]
    print(args.arm, "packs", len(sizes), "chars avg", sum(sizes) // len(sizes), "max", max(sizes), "~tokens avg", sum(sizes) // len(sizes) // 4)


if __name__ == "__main__":
    main()
