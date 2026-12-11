"""python -m aletheore.call_edges <repo> [--language L]... [--callers FILE[:SYMBOL]] [--callees FILE[:SYMBOL]] [--json]"""
import argparse
import json

from . import build_call_graph


def _match(target: str, file: str, name: str) -> bool:
    tfile, _, tsym = target.partition(":")
    return file == tfile and (not tsym or name == tsym or name.endswith("." + tsym))


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aletheore.call_edges")
    ap.add_argument("repo")
    ap.add_argument("--language", action="append", choices=["python", "go", "typescript", "javascript", "java", "csharp", "rust", "c", "cpp", "kotlin", "swift", "php", "ruby"])
    ap.add_argument("--callers", help="FILE[:SYMBOL] whose callers to list")
    ap.add_argument("--callees", help="FILE[:SYMBOL] whose callees to list")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--csharp-define", action="append", default=[], help="treat this #if symbol as defined (repeatable)")
    args = ap.parse_args()
    graph = build_call_graph(args.repo, args.language or ["python", "go", "typescript", "java", "csharp", "rust", "c", "cpp", "kotlin", "swift", "php", "ruby"], args.csharp_define)
    edges = sorted(graph.edges, key=lambda e: (e.caller_file, e.line, e.col))
    if args.callers:
        edges = [e for e in edges if _match(args.callers, e.callee_file, e.callee)]
    if args.callees:
        edges = [e for e in edges if _match(args.callees, e.caller_file, e.caller)]
    if args.json:
        print(json.dumps({"call_sites": graph.call_sites, "unresolved": graph.unresolved, "edges": [e.__dict__ for e in edges]}))
        return
    for e in edges:
        print(f"{e.caller_file}:{e.line} {e.caller} -> {e.callee_file}:{e.callee_line} {e.callee} [{e.confidence}]")
    print(f"# {len(edges)} edges shown; {graph.call_sites} call sites, {graph.unresolved} unresolved")


main()
