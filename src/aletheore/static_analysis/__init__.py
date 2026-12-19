import hashlib
import re
from pathlib import Path

from aletheore.network_audit import ContextPropagatingThreadPoolExecutor
from aletheore.safe_io import read_text_or_none
from aletheore.static_analysis.bandit_scanner import check_bandit
from aletheore.static_analysis.bearer_scanner import check_bearer
from aletheore.static_analysis.cli_docs_scanner import check_cli_docs
from aletheore.static_analysis.dependency_lockfile_scanner import check_dependency_lockfiles
from aletheore.static_analysis.dependency_lifecycle_scanner import check_dependency_lifecycle
from aletheore.static_analysis.duplicate_code_scanner import find_duplicate_code_blocks
from aletheore.static_analysis.environment_variable_scanner import check_environment_variables
from aletheore.static_analysis.event_contract_scanner import check_event_contracts
from aletheore.static_analysis.feature_flag_scanner import check_feature_flag_drift
from aletheore.static_analysis.gosec_scanner import check_gosec
from aletheore.static_analysis.internationalization_scanner import check_internationalization
from aletheore.static_analysis.joern_scanner import check_joern
from aletheore.static_analysis.language_tools import check_language_tools
from aletheore.static_analysis.lock_order_scanner import find_lock_order_inversions
from aletheore.static_analysis.migration_safety_scanner import check_migration_safety
from aletheore.static_analysis.parser_cap_hint_scanner import find_sibling_parser_cap_gaps
from aletheore.static_analysis.pmd_scanner import check_pmd
from aletheore.static_analysis.schema_index_scanner import check_schema_indexes
from aletheore.static_analysis.test_assertion_scanner import check_test_assertions
from aletheore.static_analysis.semgrep_scanner import check_semgrep
from aletheore.static_analysis.sonarqube_scanner import check_sonarqube
from aletheore.static_analysis.trivy_scanner import check_trivy
from aletheore.static_analysis.vendored_code_scanner import check_vendored_code

_MAX_FINGERPRINT_SOURCE_BYTES = 2 * 1024 * 1024

# Semgrep/gosec/Bandit/Trivy are stateless CLI subprocess calls with no
# infra dependency and bounded, predictable runtime - real value
# demonstrated live (docs/audits/deterministic_scanner_evaluation.md), on
# by default the same way dependency_vulnerabilities/dependency_licenses
# already are. Trivy specifically real-timed on this repo before being
# added here, not assumed safe by category alone (2026-09-21): 3.15s on
# the github-app/ subtree (241 files), 10.46s on the real full ~3,331-file
# tree - well-scaling, not the pathological blowup Bearer's own real
# timing showed at the same jump (18.7s -> 300s+). Caught a real, live
# OpenAI API key in this repo's own .env that secrets.py has zero pattern
# coverage for (confirmed: grep -i openai src/aletheore/secrets.py matches
# nothing), and real Dockerfile misconfigurations detect_infrastructure
# structurally cannot produce (pure file-inventory, no misconfig
# analysis) - real, demonstrated value, not just a plausible addition.
# PMD is the same real-timed-first-then-decided addition (2026-09-21):
# 2.74s on google/gson (264 real Java files), 5.0s on apache/commons-lang
# (629 files) - well-scaling, no JVM-startup-blowup problem. Its default
# bestpractices+errorprone+security ruleset combo was NOT trustworthy
# as-is though: unfiltered against gson it produced 3,582 violations, 70%
# of them two JUnit-authoring-convention rules (WrongTestAnnotation,
# UnitTestContainsTooManyAsserts) flagging test-code style, not bugs, and
# CloseResource (a real bug-class rule in principle) sampled as a real
# false positive on the same repo (flagged a JsonTreeWriter - an in-memory
# tree builder whose close() is a no-op, not a real I/O resource). See
# pmd_scanner.py's _NOISY_RULES for the full, evidence-based exclude list -
# the remaining ~271 findings on that same repo were spot-checked as
# bug-shaped before trusting them.
# Bearer, Joern, and SonarQube are each opt-in, for different real reasons
# found live: SonarQube per the integration scope doc's hosting-cost
# tradeoff; Bearer because its full-repo runtime doesn't scale cleanly
# with repo size (18.7s on a 241-file subtree, still running past 300s on
# this repo's real ~3,331-file tree); Joern because a CPG build is real
# JVM-startup-plus-parsing cost (several real seconds even for one
# mid-sized package) and requires a whole separate toolchain most installs
# won't have. See cli.py's interactive ask-and-warn prompt for how Bearer
# specifically is opted into; Joern and SonarQube are flag/env-var opt-in
# without a prompt, since neither is likely to be installed/configured by
# default at all.
_SCANNERS = (
    ("dependency_lockfiles", check_dependency_lockfiles),
    ("dependency_lifecycle", check_dependency_lifecycle),
    ("schema_indexes", check_schema_indexes),
    ("duplicate_code", find_duplicate_code_blocks),
    ("lock_order", find_lock_order_inversions),
    ("semantic_hints", find_sibling_parser_cap_gaps),
    ("test_assertions", check_test_assertions),
    ("cli_docs", check_cli_docs),
    ("semgrep", check_semgrep),
    ("gosec", check_gosec),
    ("bandit", check_bandit),
    ("trivy", check_trivy),
    ("pmd", check_pmd),
    ("environment_variables", check_environment_variables),
    ("feature_flags", check_feature_flag_drift),
    ("event_contracts", check_event_contracts),
    ("migration_safety", check_migration_safety),
    ("internationalization", check_internationalization),
    ("vendored_code", check_vendored_code),
)


# One optional scanner, its own opt-in bool flag, and its own skip-reason
# when not opted into - kept as a tuple of (name, flag, scanner, skip
# reason) rather than three near-identical if/else blocks. SonarQube isn't
# here: it's gated by a host_url, not a plain bool, and always runs last.
_OPTIONAL_SCANNERS = (
    (
        "bearer",
        check_bearer,
        "skipped (opt-in - pass --check-bearer to include it; useful but "
        "can take significantly longer than the other scanners on a large repo)",
    ),
    (
        "joern",
        check_joern,
        "skipped (opt-in - pass --check-joern to include it; requires Joern installed "
        "separately, and a CPG build is real per-scan JVM/parsing cost, not a fast "
        "stateless subprocess call like the other scanners here)",
    ),
)


def _run_scanner_safely(name: str, scanner, *args, **kwargs) -> dict:
    """Real bug found via audit (2026-09-21): every scanner here already
    self-skips gracefully ({"checked": False, "reason": ...}) for its own
    EXPECTED failure modes (tool not installed, no matching source, CLI
    exits non-zero), but nothing guarded against an UNEXPECTED one - a
    parsing bug on a real tool's malformed-but-valid-JSON output (e.g. an
    explicit `null` in a field a scanner's own parser assumed present, see
    semgrep_scanner.py's fix the same night this was found) would raise
    straight out of this loop and abort the whole static-analysis pass,
    not just that one tool's contribution - contradicting the "each
    scanner self-skips gracefully" design promise every other failure mode
    here honors."""
    try:
        return scanner(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {
            "checked": False,
            "reason": f"{name} raised an unexpected error: {type(exc).__name__}: {exc}",
            "findings": [],
        }


def _content_fingerprint(repo_path: Path, path: str, line: int, file_cache: dict[str, list[str] | None]) -> str | None:
    """Hash of the 3-line window (line-1, line, line+1, each trimmed) around
    a finding's own reported line, read from the checkout while it's still
    on disk here - this is history.py's one alternative to matching a
    static-analysis finding's identity on its exact line number (see
    _static_analysis_identity there). An unrelated edit earlier in the same
    file shifts every later finding's line number without changing what's
    actually on that line; this fingerprint doesn't move when the line
    doesn't move with it, only when the surrounding content itself does.

    Returns None - no fingerprint, history.py falls back to its old
    line-based identity - when there's nothing real to hash: no real line
    (the misconfig-finding case _static_analysis_annotations in jobs.py
    already special-cases, e.g. a Dockerfile-wide finding with no single
    offending line), the path isn't readable as UTF-8 text, or the line
    number is past the end of the file.

    Known, accepted imprecision, same class as dismissed_findings.py's own
    issue-text fingerprint: two genuinely different findings that happen to
    sit on identical surrounding lines (e.g. the same boilerplate repeated
    twice in one file) collapse to the same fingerprint. Narrower than
    hashing the rule's own (often generic, identical-across-every-call-site)
    message text alone would be, but not immune to it.
    """
    if path not in file_cache:
        text = read_text_or_none(
            repo_path / path,
            encoding="utf-8",
            errors="strict",
            max_bytes=_MAX_FINGERPRINT_SOURCE_BYTES,
        )
        file_cache[path] = text.splitlines() if text is not None else None
    lines = file_cache[path]
    if lines is None or line < 1 or line > len(lines):
        return None
    idx = line - 1
    window = [lines[i].strip() if 0 <= i < len(lines) else "" for i in (idx - 1, idx, idx + 1)]
    return hashlib.sha256("\n".join(window).encode()).hexdigest()[:16]


def _add_content_fingerprints(findings: list[dict], repo_path: Path) -> list[dict]:
    file_cache: dict[str, list[str] | None] = {}
    for finding in findings:
        path = finding.get("path")
        line = finding.get("line")
        if isinstance(path, str) and path and isinstance(line, int):
            finding["content_fingerprint"] = _content_fingerprint(repo_path, path, line, file_cache)
        else:
            finding["content_fingerprint"] = None
    return findings


def _finding_tier(finding: dict) -> str:
    if finding.get("hint") is True or str(finding.get("confidence", "")).upper() == "LOW":
        return "INFO"
    confidence = str(finding.get("confidence", "")).upper()
    if confidence in {"HIGH", "MEDIUM"}:
        return confidence
    severity = str(finding.get("severity", "")).lower()
    if severity in {"blocker", "critical"}:
        return "HIGH"
    if severity == "major":
        return "MEDIUM"
    return "INFO"


_FINDING_CATEGORIES = (
    "security", "correctness", "supply-chain", "performance", "portability", "reliability", "other",
)


def _finding_category(finding: dict) -> str:
    category = finding.get("category")
    if isinstance(category, str) and category in _FINDING_CATEGORIES[:-1]:
        return category
    return "other"


def downrank_findings_in_unreachable_modules(static_analysis: dict, dead_code: dict) -> None:
    """Keep findings from graph-unreachable modules visible as non-blocking hints.

    The module graph cannot prove function-level or route-level reachability.
    This only uses the dead-code pass's stronger file-level result (which also
    accounts for recognized entry points and route handlers), and never drops
    findings. Test-only paths are handled independently by Semgrep.
    """
    findings = static_analysis.get("findings")
    unreachable = dead_code.get("unreachable_modules")
    if not isinstance(findings, list) or not isinstance(unreachable, list):
        return
    unreachable_paths = {
        entry.get("path").replace("\\", "/")
        for entry in unreachable
        if isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and entry.get("path")
    }
    if not unreachable_paths:
        return

    changed = False
    for finding in findings:
        if not isinstance(finding, dict) or not isinstance(finding.get("path"), str):
            continue
        path = finding["path"].replace("\\", "/")
        if path not in unreachable_paths:
            continue
        finding["unreachable_module"] = True
        finding["reachability_basis"] = "no imports or recognized entry point in the module graph"
        finding["hint"] = True
        changed = True
    if changed:
        static_analysis["tier_counts"] = {
            tier: sum(_finding_tier(finding) == tier for finding in findings if isinstance(finding, dict))
            for tier in ("HIGH", "MEDIUM", "INFO")
        }


_ROUTE_HANDLER_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*\Z")
_NON_NAMED_ROUTE_HANDLERS = {"unknown", "include(...)", "resources(...)"}
_ROUTE_IMPORT_RESOLUTION_NODE_BUDGET = 250_000


def annotate_route_reachable_findings(
    static_analysis: dict,
    modules: list[dict],
    endpoints: list[dict],
) -> None:
    """Attach route evidence only when a finding is inside a mapped handler.

    Module imports are useful for resolving a named handler imported by a
    route file, but they do not prove that arbitrary functions in those
    modules are called. Therefore a finding is annotated only when its line
    falls inside the uniquely resolved handler's extracted function range.
    Unresolved, inline, ambiguous, and helper-function cases remain unknown.
    """
    findings = static_analysis.get("findings")
    if not isinstance(findings, list) or not findings or not modules or not endpoints:
        return

    modules_by_path = {
        module.get("path"): module
        for module in modules
        if isinstance(module, dict) and isinstance(module.get("path"), str)
    }
    if not modules_by_path:
        return

    route_files = {path for path in modules_by_path}
    reachability_cache: dict[str, set[str]] = {}
    remaining_resolution_nodes = [_ROUTE_IMPORT_RESOLUTION_NODE_BUDGET]
    resolution_cap_hit = [False]

    def imported_closure(start_path: str) -> set[str]:
        cached = reachability_cache.get(start_path)
        if cached is not None:
            return cached
        seen: set[str] = set()
        pending = [start_path]
        while pending and len(seen) < 20_000 and remaining_resolution_nodes[0] > 0:
            current = pending.pop()
            if current in seen:
                continue
            remaining_resolution_nodes[0] -= 1
            seen.add(current)
            module = modules_by_path.get(current)
            if not isinstance(module, dict):
                continue
            imports = module.get("imports", [])
            if isinstance(imports, list):
                pending.extend(
                    imported for imported in imports
                    if isinstance(imported, str) and imported in route_files and imported not in seen
                )
        # Do not resolve handlers from a truncated closure: a duplicate
        # function name beyond the cap could otherwise look unique.
        complete = not pending
        if not complete:
            resolution_cap_hit[0] = True
        result = seen if complete else set()
        reachability_cache[start_path] = result
        return result

    handler_ranges: dict[str, list[tuple[int, int, dict]]] = {}
    for endpoint in endpoints[:5_000]:
        if not isinstance(endpoint, dict) or endpoint.get("unresolved"):
            continue
        endpoint_file = endpoint.get("file")
        handler = endpoint.get("handler")
        if not isinstance(endpoint_file, str) or not isinstance(handler, str):
            continue
        endpoint_file = endpoint_file.replace("\\", "/")
        if handler in _NON_NAMED_ROUTE_HANDLERS or any(token in handler for token in ("<", "...", "lambda", "=>")):
            continue
        # Framework extractors use simple names, receiver.method, or
        # Controller#action. Keep the terminal symbol and reject expressions.
        name = re.split(r"[.:#]", handler.strip())[-1]
        if not _ROUTE_HANDLER_NAME.fullmatch(name):
            continue
        direct_module = modules_by_path.get(endpoint_file)
        candidates: list[tuple[str, dict]] = []
        if isinstance(direct_module, dict):
            direct_symbols = direct_module.get("symbols", {})
            direct_functions = (
                direct_symbols.get("functions", []) if isinstance(direct_symbols, dict) else []
            )
            candidates.extend(
                (endpoint_file, symbol)
                for symbol in direct_functions
                if isinstance(symbol, dict) and symbol.get("name") == name
            )
        # A same-file definition is unambiguous with respect to module
        # resolution and takes precedence over imported names.
        if not candidates:
            reachable_paths = imported_closure(endpoint_file)
            for candidate_path in reachable_paths - {endpoint_file}:
                candidate_module = modules_by_path.get(candidate_path)
                symbols = candidate_module.get("symbols", {}) if isinstance(candidate_module, dict) else {}
                functions = symbols.get("functions", []) if isinstance(symbols, dict) else []
                candidates.extend(
                    (candidate_path, symbol)
                    for symbol in functions
                    if isinstance(symbol, dict) and symbol.get("name") == name
                )
        if len(candidates) != 1:
            continue
        path, symbol = candidates[0]
        start_line, end_line = symbol.get("start_line"), symbol.get("end_line")
        if not isinstance(start_line, int) or not isinstance(end_line, int) or start_line < 1 or end_line < start_line:
            continue
        route = {
            "method": endpoint.get("method"),
            "path": endpoint.get("path"),
            "framework": endpoint.get("framework"),
            "handler": name,
        }
        handler_ranges.setdefault(path, []).append((start_line, end_line, route))

    for finding in findings:
        if not isinstance(finding, dict):
            continue
        path, line = finding.get("path"), finding.get("line")
        if not isinstance(path, str) or not isinstance(line, int):
            continue
        matches = [
            route
            for start_line, end_line, route in handler_ranges.get(path.replace("\\", "/"), [])
            if start_line <= line <= end_line
        ]
        if matches:
            finding["route_handler_context"] = True
            finding["route_context_basis"] = "finding line is inside a uniquely mapped HTTP handler"
            finding["routes"] = matches[:5]

    if resolution_cap_hit[0]:
        skipped = static_analysis.setdefault("tools_skipped", [])
        if isinstance(skipped, list):
            skipped.append({
                "tool": "route_handler_context",
                "reason": "route handler import resolution reached its bounded graph-node budget; remaining handlers were left unannotated",
            })


def check_static_analysis(
    repo_path: Path,
    run_bearer: bool = False,
    run_joern: bool = False,
    sonarqube_host_url: str | None = None,
    run_language_tools: bool = False,
) -> dict:
    findings: list[dict] = []
    tools_run: list[str] = []
    tools_skipped: list[dict] = []
    opted_in = {"bearer": run_bearer, "joern": run_joern}

    # The default scanners are independent external processes, so they run
    # side by side (stage time ~ the slowest tool, not the sum). Results are
    # collected in _SCANNERS order, so output is identical to the sequential
    # path. The hosted worker sets ALETHEORE_DISABLE_PARALLEL_PARSE for its
    # tight memory limit, which keeps them one at a time there.
    from aletheore.scanner.graph import _parallel_parse_disabled

    if _parallel_parse_disabled():
        results = [_run_scanner_safely(name, scanner, repo_path) for name, scanner in _SCANNERS]
    else:
        with ContextPropagatingThreadPoolExecutor(max_workers=len(_SCANNERS)) as executor:
            futures = [
                executor.submit(_run_scanner_safely, name, scanner, repo_path)
                for name, scanner in _SCANNERS
            ]
            results = [future.result() for future in futures]

    for (name, _scanner), result in zip(_SCANNERS, results):
        if result.get("not_applicable"):
            # Nothing for this tool to analyze here: it did not run, so it is
            # not listed as having run.
            tools_skipped.append({"tool": name, "reason": result["not_applicable"]})
        elif result["checked"]:
            tools_run.append(name)
            findings.extend(result["findings"])
            tools_skipped.extend(
                {"tool": name, "reason": reason}
                for reason in result.get("tools_skipped", [])
            )
        else:
            tools_skipped.append({"tool": name, "reason": result["reason"]})

    for name, scanner, skip_reason in _OPTIONAL_SCANNERS:
        if opted_in[name]:
            result = _run_scanner_safely(name, scanner, repo_path)
            if result.get("not_applicable"):
                tools_skipped.append({"tool": name, "reason": result["not_applicable"]})
            elif result["checked"]:
                tools_run.append(name)
                findings.extend(result["findings"])
                tools_skipped.extend(
                    {"tool": name, "reason": reason}
                    for reason in result.get("tools_skipped", [])
                )
            else:
                tools_skipped.append({"tool": name, "reason": result["reason"]})
        else:
            tools_skipped.append({"tool": name, "reason": skip_reason})

    if run_language_tools:
        language_result = _run_scanner_safely("language_tools", check_language_tools, repo_path)
        if language_result.get("not_applicable"):
            tools_skipped.append({"tool": "language_tools", "reason": language_result["not_applicable"]})
        elif language_result["checked"]:
            tools_run.append("language_tools")
            findings.extend(language_result["findings"])
            tools_skipped.extend(
                {"tool": "language_tools", "reason": reason}
                for reason in language_result.get("tools_skipped", [])
            )
        else:
            tools_skipped.append({"tool": "language_tools", "reason": language_result["reason"]})
    else:
        tools_skipped.append({
            "tool": "language_tools",
            "reason": "skipped (opt-in - pass --check-language-tools; invokes installed isolated compiler and linter front ends)",
        })

    sonarqube_result = _run_scanner_safely(
        "sonarqube", check_sonarqube, repo_path, host_url=sonarqube_host_url
    )
    if sonarqube_result["checked"]:
        tools_run.append("sonarqube")
        findings.extend(sonarqube_result["findings"])
    else:
        tools_skipped.append({"tool": "sonarqube", "reason": sonarqube_result["reason"]})

    return {
        "checked": True,
        "tools_run": tools_run,
        "tools_skipped": tools_skipped,
        "tier_counts": {
            tier: sum(_finding_tier(finding) == tier for finding in findings)
            for tier in ("HIGH", "MEDIUM", "INFO")
        },
        "category_counts": {
            category: sum(_finding_category(finding) == category for finding in findings)
            for category in _FINDING_CATEGORIES
        },
        "findings": _add_content_fingerprints(findings, repo_path),
    }
