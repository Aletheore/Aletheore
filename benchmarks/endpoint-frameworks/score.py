"""Score the auth read for the frameworks added in `extra_routes` against hand-read labels from real repositories.

    python score.py [--repos ~/dev/endpoint-audit-repos]

A label is `correct` when the scanner's verdict equals the label (true / false / null = abstain), `wrong` when it states the opposite
(the costly case), `missed` when it abstains on a route the source decides, and `absent` when the route is not found at all."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from aletheore.endpoints import map_api_endpoints  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default=str(Path.home() / "dev" / "endpoint-audit-repos"))
    ap.add_argument("--max-missed", type=int, default=0, help="routes the scanner may abstain on before the run fails (default 0)")
    args = ap.parse_args()
    labels = json.loads((HERE / "labels.json").read_text())["labels"]
    absent_repos = sorted({label["repo"] for label in labels if not (Path(args.repos) / label["repo"]).exists()})
    if absent_repos:
        # A repository that is not cloned would score every one of its routes "absent" and hide a broken reader behind a clean exit.
        print(f"cannot score: {len(absent_repos)} labelled repositories are not under {args.repos}: {', '.join(absent_repos)}", file=sys.stderr)
        return 2
    scans: dict[str, list[dict]] = {}
    tally = {"correct": 0, "wrong": 0, "missed": 0, "absent": 0}
    for label in labels:
        repo = label["repo"]
        if repo not in scans:
            path = Path(args.repos) / repo
            scans[repo] = map_api_endpoints(path)["endpoints"]
        hits = [e for e in scans[repo] if e["framework"] == label["framework"] and e["method"] == label["method"]
                and e["path"].rstrip("/") == (label["path"].rstrip("/") or "") and (not label.get("file") or label["file"] in e["file"])]
        if not hits:
            verdict = "absent"
        else:
            got = (hits[0].get("auth") or {}).get("required")
            want = label["auth"]
            verdict = "correct" if got == want else "missed" if got is None else "wrong"
        tally[verdict] += 1
        if verdict != "correct":
            print(f"{verdict.upper():8} {label['framework']} {label['method']} {label['path']} ({label['repo']}): {label['why']}")
    n = len(labels)
    stated = tally["correct"] + tally["wrong"]
    print(f"\n{n} labelled routes: {tally['correct']} correct, {tally['wrong']} wrong, {tally['missed']} missed, {tally['absent']} absent")
    print(f"verdict accuracy {tally['correct'] / n:.3f}; wrong claims {tally['wrong']}")
    # A wrong claim, a route that is no longer found, or more abstentions than allowed all mean the reader got worse.
    return 1 if tally["wrong"] or tally["absent"] or tally["missed"] > args.max_missed else 0


if __name__ == "__main__":
    raise SystemExit(main())
