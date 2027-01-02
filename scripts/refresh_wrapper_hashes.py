#!/usr/bin/env python3
"""Regenerate src/aletheore/static_analysis/wrapper_hashes.py from the vendors' published checksums.

Gradle: https://gradle.org/release-checksums/  (Wrapper JAR rows)
Maven : Maven Central .sha1 files for org.apache.maven.wrapper:maven-wrapper and io.takari:maven-wrapper

Run weekly by .github/workflows/refresh-wrapper-hashes.yml, or by hand:  python scripts/refresh_wrapper_hashes.py
"""

from __future__ import annotations

import datetime
import re
import ssl
import sys
import urllib.request
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "src" / "aletheore" / "static_analysis" / "wrapper_hashes.py"


def _get(url: str) -> str | None:
    try:
        try:
            import certifi

            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = ssl.create_default_context()
        with urllib.request.urlopen(url, timeout=60, context=context) as response:  # nosec B310 - fixed https URLs
            return response.read().decode("utf-8", "replace")
    except Exception as error:  # noqa: BLE001 - report and continue
        print(f"warning: {url}: {error}", file=sys.stderr)
        return None


def main() -> int:
    page = _get("https://gradle.org/release-checksums/")
    if not page:
        return 1
    text = re.sub(r"<[^>]+>", " ", page)
    gradle = sorted(set(re.findall(r"Wrapper JAR\s+([a-f0-9]{64})", text)))
    maven: dict[str, str] = {}
    failed_fetches = 0
    for group, artifact in (("org/apache/maven/wrapper", "maven-wrapper"), ("io/takari", "maven-wrapper")):
        meta = _get(f"https://repo.maven.apache.org/maven2/{group}/{artifact}/maven-metadata.xml")
        if not meta:
            failed_fetches += 1
            continue
        for version in re.findall(r"<version>([^<]+)</version>", meta):
            digest = _get(f"https://repo.maven.apache.org/maven2/{group}/{artifact}/{version}/{artifact}-{version}.jar.sha1")
            if digest is None:
                failed_fetches += 1
            elif re.match(r"[a-f0-9]{40}", digest.strip()):
                maven[digest.strip()[:40]] = f"{group}:{version}"
    if failed_fetches:
        print(f"refusing to write: {failed_fetches} Maven fetch(es) failed", file=sys.stderr)
        return 1
    if len(gradle) < 50 or len(maven) < 10:
        print(f"refusing to write: only {len(gradle)} Gradle and {len(maven)} Maven hashes found", file=sys.stderr)
        return 1
    today = datetime.date.today().isoformat()
    out = (
        '"""Hashes of official build-tool wrapper jars (Gradle: gradle.org/release-checksums, Maven: Maven Central).\n\n'
        f"Generated {today} by scripts/refresh_wrapper_hashes.py. A wrapper jar whose hash is\n"
        'in these sets is the vendor\'s file.\n"""\n\nGRADLE_WRAPPER_SHA256 = frozenset({\n'
        + "".join(f'    "{h}",\n' for h in gradle)
        + "})\n\n# Maven Central publishes SHA-1 for these jars.\nMAVEN_WRAPPER_SHA1 = frozenset({\n"
        + "".join(f'    "{h}",  # {n}\n' for h, n in sorted(maven.items()))
        + "})\n"
    )
    try:
        current = TARGET.read_text(encoding="utf-8", errors="replace")
    except OSError:  # no table yet, or not readable: write it
        current = ""
    if re.sub(r"^Generated \d{4}-\d{2}-\d{2} ", f"Generated {today} ", current, count=1, flags=re.MULTILINE) == out:
        print("wrapper hashes are current")
        return 0
    TARGET.write_text(out, encoding="utf-8")
    print(f"wrote {len(gradle)} Gradle and {len(maven)} Maven hashes to {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
