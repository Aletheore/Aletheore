"""Run an indexer in an operating-system sandbox: no network, writes only to a scratch folder, no reading of credentials.

Indexers read, and some run, code from the repository being scanned (a Rust build script, an MSBuild target, a Python
environment, a compiler plugin). That code is written by whoever wrote the repository, which may be a pull request author.
The sandbox does not make the code trustworthy; it takes away what a hostile build could do with its trust:

  * no network, so nothing can be sent anywhere and nothing can be downloaded;
  * writes only inside the scratch folder and the output folder, so the working tree, the home folder, shell start-up
    files and Aletheore's own tool cache cannot be changed;
  * no reading of the usual places credentials live (SSH, cloud, token and password files).

Reads of the rest of the machine stay allowed (a compiler needs its toolchain). Because the network is off, a project
whose build needs a dependency that was never fetched fails and falls back to Aletheore's own analysis: this is a
deliberate choice, not a bug. macOS uses the system's Seatbelt, Linux uses bubblewrap when it is installed and permitted.
Windows and any machine where neither works have no sandbox, and `detect()` says so: callers must then treat the
indexer as running unsandboxed code. ALETHEORE_NO_SANDBOX=1 turns it off.
"""
from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - a fixed self-test command
import sys
from pathlib import Path

# Folders (relative to the home folder) and files a sandboxed tool may not read.
_SECRET_HOME_PATHS = (".ssh", ".aws", ".azure", ".config/gcloud", ".config/gh", ".gnupg", ".netrc", ".docker/config.json",
                      ".kube", ".npmrc", ".pypirc", ".git-credentials", ".config/git/credentials", ".claude", ".codex",
                      ".aletheore/exact-edges-consent.json", "Library/Keychains", "Library/Application Support/Google/Chrome",
                      ".mozilla", ".cargo/credentials.toml", ".cargo/credentials", ".gem/credentials", ".config/pip",
                      ".terraform.d/credentials.tfrc.json", ".nuget/NuGet/NuGet.Config")


def _sbpl_string(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _profile(writable: list[Path], home: Path) -> str:
    deny_read = [home / p for p in _SECRET_HOME_PATHS]
    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process-exec)",
        "(allow process-fork)",
        "(allow signal (target self))",
        "(allow sysctl-read)",
        "(allow mach-lookup)",
        "(allow ipc-posix-shm)",
        "(allow file-read*)",
        "(allow file-write* (literal \"/dev/null\") (literal \"/dev/dtracehelper\") (literal \"/dev/tty\"))",
        "(deny network*)",
    ]
    for path in writable:
        lines.append(f"(allow file-write* (subpath {_sbpl_string(os.path.realpath(path))}))")
    for path in deny_read:
        real = os.path.realpath(path)
        lines.append(f"(deny file-read* (subpath {_sbpl_string(real)}))")
        lines.append(f"(deny file-write* (subpath {_sbpl_string(real)}))")
    return "\n".join(lines)


def _bwrap_args(bwrap: str, writable: list[Path], home: Path) -> list[str]:
    args = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",  # nosec B108 - a private tmpfs inside the sandbox, not a host path
            "--unshare-net", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session"]
    for path in writable:
        real = str(Path(os.path.realpath(path)))
        args += ["--bind", real, real]
    for rel in _SECRET_HOME_PATHS:
        target = Path(os.path.realpath(home / rel))
        if target.is_dir():
            args += ["--tmpfs", str(target)]
        elif target.is_file():
            args += ["--ro-bind", "/dev/null", str(target)]
    return args


def _self_test(prefix: list[str]) -> bool:
    try:
        done = subprocess.run([*prefix, "/usr/bin/true" if Path("/usr/bin/true").exists() else "/bin/true"],  # nosec B603
                              capture_output=True, timeout=20, check=False)
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _windows_self_test() -> bool:
    """The container must actually start a process, which needs Windows 8 or later and a local, ACL-capable drive."""
    try:
        import tempfile

        from . import sandbox_windows as win

        sid = win.container_sid()
        with tempfile.TemporaryDirectory(prefix="aletheore-sbx-") as tmp:
            win.grant(Path(tmp), sid, write=True)
            done = win.run([os.environ.get("COMSPEC", "cmd.exe"), "/c", "exit", "0"], Path(tmp), {"SystemRoot": os.environ.get("SystemRoot", "C:\\Windows")}, 30, sid)
            return done.returncode == 0
    except Exception:  # noqa: BLE001 - any failure means "no sandbox here", never a crash
        return False


def kind() -> str | None:
    """"seatbelt", "bwrap" or None. Checked once: the sandbox must actually run, not only exist."""
    if os.environ.get("ALETHEORE_NO_SANDBOX"):
        return None
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
        return "seatbelt" if _self_test(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)"]) else None
    if sys.platform == "win32":
        return "appcontainer" if _windows_self_test() else None
    if sys.platform.startswith("linux"):
        bwrap = shutil.which("bwrap")
        if bwrap and _self_test([bwrap, "--ro-bind", "/", "/", "--unshare-net", "--die-with-parent"]):
            return "bwrap"
    return None


_cached: list = []


def available() -> str | None:
    if os.environ.get("ALETHEORE_NO_SANDBOX"):
        return None
    if not _cached:
        _cached.append(kind())
    return _cached[0]


def wrap(argv: list[str], writable: list[Path], home: Path | None = None) -> list[str]:
    """`argv` run under the sandbox, which may write only below `writable`. Raises RuntimeError when none is available."""
    which = available()
    home = home or Path.home()
    if which == "seatbelt":
        return ["/usr/bin/sandbox-exec", "-p", _profile(writable, home), *argv]
    if which == "bwrap":
        return [*_bwrap_args(shutil.which("bwrap") or "bwrap", writable, home), "--", *argv]
    raise RuntimeError("no sandbox is available on this machine")


def make_runner(base, writable: list[Path], readable: list[Path] | None = None):
    """A drop-in for subprocess.run that runs everything inside the sandbox, which may write only below `writable`.
    `readable` lists folders outside those that the tool must still read (its own install, on Windows)."""
    which = available()
    if which in ("seatbelt", "bwrap"):
        return lambda argv, **kw: base(wrap(list(argv), writable), **kw)
    if which == "appcontainer":
        from . import sandbox_windows as win

        sid = win.container_sid()
        for path in writable:
            win.grant(path, sid, write=True)
        for path in readable or []:
            if path.exists():
                win.grant(path, sid, write=False)

        def run(argv, cwd=None, env=None, timeout=None, **_ignored):
            return win.run(list(argv), Path(cwd or "."), dict(env or os.environ), timeout, sid)

        return run
    raise RuntimeError("no sandbox is available on this machine")


def sandbox_env(env: dict, scratch: Path) -> dict:
    """The environment for a sandboxed run: temp, build output and package caches point into the scratch folder, because
    that is the only place the tool can write, and nothing may try the network."""
    out = dict(env)
    scratch_s = str(scratch)
    out.update({
        "TMPDIR": scratch_s, "TEMP": scratch_s, "TMP": scratch_s, "HOME": scratch_s,
        "CARGO_TARGET_DIR": str(scratch / "cargo-target"), "CARGO_HOME": str(scratch / "cargo-home"),
        "CARGO_NET_OFFLINE": "true", "RUSTUP_HOME": env.get("RUSTUP_HOME", str(scratch / "rustup")),
        "DOTNET_CLI_HOME": scratch_s, "NUGET_PACKAGES": str(scratch / "nuget"), "DOTNET_NOLOGO": "1",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1", "GOCACHE": str(scratch / "go-cache"), "GOFLAGS": "-mod=mod",
        "GOPATH": str(scratch / "go"), "GOPROXY": "off", "GOTOOLCHAIN": "local", "npm_config_cache": str(scratch / "npm"),
        "XDG_CACHE_HOME": str(scratch / "cache"), "PIP_NO_INDEX": "1", "BUNDLE_APP_CONFIG": str(scratch / "bundle"),
    })
    return out
