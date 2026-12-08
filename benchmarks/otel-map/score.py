"""Score a span-to-endpoint mapper against ground truth the sample apps reported.

    python score.py --mapper baseline [app ...]

Truth is the route and handler each request actually hit, read from the app's own
framework dispatch (see generate.py). Nothing here imports the mapper's matching
code: route comparison uses the tiny normaliser below.

Per request the server span of its trace is found (kind SERVER with an HTTP
method; Express emits several spans per trace), mapped, and graded:
  correct   mapped to the endpoint the framework dispatched to, or left unmapped
            when no route matched (404/405)
  wrong     mapped to a different endpoint, or mapped when no route matched
  missed    left unmapped although a route matched
Handler correctness is graded only where the scanner reports a handler name.
"""
import argparse
import importlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent


def norm_route(route: str | None) -> str | None:
    """Scorer-private route comparison: parameters become {}, leading slash and case ignored
    (ASP.NET routes carry neither a leading slash nor fixed casing)."""
    if route is None:
        return None
    route = re.sub(r"\(\?P<\w+>(?:[^()]|\([^()]*\))*\)", "{}", route).strip("^$")  # Django re_path groups
    r = re.sub(r"<[^>]*>|\{[^}]*\}|:[A-Za-z_]\w*|\*[A-Za-z_]\w*|\*+", "{}", route)
    return "/" + r.strip("/").lower() if r.strip("/") else "/"


def base_name(handler: str | None) -> str:
    """users#show, Users.show, main.getUser and getUser all name the same handler."""
    return re.split(r"[#.:]", handler or "")[-1].lower()


def flatten(attrs: list[dict]) -> dict:
    return {a["key"]: next(iter(a["value"].values()), None) for a in attrs}


def load_spans(path: Path) -> dict[str, list[dict]]:
    by_trace: dict[str, list[dict]] = {}
    for line in path.read_text().splitlines():
        for rs in json.loads(line).get("resourceSpans", []):
            for ss in rs.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    attrs = flatten(sp.get("attributes", []))
                    attrs["_name"] = sp.get("name")
                    attrs["_kind"] = sp.get("kind")
                    by_trace.setdefault(sp["traceId"], []).append(attrs)
    return by_trace


def server_span(spans: list[dict]) -> dict | None:
    cands = [s for s in spans if s["_kind"] in (2, "SPAN_KIND_SERVER") and (s.get("http.method") or s.get("http.request.method"))]
    return cands[0] if cands else None


def score_app(app: str, mapper) -> dict:
    data = HERE / "data" / app
    truth = json.loads((data / "truth.json").read_text())
    endpoints = json.loads((data / "endpoints.json").read_text())
    traces = load_spans(data / "traces.jsonl")
    tally = dict(requests=len(truth), no_span=0, correct=0, wrong=0, missed=0, correct_unmapped=0,
                 handler_graded=0, handler_correct=0, handler_unavailable=0)
    details = []
    for t in truth:
        span = server_span(traces.get(t["trace_id"], []))
        if span is None:
            tally["no_span"] += 1
            details.append((t, "no_span", None))
            continue
        res = mapper.map_span(span, endpoints)
        want = (t["method"].upper(), norm_route(t["route"])) if t["route"] else None
        if res["status"] != "mapped":
            if want is None:
                tally["correct_unmapped"] += 1
                tally["correct"] += 1
                verdict = "correct_unmapped"
            else:
                tally["missed"] += 1
                verdict = "missed"
        else:
            ep = res["endpoint"] or {}
            got_method = (ep.get("method") or "").upper()
            got = (got_method, norm_route(ep.get("path")))
            if want is not None and got[1] == want[1] and got_method in (want[0], "ANY"):
                tally["correct"] += 1
                verdict = "correct"
                h = res.get("handler")
                if not h or h.startswith("<") or h == "unknown":
                    tally["handler_unavailable"] += 1
                else:
                    tally["handler_graded"] += 1
                    tally["handler_correct"] += base_name(h) == base_name(t["handler"])
            else:
                tally["wrong"] += 1
                verdict = "wrong"
        details.append((t, verdict, res))
    tally["mapped"] = tally["wrong"] + tally["correct"] - tally["correct_unmapped"]
    return {"tally": tally, "details": details}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mapper", required=True)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("apps", nargs="*")
    args = ap.parse_args()
    sys.path.insert(0, str(HERE))
    mapper = importlib.import_module(f"mappers.{args.mapper}")
    apps = args.apps or sorted(p.name for p in (HERE / "data").iterdir() if (p / "truth.json").exists())
    print(f"mapper: {args.mapper}")
    for app in apps:
        r = score_app(app, mapper)
        t = r["tally"]
        wrong_pct = 100 * t["wrong"] / t["mapped"] if t["mapped"] else 0.0
        print(f"{app:16s} requests={t['requests']} correct={t['correct']} wrong={t['wrong']} missed={t['missed']} "
              f"no_span={t['no_span']} | wrong/mapped={wrong_pct:.1f}% | handler {t['handler_correct']}/{t['handler_graded']}"
              f" (+{t['handler_unavailable']} unavailable)")
        if args.verbose:
            for req, verdict, res in r["details"]:
                if verdict not in ("correct", "correct_unmapped"):
                    print(f"   {verdict:8s} {req['method']} {req['path']}  truth={req['route']}  got={(res or {}).get('endpoint') and res['endpoint']['path']}")


if __name__ == "__main__":
    main()
