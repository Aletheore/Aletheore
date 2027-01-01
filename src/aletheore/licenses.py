import configparser
import json
import re
import ssl
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path

from aletheore import safe_xml as ElementTree

import certifi

from aletheore.safe_io import dict_or_empty, list_or_empty
from aletheore.user_paths import user_home
from aletheore.safe_io import read_text_lenient
from aletheore.network_audit import ContextPropagatingThreadPoolExecutor
from aletheore.vulnerabilities import (
    _pin_info_fields,
    collect_pins,
)

PYPI_URL_TEMPLATE = "https://pypi.org/pypi/{name}/{version}/json"
NPM_URL_TEMPLATE = "https://registry.npmjs.org/{name}/{version}"
DEFAULT_TIMEOUT_SECONDS = 10
_MAX_REPO_LICENSE_FILE_BYTES = 2 * 1024 * 1024
# Each check is one blocking registry HTTP call; a repo with hundreds of
# pinned dependencies (real case: 441) took 3+ minutes fully serial, enough
# to blow the hosted worker's per-job timeout on its own. Bounded, not
# unbounded, so this stays polite to registries under a large repo.
LICENSE_CHECK_CONCURRENCY = 8
# `timeout` (DEFAULT_TIMEOUT_SECONDS) bounds a single blocking socket
# operation (connect/read), not the total time to receive a response - a
# registry serving its body slowly (a few bytes every few seconds, no
# single read ever idle long enough to trip the socket timeout) can still
# take far longer overall. Confirmed as a real production incident, not a
# theoretical one: three real npm packages (es-errors, es6-error,
# serialize-error) reproducibly stalled dependency-license checks for
# 1+ hour before their RQ work-horse was eventually reaped, appearing as
# "work-horse terminated unexpectedly" - not a timeout error at all, since
# nothing ever actually raised one. This wall-clock cap is the real fix:
# generous enough for a legitimately slow-but-real response, firm enough
# that one bad registry endpoint can never hang the whole check.
LICENSE_FETCH_WALL_CLOCK_TIMEOUT_SECONDS = 30
# Total time the calling thread may spend fetching licences itself after the
# host runs out of threads; pins beyond it are reported as unknown.
LICENSE_INLINE_FALLBACK_BUDGET_SECONDS = 60

# A registry lookup for one exact (ecosystem, name, version) triple returns
# the same answer forever in the overwhelming majority of cases - a
# published package version's license doesn't change - so every scan of
# every repo on this machine re-paying the same network round-trip for the
# same dependency is pure waste. Cached across repos and across
# invocations, not per-scan. 30 days is defensive against the rare
# corrected-metadata case, not a sign this data actually changes on that
# timescale.
DEFAULT_LICENSE_CACHE_PATH = user_home() / ".cache" / "aletheore" / "license-cache.json"
_LICENSE_CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
# "No license found" is kept for a day only. It can change (corrected metadata, a lookup this version does better),
# and caches written by older versions hold failed lookups in the same form.
_NO_LICENSE_CACHE_TTL_SECONDS = 24 * 60 * 60

# Same reasoning as vulnerabilities.py: certifi's CA bundle explicitly, since a
# python.org macOS install commonly has no default CA bundle configured.
_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())

# Checked in this order deliberately: "agpl" and "lgpl" both contain "gpl" as a
# literal substring ("agpl"[1:] == "gpl", "lgpl"[1:] == "gpl"), so the specific
# variants have to be checked before the generic one or every AGPL/LGPL license
# would be miscategorized as plain (strong-copyleft) GPL.
_AGPL_MARKERS = ("agpl", "affero general public license")
_LGPL_MARKERS = ("lgpl", "lesser general public license")
_GPL_MARKERS = ("gpl", "general public license")
# cddl added after finding a real, live Maven dependency (javax.annotation:
# jsr250-api, pulled in by gson's own pom.xml) whose real, correctly-fetched
# license text ("COMMON DEVELOPMENT AND DISTRIBUTION LICENSE (CDDL) Version
# 1.0") fell through every existing bucket to "unknown" - CDDL is a real,
# file-level weak-copyleft license family (same category as MPL/EPL by
# standard SPDX/OSI classification), not an unrecognizable one.
_WEAK_COPYLEFT_MARKERS = (
    "mpl", "mozilla public license", "eclipse public license", "epl",
    "cddl", "common development and distribution license",
)
_PERMISSIVE_MARKERS = (
    "mit", "bsd", "apache", "isc", "unlicense", "0bsd", "zlib", "boost",
    "python software foundation", "psf", "python-2.0", "wtfpl", "blueoak",
    # Public-domain dedications grant everything a permissive license does.
    # "UNLICENSED" and "SEE LICENSE IN ..." contain neither marker, so they
    # still come back "unknown".
    "cc0", "public domain", "public-domain", "publicdomain",
    # Found via ast-pattern/dead-code/licenses overnight benchmark pass,
    # real-repo stress test: neither the 2-clause nor 3-clause BSD license
    # BODY text contains the literal word "bsd" anywhere - it's a purely
    # descriptive redistribution-terms text that never names itself. The
    # "bsd" marker above only ever matches when a project's LICENSE file
    # is preceded by a header naming it, or when detect_repo_license()
    # already succeeded via pyproject.toml's/package.json's machine-
    # readable license field (which DOES say "BSD-3-Clause" etc.) - for a
    # project with no such metadata, relying purely on the LICENSE file's
    # prose body (Flask's and gorilla/mux's real situation, confirmed
    # directly: both categorized "unknown" despite being unambiguously
    # BSD-licensed, real projects, real LICENSE files), the body alone was
    # unrecognizable. This exact opening phrase is the canonical,
    # near-universal signature both BSD variants share and open with -
    # confirmed present verbatim in 4 of the real repos checked during
    # this benchmark run (click, flask, django, gorilla-mux).
    "redistribution and use in source and binary forms",
    # Widely used permissive SPDX identifiers whose names contain none of
    # the markers above, so they came back "unknown" (#1976). Full ids,
    # matched on word boundaries: "bsl-1.0" (Boost) must not match
    # "BUSL-1.1" (Business Source License, not open source), and it does
    # not - the boundary before "bsl" fails inside "busl".
    "bsl-1.0", "postgresql", "x11", "ncsa", "upl-1.0",
    "unicode-3.0", "unicode-dfs-2016", "curl", "hpnd",
    "libpng-2.0", "bzip2-1.0.6",
)


# Ruby gemspecs are executable Ruby, not structured data - `s.license =
# "MIT"`/`spec.licenses = ["MIT"]` (both the singular and Array-plural forms
# are real, valid RubyGems specification attributes) are extracted the same
# lightweight-regex way `_MAIN_GUARD_PATTERN`-style content checks elsewhere
# in this codebase read a single, unambiguous line rather than fully
# parsing the file.
_GEMSPEC_LICENSE_RE = re.compile(r"\.licenses?\s*=\s*(?:\[\s*)?['\"]([^'\"]+)['\"]")

# .NET SDK-style csproj: <PackageLicenseExpression>MIT</PackageLicenseExpression>.
# The other real NuGet convention, <PackageLicenseFile>, names a bundled file
# rather than an SPDX expression - not handled here, the same way pyproject.toml's
# "license-file"-only shape isn't a machine-readable identifier this function can use.
#
# Real ReDoS reported live (GHSA-66qv-fmhr-gpj8, credit: Filip Kulisiewicz/
# KulFilip): the previous pattern bracketed the captured group with `\s*` on
# both sides, on top of a non-greedy `[^<]+?` - all three overlap, since
# whitespace is itself inside `[^<]`. An opening tag followed by a long run
# of whitespace with no closing tag (nothing unusual about a truncated/
# malformed real-world file, and trivially craftable by an attacker) makes
# the engine try every way of partitioning that run across the three
# sub-patterns - confirmed independently, cubic in input size (300 chars:
# 16ms: 600: 119ms; 1200: 961ms; matches the reporter's own measurements).
# A hosted scan-worker job evaluates this against arbitrary PR content, so
# this was a real, unauthenticated DoS vector, not just a local nuisance.
# Fix: no quantifiers inside the delimiters - capture everything between
# the tags verbatim and trim once, after matching, not as part of the
# pattern itself.
_CSPROJ_LICENSE_EXPRESSION_RE = re.compile(
    r"<PackageLicenseExpression>([^<]*)</PackageLicenseExpression>"
)


# Short names that are often written with the version attached ("GPLv3",
# "Apache2", "BSD3"), which the trailing word boundary would otherwise hide.
# Kept to these so "mpl" still doesn't match inside "example" and "BUSL-1.1"
# stays unknown.
_VERSION_SUFFIX_MARKERS = frozenset(
    ("gpl", "agpl", "lgpl", "mpl", "epl", "apache", "bsd")
)


def _contains_marker(text: str, marker: str, versions: bool = True) -> bool:
    # A bare substring check breaks on real license *text* (as opposed to a short
    # SPDX-style string like "MPL-2.0", which is what these markers are also used
    # against): "mpl" matched literally inside the word "example" (e-x-a-mpl-e) in
    # both a real Apache LICENSE file and a hand-written MIT one, confirmed by
    # actually running this against both rather than assumed. Word-boundary regex
    # matches "MPL-2.0" (bounded by a hyphen) correctly while rejecting "example"
    # (no boundary mid-word), and costs nothing for the already-safe longer
    # markers like "general public license".
    suffix = r"(?:v?\d+)?" if versions and marker in _VERSION_SUFFIX_MARKERS else ""
    return re.search(r"\b" + re.escape(marker) + suffix + r"\b", text) is not None


# A real, common SPDX license-expression idiom - "MIT OR Apache-2.0",
# "(MIT OR Apache-2.0)" - offered as the repo/dependency's own `license`
# field verbatim by npm's package.json, Cargo.toml, and PEP 639
# pyproject.toml, all of which document SPDX expression syntax as a
# real, first-class shape for that field, not just a bare identifier.
# Whitespace-delimited and case-insensitive so it never matches the
# unrelated, hyphenated "-or-later" suffix inside real SPDX ids like
# "GPL-2.0-or-later"/"LGPL-3.0-or-later" (confirmed directly - those
# have no surrounding whitespace around "or" to match).
_SPDX_OR_SPLIT_RE = re.compile(r"\s+OR\s+", re.IGNORECASE)

# Real bug found via audit: an SPDX "OR" expression is a CHOICE - the
# licensee may comply under whichever alternative they prefer - so the
# correct category is the most PERMISSIVE alternative offered, the one
# a compliant downstream user would actually elect to use. The old
# marker-scan (checking copyleft markers before permissive ones,
# unconditionally) always returned the MOST restrictive category found
# anywhere in the string regardless of "OR" - "GPL-3.0-only OR MIT" and
# "MIT OR GPL-3.0-only" both came back "copyleft-strong" even though
# either one is legitimately usable under MIT alone. Ranked low-to-high
# restrictiveness; "unknown" ranks last (least preferred) since a real,
# identified category from any other alternative is more useful than
# reporting "we don't know" when at least one alternative IS known.
_PERMISSIVENESS_RANK = {
    "permissive": 0,
    "copyleft-weak": 1,
    "copyleft-strong": 2,
    "unknown": 3,
}


# Every part of an "AND" applies, so the strictest part known decides. An unknown part outranks a permissive one:
# its terms still have to be checked.
_AND_RANK = {"permissive": 0, "unknown": 1, "copyleft-weak": 2, "copyleft-strong": 3}

_SPDX_TOKEN_RE = re.compile(r"\s*([()]|[A-Za-z0-9.+:-]+)")
_SPDX_MAX_EXPRESSION_CHARS = 1000
_SPDX_MAX_NESTING = 20


def _spdx_tokens(text: str) -> list[str] | None:
    text = text.strip()
    if len(text) > _SPDX_MAX_EXPRESSION_CHARS:
        return None
    tokens = []
    position = 0
    while position < len(text):
        match = _SPDX_TOKEN_RE.match(text, position)
        if match is None:
            return None
        tokens.append(match.group(1))
        position = match.end()
    return tokens


def _categorize_spdx_expression(text: str) -> str | None:
    """The category of a well-formed SPDX expression with an AND, OR or WITH in it, or None for any other text."""
    tokens = _spdx_tokens(text)
    if not tokens or not any(token.upper() in ("AND", "OR", "WITH") for token in tokens):
        return None
    tokens.reverse()  # pop() from the end takes the next token

    def next_is(word: str) -> bool:
        return bool(tokens) and tokens[-1].upper() == word

    def take_id() -> str:
        if not tokens or tokens[-1].upper() in ("(", ")", "AND", "OR", "WITH"):
            raise ValueError("expected a license id")
        return tokens.pop()

    def any_of(depth: int) -> str:
        categories = [all_of(depth)]
        while next_is("OR"):
            tokens.pop()
            categories.append(all_of(depth))
        return min(categories, key=lambda category: _PERMISSIVENESS_RANK[category])

    def all_of(depth: int) -> str:
        categories = [term(depth)]
        while next_is("AND"):
            tokens.pop()
            categories.append(term(depth))
        return max(categories, key=lambda category: _AND_RANK[category])

    def term(depth: int) -> str:
        if next_is("("):
            if depth >= _SPDX_MAX_NESTING:
                raise ValueError("nested too deeply")
            tokens.pop()
            category = any_of(depth + 1)
            if not next_is(")"):
                raise ValueError("unbalanced parentheses")
            tokens.pop()
            return category
        category = categorize_license(take_id())
        if next_is("WITH"):
            tokens.pop()
            take_id()  # an exception only adds permissions to the license before it
        return category

    try:
        category = any_of(0)
    except ValueError:
        return None
    return None if tokens else category


# Functional Source License (e.g. FSL-1.1-MIT, FSL-1.1-ALv2, FSL-1.1-Apache-2.0)
# is source-available with a non-compete period before converting to its future
# open-source license, so the trailing "-MIT" / "-Apache-2.0" must not classify
# it as permissive.
_NON_OSS_MARKERS = ("functional source license",)
# Only the full identifier: a bare "FSL-1.1" can be a project's name in a copyright line.
_NON_OSS_ID_RE = re.compile(r"\bfsl-\d+\.\d+-(?:mit|alv2|apache-2\.0)\b")


# A semicolon, a line break or a sentence end: a license's terms, not a short choice such as "MIT OR FSL".
_PROSE_RE = re.compile(r"[;\n]|\.\s")


def _names_non_oss_license(text: str) -> bool:
    lowered = text.lower()
    return bool(_NON_OSS_ID_RE.search(lowered)) or any(
        _contains_marker(lowered, marker, versions=False) for marker in _NON_OSS_MARKERS
    )


def categorize_license(license_text: str | None, versions: bool = True) -> str:
    if not license_text:
        return "unknown"
    category = _categorize_spdx_expression(license_text)
    if category is not None:
        return category
    # The terms of an FSL text use the word "or" and name the future license after it, so prose is not split.
    if _PROSE_RE.search(license_text) and _names_non_oss_license(license_text):
        return "unknown"
    # Not a well-formed expression ("GPL v3 or MIT License", a license file's text): read it by its words.
    alternatives = _SPDX_OR_SPLIT_RE.split(license_text)
    if len(alternatives) > 1:
        results = [categorize_license(alt, versions) for alt in alternatives]
        return min(results, key=lambda category: _PERMISSIVENESS_RANK[category])
    text = license_text.lower()
    if _names_non_oss_license(text):
        return "unknown"
    if any(_contains_marker(text, marker, versions) for marker in _AGPL_MARKERS):
        return "copyleft-strong"
    if any(_contains_marker(text, marker, versions) for marker in _LGPL_MARKERS):
        return "copyleft-weak"
    if any(_contains_marker(text, marker, versions) for marker in _GPL_MARKERS):
        return "copyleft-strong"
    if any(_contains_marker(text, marker, versions) for marker in _WEAK_COPYLEFT_MARKERS):
        return "copyleft-weak"
    if any(_contains_marker(text, marker, versions) for marker in _PERMISSIVE_MARKERS):
        return "permissive"
    return "unknown"


def _categorize_license_file_text(text: str) -> str:
    # License file bodies are much longer than an SPDX-style string, but the
    # canonical templates for every common license open with a distinctive,
    # near-universal title line (verified against this repo's own real LICENSE
    # file, which opens with exactly "Apache License\nVersion 2.0" as asserted
    # in the test for it) - reusing the same keyword categorizer on just that
    # opening slice is simpler than a second, license-file-specific vocabulary
    # and catches the same common cases.
    # A body mentions other licenses in passing ("compatible with GPLv2"), so no attached versions here.
    return categorize_license(text[:2000], versions=False)


def _license_from_classifiers(classifiers: object) -> tuple[str, str] | None:
    """Return (category, classifier) for the most permissive recognized License :: classifier."""
    best: tuple[str, str] | None = None
    for entry in list_or_empty(classifiers):
        if not isinstance(entry, str):
            continue
        cleaned = entry.strip()
        if not cleaned.startswith("License ::"):
            continue
        category = categorize_license(cleaned.rsplit("::", 1)[-1].strip())
        if category == "unknown":
            continue
        if best is None or _PERMISSIVENESS_RANK[category] < _PERMISSIVENESS_RANK[best[0]]:
            best = (category, cleaned)
    return best


def detect_repo_license(repo_path: Path) -> dict:
    pyproject = repo_path / "pyproject.toml"
    if pyproject.exists():
        try:
            data = tomllib.loads(read_text_lenient(pyproject, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES))
        except (tomllib.TOMLDecodeError, RecursionError):
            data = {}
        project = dict_or_empty(data.get("project"))
        license_field = project.get("license")
        if isinstance(license_field, str):
            return {
                "category": categorize_license(license_field),
                "detected_from": f"pyproject.toml: {license_field}",
            }
        if isinstance(license_field, dict) and isinstance(license_field.get("text"), str):
            return {
                "category": categorize_license(license_field["text"]),
                "detected_from": f"pyproject.toml: {license_field['text']}",
            }
        poetry = dict_or_empty(dict_or_empty(data.get("tool")).get("poetry"))
        poetry_license = poetry.get("license")
        if isinstance(poetry_license, str) and poetry_license.strip():
            value = poetry_license.strip()
            return {
                "category": categorize_license(value),
                "detected_from": f"pyproject.toml: {value}",
            }
        for classifiers in (project.get("classifiers"), poetry.get("classifiers")):
            classifier_match = _license_from_classifiers(classifiers)
            if classifier_match is not None:
                category, classifier = classifier_match
                return {
                    "category": category,
                    "detected_from": f"pyproject.toml: {classifier}",
                }

    setup_cfg = repo_path / "setup.cfg"
    if setup_cfg.exists():
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(setup_cfg.read_text(encoding="utf-8", errors="ignore"))
        except configparser.Error:
            parser = None
        if parser is not None and parser.has_section("metadata"):
            for option in ("license", "license_expression"):
                value = parser.get("metadata", option, fallback="").strip()
                if value:
                    return {
                        "category": categorize_license(value),
                        "detected_from": f"setup.cfg: {value}",
                    }

    package_json = repo_path / "package.json"
    if package_json.exists():
        try:
            data = json.loads(read_text_lenient(package_json, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES))
        except (json.JSONDecodeError, RecursionError):
            data = {}
        license_field = dict_or_empty(data).get("license")
        if isinstance(license_field, str):
            return {
                "category": categorize_license(license_field),
                "detected_from": f"package.json: {license_field}",
            }

    # Every one of these 5 has a working dependency-license fetcher already
    # in this same file (_fetch_crates_license, _fetch_packagist_license,
    # _fetch_rubygems_license, _fetch_nuget_license, _fetch_maven_license) -
    # but the repo's-OWN-license path above only ever checked pyproject.toml
    # and package.json, so a Rust/PHP/Ruby/C#/Java repo with a real,
    # machine-readable license field fell all the way through to the
    # LICENSE-file text fallback (or "unknown" with no LICENSE file at all),
    # despite this scanner otherwise fully supporting all 12 of these
    # languages. Confirmed as a real, silent gap by direct testing, not
    # hypothetical - the same "one ecosystem quietly unhandled while its
    # siblings work" shape already found for Gin route groups this session.
    cargo_toml = repo_path / "Cargo.toml"
    if cargo_toml.exists():
        try:
            data = tomllib.loads(read_text_lenient(cargo_toml, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES))
        except (tomllib.TOMLDecodeError, RecursionError):
            data = {}
        license_field = dict_or_empty(data.get("package")).get("license")
        if isinstance(license_field, str):
            return {
                "category": categorize_license(license_field),
                "detected_from": f"Cargo.toml: {license_field}",
            }

    composer_json = repo_path / "composer.json"
    if composer_json.exists():
        try:
            data = json.loads(read_text_lenient(composer_json, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES))
        except (json.JSONDecodeError, RecursionError):
            data = {}
        license_field = dict_or_empty(data).get("license")
        # Composer's schema allows a bare string or a dual/multi-license
        # array ("license": ["MIT", "GPL-2.0"]) - the same real "you may
        # comply under whichever you prefer" choice an SPDX "OR"
        # expression represents, just spelled as a JSON array instead of
        # a string. Real bug found via audit: this used to just take
        # array[0] - not "most permissive", genuinely arbitrary, entirely
        # dependent on how the package's own author happened to order the
        # array. Joining into an "A OR B" string and handing it to
        # categorize_license (which now resolves an OR expression to its
        # most permissive alternative, see that function's own fix) makes
        # this order-independent instead of order-dependent, and matches
        # _fetch_packagist_license's identical fix below for the same
        # shape from Packagist's own API response.
        if isinstance(license_field, list) and license_field:
            license_field = " OR ".join(x for x in license_field if isinstance(x, str))
        if isinstance(license_field, str) and license_field:
            return {
                "category": categorize_license(license_field),
                "detected_from": f"composer.json: {license_field}",
            }

    for gemspec in sorted(repo_path.glob("*.gemspec")):
        text = read_text_lenient(gemspec, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES)
        # Drop full-line Ruby comments before searching - otherwise a
        # commented-out assignment (a stale `# s.license = "GPL-3.0"` left
        # behind from an earlier relicensing, a real thing to find in a
        # gemspec's history) can be the first match _GEMSPEC_LICENSE_RE
        # finds if it appears before the real, active assignment,
        # fabricating the wrong repo license entirely. Only strips a line
        # whose first non-whitespace character is "#" - not an inline
        # trailing comment - since a license string is never expected to
        # contain a literal "#" itself, this is enough without a full
        # Ruby-comment/string-literal parse.
        active_text = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        match = _GEMSPEC_LICENSE_RE.search(active_text)
        if match:
            return {
                "category": categorize_license(match.group(1)),
                "detected_from": f"{gemspec.name}: {match.group(1)}",
            }

    for csproj in sorted(repo_path.rglob("*.csproj")):
        text = read_text_lenient(csproj, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES)
        match = _CSPROJ_LICENSE_EXPRESSION_RE.search(text)
        if match and match.group(1).strip():
            rel = csproj.relative_to(repo_path).as_posix()
            expression = match.group(1).strip()
            return {
                "category": categorize_license(expression),
                "detected_from": f"{rel}: {expression}",
            }

    pom_xml = repo_path / "pom.xml"
    if pom_xml.exists():
        try:
            root = ElementTree.fromstring(read_text_lenient(pom_xml, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES))
        except (ElementTree.ParseError, RecursionError):
            root = None
        if root is not None:
            # A real, hand-written repo pom.xml doesn't always declare the
            # xmlns Maven Central's own served POMs always carry -
            # namespaced lookup first, falling back to a bare (no-prefix)
            # lookup so an unnamespaced pom.xml isn't silently missed.
            license_name = root.find(".//m:licenses/m:license/m:name", _MAVEN_POM_NS)
            if license_name is None:
                license_name = root.find(".//licenses/license/name")
            if license_name is not None and license_name.text and license_name.text.strip():
                text = license_name.text.strip()
                return {"category": categorize_license(text), "detected_from": f"pom.xml: {text}"}

    # LICENSE.rst added after this benchmark's real-repo stress test:
    # Flask's own real repo uses exactly this filename (a common
    # convention for reStructuredText-docs-style Python projects) and
    # was invisible to this list entirely.
    for filename in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE.rst", "COPYING"):
        candidate = repo_path / filename
        if candidate.exists():
            text = read_text_lenient(candidate, errors="ignore", max_bytes=_MAX_REPO_LICENSE_FILE_BYTES)
    # LICENCE (British spelling), LICENSE-MIT/LICENSE-APACHE (the Rust
    # dual-license convention), and COPYING variants are the same
    # convention under a different spelling - a repo using only one of
    # those was invisible to this list (#2026).
    license_filenames = (
    "LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE.rst",
    "LICENSE.markdown", "LICENSE.adoc",
    "LICENCE", "LICENCE.md", "LICENCE.txt", "LICENCE.rst",
    "LICENSE-MIT", "LICENSE-APACHE",
    "UNLICENSE", "UNLICENSE.txt",
    "COPYING", "COPYING.md", "COPYING.txt",
    )
    # Match names case-insensitively by listing the directory once:
    # license, License.txt and licence are the same convention under a
    # different case, and a case-sensitive lookup misses them on Linux.
    # An exact canonical spelling wins over a differently cased
    # duplicate where both can coexist.
    try:
        entries = sorted(repo_path.iterdir(), key=lambda entry: entry.name)
    except OSError:
        entries = []
    entries_by_lower_name = {}
    for entry in entries:
        entries_by_lower_name.setdefault(entry.name.casefold(), []).append(entry)
    for filename in license_filenames:
        candidates = entries_by_lower_name.get(filename.casefold(), [])
        # Prefer the exact canonical spelling, then fall back through any
        # case variants. A directory or unrecognized exact-case file must
        # not hide another usable spelling of the same license name.
        candidates = sorted(candidates, key=lambda entry: (entry.name != filename, entry.name))
        for candidate in candidates:
            # is_file(), not exists(): a directory (or FIFO/device) carrying
            # a license filename in a scanned, untrusted repo must not be
            # opened - read_text() on a directory raises, and on a FIFO it
            # blocks until a writer appears.
            if not candidate.is_file():
                continue
            text = candidate.read_text(encoding="utf-8", errors="ignore")
            category = _categorize_license_file_text(text)
            # An FSL file is read, not passed over: the MIT file beside it is only the license it turns into later.
            if category == "unknown" and not _names_non_oss_license(text[:2000]):
                continue
            if filename == "LICENSE-MIT":
                # The Rust dual-license pair means "either license", the
                # same choice an SPDX "MIT OR Apache-2.0" expression makes:
                # categorize both and keep the more permissive result,
                # naming both files.
                apache_candidates = entries_by_lower_name.get("license-apache", [])
                apache_candidates = sorted(
                    apache_candidates,
                    key=lambda entry: (entry.name != "LICENSE-APACHE", entry.name),
                )
                for apache in apache_candidates:
                    if not apache.is_file():
                        continue
                    apache_category = _categorize_license_file_text(
                        apache.read_text(encoding="utf-8", errors="ignore")
                    )
                    if apache_category == "unknown":
                        continue
                    category = min(
                        category,
                        apache_category,
                        key=lambda name: _PERMISSIVENESS_RANK[name],
                    )
                    return {
                        "category": category,
                        "detected_from": f"{candidate.name}, {apache.name} text match",
                    }
            return {"category": category, "detected_from": f"{candidate.name} text match"}
    return {"category": "unknown", "detected_from": None}


def _fetch_pypi_license(name: str, version: str, timeout: int) -> str | None:
    request = urllib.request.Request(PYPI_URL_TEMPLATE.format(name=name, version=version))
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    info = data.get("info", {})
    license_expression = info.get("license_expression")
    if isinstance(license_expression, str) and license_expression.strip():
        return license_expression
    license_field = info.get("license")
    if license_field and license_field.strip().upper() not in ("", "UNKNOWN"):
        return license_field
    for classifier in info.get("classifiers", []):
        if classifier.startswith("License ::"):
            return classifier.rsplit("::", 1)[-1].strip()
    return None


def _fetch_npm_license(name: str, version: str, timeout: int) -> str | None:
    request = urllib.request.Request(NPM_URL_TEMPLATE.format(name=name, version=version))
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    license_field = data.get("license")
    if isinstance(license_field, str):
        return license_field
    if isinstance(license_field, dict):
        return license_field.get("type")
    return None


def _fetch_go_license(name: str, version: str, timeout: int) -> str | None:
    url = f"https://pkg.go.dev/v1beta/package/{name}?version={version}&licenses=true"
    request = urllib.request.Request(url)
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    licenses = data.get("licenses", [])
    if licenses and licenses[0].get("types"):
        return licenses[0]["types"][0]
    return None


def _fetch_crates_license(name: str, version: str, timeout: int) -> str | None:
    request = urllib.request.Request(
        f"https://crates.io/api/v1/crates/{name}/{version}",
        headers={"User-Agent": "aletheore (https://github.com/Aletheore/Aletheore)"},
    )
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    return data.get("version", {}).get("license")


# A very common real Maven convention (Guava's own pom.xml uses it,
# confirmed directly): the <licenses> block lives on a shared <parent>
# POM, not the artifact's own - the artifact pom.xml's own comment even
# says why ("copied from the parent pom because..."). A single-level
# fetch missed this entirely: Guava, Guava-testlib, and Protobuf-java (a
# different Google project with the same parent-POM convention) all came
# back "unknown" despite being real, unambiguously Apache-2.0-licensed
# artifacts, found while stress-testing this benchmark against a real
# repo (gson, whose own pom.xml pins all three). Bounded depth (real
# parent chains are 1-2 levels; this guards against an unexpected cycle
# or unusually deep chain turning one dependency's lookup into an
# unbounded fetch loop), not unlimited recursion.
_MAVEN_POM_NS = {"m": "http://maven.apache.org/POM/4.0.0"}
_MAVEN_PARENT_LOOKUP_MAX_HOPS = 3


def _fetch_maven_pom(group: str, artifact: str, version: str, timeout: int) -> ElementTree.Element:
    group_path = group.replace(".", "/")
    url = (
        f"https://repo1.maven.org/maven2/{group_path}/{artifact}/{version}/"
        f"{artifact}-{version}.pom"
    )
    request = urllib.request.Request(url)
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        pom_text = response.read()
    return ElementTree.fromstring(pom_text)


def _fetch_maven_license(name: str, version: str, timeout: int) -> str | None:
    group, _, artifact = name.partition(":")
    coordinates = (group, artifact, version)
    for _ in range(_MAVEN_PARENT_LOOKUP_MAX_HOPS):
        group, artifact, version = coordinates
        root = _fetch_maven_pom(group, artifact, version, timeout)
        license_name = root.find(".//m:licenses/m:license/m:name", _MAVEN_POM_NS)
        if license_name is not None and license_name.text:
            return license_name.text.strip()
        parent = root.find("m:parent", _MAVEN_POM_NS)
        if parent is None:
            return None
        parent_group_el = parent.find("m:groupId", _MAVEN_POM_NS)
        parent_artifact_el = parent.find("m:artifactId", _MAVEN_POM_NS)
        parent_version_el = parent.find("m:version", _MAVEN_POM_NS)
        if parent_group_el is None or parent_artifact_el is None or parent_version_el is None:
            return None
        if not (parent_group_el.text and parent_artifact_el.text and parent_version_el.text):
            return None
        next_coordinates = (parent_group_el.text.strip(), parent_artifact_el.text.strip(), parent_version_el.text.strip())
        if next_coordinates == coordinates:
            return None
        coordinates = next_coordinates
    return None


def _fetch_rubygems_license(name: str, version: str, timeout: int) -> str | None:
    request = urllib.request.Request(f"https://rubygems.org/api/v1/gems/{name}.json")
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    licenses = data.get("licenses") or []
    # Real bug found via audit: a dual/multi-licensed gem's `licenses`
    # array is the same real "you may comply under whichever you
    # prefer" choice as an SPDX "OR" expression - taking licenses[0]
    # picked whichever the gem's own author happened to list first, not
    # the most permissive option actually available. Joined into an
    # "A OR B" string, categorize_license (see its own OR-expression
    # fix) resolves this order-independently instead.
    return " OR ".join(l for l in licenses if isinstance(l, str)) or None


def _fetch_packagist_license(name: str, version: str, timeout: int) -> str | None:
    request = urllib.request.Request(f"https://repo.packagist.org/p2/{name}.json")
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        data = json.loads(response.read())
    # Composer's minified format: each entry holds only what differs from the one before it, and "__unset" removes
    # a field. Most entries therefore have no "license" of their own.
    minified = data.get("minified") == "composer/2.0"
    entry: dict = {}
    for listed in data.get("packages", {}).get(name, []):
        entry = {**entry, **listed} if minified else listed
        entry = {key: value for key, value in entry.items() if value != "__unset"}
        # Pins come without the "v" of a tag like "v6.4.0" (see _parse_composer_pins).
        if entry.get("version", "").lstrip("v") == version.lstrip("v"):
            licenses = entry.get("license") or []
            # Same fix as _fetch_rubygems_license above, for the
            # identical dual/multi-license array shape Packagist's own
            # API returns.
            return " OR ".join(l for l in licenses if isinstance(l, str)) or None
    return None


_NUGET_REGISTRATION_URL = "https://api.nuget.org/v3/registration5-semver1/"


def _fetch_nuget_json(url: str, timeout: int) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout, context=_SSL_CONTEXT) as response:
        return json.loads(response.read())


def _nuget_release(version: str) -> tuple[int, ...] | None:
    """(3, 1, 1, 0) from "3.1.1-dev-2", or None when it is not a plain numeric version."""
    parts = version.split("-", 1)[0].split("+", 1)[0].split(".")
    if not all(part.isdecimal() for part in parts):
        return None
    numbers = tuple(int(part) for part in parts)
    return numbers + (0,) * (4 - len(numbers))


def _nuget_page_may_hold(page: dict, version: str) -> bool:
    # Pre-release suffixes are left out of the comparison, so two neighbouring pages can both qualify.
    low, wanted, high = (_nuget_release(text) for text in (page.get("lower", ""), version, page.get("upper", "")))
    if low is None or wanted is None or high is None:
        return True
    return low <= wanted <= high


def _fetch_nuget_license(name: str, version: str, timeout: int) -> str | None:
    data = _fetch_nuget_json(f"{_NUGET_REGISTRATION_URL}{name.lower()}/index.json", timeout)
    for page in data.get("items", []):
        items = page.get("items")
        if items is None:
            # A package with many versions: the index only links to its pages.
            url = page.get("@id", "")
            if not url.startswith(_NUGET_REGISTRATION_URL) or not _nuget_page_may_hold(page, version):
                continue
            items = _fetch_nuget_json(url, timeout).get("items", [])
        for item in items:
            entry = item.get("catalogEntry", {})
            if entry.get("version") == version:
                return entry.get("licenseExpression") or None
    return None


_SWIFT_GITHUB_OWNER_REPO_RE = re.compile(
    r"^github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/([A-Za-z0-9._-]+)$"
)


def _fetch_swift_license(name: str, version: str, timeout: int) -> str | None:
    """Swift has no centralized package-registry license API the way
    PyPI/npm/crates.io do - SwiftPM dependencies are consumed directly from
    their git host, not published to an index. GitHub's own Contents API
    ("/repos/{owner}/{repo}/license", confirmed empirically against a real
    package) is the real, free source used here instead; only GitHub-hosted
    packages are resolvable this way (the overwhelming majority of real
    Swift dependencies), matching `name`'s "github.com/owner/repo" shape
    from _parse_swift_package_resolved_pins.

    `name` traces back to Package.resolved's own "location" field - real
    content from the scanned repository, not a value this codebase
    controls. A prefix check alone (`name.startswith("github.com/")`) is
    exactly the "incomplete URL substring sanitization" class CodeQL
    flagged here: it doesn't rule out a crafted value like
    "github.com/@attacker.example/x" still passing (the classic
    trusted-domain-as-userinfo trick, though the request host here is
    always the hardcoded api.github.com regardless, not attacker-derived -
    fixing the check anyway rather than arguing the specific blast radius,
    since a security product's own dependency code is exactly where this
    should be provably correct, not just currently-not-exploitable). A
    single fullmatch against an anchored owner/repo shape closes it -
    nothing this doesn't explicitly allow can reach the URL built below.
    """
    match = _SWIFT_GITHUB_OWNER_REPO_RE.fullmatch(name)
    if match is None:
        return None
    owner_repo = f"{match.group(1)}/{match.group(2)}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "aletheore (https://github.com/Aletheore/Aletheore)",
    }
    for ref in (version, f"v{version}", None):
        url = f"https://api.github.com/repos/{owner_repo}/license"
        if ref:
            url += f"?ref={ref}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        license_info = data.get("license") or {}
        spdx_id = license_info.get("spdx_id")
        return spdx_id if spdx_id and spdx_id != "NOASSERTION" else None
    return None


_LICENSE_FETCHERS = {
    "PyPI": _fetch_pypi_license,
    "npm": _fetch_npm_license,
    "Go": _fetch_go_license,
    "crates.io": _fetch_crates_license,
    "Maven": _fetch_maven_license,
    "RubyGems": _fetch_rubygems_license,
    "Packagist": _fetch_packagist_license,
    "NuGet": _fetch_nuget_license,
    "SwiftURL": _fetch_swift_license,
}


class _LicenseLookupFailed(Exception):
    """The registry could not be asked, which says nothing about the package and must not be cached."""


def _fetch_one_license(pin: tuple[str, str, str], timeout: int) -> str | None:
    name, version, ecosystem = pin
    fetcher = _LICENSE_FETCHERS.get(ecosystem)
    if fetcher is None:
        return None
    try:
        return fetcher(name, version, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return None  # the registry does not have it: a private or removed package
        raise _LicenseLookupFailed from exc
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        ElementTree.ParseError,
    ) as exc:
        # A single package's registry lookup failing (network hiccup, the
        # package removed, a malformed response) isn't the same as the whole
        # check being unreachable - it's reported as an "unknown" finding
        # rather than silently dropped or failing everything else.
        raise _LicenseLookupFailed from exc


def _license_cache_key(ecosystem: str, name: str, version: str) -> str:
    # PyPI answers cached before license_expression was read can name the wrong license.
    ecosystem = "PyPI-expression" if ecosystem == "PyPI" else ecosystem
    return f"{ecosystem}|{name}|{version}"


def _load_license_cache(cache_path: Path) -> dict[str, dict]:
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _save_license_cache(cache_path: Path, cache: dict[str, dict]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
    except (OSError, UnicodeEncodeError):
        # Best-effort: a failure to persist the cache must never fail the
        # license check itself - it only costs the next scan (of this or any
        # other repo) its cache hit, not correctness. Same explicit-encoding
        # pin as the AIR evidence pair and the vulnerability cache: license
        # metadata (name, author) is arbitrary text, not ASCII-only.
        pass


def _fetch_one_license_cached(
    pin: tuple[str, str, str], timeout: int, cache: dict[str, dict], cache_lock: threading.Lock
) -> str | None:
    name, version, ecosystem = pin
    key = _license_cache_key(ecosystem, name, version)
    cached = cache.get(key)
    if cached is not None:
        ttl = _LICENSE_CACHE_TTL_SECONDS if cached.get("license") else _NO_LICENSE_CACHE_TTL_SECONDS
        if time.time() - cached.get("cached_at", 0) < ttl:
            return cached.get("license")

    try:
        license_text = _fetch_one_license(pin, timeout)
    except _LicenseLookupFailed:
        return None
    # A plain `cache[key] = ...` here (distinct key per pin, atomic under
    # the GIL) used to be enough on its own - but check_dependency_licenses
    # abandons any worker still stuck past LICENSE_FETCH_WALL_CLOCK_TIMEOUT_
    # SECONDS (shutdown(wait=False), see there for why) rather than waiting
    # for it to exit. That abandoned thread is still running and can land
    # this same write at any point after the main thread moves on -
    # including while it's iterating `cache` whole to serialize it in
    # _save_license_cache. A dict mutating size mid-iteration raises
    # RuntimeError there, turning "degrades to license: None" into a real
    # crash of the whole check. The lock only needs to guard the two places
    # that actually touch dict *shape* (this insert, and the snapshot taken
    # before saving) - not the network fetch itself, so it costs nothing.
    with cache_lock:
        cache[key] = {"license": license_text, "cached_at": time.time()}
    return license_text


def check_dependency_licenses(
    repo_path: Path,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    on_progress: Callable[[int, int, str], None] | None = None,
    cache_path: Path | None = None,
) -> dict:
    # Resolved inside the function body (not as the default argument value
    # itself) so a test monkeypatching DEFAULT_LICENSE_CACHE_PATH actually
    # takes effect - a default argument's value is bound once at function
    # definition time, before any test ever runs.
    if cache_path is None:
        cache_path = DEFAULT_LICENSE_CACHE_PATH
    try:
        repo_license = detect_repo_license(repo_path)
        pins, manifests_by_pin, pin_info = collect_pins(repo_path)
    except OSError as exc:
        # Same reasoning as check_vulnerabilities' identical guard in
        # vulnerabilities.py: none of the _parse_*_pins() functions (or
        # detect_repo_license) guard their own read_text() calls against a
        # manifest disappearing between its exists() check and the read (a
        # real TOCTOU race on any OS), or against a path exceeding
        # Windows' legacy MAX_PATH limit - a failure here used to crash the
        # whole scan instead of just leaving license data unavailable.
        return {
            "checked": False,
            "reason": f"could not read a dependency manifest: {exc}",
            "repo_license": {"category": "unknown", "detected_from": None},
            "findings": [],
        }
    if not pins:
        return {
            "checked": True, "reason": None, "repo_license": repo_license, "findings": [],
            **_pin_info_fields(pin_info),
        }

    findings = []
    cache = _load_license_cache(cache_path)
    # Each registry lookup is an independent blocking HTTP call - a thread
    # pool overlaps their network wait time instead of paying it serially.
    # Submitted individually (not executor.map, whose iterator yields
    # results in submission order - one stuck fetch at position N blocks
    # every result after it from ever being reported, even though later
    # threads already finished; see LICENSE_FETCH_WALL_CLOCK_TIMEOUT_SECONDS
    # for why "stuck" is a real, not theoretical, failure mode here).
    # future.result(timeout=...) bounds how long THIS function waits for
    # each pin without needing to interrupt whatever the worker thread is
    # actually blocked on - that thread is abandoned (Python has no way to
    # forcibly kill a blocked thread) and left to die on its own eventual
    # socket timeout; shutdown(wait=False) below means this function
    # returns promptly rather than blocking on that stray thread to exit.
    cache_lock = threading.Lock()
    executor = ContextPropagatingThreadPoolExecutor(max_workers=LICENSE_CHECK_CONCURRENCY)
    try:
        futures = []
        threads_exhausted = False
        inline_deadline = None
        for pin in pins:
            if not threads_exhausted:
                try:
                    futures.append(executor.submit(_fetch_one_license_cached, pin, timeout, cache, cache_lock))
                    continue
                except RuntimeError:
                    # "can't start new thread": the host's thread limit is
                    # exhausted. submit() queues the work item before it
                    # tries to start a thread, so this one pin may also be
                    # run later by an existing worker - harmless, since the
                    # fetch is idempotent and cached. Stop submitting and
                    # fetch the rest on the calling thread instead of
                    # crashing the whole scan.
                    threads_exhausted = True
                    inline_deadline = time.monotonic() + LICENSE_INLINE_FALLBACK_BUDGET_SECONDS
            future = Future()
            if time.monotonic() >= inline_deadline:
                # Out of inline budget: report this pin as unknown rather
                # than serially blocking the scan for pins x timeout.
                future.set_result(None)
            else:
                try:
                    future.set_result(_fetch_one_license_cached(pin, timeout, cache, cache_lock))
                except Exception as exc:  # noqa: BLE001
                    future.set_exception(exc)
            futures.append(future)
        for index, ((name, version, ecosystem), future) in enumerate(zip(pins, futures), start=1):
            if on_progress is not None:
                on_progress(index, len(pins), name)

            try:
                license_text = future.result(timeout=LICENSE_FETCH_WALL_CLOCK_TIMEOUT_SECONDS)
            except FutureTimeoutError:
                license_text = None

            category = categorize_license(license_text)
            if category != "permissive":
                findings.append(
                    {
                        "ecosystem": ecosystem,
                        "package": name,
                        "installed_version": version,
                        "license": license_text,
                        "category": category,
                        "manifests": manifests_by_pin.get((name, version, ecosystem), ["."]),
                    }
                )
    finally:
        executor.shutdown(wait=False)
    # Snapshot under the same lock rather than handing `cache` itself to
    # _save_license_cache - an abandoned worker thread can still be alive
    # past shutdown(wait=False) and land a write while this iterates it to
    # serialize (see _fetch_one_license_cached). dict(cache) here is a
    # single, fast, lock-held copy; the slower json.dumps + disk write below
    # runs outside the lock so it never blocks a worker's own brief insert.
    with cache_lock:
        cache_snapshot = dict(cache)
    _save_license_cache(cache_path, cache_snapshot)

    return {
        "checked": True, "reason": None, "repo_license": repo_license, "findings": findings,
        **_pin_info_fields(pin_info),
    }
