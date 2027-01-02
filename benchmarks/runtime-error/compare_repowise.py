"""Compare `aletheore runtime-error` with Repowise's production-errors placement on the same real crashes.

    python compare_repowise.py --repowise /path/to/repowise [--only ID ...] [--json out.json]

Each scenario runs once; both tools get the identical stderr, on the same commit. Repowise runs with a
sandboxed HOME (its `init` writes agent config into the home directory), no model, no key.
Scored as correct / wrong / no-answer: a tool that abstains is not counted wrong.
"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess  # nosec B404 - runs git and the repowise CLI with literal argument lists, never a shell
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bench import _marker_line, _materialize, _run  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402

from typer.testing import CliRunner  # noqa: E402

from aletheore.cli import app  # noqa: E402
from aletheore.evidence import load_evidence  # noqa: E402
from aletheore.git_exec import git_executable  # noqa: E402
from aletheore.runtime_resolve import resolve_runtime_error  # noqa: E402

PLATFORM = {"python": "python", "node": "node", "java": "java", "go": "go"}


def git(root, *args):
    return subprocess.run([git_executable(), "-C", str(root), "-c", "user.email=b@b", "-c", "user.name=b", *args],  # nosec B603 - absolute git, literal arguments
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def truths_of(scenario):
    return [(file, _marker_line(scenario.files[file], marker), func) for marker, file, func in scenario.truths]


def ours(evidence, text, scenario) -> tuple[str, str]:
    result = resolve_runtime_error(evidence, text)
    if result is None:
        return "no-answer", "nothing parsed"
    hits = [e for e in result["frames"] if e["resolution"]["confidence"] in ("exact", "inferred", "weak")]
    if not hits:
        return "no-answer", "nothing resolved"
    top = hits[-1]
    res = top["resolution"]
    if res["confidence"] == "weak":
        return "no-answer", f"ambiguous {res['suggestion']}"
    for file, line, func in truths_of(scenario):
        if res["file"] == file and top["frame"]["line"] == line and (func == "*" or res["symbol"] == func):
            return "correct", ""
    return "wrong", f"{res['file']}:{top['frame']['line']} {res['symbol']}"


def theirs(db: Path, workload: str, scenario) -> tuple[str, str]:
    con = sqlite3.connect(db)
    row = con.execute(
        "select g.raised_symbol_id, g.raised_line, g.raised_reason from evidence_error_groups g "
        "join evidence_runs r on r.id = g.run_id where r.workload_name = ? order by r.ingested_at desc limit 1",
        (workload,),
    ).fetchone()
    con.close()
    if row is None:
        return "no-answer", "no group stored"
    symbol, line, reason = row
    if not symbol:
        return "no-answer", f"not placed ({reason})"
    file, _, func = symbol.partition("::")
    for tfile, tline, tfunc in truths_of(scenario):
        if file == tfile and line == tline and (tfunc == "*" or re.split(r"::|\.", func)[-1] == tfunc):
            return "correct", ""
    return "wrong", f"{file}:{line} {func}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repowise", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--json")
    args = ap.parse_args()

    base = Path(tempfile.mkdtemp(prefix="rwcmp-")).resolve()
    home = base / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        env.pop(key, None)
    runner = CliRunner()
    rows = []
    scenarios = [s for s in SCENARIOS if s.supported and s.lang in PLATFORM and (not args.only or s.id in args.only)]
    skipped = sorted({s.lang for s in SCENARIOS if s.supported and s.lang not in PLATFORM})
    if skipped:
        print(f"not compared (Repowise's errors-export documents no platform for them): {', '.join(skipped)}")
    for s in scenarios:
        work = base / s.id
        repo = work / "repo"
        repo.mkdir(parents=True)
        _materialize(s, repo)
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
        sha = git(repo, "rev-parse", "HEAD")
        stderr, problem = _run(s, repo)
        if problem or not stderr.strip():
            rows.append({"id": s.id, "lang": s.lang, "error": problem or "no stderr"})
            continue
        shutil.rmtree(repo / "out", ignore_errors=True)
        if runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses", "--no-check-infrastructure"]).exit_code != 0:
            rows.append({"id": s.id, "lang": s.lang, "error": "our scan failed"})
            continue
        evidence = load_evidence(repo)

        rw = work / "rw"  # a separate checkout of the same commit for Repowise
        subprocess.run([git_executable(), "clone", "-q", str(repo), str(rw)], check=True, capture_output=True)  # nosec B603 - absolute git, local paths
        started = time.time()
        init = subprocess.run([args.repowise, "init", "--no-prose", "-y", "--no-editor-setup", str(rw)], capture_output=True,  # nosec B603 - the repowise binary the caller named, literal arguments
                              text=True, encoding="utf-8", env=env, cwd=rw, timeout=600)
        index_s = round(time.time() - started, 1)
        if init.returncode != 0:
            rows.append({"id": s.id, "lang": s.lang, "error": f"repowise init failed: {(init.stdout + init.stderr)[-300:]}"})
            continue
        db = rw / ".repowise" / "wiki.db"

        forms = {"native": (stderr, str(repo)),
                 "linux-ci": (stderr.replace(str(repo), "/home/ci/build"), "/home/ci/build")}
        for form, (text, runtime_root) in forms.items():
            t0 = time.time()
            ours_result = ours(evidence, text, s)
            ours_ms = round((time.time() - t0) * 1000)
            etype = (s.etype or "Error").replace(" ", "_")
            scope = form.replace("-", "")
            doc = {"repowise_errors_export": 1, "provider": "bench", "instance": "local", "scope": scope, "environment": "production",
                   "window": {"start": "2026-12-10T00:00:00Z", "end": "2026-12-11T00:00:00Z"},
                   "issues": [{"id": "1", "type": etype, "handled": False, "level": "error", "status": "active", "count": 5, "users": 2,
                               "sample": {"event": "e1", "at": "2026-12-10T10:00:00Z", "release": sha, "commit": sha,
                                          "platform": PLATFORM[s.lang], "stacktrace": text}}]}
            export = work / f"errors-{form}.json"
            export.write_text(json.dumps(doc))
            t0 = time.time()
            added = subprocess.run([args.repowise, "evidence", "add", str(export), "--environment", "production",  # nosec B603 - the repowise binary the caller named, literal arguments
                                    "--runtime-root", runtime_root], capture_output=True, text=True, encoding="utf-8", env=env, cwd=rw, timeout=300)
            ingest_ms = round((time.time() - t0) * 1000)
            theirs_result = ("no-answer", f"evidence add failed: {(added.stdout + added.stderr)[-200:]}") if added.returncode != 0 \
                else theirs(db, f"bench:local/{scope}", s)
            rows.append({"id": s.id, "lang": s.lang, "form": form, "ours": ours_result[0], "ours_note": ours_result[1],
                         "theirs": theirs_result[0], "theirs_note": theirs_result[1], "ours_ms": ours_ms,
                         "theirs_ingest_ms": ingest_ms, "theirs_index_s": index_s})
            print(f"{s.id:30} {form:9} ours={ours_result[0]:9} theirs={theirs_result[0]:9} {ours_result[1][:30]:30} | {theirs_result[1][:70]}", flush=True)

    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1))
    summarize(rows)
    shutil.rmtree(base, ignore_errors=True)
    return 0


def summarize(rows):
    done = [r for r in rows if "error" not in r]
    for r in rows:
        if "error" in r:
            print(f"ERROR {r['id']}: {r['error']}")
    print()
    for label, subset in [("ALL", done)] + [(f"  {l}", [r for r in done if r["lang"] == l]) for l in sorted({r["lang"] for r in done})] \
            + [(f"  form {f}", [r for r in done if r["form"] == f]) for f in ("native", "linux-ci")]:
        n = len(subset)
        if not n:
            continue
        def c(tool, k):
            return sum(1 for r in subset if r[tool] == k)
        print(f"{label:14} n={n:3}  aletheore correct {c('ours','correct')} wrong {c('ours','wrong')} no-answer {c('ours','no-answer')}"
              f"   |  repowise correct {c('theirs','correct')} wrong {c('theirs','wrong')} no-answer {c('theirs','no-answer')}")
    t = [r["theirs_ingest_ms"] for r in done]
    o = [r["ours_ms"] for r in done]
    if t:
        print(f"\ntime per trace: aletheore median {sorted(o)[len(o)//2]} ms (scan done separately); "
              f"repowise ingest median {sorted(t)[len(t)//2]} ms, plus a one-off index of {sorted(r['theirs_index_s'] for r in done)[len(done)//2]} s per repo")


if __name__ == "__main__":
    raise SystemExit(main())
