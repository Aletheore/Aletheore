"""Score `aletheore tests-for` against measured per-test coverage.

usage: score.py REPO TRUTH.json [--out results/x.json] [--held-out] [--call-depth N] [--rescan]

The truth file comes from truth_python.py or truth_go.py and shares no code with the scanner. For every source file
in the truth, five selections are compared with the test files that actually executed that file:

  likely      today's high-confidence tier (direct import or naming match)
  today       today's whole answer (high-confidence plus transitive imports)
  calls       the third signal alone
  likely+calls
  today+calls

--held-out prints only the macro line, so a held-out repository can be scored once without its misses being read.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - a fixed argument list, never a shell
import sys
from pathlib import Path

VARIANTS = ("likely", "today", "calls", "likely+calls", "today+calls")


def aletheore_cmd() -> list[str]:
    """The CLI that belongs to the interpreter running this script, so the scan and the score use one install."""
    sibling = Path(sys.executable).with_name("aletheore")
    if sibling.exists():
        return [str(sibling)]
    found = shutil.which("aletheore")
    if found:
        return [found]
    return [sys.executable, "-c", "from aletheore.cli import app; app()"]


def ensure_scan(repo: Path, rescan: bool) -> None:
    if (repo / ".aletheore" / "air.json").exists() and not rescan:
        return
    cmd = [*aletheore_cmd(), "scan", "."]
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True)  # nosec B603 - this script's own argv


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("truth", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--held-out", action="store_true")
    ap.add_argument("--call-depth", type=int, default=2)
    ap.add_argument("--rescan", action="store_true")
    args = ap.parse_args()

    repo = args.repo.resolve()
    truth_doc = json.loads(args.truth.read_text())
    truth = {path: set(tests) for path, tests in truth_doc["truth"].items() if tests}
    collected = set(truth_doc.get("collected") or [])
    suite = len(collected) or len({t for tests in truth.values() for t in tests})

    ensure_scan(repo, args.rescan)
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())

    from aletheore.tests_for import call_graph_index, tests_for_data

    index = call_graph_index(evidence)
    modules = {m["path"] for m in evidence["repository"]["modules"] if m.get("path")}

    rows = []
    skipped = []
    for path in sorted(truth):
        if path not in modules:
            skipped.append(path)
            continue
        data = tests_for_data(evidence, repo, path, call_depth=args.call_depth, graph=index)
        likely = set(data["likely"])
        today = likely | set(data["transitive_only"])
        calls = set(data["via_calls"])
        selections = {
            "likely": likely,
            "today": today,
            "calls": calls,
            "likely+calls": likely | calls,
            "today+calls": today | calls,
        }
        expected = truth[path]
        row: dict = {"file": path, "truth": len(expected)}
        for name in VARIANTS:
            selected = selections[name]
            hit = len(selected & expected)
            row[name] = {
                "precision": hit / len(selected) if selected else 0.0,
                "recall": hit / len(expected) if expected else 0.0,
                "suite": len(selected) / suite if suite else 0.0,
            }
        rows.append(row)

    if not rows:
        print(f"{repo.name}: no source file in the truth is in the scan ({len(skipped)} skipped)")
        return 1

    if not args.held_out:
        print(f"{'file':44} {'truth':>5} " + " ".join(f"| {name:>22}" for name in VARIANTS))
        print(f"{'':44} {'':>5} " + " ".join("|    p     r  suite  " for _ in VARIANTS))
        for row in rows:
            line = f"{row['file']:44} {row['truth']:5} "
            for name in VARIANTS:
                m = row[name]
                line += f"| {m['precision']:5.2f} {m['recall']:5.2f} {m['suite'] * 100:5.0f}% "
            print(line)
        print("-" * 130)

    macro: dict[str, dict[str, float]] = {}
    for name in VARIANTS:
        macro[name] = {
            key: sum(row[name][key] for row in rows) / len(rows) for key in ("precision", "recall", "suite")
        }
    print(f"{repo.name}: {len(rows)} file(s), suite {suite} test file(s)")
    for name in VARIANTS:
        m = macro[name]
        print(f"  {name:14} precision {m['precision']:.2f}  recall {m['recall']:.2f}  suite {m['suite'] * 100:.0f}%")
    if skipped:
        print(f"  {len(skipped)} truth file(s) are not in the scan and were skipped")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({
            "repo": repo.name, "pin": truth_doc.get("pin"), "call_depth": args.call_depth,
            "suite": suite, "rows": rows, "macro": macro, "skipped": skipped,
        }, indent=1))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
