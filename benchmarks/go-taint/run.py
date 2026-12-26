"""Score the Go HTTP-input-to-command-execution Joern query on 17 fixtures with known flows.

fixtures/p01..p12 each contain a real request-to-exec flow (p09 reads a JSON body, outside the source catalog);
n01..n05 contain none (n03 passes the value through strconv.Atoi, which the query does not treat as a sanitizer).
Needs Joern (`gosrc2cpg` and `joern` on PATH, or JOERN_CLI pointing at joern-cli/).

    python benchmarks/go-taint/run.py
"""
import json
import os
import shutil
import subprocess  # nosec B404 - runs Joern with literal argument lists, never a shell
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
QUERY = HERE.parent.parent / "src" / "aletheore" / "static_analysis" / "joern_queries" / "go_taint_paths.sc"
POSITIVES = {f"p{i:02d}.go" for i in range(1, 13)}
NEGATIVES = {f"n{i:02d}.go" for i in range(1, 6)}


def tool(name):
    base = os.environ.get("JOERN_CLI")
    return str(Path(base) / name) if base else shutil.which(name)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        cpg, out = Path(tmp) / "cpg.bin", Path(tmp) / "paths.json"
        subprocess.run([tool("gosrc2cpg"), str(HERE / "fixtures"), "-o", str(cpg)], cwd=tmp, check=True, capture_output=True)  # nosec B603 - fixed argv
        result = subprocess.run([tool("joern"), "--script", str(QUERY), "--param", f"cpgPath={cpg}", "--param", f"outputPath={out}"],
                                cwd=tmp, capture_output=True, text=True)  # nosec B603 - fixed argv
        if not out.exists():
            sys.exit(f"query produced no output:\n{result.stdout[-800:]}")
        paths = json.loads(out.read_text())
    files = {Path(node["file"]).name for path in paths for node in path["nodes"]}
    found, missed, false = sorted(POSITIVES & files), sorted(POSITIVES - files), sorted(NEGATIVES & files)
    print(f"paths {len(paths)}  recall {len(found)}/{len(POSITIVES)}  false flows {len(false)}/{len(NEGATIVES)}")
    print("missed:", missed, "false:", false)


if __name__ == "__main__":
    main()
