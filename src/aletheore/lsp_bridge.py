"""Portable LSP bridge: "who calls this symbol?" answered by a language server, verified.

Stdlib only. Talks to language servers over stdio (no network ports are opened or needed).
Works on macOS, Linux and Windows. Nothing here writes into the scanned repo or into air.json.

Public API:
    answer = references(root, file, line, symbol, include_tests=False)   # dict, JSON-serialisable
    print(render(answer))
CLI:
    python lspbridge.py refs <file> <line> <symbol> [--root DIR] [--tests] [--json]
    python lspbridge.py doctor [--root DIR]        # which servers are installed for this repo

How a result is made (this is what fixed the Swift/JavaScript failures seen in the experiment):
  1. `textDocument/references` from the declaration  -> "primary".
  2. Every whole-word text hit is sent to `textDocument/definition`. A hit that resolves to this
     declaration (or, for module exports, a same-name line in the defining file, or the header/impl
     twin in C/C++) is "verified". A hit that resolves to a different same-name declaration is
     listed separately, so a protocol requirement vs. witness is never silently reported as "none".
  3. An empty answer is reported as "no result", never as "no references".

Environment (all optional):
  ALETHEORE_LSP_<LANG>        full command override, e.g. ALETHEORE_LSP_PYTHON="pyright-langserver --stdio"
  ALETHEORE_LSP_PATH          extra directories searched for server binaries (os.pathsep separated)
  ALETHEORE_LSP_WARM          seconds to wait for a server to finish loading (default per language)
  ALETHEORE_KOTLIN_JAVA_HOME  JDK 17/21 for kotlin-language-server (it crashes on newer JDKs)
  ALETHEORE_LSP_CACHE         cache dir for jdtls workspaces (default: system temp)
"""
from __future__ import annotations

import atexit
import collections
import hashlib
import json
import os
import queue
import re
import shlex
import shutil
import subprocess  # nosec B404 - launching the user's own language server is the purpose of this module
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

# --------------------------------------------------------------------------- registry

# key -> extensions, languageId(s), candidate commands (first installed wins), install hint, warm-up seconds
SERVERS: dict[str, dict] = {
    "python": dict(exts=(".py", ".pyi"), lid="python", warm=30, open_all=True,
                   cmds=[["pyright-langserver", "--stdio"], ["basedpyright-langserver", "--stdio"]],
                   hint="npm i -g pyright"),
    "typescript": dict(exts=(".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"), lid="typescript", warm=45, open_all=True,
                       cmds=[["typescript-language-server", "--stdio"]],
                       hint="npm i -g typescript-language-server typescript@5   (TypeScript 7 has no tsserver.js)"),
    "go": dict(exts=(".go",), lid="go", warm=45, open_all=True,
               cmds=[["gopls", "serve"], ["gopls"]], hint="go install golang.org/x/tools/gopls@latest"),
    "swift": dict(exts=(".swift",), lid="swift", warm=90, open_all=False,
                  cmds=[["sourcekit-lsp"]], hint="ships with the Swift toolchain; run `swift build` first for cross-module answers"),
    "rust": dict(exts=(".rs",), lid="rust", warm=90, open_all=False,
                 cmds=[["rust-analyzer"]], hint="rustup component add rust-analyzer"),
    "c": dict(exts=(".c", ".h"), lid="c", warm=30, open_all=False,
              cmds=[["clangd", "--background-index"]], hint="install clangd (LLVM)"),
    "cpp": dict(exts=(".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".c++", ".h", ".inl", ".ipp", ".tpp"), lid="cpp", warm=30, open_all=False,
                cmds=[["clangd", "--background-index"]], hint="install clangd (LLVM)"),
    "java": dict(exts=(".java",), lid="java", warm=180, open_all=False,
                 cmds=[["jdtls"]], hint="install Eclipse jdtls (brew install jdtls)"),
    "kotlin": dict(exts=(".kt", ".kts"), lid="kotlin", warm=420, open_all=False,
                   cmds=[["kotlin-language-server"]], hint="install fwcd/kotlin-language-server; needs JDK 17 or 21"),
    "csharp": dict(exts=(".cs",), lid="csharp", warm=240, open_all=False,
                   cmds=[["csharp-ls"], ["OmniSharp", "-lsp"]], hint="dotnet tool install -g csharp-ls --version 0.28.0 (0.20 breaks on the .NET 10 SDK; the 0.29.0 package was missing DotnetToolSettings.xml when tested)"),
    "php": dict(exts=(".php",), lid="php", warm=60, open_all=False,
                cmds=[["intelephense", "--stdio"], ["phpactor", "language-server"]], hint="npm i -g intelephense"),
    "ruby": dict(exts=(".rb",), lid="ruby", warm=60, open_all=False,
                 cmds=[["solargraph", "stdio"], ["ruby-lsp"]], hint="gem install solargraph"),
}
LID_BY_EXT = {".js": "javascript", ".jsx": "javascriptreact", ".mjs": "javascript", ".cjs": "javascript",
              ".tsx": "typescriptreact", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
              ".h": "c", ".kts": "kotlin"}
SKIP_DIRS = {".git", "node_modules", ".build", "build", "dist", "target", "__pycache__", ".venv", "venv",
             ".aletheore", ".gradle", "Pods", "DerivedData", ".idea", ".tox", ".mypy_cache", "obj"}
TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "specs", "example", "examples", "docs", "doc", "bench",
                  "benchmark", "benchmarks", "fixtures", "testdata", "e2e"}
TEST_FILE_RE = re.compile(r"(^test_.*\.py$|_test\.(go|py|rs|c|cc|cpp)$|\.(test|spec)\.[jt]sx?$|Tests?\.(swift|java|kt|cs)$|Test\.php$|_spec\.rb$)")
DECL_RE = r"\b(?:func|def|function|fn|fun|void|class|struct|enum|protocol|interface|trait|sub|module|namespace)\s+(?:\([^)]*\)\s*)?%s\b"
# Measured against compiler truth / text agreement (see RESULTS.md). "low" = the server cannot type dynamic receivers,
# so its list is a verified SUBSET; callers must keep using the unverified text hits.
CONFIDENCE = {"python": "high", "typescript": "high", "go": "high", "swift": "medium", "rust": "high", "c": "high", "cpp": "high",
              "java": "high", "kotlin": "high", "csharp": "high", "php": "low", "ruby": "low"}
# Servers that run the project's own build tooling (Maven/Gradle/MSBuild) to resolve classpaths: only with explicit trust.
TRUST_REQUIRED = {"java": "jdtls runs Maven/Gradle from the repo and writes .project/.classpath/target into it",
                  "kotlin": "kotlin-language-server runs Gradle from the repo and writes .gradle/build into it",
                  "csharp": "csharp-ls runs MSBuild on the repo's solution (executes project targets)"}
MAX_FILE_BYTES = 1_000_000
MAX_CANDIDATES = 600
MAX_OPEN_ALL = 2500


def language_for(path: str, root: Path | None = None) -> str | None:
    ext = Path(path).suffix.lower()
    if ext == ".h":  # header: C++ if the repo has C++ sources and no C sources
        if root is not None:
            has = {e: False for e in (".c", ".cc", ".cpp", ".cxx", ".hpp")}
            for _, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for fn in files:
                    e = os.path.splitext(fn)[1].lower()
                    if e in has: has[e] = True
                if any(has.values()): break
            if (has[".cc"] or has[".cpp"] or has[".cxx"] or has[".hpp"]) and not has[".c"]: return "cpp"
        return "c"
    for key, spec in SERVERS.items():
        if ext in spec["exts"]: return key
    return None


def is_test_path(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return any(p.lower() in TEST_DIR_NAMES for p in parts[:-1]) or bool(TEST_FILE_RE.search(parts[-1]))


# --------------------------------------------------------------------------- paths and URIs

def real(p: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


def path_uri(p: str | os.PathLike) -> str:
    return Path(os.path.realpath(str(p))).as_uri()


_uri_cache: dict[str, str] = {}


def uri_path(u: str) -> str | None:
    """file URI -> normalised real path (None for non-file URIs). Handles %20, Windows drives, UNC."""
    if not u.startswith("file:"): return None
    hit = _uri_cache.get(u)
    if hit is not None: return hit
    pr = urlparse(u)
    path = url2pathname(pr.path)
    if os.name == "nt" and pr.netloc and pr.netloc != "localhost": path = "\\\\" + pr.netloc + path
    out = real(path)
    _uri_cache[u] = out
    return out


def utf16_col(line: str, idx: int) -> int:
    """LSP columns are UTF-16 code units; Python indexes code points."""
    return len(line[:idx].encode("utf-16-le")) // 2


def split_lines(text: str) -> list[str]:
    return re.split(r"\r\n|\r|\n", text)


def read_text(p: str | os.PathLike) -> str | None:
    try:
        if os.path.getsize(p) > MAX_FILE_BYTES: return None
        with open(p, "rb") as fh: return fh.read().decode("utf-8-sig", errors="replace")
    except OSError:
        return None


# --------------------------------------------------------------------------- server discovery

def _search_path() -> str:
    extra = os.environ.get("ALETHEORE_LSP_PATH", "")
    return os.pathsep.join(x for x in (extra, os.environ.get("PATH", "")) if x)


def _jdk_major(home: str) -> int | None:
    """Major version of a JDK directory, read from its `release` file (no process spawn needed)."""
    for rel in ("release", os.path.join("Contents", "Home", "release")):
        try:
            with open(os.path.join(home, rel), encoding="utf-8", errors="replace") as fh:
                m = re.search(r'JAVA_VERSION="?(\d+)(?:\.(\d+))?', fh.read())
            if m: return int(m.group(2)) if m.group(1) == "1" and m.group(2) else int(m.group(1))
        except OSError: continue
    return None


def _find_jdk(allowed=(21, 17)) -> str | None:
    """A JDK whose major version is exactly 21 or 17 (kotlin-language-server crashes on newer ones)."""
    import glob
    env = os.environ.get("ALETHEORE_KOTLIN_JAVA_HOME")
    if env: return env
    cands: list[str] = []
    jh = os.environ.get("JAVA_HOME")
    if jh: cands.append(jh)
    if sys.platform == "darwin":
        cands += sorted(glob.glob("/Library/Java/JavaVirtualMachines/*/Contents/Home"))
        cands += sorted(glob.glob(os.path.expanduser("~/Library/Java/JavaVirtualMachines/*/Contents/Home")))
        cands += sorted(glob.glob("/opt/homebrew/opt/openjdk*")) + sorted(glob.glob("/usr/local/opt/openjdk*"))
        cands += sorted(glob.glob("/opt/homebrew/Cellar/openjdk*/*/libexec/openjdk.jdk/Contents/Home"))
    else:
        cands += sorted(glob.glob("/usr/lib/jvm/*")) + sorted(glob.glob("/usr/lib64/jvm/*")) + sorted(glob.glob("/usr/java/*"))
        cands += sorted(glob.glob("C:/Program Files/*/jdk*")) + sorted(glob.glob("C:/Program Files/*/*/jdk*"))
        cands += sorted(glob.glob(os.path.expanduser("~/.sdkman/candidates/java/*")))
    best: dict[int, str] = {}
    for c in cands:
        mj = _jdk_major(c)
        if mj in allowed and mj not in best: best[mj] = c
    for v in allowed:
        if v in best: return best[v]
    return None


def split_command(text: str) -> list[str]:
    """Split a server override into argv. POSIX shell rules on POSIX; on Windows the CreateProcess rules, where only
    double quotes group and a backslash is literal unless it precedes a quote (so `C:\\my dir\\x.exe` needs quoting
    but a single quote is an ordinary character)."""
    if os.name != "nt": return shlex.split(text)
    return _split_windows(text)


def _split_windows(text: str) -> list[str]:
    out: list[str] = []; cur: list[str] = []; started = False; in_q = False; i = 0; n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            j = i
            while j < n and text[j] == "\\": j += 1
            slashes = j - i
            if j < n and text[j] == '"':
                cur.append("\\" * (slashes // 2)); started = True
                if slashes % 2: cur.append('"'); i = j + 1
                else: i = j
            else:
                cur.append("\\" * slashes); started = True; i = j
            continue
        if c == '"': in_q = not in_q; started = True
        elif c in " \t" and not in_q:
            if started: out.append("".join(cur)); cur = []; started = False
        else: cur.append(c); started = True
        i += 1
    if started: out.append("".join(cur))
    return out


def resolve_server(key: str, root: Path) -> tuple[list[str] | None, dict, str]:
    """Return (argv or None, extra env, note). Never raises: a missing server is a normal answer."""
    spec = SERVERS[key]
    env: dict[str, str] = {}
    override = os.environ.get("ALETHEORE_LSP_" + key.upper())
    argv = split_command(override) if override and override.strip() else []
    if argv:
        exe = shutil.which(argv[0], path=_search_path()) or (argv[0] if os.path.exists(argv[0]) else None)
        if not exe: return None, env, f"ALETHEORE_LSP_{key.upper()} points at '{argv[0]}', which was not found"
        return [exe] + argv[1:], env, ""
    argv = None
    for cand in spec["cmds"]:
        exe = shutil.which(cand[0], path=_search_path())
        if exe: argv = [exe] + cand[1:]; break
    if argv is None:
        return None, env, f"no {key} language server found on PATH (tried {', '.join(c[0] for c in spec['cmds'])}). Install: {spec['hint']}"
    base = os.path.basename(argv[0]).lower()
    if key == "java" and base.startswith("jdtls") and "-data" not in argv:
        cache = os.environ.get("ALETHEORE_LSP_CACHE") or os.path.join(tempfile.gettempdir(), "aletheore-lsp")
        # One workspace per bridge process: a workspace left half-written by a killed jdtls (timeout, Ctrl-C, OOM)
        # makes the next import hang or exit, so a shared per-repo workspace is a trap. It costs one re-import (~20 s).
        ws = os.path.join(cache, f"jdtls-{_short_hash(real(root))}-{os.getpid()}")
        _prune_old_workspaces(cache)
        os.makedirs(ws, exist_ok=True)
        atexit.register(shutil.rmtree, ws, True)
        argv += ["-data", ws]
    if key == "kotlin":
        # The server imports the whole Gradle project in-process; the default heap makes multi-target projects crawl.
        if "KOTLIN_LANGUAGE_SERVER_OPTS" not in os.environ and "JAVA_OPTS" not in os.environ:
            env["KOTLIN_LANGUAGE_SERVER_OPTS"] = "-Xmx3g"
        jdk = _find_jdk()
        if jdk: env["JAVA_HOME"] = jdk
        else:
            cur = _jdk_major(os.environ.get("JAVA_HOME", ""))
            if cur is None or cur > 21:
                return None, env, ("kotlin-language-server needs JDK 17 or 21 and none was found (JAVA_HOME is "
                                   f"{'unset' if cur is None else 'JDK ' + str(cur)}). Install one or set ALETHEORE_KOTLIN_JAVA_HOME")
    if key == "csharp":
        env["DOTNET_ROLL_FORWARD"] = "Major"
        # Build-time checks that have nothing to do with symbol resolution but make MSBuild fail project loading:
        # NuGet vulnerability audit promoted to errors by TreatWarningsAsErrors, and git-height versioning on shallow clones.
        for k, v in (("NuGetAudit", "false"), ("NBGV_GitEngine", "Disabled")):
            if k not in os.environ: env[k] = v
        if base.startswith("csharp-ls"):
            slns = sorted(p.name for p in root.iterdir() if p.suffix in (".sln", ".slnx")) if root.is_dir() else []
            slns = [s for s in slns if s.endswith(".sln")] or slns
            if slns:
                filt = _filtered_solution(root, slns[0])
                argv += ["-s", filt or slns[0]]
    if key in ("c", "cpp") and base.startswith("clangd") and not any(a.startswith("--compile-commands-dir") for a in argv):
        cdb = _synth_compile_db(key, root)
        if cdb: argv += [f"--compile-commands-dir={cdb}"]
    if key == "typescript":
        ts = _find_tsserver(root, argv[0])
        if ts: env["_ALETHEORE_TSSERVER"] = ts
    return argv, env, ""


_CDB_SRC = {"c": (".c",), "cpp": (".cc", ".cpp", ".cxx", ".c++", ".cp")}
_CDB_HDR = (".h", ".hh", ".hpp", ".hxx", ".inc", ".inl", ".ipp")


def _jdtls_required_jdk() -> str | None:
    """jdtls dies at startup with exit 13 and an unhelpful stderr when the JDK is too old; the reason is in
    <jdtls>/configuration/<timestamp>.log as an unresolved osgi.ee requirement. Return the JDK major it asks for."""
    try:
        exe = shutil.which("jdtls", path=_search_path())
        if not exe: return None
        conf = Path(os.path.realpath(exe)).parent.parent / "configuration"
        logs = sorted(conf.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:1]
        if not logs or time.time() - logs[0].stat().st_mtime > 300: return None
        m = re.search(r"osgi\.ee=JavaSE\)\(version=(\d+)", logs[0].read_text(encoding="utf-8", errors="replace"))
        return m.group(1) if m else None
    except OSError:
        return None


def _filtered_solution(root: Path, sln_name: str) -> str | None:
    """csharp-ls resolves nothing when a solution contains (a) traversal/NoTargets projects such as Dapper's Build.csproj
    or (b) projects that re-compile another project's source files (`<Compile Include="..\\Other\\**">`, e.g. the
    *.StrongName variants): the same file then exists as several documents and the wrong one answers. When the solution
    has such projects, write a copy WITHOUT them (outside the repo) and return its path; otherwise None."""
    try:
        sln = root / sln_name
        txt = sln.read_text(encoding="utf-8", errors="replace")
        if sln_name.endswith(".slnx"): paths = re.findall(r'<Project\s+[^>]*Path="([^"]+\.(?:cs|vb|fs)proj)"', txt)
        else: paths = re.findall(r'Project\("\{[^}]+\}"\)\s*=\s*"[^"]*",\s*"([^"]+\.(?:cs|vb|fs)proj)"', txt)
        keep, dropped = [], 0
        for rel in paths:
            f = root / rel.replace("\\", "/")
            try: body = f.read_text(encoding="utf-8", errors="replace")
            except OSError: continue
            if re.search(r'Sdk="Microsoft\.Build\.(Traversal|NoTargets)|<Compile\s+Include="\.\.[\\/]', body):
                dropped += 1; continue
            keep.append(str(f))
        if not dropped or not keep: return None
        cache = os.environ.get("ALETHEORE_LSP_CACHE") or os.path.join(tempfile.gettempdir(), "aletheore-lsp")
        d = os.path.join(cache, "sln-" + _short_hash(real(root))); os.makedirs(d, exist_ok=True)
        out = os.path.join(d, "filtered.slnx")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("<Solution>\n" + "".join(f'  <Project Path="{k}" />\n' for k in keep) + "</Solution>\n")
        return out
    except OSError:
        return None


def _prune_old_workspaces(cache: str, max_age: float = 86400.0) -> None:
    """Remove jdtls workspaces from earlier, abnormally ended processes (atexit does not run on SIGKILL)."""
    try:
        now = time.time()
        for name in os.listdir(cache):
            if name.startswith("jdtls-"):
                p = os.path.join(cache, name)
                try:
                    if now - os.path.getmtime(p) > max_age: shutil.rmtree(p, ignore_errors=True)
                except OSError: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
    except OSError: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless


def _synth_compile_db(key: str, root: Path) -> str | None:
    """clangd without a compile database parses every file alone with no -I paths, so includes such as "zlib.h"
    from a subdirectory fail and cross-file references are lost. When the repo has no compile_commands.json,
    write a synthetic one OUTSIDE the repo (cache dir): one entry per source file with -I for the root and every
    directory that holds headers. Nothing is executed and nothing is written into the repo."""
    try:
        for c in ("compile_commands.json", "build/compile_commands.json", "out/compile_commands.json"):
            if (root / c).is_file(): return None
        if (root / ".clangd").is_file() or (root / "compile_flags.txt").is_file(): return None
        srcs, hdr_dirs, hdrs = [], set(), []
        for f in iter_source_files(root, _CDB_SRC[key] + _CDB_HDR):
            if f.endswith(_CDB_HDR): hdr_dirs.add(os.path.dirname(f)); hdrs.append(f)
            elif f.endswith(_CDB_SRC[key]): srcs.append(f)
        if not srcs: return None
        # every header directory AND each of its ancestors: `#include <lib/x.h>` needs `-I include`, and include/ itself holds no header
        allp = set()
        for d in hdr_dirs:
            parts = d.split("/") if d else []
            for i in range(1, len(parts) + 1): allp.add("/".join(parts[:i]))
        incs = ["."] + sorted(allp, key=lambda p: (p.count("/"), p))[:120]
        rr = real(root)
        flags = (["-std=c++17", "-x", "c++"] if key == "cpp" else ["-x", "c"])
        entries = []
        incflags = [f"-I{os.path.join(rr, i)}" for i in incs]
        for f in srcs[:MAX_OPEN_ALL]:
            entries.append({"directory": rr, "file": os.path.join(rr, f), "arguments": ["clang"] + flags + incflags + ["-c", os.path.join(rr, f)]})
        # Headers that no source file includes (header-only libraries, *-inl.h) get no flags from clangd and lose
        # their include paths: give every header an entry of its own, so the code inside it is analysed properly.
        hflags = (["-std=c++17", "-x", "c++-header"] if key == "cpp" else ["-x", "c-header"])
        for f in sorted(hdrs)[:MAX_OPEN_ALL]:
            entries.append({"directory": rr, "file": os.path.join(rr, f), "arguments": ["clang"] + hflags + incflags + ["-c", os.path.join(rr, f)]})
        cache = os.environ.get("ALETHEORE_LSP_CACHE") or os.path.join(tempfile.gettempdir(), "aletheore-lsp")
        d = os.path.join(cache, "cdb-" + _short_hash(rr))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "compile_commands.json"), "w") as fh: json.dump(entries, fh)
        return d
    except OSError:
        return None


def _find_tsserver(root: Path, exe: str) -> str | None:
    cands = [root / "node_modules" / "typescript" / "lib" / "tsserver.js"]
    d = Path(os.path.realpath(exe)).parent
    for up in (d, d.parent, d.parent.parent, d.parent.parent.parent):
        cands += [up / "typescript" / "lib" / "tsserver.js", up / "node_modules" / "typescript" / "lib" / "tsserver.js"]
    for c in cands:
        if c.is_file(): return str(c)
    return None


# --------------------------------------------------------------------------- JSON-RPC client


def _short_hash(s: str) -> str:
    """Stable short name for a cache directory (not a security use)."""
    return hashlib.sha256(s.encode()).hexdigest()[:12]


class LspError(Exception): pass
class LspTimeout(LspError): pass


class Client:
    def __init__(self, argv: list[str], cwd: str, env_extra: dict | None = None, root_uri: str = ""):
        env = dict(os.environ); env.update({k: v for k, v in (env_extra or {}).items() if not k.startswith("_")})
        kw: dict = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}  # no console window; own process group
        try:
            self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      cwd=cwd, env=env, **kw)  # nosec B603 B607 - argv is a resolved server executable, no shell
        except OSError as e:
            raise LspError(f"cannot start {argv[0]}: {e}")
        self.argv = argv; self.root_uri = root_uri
        self._id = 0; self._lock = threading.Lock(); self._wait: dict[int, queue.Queue] = {}
        self._dead = threading.Event(); self._err = collections.deque(maxlen=60)
        self._out: queue.Queue = queue.Queue()
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._err_loop, daemon=True).start()
        threading.Thread(target=self._write_loop, daemon=True).start()

    # -- transport
    def _send(self, msg: dict) -> None:
        """Queue a message. Writing happens on a writer thread: if the reader thread (or a caller) wrote to the
        server's stdin directly it could block on a full pipe while the server is blocked writing to OUR full stdout
        pipe (we are not reading, because we are blocked): a deadlock seen with jdtls on Linux."""
        if self._dead.is_set(): raise LspError("language server closed its input; " + self.stderr_tail())
        body = json.dumps(msg).encode("utf-8")
        self._out.put(b"Content-Length: %d\r\n\r\n" % len(body) + body)

    def _write_loop(self) -> None:
        try:
            while True:
                data = self._out.get()
                if data is None: return
                self.p.stdin.write(data); self.p.stdin.flush()
        except (OSError, ValueError):
            self._dead.set()
            with self._lock:  # requests already queued will never be answered: fail them now rather than at their timeout
                for q in self._wait.values(): q.put(None)

    def _read_loop(self) -> None:
        out = self.p.stdout
        try:
            while True:
                n = -1
                while True:
                    line = out.readline()
                    if not line: return
                    if line in (b"\r\n", b"\n"): break
                    if line.lower().startswith(b"content-length:"): n = int(line.split(b":", 1)[1])
                if n < 0: continue
                buf = b""
                while len(buf) < n:
                    chunk = out.read(n - len(buf))
                    if not chunk: return
                    buf += chunk
                try: msg = json.loads(buf)
                except ValueError: continue
                self._dispatch(msg)
        finally:
            self._dead.set()
            with self._lock:
                for q in self._wait.values(): q.put(None)

    def _err_loop(self) -> None:
        for line in iter(self.p.stderr.readline, b""):
            self._err.append(line.decode("utf-8", "replace").rstrip())

    def stderr_tail(self, n: int = 8) -> str:
        return " | ".join(list(self._err)[-n:])

    def _dispatch(self, m: dict) -> None:
        if m.get("method") in ("window/logMessage", "window/showMessage") and "id" not in m:
            p = m.get("params") or {}
            if p.get("type", 4) <= 2 or os.environ.get("ALETHEORE_LSP_DEBUG"): self._err.append("server: " + str(p.get("message", ""))[:300])
            return
        if "method" in m and "id" in m:  # server -> client request: always answer, or some servers stall
            meth = m["method"]; res = None
            if meth == "workspace/configuration": res = [None] * len((m.get("params") or {}).get("items", []))
            elif meth == "workspace/workspaceFolders": res = [{"uri": self.root_uri, "name": "root"}]
            try: self._send({"jsonrpc": "2.0", "id": m["id"], "result": res})
            except LspError: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
        elif "id" in m:
            with self._lock: q = self._wait.pop(m["id"], None)
            if q is not None: q.put(m)

    # -- api
    def request(self, method: str, params: dict, timeout: float = 60.0, retry: bool = True, _t0: float | None = None):
        t_start = _t0 or time.time()
        if self._dead.is_set(): raise LspError("language server is not running; " + self.stderr_tail())
        with self._lock:
            self._id += 1; i = self._id; q: queue.Queue = queue.Queue(); self._wait[i] = q
        self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        try: m = q.get(timeout=timeout)
        except queue.Empty:
            with self._lock: self._wait.pop(i, None)
            try: self.notify("$/cancelRequest", {"id": i})
            except LspError: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
            raise LspTimeout(f"{method} timed out after {timeout:.0f}s")
        if m is None: raise LspError("language server exited; " + self.stderr_tail())
        if "error" in m:
            err = m["error"]
            # -32801 ContentModified / -32802 ServerCancelled / -32800 RequestCancelled: the server is still
            # loading or the document changed. The protocol says retry; do so for up to ~30s.
            if retry and err.get("code") in (-32801, -32802, -32800) and time.time() - t_start < 30:
                time.sleep(0.7)
                return self.request(method, params, timeout, retry=True, _t0=t_start)
            raise LspError(f"{method}: {err.get('message', err)}")
        return m.get("result")

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _kill_tree(self) -> None:
        """Kill the server and every child (jdtls, kotlin-language-server and gradle daemons spawn JVMs)."""
        pid = self.p.pid
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10)  # nosec B603 B607 - fixed Windows system tool
            else:
                import signal
                try: os.killpg(os.getpgid(pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError): pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
                try: self.p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try: os.killpg(os.getpgid(pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError): pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
        except Exception:
            pass  # nosec B110 - best-effort cleanup, failure is expected and harmless
        try: self.p.kill()
        except Exception: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless

    def close(self) -> None:
        try:
            if not self._dead.is_set():
                try: self.request("shutdown", {}, 3); self.notify("exit", {})
                except LspError: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
            self.p.wait(timeout=2)
        except Exception:
            pass  # nosec B110 - best-effort cleanup, failure is expected and harmless
        finally:
            self._dead.set()  # a _send after close() must raise, not queue to a writer that has already returned
            self._out.put(None)
            self._kill_tree()
            for s in (self.p.stdin, self.p.stdout, self.p.stderr):
                try: s.close()
                except Exception: pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless


# --------------------------------------------------------------------------- session

class Session:
    """One language server for one (root, language). Reusable: an MCP tool should keep these in a pool."""

    def __init__(self, root: str | os.PathLike, key: str, trust: bool = False):
        self.trust = trust
        self.root = Path(os.path.realpath(str(root))); self.key = key; self.spec = SERVERS[key]
        self.client: Client | None = None; self.opened: dict[str, int] = {}; self.note = ""; self.ready = False
        self.last_used = time.time(); self.never_ready = False; self.busy = 0  # callers currently using it; never evicted while > 0
        self.started = threading.Event(); self.err: str | None = None

    def start_async(self) -> None:
        threading.Thread(target=self.start, daemon=True).start()

    def start(self) -> str:
        """Blocking start. Returns '' on success, otherwise a human-readable reason (also kept in self.err)."""
        try: why = self._start()
        except Exception as e: why = f"{self.key} server failed to start: {e}"
        self.err = why or None; self.started.set()
        return why

    def _start(self) -> str:
        argv, env, note = resolve_server(self.key, self.root)
        if argv is None: return note
        root_uri = self.root.as_uri()
        try:
            self.client = Client(argv, str(self.root), env, root_uri)
            init = {"processId": os.getpid(), "rootUri": root_uri, "rootPath": str(self.root),
                    "workspaceFolders": [{"uri": root_uri, "name": self.root.name or "root"}],
                    "capabilities": {"workspace": {"workspaceFolders": True, "configuration": True},
                                     "window": {"workDoneProgress": True},
                                     "textDocument": {"synchronization": {}, "definition": {"linkSupport": True}, "references": {}}}}
            if "_ALETHEORE_TSSERVER" in env: init["initializationOptions"] = {"tsserver": {"path": env["_ALETHEORE_TSSERVER"]}}
            if self.key == "rust":
                # keep cargo output out of the repo; do not run build.rs / proc-macros of an untrusted repo
                tdir = os.path.join(os.environ.get("ALETHEORE_LSP_CACHE") or os.path.join(tempfile.gettempdir(), "aletheore-lsp"),
                                    "rust-" + _short_hash(real(self.root)))
                os.makedirs(tdir, exist_ok=True)
                init["initializationOptions"] = {"checkOnSave": False, "cargo": {"targetDir": tdir, "buildScripts": {"enable": self.trust}},
                                                 "procMacro": {"enable": self.trust}}
            self.client.request("initialize", init, timeout=float(os.environ.get("ALETHEORE_LSP_INIT", 600 if self.key == "kotlin" else 240)))
            self.client.notify("initialized", {})
        except LspError as e:
            self.close(); return f"{self.key} server failed to start: {e}" + self._start_hint()
        return ""

    def _start_hint(self) -> str:
        """A pinned SDK/toolchain that is not installed is the most common reason a server dies in initialize."""
        try:
            gj = self.root / "global.json"
            if self.key == "csharp" and gj.is_file():
                data = json.loads(gj.read_text(encoding="utf-8", errors="replace"))
                sdk = data.get("sdk") if isinstance(data, dict) else None
                want = sdk.get("version") if isinstance(sdk, dict) else None
                if isinstance(want, str) and want: return f" (global.json pins .NET SDK {want}; check `dotnet --list-sdks` that a matching SDK is installed, or run `dotnet restore`)"
            if self.key == "csharp": return " (run `dotnet restore` on the solution first: csharp-ls needs restored packages)"
            if self.key == "java":
                need = _jdtls_required_jdk()
                if need: return f" (jdtls reports it needs JDK {need} or newer: check `java -version` / JAVA_HOME; see the newest log in jdtls/configuration)"
            if self.key in ("kotlin", "java"): return " (large Gradle/Maven projects can need ALETHEORE_LSP_INIT=900 and network access for dependencies)"
        except (OSError, ValueError): pass  # nosec B110 - best-effort cleanup/probe, failure is expected and harmless
        return ""

    def close(self) -> None:
        if self.client: self.client.close(); self.client = None

    def open(self, rel: str, version: int = 1) -> bool:
        path = self.root / rel
        key = real(path)
        if key in self.opened: return True
        text = read_text(path)
        if text is None: return False
        ext = path.suffix.lower()
        lid = LID_BY_EXT.get(ext) or ("cpp" if (self.key == "cpp") else self.spec["lid"])
        if ext == ".h" and self.key == "cpp": lid = "cpp"
        self.client.notify("textDocument/didOpen", {"textDocument": {"uri": path_uri(path), "languageId": lid, "version": 1, "text": text}})
        self.opened[key] = 1
        return True

    def definition(self, rel: str, line0: int, col16: int, timeout: float = 60.0) -> list[tuple[str, int]]:
        r = self.client.request("textDocument/definition", {"textDocument": {"uri": path_uri(self.root / rel)},
                                                             "position": {"line": line0, "character": col16}}, timeout)
        if isinstance(r, dict): r = [r]
        out = []
        for d in r or []:
            u = d.get("targetUri") or d.get("uri"); rg = d.get("targetSelectionRange") or d.get("range")
            p = uri_path(u) if u else None
            if p and rg: out.append((p, rg["start"]["line"] + 1))
        return out

    def hover_ready(self, rel: str, line0: int, col16: int, timeout: float = 30.0) -> bool:
        """Readiness probe for servers whose `definition` is empty at a declaration site (kotlin-language-server):
        a non-empty hover means the file is analysed."""
        r = self.client.request("textDocument/hover", {"textDocument": {"uri": path_uri(self.root / rel)},
                                                       "position": {"line": line0, "character": col16}}, timeout)
        return bool(r and (r.get("contents") if isinstance(r, dict) else r))

    def references(self, rel: str, line0: int, col16: int, timeout: float = 120.0) -> list[tuple[str, int]]:
        r = self.client.request("textDocument/references", {"textDocument": {"uri": path_uri(self.root / rel)},
                                                            "position": {"line": line0, "character": col16},
                                                            "context": {"includeDeclaration": False}}, timeout)
        out = []
        for d in r or []:
            p = uri_path(d.get("uri", ""))
            if p: out.append((p, d["range"]["start"]["line"] + 1))
        return out


_POOL: dict[tuple[str, str, bool], Session] = {}  # (root, language, trusted): a trusted session may run build scripts, so it is never handed to an untrusted caller
_POOL_LOCK = threading.Lock()


def _env_num(name: str, default, cast):
    try: return cast(os.environ.get(name, default))
    except (TypeError, ValueError): return default


IDLE_TTL = _env_num("ALETHEORE_LSP_IDLE", 900, float)
MAX_SERVERS = max(1, _env_num("ALETHEORE_LSP_MAX_SERVERS", 4, int))


def _reap_locked() -> None:
    now = time.time()
    for k, v in list(_POOL.items()):
        if v.busy <= 0 and v.started.is_set() and (now - v.last_used > IDLE_TTL or v.err or (v.client and v.client._dead.is_set())):
            v.close(); _POOL.pop(k, None)
    while len(_POOL) >= MAX_SERVERS:
        idle = [x for x in _POOL if _POOL[x].busy <= 0]
        if not idle: break  # everything is in use: allow the pool to exceed the cap rather than kill a live query
        k = min(idle, key=lambda x: _POOL[x].last_used); _POOL.pop(k).close()


def get_session(root, key: str, trust: bool = False, *, claim: bool = False) -> tuple[Session | None, str]:
    """Returns a session that may still be starting (check .started / .err). Never blocks on server start-up."""
    k = (real(root), key, bool(trust))
    with _POOL_LOCK:
        s = _POOL.get(k)
        if s is not None and (not s.started.is_set() or (s.err is None and s.client and not s.client._dead.is_set())):
            s.last_used = time.time()
            if claim:
                s.busy += 1
            return s, ""
        if s is not None: s.close(); _POOL.pop(k, None)
        _reap_locked()
        s = Session(root, key, trust); s.start_async(); _POOL[k] = s
        if claim:
            s.busy += 1
        return s, ""


def close_all() -> None:
    with _POOL_LOCK:
        for s in _POOL.values(): s.close()
        _POOL.clear()


atexit.register(close_all)


# --------------------------------------------------------------------------- candidates

def iter_source_files(root: Path, exts: tuple[str, ...]):
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") or d == ".github")
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in exts:
                yield os.path.relpath(os.path.join(base, fn), root).replace(os.sep, "/")


def text_candidates(root: Path, key: str, defn_rel: str, defn_line: int, name: str, include_tests: bool, deadline: float | None = None):
    word = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(name))
    decl = re.compile(DECL_RE % re.escape(name))
    spec = SERVERS[key]
    exts = spec["exts"] + ((".h",) if key in ("c", "cpp") else ())
    cands: list[tuple[str, int, int]] = []
    cut = False
    for rel in iter_source_files(root, exts):
        if deadline is not None and time.time() > deadline: cut = True; break
        if not include_tests and is_test_path(rel): continue
        text = read_text(root / rel)
        if not text or name not in text: continue
        for ln, line in enumerate(split_lines(text), 1):
            if name not in line: continue
            if rel == defn_rel and ln == defn_line: continue
            if decl.search(line): continue
            for m in word.finditer(line): cands.append((rel, ln, utf16_col(line, m.start())))
        if len(cands) >= MAX_CANDIDATES * 4: break
    return cands[:MAX_CANDIDATES], len(cands) > MAX_CANDIDATES, cut


# --------------------------------------------------------------------------- main query

def references(root, file: str, line: int, symbol: str, include_tests: bool = False, session: Session | None = None, trust: bool | None = None, budget: float | None = None) -> dict:
    t0 = time.time()
    if budget is None: budget = float(os.environ.get("ALETHEORE_LSP_BUDGET", 0)) or None  # seconds per call; None = wait as long as needed
    time_left = (lambda: max(0.0, budget - (time.time() - t0))) if budget else (lambda: 1e9)
    if trust is None: trust = os.environ.get("ALETHEORE_LSP_TRUST") == "1"
    rootp = Path(os.path.realpath(str(root)))
    rel = os.path.relpath(os.path.realpath(str(file) if os.path.isabs(str(file)) else rootp / file), rootp).replace(os.sep, "/")
    out: dict = dict(symbol=symbol, defined_at=f"{rel}:{line}", server=None, status="ok", primary={}, verified={},
                     elsewhere=[], unresolved=0, unverified={}, candidates=0, confidence=None, notes=[], seconds=0.0)
    out["confidence"] = None
    if rel == ".." or rel.startswith("../") or os.path.isabs(rel):
        out["status"] = "error"; out["notes"].append("file must be inside the repository"); return out
    key = language_for(rel, rootp)
    out["confidence"] = CONFIDENCE.get(key)
    if key is None:
        out["status"] = "unsupported"; out["notes"].append(f"no language server mapping for '{Path(rel).suffix}'"); return out
    src = read_text(rootp / rel)
    if src is None:
        out["status"] = "error"; out["notes"].append(f"cannot read {rel} (missing or over {MAX_FILE_BYTES} bytes)"); return out
    lines = split_lines(src)
    word_here = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(symbol))
    if not (1 <= line <= len(lines)) or not word_here.search(lines[line - 1]):
        # The caller's line is approximate (a constructor instead of the class, a doc comment, an off-by-few).
        # Use the nearest line in this file that declares the symbol; fall back to the nearest whole-word use.
        decl_re = re.compile(DECL_RE % re.escape(symbol) + r"|^\s*(?:export\s+|public\s+|static\s+|async\s+|abstract\s+|final\s+)*"
                             r"(?:class|interface|struct|enum|trait|protocol|type|const|let|var|val|def|fn|func|function|fun)\s+%s\b" % re.escape(symbol))
        occ = [i for i, l in enumerate(lines, 1) if word_here.search(l)]
        decls = [i for i in occ if decl_re.search(lines[i - 1])]
        pick = sorted(decls or occ, key=lambda i: abs(i - line))[:1]
        if not pick:
            out["status"] = "error"; out["notes"].append(f"symbol '{symbol}' not found anywhere in {rel}"); return out
        out["notes"].append(f"symbol '{symbol}' is not on line {line}; using the nearest {'declaration' if decls else 'use'} at line {pick[0]}")
        line = pick[0]; out["defined_at"] = f"{rel}:{line}"
    col = utf16_col(lines[line - 1], word_here.search(lines[line - 1]).start())

    if session is None and key in TRUST_REQUIRED and not trust:
        out["status"] = "needs_trust"
        out["notes"].append(f"{TRUST_REQUIRED[key]}. Not started: pass trust=True or set ALETHEORE_LSP_TRUST=1 for repos you trust. Fall back to text search.")
        return out
    if session is None:
        sess, why = get_session(rootp, key, trust, claim=True)
    else:
        sess = session
        with _POOL_LOCK:
            sess.busy += 1
    try:
        if not sess.started.wait(timeout=min(time_left(), 1e6)):
            out["status"] = "warming"
            out["notes"].append(f"the {key} language server is still starting (large projects take minutes the first time). Retry in about 30s; use text search meanwhile.")
            return out
        if sess.err:
            with _POOL_LOCK:
                for k_, v_ in list(_POOL.items()):
                    if v_ is sess: _POOL.pop(k_, None)
            out["status"] = "no_server"; out["notes"].append(sess.err + ". Fall back to text search."); return out
        out["server"] = os.path.basename(sess.client.argv[0])
        cands, truncated, scan_cut = text_candidates(rootp, key, rel, line, symbol, include_tests, (time.time() + time_left()) if budget else None)
        out["candidates"] = len(cands)
        if scan_cut: out["notes"].append("time budget reached while scanning for text hits; the list is incomplete"); out["status"] = "partial"
        if truncated: out["notes"].append(f"more than {MAX_CANDIDATES} text hits; only the first {MAX_CANDIDATES} were verified")
        sess.open(rel)
        if sess.spec["open_all"] and not (key == "typescript" and Path(rel).suffix.lower() in (".js", ".jsx", ".mjs", ".cjs")):
            n = 0
            for r in iter_source_files(rootp, sess.spec["exts"]):
                if sess.open(r): n += 1
                if n >= MAX_OPEN_ALL: out["notes"].append(f"opened {MAX_OPEN_ALL} files (cap); results may be partial"); break
        else:
            for r in sorted({c[0] for c in cands}): sess.open(r)
        # readiness: wait until the server resolves the declaration itself
        warm = float(os.environ.get("ALETHEORE_LSP_WARM", sess.spec["warm"]))
        if sess.never_ready: warm = min(warm, 5.0)
        deadline = time.time() + min(warm, time_left())
        ready = False; soft_errors = 0
        while True:
            try:
                if sess.definition(rel, line - 1, col, 30): ready = True; break
                if key == "kotlin" and sess.hover_ready(rel, line - 1, col, 30): ready = True; break
            except LspTimeout: soft_errors = 0
            except LspError:  # a server error while it is still loading: keep waiting, unless it has died or keeps failing
                if sess.client is None or sess.client._dead.is_set(): raise
                soft_errors += 1
                if soft_errors >= 3: out["notes"].append("the server keeps returning errors for the declaration probe; continuing without a readiness signal"); break
            if time.time() >= deadline: break
            time.sleep(2)
        if ready: sess.never_ready = False
        else: sess.never_ready = True
        if not ready and budget and time_left() <= 0:
            out["status"] = "warming"; out["notes"].append("the server is still indexing the project; retry in about 30s (it keeps working in the background). Use text search meanwhile.")
            return out
        if not ready: out["notes"].append(f"server did not resolve the declaration within {warm:.0f}s (still loading or project not buildable)")
        tests_re = None if include_tests else is_test_path
        prim: dict[str, set[int]] = {}
        refs_failed = False
        for attempt in range(2):
            try:
                for p, ln in sess.references(rel, line - 1, col):
                    r = os.path.relpath(p, real(rootp)).replace(os.sep, "/")
                    if r.startswith(".."): continue
                    if tests_re and tests_re(r): continue
                    prim.setdefault(r, set()).add(ln)
            except LspTimeout:
                out["notes"].append("references request timed out"); break
            except LspError as e:
                # Some servers throw inside references for heavily used symbols (csharp-ls AggregateException).
                # The text hits are still checked one by one with `definition` below, so keep going with that.
                if attempt == 1 or not str(e).startswith("textDocument/references"):
                    refs_failed = True
                    out["notes"].append(f"references request failed ({str(e)[:120]}); using definition-verified text hits only (subset)"); break
                time.sleep(2); continue
            if prim: break
            time.sleep(3)
        out["primary"] = {k: sorted(v) for k, v in sorted(prim.items())}

        defn_real = real(rootp / rel); defn_lines = lines; stem = os.path.splitext(os.path.basename(rel))[0]
        verified: dict[str, set[int]] = collections.defaultdict(set)
        elsewhere: dict[tuple[str, int], dict[str, set[int]]] = collections.defaultdict(lambda: collections.defaultdict(set))
        wordre = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(symbol))
        file_lines: dict[str, list[str]] = {defn_real: defn_lines}

        def line_has(path: str, ln: int) -> bool:
            if path not in file_lines:
                t = read_text(path); file_lines[path] = split_lines(t) if t is not None else []
            fl = file_lines[path]
            return 0 < ln <= len(fl) and bool(wordre.search(fl[ln - 1]))

        timeouts = 0; unver: dict[str, set[int]] = collections.defaultdict(set)
        for crel, cln, ccol in cands:
            if timeouts >= 5: out["notes"].append("too many definition timeouts; verification stopped early"); break
            if budget and time_left() <= 0: out["notes"].append("time budget reached; the remaining text hits were not verified"); out["status"] = "partial"; break
            try: tg = sess.definition(crel, cln - 1, ccol, 30)
            except LspTimeout: timeouts += 1; continue
            if not tg:
                out["unresolved"] += 1; unver[crel].add(cln); continue
            ok = False
            for tp, tl in tg:
                twin = os.path.splitext(os.path.basename(tp))[0] == stem and key in ("c", "cpp")
                if (tp == defn_real and (tl == line or (key == "typescript" and line_has(tp, tl)))) or (twin and line_has(tp, tl)): ok = True; break
            if ok: verified[crel].add(cln)
            else:
                tp, tl = tg[0]; elsewhere[(os.path.relpath(tp, real(rootp)).replace(os.sep, "/"), tl)][crel].add(cln)
        out["verified"] = {k: sorted(v) for k, v in sorted(verified.items())}
        out["unverified"] = {k: sorted(v)[:3] for k, v in sorted(unver.items(), key=lambda kv: -len(kv[1]))[:15] if k not in verified}
        for (tf, tl), d in sorted(elsewhere.items(), key=lambda x: -sum(len(v) for v in x[1].values()))[:6]:
            out["elsewhere"].append({"target": f"{tf}:{tl}", "hits": {k: sorted(v)[:3] for k, v in sorted(d.items())[:8]}})
        if cands and out["unresolved"] > len(cands) * 0.5:
            out["notes"].append(f"{out['unresolved']}/{len(cands)} text hits could not be resolved (project not fully loaded, or dependencies/build missing)")
        if not out["primary"] and not out["verified"]:
            out["status"] = "no_result"
            out["notes"].append("no result from the language server. This is NOT proof of no references: use text search and check the declarations listed under 'elsewhere'.")
        elif not ready or refs_failed or (cands and out["unresolved"] > len(cands) * 0.5):
            out["status"] = "partial"
    except LspError as e:
        out["status"] = "error"; out["notes"].append(str(e))
        with _POOL_LOCK:
            for k, v in list(_POOL.items()):
                if v is sess: v.close(); _POOL.pop(k, None)
    finally:
        with _POOL_LOCK: sess.busy -= 1; sess.last_used = time.time()
        out["seconds"] = round(time.time() - t0, 1)
    return out


def render(a: dict) -> str:
    L = [f"# {a['symbol']} defined at {a['defined_at']}  [status: {a['status']}, server: {a['server']}, confidence: {a.get('confidence')}, {a['seconds']}s]"]
    L.append("## references of this declaration (language server)")
    L += [f"{k}: lines {v[:6]}" for k, v in a["primary"].items()] or ["(none returned)"]
    L.append("## text hits verified by definition as this declaration")
    L += [f"{k}: lines {v[:6]}" for k, v in a["verified"].items()] or ["(none)"]
    if a["elsewhere"]:
        L.append("## text hits that resolve to a DIFFERENT same-name declaration")
        for e in a["elsewhere"]: L.append(f"-> {e['target']}: " + "; ".join(f"{k} {v}" for k, v in e["hits"].items()))
    if a.get("unverified"):
        L.append("## text hits the server could not resolve (UNVERIFIED: may or may not be callers; read before trusting)")
        L += [f"{k}: lines {v}" for k, v in a["unverified"].items()]
    if a.get("confidence") in ("low", "medium", "unmeasured"):
        L.append(f"NOTE: confidence for this language is {a['confidence']}: the lists above are a verified subset, not the full set of callers.")
    L += [f"NOTE: {n}" for n in a["notes"]]
    return "\n".join(L)


def doctor(root) -> dict:
    rootp = Path(os.path.realpath(str(root))); present: dict[str, int] = {}
    for key, spec in SERVERS.items():
        n = sum(1 for _ in iter_source_files(rootp, spec["exts"]))
        if n: present[key] = n
    res = {}
    for key, n in present.items():
        argv, env, note = resolve_server(key, rootp)
        res[key] = dict(files=n, server=argv[0] if argv else None, problem=note or None, needs_trust=key in TRUST_REQUIRED)
    return res


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="lspbridge")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refs"); r.add_argument("file"); r.add_argument("line", type=int); r.add_argument("symbol")
    r.add_argument("--root", default="."); r.add_argument("--tests", action="store_true"); r.add_argument("--json", action="store_true")
    d = sub.add_parser("doctor"); d.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    if a.cmd == "doctor":
        for k, v in doctor(a.root).items(): print(f"{k:11} {v['files']:5} files  " + (f"OK  {v['server']}{'  (needs ALETHEORE_LSP_TRUST=1)' if v['needs_trust'] else ''}" if v["server"] else f"MISSING  {v['problem']}"))
        return 0
    ans = references(a.root, a.file, a.line, a.symbol, a.tests)
    print(json.dumps(ans, indent=1) if a.json else render(ans))
    return 0 if ans["status"] in ("ok", "partial") else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
