"""Measure `aletheore.column_use` on real apps. Each command reads one bare clone (`git clone --bare --single-branch URL APP.git`).

    run.py links   APP.git N        N random "still used" links with the code around them (mark 1)
    run.py columns APP.git N        N random columns with their text hits and nothing from the tool, to judge by hand (mark 2)
    run.py found   APP.git FILE     whether each TABLE.COLUMN in FILE gets a "still used" link, and one of them (mark 2)
    run.py drops   APP.git OUT.json up to 40 commits that drop or rename a column, with what `impact` reports (mark 3)
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from aletheore.column_use import _schema, dropped_column_uses  # noqa: E402
from aletheore.column_use.dropped import _events  # noqa: E402
from aletheore.column_use.link import link_columns  # noqa: E402
from aletheore.column_use.models import code_files, find_models  # noqa: E402
from aletheore.diff_symbols import parse_unified_diff  # noqa: E402

SEED = 20261224
MOST_COMMITS = 40
EVERYWHERE = {"id", "created_at", "updated_at", "deleted_at", "created_on", "changed_on"}
SOURCES = (".py", ".rb", ".rake", ".jbuilder", ".erb", ".php", ".html", ".sql", ".haml", ".slim", ".js", ".ts", ".toml", ".json", "Gemfile")


def git(clone: str, *args: str) -> str:
    return subprocess.run(["git", "-C", clone, *args], capture_output=True, check=True).stdout.decode("utf-8", "replace")


@contextmanager
def tree(clone: str, commit: str):
    """The source files of one commit, in a temporary folder."""
    with tempfile.TemporaryDirectory() as folder:
        archive = subprocess.Popen(["git", "-C", clone, "archive", commit], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        subprocess.run(["tar", "x", "-C", folder, "--exclude=node_modules", *(f"--include=*{end}" for end in SOURCES)],
                       stdin=archive.stdout, stderr=subprocess.DEVNULL)
        archive.stdout.close()
        archive.wait()
        yield Path(folder).resolve()


def around(root: Path, file: str, line: int) -> str:
    text = (root / file).read_text(errors="replace").split("\n")
    return "\n".join(("> " if i == line - 1 else "  ") + text[i][:150] for i in range(max(0, line - 7), min(len(text), line + 2)))


def links(clone: str, n: str) -> None:
    with tree(clone, "HEAD") as root:
        started = time.process_time()
        schema = _schema(root)
        files, _ = code_files(root)
        models = find_models(files, schema)
        found = link_columns(files, models, {(t["name"], c["name"]) for t in schema["tables"] for c in t["columns"]})
        used = [u for u in found if u.certainty == "used"]
        print(f"# {clone} {git(clone, 'rev-parse', 'HEAD').strip()} tables {len(schema['tables'])} models {len(models)} used {len(used)} "
              f"possible {len(found) - len(used)} cpu {time.process_time() - started:.0f}s")
        for i, use in enumerate(random.Random(SEED).sample(used, min(int(n), len(used)))):
            print(f"\n## {i + 1} {use.table}.{use.column} [{use.link}] {use.file}:{use.line}\n{around(root, use.file, use.line)}")


def columns(clone: str, n: str) -> None:
    with tree(clone, "HEAD") as root:
        schema = _schema(root)
        every = sorted((t["name"], c["name"]) for t in schema["tables"] for c in t["columns"] if c["name"] not in EVERYWHERE)
        files, _ = code_files(root)
        for i, (table, column) in enumerate(random.Random(SEED).sample(every, min(int(n), len(every)))):
            word = re.compile(rf"\b{re.escape(column)}\b|\b{re.escape(column.removesuffix('_id'))}\b" if column.endswith("_id") else rf"\b{re.escape(column)}\b")
            hits = [(f.path, k + 1, text.strip()[:140]) for f in files if column.removesuffix("_id").encode() in f.source
                    for k, text in enumerate(f.lines) if word.search(text)]
            near = [h for h in hits if table.rstrip("s").split("_")[-1] in h[0].lower() or table.rstrip("s").split("_")[-1] in h[2].lower()]
            print(f"\n## {i + 1} {table}.{column}  ({len(hits)} text hits, {len(near)} beside the table's name)")
            for path, line, text in [*near[:7], *[h for h in hits if h not in near][:3]]:
                print(f"  {path[-70:]}:{line}  {text}")


def found(clone: str, listed: str) -> None:
    wanted = [tuple(line.split()[0].rsplit(".", 1)) for line in Path(listed).read_text().splitlines() if line.strip()]
    with tree(clone, "HEAD") as root:
        schema = _schema(root)
        files, _ = code_files(root)
        uses = link_columns(files, find_models(files, schema), set(wanted))
        for table, column in wanted:
            used = [u for u in uses if (u.table, u.column, u.certainty) == (table, column, "used")]
            possible = sum((u.table, u.column, u.certainty) == (table, column, "possible") for u in uses)
            print(f"{'FOUND ' if used else 'missed'} {table}.{column} used {len(used)} possible {possible}")
            if used:
                use = random.Random(SEED).choice(used)
                print(f"    [{use.link}] {use.file}:{use.line}  {use.text[:140]}")


def dropping_commits(clone: str) -> list[str]:
    """Commits on the default branch that add a migration which drops or renames a column of a table it did not create."""
    log = git(clone, "log", "--first-parent", "-m", "--min-parents=1", "--reverse", "--diff-filter=A", "--no-renames", "--name-only", "--format=@%H")
    commits, commit = [], ""
    for line in log.split("\n"):
        if line.startswith("@"):
            commit = line[1:]
        elif re.search(r"(migrations?/|db/migrate/|versions/).*\.(py|rb|php|sql)$", line) and "test" not in line.lower() and commit not in commits[-1:]:
            try:
                events = _events(git(clone, "show", f"{commit}:{line}").encode(), line)
            except (subprocess.CalledProcessError, RecursionError):
                continue
            made = {e["table"] for e in events if e["kind"] == "create_table"}
            if any(e["kind"] in ("remove_column", "rename_column") and e["table"] not in made for e in events):
                commits.append(commit)
    return commits


def report(clone: str, commit: str) -> dict:
    diff = git(clone, "diff", "-U0", "--no-color", "--find-renames", "--src-prefix=a/", "--dst-prefix=b/", f"{commit}^1", commit, "--")
    with tree(clone, commit) as root:
        started = time.process_time()
        result = dropped_column_uses(root, parse_unified_diff(diff))
        for column in result["columns"]:
            for use in column["used"][:6]:
                use["around"] = around(root, use["file"], use["line"])
    return {"commit": commit, "date": git(clone, "show", "-s", "--format=%cs", commit).strip(), "cpu": round(time.process_time() - started, 1), **result}


def drops(clone: str, out: str) -> None:
    every = dropping_commits(clone)
    picked = sorted(random.Random(SEED).sample(every, min(MOST_COMMITS, len(every))), key=every.index)
    with ProcessPoolExecutor(4) as pool:
        reports = list(pool.map(report, [clone] * len(picked), picked))
    Path(out).write_text(json.dumps(reports, indent=1))
    dropped = [c for r in reports for c in r["columns"]]
    print(f"{clone}: {len(every)} commits drop a column, {len(picked)} checked, {len(dropped)} columns, "
          f"{sum(bool(c['used']) for c in dropped)} still used, {sum(not c['used'] and c['possible_total'] > 0 for c in dropped)} only possibly")


if __name__ == "__main__":
    {"links": links, "columns": columns, "found": found, "drops": drops}[sys.argv[1]](*sys.argv[2:])
