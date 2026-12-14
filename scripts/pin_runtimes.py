"""Regenerate src/aletheore/scip/runtimes.json: the pinned language runtimes Aletheore downloads for exact-edge analysis.

Run it to move a pin: it reads each vendor's official release metadata (nodejs.org, go.dev, Adoptium, Microsoft,
rust-lang.org) and records one URL and one checksum per platform. Review the diff, then commit it. Never run at scan time.
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

NODE_MAJOR = 24
JDK_MAJOR = 21
DOTNET_CHANNEL = "11.0"
PLATFORMS = ("darwin-arm64", "darwin-x86_64", "linux-x86_64", "linux-arm64", "windows-x86_64")


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "aletheore-pin"}), timeout=120) as r:
        return r.read()


def node() -> dict:
    index = json.loads(get("https://nodejs.org/dist/index.json"))
    version = next(x["version"] for x in index if x["version"].startswith(f"v{NODE_MAJOR}.") and x["lts"])
    sums = dict(line.split("  ")[::-1] for line in get(f"https://nodejs.org/dist/{version}/SHASUMS256.txt").decode().splitlines() if line)
    names = {"darwin-arm64": "darwin-arm64.tar.gz", "darwin-x86_64": "darwin-x64.tar.gz", "linux-x86_64": "linux-x64.tar.gz",
             "linux-arm64": "linux-arm64.tar.gz", "windows-x86_64": "win-x64.zip"}
    assets = {}
    for plat, suffix in names.items():
        file = f"node-{version}-{suffix}"
        assets[plat] = {"url": f"https://nodejs.org/dist/{version}/{file}", "sha256": sums[file]}
    return {"version": version.lstrip("v"), "assets": assets}


def go() -> dict:
    latest = json.loads(get("https://go.dev/dl/?mode=json"))[0]
    want = {"darwin-arm64": ("darwin", "arm64"), "darwin-x86_64": ("darwin", "amd64"), "linux-x86_64": ("linux", "amd64"),
            "linux-arm64": ("linux", "arm64"), "windows-x86_64": ("windows", "amd64")}
    assets = {}
    for plat, (os_, arch) in want.items():
        f = next(f for f in latest["files"] if f["kind"] == "archive" and f["os"] == os_ and f["arch"] == arch)
        assets[plat] = {"url": f"https://go.dev/dl/{f['filename']}", "sha256": f["sha256"]}
    return {"version": latest["version"].removeprefix("go"), "assets": assets}


def jdk() -> dict:
    want = {"darwin-arm64": ("mac", "aarch64"), "darwin-x86_64": ("mac", "x64"), "linux-x86_64": ("linux", "x64"),
            "linux-arm64": ("linux", "aarch64"), "windows-x86_64": ("windows", "x64")}
    assets, version = {}, None
    for plat, (os_, arch) in want.items():
        d = json.loads(get(f"https://api.adoptium.net/v3/assets/latest/{JDK_MAJOR}/hotspot?architecture={arch}&image_type=jdk&os={os_}&vendor=eclipse"))[0]
        pkg = d["binary"]["package"]
        assets[plat] = {"url": pkg["link"], "sha256": pkg["checksum"]}
        version = version or d["version"]["semver"]
    return {"version": version, "assets": assets}


def dotnet() -> dict:
    releases = json.loads(get(f"https://builds.dotnet.microsoft.com/dotnet/release-metadata/{DOTNET_CHANNEL}/releases.json"))
    rel = next(r for r in releases["releases"] if r["sdk"]["version"] == releases["latest-sdk"])
    want = {"darwin-arm64": "dotnet-sdk-osx-arm64.tar.gz", "darwin-x86_64": "dotnet-sdk-osx-x64.tar.gz",
            "linux-x86_64": "dotnet-sdk-linux-x64.tar.gz", "linux-arm64": "dotnet-sdk-linux-arm64.tar.gz",
            "windows-x86_64": "dotnet-sdk-win-x64.zip"}
    assets = {}
    for plat, suffix in want.items():
        f = next(f for f in rel["sdk"]["files"] if f["name"] == suffix)
        assets[plat] = {"url": f["url"], "sha512": f["hash"]}
    return {"version": rel["sdk"]["version"], "assets": assets}


def rust() -> dict:
    toml = get("https://static.rust-lang.org/dist/channel-rust-stable.toml").decode()
    date = re.search(r'^date = "([\d-]+)"', toml, re.M).group(1)
    version = re.search(r'\[pkg\.rust\]\nversion = "([\d.]+)', toml).group(1)
    want = {"darwin-arm64": ("aarch64-apple-darwin", "tar.xz"), "darwin-x86_64": ("x86_64-apple-darwin", "tar.xz"),
            "linux-x86_64": ("x86_64-unknown-linux-gnu", "tar.xz"), "linux-arm64": ("aarch64-unknown-linux-gnu", "tar.xz")}
    assets = {}
    for plat, (triple, ext) in want.items():
        url = f"https://static.rust-lang.org/dist/{date}/rust-{version}-{triple}.{ext}"
        assets[plat] = {"url": url, "sha256": get(url + ".sha256").decode().split()[0]}
    src_url = f"https://static.rust-lang.org/dist/{date}/rust-src-{version}.tar.xz"
    return {"version": version, "assets": assets, "src": {"url": src_url, "sha256": get(src_url + ".sha256").decode().split()[0]}}


def maven() -> dict:
    meta = get("https://repo1.maven.org/maven2/org/apache/maven/apache-maven/maven-metadata.xml").decode()
    version = re.findall(r"<version>(3\.9\.\d+)</version>", meta)[-1]
    url = f"https://repo1.maven.org/maven2/org/apache/maven/apache-maven/{version}/apache-maven-{version}-bin.tar.gz"
    sha = get(url + ".sha512").decode().split()[0]
    return {"version": version, "assets": {p: {"url": url, "sha512": sha} for p in PLATFORMS if p != "windows-x86_64"}}


def gradle() -> dict:
    cur = json.loads(get("https://services.gradle.org/versions/current"))
    sha = get(cur["checksumUrl"]).decode().split()[0]
    return {"version": cur["version"], "assets": {p: {"url": cur["downloadUrl"], "sha256": sha} for p in PLATFORMS}}


if __name__ == "__main__":
    out = {"node": node(), "go": go(), "jdk": jdk(), "dotnet": dotnet(), "rust": rust(), "maven": maven(), "gradle": gradle()}
    path = Path(__file__).resolve().parents[1] / "src" / "aletheore" / "scip" / "runtimes.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    for k, v in out.items():
        print(k, v["version"], len(v["assets"]), "platforms")
