"""Runtime-error benchmark: real crashes, real stderr, ground truth from marker comments.

    python bench.py [--round dev|heldout|all] [--json out.json] [--keep] [--only ID ...]

For every scenario it runs the program, scans the directory, resolves the captured stderr with
`aletheore.runtime_resolve.resolve_runtime_error`, and scores three path variants of the same
trace: as captured, as if captured on a Linux CI box, and as if captured on Windows.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scenarios import SCENARIOS  # noqa: E402

from typer.testing import CliRunner  # noqa: E402

from aletheore.cli import app  # noqa: E402
from aletheore.evidence import load_evidence  # noqa: E402
from aletheore.runtime_resolve import resolve_runtime_error  # noqa: E402


def _marker_line(text: str, marker: str) -> int | None:
    for number, line in enumerate(text.splitlines(), 1):
        if re.search(rf"\b{marker}\b", line):
            return number
    return None


def _materialize(scenario, root: Path) -> None:
    for rel, content in scenario.files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _run(scenario, root: Path) -> tuple[str, str]:
    env = {"PATH": __import__("os").environ["PATH"], "HOME": str(root), "GOFLAGS": "-mod=mod", "GOCACHE": str(root.parent / "gocache"),
           "GOPATH": str(root.parent / "gopath"), "GOTOOLCHAIN": "local", "PYTHONDONTWRITEBYTECODE": "1", **scenario.env}
    if scenario.build:
        built = subprocess.run(scenario.build, cwd=root, capture_output=True, text=True, env=env)
        if built.returncode != 0:
            return "", f"BUILD FAILED: {built.stderr[:300]}"
    cmd = [sys.executable if c == "{python}" else c for c in scenario.run]
    done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, env=env, timeout=120)
    return (done.stdout + "\n" + done.stderr if scenario.both else done.stderr), ""


def _variants(trace: str, root: Path) -> dict[str, str]:
    prefix = str(root)
    out = {"native": trace, "linux-ci": trace.replace(prefix, "/home/ci/build")}

    def to_windows(match):
        return "C:\\build" + match.group(1).replace("/", "\\")

    out["windows"] = re.sub(re.escape(prefix) + r"((?:/[^\s:()\"'\]]+)+)", to_windows, trace)
    stamp = "2026-12-11T10:00:01Z app[web.1]: "
    out["log-prefixed"] = "\n".join(stamp + line for line in trace.splitlines())
    out["json-escaped"] = json.dumps(trace)[1:-1]
    return out


def _score(scenario, evidence, trace: str, root: Path, app_prefixes: list[str]) -> dict:
    result = resolve_runtime_error(evidence, trace)
    row = {"parsed": result is not None, "etype_ok": None, "top_ok": False, "top_conf": None,
           "confident_wrong": False, "lib_misflag": 0, "lib_frames": 0, "frames": 0, "note": ""}
    if result is None:
        row["note"] = "no frames parsed"
        return row
    row["frames"] = len(result["frames"])
    if scenario.etype is not None:
        row["etype_ok"] = result["exception_type"] == scenario.etype
        if not row["etype_ok"]:
            row["note"] = f"type={result['exception_type']!r}"

    for entry in result["frames"]:
        file = entry["frame"]["file"].replace("\\", "/")
        in_repo = any(file.startswith(p.replace("\\", "/")) for p in app_prefixes)
        absolute = file.startswith("/") or re.match(r"^[A-Za-z]:/", file)
        if absolute and not in_repo:
            row["lib_frames"] += 1
            if entry["frame"]["in_app"]:
                row["lib_misflag"] += 1

    resolved = [e for e in result["frames"] if e["resolution"]["confidence"] in ("exact", "inferred", "weak")]
    if not resolved:
        row["note"] += " nothing resolved"
        return row
    top = resolved[-1]
    res = top["resolution"]
    row["top_conf"] = res["confidence"]
    ok = False
    for marker, file, func in scenario.truths:
        want_line = _marker_line(scenario.files[file], marker)
        if res["file"] == file and top["frame"]["line"] == want_line and (func == "*" or res["symbol"] == func):
            ok = True
    row["top_ok"] = ok
    row["confident_wrong"] = (not ok) and res["confidence"] in ("exact", "inferred")
    root = [t for t in scenario.truths if t[0] == "CRASH_ROOT"]
    if root:
        marker, file, func = root[0]
        want = _marker_line(scenario.files[file], marker)
        # Python, Java and Node list the root cause as a separate cause; Go prints one stack with both panics in it.
        sources = result.get("causes", []) + [{"frames": result["frames"]}]
        found = any(
            e["resolution"]["file"] == file and e["frame"]["line"] == want
            for source in sources for e in source["frames"]
            if e["resolution"]["confidence"] in ("exact", "inferred")
        )
        row["root_ok"] = found
        if not found:
            row["note"] += " root cause not found"
    if not ok:
        row["note"] += f" top={res['file']}:{top['frame']['line']} sym={res['symbol']} conf={res['confidence']}"
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", default="all")
    ap.add_argument("--json")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args()

    scenarios = [s for s in SCENARIOS if args.round in ("all", s.round) and (not args.only or s.id in args.only)]
    base = Path(tempfile.mkdtemp(prefix="rtbench-")).resolve()
    runner = CliRunner()
    rows = []
    for scenario in scenarios:
        root = base / scenario.id / "repo"
        root.mkdir(parents=True)
        _materialize(scenario, root)
        started = time.time()
        stderr, problem = _run(scenario, root)
        if problem or not stderr.strip():
            rows.append({"id": scenario.id, "lang": scenario.lang, "supported": scenario.supported, "error": problem or "program printed nothing to stderr"})
            continue
        # outputs the build/run itself created must not be scanned as app code
        shutil.rmtree(root / "out", ignore_errors=True)
        scanned = runner.invoke(app, ["scan", str(root), "--no-check-vulnerabilities", "--no-check-licenses"])
        if scanned.exit_code != 0:
            rows.append({"id": scenario.id, "lang": scenario.lang, "supported": scenario.supported, "error": f"scan failed: {scanned.output[-200:]}"})
            continue
        evidence = load_evidence(root)
        for variant, text in _variants(stderr, root).items():
            prefixes = ["C:\\build"] if variant == "windows" else (["/home/ci/build"] if variant == "linux-ci" else [str(root)])
            row = _score(scenario, evidence, text, root, prefixes)
            rows.append({"id": scenario.id, "lang": scenario.lang, "supported": scenario.supported, "variant": variant,
                         "seconds": round(time.time() - started, 1), **row})
        if args.keep:
            (base / scenario.id / "stderr.txt").write_text(stderr)

    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1))
    report(rows)
    print(f"\nworkdir: {base}" + ("" if args.keep else " (traces not kept; use --keep)"))
    if not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    return 0


def report(rows) -> None:
    errors = [r for r in rows if "error" in r]
    scored = [r for r in rows if "error" not in r]
    print(f"{'scenario':32} {'variant':9} parsed type  top  conf    notes")
    for r in scored:
        tick = lambda v: "-" if v is None else ("ok" if v else "NO")
        print(f"{r['id']:32} {r['variant']:9} {tick(r['parsed']):6} {tick(r['etype_ok']):5} {tick(r['top_ok']):4} {str(r['top_conf']):7} {r['note'].strip()}")
    for r in errors:
        print(f"{r['id']:32} ERROR {r['error']}")

    def summarize(label, subset):
        subset = [r for r in subset]
        if not subset:
            return
        n = len(subset)
        top = sum(r["top_ok"] for r in subset)
        parsed = sum(r["parsed"] for r in subset)
        wrong = sum(r["confident_wrong"] for r in subset)
        typed = [r for r in subset if r["etype_ok"] is not None]
        etype = sum(r["etype_ok"] for r in typed)
        lib = sum(r["lib_frames"] for r in subset)
        mis = sum(r["lib_misflag"] for r in subset)
        roots = [r for r in subset if "root_ok" in r]
        root_text = f"  root-cause found {sum(r['root_ok'] for r in roots)}/{len(roots)}" if roots else ""
        print(f"{label:34} n={n:3}  parsed {parsed}/{n}  crash-site correct {top}/{n} ({100*top/n:.0f}%)  "
              f"confident-wrong {wrong}  type {etype}/{len(typed)}  library frames flagged as app {mis}/{lib}{root_text}")

    print()
    supported = [r for r in scored if r["supported"]]
    summarize("ALL supported-language", supported)
    for lang in sorted({r["lang"] for r in supported}):
        summarize(f"  {lang}", [r for r in supported if r["lang"] == lang])
    for variant in ("native", "linux-ci", "windows", "log-prefixed", "json-escaped"):
        summarize(f"  variant {variant}", [r for r in supported if r["variant"] == variant])
    unsupported = [r for r in scored if not r["supported"]]
    if unsupported:
        summarize("NOT-YET-SUPPORTED languages", unsupported)


if __name__ == "__main__":
    raise SystemExit(main())
