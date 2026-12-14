"""Run the exact-edge tools Aletheore ships, so a scan resolves calls exactly without extra steps.

The tools (see provision.py) are pinned, checksum-verified and fetched once into the user's home folder. Two kinds:
some only read the project's files (TypeScript, Python, Go, Ruby, C/C++), others run the project's own build (Java,
Rust, C#), which is arbitrary code from whoever wrote the repo. Mode "all" (the default) runs both, "safe" only the
first kind, "off" none. Every run is announced, output goes outside the repository, and any failure falls back to
Aletheore's own call analysis.
"""
from __future__ import annotations

import subprocess  # nosec B404 - runs fixed indexer commands with an argument list
import sys
from dataclasses import dataclass
from pathlib import Path

from ..subprocess_utils import command_argv
from . import provision

DEFAULT_TIMEOUT = 600
MODES = ("safe", "all", "off")


@dataclass(frozen=True)
class IndexerSpec:
    language: str
    tool: str                        # key in provision.TOOLS
    argv: tuple[str, ...]            # arguments after the binary; "{out}" is the output file, "{name}" the repo folder name
    markers: tuple[str, ...]         # glob patterns in the repo root that say this language is present
    runs_project_code: bool
    ok_exit: tuple[int, ...] = (0,)  # exit codes that still leave a usable index (type errors are not failures)


INDEXERS: tuple[IndexerSpec, ...] = (
    IndexerSpec("typescript", "scip-typescript", ("index", "--output", "{out}"), ("tsconfig.json", "package.json"), False),
    IndexerSpec("python", "scip-python", ("index", ".", "--project-name", "{name}", "--output", "{out}"),
                ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"), False),
    IndexerSpec("go", "scip-go", ("--output", "{out}"), ("go.mod",), False),
    IndexerSpec("ruby", "scip-ruby", ("--index-file", "{out}", "."), ("Gemfile", "*.gemspec"), False, (0, 100)),
    IndexerSpec("cpp", "scip-clang", ("--compdb-path=compile_commands.json", "--index-output-path={out}"),
                ("compile_commands.json",), False),
    IndexerSpec("java", "scip-java", ("index", "--output", "{out}"), ("pom.xml", "build.gradle", "build.gradle.kts"), True),
    IndexerSpec("rust", "rust-analyzer", ("scip", ".", "--output", "{out}"), ("Cargo.toml",), True),
    IndexerSpec("csharp", "scip-dotnet", ("index", "--output", "{out}"), ("*.sln", "*.slnx", "*.csproj"), True),
)


def _present(repo: Path, spec: IndexerSpec) -> bool:
    return any(next(repo.glob(m), None) is not None for m in spec.markers)


def _modern_bash_dir() -> str | None:
    """Directory of a bash new enough for scip-java's compiler wrapper (4.4+), or None. macOS ships bash 3.2, whose
    handling of empty arrays under `set -u` breaks that wrapper, so on macOS Java needs a newer bash installed."""
    if sys.platform != "darwin":
        return ""
    for candidate in ("/opt/homebrew/bin/bash", "/usr/local/bin/bash"):
        if Path(candidate).is_file():
            return str(Path(candidate).parent)
    return None


def _argv(spec: IndexerSpec, binary: str, repo: Path, out: Path) -> list[str]:
    args = [a.replace("{out}", str(out)).replace("{name}", repo.name or "project") for a in spec.argv]
    if spec.language == "typescript" and not (repo / "tsconfig.json").exists():
        args.append("--infer-tsconfig")  # a JavaScript project or one without a root tsconfig
    return command_argv(binary, *args, cwd=repo)


def run_indexers(repo: Path, out_dir: Path, mode: str = "all", timeout: int = DEFAULT_TIMEOUT, runner=subprocess.run,
                 resolve=provision.ensure, runtime=provision.ensure_runtime, say=print) -> tuple[list[Path], list[str]]:
    """Run the tools `mode` allows; (index files written, notes for everything skipped or failed). Never raises.

    Output goes to `out_dir`, never into the repository. A language whose runtime or tool cannot be
    fetched, or whose run fails is reported in one line and keeps Aletheore's own call analysis."""
    repo = Path(repo)
    paths: list[Path] = []
    notes: list[str] = []
    if mode == "off":
        return paths, notes
    for spec in INDEXERS:
        if not _present(repo, spec):
            continue
        if spec.runs_project_code and mode != "all":
            notes.append(f"{spec.language} exact analysis not run: it runs your project's own build (exact_edges.mode is \"safe\")")
            continue
        needs = provision.TOOLS[spec.tool].runtime
        try:
            parts = [runtime(r) for r in provision.runtimes_for(needs)]
            runtime_env = provision.merged_env(*parts) if parts else None
            if spec.language == "java":
                bash_dir = _modern_bash_dir()
                if bash_dir is None:
                    notes.append("java exact analysis needs bash 4.4 or newer on macOS (brew install bash); using Aletheore's own call analysis")
                    continue
                if bash_dir:
                    runtime_env = provision.merged_env(*parts, {"PATH": bash_dir})
            binary = resolve(spec.tool, runtime=runtime_env)
        except provision.ProvisionError as exc:
            notes.append(f"{spec.language} exact analysis unavailable ({exc}); using Aletheore's own call analysis")
            continue
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{spec.language}.scip"
            argv = _argv(spec, binary, repo, out)
            say(f"Resolving {spec.language} calls exactly (up to {timeout}s)...")
            done = runner(argv, cwd=repo, env=runtime_env or None, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)  # nosec B603 - pinned tool argv
        except subprocess.TimeoutExpired:
            notes.append(f"{spec.language} exact analysis timed out after {timeout}s; using Aletheore's own call analysis")
            continue
        except (OSError, ValueError) as exc:
            notes.append(f"{spec.language} exact analysis could not run ({exc.__class__.__name__}); using Aletheore's own call analysis")
            continue
        if done.returncode not in spec.ok_exit:
            notes.append(f"{spec.language} exact analysis failed (exit {done.returncode}); using Aletheore's own call analysis")
        elif not out.is_file():
            notes.append(f"{spec.language} exact analysis produced no index; using Aletheore's own call analysis")
        else:
            paths.append(out)
    return paths, notes
