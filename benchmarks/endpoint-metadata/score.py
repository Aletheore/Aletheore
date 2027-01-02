#!/usr/bin/env python3
"""Route metadata precision and recall of the endpoint scanner on fixture apps with planted truth.

Every directory under fixtures/ is a small application written the way the framework's own documentation writes it, with a
truth.json beside it that lists each route and what the source declares for it: auth, middleware, status codes, request type and
response type. The truth comes from reading the source, never from running the scanner, so the numbers below are measurements, not
a record of what the scanner already does. A field the source does not declare is `null` / `[]` in truth.json, which makes any
claim on it a false positive.

Per field and per route found by the scanner (a route is matched on method and path, parameters written `{}`, a leading /api
ignored on both sides):
  tp      the scanner's value equals the truth
  fn      the source declares it, the scanner says nothing (it abstained)
  wrong   the source declares it, the scanner says something else
  fp      the source declares nothing, the scanner claims a value
precision = tp / (tp + wrong + fp), recall = tp / (tp + wrong + fn). List fields count per element.

`auth` is scored on `auth.required`: true or false is a claim, null or a missing field is an abstention. Truth routes carry an
`auth_kind`: "framework" when a framework construct states the policy (@PreAuthorize, @login_required, [Authorize], AuthGuard,
before_action :authenticate_user!), "named" when only a user-chosen function name implies it (requireAuth, get_current_user).
Recall is reported for both, because the second kind cannot be proven from the call site alone.

usage: score.py [--json OUT] [--markdown OUT] [--check floors.json] [framework ...]"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(os.environ.get("ALETHEORE_SRC") or HERE.parents[1] / "src")))

FIELDS = ("auth", "middleware", "status_codes", "request_type", "response_type")


def norm_path(path: str) -> str:
    path = re.sub(r"<(?:[^:>]+:)?[^>]+>|\{[^}]*\}|(?<=/):[A-Za-z_]\w*|\[[^\]]+\]|\(\?P<[^>]+>[^)]*\)|(?<=/)\*\w*", "{}", path)
    path = re.sub(r"/+", "/", path if path.startswith("/") else "/" + path)
    path = re.sub(r"^/api(?=/|$)", "", path.lower().rstrip("/")) or "/"
    return path


def norm_middleware(name: str) -> str:
    """The callee name of a middleware expression: `passport.authenticate('jwt')` and `AuthGuard('jwt')` give their head."""
    name = str(name).strip()
    return name.split("(", 1)[0].strip() or name


def norm_type(value) -> str:
    return re.sub(r"\s+", "", str(value)).lower() if value else ""


def types_match(truth: str, claim: str) -> bool:
    if truth == claim:
        return True
    base = lambda t: re.split(r"[<\[]", t, maxsplit=1)[0]  # noqa: E731 - List<Item> and List agree on the container
    return base(truth) == base(claim) and (len(truth) == len(base(truth)) or len(claim) == len(base(claim)))


def blank() -> dict:
    return {"tp": 0, "fn": 0, "wrong": 0, "fp": 0}


def score_field(field: str, truth: dict, endpoint: dict, tally: dict, kinds: dict) -> None:
    if field == "auth":
        auth = endpoint.get("auth")
        claim = auth.get("required") if isinstance(auth, dict) else None
        want = truth.get("auth")
        kind = truth.get("auth_kind", "framework") if want is not None else None
        if want is None:
            if claim is not None:
                tally["fp"] += 1
            return
        bucket = kinds[kind]
        if claim is None:
            tally["fn"] += 1
            bucket["fn"] += 1
        elif claim is want:
            tally["tp"] += 1
            bucket["tp"] += 1
        else:
            tally["wrong"] += 1
            bucket["wrong"] += 1
        return
    if field in ("middleware", "status_codes"):
        if field == "middleware":
            want = {norm_middleware(x) for x in truth.get("middleware") or []}
            ok = {norm_middleware(x) for x in truth.get("middleware_extra_ok") or []}
            got = {norm_middleware(x) for x in endpoint.get("middleware") or []}
        else:
            want, ok = set(truth.get("status_codes") or []), set()
            got = {int(x) for x in endpoint.get("status_codes") or []}
        tally["tp"] += len(want & got)
        tally["fn"] += len(want - got)
        tally["fp"] += len(got - want - ok)
        return
    want, claim = norm_type(truth.get(field)), norm_type(endpoint.get(field))
    if want and claim:
        tally["tp" if types_match(want, claim) else "wrong"] += 1
    elif want:
        tally["fn"] += 1
    elif claim:
        tally["fp"] += 1


def rates(t: dict) -> dict:
    claimed = t["tp"] + t["wrong"] + t["fp"]
    declared = t["tp"] + t["wrong"] + t["fn"]
    return {**t, "precision": t["tp"] / claimed if claimed else None, "recall": t["tp"] / declared if declared else None}


def score_fixture(directory: Path, scanner=None) -> dict:
    from aletheore.endpoints import map_api_endpoints  # imported late so --help works without the package
    truth = json.loads((directory / "truth.json").read_text())
    found: dict[tuple, dict] = {}
    for endpoint in (scanner or map_api_endpoints)(directory)["endpoints"]:
        if endpoint.get("path") is None or endpoint.get("protocol") not in (None, "http"):
            continue
        key = ((endpoint.get("method") or "").upper(), norm_path(endpoint["path"]))
        found.setdefault(key, endpoint)
    fields = {f: blank() for f in FIELDS}
    kinds = {"framework": blank(), "named": blank()}
    missing = []
    for route in truth["routes"]:
        key = (route["method"].upper(), norm_path(route["path"]))
        if key not in found:
            missing.append(f"{key[0]} {route['path']}")
            continue
        for field in FIELDS:
            score_field(field, route, found[key], fields[field], kinds)
    extra = sorted(f"{m} {p}" for (m, p) in found if (m, p) not in {(r["method"].upper(), norm_path(r["path"])) for r in truth["routes"]})
    return {"framework": truth["framework"], "routes": len(truth["routes"]), "routes_found": len(truth["routes"]) - len(missing),
            "missing_routes": missing, "extra_routes": extra, "fields": fields, "auth_kinds": kinds}


def score_all(names: list[str] | None = None, root: Path = HERE / "fixtures") -> dict:
    results = {d.name: score_fixture(d) for d in sorted(root.iterdir()) if d.is_dir() and (not names or d.name in names)}
    total = {f: blank() for f in FIELDS}
    kinds = {"framework": blank(), "named": blank()}
    for result in results.values():
        for field in FIELDS:
            for key, value in result["fields"][field].items():
                total[field][key] += value
        for kind in kinds:
            for key, value in result["auth_kinds"][kind].items():
                kinds[kind][key] += value
    return {"fixtures": {name: {**r, "fields": {f: rates(t) for f, t in r["fields"].items()},
                                "auth_kinds": {k: rates(t) for k, t in r["auth_kinds"].items()}} for name, r in results.items()},
            "total": {f: rates(t) for f, t in total.items()}, "auth_kinds": {k: rates(t) for k, t in kinds.items()},
            "routes": sum(r["routes"] for r in results.values()), "routes_found": sum(r["routes_found"] for r in results.values())}


def pct(value) -> str:
    return "  n/a" if value is None else f"{value * 100:4.0f}%"


def table(report: dict) -> str:
    lines = [f"{'fixture':10s} {'routes':>7s} | " + " | ".join(f"{f:^13s}" for f in FIELDS), f"{'':10s} {'':>7s} | " + " | ".join(f"{'P     R':^13s}" for _ in FIELDS)]
    for name, result in report["fixtures"].items():
        cells = " | ".join(f"{pct(result['fields'][f]['precision'])} {pct(result['fields'][f]['recall'])}" for f in FIELDS)
        lines.append(f"{name:10s} {result['routes_found']:3d}/{result['routes']:<3d} | {cells}")
    cells = " | ".join(f"{pct(report['total'][f]['precision'])} {pct(report['total'][f]['recall'])}" for f in FIELDS)
    lines.append(f"{'TOTAL':10s} {report['routes_found']:3d}/{report['routes']:<3d} | {cells}")
    for kind, t in report["auth_kinds"].items():
        lines.append(f"auth recall, {kind}-kind routes: {pct(t['recall'])} ({t['tp']} right, {t['wrong']} wrong, {t['fn']} abstained)")
    return "\n".join(lines)


def check(report: dict, floors: dict) -> list[str]:
    """Every floor in floors.json that the report is below. A floor is a regression gate, not a target."""
    failures = []
    for field, limits in floors.get("fields", {}).items():
        for metric in ("precision", "recall"):
            floor, value = limits.get(f"{metric}_min"), report["total"][field][metric]
            if floor is not None and (value is None or value + 1e-9 < floor):
                failures.append(f"{field} {metric} {value if value is None else round(value, 3)} < {floor}")
    for name, limits in floors.get("auth_kinds", {}).items():
        value = report["auth_kinds"][name]["recall"]
        if value is None or value + 1e-9 < limits["recall_min"]:
            failures.append(f"auth ({name}) recall {value if value is None else round(value, 3)} < {limits['recall_min']}")
    if report["routes_found"] < floors.get("routes_found_min", 0):
        failures.append(f"routes found {report['routes_found']} < {floors['routes_found_min']}")
    return failures


def explain(names: list[str] | None) -> None:
    from aletheore.endpoints import map_api_endpoints
    for directory in sorted(d for d in (HERE / "fixtures").iterdir() if d.is_dir() and (not names or d.name in names)):
        truth = json.loads((directory / "truth.json").read_text())
        found = {((e.get("method") or "").upper(), norm_path(e["path"])): e for e in map_api_endpoints(directory)["endpoints"] if e.get("path") is not None}
        for route in truth["routes"]:
            endpoint = found.get((route["method"].upper(), norm_path(route["path"])))
            if endpoint is None:
                continue
            auth = endpoint.get("auth")
            got = {"auth": auth.get("required") if isinstance(auth, dict) else None, "middleware": sorted(norm_middleware(x) for x in endpoint.get("middleware") or []),
                   "status_codes": sorted(endpoint.get("status_codes") or []), "request_type": endpoint.get("request_type"), "response_type": endpoint.get("response_type")}
            want = {"auth": route.get("auth"), "middleware": sorted(norm_middleware(x) for x in route.get("middleware") or []),
                    "status_codes": sorted(route.get("status_codes") or []), "request_type": route.get("request_type"), "response_type": route.get("response_type")}
            diffs = [f"{f}: want {want[f]!r} got {got[f]!r}" for f in FIELDS if (f in ("request_type", "response_type") and norm_type(want[f]) != norm_type(got[f])) or (f not in ("request_type", "response_type") and want[f] != got[f])]
            if diffs:
                print(f"  {directory.name} {route['method']} {route['path']}: " + "; ".join(diffs))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--json")
    ap.add_argument("--explain", action="store_true", help="print every route and field where the scanner differs from the truth")
    ap.add_argument("--check", help="floors.json to hold the totals to; exit 1 below any floor")
    args = ap.parse_args()
    report = score_all(args.names or None)
    print(table(report))
    if args.explain:
        explain(args.names or None)
    for name, result in report["fixtures"].items():
        if result["missing_routes"]:
            print(f"  {name}: routes not found: {', '.join(result['missing_routes'])}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1) + "\n")
    if args.check:
        failures = check(report, json.loads(Path(args.check).read_text()))
        for failure in failures:
            print("BELOW FLOOR:", failure)
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
