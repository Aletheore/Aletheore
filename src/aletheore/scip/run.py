"""Find and run SCIP indexers that are already installed, so a scan can use exact edges without extra steps.

Two kinds of indexer. scip-typescript and scip-go read the project's files and ask the language's own tooling to
resolve them; they do not run the project's code. scip-java (Maven/Gradle) and rust-analyzer (build scripts, proc
macros) execute the project's own build, which is arbitrary code from whoever wrote the repo. So the default mode,
"safe", runs only the first kind; "all" (`--scip-auto`) runs both, and "off" runs none. Indexers are never installed
for the user, and every command is announced before it runs.
"""
from __future__ import annotations

import shutil
import subprocess  # nosec B404 - runs fixed indexer commands with an argument list
from dataclasses import dataclass
from pathlib import Path

from ..subprocess_utils import command_argv

DEFAULT_TIMEOUT = 600
MODES = ("safe", "all", "off")


@dataclass(frozen=True)
class IndexerSpec:
    language: str
    binary: str
    argv: tuple[str, ...]            # arguments after the binary; "{out}" is replaced by the output file
    markers: tuple[str, ...]         # a file in the repo root that says this language is present
    runs_project_code: bool


INDEXERS: tuple[IndexerSpec, ...] = (
    IndexerSpec("typescript", "scip-typescript", ("index", "--output", "{out}"), ("tsconfig.json", "package.json"), False),
    IndexerSpec("go", "scip-go", ("--output", "{out}"), ("go.mod",), False),
    IndexerSpec("java", "scip-java", ("index", "--output", "{out}"), ("pom.xml", "build.gradle", "build.gradle.kts"), True),
    IndexerSpec("rust", "rust-analyzer", ("scip", ".", "--output", "{out}"), ("Cargo.toml",), True),
)


def plan_runs(repo: Path, mode: str, which=shutil.which) -> list[tuple[IndexerSpec, str]]:
    """(indexer, resolved binary path) for every indexer the mode allows whose language is present and binary installed."""
    if mode == "off":
        return []
    out = []
    for spec in INDEXERS:
        if spec.runs_project_code and mode != "all":
            continue
        if not any((repo / m).exists() for m in spec.markers):
            continue
        binary = which(spec.binary)
        if binary:
            out.append((spec, binary))
    return out


def _argv(spec: IndexerSpec, binary: str, repo: Path, out: Path) -> list[str]:
    args = [a.replace("{out}", str(out)) for a in spec.argv]
    if spec.language == "typescript" and not (repo / "tsconfig.json").exists():
        args.append("--infer-tsconfig")  # a JavaScript project or one without a root tsconfig
    return command_argv(binary, *args, cwd=repo)


def run_indexers(repo: Path, out_dir: Path, mode: str = "safe", timeout: int = DEFAULT_TIMEOUT, runner=subprocess.run,
                 which=shutil.which, say=print) -> tuple[list[Path], list[str]]:
    """Run the indexers `mode` allows; (index files written, notes for everything skipped or failed). Never raises.

    Output goes to `out_dir`, never into the repository. In the default mode an indexer that is not installed is not
    mentioned (most machines have none); one that would run the project's build is mentioned once, so the user knows
    `--scip-auto` exists."""
    repo = Path(repo)
    paths: list[Path] = []
    notes: list[str] = []
    if mode == "off":
        return paths, notes
    for spec in INDEXERS:
        if not any((repo / m).exists() for m in spec.markers):
            continue
        binary = which(spec.binary)
        if not binary:
            if mode == "all":
                notes.append(f"{spec.binary}: not installed, so {spec.language} edges use Aletheore's own analysis")
            continue
        if spec.runs_project_code and mode != "all":
            notes.append(f"{spec.binary} is installed but not run: it runs your project's own build. Use --scip-auto to allow it")
            continue
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{spec.language}.scip"
            argv = _argv(spec, binary, repo, out)
            say(f"Running {spec.binary} in {repo} (timeout {timeout}s)...")
            done = runner(argv, cwd=repo, capture_output=True, text=True, timeout=timeout, check=False)  # nosec B603 - fixed indexer argv
        except subprocess.TimeoutExpired:
            notes.append(f"{spec.binary}: timed out after {timeout}s; {spec.language} edges use Aletheore's own analysis")
            continue
        except (OSError, ValueError) as exc:
            notes.append(f"{spec.binary}: could not run ({exc.__class__.__name__}); {spec.language} edges use Aletheore's own analysis")
            continue
        if done.returncode != 0:
            tail = (done.stderr or "").strip().splitlines()[-1:] or [""]
            notes.append(f"{spec.binary}: exit {done.returncode} ({tail[0][:120]}); {spec.language} edges use Aletheore's own analysis")
        elif not out.is_file():
            notes.append(f"{spec.binary}: finished but wrote no index; {spec.language} edges use Aletheore's own analysis")
        else:
            paths.append(out)
    return paths, notes
