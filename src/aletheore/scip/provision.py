"""Fetch the pinned exact-edge tools Aletheore ships, once, and keep them under the user's home folder.

Every tool is pinned to one version and one SHA-256 (npm tools to a lockfile that carries per-package integrity
hashes). Nothing is run unless its bytes match the pin. The files are downloaded from the tool's own release page on
first use; they hold no information about the user's repository. Set ALETHEORE_NO_INDEXER_DOWNLOAD=1 to use only what
is already cached, and ALETHEORE_INDEXER_DIR to move the cache.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import platform
import shutil
import subprocess  # nosec B404 - fixed npm/dotnet argv, no shell
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

LOCKS = Path(__file__).parent / "locks"
_GH = "https://github.com"


@dataclass(frozen=True)
class Asset:
    url: str
    sha256: str


@dataclass(frozen=True)
class Tool:
    name: str                       # also the binary name inside the cache directory
    version: str
    kind: str                       # "raw", "gz", "tgz" (single binary inside), "npm", "nuget"
    runtime: str | None             # managed runtime the tool needs (a key of runtimes.json), or None
    assets: dict[str, Asset] = field(default_factory=dict)  # platform key -> asset; empty for npm


def _go(file: str, sha: str) -> Asset:
    return Asset(f"{_GH}/scip-code/scip-go/releases/download/v0.2.10/{file}", sha)


TOOLS: dict[str, Tool] = {
    "scip-typescript": Tool("scip-typescript", "0.6.2", "npm", "node"),
    "scip-python": Tool("scip-python", "0.6.8", "npm", "node"),
    "scip-go": Tool("scip-go", "0.2.10", "tgz", "go", {
        "darwin-arm64": _go("scip-go-darwin-arm64.tar.gz", "ea57a0a7bcd593aa4a520ddd3eff9503a9dc9c29ae890f503885b4650d976ecd"),
        "linux-x86_64": _go("scip-go-linux-amd64.tar.gz", "880cc963e16bdf0e38fe624b8ed278eeddce32efd81056375a00dc1b6a0cfc93"),
        "linux-arm64": _go("scip-go-linux-arm64.tar.gz", "ad2d37f19062441ba73ed5192e74d3410b0ee870cfcb5650e92e338f2aef1327"),
    }),
    "scip-java": Tool("scip-java", "0.14.2", "raw", "jdk", {
        k: Asset(f"{_GH}/scip-code/scip-java/releases/download/v0.14.2/scip-java-v0.14.2",
                 "6620a8f2af822ccfa23fbf8a852560edd05c3834dc8cf779ca507abce71586dc")
        for k in ("darwin-arm64", "darwin-x86_64", "linux-x86_64", "linux-arm64")
    }),
    "rust-analyzer": Tool("rust-analyzer", "2026-12-14", "gz", "rust", {
        "darwin-arm64": Asset(f"{_GH}/rust-lang/rust-analyzer/releases/download/2026-12-14/rust-analyzer-aarch64-apple-darwin.gz",
                              "ee92f8dc78d46b0e8929d18da8184f40f6e839c009a7bc1b64a3d4ad00ee9e4f"),
        "darwin-x86_64": Asset(f"{_GH}/rust-lang/rust-analyzer/releases/download/2026-12-14/rust-analyzer-x86_64-apple-darwin.gz",
                               "558f50537c3852ca9f911c08fbc9252def05aedfa45f9c0ad641e93b4eab04db"),
        "linux-x86_64": Asset(f"{_GH}/rust-lang/rust-analyzer/releases/download/2026-12-14/rust-analyzer-x86_64-unknown-linux-gnu.gz",
                              "44c2436c03cc11c5d937bcb6724f7af28ee82912bc8dfd40d93d552b4f683584"),
        "linux-arm64": Asset(f"{_GH}/rust-lang/rust-analyzer/releases/download/2026-12-14/rust-analyzer-aarch64-unknown-linux-gnu.gz",
                             "f09f3e77c07f928b9dc8d56589fb33104f8fe0a4c2a7ea8cf3984d33f3f34058"),
    }),
    "scip-javac": Tool("scip-javac", "0.14.2", "raw", "jdk", {
        "any": Asset("https://repo1.maven.org/maven2/org/scip-code/scip-javac/0.14.2/scip-javac-0.14.2.jar",
                     "1c7ad1c8361f6ea9f9758e4b55decd4869b0ac7bb8610127aca045173ff590ef")}),
    # The compiler plugin's dependency closure (from its published POMs), each jar pinned on its own.
    "scip-shared": Tool("scip-shared", "0.14.2", "raw", "jdk", {"any": Asset(
        "https://repo1.maven.org/maven2/org/scip-code/scip-shared/0.14.2/scip-shared-0.14.2.jar",
        "8c58e069af784b178347849f9b0e127781d9070210201ac6617947ace4f895be")}),
    "scip-java-bindings": Tool("scip-java-bindings", "0.10.0", "raw", "jdk", {"any": Asset(
        "https://repo1.maven.org/maven2/org/scip-code/scip-java-bindings/0.10.0/scip-java-bindings-0.10.0.jar",
        "fd3c27dabf59eab60be774ba228d38d94e01379c0790a8a66916d9ca5e8568d8")}),
    "protobuf-java": Tool("protobuf-java", "4.34.2", "raw", "jdk", {"any": Asset(
        "https://repo1.maven.org/maven2/com/google/protobuf/protobuf-java/4.34.2/protobuf-java-4.34.2.jar",
        "780e269712d59ae34b87b702ce26aede7982804299dd56a65aa84bda6c145268")}),
    "scip-clang": Tool("scip-clang", "0.4.3", "raw", None, {
        "darwin-arm64": Asset(f"{_GH}/sourcegraph/scip-clang/releases/download/v0.4.3/scip-clang-arm64-darwin",
                              "5e893be2aaa6af28f23990b843cbb4052e1a16a26204f0d6a4f8b58c45c2b626"),
        "linux-x86_64": Asset(f"{_GH}/sourcegraph/scip-clang/releases/download/v0.4.3/scip-clang-x86_64-linux",
                              "53921e32f4ac7f9aa2f333769fb8b3f694a1a4f7228a4ff0f92c4ce9019b55a2"),
    }),
    "scip-ruby": Tool("scip-ruby", "0.5.1", "raw", None, {
        "darwin-arm64": Asset(f"{_GH}/sourcegraph/scip-ruby/releases/download/scip-ruby-v0.5.1/scip-ruby-arm64-darwin",
                              "af0c8be10e714b56eb4a9ac64ec0014e7eff15cca86eb77a88eac58be222ddb1"),
        "linux-x86_64": Asset(f"{_GH}/sourcegraph/scip-ruby/releases/download/scip-ruby-v0.5.1/scip-ruby-x86_64-linux",
                              "3b0eec58c00d2c742e182fc9070a048d933ff6485098bcc3e3c8b28fbcf32c8e"),
    }),
    "scip-dotnet": Tool("scip-dotnet", "0.2.16", "nuget", "dotnet", {
        k: Asset("https://api.nuget.org/v3-flatcontainer/scip-dotnet/0.2.16/scip-dotnet.0.2.16.nupkg",
                 "70255008a2f3054701bafb551b51c3af0c1e0ac7624e63ec2e852b3f72e5df58")
        for k in ("any",)
    }),
}


class ProvisionError(Exception):
    """The tool could not be made available; the message is safe to show (it never names the tool)."""


def platform_key() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x86_64" if machine in ("x86_64", "amd64") else machine
    return f"{system}-{arch}"


def cache_root() -> Path:
    return Path(os.environ.get("ALETHEORE_INDEXER_DIR") or Path.home() / ".aletheore" / "indexers")


def _check_cache_dir(root: Path) -> None:
    """Refuse to run anything from a cache folder another user could have written to: whoever can write there gets to
    run code on the next scan (a restored CI cache is the realistic route)."""
    if os.name == "nt" or not root.exists():
        return
    st = root.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise ProvisionError("the tool cache folder is not private to this user (owned by someone else or writable by "
                             "others); not running anything from it")


_SAFE_ENV = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "TERM", "TMPDIR", "TEMP", "TMP", "SHELL", "SYSTEMROOT",
             "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES",
             "PROGRAMFILES(X86)", "PROGRAMDATA", "WINDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
             "http_proxy", "https_proxy", "no_proxy", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR",
             "CARGO_HOME", "RUSTUP_HOME", "GOPATH", "GOCACHE", "GOMODCACHE", "NUGET_PACKAGES", "DOTNET_ROOT"}
# Applied on top: a repository's go.mod must not make a scan download a toolchain, and no package script may run.
_HARDENED_ENV = {"GOTOOLCHAIN": "local", "npm_config_ignore_scripts": "true", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}


def child_env(*parts: dict | None) -> dict:
    """The environment a tool or build runs in: the few variables a toolchain needs, never the caller's tokens and keys
    (GITHUB_TOKEN, cloud credentials, API keys). Each runtime's PATH entries go first and its other variables are set."""
    env = {k: v for k, v in os.environ.items() if k in _SAFE_ENV or k.startswith("LC_")}
    env.update(_HARDENED_ENV)
    paths = []
    for part in parts:
        if not part:
            continue
        for key, value in part.items():
            if key == "PATH":
                paths.append(value)
            else:
                env[key] = value
    if paths:
        env["PATH"] = os.pathsep.join([*paths, env.get("PATH", "")])
    return env


_downloads_override: bool | None = None


def set_downloads(allowed: bool | None) -> None:
    """The scan's own permission to download (None: no opinion). ALETHEORE_NO_INDEXER_DOWNLOAD still wins."""
    global _downloads_override
    _downloads_override = allowed


def downloads_allowed() -> bool:
    if os.environ.get("ALETHEORE_NO_INDEXER_DOWNLOAD"):
        return False
    return True if _downloads_override is None else _downloads_override


def _fetch(url: str, dest: Path, timeout: int = 300) -> None:
    if not url.startswith("https://"):
        raise ProvisionError("download refused: not https")
    req = urllib.request.Request(url, headers={"User-Agent": "aletheore"})  # nosec B310 - https only, checked above
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fh:  # nosec B310
        shutil.copyfileobj(resp, fh)


def _digest(path: Path, expected: str) -> str:
    """Hex digest of the file in the algorithm `expected` is written in (SHA-256 is 64 hex chars, SHA-512 is 128)."""
    h = hashlib.sha512() if len(expected) == 128 else hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(argv: list[str], cwd: Path, timeout: int = 900, env: dict | None = None) -> None:
    done = subprocess.run(argv, cwd=cwd, env=env if env is not None else child_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)  # nosec B603
    if done.returncode != 0:
        raise ProvisionError(f"install step failed (exit {done.returncode})")


def _make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | 0o111)


def tool_dir(tool: Tool) -> Path:
    return cache_root() / f"{tool.name}-{tool.version}"


def _entry(tool: Tool) -> Path:
    base = tool_dir(tool)
    if tool.kind == "npm":
        return base / "node_modules" / ".bin" / tool.name
    if tool.kind == "nuget":
        return base / "bin" / tool.name
    return base / tool.name


def _entry_verified(tool: Tool, entry: Path) -> bool:
    """A single-file tool is run only if its bytes still hash to what was installed. Folder installs (npm, nuget) rely on
    the private cache folder instead."""
    if tool.kind in ("npm", "nuget"):
        return True
    sidecar = entry.parent / f"{tool.name}.sha256"
    try:
        return sidecar.read_text(encoding="utf-8").strip() == _digest(entry, "0" * 64)
    except OSError:
        return False


def ensure(name: str, fetch=_fetch, run=_run, runtime=None) -> str:
    """Path of the pinned tool, downloading and verifying it first if it is not cached. Raises ProvisionError.

    `runtime` is the full environment (managed runtimes first on PATH) the install step runs in."""
    tool = TOOLS[name]
    entry = _entry(tool)
    _check_cache_dir(cache_root())
    if entry.is_file() and _entry_verified(tool, entry):
        return str(entry)
    if not downloads_allowed():
        raise ProvisionError("not downloaded yet and downloads are switched off (ALETHEORE_NO_INDEXER_DOWNLOAD)")
    root = cache_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check_cache_dir(root)
    staging = Path(tempfile.mkdtemp(prefix=f".{tool.name}-", dir=root))
    try:
        if tool.kind == "npm":
            lock = LOCKS / tool.name.removeprefix("scip-")
            if not (lock / "package-lock.json").is_file():
                raise ProvisionError("pinned lockfile missing")
            shutil.copy(lock / "package.json", staging / "package.json")
            shutil.copy(lock / "package-lock.json", staging / "package-lock.json")
            run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], staging, env=runtime)
            built = staging / "node_modules" / ".bin" / tool.name
        else:
            asset = tool.assets.get(platform_key()) or tool.assets.get("any")
            if asset is None:
                raise ProvisionError(f"no pinned build for {platform_key()}")
            blob = staging / "download"
            fetch(asset.url, blob)
            if _digest(blob, asset.sha256) != asset.sha256:
                raise ProvisionError("downloaded file did not match its pinned checksum; discarded")
            built = staging / tool.name
            if tool.kind == "raw":
                blob.rename(built)
            elif tool.kind == "gz":
                with gzip.open(blob, "rb") as src, open(built, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            elif tool.kind == "tgz":
                with tarfile.open(blob) as tar:
                    member = next((m for m in tar.getmembers() if m.isfile() and Path(m.name).name == tool.name), None)
                    if member is None:
                        raise ProvisionError("archive did not contain the tool")
                    src = tar.extractfile(member)
                    if src is None:
                        raise ProvisionError("archive did not contain a readable tool file")
                    with src, open(built, "wb") as dst:
                        shutil.copyfileobj(src, dst)
            elif tool.kind == "nuget":
                src_dir = staging / "src"
                src_dir.mkdir()
                blob.rename(src_dir / f"{tool.name}.{tool.version}.nupkg")
                run(["dotnet", "tool", "install", tool.name, "--version", tool.version, "--tool-path", str(staging / "bin"),
                     "--add-source", str(src_dir)], staging, env=runtime)
                built = staging / "bin" / tool.name
            _make_executable(built)
            (staging / f"{tool.name}.sha256").write_text(_digest(built, "0" * 64), encoding="utf-8")
        final = tool_dir(tool)
        if not (final.exists() and entry.is_file() and _entry_verified(tool, entry)):
            if final.exists():
                shutil.rmtree(final)
            try:
                staging.rename(final)
            except OSError:  # another scan installed it first: use theirs if it checks out
                if not (entry.is_file() and _entry_verified(tool, entry)):
                    raise
        return str(_entry(tool))
    except ProvisionError:
        raise
    except Exception as exc:  # noqa: BLE001 - network, disk and archive errors all mean "unavailable", never a crash
        raise ProvisionError(f"could not be fetched ({exc.__class__.__name__})") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# --- language runtimes ------------------------------------------------------------------------------------------------

_RUNTIMES_FILE = Path(__file__).parent / "runtimes.json"


def _runtime_pins() -> dict:
    return json.loads(_RUNTIMES_FILE.read_text(encoding="utf-8"))


def _extract(blob: Path, dest: Path, url: str) -> None:
    """Unpack an archive, refusing any member that would land outside `dest`."""
    root = dest.resolve()
    if url.endswith(".zip"):
        with zipfile.ZipFile(blob) as zf:
            for member in zf.infolist():
                if not (root / member.filename).resolve().is_relative_to(root):
                    raise ProvisionError("archive had an unsafe path; discarded")
                zf.extract(member, dest)
        return
    with tarfile.open(blob) as tar:
        for member in tar.getmembers():
            if not (root / member.name).resolve().is_relative_to(root):
                raise ProvisionError("archive had an unsafe path; discarded")
            tar.extract(member, dest, filter="data")  # the data filter also refuses links out of the folder and special files


def _only_child(path: Path) -> Path:
    kids = [k for k in path.iterdir() if k.name != ".ready"]
    return kids[0] if len(kids) == 1 and kids[0].is_dir() else path


def _runtime_home(name: str, extracted: Path) -> Path:
    home = _only_child(extracted)
    if name == "jdk" and (home / "Contents" / "Home").is_dir():
        home = home / "Contents" / "Home"
    return home


def _runtime_env(name: str, home: Path) -> dict:
    """Environment additions that make the runtime at `home` the one a child process finds first."""
    bin_dir = home / "bin" if name != "dotnet" and (home / "bin").is_dir() else home
    env = {"PATH": str(bin_dir)}
    if name == "jdk":
        env["JAVA_HOME"] = str(home)
    elif name == "go":
        env["GOROOT"] = str(home)
    elif name == "dotnet":
        env.update({"DOTNET_ROOT": str(home), "DOTNET_ROLL_FORWARD": "Major", "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
                    "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1"})
    return env


def ensure_runtime(name: str, fetch=_fetch, run=_run) -> dict:
    """Environment additions for the pinned runtime `name` (node, go, jdk, dotnet, rust), downloading it first if needed."""
    pin = _runtime_pins()[name]
    asset = pin["assets"].get(platform_key())
    if asset is None:
        raise ProvisionError(f"no pinned {name} runtime for {platform_key()}")
    final = cache_root() / f"runtime-{name}-{pin['version'].replace('+', '_')}"
    marker = final / ".ready"
    _check_cache_dir(cache_root())
    if not marker.is_file():
        if not downloads_allowed():
            raise ProvisionError(f"{name} runtime not downloaded yet and downloads are switched off (ALETHEORE_NO_INDEXER_DOWNLOAD)")
        cache_root().mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_cache_dir(cache_root())
        staging = Path(tempfile.mkdtemp(prefix=f".runtime-{name}-", dir=cache_root()))
        try:
            blob = staging / "download"
            fetch(asset["url"], blob)
            expected = asset.get("sha256") or asset["sha512"]
            if _digest(blob, expected) != expected:
                raise ProvisionError(f"{name} runtime did not match its pinned checksum; discarded")
            unpacked = staging / "unpacked"
            unpacked.mkdir()
            _extract(blob, unpacked, asset["url"])
            blob.unlink()
            if name == "rust":
                home = _only_child(unpacked)
                prefix = staging / "prefix"
                triple = asset["url"].rsplit(f"rust-{pin['version']}-", 1)[1].removesuffix(".tar.xz")
                run(["sh", "./install.sh", f"--prefix={prefix}", "--disable-ldconfig",
                     f"--components=rustc,cargo,rust-std-{triple}"], home)
                src_blob = staging / "src-download"
                fetch(pin["src"]["url"], src_blob)  # the standard library's sources, so std calls resolve too
                if _digest(src_blob, pin["src"]["sha256"]) != pin["src"]["sha256"]:
                    raise ProvisionError("rust sources did not match their pinned checksum; discarded")
                src_dir = staging / "src-unpacked"
                src_dir.mkdir()
                _extract(src_blob, src_dir, pin["src"]["url"])
                run(["sh", "./install.sh", f"--prefix={prefix}", "--disable-ldconfig"], _only_child(src_dir))
                shutil.rmtree(unpacked)
                unpacked = prefix
            (unpacked / ".ready").write_text(pin["version"], encoding="utf-8")
            if not marker.is_file():  # another scan may have finished first: keep theirs
                if final.exists():
                    shutil.rmtree(final)
                unpacked.rename(final)
        except ProvisionError:
            raise
        except Exception as exc:  # noqa: BLE001 - network, disk and archive errors mean "unavailable", never a crash
            raise ProvisionError(f"{name} runtime could not be fetched ({exc.__class__.__name__})") from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    home = final if name == "rust" else _runtime_home(name, final)
    return _runtime_env(name, home)


# A tool may need several runtimes; none does today.
RUNTIME_GROUPS: dict[str, tuple[str, ...]] = {}


def runtimes_for(runtime: str | None) -> tuple[str, ...]:
    return RUNTIME_GROUPS.get(runtime, (runtime,)) if runtime else ()


def merged_env(*parts: dict | None) -> dict:
    """Kept for callers: see child_env."""
    return child_env(*parts)
