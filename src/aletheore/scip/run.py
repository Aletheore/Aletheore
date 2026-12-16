"""Run the exact-edge tools Aletheore ships, so a scan resolves calls exactly without extra steps.

The tools (see provision.py) are pinned, checksum-verified and fetched once into the user's home folder. Two kinds:
some only read the project's files (TypeScript, Python, Go, Ruby, C/C++, and Java, which is compiled with a compiler
plugin and no build), others run the project's own build (Rust, C#), which is arbitrary code from whoever wrote the repo. Mode "all" (the default) runs both, "safe" only the
first kind, "off" none. Every run is announced, output goes outside the repository, and any failure falls back to
Aletheore's own call analysis.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404 - runs fixed indexer commands with an argument list
from dataclasses import dataclass
from pathlib import Path

from ..subprocess_utils import command_argv  # nosec B404 - the project's own launcher helper, not the subprocess module
from . import provision, sandbox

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
    IndexerSpec("python", "scip-python", ("index", ".", "--project-name={name}", "--project-version", "0", "--output", "{out}"),
                ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"), False),
    IndexerSpec("go", "scip-go", ("--output", "{out}"), ("go.mod",), False),
    IndexerSpec("ruby", "scip-ruby", ("--index-file", "{out}", "."), ("Gemfile", "*.gemspec"), False, (0, 100)),
    IndexerSpec("cpp", "scip-clang", ("--compdb-path=compile_commands.json", "--index-output-path={out}"),
                ("compile_commands.json",), False),
    IndexerSpec("java", "scip-javac", (), ("pom.xml", "build.gradle", "build.gradle.kts"), False),
    IndexerSpec("rust", "rust-analyzer", ("scip", ".", "--output", "{out}"), ("Cargo.toml",), True),
    IndexerSpec("csharp", "scip-dotnet", ("index", "--output", "{out}"), ("*.sln", "*.slnx", "*.csproj"), True),
)


def _present(repo: Path, spec: IndexerSpec) -> bool:
    return any(next(repo.glob(m), None) is not None for m in spec.markers)


_JAVAC_DEPENDENCIES = ("scip-shared", "scip-java-bindings", "protobuf-java")
_SKIP_DIRS = {".git", ".aletheore", "node_modules", "target", "build", "out", ".gradle", ".idea", "dist"}


def java_sources(repo: Path) -> list[Path]:
    """The .java files to compile: every module's src/main/java when the project has them, otherwise every .java file.
    Test sources are left out because they often redefine classes and add nothing to the call graph of the product."""
    found = []
    stack = [repo]
    while stack:
        here = stack.pop()
        try:
            entries = sorted(here.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink() and entry.name not in _SKIP_DIRS:
                stack.append(entry)
            elif (entry.suffix == ".java" and entry.name != "module-info.java" and entry.is_file() and not entry.is_symlink()
                  and not any(ord(c) < 32 for c in entry.name)):
                found.append(entry)
    main = [f for f in found if "/src/main/java/" in f.as_posix()]
    return sorted(main or found)


_COPY_SKIP = {".git", ".aletheore", "node_modules", "target", "obj", "bin", ".gradle", ".venv", "venv", "__pycache__", ".idea", ".vs"}
MAX_COPY_FILES = 100_000
MAX_COPY_BYTES = 1024 * 1024 * 1024


def stage_copy(repo: Path, dest_root: Path) -> Path:
    """A private copy of the project for a build to write into (obj/, bin/, target/): the build is sandboxed, and the
    sandbox lets it write nowhere in the real working tree. Build output and dependency folders are not copied.
    Raises OSError for a project too large to copy, so the caller falls back instead of copying a monorepo."""
    target = dest_root / repo.name
    if target.exists():
        shutil.rmtree(target)
    files = size = 0

    def ignore(directory, names):
        nonlocal files, size
        skipped = [n for n in names if n in _COPY_SKIP]
        for n in names:
            if n in skipped:
                continue
            files += 1
            try:
                size += os.lstat(os.path.join(directory, n)).st_size
            except OSError:
                pass
            if files > MAX_COPY_FILES or size > MAX_COPY_BYTES:
                raise OSError("the project is too large to copy for a sandboxed build")
        return skipped

    shutil.copytree(repo, target, symlinks=True, ignore=ignore, ignore_dangling_symlinks=True)
    return target


def _quote(path: Path) -> str:
    return '"' + str(path).replace("\\", "/").replace('"', '\\"') + '"'


def run_java(repo: Path, out: Path, plugin_jar: str, aggregator: str, env: dict | None, timeout: int, runner) -> str | None:
    """Index Java by compiling the sources with the semantic-index compiler plugin; no project build runs. Compile errors
    from missing dependencies are expected and fine: calls inside the project still resolve. Returns a note on failure."""
    sources = java_sources(repo)
    if not sources:
        return "no Java sources found"
    if " " in str(repo) or " " in str(out.parent):
        return "the path contains spaces, which the compiler plugin's options cannot carry"
    work = out.parent / "java-work"
    shards, classes = work / "shards", work / "classes"
    shards.mkdir(parents=True, exist_ok=True)
    classes.mkdir(parents=True, exist_ok=True)
    argfile = work / "sources.txt"
    argfile.write_text("\n".join(_quote(f) for f in sources), encoding="utf-8")
    home = (env or {}).get("JAVA_HOME")
    exe = "javac.exe" if os.name == "nt" else "javac"
    javac_bin = str(Path(home) / "bin" / exe) if home and (Path(home) / "bin" / exe).is_file() else "javac"
    javac = command_argv(javac_bin, "-proc:none", "-nowarn", "-Xmaxerrs", "100000", "-cp", plugin_jar,
                         f"-Xplugin:scip -sourceroot:{repo} -targetroot:{shards}", "-d", str(classes), f"@{argfile}", cwd=repo)
    runner(javac, cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)  # nosec B603 - fixed argv
    if not any(shards.rglob("*")):
        return "the compiler produced no index"
    agg = command_argv(aggregator, "aggregate", "--output", str(out), str(shards), cwd=repo)
    runner(agg, cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)  # nosec B603 - fixed argv
    return None if out.is_file() else "could not combine the index"


def _argv(spec: IndexerSpec, binary: str, repo: Path, out: Path) -> list[str]:
    name = re.sub(r"[^A-Za-z0-9._]", "_", repo.name).lstrip("-_.") or "project"
    args = [a.replace("{out}", str(out)).replace("{name}", name) for a in spec.argv]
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
            notes.append(f"{spec.language} exact analysis not run: it runs your project's own build, which was not allowed (pass --exact-edges to allow it for one scan)")
            continue
        needs = provision.TOOLS[spec.tool].runtime
        try:
            parts = [runtime(r) for r in provision.runtimes_for(needs)]
            runtime_env = provision.child_env(*parts)
            binary = resolve(spec.tool, runtime=runtime_env)  # downloads happen here, outside the sandbox, from pinned URLs
        except provision.ProvisionError as exc:
            notes.append(f"{spec.language} exact analysis unavailable ({exc}); using Aletheore's own call analysis")
            continue
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{spec.language}.scip"
            boxed = sandbox.available()
            exec_runner = runner
            if boxed:
                scratch = out_dir / f"sandbox-{spec.language}"
                scratch.mkdir(parents=True, exist_ok=True)
                runtime_env = sandbox.sandbox_env(runtime_env, scratch)
                exec_runner = sandbox.make_runner(runner, [out_dir], [provision.cache_root()])
            work = repo
            if boxed and (spec.runs_project_code or boxed == "appcontainer"):  # Windows cannot grant the container the repo itself
                work = stage_copy(repo, out_dir / f"copy-{spec.language}")
            say(f"Resolving {spec.language} calls exactly (up to {timeout}s{', in a sandbox: no network, no writes outside the output folder' if boxed else ''})...")
            if spec.language == "java":
                classpath = os.pathsep.join([binary, *(resolve(n, runtime=runtime_env) for n in _JAVAC_DEPENDENCIES)])
                note = run_java(work, out, classpath, resolve("scip-java", runtime=runtime_env), runtime_env, timeout, exec_runner)
                if note:
                    notes.append(f"java exact analysis produced no index ({note}); using Aletheore's own call analysis")
                else:
                    paths.append(out)
                continue
            argv = _argv(spec, binary, work, out)
            done = exec_runner(argv, cwd=work, env=runtime_env or provision.child_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)  # nosec B603 - pinned tool argv
        except subprocess.TimeoutExpired:
            notes.append(f"{spec.language} exact analysis timed out after {timeout}s; using Aletheore's own call analysis")
            continue
        except provision.ProvisionError as exc:
            notes.append(f"{spec.language} exact analysis unavailable ({exc}); using Aletheore's own call analysis")
            continue
        except (OSError, ValueError, RuntimeError) as exc:  # RuntimeError: the sandbox could not be set up, so nothing runs unsandboxed
            notes.append(f"{spec.language} exact analysis could not run ({exc.__class__.__name__}); using Aletheore's own call analysis")
            continue
        if done.returncode not in spec.ok_exit:
            notes.append(f"{spec.language} exact analysis failed (exit {done.returncode}); using Aletheore's own call analysis")
        elif not out.is_file():
            notes.append(f"{spec.language} exact analysis produced no index; using Aletheore's own call analysis")
        else:
            paths.append(out)
    return paths, notes
