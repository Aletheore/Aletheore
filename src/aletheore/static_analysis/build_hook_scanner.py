"""Flag files that run code when a repository is installed, built, opened or tested.

A pull request can add a one-line install script, build script, build-tool plugin or editor task that executes
on a maintainer's or CI machine long before anyone reads the diff. This scanner is deterministic, pure Python
and bounded, so it also runs where Semgrep is disabled (hosted scans).

Every hook found is reported as an INFO hint: many are legitimate (native extensions, code generation). A hook
whose command text also matches a payload signature (download-and-run, decode-and-run, reverse shell, credential
access, exfiltration, persistence, obfuscation) is promoted to MEDIUM, or HIGH when signatures combine.

Deliberately NOT affected by the repository's own `ignored_paths`: that file is controlled by whoever wrote the
change, so it must not be able to switch off hostile-indicator checks (the configuration change itself is
reported separately, see config_suppression.py).
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from aletheore.safe_io import read_text_or_none, record_unreadable

try:  # Python 3.11+
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

_MAX_FILES = 200_000
_MAX_TEXT_BYTES = 2 * 1024 * 1024
_TAIL_BYTES = 256 * 1024
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "target", ".gradle", "Pods", "DerivedData"}
_TRUSTED_GRADLE_HOSTS = {"services.gradle.org", "downloads.gradle.org", "downloads.gradle-dn.com"}
_TRUSTED_MAVEN_HOSTS = {"repo.maven.apache.org", "repo1.maven.org", "archive.apache.org", "dlcdn.apache.org"}
_TRUSTED_REGISTRIES = {"registry.npmjs.org", "registry.yarnpkg.com", "pypi.org", "index.crates.io", "crates.io",
                       "rubygems.org", "repo.packagist.org", "packagist.org", "api.nuget.org", "www.nuget.org"}

# --- payload signatures -------------------------------------------------------------------------------------

_PIPE_TO_SHELL = re.compile(r"(?i)\|\s*(?:sudo\s+)?(?:ba|z|da|k|c)?sh\b")
_DOWNLOADER = re.compile(r"(?i)\b(?:curl|wget|fetch|iwr|invoke-webrequest)\b")


class _Span:
    def __init__(self, text: str, start: int, end: int) -> None:
        self._text, self._start, self._end = text, start, end

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end

    def group(self) -> str:
        return self._text[self._start:self._end]


def piped_downloads(text: str, downloader_words: re.Pattern[str] = _DOWNLOADER) -> Iterator[_Span]:
    """Find downloader-to-shell pipelines of any length in linear time."""
    boundary = 0
    for pipe in _PIPE_TO_SHELL.finditer(text):
        start = max(boundary, *(text.rfind(mark, boundary, pipe.start()) + 1 for mark in "\n|;"))
        boundary = pipe.start() + 1
        downloader = downloader_words.search(text, start, pipe.start())
        if downloader:
            yield _Span(text, downloader.start(), pipe.end())


class _DownloadAndRun:
    """Downloader-to-shell pipelines and the other download-and-run shapes."""

    def __init__(self, others: re.Pattern[str]) -> None:
        self._others = others

    def finditer(self, text: str):
        found = [*piped_downloads(text), *self._others.finditer(text)]
        return iter(sorted(found, key=lambda match: match.start()))

    def search(self, text: str):
        return next(piped_downloads(text), None) or self._others.search(text)


_SIGNATURES: dict[str, re.Pattern[str] | _DownloadAndRun] = {
    "download-and-run": _DownloadAndRun(re.compile(
        r"(?is)\biex\b\s*\(?[^\n]{0,500}(?:downloadstring|invoke-webrequest|iwr)\b"
        r"|\bmshta\b[^\n]{0,500}https?://|\bregsvr32\b[^\n]{0,500}/i:https?://|\bcertutil\b[^\n]{0,500}-urlcache"
        r"|\b(?:powershell|pwsh)\b[^\n]{0,500}\s-(?:e|enc|encodedcommand)\b"
        r"|\b(?:eval|exec)\s*\(\s*(?:[\w.]*urlopen\s*\(|requests\.(?:get|post)\s*\(|urllib\.request\.urlopen|httpx\.get\s*\(|fetch\s*\()"
        r"|\b(?:curl|wget)\b[^\n]{0,500}https?://\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?/"
        r"|\burlopen\s+as\s+(?P<urlopen_alias>\w+)\b[\s\S]{0,300}?\b(?:eval|exec)\s*\(\s*(?P=urlopen_alias)\s*\("
    )),
    "decode-and-run": re.compile(
        r"(?is)\bbase64\s+(?:-d|--decode|-D)\b[^\n]{0,500}\|\s*(?:ba|z|da)?sh\b"
        r"|\b(?:eval|exec)\s*\(?\s*(?:atob|base64\.|b64decode|zlib\.|marshal\.|codecs\.decode|bytes\.fromhex|binascii)"
        r"|\b(?:eval|exec)\s*\(\s*(?:[\"']{2}\s*\.\s*join\s*\(\s*(?:map\s*\(\s*chr|chr\s*\(|\[\s*chr)|(?:\w+\.)*Fernet\s*\(|[\w.]+\.decrypt\s*\(|"
        r"(?:bytes|bytearray)\s*\(\s*\[[\d\s,x]{30,}|[\w.]*(?:decompress|unhexlify|b85decode|a85decode|b32decode)\s*\()"
        r"|\beval\s*\(\s*Buffer\.from\((?:(?!Buffer\.from)[^)])*(?:base64|hex)"
        r"|\bfrom\s*\(\s*['\"][A-Za-z0-9+/=]{40,}['\"]\s*,\s*['\"]base64['\"]\s*\)"
        r"|\b(?:python3?|perl|ruby|php|node)\s+-[ce]\s+['\"][^\n]{0,500}(?:b64decode|base64|eval\(|exec\()"
    ),
    "reverse-shell": re.compile(
        r"(?is)\b(?:ba|z|da|k)?sh\s+-i\s*>?&?\s*/dev/(?:tcp|udp)/|(?:>&|&>)\s*/dev/(?:tcp|udp)/[^\s]+\s+0>&1"
        r"|/dev/(?:tcp|udp)/[^\s]+\s+0>&1|\bexec\s+\d+<>\s*\"?/dev/(?:tcp|udp)/[^\n]{0,500}\n?[^\n]{0,500}(?:\bsh\b|\bbash\b|0<&)"
        r"|\bnc(?:at)?\b\s+(?:-\w+\s+)*-e\b|\bmkfifo\b[^\n]{0,500}\bnc\b|\bsocket\.[^\n]{0,500}(?:dup2|subprocess|pty\.spawn)"
        r"|\bpty\.spawn\b|\bsh\s+-i\s*<&|\bnew\s+java\.net\.Socket\b[^\n]{0,500}(?:Runtime|Process)"
        r"|\[aletheore:js-reverse-shell\]"
        r"|\bTCPSocket\.new\b[^\n]{0,500}(?:exec|spawn|popen)|\bnet\.Socket\(\)[^\n]{0,500}\.pipe\([^\n]{0,500}(?:spawn|sh)"
    ),
    "credential-access": re.compile(
        r"(?is)(?:~|\$HOME|/home/\w+|/Users/\w+)?/?\.ssh/(?:id_|authorized_keys)|\.aws/credentials|\.docker/config\.json"
        r"|\.kube/config|\.git-credentials|\.netrc\b|/etc/(?:[\w.-]+/\.\./)*(?:shadow|passwd)\b|\.npmrc\b[^\n]{0,500}(?:cat|read|curl|send)"
        r"|\b(?:GITHUB_TOKEN|NPM_TOKEN|AWS_SECRET_ACCESS_KEY|CI_JOB_TOKEN|ACTIONS_RUNTIME_TOKEN|ACTIONS_ID_TOKEN_REQUEST_TOKEN)\b"
        r"|\b(?:printenv|env)\b\s*\|\s*(?:curl|nc|wget|base64)|process\.env\b[^\n]{0,500}(?:JSON\.stringify|fetch|https?\.)"
        r"|os\.environ\b[^\n]{0,500}(?:requests\.|urlopen|post\()|\bgetenv\b[^\n]{0,500}(?:curl|socket|post)"
    ),
    "exfiltration": re.compile(
        r"(?is)\b(?:curl|wget)\b[^\n]{0,500}(?:\s-d\b|--data|\s-F\b|--upload-file|\s-T\b|--post-data)"
        r"|discord(?:app)?\.com/api/webhooks|hooks\.slack\.com/services|api\.telegram\.org/bot"
        r"|\b(?:pastebin\.com|transfer\.sh|ngrok(?:-free)?\.(?:io|app|dev)|webhook\.site|requestbin|pipedream\.net"
        r"|interact\.sh|oast\.(?:pro|live|site|online|fun|me)|burpcollaborator\.net|dnslog\.cn|canarytokens\.com)\b"
    ),
    "exfil-endpoint": re.compile(
        r"(?is)discord(?:app)?\.com/api/webhooks/|api\.telegram\.org/bot\d|\bwebhook\.site\b|typedwebhook\.tools\b|[\w-]{1,100}\.oastify\.com\b"
        r"|\b(?:requestbin\.(?:com|net)|[\w-]{1,100}\.pipedream\.net|[\w-]{1,100}\.(?:oast\.(?:pro|live|site|online|fun|me)|interact\.sh)|[\w-]{1,100}\.burpcollaborator\.net"
        r"|[\w-]{1,100}\.dnslog\.cn|[\w-]{1,100}\.canarytokens\.com|[\w-]{1,100}\.ngrok(?:-free)?\.(?:io|app|dev))\b"
        r"|\b(?:grabify\.link|iplogger\.(?:org|com|ru)|2no\.co|yip\.su|blasze\.com|ps3cfw\.com|leakix\.net)/"
        r"|(?:curl|wget|requests\.(?:get|post)|urlopen)\b[^\n]{0,500}\$\(\s*(?:whoami|hostname|id|uname)\b"
        r"|\$\(\s*(?:hostname|whoami|id|pwd|uname)\b[^)\n]{0,40}[;&|]+\s*(?:hostname|whoami|id|pwd|uname)\b"
    ),
    "install-script-behavior": re.compile(r"\[aletheore:(?:install-time-exfil|obfuscated-script|js-reverse-shell)\]"),
    "persistence": re.compile(
        r"(?is)\bcrontab\b|\blaunchctl\s+(?:load|bootstrap)|\bsystemctl\s+(?:enable|--user\s+enable)"
        r"|(?:>>|tee\s+-a)\s*~?/?[^\s]*\.(?:bashrc|zshrc|profile|bash_profile)|\bauthorized_keys\b|/etc/cron"
        r"|\bschtasks\b[^\n]{0,500}/create|\breg\s+add\b[^\n]{0,500}\\Run\b|\bLaunchAgents\b|\bLaunchDaemons\b"
    ),
    "obfuscation": re.compile(
        r"(?is)[A-Za-z0-9+/]{240,}={0,2}|(?:\\x[0-9a-f]{2}){24,}|String\.fromCharCode\((?:[^),]{0,100},){20}"
        r"|(?:chr\(\d+\)\s*\+\s*){12,}|(?:\\u[0-9a-f]{4}){20,}|\$\{[^}]{0,3}\}\s*(?:\$\{[^}]{0,3}\}\s*){12,}"
    ),
}
# Signatures that alone make a hook worth a reviewer's attention (a lone "exfiltration" URL or an
# "obfuscation" blob is weaker evidence than the others).
_STRONG = {"download-and-run", "decode-and-run", "reverse-shell", "persistence", "exfil-endpoint", "install-script-behavior"}


_PADDING_RUN = re.compile(r"(?<![ \t])[ \t]{8,}+")


@lru_cache(maxsize=64)
def _signatures_cached(text: str) -> tuple[str, ...]:
    text = _PADDING_RUN.sub(" ", text)  # padding must not push the parts of a command out of reach
    return tuple(name for name, pattern in _SIGNATURES.items() if pattern.search(text))


def payload_signatures(text: str) -> list[str]:
    return list(_signatures_cached(text))


# --- finding assembly ---------------------------------------------------------------------------------------

Hit = tuple[int, str, str, str]  # line, rule suffix, message, command text for payload analysis


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, max(index, 0)) + 1


def _first(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
    return pattern.search(text)


_CAPPED: ContextVar[bool] = ContextVar("build_hook_matches_capped", default=False)


def _hits_for_all(pattern: re.Pattern[str], text: str, limit: int = 500) -> list[re.Match[str]]:
    found = []
    for match in pattern.finditer(text):
        if len(found) >= limit:
            _CAPPED.set(True)
            break
        found.append(match)
    return found


def _context(text: str, match: re.Match[str], lines: int = 3) -> str:
    start = text.rfind("\n", 0, match.start()) + 1
    end = match.end()
    for _ in range(lines):
        nxt = text.find("\n", end)
        if nxt < 0:
            end = len(text)
            break
        end = nxt + 1
    return text[start:end]


def _make_finding(path: str, line: int, language: str, rule: str, message: str, command_text: str) -> dict:
    signatures = payload_signatures(command_text)
    strong = [name for name in signatures if name in _STRONG]
    if len(signatures) >= 2 and strong:
        confidence, severity = "HIGH", "critical"
    elif strong or len(signatures) >= 2:
        confidence, severity = "MEDIUM", "major"
    else:
        confidence, severity = "LOW", "minor"
    suspicious = confidence != "LOW"
    detail = f" Payload signatures matched: {', '.join(signatures)}." if signatures else ""
    return {
        "tool": "build_hooks",
        "rule_id": f"build-hook-{language}-{rule}",
        "severity": severity,
        "type": "security",
        "category": "supply-chain",
        "confidence": confidence,
        "cwe": "CWE-506" if suspicious else "CWE-829",
        "path": path,
        "line": line,
        "message": message + detail,
        "hint": not suspicious,
        "payload_signatures": signatures,
        "fix": "Review what this runs and when; remove it or replace it with a pinned, reviewed step.",
    }


_CONFIDENCE_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


# --- per-format detectors -----------------------------------------------------------------------------------

_PY_EXEC = re.compile(
    r"\b(?:os\.system|os\.popen|os\.exec\w*|os\.spawn\w*|subprocess\.\w+|commands\.getoutput|pty\.spawn|"
    r"urllib\.request\.urlopen|urlopen|requests\.(?:get|post)|socket\.socket|ctypes\.CDLL|exec|eval|__import__|"
    r"compile)\s*\("
)
_NPM_LIFECYCLE = {
    "preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare",
    "prepack", "postpack", "preuninstall", "uninstall", "postuninstall", "dependencies",
}



_PY_IDENTITY = re.compile(
    r"getpass\.getuser\s*\(|socket\.gethostname\s*\(|platform\.node\s*\(|os\.getlogin\s*\(|\bwhoami\b|getmac|uuid\.getnode\s*\("
    r"|os\.environ(?:\.get\s*\(|\s*\[)\s*['\"](?:USER|USERNAME|LOGNAME|COMPUTERNAME|HOSTNAME)['\"]|\.ssh\b|\.aws\b|\.netrc\b|/etc/passwd"
    r"|dict\s*\(\s*os\.environ\s*\)|json\.dumps\s*\(\s*dict\s*\(\s*os\.environ|\bgetpass\b"
)
_PY_NETWORK = re.compile(
    r"requests\.(?:get|post|put)\s*\(|urlopen\s*\(|urllib\.request|http\.client|httpx\.|aiohttp|smtplib|ftplib|socket\.(?:socket|create_connection)\s*\(|\.connect\s*\(\s*\("
    r"|dns\.resolver|Webhook\b|\.sendall?\s*\("
)


def _py_behavior_markers(text: str) -> str:
    head = text[:400_000]
    if _PY_IDENTITY.search(head) and _PY_NETWORK.search(head):
        return "[aletheore:install-time-exfil]"
    return ""


def _python_setup(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(_PY_EXEC, text):
        hits.append((_line_of(text, match.start()), "setup-exec", "setup.py runs code while the package is installed or built", _context(text, match)))
    marker = _py_behavior_markers(text)
    if marker:
        match = _PY_IDENTITY.search(text)
        hits.append((_line_of(text, match.start()) if match else 1, "setup-exfil", "setup.py gathers host identity and sends data over the network while the package installs", marker))
    if not hits:
        strong = [name for name in payload_signatures(text) if name in _STRONG]
        if strong:
            match = next((m for m in (_SIGNATURES[name].search(text) for name in strong) if m), None)
            if match:
                hits.append((_line_of(text, match.start()), "setup-exec", "setup.py contains a payload pattern and runs while the package is installed or built", _context(text, match)))
    if not hits and re.search(r"\bcmdclass\b", text):
        match = re.search(r"\bcmdclass\b", text)
        hits.append((_line_of(text, match.start()), "setup-cmdclass", "setup.py overrides install commands (cmdclass)", _context(text, match)))
    return hits


def _python_module_level(path: str, text: str) -> list[Hit]:
    """conftest.py, sitecustomize.py, usercustomize.py: module-level calls run on import (pytest, interpreter start)."""
    import ast

    hits: list[Hit] = []
    text = text.replace("\r\n", "\n").replace("\r", "\n")  # ast counts a bare \r as a line end
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        match = _PY_EXEC.search(text)
        return [(_line_of(text, match.start()), "unparseable-exec", "unparseable Python file contains execution calls and runs on import", _context(text, match))] if match else []
    lines = [line.encode("utf-8") for line in text.split("\n")]  # AST columns are UTF-8 byte offsets

    def source_of(node) -> str:
        chunk = lines[node.lineno - 1:node.end_lineno]
        chunk[-1] = chunk[-1][:node.end_col_offset]
        chunk[0] = chunk[0][node.col_offset:]
        return b"\n".join(chunk).decode("utf-8", "replace")

    def on_import(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield from [*node.decorator_list, *node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]
            elif isinstance(node, ast.ClassDef):
                yield from [*node.decorator_list, *node.bases]
                yield from on_import(node.body)
            elif not isinstance(node, (ast.Import, ast.ImportFrom)):
                yield node

    for node in on_import(tree.body):
        segment = source_of(node)
        if _PY_EXEC.search(segment):
            hits.append((node.lineno, "import-time-exec", f"{Path(path).name} executes code at import time", segment[:4000]))
    return hits


def _pth(path: str, text: str) -> list[Hit]:
    return [
        (number, "pth-import", "A .pth file line starting with `import` runs when the interpreter starts", line)
        for number, line in enumerate(text.split("\n"), start=1) if re.match(r"\s*import\b", line)
    ]


def _pyproject(path: str, text: str) -> list[Hit]:
    if tomllib is None:
        return []
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError):
        return []
    build = data.get("build-system") if isinstance(data, dict) else None
    if isinstance(build, dict) and build.get("backend-path"):
        match = re.search(r"backend-path", text)
        line = _line_of(text, match.start()) if match else 1
        return [(line, "in-tree-backend", "pyproject uses an in-tree build backend (backend-path), which executes repository code during build", json.dumps(build, default=str))]
    return []



_JS_IDENTITY = re.compile(
    r"os\.hostname\s*\(|os\.userInfo\s*\(|os\.networkInterfaces\s*\(|\bwhoami\b|/etc/passwd|\.ssh\b|\.npmrc\b|\bgetmac\b|ifconfig"
    r"|JSON\.stringify\s*\(\s*process\.env\s*\)|Object\.(?:entries|keys|assign)\s*\(\s*(?:\{\}\s*,\s*)?process\.env\s*\)|\.\.\.\s*process\.env\b"
)
_JS_NETWORK = re.compile(r"https?\.(?:request|get)\s*\(|\bfetch\s*\(|\baxios\b|dns\.(?:resolve\w*|lookup)\s*\(|net\.(?:connect|createConnection)\s*\(|XMLHttpRequest|\.post\s*\(|require\(['\"](?:https?|dns|net|request|node-fetch|got)['\"]\)")
_JS_SPAWN = re.compile(r"child_process|\bexecSync\s*\(|\bspawnSync\s*\(|\bexec\s*\(|\bspawn\s*\(")
_JS_WRITE_OR_EVAL = re.compile(r"writeFile(?:Sync)?\s*\(|chmod|\beval\s*\(|new\s+Function\s*\(")
_JS_HEX_REQUIRE = re.compile(r"Buffer\.from\(\s*['\"][0-9a-fA-F]{4,}['\"]\s*,\s*['\"]hex['\"]\s*\)\s*\.toString\(")
_JS_NET_REQUIRE = re.compile(r"require\(['\"]net['\"]\)")
_JS_CONNECT_CALL = re.compile(r"\.connect\s*\(")
_JS_NET_SOCKET = re.compile(r"new\s+net\.Socket\s*\(")
_JS_SHELL_SPAWN = re.compile(r"spawn\s*\(\s*['\"](?:/bin/)?(?:sh|bash|zsh|cmd(?:\.exe)?|powershell)['\"]")
_JS_OBFUSCATOR = re.compile(r"_0x[0-9a-f]{4,6}")
_RUN_SCRIPT = re.compile(r"^\s*(?:npm|yarn|pnpm)\s+(?:run(?:-script)?\s+)?([\w:.-]+)\s*$")
_RUN_FILE = re.compile(r"(?:^|[;&|(]\s*|\s)(?:node(?:js)?|sh|bash|zsh|python3?|ruby|perl|php)\s+(?:-[-\w]+(?:=\S+)?\s+)*(['\"]?)([^\s'\"|&;<>$`]+\.(?:c?m?js|ts|sh|py|rb|pl|php))\1")
_RUN_EXEC = re.compile(r"(?:^|[;&|(]\s*)(?:\./)([^\s'\"|&;<>$`]+)")


def _has_js_reverse_shell(text: str) -> bool:
    if not _JS_SHELL_SPAWN.search(text):
        return False
    if _JS_NET_SOCKET.search(text):
        return True

    # Each whitespace run follows a fixed token. Walk both match streams forward
    # so dense requires do not rescan the same 4,000-character gap.
    connections = _JS_CONNECT_CALL.finditer(text)
    connection = next(connections, None)
    for required in _JS_NET_REQUIRE.finditer(text):
        while connection is not None and connection.start() < required.end():
            connection = next(connections, None)
        if connection is None:
            return False
        if connection.start() - required.end() <= 4000:
            return True
    return False


def _script_behavior_markers(text: str) -> str:
    """Marker lines for what an install-time script does, so the ordinary signature pass can score it. Needs two independent behaviours."""
    head = text[:400_000]
    markers = []
    if _JS_IDENTITY.search(head) and _JS_NETWORK.search(head):
        markers.append("[aletheore:install-time-exfil]")
    if len(_JS_OBFUSCATOR.findall(head)) >= 25 or len(_JS_HEX_REQUIRE.findall(head)) >= 3:
        markers.append("[aletheore:obfuscated-script]")
    if _has_js_reverse_shell(head):
        markers.append("[aletheore:js-reverse-shell]")
    return "\n".join(markers)


def _package_json(path: str, text: str) -> list[Hit]:
    text = text.removeprefix("\ufeff")  # npm accepts a byte order mark, json does not
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return []
    hits: list[Hit] = []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if isinstance(scripts, dict):
        for name, command in scripts.items():
            if name in _NPM_LIFECYCLE and isinstance(command, str):
                match = re.search(re.escape(json.dumps(name)), text)
                expanded = command
                seen_scripts = {name}
                nested = _RUN_SCRIPT.match(command)
                for _ in range(3):  # `npm run x` runs scripts.x; follow it a few levels
                    if not nested or nested.group(1) in seen_scripts or not isinstance(scripts.get(nested.group(1)), str):
                        break
                    seen_scripts.add(nested.group(1))
                    expanded += "\n" + scripts[nested.group(1)]
                    nested = _RUN_SCRIPT.match(scripts[nested.group(1)])
                expanded += "\n" + _script_behavior_markers(expanded)
                hits.append((_line_of(text, match.start()) if match else 1, f"lifecycle-{name}", f"package.json runs `{name}` script during install", expanded))
    if isinstance(data, dict) and data.get("gypfile") is True:
        hits.append((1, "gypfile", "package.json declares gypfile: node-gyp builds native code on install", "gypfile"))
    return hits


def _rc_registry(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for number, line in enumerate(text.split("\n"), start=1):
        stripped = line.strip()
        if Path(path).name.lower() == ".yarnrc" and re.match(r'"?yarn-path"?[ \t]+\S', stripped):
            hits.append((number, "yarn-path", "yarnPath runs a repository file as the package manager", stripped))
            continue
        if stripped.startswith(("#", ";")) or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key, value = key.strip().lower(), value.strip().strip("\"'")
        if key.endswith("registry") and re.match(r"https?://", value):
            host = re.sub(r"^https?://([^/:]+).*", r"\1", value).lower()
            if host not in _TRUSTED_REGISTRIES:
                hits.append((number, "custom-registry", f"{Path(path).name} redirects package installs to {host}", stripped))
        elif key in {"script-shell", "node-options", "scripts-prepend-node-path", "onload-script", "init-module"}:
            hits.append((number, f"npmrc-{key}", f"{Path(path).name} sets `{key}`, which changes what install scripts execute", stripped))
        elif key == "ignore-scripts" and value.lower() == "false":
            hits.append((number, "ignore-scripts-false", "ignore-scripts=false re-enables dependency install scripts", stripped))
    return hits


def _yarnrc(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if re.match(r"\s*yarnPath\s*:", line):
            hits.append((number, "yarn-path", "yarnPath runs a repository file as the package manager", line))
        elif re.match(r"\s*-\s*(?:path|spec)\s*:", line) and "plugins" in text:
            hits.append((number, "yarn-plugin", "a Yarn plugin runs repository code during install", line))
    return hits


def _any_exec_text(rule: str, message: str, pattern: re.Pattern[str] | None = None) -> Callable[[str, str], list[Hit]]:
    """File whose entire content is executed: report one hit, with the whole text as the payload context."""
    def detect(path: str, text: str) -> list[Hit]:
        if pattern is not None:
            match = pattern.search(text)
            if not match:
                return []
            return [(_line_of(text, match.start()), rule, message, text)]
        return [(1, rule, message, text)]
    return detect


_GO_GENERATE = re.compile(r"^//go:generate\b.*$", re.MULTILINE)
_CGO_FLAGS = re.compile(r"^[ \t]*(?://|\*)?[ \t]*#cgo\s+[^\n]*?(?:LDFLAGS|CFLAGS|CPPFLAGS|CXXFLAGS|pkg-config)\s*:[^\n]*$", re.MULTILINE)


def _go_source(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for match in _hits_for_all(_GO_GENERATE, text):
        hits.append((_line_of(text, match.start()), "go-generate", "//go:generate runs a command when `go generate` is invoked", match.group(0)))
    for match in _hits_for_all(_CGO_FLAGS, text):
        flags = match.group(0)
        if re.search(r"-Wl,|-fplugin|-B\S|-specs|--wrapper|\$\(|`", flags):
            hits.append((_line_of(text, match.start()), "cgo-flags", "cgo flags change the linker or compiler behaviour for this package", flags))
    return hits


def _go_mod(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if re.match(r"\s*(?:replace\s+)?\S+(?:\s+\S+)?\s*=>\s*(?:\.\.?/|/|~)", line) or re.match(r"\s*replace\b.*=>\s*(?:\.\.?/|/)", line):
            hits.append((number, "replace-local", "go.mod replaces a module with a local path", line))
        elif re.match(r"\s*toolchain\s+\S+", line):
            hits.append((number, "toolchain", "go.mod selects a toolchain that `go` may download and run", line))
        elif re.match(r"\s*tool\s+\S+", line):
            hits.append((number, "tool-directive", "go.mod `tool` directive runs a dependency as a build tool", line))
    return hits


def _cargo_config(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    keys = r"(?:runner|rustc-wrapper|rustc-workspace-wrapper|linker|rustdoc|credential-process|build-script-override)"
    for match in _hits_for_all(re.compile(rf"^[ \t]*{keys}[ \t]*=.*$", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "cargo-exec-key", "cargo config sets a program that runs for every build or run", match.group(0)))
    for match in _hits_for_all(re.compile(r"^[ \t]*rustflags[ \t]*=.*(?:link-arg|-Z|plugin|-C\s*linker).*$", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "cargo-rustflags", "cargo rustflags change linking or load plugins for every build", match.group(0)))
    for match in _hits_for_all(re.compile(r"^[ \t]*replace-with[ \t]*=.*$", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "cargo-source-replace", "cargo config redirects the crate registry", match.group(0)))
    return hits


def _cargo_toml(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for match in _hits_for_all(re.compile(r"^[ \t]*proc-macro[ \t]*=[ \t]*true", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "proc-macro", "this crate is a procedural macro: it executes at compile time in every dependent build", match.group(0)))
    for match in _hits_for_all(re.compile(r"^[ \t]*build[ \t]*=[ \t]*\"[^\"]+\"", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "custom-build", "Cargo.toml names a custom build script", match.group(0)))
    for match in _hits_for_all(re.compile(r"^[ \t]*\[patch\.[^\]]+\]", re.MULTILINE), text):
        hits.append((_line_of(text, match.start()), "patch-section", "[patch] overrides a dependency with another source", match.group(0)))
    return hits


_BUILD_RS = re.compile(
    r"\b(?:Command::new|std::process|process::Command|reqwest|ureq|hyper::|TcpStream|UdpSocket|std::net|"
    r"curl|libloading|dlopen|include_bytes!|env::var)\b"
)


def _build_rs(path: str, text: str) -> list[Hit]:
    match = _BUILD_RS.search(text)
    return [(_line_of(text, match.start()) if match else 1, "build-rs", "build.rs runs arbitrary code at compile time", text)]


_MAVEN_EXEC = re.compile(r"exec-maven-plugin|maven-antrun-plugin|gmaven|groovy-maven-plugin|<executable>|<taskdef|<exec\b|<script\b", re.I)


def _pom(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "maven-exec", "pom.xml runs a command or script during the Maven build", _context(text, match, 12))
        for match in _hits_for_all(_MAVEN_EXEC, text)
    ]


def _mvn_config(path: str, text: str) -> list[Hit]:
    name = Path(path).name
    if name == "extensions.xml":
        return [(1, "mvn-extension", ".mvn/extensions.xml loads a Maven core extension that runs on every build", text)]
    if re.search(r"-javaagent|-agentpath|-agentlib|-Xbootclasspath|--add-opens|exec\.executable", text):
        return [(1, "mvn-jvm-config", f".mvn/{name} changes the JVM or plugin behaviour of every build", text)]
    return []


def _wrapper_properties(path: str, text: str) -> list[Hit]:
    hits: list[Hit] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if line.strip().startswith("distributionUrl") or line.strip().startswith("wrapperUrl"):
            url = line.split("=", 1)[-1].strip().replace("\\:", ":")
            host = re.sub(r"^\w+://([^/:]+).*", r"\1", url).lower()
            trusted = _TRUSTED_GRADLE_HOSTS | _TRUSTED_MAVEN_HOSTS
            if host not in trusted:
                hits.append((number, "wrapper-distribution", f"build wrapper downloads its tool from {host or url}", line))
    if "gradle" in path and "distributionSha256Sum" not in text:
        hits.append((1, "wrapper-unchecked", "gradle-wrapper.properties has no distributionSha256Sum, so the downloaded Gradle is not verified", text))
    return hits


_GRADLE_EXEC = re.compile(
    r"\b(?:Exec|commandLine|ProcessBuilder|Runtime\.getRuntime|URL\s*\(|openStream|GroovyShell|ScriptEngine|"
    r"javaexec|project\.exec|providers\.exec)\b"
    r"|\bexec\s*\{|\.execute\s*\(|\.readText\s*\(\s*\)|\bapply\s+from\s*:\s*['\"]https?://|\bevaluate\s*\("
)


def _gradle(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "gradle-exec", "Gradle build script runs a command or fetches code during the build", _context(text, match, 6))
        for match in _hits_for_all(_GRADLE_EXEC, text)
    ]


def _java_buildsrc(path: str, text: str) -> list[Hit]:
    return [(1, "buildsrc", "buildSrc/ code is compiled and run by every Gradle build", text)] if _GRADLE_EXEC.search(text) else []


def _java_processor_service(path: str, text: str) -> list[Hit]:
    return [(1, "annotation-processor", "an annotation processor is registered: it runs inside the Java compiler", text)] if text.strip() else []


_MSBUILD = re.compile(r"<\s*(?:Exec|UsingTask|DownloadFile|WriteLinesToFile|Delete|Copy)\b|<\s*Target\b[^>]*(?:BeforeTargets|AfterTargets|InitialTargets)|InitialTargets\s*=|<\s*Analyzer\b|<\s*Import\s+Project\s*=\s*\"(?:https?:|/|\\\\)", re.I)


def _msbuild(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(_MSBUILD, text):
        hits.append((_line_of(text, match.start()), "msbuild-exec", f"{Path(path).name} runs a command, task or analyzer during the build", _context(text, match, 8)))
    return hits


def _nuget_config(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(re.compile(r"<add\s+key=\"[^\"]*\"\s+value=\"(https?://[^\"]+)\"", re.I), text):
        host = re.sub(r"^https?://([^/:]+).*", r"\1", match.group(1)).lower()
        if host not in _TRUSTED_REGISTRIES:
            hits.append((_line_of(text, match.start()), "nuget-source", f"nuget.config adds a package source at {host}", match.group(0)))
    return hits


def _global_json(path: str, text: str) -> list[Hit]:
    return [(1, "msbuild-sdks", "global.json pins a custom MSBuild SDK, which executes during restore and build", text)] if "msbuild-sdks" in text else []


def _dotnet_tools(path: str, text: str) -> list[Hit]:
    return [(1, "dotnet-tools", "dotnet-tools.json restores local tools that `dotnet tool restore` installs and runs", text)] if '"tools"' in text else []


_COMPOSER_EVENTS = re.compile(r"^(?:pre|post)-(?:install|update|status|package-\w+|autoload-dump|root-package-install|create-project|archive|file-download)-?\w*$|^(?:post-install-cmd|pre-install-cmd|post-update-cmd|pre-update-cmd|post-autoload-dump|pre-autoload-dump)$")


def _composer(path: str, text: str) -> list[Hit]:
    text = text.removeprefix("\ufeff")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return []
    hits: list[Hit] = []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if isinstance(scripts, dict):
        for name, command in scripts.items():
            if _COMPOSER_EVENTS.match(name):
                match = re.search(re.escape(json.dumps(name)), text)
                payload = command if isinstance(command, str) else json.dumps(command)
                hits.append((_line_of(text, match.start()) if match else 1, f"script-{name}", f"composer.json runs `{name}` during install or update", payload))
    if isinstance(data, dict) and data.get("type") == "composer-plugin":
        hits.append((1, "composer-plugin", "composer.json declares a Composer plugin, which runs inside Composer", text))
    return hits


def _php_ini(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "php-prepend", "auto_prepend_file or auto_append_file runs a PHP file around every request", match.group(0))
        for match in _hits_for_all(re.compile(r"(?:auto_prepend_file|auto_append_file)\s*[= ]\s*\S+", re.I), text)
    ]


_RUBY_EXEC = re.compile(
    r"(?m)(?:^|[^\w.])(?:system|exec|spawn|eval|instance_eval|class_eval|open|IO\.popen|Kernel\.(?:system|exec|spawn|open)|"
    r"Open3\.\w+|Net::HTTP|URI\.open|Open-?URI)\s*[\(\s\"']|`[^`\n]+`|%x[\{\(\[]|\bsystem\b|\bFile\.write\b"
)


def _ruby_code(rule: str, message: str) -> Callable[[str, str], list[Hit]]:
    def detect(path: str, text: str) -> list[Hit]:
        return [
            (_line_of(text, match.start()), rule, message, _context(text, match, 4))
            for match in _hits_for_all(_RUBY_EXEC, text)
        ]
    return detect


def _gemspec(path: str, text: str) -> list[Hit]:
    hits = _ruby_code("gemspec-exec", "gemspec runs Ruby code when the gem is built or installed")(path, text)
    for match in _hits_for_all(re.compile(r"\.extensions\s*(?:<<|=|\+=)\s*(?:\[[^\]]*\]|['\"][^\n]+)"), text):
        hits.append((_line_of(text, match.start()), "gemspec-extensions", "gemspec compiles extensions (extconf.rb runs at install)", match.group(0)))
    return hits


def _podspec(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "podspec-prepare", "podspec prepare_command runs a shell command on pod install", _context(text, match, 4))
        for match in _hits_for_all(re.compile(r"prepare_command\s*=|script_phase|:execution_position"), text)
    ]


_SWIFT_EXEC = re.compile(
    r"\b(?:Process\s*\(|NSTask|posix_spawn|system\s*\(|URLSession|FileManager\.default\.(?:createFile|removeItem)|"
    r"\.plugin\s*\(|\.buildTool\s*\(|\.command\s*\(|dlopen|shell\s*\()"
)


def _swift_package(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "package-swift-exec", "Package.swift is Swift code that runs when the package is resolved or built", _context(text, match, 4))
        for match in _hits_for_all(_SWIFT_EXEC, text)
    ]


def _swift_plugin(path: str, text: str) -> list[Hit]:
    return [(1, "swiftpm-plugin", "a SwiftPM plugin runs during build or as a command", text)]


def _pbxproj(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(re.compile(r"shellScript\s*=\s*\"((?:[^\"\\]|\\.)*)\"", re.S), text):
        hits.append((_line_of(text, match.start()), "xcode-run-script", "Xcode project runs a shell script build phase", match.group(1)))
    return hits


_MAKE_EXEC = re.compile(r"\$\((?:shell|eval)\b|\$\{(?:shell|eval)\b|!=|\bexport\s+\w+\s*!=", re.M)


def _make_comment_expansions(line: str) -> str:
    """Keep Make expansions, which run before the shell ignores a recipe comment."""
    kept = [" "] * len(line)
    i = 0
    while True:
        start = line.find("$", i)
        if start < 0 or start + 1 >= len(line):
            break
        i = start + 1
        char = line[i]
        if char == "$":
            i += 1
            continue
        depth = 1 if char in "({" else 0
        closing = ")" if char == "(" else "}"
        i += 1
        while i < len(line) and depth:
            if line[i] == char:
                depth += 1
            elif line[i] == closing:
                depth -= 1
            i += 1
        kept[start:i] = line[start:i]
    return "".join(kept)


def _without_make_recipe_comments(path: str, text: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    if name not in ("makefile", "gnumakefile") and not name.endswith(".mk"):
        return text
    # A # can be data inside a heredoc or a multiline quoted string.
    if ".ONESHELL" in text or "<<" in text:
        return text
    lines = []
    continued = False
    for line in text.split("\n"):
        if not continued and line.startswith("\t") and line.lstrip("\t ").startswith("#"):
            lines.append(_make_comment_expansions(line))
        else:
            lines.append(line)
        continued = line.rstrip("\r").endswith('\\')
    return "\n".join(lines)


def _make(path: str, text: str) -> list[Hit]:
    # Only make's own comments go. A tab-indented recipe line is expanded by make before the shell sees its `#`.
    text = "\n".join("" if line.lstrip(" ").startswith("#") and not line.startswith("#!") else line for line in text.split("\n"))
    hits = []
    scored = _without_make_recipe_comments(path, text)
    for match in _hits_for_all(_MAKE_EXEC, text):
        hits.append((_line_of(text, match.start()), "make-parse-exec", "Makefile runs a shell command while it is parsed, before any target", _context(scored, match, 4)))
    # Recipes run on `make`; only report them when the payload analysis finds something.
    if payload_signatures(scored):
        hits.append((1, "make-recipe", "Makefile recipe matches a payload signature", scored))
    return hits


_CMAKE = re.compile(
    r"(?i)\b(?:execute_process|file\s*\(\s*(?:DOWNLOAD|GET_RUNTIME_DEPENDENCIES)|FetchContent_Declare|ExternalProject_Add|"
    r"add_custom_command|add_custom_target|try_run|include\s*\(\s*\"?https?:|configure_file\s*\([^)]*@ONLY)\b"
)


def _cmake(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "cmake-exec", "CMake runs a command or downloads code at configure or build time", _context(text, match, 6))
        for match in _hits_for_all(_CMAKE, text)
    ]


_MESON = re.compile(r"\b(?:run_command|custom_target|run_target|import\s*\(\s*'(?:python|unstable-external-project)'\s*\)|subproject\s*\()", re.I)


def _meson(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "meson-exec", "meson.build runs a command at configure time", _context(text, match, 4))
        for match in _hits_for_all(_MESON, text)
    ]


_BAZEL = re.compile(r"\b(?:genrule\s*\(|ctx\.actions\.run_shell|ctx\.execute|repository_ctx\.execute|http_archive\s*\(|workspace_status_command|local_repository\s*\(|new_local_repository\s*\()")


def _bazel(path: str, text: str) -> list[Hit]:
    return [
        (_line_of(text, match.start()), "bazel-exec", "Bazel runs a shell command or fetches code during the build", _context(text, match, 8))
        for match in _hits_for_all(_BAZEL, text)
    ]


def _shell_script(path: str, text: str) -> list[Hit]:
    if path.rsplit("/", 1)[-1].lower() in _MAKE_NAMES:
        return []
    text = _without_comments(text)
    return [(1, "shell-script", f"{Path(path).name} is a project setup script (run by build or install steps)", text)] if payload_signatures(text) else []


def _gitmodules(path: str, text: str) -> list[Hit]:
    hits = []
    for number, line in enumerate(text.split("\n"), start=1):
        match = re.match(r"\s*url\s*=\s*(.+?)\s*$", line)
        if not match:
            continue
        url = match.group(1)
        if re.match(r"(?:ext|fd|file)::", url) or url.startswith("-") or re.match(r"file:", url) or "\x00" in url or re.search(r"[;|&`$]\s*\w", url):
            hits.append((number, "gitmodules-transport", "a submodule URL uses a local or command-running git transport", line))
        elif re.match(r"(?:\.\./|/)", url):
            hits.append((number, "gitmodules-local-path", "a submodule URL points at a local path", line))
    return hits


def _envrc(path: str, text: str) -> list[Hit]:
    return [(1, "direnv-envrc", ".envrc is executed by direnv when a developer enters the directory", text)]


def _devcontainer(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(re.compile(r"\"(initializeCommand|onCreateCommand|updateContentCommand|postCreateCommand|postStartCommand|postAttachCommand)\"\s*:\s*(\"(?:[^\"\\]|\\.)*\"|\[[^\]]*\]|\{[^}]*\})", re.S), text):
        name = match.group(1)
        where = "on the host machine" if name == "initializeCommand" else "when the container is created or started"
        hits.append((_line_of(text, match.start()), f"devcontainer-{name}", f"devcontainer runs `{name}` {where}", match.group(2)))
    return hits


def _vscode_tasks(path: str, text: str) -> list[Hit]:
    hits = []
    for match in _hits_for_all(re.compile(r"\"runOn\"\s*:\s*\"folderOpen\""), text):
        hits.append((_line_of(text, match.start()), "vscode-folder-open", "a VS Code task runs automatically when the folder is opened", text))
    return hits


def _precommit(path: str, text: str) -> list[Hit]:
    if re.search(r"^[ \t]*(?:-[ \t]*)?repo[ \t]*:[ \t]*local\b", text, re.M):
        match = re.search(r"^[ \t]*(?:-[ \t]*)?entry[ \t]*:.*$", text, re.M)
        return [(_line_of(text, match.start()) if match else 1, "precommit-local", "a local pre-commit hook runs a command on commit", text)]
    return []


_LEFTHOOK_RUN = re.compile(r"^([ \t]*)(-[ \t]+)?run[ \t]*:[ \t]*(.*)$")


def _lefthook(path: str, text: str) -> list[Hit]:
    lines = text.split("\n")
    hits: list[Hit] = []
    index = 0
    while index < len(lines) and len(hits) < 500:
        match = _LEFTHOOK_RUN.match(lines[index])
        index += 1
        if not match:
            continue
        number, indent = index, len(match.group(1)) + len(match.group(2) or "")
        command = [match.group(3)]
        while index < len(lines) and (not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip(" \t")) > indent):
            command.append(lines[index])
            index += 1
        if command[0].startswith(">"):  # a folded scalar is one line per paragraph
            command = [" ".join(line.strip() for line in command[1:])]
        hits.append((number, "lefthook-run", "a lefthook hook runs a command on a git event", _without_comments("\n".join(command))))
    return hits


def _without_comments(text: str) -> str:
    """Blank out full-line shell comments, keeping line numbers: they never execute."""
    return "\n".join("" if line.lstrip().startswith("#") and not line.startswith("#!") else line for line in text.split("\n"))


def _hook_dir_script(path: str, text: str) -> list[Hit]:
    return [(1, "git-hook-script", f"{path} runs as a git hook when a hook manager installs it", text)]


# --- routing ------------------------------------------------------------------------------------------------
# Three lookup tables instead of one predicate per rule per file: exact lower-case basename, lower-case suffix,
# and (rare) directory-marker rules that only run when the path contains one of their markers.

_NAME_RULES: dict[str, list[tuple[str, Callable[[str, str], list[Hit]]]]] = {}
_SUFFIX_RULES: list[tuple[str, str, Callable[[str, str], list[Hit]]]] = []
_PATH_RULES: list[tuple[tuple[str, ...], Callable[[str], bool], str, Callable[[str, str], list[Hit]]]] = []


def _name(*names: str):
    return ("name", tuple(n.lower() for n in names))


def _glob(*patterns: str):
    """Only two shapes are used: `*.ext` (a suffix) or a plain file name."""
    return ("glob", tuple(p.lower() for p in patterns))


def _path(markers: tuple[str, ...], predicate: Callable[[str], bool]):
    return ("path", markers, predicate)


def _rule(language: str, spec, detector: Callable[[str, str], list[Hit]]) -> None:
    kind = spec[0]
    if kind == "name":
        for name in spec[1]:
            _NAME_RULES.setdefault(name, []).append((language, detector))
    elif kind == "glob":
        for pattern in spec[1]:
            if pattern.startswith("*."):
                _SUFFIX_RULES.append((pattern[1:], language, detector))
            else:
                _NAME_RULES.setdefault(pattern, []).append((language, detector))
    else:
        _PATH_RULES.append((spec[1], spec[2], language, detector))


def _routes(relative: str) -> list[tuple[str, Callable[[str, str], list[Hit]]]]:
    lowered = relative.lower()
    base = lowered.rsplit("/", 1)[-1]
    found = list(_NAME_RULES.get(base, ()))
    for suffix, language, detector in _SUFFIX_RULES:
        if base.endswith(suffix):
            found.append((language, detector))
    for markers, predicate, language, detector in _PATH_RULES:
        if any(marker in lowered for marker in markers) and predicate(relative):
            found.append((language, detector))
    return found


_rule("python", _name("setup.py"), _python_setup)
_rule("python", _name("conftest.py", "sitecustomize.py", "usercustomize.py"), _python_module_level)
_rule("python", _glob("*.pth"), _pth)
_rule("python", _name("pyproject.toml"), _pyproject)
_rule("python", _name("conanfile.py"), _python_setup)
_rule("javascript", _name("package.json"), _package_json)
_rule("javascript", _name(".npmrc", ".yarnrc", ".pnpmrc"), _rc_registry)
_rule("javascript", _name(".yarnrc.yml"), _yarnrc)
_rule("javascript", _name(".pnpmfile.cjs", "pnpmfile.js", ".pnpmfile.mjs"), _any_exec_text("pnpmfile", ".pnpmfile runs on every pnpm install"))
_rule("go", _glob("*.go"), _go_source)
_rule("go", _name("go.mod", "go.work"), _go_mod)
_rule("rust", _name("build.rs"), _build_rs)
_rule("rust", _path((".cargo/",), lambda p: p.rsplit("/", 1)[-1].lower() in {"config", "config.toml"} and "/.cargo/" in "/" + p), _cargo_config)
_rule("rust", _name("cargo.toml"), _cargo_toml)
_rule("java", _name("pom.xml"), _pom)
_rule("java", _path((".mvn/",), lambda p: "/.mvn/" in "/" + p and p.rsplit("/", 1)[-1] in {"extensions.xml", "jvm.config", "maven.config"}), _mvn_config)
_rule("java", _name("maven-wrapper.properties", "gradle-wrapper.properties"), _wrapper_properties)
_rule("java", _glob("*.gradle"), _gradle)
_rule("kotlin", _glob("*.gradle.kts", "*.main.kts"), _gradle)
_rule("java", _path(("buildsrc/",), lambda p: "/buildsrc/" in "/" + p.lower() and p.lower().endswith((".java", ".groovy", ".gradle"))), _java_buildsrc)
_rule("kotlin", _path(("buildsrc/",), lambda p: "/buildsrc/" in "/" + p.lower() and p.lower().endswith((".kt", ".kts"))), _java_buildsrc)
_rule("java", _path(("meta-inf/services/",), lambda p: p.lower().endswith("meta-inf/services/javax.annotation.processing.processor")), _java_processor_service)
_rule("csharp", _glob("*.csproj", "*.vbproj", "*.fsproj", "*.props", "*.targets", "*.proj", "*.msbuildproj"), _msbuild)
_rule("csharp", _name("nuget.config"), _nuget_config)
_rule("csharp", _name("global.json"), _global_json)
_rule("csharp", _path((".config/",), lambda p: p.lower().endswith(".config/dotnet-tools.json")), _dotnet_tools)
_rule("php", _name("composer.json"), _composer)
_rule("php", _name(".user.ini", ".htaccess", "php.ini"), _php_ini)
_rule("ruby", _name("gemfile", "rakefile", "extconf.rb", "mkrf_conf.rb", "podfile", "fastfile", "appfile", "dangerfile"), _ruby_code("ruby-build-exec", "this Ruby build file runs commands when it is loaded"))
_rule("ruby", _glob("*.gemspec"), _gemspec)
_rule("ruby", _glob("*.rake"), _ruby_code("rake-exec", "this rake file runs commands when it is loaded"))
_rule("swift", _glob("*.podspec"), _podspec)
_rule("swift", _name("package.swift"), _swift_package)
_rule("swift", _path(("plugins/",), lambda p: "/plugins/" in "/" + p.lower() and p.lower().endswith(".swift")), _swift_plugin)
_rule("swift", _name("project.pbxproj"), _pbxproj)
_MAKE_NAMES = ("makefile", "gnumakefile", "configure", "configure.ac", "autogen.sh", "bootstrap", "bootstrap.sh", "install.sh", "setup.sh", "build.sh", "postinstall.sh")
_rule("c", _name(*_MAKE_NAMES), _make)
_rule("c", _glob("*.mk"), _make)
_rule("c", _name("cmakelists.txt"), _cmake)
_rule("c", _glob("*.cmake"), _cmake)
_rule("c", _name("meson.build"), _meson)
_rule("c", _name("build", "build.bazel", "workspace", "workspace.bazel", ".bazelrc", "module.bazel"), _bazel)
_rule("c", _glob("*.bzl"), _bazel)
_rule("repo", _name(".gitmodules"), _gitmodules)
_rule("repo", _name(".envrc"), _envrc)
_rule("repo", _path((".devcontainer",), lambda p: p.endswith((".devcontainer/devcontainer.json", ".devcontainer.json"))), _devcontainer)
_rule("repo", _path((".vscode/",), lambda p: p.endswith(".vscode/tasks.json")), _vscode_tasks)
_rule("repo", _name(".pre-commit-config.yaml"), _precommit)
_rule("repo", _name("lefthook.yml", "lefthook.yaml"), _lefthook)
_rule("repo", _path((".husky/",), lambda p: "/.husky/" in "/" + p and not p.endswith("/_") and "/_/" not in p), _hook_dir_script)
_rule("repo", _glob("*.sh", "*.bash"), _shell_script)


def _read(path: Path) -> tuple[str | None, bool]:
    """(text, was_truncated). Files over the cap are read head + tail and reported as oversized."""
    try:
        size = path.stat().st_size
    except OSError:
        return None, False
    if size <= _MAX_TEXT_BYTES:
        return read_text_or_none(path, encoding="utf-8", errors="replace", max_bytes=_MAX_TEXT_BYTES), False
    try:
        with path.open("rb") as handle:
            head = handle.read(_MAX_TEXT_BYTES)
            handle.seek(max(size - _TAIL_BYTES, _MAX_TEXT_BYTES))
            tail = handle.read(_TAIL_BYTES)
    except OSError:
        record_unreadable(path, "build hook scan could not read the file")
        return None, False
    return head.decode("utf-8", errors="replace") + "\n" + tail.decode("utf-8", errors="replace"), True


_DEPENDENCY_DIR_LIMIT = 25
_DEPENDENCY_FILE_LIMIT = 20_000


def _dependency_files(directory: Path, relative_dir: str, notes: list[str] | None = None) -> list[tuple[str, Path]]:
    """Files inside a committed dependency tree that run code at install or interpreter start.

    node_modules and virtualenvs are skipped by the main walk because they are huge, but a committed package.json
    lifecycle script or a .pth file executes just the same, so the few files that matter are read directly.
    """
    found: list[tuple[str, Path]] = []
    name = directory.name
    try:
        if name == "node_modules":
            trees = [directory]
            while trees:
                tree = trees.pop(0)
                for entry in sorted(os.scandir(tree), key=lambda e: e.name):
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    packages = [entry]
                    if entry.name.startswith("@"):
                        packages = [e for e in sorted(os.scandir(entry.path), key=lambda e: e.name) if e.is_dir(follow_symlinks=False)]
                    for package in packages:
                        manifest = Path(package.path) / "package.json"
                        if manifest.is_file() and not manifest.is_symlink():
                            found.append((f"{relative_dir}/{os.path.relpath(manifest, directory)}".replace(os.sep, "/"), manifest))
                        if len(found) >= _DEPENDENCY_FILE_LIMIT:
                            return found
                        nested = Path(package.path) / "node_modules"
                        if nested.is_dir() and not nested.is_symlink():
                            trees.append(nested)
        else:  # a virtual environment, with the POSIX or the Windows layout
            seen: set[tuple[str, Path]] = set()
            for site in [*directory.glob("lib*/python*/site-packages"), *directory.glob("Lib/site-packages")]:
                for pattern in ("*.pth", "sitecustomize.py", "usercustomize.py"):
                    for target in sorted(site.glob(pattern)):
                        entry = (f"{relative_dir}/{os.path.relpath(target, directory)}".replace(os.sep, "/"), target)
                        if target.is_symlink() or not target.is_file():  # first: resolving a link loop raises on Python 3.11
                            continue
                        inside = target.resolve().is_relative_to(directory.resolve())  # no symlinked parent leading out
                        if not inside or entry in seen:
                            continue
                        if len(found) >= _DEPENDENCY_FILE_LIMIT:
                            if notes is not None:
                                notes.append(f"build_hooks: only the first {_DEPENDENCY_FILE_LIMIT} startup files in {relative_dir} were examined")
                            return found
                        seen.add(entry)
                        found.append(entry)
    except OSError:
        record_unreadable(directory, "build hook scan could not list the dependency directory")
    return found


def _followed_script_text(root: Path, package_json_relative: str, command: str) -> str:
    """Behaviour markers plus the text of the local file an install command runs (never outside the repository, never a symlink)."""
    out: list[str] = []
    base = (root / package_json_relative).parent
    for pattern in (_RUN_FILE, _RUN_EXEC):
        for match in list(pattern.finditer(command))[:3]:
            target_name = match.group(2) if pattern is _RUN_FILE else match.group(1)
            try:
                target = (base / target_name).resolve()
                if not target.is_relative_to(root) or (base / target_name).is_symlink() or not target.is_file() or target.stat().st_size > 8_000_000:
                    continue
                with open(target, "rb") as handle:
                    content = handle.read(400_000).decode("utf-8", "replace")
            except (OSError, ValueError, RuntimeError):  # RuntimeError: a link loop on 3.11
                continue
            markers = _script_behavior_markers(content)
            out.append(f"\n# followed {target_name}\n{markers}\n{content[:100_000]}")
    return "".join(out)


def check_build_hooks(repo_path: Path) -> dict:
    root = Path(repo_path).resolve()
    root_text = str(root)
    findings: list[dict] = []
    seen: set[tuple] = set()
    files_seen = 0
    truncated = False
    dependency_dirs: list[tuple[str, Path]] = []
    dependency_dirs_dropped = 0
    notes: list[str] = []

    def scan_file(relative: str, name: str, path: Path) -> None:
        routes = _routes(relative)
        if not routes:
            return
        text, oversized = _read(path)
        if text is None:
            return
        if oversized:
            notes.append(f"build_hooks: only the start and end of {relative} were examined (it is over the size limit)")
        if oversized and not relative.lower().endswith((".go", ".sh", ".bash")):
            findings.append({
                "tool": "build_hooks", "rule_id": "build-hook-oversized-file", "severity": "major", "type": "security",
                "category": "supply-chain", "confidence": "MEDIUM", "cwe": "CWE-1050", "path": relative, "line": 1,
                "message": f"{name} is over {_MAX_TEXT_BYTES // 1024 // 1024} MB; padding a build file can hide commands from review. "
                           "The start and end were scanned.",
                "hint": False, "payload_signatures": [],
                "fix": "Split or shrink the file, or confirm why it is this large.",
            })
        for language, detector in routes:
            _CAPPED.set(False)
            try:
                hits = detector(relative, text)
            except (RecursionError, MemoryError):
                record_unreadable(path, "build hook detector exceeded its resource bounds")
                findings.append(_make_finding(relative, 1, language, "detector-limit",
                                              "file defeated the build-hook detector (nesting or size); treat as hostile", "base64 -d | sh"))
                continue
            if language == "javascript" and relative.endswith("package.json"):
                hits = [(line, rule, message, command_text + _followed_script_text(root, relative, command_text) if rule.startswith("lifecycle-") else command_text)
                        for line, rule, message, command_text in hits]
            scored = []
            for line, rule, message, command_text in hits:
                key = (relative, line, language, rule)
                if key in seen:
                    continue
                seen.add(key)
                scored.append(_make_finding(relative, line, language, rule, message, command_text))
            scored.sort(key=lambda finding: _CONFIDENCE_ORDER[finding["confidence"]])  # the cap keeps the strongest
            findings.extend(scored[:20])
            if _CAPPED.get():
                notes.append(f"build_hooks: only the first 500 matches in {relative} were examined one by one")
                whole = _make_finding(relative, 1, language, "match-limit",
                                      f"{name} has more build steps than are examined one by one; its whole text was checked", text)
                if whole["confidence"] != "LOW":
                    findings.append(whole)

    for current, dirs, names in os.walk(root, followlinks=False):
        prefix = "" if current == root_text else current[len(root_text) + 1:].replace(os.sep, "/") + "/"
        for skipped in dirs:
            if skipped not in {"node_modules", ".venv", "venv"}:
                continue
            if len(dependency_dirs) < _DEPENDENCY_DIR_LIMIT:
                dependency_dirs.append(((prefix + skipped), Path(current) / skipped))
            else:
                dependency_dirs_dropped += 1
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(names):
            relative = prefix + name
            if not _routes(relative):
                continue
            path = Path(current) / name
            if path.is_symlink():
                continue
            files_seen += 1
            if files_seen > _MAX_FILES:
                truncated = True
                break
            scan_file(relative, name, path)
        else:
            continue
        break
    for relative_dir, directory in dependency_dirs:
        if directory.is_symlink():
            continue
        for relative, path in _dependency_files(directory, relative_dir, notes):
            files_seen += 1
            scan_file(relative, path.name, path)
    result = {"checked": True, "reason": None, "findings": findings, "files_scanned": files_seen}
    if truncated:
        notes.append(f"build_hooks: stopped after {_MAX_FILES} candidate files")
    if dependency_dirs_dropped:
        notes.append(f"build_hooks: {dependency_dirs_dropped} dependency directories past the first {_DEPENDENCY_DIR_LIMIT} were not examined")
    if notes:
        result["tools_skipped"] = notes
    return result
