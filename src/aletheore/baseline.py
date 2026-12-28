"""Were these tests failing before the change? Run one test command here and on the base commit, and compare.

    aletheore baseline -- pytest tests/ -q

A coding agent that sees a red test run often calls the failures pre-existing without looking, or builds a throwaway
worktree by hand to find out. This does the second thing in one step:

1. Run the command in the working tree. If nothing fails, stop there.
2. Check the base commit out in a temporary worktree and run the same command in the same subfolder.
3. Name each failing test: caused by the change, already failing, or in a test the base does not have.

What makes the second run honest, since a base run that quietly used the new code would call every failure old:

- Dependency folders git ignores (`node_modules`, `.venv`, `vendor`, ...) are linked into the worktree. Packages of a
  JavaScript workspace inside `node_modules` are links into the working tree, so those are pointed at the base instead.
- An editable Python install points at the working tree as well. The command's
  own Python is asked which of its import folders do, and the same folders of the base go on PYTHONPATH before them.
- Arguments and environment variables that name a path inside the working tree are rewritten to the base.
- When the base run shows no test result at all (a missing dependency, a failed build), the answer is "not known",
  never "caused by the change".

The working tree, the index and the current branch are not touched. Git hooks do not run. Both outputs are kept in
full under the git dir, because a filtered test run is the usual reason for running it twice. It runs the command it
is given and nothing else, so it is a command only, not an MCP tool.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404 - runs the test command the user typed, and git, never through a shell
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from aletheore.shield.gitutil import run_git

LOG_DIRNAME = "aletheore-baseline"
KEEP_LOGS = 10
DEFAULT_TIMEOUT_S = 1800.0
_LINKED_DIRS = frozenset({"node_modules", ".venv", "venv", "env", "vendor", "bower_components", "Pods", ".bundle", "deps"})
_MAX_PARSE = 20 * 1024 * 1024


class BaselineError(ValueError):
    pass


# --------------------------------------------------------------------------------------------------
# Reading test output
# --------------------------------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_FAILED = (
    re.compile(r"^(?:FAILED|ERROR) (\S+\.py(?:::.+?)?)(?= - |$)"),  # pytest summary; a name can hold spaces
    re.compile(r"^(?:FAIL|ERROR): (\w+ \([\w.<>]+\))"),  # unittest
    re.compile(r"^\s*--- FAIL: (\S+)"),  # go test
    re.compile(r"^FAIL\s+(\S+) \[(?:build|setup) failed\]"),  # go test, a package that does not build
    re.compile(r"^test (\S+)(?: - should panic)? \.\.\. FAILED"),  # cargo test
    re.compile(r"^\s*FAIL\s+\[[^\]]*\]\s+(?:\([^)]*\)\s+)?(\S+ \S+)"),  # cargo nextest
    re.compile(r"^\s*● (.+ › .+)$"),  # jest: "● suite › name"
    re.compile(r"^\s*FAIL\s+(?:\|?[\w-]+\|?\s+)?(\S+\.\w+ > .+?)(?:\s+\d+ms)?$"),  # vitest: "FAIL  file > suite > name"
    re.compile(r"^\s*FAIL\s+(\S+\.(?:test|spec)\.\w+)"),  # jest and vitest, a file that does not load
    re.compile(r"^\s*not ok \d+ - (?!.*# (?:TODO|SKIP))(.+)$"),  # TAP
    re.compile(r"^✖ (.+?) \([\d.]+m?s\)$"),  # node --test
    re.compile(r"^rspec \S+ # (.+)$"),  # rspec; the line number moves, the description does not
    re.compile(r"^\d+\) ([\w\\]+::\w+.*)$"),  # phpunit
    re.compile(r"^\s*(\S+ > .+?) FAILED$"),  # gradle
    re.compile(r"^\s*(?:Failed|\[xUnit\.net [\d:.]+\])\s+(\S.*?)\s+\[(?:\d.*|FAIL)\]$"),  # dotnet test
    re.compile(r"^\[ERROR\]\s+(\w[\w.$]*\.\w+)(?::\d+|\()"),  # maven surefire
    re.compile(r"^Test Case '-?\[?([^']+?)\]?' failed"),  # swift test (XCTest)
    re.compile(r"^✘ Test (.+?) failed after"),  # swift test (Swift Testing)
)  # fmt: skip
# Any line that shows tests ran at all, passing or not.
_RAN = re.compile(
    r"\b\d+ (?:passed|passing|failed|failing)\b|^Ran \d+ tests?\b|^(?:ok|FAIL)\s+\S+\s+(?:[\d.]+s|\(cached\))|^test result: |^--- (?:PASS|FAIL): "
    r"|^\d+ examples?, |^OK \(\d+ test|^Tests: \d+|Tests run: \d+|^# pass \d+|^ℹ pass \d+|Executed \d+ tests?|Test run with \d+|^Passed!|^Failed!"
    r"|^\d+\.\.\d+$|^BUILD SUCCESSFUL",
    re.M,
)


def failing_tests(output: str) -> list[str]:
    """The names of the failing tests a runner printed, in order, each once."""
    names: dict[str, None] = {}
    for line in _ANSI.sub("", output).splitlines():
        if len(line) > 2000:
            continue
        for pattern in _FAILED:
            match = pattern.match(line)
            if match:
                names.setdefault(" ".join(match.group(1).split()))
                break
    # Go and Gradle print a parent as failed because of its child; the children say it more exactly.
    return [n for n in names if not any(other.startswith(n + "/") for other in names)]


def tests_ran(output: str) -> bool:
    return bool(_RAN.search(_ANSI.sub("", output)))


# --------------------------------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    exit_code: int | None  # None: stopped at the time limit
    output: str
    log: Path
    seconds: float

    @property
    def failing(self) -> list[str]:
        return failing_tests(self.output)

    @property
    def usable(self) -> bool:
        """Whether this run says anything about single tests."""
        return self.exit_code is not None and (tests_ran(self.output) or bool(self.failing))


def _stop(process: subprocess.Popen) -> None:
    """End the command and what it started; a test runner's workers would otherwise keep running."""
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            subprocess.run(  # noqa: S603  # nosec B603 B607
                ["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False  # noqa: S607
            )
            process.kill()
    except OSError:
        pass  # it ended on its own  # nosec B110


def _execute(command: list[str], cwd: Path, env: dict[str, str], log: Path, timeout: float) -> Run:
    started = time.monotonic()
    with log.open("wb") as handle:
        try:
            process = subprocess.Popen(  # noqa: S603  # nosec B603 - the user's own command, no shell
                command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            )  # fmt: skip
        except OSError as error:
            raise BaselineError(f"could not start {command[0]!r}: {error.strerror or error}") from error
        try:
            code: int | None = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
            _stop(process)
            process.wait()
        except BaseException:
            _stop(process)
            raise
    with log.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - _MAX_PARSE))
        output = handle.read().decode("utf-8", "replace")
    return Run(code, output, log, time.monotonic() - started)


# --------------------------------------------------------------------------------------------------
# The base worktree
# --------------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str, what: str) -> str:
    done = run_git(repo, *args, timeout=120)
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise BaselineError(f"{what}: {detail[-1] if detail else 'git did not answer'}")
    return done.stdout.decode("utf-8", "surrogateescape").strip()


def choose_base(repo: Path, wanted: str | None) -> tuple[str, str]:
    """(commit, how it was chosen). Without a wish: where the branch left the default branch, else HEAD."""
    if wanted:
        commit = _git(repo, "rev-parse", "--verify", "-q", f"{wanted}^{{commit}}", what=f"no commit named {wanted!r}")
        return commit, wanted
    head = _git(repo, "rev-parse", "--verify", "-q", "HEAD^{commit}", what="this repository has no commit to compare with")
    for name in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main",
                 "refs/heads/master"):  # fmt: skip
        if run_git(repo, "rev-parse", "--verify", "-q", name).returncode != 0:
            continue
        found = run_git(repo, "merge-base", "HEAD", name)
        fork = found.stdout.decode("ascii", "replace").strip()
        if found.returncode == 0 and fork and fork != head:
            short = name.removeprefix("refs/remotes/").removeprefix("refs/heads/")
            if short == "origin/HEAD":
                target = run_git(repo, "symbolic-ref", "-q", "--short", name).stdout.decode("utf-8", "replace").strip()
                short = target or short
            return fork, f"where this branch left {short}"
        break
    return head, "HEAD, the last commit"


def _ignored_dirs(repo: Path) -> list[str]:
    """Dependency folders git ignores, outermost only, relative to the top."""
    done = run_git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", timeout=60)
    found = []
    for raw in done.stdout.split(b"\0"):
        path = raw.decode("utf-8", "surrogateescape").rstrip("/")
        if path and path.rsplit("/", 1)[-1] in _LINKED_DIRS:
            found.append(path)
    return found


def _link(source: Path, target: Path) -> None:
    target.symlink_to(source, target_is_directory=source.is_dir())


def _link_node_modules(source: Path, target: Path, top: Path, base: Path) -> None:
    """A folder of links, so that workspace packages (links from here into the working tree) lead to the base."""
    target.mkdir()
    for entry in source.iterdir():
        if entry.name.startswith("@") and entry.is_dir() and not entry.is_symlink():
            _link_node_modules(entry, target / entry.name, top, base)
            continue
        place = entry
        if entry.is_symlink():
            real = entry.resolve()
            if real.is_relative_to(top) and "node_modules" not in real.relative_to(top).parts:
                place = base / real.relative_to(top)
                if not place.exists():
                    continue  # the base has no such package
        _link(place, target / entry.name)


_PROBE = """
import json, sys
found = [p for p in sys.path if p]
for name, module in list(sys.modules.items()):
    if name.startswith("__editable__"):
        found += [str(p).replace(chr(92), "/").rpartition("/")[0] for p in getattr(module, "MAPPING", {}).values()]
print("aletheore-probe" + json.dumps(found))
"""
_RUNNERS = frozenset({"uv", "poetry", "pipenv", "pdm", "hatch", "rye"})


def _interpreter(command: list[str], cwd: Path) -> list[str] | None:
    """The command that starts the Python the test command uses, or None when that cannot be told."""
    name = Path(command[0]).name.lower()
    if re.match(r"(?:python|pypy)[\d.]*(?:\.exe)?$", name):
        return [command[0]]
    if name.removesuffix(".exe") in _RUNNERS and command[1:2] == ["run"]:
        return [command[0], "run", "python"]
    found = str(cwd / command[0]) if "/" in command[0] or os.sep in command[0] else shutil.which(command[0])
    if found:
        try:
            with open(found, "rb") as handle:
                first = handle.readline(500).decode("utf-8", "replace")
        except OSError:
            first = ""
        if first.startswith("#!") and "python" in first:
            words = first[2:].split()
            return words[1:2] if Path(words[0]).name == "env" else words[:1]
        for sibling in ("python", "python.exe"):  # Scripts\\pytest.exe on Windows
            if (Path(found).parent / sibling).is_file():
                return [str(Path(found).parent / sibling)]
    fallback = shutil.which("python") or shutil.which("python3")
    return [fallback] if fallback else None


def _exposed_folders(command: list[str], cwd: Path, env: dict[str, str], top: Path, linked: list[str]) -> list[str]:
    """Folders of the working tree that the command's Python imports from wherever it runs (an editable install, a .pth
    file), relative to the top. Asked from a neutral folder, so the current one does not count. Exactly these are
    pointed at the base: adding more would let the base import what the working tree cannot."""
    python = _interpreter(command, cwd)
    if python is None:
        return []
    try:
        in_project = python[1:2] == ["run"]  # uv and the like find the environment from the project's folder
        with tempfile.TemporaryDirectory(prefix="aletheore-probe-") as neutral:
            done = subprocess.run(  # noqa: S603  # nosec B603 - the interpreter of the user's own command
                [*python, "-c", _PROBE], cwd=cwd if in_project else neutral, env=env, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=60, check=False,
            )  # fmt: skip
        answer = done.stdout.decode("utf-8", "replace").rpartition("aletheore-probe")[2]
        paths = json.loads(answer)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    found: dict[str, None] = {}
    for path in paths:
        try:
            inside = Path(path).resolve().relative_to(top).as_posix()
        except (ValueError, OSError):
            continue
        if not any(inside == d or inside.startswith(d + "/") for d in linked):
            found.setdefault(inside)
    return list(found)


def _rewrite(value: str, top: Path, base: Path, linked: list[str]) -> str:
    """`value` with the working tree's path replaced by the base's; dependency folders stay where they are."""
    for root in dict.fromkeys([str(top), str(top.resolve())]):
        keep = "".join(rf"(?!{re.escape(os.sep + path.replace('/', os.sep))}(?:{re.escape(os.sep)}|$|{re.escape(os.pathsep)}))" for path in linked)
        value = re.sub(rf"(?<![\w.\-/\\]){re.escape(root)}{keep}(?=$|[/\\:;=,\s\"'])", lambda _: str(base), value)
    return value


def _remove_tree(repo: Path, base: Path, links: list[Path]) -> None:
    """Links first and by hand, so that no removal can ever follow one into the working tree's dependencies."""
    for link in links:
        try:
            link.unlink()
        except OSError:
            continue
    run_git(repo, "worktree", "remove", "--force", str(base), timeout=60)
    shutil.rmtree(base.parent, ignore_errors=True)  # does not follow links
    run_git(repo, "worktree", "prune", timeout=60)


# --------------------------------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------------------------------


@dataclass
class Result:
    command: list[str]
    here: Run
    base_commit: str = ""
    base_label: str = ""
    base: Run | None = None
    caused: list[str] = field(default_factory=list)  # fail here, pass at the base
    already: list[str] = field(default_factory=list)  # fail in both
    new_tests: list[str] = field(default_factory=list)  # fail here, and the base has no such test
    fixed: list[str] = field(default_factory=list)  # failed at the base only
    unsteady: list[str] = field(default_factory=list)  # failed here once, passed when run again
    unknown: str = ""  # why there is no answer
    notes: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        """0: nothing the change broke. 1: it broke something. 3: no answer."""
        if self.unknown:
            return 3
        return 1 if self.caused or self.new_tests else 0


def _leaf(name: str) -> str:
    """The part of a test's name that its source contains."""
    last = re.split(r"::| > | › |/|\\", name.split(" (")[0])[-1]
    return re.sub(r"\[.*\]$", "", last).strip()


def _in_base(repo: Path, commit: str, name: str) -> bool:
    file = name.split("::", 1)[0]
    if file.endswith(".py") and "::" not in name:  # pytest could not collect the file
        return bool(run_git(repo, "ls-files", "--with-tree", commit, "--", f":(glob)**/{file.rsplit('/', 1)[-1]}").stdout)
    leaf = _leaf(name)
    if not leaf:
        return True
    # Found, or git did not answer: only a clear "nowhere" makes it a new test.
    return run_git(repo, "grep", "-q", "-F", "-e", leaf, commit, "--", timeout=30).returncode != 1


def _logs(git_dir: Path) -> Path:
    root = git_dir / LOG_DIRNAME
    root.mkdir(exist_ok=True)
    old = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    for folder in old[: max(0, len(old) - KEEP_LOGS + 1)]:
        shutil.rmtree(folder, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%dT%H%M%S-"), dir=root))


def run_baseline(
    command: list[str], *, cwd: Path, base: str | None = None, confirm: bool = False, timeout: float = DEFAULT_TIMEOUT_S,
    progress=lambda text: None,
) -> Result:  # fmt: skip
    """Run `command` in `cwd` and, when it fails, on the base commit; raises BaselineError when it cannot be tried."""
    if not command:
        raise BaselineError("give the test command after --, for example: aletheore baseline -- pytest -q")
    cwd = Path(cwd).resolve()
    top = Path(_git(cwd, "rev-parse", "--show-toplevel", what="not a git repository")).resolve()
    git_dir = Path(_git(cwd, "rev-parse", "--absolute-git-dir", what="not a git repository"))
    commit, label = choose_base(top, base)  # before the first run, so a wrong --base costs nothing
    logs = _logs(git_dir)
    env = dict(os.environ)
    progress("running the command here")
    here = _execute(command, cwd, env, logs / "here.log", timeout)
    result = Result(command, here, commit, label)
    if here.exit_code == 0:
        if here.failing:
            result.notes.append("the command exited 0 although its output names failing tests")
        else:
            return result
    if here.exit_code is None:
        result.unknown = f"the command did not finish within {timeout:g} s here"
        return result

    parent = Path(tempfile.mkdtemp(prefix="aletheore-baseline-")).resolve()
    tree = parent / top.name
    links: list[Path] = []
    try:
        progress(f"running it at {commit[:10]} ({label})")
        _git(top, "-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", "--force", str(tree), commit,
             what="the base commit could not be checked out")  # fmt: skip
        linked = _ignored_dirs(top)
        for path in linked:
            source, target = top / path, tree / path
            if target.exists() or not target.parent.is_dir():
                continue
            try:
                if source.name == "node_modules":
                    _link_node_modules(source, target, top, tree)
                else:
                    _link(source, target)
                    links.append(target)
            except OSError as error:
                result.notes.append(f"{path} could not be linked into the base ({error.strerror or error})")
        if (tree / ".gitmodules").is_file():
            result.notes.append("submodules are not checked out at the base")
        folder = tree / cwd.relative_to(top)
        if not folder.is_dir():
            result.unknown = f"the base has no folder {cwd.relative_to(top).as_posix()}"
            return result
        base_env = {k: _rewrite(v, top, tree, linked) if k not in ("PATH", "OLDPWD") else v for k, v in env.items()}
        base_env["PWD"] = str(folder)
        if run_git(top, "ls-files", "--", "*.py").stdout:
            exposed = [str(tree / inside) for inside in _exposed_folders(command, cwd, env, top, linked)]
            if exposed:
                already = [p for p in base_env.get("PYTHONPATH", "").split(os.pathsep) if p]
                base_env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys([*already, *exposed]))
        executable = command[0]
        if os.sep not in executable and "/" not in executable:
            executable = shutil.which(executable) or executable
        elif not (folder / executable).exists():
            executable = str((cwd / executable).absolute())  # an ignored tool of the working tree
        base_command = [executable, *(_rewrite(a, top, tree, linked) for a in command[1:])]
        base_run = _execute(base_command, folder, base_env, logs / "base.log", timeout)
    finally:
        _remove_tree(top, tree, links)
    result.base = base_run

    failing = here.failing
    if base_run.exit_code is None:
        result.unknown = f"the command did not finish within {timeout:g} s at the base"
    elif not failing:
        if not here.usable and base_run.exit_code != 0:
            result.unknown = f"the command fails in both places (exit {here.exit_code} here, {base_run.exit_code} at the base) and names no test"
        elif base_run.exit_code == 0:
            result.caused = [f"the command itself (exit {here.exit_code} here, 0 at the base; no failing test was named)"]
        else:
            result.unknown = "the output names no failing test, so the two runs cannot be compared test by test"
    elif not base_run.usable and base_run.exit_code != 0:
        result.unknown = f"the base run (exit {base_run.exit_code}) shows no test result, so it says nothing about these failures"
    if result.unknown or not failing:
        return result

    before = set(base_run.failing)
    result.already = [n for n in failing if n in before]
    result.fixed = [n for n in base_run.failing if n not in set(failing)]
    fresh = [n for n in failing if n not in before]
    if fresh and base_run.exit_code != 0 and not before:
        result.notes.append("the base run failed too, but named no test")
    if fresh and confirm:
        progress("running it here once more")
        again = _execute(command, cwd, env, logs / "again.log", timeout)
        if again.usable:
            still = set(again.failing)
            result.unsteady = [n for n in fresh if n not in still]
            fresh = [n for n in fresh if n in still]
        else:
            result.notes.append("the second run here showed no test result")
    for name in fresh:
        (result.caused if _in_base(top, commit, name) else result.new_tests).append(name)
    return result


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------


def to_json(result: Result) -> dict:
    def run(value: Run | None) -> dict | None:
        if value is None:
            return None
        return {"exit_code": value.exit_code, "seconds": round(value.seconds, 1), "log": str(value.log)}

    return {
        "command": result.command, "base": {"commit": result.base_commit, "chosen": result.base_label},
        "caused_by_change": result.caused, "failing_new_tests": result.new_tests, "already_failing": result.already,
        "failing_only_at_base": result.fixed, "unsteady": result.unsteady, "unknown": result.unknown or None,
        "failing_here": result.here.failing, "notes": result.notes,
        "runs": {"here": run(result.here), "base": run(result.base)}, "exit_code": result.exit_code,
    }  # fmt: skip


def render(result: Result, limit: int = 30) -> str:
    here = result.here
    lines = []
    if result.base is None and not result.unknown:
        ran = "" if tests_ran(here.output) else " Its output shows no test result, so check that it ran any."
        lines.append(f"The command passes here (exit 0), so the base was not run.{ran}")
    elif result.unknown:
        lines.append(f"Not known: {result.unknown}.")
        if here.failing:
            lines.append(f"Failing here: {len(here.failing)}.")
            lines += [f"  {n}" for n in here.failing[:limit]]
    for title, names in (
        ("Caused by the change (pass at the base, fail here)", result.caused),
        ("Failing tests the base does not have", result.new_tests),
        ("Failed once, passed when run again", result.unsteady),
        ("Already failing at the base", result.already),
        ("Failing at the base, not here", result.fixed),
    ):
        if names:
            lines.append(f"{title}: {len(names)}")
            lines += [f"  {n}" for n in names[:limit]]
            if len(names) > limit:
                lines.append(f"  and {len(names) - limit} more")
    if result.base is not None:
        lines.append(f"Base: {result.base_commit[:10]}, {result.base_label}.")
    lines += [f"Note: {note}." for note in result.notes]
    lines.append(f"Full output: {here.log}")
    if result.base is not None:
        lines.append(f"             {result.base.log}")
    return "\n".join(lines)


def stderr_progress(text: str) -> None:
    sys.stderr.write(f"baseline: {text}\n")
    sys.stderr.flush()
