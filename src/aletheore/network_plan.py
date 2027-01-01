"""Local-only disclosure of the configured deterministic scan's network paths."""

import os
import shutil
from urllib.parse import urlsplit

from aletheore.preferences import is_crash_reporting_enabled
from aletheore.static_analysis.semgrep_scanner import _semgrep_disabled


def _configured_hostname(value: str) -> str | None:
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return None
        return parsed.hostname.lower()
    except ValueError:
        return None


def scan_network_plan(*, vulnerabilities: bool, licenses: bool, static_analysis: bool, exact_edges: bool = False) -> list[dict]:
    """Describe potential traffic, not a packet trace or a request-count estimate."""
    semgrep = static_analysis and not _semgrep_disabled() and bool(shutil.which("semgrep"))
    sonar = static_analysis and bool(os.environ.get("SONARQUBE_HOST_URL")) and bool(shutil.which("sonar-scanner"))
    plan = [
        {
            "service": "dependency advisories",
            "enabled": vulnerabilities,
            "domains": ["api.osv.dev"],
            "sends": "Dependency ecosystems, package names and versions; batch queries plus vulnerability-detail requests. Actual traffic depends on dependencies and cache.",
            "disable": "--no-check-vulnerabilities",
        },
        {
            "service": "Package registries / GitHub license API",
            "enabled": licenses,
            "domains": [
                "pypi.org", "registry.npmjs.org", "pkg.go.dev", "crates.io",
                "repo1.maven.org", "rubygems.org", "repo.packagist.org", "api.nuget.org", "api.github.com",
            ],
            "sends": "Dependency names and versions to ecosystem registries (including PyPI, npm, Go, crates.io, Maven, RubyGems, Packagist, NuGet) or GitHub for Swift licenses; cache may avoid requests.",
            "disable": "--no-check-licenses",
        },
        {
            "service": "Semgrep",
            "enabled": semgrep,
            "domains": [],
            "sends": "Installed scanner uses --config=auto: registry rule downloads and Semgrep-controlled metrics. This wrapper does not disable metrics; third-party configuration governs additional behavior.",
            "disable": "ALETHEORE_DISABLE_SEMGREP=1 or --no-check-static-analysis",
        },
        {
            "service": "SonarQube",
            "enabled": sonar,
            "domains": [host] if sonar and (host := _configured_hostname(os.environ["SONARQUBE_HOST_URL"])) else [],
            "sends": "Installed sonar-scanner submits analysis data, potentially including source, to the configured SonarQube server; polls task status and retrieves issues. Server URL and credentials are not printed here.",
            "disable": "unset SONARQUBE_HOST_URL or --no-check-static-analysis",
        },
        {
            "service": "Sentry crash reporting",
            "enabled": is_crash_reporting_enabled(),
            "domains": ["o4512209917444096.ingest.de.sentry.io"],
            "sends": "On an unexpected CLI crash only: scrubbed diagnostic exception data. No general usage reporting from Aletheore; exception messages may contain repository-derived details.",
            "disable": "ALETHEORE_CRASH_REPORTING=0 or aletheore config crash-reporting off",
        },
        {
            "service": "Package registries (dependency metadata)",
            "enabled": static_analysis,
            "domains": [
                "registry.npmjs.org", "pypi.org", "proxy.golang.org", "crates.io",
                "search.maven.org", "rubygems.org", "packagist.org", "repo.packagist.org",
                "api.nuget.org", "api.github.com",
            ],
            "sends": "Dependency names and versions to public registries for confusion and lifecycle checks; bounded by lookup caps and cache.",
            "disable": "--no-check-static-analysis",
        },
    ]
    if exact_edges:
        plan.append({
            "service": "Aletheore exact-edge tooling",
            "enabled": exact_edges,
            "sends": "Nothing about your repository. The first time a language needs it, one pinned, checksum-verified "
                     "download of the tool and its language runtime (hundreds of MB) from the vendor's official release page "
                     "(GitHub, npm, NuGet, nodejs.org, go.dev, Adoptium, Microsoft, rust-lang.org) into ~/.aletheore/indexers; "
                     "after that it runs locally from the cache.",
            "disable": "--no-exact-edges, ALETHEORE_NO_EXACT_EDGES=1, or ALETHEORE_NO_INDEXER_DOWNLOAD=1 to use only what is already cached",
        })
    return plan


_SHIELD_OFF = "ALETHEORE_SHIELD_OFFLINE=1 or registry_lookups: false in the shield config"


def shield_network_plan(*, registry_lookups: bool) -> list[dict]:
    """Describe the package-registry lookups Shield's guard may make."""
    sends = (
        "Only the package name of each newly added dependency, to check that it exists and when it was first published. "
        "Never versions, repository names, file paths or source code."
    )
    return [
        {"service": "PyPI registry", "enabled": registry_lookups, "sends": sends, "disable": _SHIELD_OFF},
        {"service": "npm registry", "enabled": registry_lookups, "sends": sends, "disable": _SHIELD_OFF},
    ]
