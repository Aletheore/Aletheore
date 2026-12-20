#!/usr/bin/env python3
"""Auth metadata of the scanner on real applications, against what the RealWorld (Conduit) API spec says about authentication.

The spec marks every route as one of three classes, independent of any scanner:
  required  - "Authentication required" (GET/PUT /user, follow, feed, article writes, comment writes, favorite)
  optional  - "Authentication optional" (GET /profiles/{u}, GET /articles, GET /articles/{slug}, GET comments)
  none      - "No authentication required" (login, register, tags)
Each scanned route that matches a spec route (method and path, parameters written `{}`, a leading /api dropped) is scored on
`auth.required`:
  claim    = the scanner said true or false          abstain = null or no auth field at all
  correct  = true on `required`, false on `optional` or `none`
  wrong    = false on `required`, true on `optional` or `none`
Headline numbers: claim precision (correct / claims), claim rate (claims / matched routes), and recall of `required`
(routes the scanner marked true / required routes it found). A scanner that abstains everywhere has precision 1.0 and recall 0.0 on
purpose: both are printed, neither alone says it is good.

usage: score_auth.py [--corpus DIR] [--cache DIR] [--json OUT] [name ...]
`--cache DIR` keeps each implementation's scanned endpoints, so re-scoring after a rule change that does not alter scanning is instant;
delete the directory (or pass --rescan) to scan again."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from score import SPEC, corpus_entries, ensure_clone, loose, norm, scan  # noqa: E402

REQUIRED = {("GET", "/user"), ("PUT", "/user"), ("POST", "/profiles/{}/follow"), ("DELETE", "/profiles/{}/follow"),
            ("GET", "/articles/feed"), ("POST", "/articles"), ("PUT", "/articles/{}"), ("DELETE", "/articles/{}"),
            ("POST", "/articles/{}/comments"), ("DELETE", "/articles/{}/comments/{}"),
            ("POST", "/articles/{}/favorite"), ("DELETE", "/articles/{}/favorite")}
OPTIONAL = {("GET", "/profiles/{}"), ("GET", "/articles"), ("GET", "/articles/{}"), ("GET", "/articles/{}/comments")}
CLASSES = {}
for _m, _p in SPEC:
    _key = (_m, loose(norm(_p)))
    CLASSES[_key] = "required" if _key in REQUIRED else "optional" if _key in OPTIONAL else "none"
assert len(CLASSES) == 19 and sum(v == "required" for v in CLASSES.values()) == 12 and sum(v == "optional" for v in CLASSES.values()) == 4


DEVIATIONS = json.loads((HERE / "deviations.json").read_text()) if (HERE / "deviations.json").exists() else {}
_IMPLEMENTATION_CLASS = {"required": "required", "optional": "optional", "unenforced": "none"}


def classify(endpoint: dict, impl: str | None = None) -> tuple[str, str] | None:
    """(class, outcome) for one scanned route, or None when it is not a spec route. With `impl`, the class is what that application's
    source does where it differs from the spec (deviations.json, each entry cites the source line); otherwise it is the spec's."""
    method = (endpoint.get("method") or "").upper()
    path = endpoint.get("path")
    if path is None or method in ("", "HEAD", "OPTIONS"):
        return None
    key = (method, loose(norm(path)))
    if key not in CLASSES:
        return None
    cls = CLASSES[key]
    if impl:
        for item in DEVIATIONS.get(impl, []):
            if (item["method"], loose(norm(item["path"]))) == key:
                cls = _IMPLEMENTATION_CLASS[item["implementation"]]
    auth = endpoint.get("auth")
    value = auth.get("required") if isinstance(auth, dict) else None
    if value is None:
        return cls, "abstain"
    truth = cls == "required"
    return cls, "correct" if value is truth else "wrong"


def score_endpoints(endpoints: list[dict], impl: str | None = None) -> dict:
    """Best outcome per spec route: an app can list a route twice (mounted at two prefixes); the first claim wins, abstain last."""
    best: dict[tuple, tuple[str, str]] = {}
    rank = {"correct": 0, "wrong": 1, "abstain": 2}
    for endpoint in endpoints:
        got = classify(endpoint, impl)
        if got is None:
            continue
        key = ((endpoint.get("method") or "").upper(), loose(norm(endpoint["path"])))
        if key not in best or rank[got[1]] < rank[best[key][1]]:
            best[key] = got
    tally = defaultdict(int)
    for cls, outcome in best.values():
        tally[outcome] += 1
        tally[f"{cls}:{outcome}"] += 1
        tally[f"{cls}:found"] += 1
    tally["matched"] = len(best)
    return dict(tally)


def summarize(tallies: dict[str, dict]) -> dict:
    total: dict[str, int] = defaultdict(int)
    for tally in tallies.values():
        for key, value in tally.items():
            total[key] += value
    claims = total["correct"] + total["wrong"]
    return {"implementations": len(tallies), "matched_routes": total["matched"], "claims": claims,
            "claim_rate": claims / total["matched"] if total["matched"] else 0.0,
            "claim_precision": total["correct"] / claims if claims else None,
            "required_found": total["required:found"], "required_marked_true": total["required:correct"],
            "required_recall": total["required:correct"] / total["required:found"] if total["required:found"] else 0.0,
            "wrong": total["wrong"], "wrong_on_required": total["required:wrong"],
            "true_on_public_or_optional": total["optional:wrong"] + total["none:wrong"]}


def load_endpoints(name, repo, sha, root: Path, cache: Path | None, home: Path, rescan: bool) -> list[dict]:
    cached = cache / f"{name}.json" if cache else None
    if cached and cached.exists() and not rescan:
        return json.loads(cached.read_text())
    endpoints = scan(ensure_clone(root, name, repo, sha), home)
    if cached:
        cache.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(endpoints))
    return endpoints


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--corpus", default=str(Path.home() / "dev" / "endpoint-realworld-corpus"))
    ap.add_argument("--cache")
    ap.add_argument("--rescan", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    root, cache = Path(args.corpus), Path(args.cache) if args.cache else None
    root.mkdir(parents=True, exist_ok=True)
    tallies: dict[str, dict] = {}
    implementation: dict[str, dict] = {}
    print(f"{'impl':10s} {'found':>5s} {'req':>4s} {'claim':>5s} {'right':>5s} {'wrong':>5s} {'abst':>5s}")
    with tempfile.TemporaryDirectory() as home:
        for name, repo, sha, serves_api in corpus_entries():
            if (args.names and name not in args.names) or not serves_api:
                continue
            try:
                endpoints = load_endpoints(name, repo, sha, root, cache, Path(home), args.rescan)
                tally = score_endpoints(endpoints)
                implementation[name] = score_endpoints(endpoints, name)
            except Exception as exc:  # noqa: BLE001 - a failed scan is a result, not a crash
                print(f"{name:10s} scan failed: {exc!r}")
                continue
            tallies[name] = tally
            print(f"{name:10s} {tally.get('matched', 0):5d} {tally.get('required:found', 0):4d} "
                  f"{tally.get('correct', 0) + tally.get('wrong', 0):5d} {tally.get('correct', 0):5d} {tally.get('wrong', 0):5d} {tally.get('abstain', 0):5d}")
    summary = summarize(tallies)
    precision = "n/a" if summary["claim_precision"] is None else f"{summary['claim_precision']:.3f}"
    print(f"\n{summary['implementations']} implementations, {summary['matched_routes']} spec routes found: "
          f"claim rate {summary['claim_rate']:.3f}, claim precision {precision}, "
          f"recall of required routes {summary['required_recall']:.3f} ({summary['required_marked_true']}/{summary['required_found']}), "
          f"wrong claims {summary['wrong']} ({summary['wrong_on_required']} false on required, {summary['true_on_public_or_optional']} true on optional/public)")
    own = summarize(implementation)
    own_precision = "n/a" if own["claim_precision"] is None else f"{own['claim_precision']:.3f}"
    print(f"against what each application's own source does ({sum(len(v) for v in DEVIATIONS.values())} source-cited deviations from the spec): "
          f"claim precision {own_precision}, recall of required routes {own['required_recall']:.3f} ({own['required_marked_true']}/{own['required_found']}), "
          f"wrong claims {own['wrong']} ({own['wrong_on_required']} false on required, {own['true_on_public_or_optional']} true on optional/public)")
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "implementation_summary": own, "per_implementation": tallies}, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
