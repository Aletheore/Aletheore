"""Verify drafted route rules against a real repository (drafts come from a model; nothing is trusted until it passes).

    python check_rules.py DRAFT.json

For each framework in the draft: run the rule through the engine over the repo's files, then report
  - routes found and how many of the RealWorld spec's 19 they cover (loose, `/api` dropped),
  - whether the last segment of every found route's path appears on its cited line (a cheap gate against an invented
    route, not proof: a rule that fabricates a path ending in a word the line happens to contain passes, so read the rule),
  - whether the routes the drafter said to expect were found.
A rule is ACCEPTED only when it finds at least one route, every path is on its line, and every expected route is found.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "src"))
sys.path.insert(0, str(HERE))

from tree_sitter import Parser  # noqa: E402

from aletheore.route_rules import extract_with_rules  # noqa: E402
from aletheore.scanner.graph import JS_LANGUAGE, PHP_LANGUAGE, TS_LANGUAGE  # noqa: E402
from score import SPEC, loose, norm  # noqa: E402

LANGS = {"php": [(PHP_LANGUAGE, {".php"})], "js": [(JS_LANGUAGE, {".js", ".mjs", ".cjs"}), (TS_LANGUAGE, {".ts"})]}
CORPUS = Path(os.environ.get("ENDPOINT_REALWORLD_CORPUS") or Path.home() / "dev" / "endpoint-realworld-corpus")  # where score.py cloned the 46 repositories


def run(name: str, rule: dict) -> dict:
    rule = {**rule, "gate": [g.encode() if isinstance(g, str) else g for g in rule["gate"]]}
    found, off_line = [], []
    for language, suffixes in LANGS[rule["language"]]:
        parser = Parser()
        parser.language = language
        for path in sorted((CORPUS / name).rglob("*")):
            if path.suffix not in suffixes or any(p in ("vendor", "node_modules", ".git") for p in path.parts):
                continue
            data = path.read_bytes()
            rel = path.relative_to(CORPUS / name).as_posix()
            for e in extract_with_rules(parser.parse(data).root_node, data, rel, rule["language"], [rule]):
                found.append(e)
                line = data.decode(errors="replace").splitlines()[e["line"] - 1]
                tail = e["path"].strip("/").split("/")[-1]
                if tail and tail not in line and "classpaths" != rule.get("kind"):
                    off_line.append((e["method"], e["path"], rel, e["line"]))
    return {"found": found, "off_line": off_line}


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    if not CORPUS.is_dir():
        print(f"corpus not found at {CORPUS}: run score.py first, or set ENDPOINT_REALWORLD_CORPUS", file=sys.stderr)
        return 2
    draft = json.loads(Path(sys.argv[1]).read_text())
    want = {(m, loose(norm(p))) for m, p in SPEC}
    for name, entry in draft.items():
        if entry.get("verdict") != "fits" or not entry.get("rule"):
            print(f"{name:10s} DOES NOT FIT  ({entry.get('how_declared', '')[:90]})")
            continue
        try:
            result = run(name, entry["rule"])
            got = {(e["method"], loose(norm(e["path"]))) for e in result["found"]}
            expected_missing = [x for x in entry.get("expected", []) if (x[0].upper(), loose(norm(x[1]))) not in got]
        except Exception as exc:  # noqa: BLE001 - a malformed draft (rule or expected list) is a result, not a crash
            print(f"{name:10s} REJECTED  draft did not run: {exc!r}")
            continue
        ok = bool(result["found"]) and not result["off_line"] and not expected_missing
        print(f"{name:10s} {'ACCEPTED' if ok else 'REJECTED':9s} routes {len(result['found']):3d} | spec {len(got & want):2d}/19 | "
              f"off-line {len(result['off_line'])} | expected-missing {len(expected_missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
