"""Were these tests failing before the change? Run one test command here and on the base commit, and compare.

    aletheore baseline -- pytest tests/ -q

A coding agent that sees a red test run often calls the failures pre-existing without looking, or builds a throwaway
worktree by hand to find out. This does the second thing in one step:

1. Run the command in the working tree. If nothing fails, stop there.
2. Check the base commit out in a temporary worktree and run the same command in the same subfolder.
3. Name each failing test: caused by the change, already failing, or in a test the base does not have.

What makes the second run honest, since a base run that quietly used the new code would call every failure old:

- Dependency folders git ignores (`node_modules`, `.venv`, `vendor`, ...) are linked into the worktree. Packages of a
  JavaScript workspace inside `node_modules` are links into the working tree, so those are pointed at the base instead,
  and installed packages that depend on them are copied, since Node looks for imports where a package really is.
- An editable Python install points at the working tree as well. The command's
  own Python is asked which of its import folders do, and the same folders of the base go on PYTHONPATH before them.
- Arguments and environment variables that name a path inside the working tree are rewritten to the base.
- When the base did not run a test (a missing dependency, a failed build, a file that does not import), the answer is
  "not known", never "caused by the change".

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
    re.compile(r"^(?:FAIL|ERROR): ([\w.]+ \([\w.<>]+\))"),  # unittest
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
# What the runner says before (Cargo, Jest) or after (Go) the names, which tells tests of one name apart.
_GO_TEST = re.compile(r"^\s*--- FAIL: ")
_GO_PACKAGE = re.compile(r"^(?:ok|FAIL)\s+(\S+)\s+(?:[\d.]+s|\(cached\))")
_CARGO_TEST = re.compile(r"^test \S+(?: - should panic)? \.\.\. ")
_CARGO_BINARY = re.compile(r"^\s*(?:Running .*\(.*?[/\\]([\w-]+?)(?:-[0-9a-f]{16})?(?:\.exe)?\)|Doc-tests (\S+))$")
_JEST_TEST = re.compile(r"^\s*● .+ › ")
_JEST_FILE = re.compile(r"^\s*(?:FAIL|PASS)\s+(?:\S+\s+)?(\S+\.[cm]?[jt]sx?)(?:\s+\([\d.]+ m?s\))?$")
_RSPEC = re.compile(r"^rspec (\S+?)(?::\d+|\[[\d:]+\]) # ")
_LOADER = re.compile(r"^([\w.]+) \(unittest\.loader\._FailedTest")  # unittest could not import this module
_CLASS_SETUP = re.compile(r"^setUp(?:Class|Module) \(([\w.]+)\)$")
# A line that shows at least one test ran, passing or not.
_RAN = re.compile(
    r"\b[1-9]\d* (?:passed|passing|failed|failing)\b|^Ran [1-9]\d* tests?\b|^(?:ok|FAIL)\s+\S+\s+(?:[\d.]+s|\(cached\))(?!.*\[no tests)"
    r"|^\s*--- (?:PASS|FAIL): |^[1-9]\d* examples?, |^OK \([1-9]\d* test|^Tests: [1-9]|Tests run: [1-9]|^(?:#|ℹ) (?:pass|fail) [1-9]"
    r"|Executed [1-9]\d* tests?|Test run with [1-9]|^Passed!|^Failed!|^\d+\.\.[1-9]\d*$|^BUILD SUCCESSFUL",
    re.M,
)


def failing_tests(output: str) -> list[str]:
    """The names of the failing tests a runner printed, in order, each once. Where the runner names a test without its
    package or file, that follows in brackets: two packages may each have a TestValue."""
    names: dict[str, None] = {}
    waiting: list[str] = []  # Go names its package below the tests
    binary = file = ""

    def package(suffix: str) -> None:
        # Go prints a parent as failed because of its child; the children say it more exactly.
        for name in waiting:
            if not any(other.startswith(name + "/") for other in waiting):
                names.setdefault(name + suffix)
        waiting.clear()

    for line in _ANSI.sub("", output).splitlines():
        if len(line) > 2000:
            continue
        if waiting and (found := _GO_PACKAGE.match(line)):
            package(f" ({found.group(1)})")
            continue
        if found := _CARGO_BINARY.match(line):
            binary = found.group(1) or found.group(2)
        elif found := _JEST_FILE.match(line):
            file = found.group(1)
        for pattern in _FAILED:
            match = pattern.match(line)
            if match:
                name = " ".join(match.group(1).split())
                if _GO_TEST.match(line):
                    waiting.append(name)
                    break
                if _CARGO_TEST.match(line) and binary:
                    name += f" ({binary})"
                elif _JEST_TEST.match(line) and file:
                    name += f" ({file})"
                elif found := _RSPEC.match(line):
                    name += f" ({found.group(1)})"
                names.setdefault(name)
                break
    package("")
    # Jest names each file with a failing test as failed too.
    return [n for n in names if not any(_holds(n, other) for other in names if other != n)]


def _container(name: str) -> str:
    """What could not be loaded (a file, module, package or class), when `name` is that and not a test."""
    if found := _LOADER.match(name) or _CLASS_SETUP.match(name):
        return found.group(1)
    return "" if re.search(r"\s|::", name) or not re.search(r"/|\.(?:py|[cm]?[jt]sx?)$", name) else name


def _holds(name: str, test: str) -> bool:
    """Whether `name` is a container that did not load and `test` is in it, so that `test` did not run."""
    box = _container(name)
    if not box:
        return False
    if test.startswith((box + "::", box + " > ")):
        return True
    found = re.search(r" \(([^()]+)\)$", test)
    where = found.group(1) if found else ""
    return where == box or ("/" not in box and f".{box}." in f".{where}.")


def tests_ran(output: str) -> bool:
    """Whether the output shows that at least one test ran. unittest counts a module it could not import as one."""
    text = _ANSI.sub("", output)
    broken = len(re.findall(r"^ERROR: [\w.]+ \(unittest\.loader\._FailedTest", text, re.M))
    if broken:
        text = re.sub(r"^Ran (\d+) tests?\b", lambda m: m.group() if int(m.group(1)) > broken else "", text, flags=re.M)
    return bool(_RAN.search(text))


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

    def passes(self, names: list[str]) -> set[str]:
        """Those of `names`, none of them named as failing, that this run can be said to have passed: it ran tests, and
        what holds them was loaded."""
        if self.exit_code is None or not tests_ran(self.output):
            return set()
        broken = [n for n in self.failing if _container(n)]
        return {name for name in names if not any(_holds(b, name) for b in broken)}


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


def _packages(modules: Path) -> list[tuple[str, Path]]:
    """(name, folder) of what is installed in one node_modules folder."""
    found = []
    for entry in modules.iterdir():
        if entry.name.startswith("@") and entry.is_dir() and not entry.is_symlink():
            found += [(f"{entry.name}/{inner.name}", inner) for inner in entry.iterdir()]
        elif not entry.name.startswith("."):
            found.append((entry.name, entry))
    return found


def _needs(package: Path) -> set[str]:
    """The packages that one, or one installed inside it, says it depends on."""
    try:
        data = json.loads((package / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    names: set[str] = set()
    for key in ("dependencies", "peerDependencies", "optionalDependencies"):
        if isinstance(data, dict) and isinstance(data.get(key), dict):
            names.update(data[key])
    if (package / "node_modules").is_dir():
        for _, inner in _packages(package / "node_modules"):
            if not inner.is_symlink():
                names |= _needs(inner)
    return names


def _own_package(entry: Path, top: Path) -> bool:
    """A link from node_modules to a package of this repository."""
    if not entry.is_symlink():
        return False
    real = entry.resolve()
    return real.is_relative_to(top) and "node_modules" not in real.relative_to(top).parts


def _bound_packages(folders: list[Path], top: Path) -> tuple[set[str], bool]:
    """(installed packages that depend, directly or not, on this repository's own packages; whether a store of pnpm or
    Bun links to those). A link to such a package would lead Node back into the working tree for its imports."""
    needs: dict[str, set[str]] = {}
    own: set[str] = set()
    store = False
    for folder in folders:
        for name, entry in _packages(folder):
            if _own_package(entry, top):
                own.add(name)
            elif not entry.is_symlink():
                needs.setdefault(name, set()).update(_needs(entry))
        for kind in (".pnpm", ".bun"):
            if (folder / kind).is_dir():
                store = store or any(
                    _own_package(entry, top)
                    for inner in (folder / kind).glob("*/node_modules") if inner.parent.name != "node_modules"
                    for _, entry in _packages(inner)
                )  # fmt: skip
    reached, grew = set(own), bool(own)
    while grew:
        more = {name for name, wanted in needs.items() if name not in reached and wanted & reached}
        reached |= more
        grew = bool(more)
    return reached, store


def _link_node_modules(source: Path, target: Path, top: Path, base: Path, bound: set[str], scope: str = "") -> None:
    """A folder of links, so that workspace packages (links from here into the working tree) lead to the base. Those in
    `bound` are copied: Node looks for a package's imports from its real place."""
    target.mkdir()
    for entry in source.iterdir():
        if entry.name.startswith("@") and entry.is_dir() and not entry.is_symlink():
            _link_node_modules(entry, target / entry.name, top, base, bound, entry.name + "/")
            continue
        if bound and not entry.is_symlink() and entry.is_dir() and (scope + entry.name in bound or entry.name == ".bin"):
            shutil.copytree(entry, target / entry.name, symlinks=True)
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
    # Absolute, since it is started from another folder; not resolved, which would leave the virtual environment.
    has_folder = "/" in command[0] or os.sep in command[0]
    program = str(cwd / command[0]) if has_folder else command[0]
    if re.match(r"(?:python|pypy)[\d.]*(?:\.exe)?$", name):
        return [program]
    if name.removesuffix(".exe") in _RUNNERS and command[1:2] == ["run"]:
        return [program, "run", "python"]
    found = program if has_folder else shutil.which(program)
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
    removed = run_git(repo, "worktree", "remove", "--force", str(base), timeout=60).returncode == 0
    shutil.rmtree(base.parent, ignore_errors=True)  # does not follow links
    if not removed:  # its registration only; `prune` would also drop those of other worktrees
        run_git(repo, "worktree", "remove", "--force", str(base), timeout=60)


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
    undetermined: list[str] = field(default_factory=list)  # fail here, and the base did not run them
    unknown: str = ""  # why there is no answer
    notes: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        """0: nothing the change broke. 1: it broke something. 3: no answer."""
        if self.unknown:
            return 3
        if self.caused or self.new_tests:
            return 1
        return 3 if self.undetermined else 0


def _leaf(name: str) -> str:
    """The part of a test's name that its source contains."""
    last = re.split(r"::| > | › |/|\\", name.split(" (")[0])[-1]
    return re.sub(r"\[.*\]$", "", last).strip()


def _in_base(repo: Path, commit: str, name: str) -> bool:
    box = _container(name)
    module = _LOADER.match(name)
    if module or re.search(r"\.(?:py|[cm]?[jt]sx?)$", box):  # a file that could not be loaded
        path = box.replace(".", "/") if module else re.sub(r"^(?:\.\.?/)+", "", box)
        wanted = (f"/{path}.py", f"/{path}/__init__.py") if module else (f"/{path}",)
        done = run_git(repo, "ls-tree", "-r", "-z", "--name-only", "--full-tree", commit, timeout=30)
        listed = done.stdout.decode("utf-8", "surrogateescape").split("\0")
        return done.returncode != 0 or any(f"/{file}".endswith(wanted) for file in listed)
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
        modules = [top / path for path in linked if path.rsplit("/", 1)[-1] == "node_modules"]
        bound, store = _bound_packages(modules, top) if modules else (set(), False)
        if store:
            result.notes.append(
                "an installed package imports this repository's own packages through a pnpm or Bun store, which leads to the "
                "working tree, so a failure that passes through it may be listed as already failing"
            )
        for path in linked:
            source, target = top / path, tree / path
            if target.exists() or not target.parent.is_dir():
                continue
            try:
                if source.name == "node_modules":
                    _link_node_modules(source, target, top, tree, bound)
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
        else:
            executable = str(cwd / executable)
        at_base = _rewrite(os.path.normpath(executable), top, tree, linked) if os.path.isabs(executable) else executable
        if (tree in Path(at_base).parents) and Path(at_base).exists():
            executable = at_base  # else a tool outside the repository, or one git ignores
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
        gone = [n for n in fresh if n not in set(again.failing)]
        passed = again.passes(gone)
        result.unsteady = [n for n in gone if n in passed]
        fresh = [n for n in fresh if n not in passed]
        if len(passed) < len(gone):
            result.notes.append("the second run here did not run every failing test, so those it left out are kept")
    passed = base_run.passes(fresh)
    for name in fresh:
        if not _in_base(top, commit, name):
            result.new_tests.append(name)
        else:
            (result.caused if name in passed else result.undetermined).append(name)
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
        "not_run_at_base": result.undetermined,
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
        ("Not known (fail here, and the base run did not get to them)", result.undetermined),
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
