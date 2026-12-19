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
import subprocess  # nosec B404 - runs the benchmark programs and git with literal argument lists, never a shell
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scenarios import SCENARIOS  # noqa: E402

from typer.testing import CliRunner  # noqa: E402

from aletheore.cli import app  # noqa: E402
from aletheore.evidence import load_evidence  # noqa: E402
from aletheore.git_exec import git_executable  # noqa: E402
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
        built = subprocess.run(scenario.build, cwd=root, capture_output=True, text=True, env=env)  # nosec B603 B607 - the scenario's own build command, a literal list in scenarios.py
        if built.returncode != 0:
            return "", f"BUILD FAILED: {built.stderr[:300]}"
    cmd = [sys.executable if c == "{python}" else c for c in scenario.run]
    done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, env=env, timeout=120)  # nosec B603 B607 - the scenario's own program, a literal list in scenarios.py
    return (done.stdout + "\n" + done.stderr if scenario.both else done.stderr), ""


def _variants(trace: str, root: Path, scenario=None) -> dict[str, str]:
    prefix = str(root)
    out = {"native": trace, "linux-ci": trace.replace(prefix, "/home/ci/build")}

    def to_windows(match):
        return "C:\\build" + match.group(1).replace("/", "\\")

    windows = trace
    for rel in sorted(getattr(scenario, "files", {}), key=len, reverse=True):  # exact repo paths first: they may hold spaces
        windows = windows.replace(f"{prefix}/{rel}", "C:\\build\\" + rel.replace("/", "\\"))
    out["windows"] = re.sub(re.escape(prefix) + r"((?:/[^\s:()\"'\]]+)+)", to_windows, windows)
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


COMMENT = {".py": "#", ".js": "//", ".mjs": "//", ".java": "//", ".go": "//", ".rb": "#", ".php": "//"}


def _git(root: Path, *args: str) -> str:
    return subprocess.run([git_executable(), "-C", str(root), "-c", "user.email=b@b", "-c", "user.name=b", *args],  # nosec B603 - absolute git, literal arguments
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _apply_drift(kind: str, scenario, target: Path, truth) -> None:
    text = target.read_text()
    mark = COMMENT.get(target.suffix, "//")
    if kind == "shift":  # 3 comment lines on top: every line moves
        target.write_text("".join(f"{mark} drift {i}\n" for i in range(3)) + text)
    elif kind == "edit":  # a line added inside the crashing function, just before the crash line
        lines = text.splitlines(keepends=True)
        at = _marker_line(scenario.files[truth[1]], "CRASH") - 1
        lines.insert(at, f"{mark} drift\n")
        target.write_text("".join(lines))
    elif kind == "rename":  # the crashing function is renamed
        target.write_text(re.sub(rf"\b{re.escape(truth[2])}\b", truth[2] + "_v2", text))


def _drift_row(scenario, runner, root: Path, stderr: str, resolver, use_commit: bool, tag: str, kind: str = "shift") -> dict | None:
    """The code changes after the crash: 3 comment lines go on top of the crashing file, then the repo is scanned.
    right = the crash function named; warned = told the code changed (or weak); silent-wrong = a different function, no warning."""
    truth = scenario.truths[0]
    if truth[2] == "*":
        return None
    drift_root = root.parent / f"repo-{tag}"
    shutil.copytree(root, drift_root, ignore=shutil.ignore_patterns(".aletheore", "out"))
    _git(drift_root, "init", "-q")
    _git(drift_root, "add", "-A")
    _git(drift_root, "commit", "-q", "-m", "crashed")
    sha = _git(drift_root, "rev-parse", "HEAD")
    target = drift_root / truth[1]
    crash_text = scenario.files[truth[1]].splitlines()[_marker_line(scenario.files[truth[1]], "CRASH") - 1].strip()
    _apply_drift(kind, scenario, target, truth)
    runner.invoke(app, ["scan", str(drift_root), "--no-check-vulnerabilities", "--no-check-licenses", "--no-check-infrastructure"])
    evidence = load_evidence(drift_root)
    text = stderr.replace(str(root), str(drift_root))
    try:
        result = resolver(evidence, text, commit=sha) if use_commit else resolver(evidence, text)
    except Exception as exc:  # noqa: BLE001
        return {"id": scenario.id, "lang": scenario.lang, "variant": tag, "outcome": "error", "note": str(exc)[:80]}
    if result is None:
        return {"id": scenario.id, "lang": scenario.lang, "variant": tag, "outcome": "error", "note": "nothing parsed"}
    hits = [e for e in result["frames"] if e["resolution"]["confidence"] in ("exact", "inferred", "weak")]
    if not hits:
        return {"id": scenario.id, "lang": scenario.lang, "variant": tag, "outcome": "warned", "note": "nothing resolved"}
    res = hits[-1]["resolution"]
    warned = res["confidence"] == "weak" or bool(res.get("suggestion") and ("changed" in res["suggestion"] or "differs" in res["suggestion"]
                                                                            or "modified" in res["suggestion"]))
    want = truth[2] + "_v2" if kind == "rename" else truth[2]
    right = res["file"] == truth[1] and res["symbol"] == want and res["confidence"] != "weak"
    outcome = "right" if right else ("warned" if warned else "silent-wrong")
    row = {"id": scenario.id, "lang": scenario.lang, "variant": tag, "outcome": outcome,
           "note": f"{res['file']} {res['symbol']} {res['confidence']}" if outcome != "right" else ""}
    if kind == "edit" and right and res.get("line"):
        new_lines = target.read_text().splitlines()
        row["line_ok"] = 0 < res["line"] <= len(new_lines) and new_lines[res["line"] - 1].strip() == crash_text
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolver-module", help="path to an older runtime_resolve.py, to measure what a change fixed")
    ap.add_argument("--drift", action="store_true", help="also run the code-drift variants")
    ap.add_argument("--round", default="all")
    ap.add_argument("--json")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args()

    resolver = resolve_runtime_error
    if args.resolver_module:
        import importlib.util

        spec = importlib.util.spec_from_file_location("old_runtime_resolve", args.resolver_module)
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        resolver = old.resolve_runtime_error
    drift_rows = []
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
        scanned = runner.invoke(app, ["scan", str(root), "--no-check-vulnerabilities", "--no-check-licenses", "--no-check-infrastructure"])
        if scanned.exit_code != 0:
            rows.append({"id": scenario.id, "lang": scenario.lang, "supported": scenario.supported, "error": f"scan failed: {scanned.output[-200:]}"})
            continue
        evidence = load_evidence(root)
        for variant, text in _variants(stderr, root, scenario).items():
            prefixes = ["C:\\build"] if variant == "windows" else (["/home/ci/build"] if variant == "linux-ci" else [str(root)])
            row = _score(scenario, evidence, text, root, prefixes)
            rows.append({"id": scenario.id, "lang": scenario.lang, "supported": scenario.supported, "variant": variant,
                         "seconds": round(time.time() - started, 1), **row})
        if args.drift:
            for kind, tag, use_commit in (("shift", "drift", False), ("shift", "drift+commit", True),
                                          ("edit", "edit", False), ("edit", "edit+commit", True),
                                          ("rename", "rename", False), ("rename", "rename+commit", True)):
                row = _drift_row(scenario, runner, root, stderr, resolver, use_commit, tag, kind)
                if row:
                    drift_rows.append(row)
        if args.keep:
            (base / scenario.id / "stderr.txt").write_text(stderr)

    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1))
    report(rows)
    if drift_rows:
        print("\ncode drift (trace from the old code, scan of the new):")
        for tag in ("drift", "drift+commit", "edit", "edit+commit", "rename", "rename+commit"):
            sub = [r for r in drift_rows if r["variant"] == tag]
            counts = {k: sum(1 for r in sub if r["outcome"] == k) for k in ("right", "warned", "silent-wrong", "error")}
            lines = [r for r in sub if "line_ok" in r]
            line_text = f"  line still on the crash statement {sum(r['line_ok'] for r in lines)}/{len(lines)}" if lines else ""
            print(f"  {tag:14} n={len(sub)}  right {counts['right']}  warned {counts['warned']}  silent-wrong {counts['silent-wrong']}  error {counts['error']}{line_text}")
            for r in sub:
                if r["outcome"] == "silent-wrong":
                    print(f"      silent-wrong: {r['id']} -> {r['note']}")
        if args.json:
            Path(args.json).with_suffix(".drift.json").write_text(json.dumps(drift_rows, indent=1))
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
