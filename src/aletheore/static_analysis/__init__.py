import hashlib
import re
from bisect import bisect_right
from pathlib import Path

from aletheore.finding_tiers import finding_tier as _finding_tier
from aletheore.network_audit import ContextPropagatingThreadPoolExecutor
from aletheore.safe_io import read_text_or_none
from aletheore.static_analysis.archive_bomb_scanner import check_archive_bombs
from aletheore.static_analysis.archive_slip_scanner import check_archive_slip
from aletheore.static_analysis.bandit_scanner import check_bandit
from aletheore.static_analysis.bearer_scanner import check_bearer
from aletheore.static_analysis.cli_docs_scanner import check_cli_docs
from aletheore.static_analysis.crlf_regex_scanner import check_crlf_sensitive_regexes
from aletheore.static_analysis.csp_policy_scanner import check_csp_policies
from aletheore.static_analysis.configured_weak_hash_scanner import check_configured_weak_hashes
from aletheore.static_analysis.dependency_lockfile_scanner import check_dependency_lockfiles
from aletheore.static_analysis.dependency_lifecycle_scanner import check_dependency_lifecycle
from aletheore.static_analysis.duplicate_code_scanner import find_duplicate_code_blocks
from aletheore.static_analysis.environment_variable_scanner import check_environment_variables
from aletheore.static_analysis.event_contract_scanner import check_event_contracts
from aletheore.static_analysis.file_read_in_loop_scanner import check_file_reads_in_loops
from aletheore.static_analysis.feature_flag_scanner import check_feature_flag_drift
from aletheore.static_analysis.binary_artifact_scanner import check_binary_artifacts
from aletheore.static_analysis.build_hook_scanner import check_build_hooks
from aletheore.static_analysis.source_integrity_scanner import check_source_integrity
from aletheore.static_analysis.source_payload_scanner import check_source_payloads
from aletheore.static_analysis.gosec_scanner import check_gosec
from aletheore.static_analysis.infrastructure_scanner import check_infrastructure
from aletheore.static_analysis.internationalization_scanner import check_internationalization
from aletheore.static_analysis.joern_scanner import check_joern
from aletheore.static_analysis.language_tools import check_language_tools
from aletheore.static_analysis.lock_order_scanner import find_lock_order_inversions
from aletheore.static_analysis.linear_membership_scanner import check_linear_membership
from aletheore.static_analysis.migration_safety_scanner import check_migration_safety
from aletheore.static_analysis.mutate_during_iteration_scanner import check_mutate_during_iteration
from aletheore.static_analysis.mutable_default_scanner import check_mutable_defaults
from aletheore.static_analysis.network_timeout_scanner import check_network_timeouts
from aletheore.static_analysis.parser_cap_hint_scanner import find_sibling_parser_cap_gaps
from aletheore.static_analysis.parse_recursion_scanner import check_parse_recursion
from aletheore.static_analysis.relative_path_scanner import check_relative_path_normalization
from aletheore.static_analysis.regex_compile_loop_scanner import check_regex_compiled_in_loops
from aletheore.static_analysis.pmd_scanner import check_pmd
from aletheore.static_analysis.schema_index_scanner import check_schema_indexes
from aletheore.static_analysis.test_assertion_scanner import check_test_assertions
from aletheore.static_analysis.toctou_scanner import check_toctou_paths
from aletheore.static_analysis.semgrep_scanner import check_semgrep
from aletheore.static_analysis.saml_config_scanner import check_saml_security_settings
from aletheore.static_analysis.sonarqube_scanner import check_sonarqube
from aletheore.static_analysis.structured_syntax_scanner import check_structured_syntax
from aletheore.static_analysis.subprocess_encoding_scanner import check_subprocess_encoding
from aletheore.static_analysis.swallowed_exception_scanner import check_swallowed_exceptions
from aletheore.static_analysis.trivy_scanner import check_trivy
from aletheore.static_analysis.unbounded_read_scanner import check_unbounded_python_reads
from aletheore.static_analysis.unbounded_cache_scanner import check_unbounded_caches
from aletheore.static_analysis.xml_entity_scanner import check_xml_entity_settings
from aletheore.static_analysis.go_tls_client_auth_scanner import check_go_tls_client_auth
from aletheore.static_analysis.python_tls_hostname_scanner import check_python_tls_hostname_consistency
from aletheore.static_analysis.js_worker_option_prototype_scanner import check_worker_option_prototype_gadgets
from aletheore.static_analysis.vendored_code_scanner import check_vendored_code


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
    ("structured_syntax", check_structured_syntax),
    ("archive_slip", check_archive_slip),
    ("toctou_paths", check_toctou_paths),
    ("archive_bombs", check_archive_bombs),
    ("parse_recursion", check_parse_recursion),
    ("file_reads_in_loops", check_file_reads_in_loops),
    ("unbounded_reads", check_unbounded_python_reads),
    ("unbounded_caches", check_unbounded_caches),
    ("xml_entity_settings", check_xml_entity_settings),
    ("go_tls_client_auth", check_go_tls_client_auth),
    ("python_tls_hostname_consistency", check_python_tls_hostname_consistency),
    ("worker_option_prototype", check_worker_option_prototype_gadgets),
    ("saml_security_settings", check_saml_security_settings),
    ("regex_compile_loops", check_regex_compiled_in_loops),
    ("linear_membership", check_linear_membership),
    ("relative_paths", check_relative_path_normalization),
    ("crlf_regexes", check_crlf_sensitive_regexes),
    ("subprocess_encoding", check_subprocess_encoding),
    ("network_timeouts", check_network_timeouts),
    ("csp_policies", check_csp_policies),
    ("configured_weak_hashes", check_configured_weak_hashes),
    ("swallowed_exceptions", check_swallowed_exceptions),
    ("mutable_defaults", check_mutable_defaults),
    ("mutate_during_iteration", check_mutate_during_iteration),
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
    ("binary_artifacts", check_binary_artifacts),
    ("build_hooks", check_build_hooks),
    ("source_integrity", check_source_integrity),
    ("source_payloads", check_source_payloads),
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
    (
        "infrastructure",
        check_infrastructure,
        "skipped (opt-in - pass --check-infrastructure to include deeper infrastructure policy checks)",
    ),
)


def _hops_with_bindings(finding: dict) -> list:
    """The finding's call hops, each with the argument-to-parameter bindings its guard proof recorded for it."""
    hops = finding.get("flow_hops") or []
    evidence = ((finding.get("guard") or {}).get("hop_bindings")) or []
    if len(evidence) != len(hops):
        return hops
    return [{**hop, "bindings": item.get("bindings", []), "bindings_complete": bool(item.get("complete"))}
            if isinstance(hop, dict) else hop for hop, item in zip(hops, evidence)]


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
        # A binary finding's "line 1" names the file, not a line: never read an artifact into memory as text.
        if isinstance(path, str) and path and isinstance(line, int) and finding.get("tool") != "binary_artifacts":
            finding["content_fingerprint"] = _content_fingerprint(repo_path, path, line, file_cache)
        else:
            finding["content_fingerprint"] = None
    return findings


_NATIVE_SEMGREP_CORROBORATORS = {
    "aletheore_archive_bombs", "aletheore_archive_slip", "aletheore_csp_policy",
}


def _deduplicate_graph_candidates(findings: list[dict]) -> list[dict]:
    """Merge graph candidates into same-sink, same-CWE scanner findings.

    The exact sink line and a shared CWE are required. Same-sink Semgrep rules,
    native archive checks, and graph candidates corroborate one primary row;
    unrelated engines and graph candidates from the same engine remain independent.
    """
    merged: list[dict] = []
    index_by_sink: dict[tuple[str, int, str], list[int]] = {}

    def cwe_values(finding: dict) -> set[str]:
        value = finding.get("cwe")
        values = value if isinstance(value, list) else [value]
        return {str(item).casefold() for item in values if isinstance(item, (str, int)) and str(item)}

    def is_graph_candidate(finding: dict) -> bool:
        return (
            finding.get("tool") == "joern"
            and finding.get("evidence_type") == "cross_file_candidate"
        ) or (
            finding.get("tool") == "aletheore_graph"
            and finding.get("evidence_type") in {
                "internal_graph_taint_candidate", "internal_graph_memory_candidate",
                "confirmed_static_overflow",
            }
        )

    for finding in findings:
        if not isinstance(finding, dict):
            continue
        path, line = finding.get("path"), finding.get("line")
        cwes = cwe_values(finding)
        graph_candidate = is_graph_candidate(finding)
        duplicate_index = None
        if (
            finding.get("category") == "security"
            and isinstance(path, str) and path
            and type(line) is int and line > 0
            and cwes
        ):
            for cwe in sorted(cwes):
                key = (path, line, cwe)
                for previous_index in index_by_sink.get(key, ()):
                    previous = merged[previous_index]
                    previous_column = previous.get("column")
                    finding_column = finding.get("column")
                    previous_has_column = type(previous_column) is int and previous_column > 0
                    finding_has_column = type(finding_column) is int and finding_column > 0
                    if (
                        previous_has_column or finding_has_column
                    ) and (
                        not previous_has_column or not finding_has_column
                        or previous_column != finding_column
                    ):
                        # A line can contain multiple sinks. Merge only when
                        # both producers identify the same column, or when
                        # neither provides column evidence. A partial or
                        # conflicting location must not erase a distinct site.
                        continue
                    # Merge duplicate rule IDs only within the same rule engine; retain other cross-engine and
                    # same-engine graph candidates as separate rows.
                    previous_graph = is_graph_candidate(previous)
                    same_semgrep_sink = (
                        not previous_graph
                        and not graph_candidate
                        and previous.get("tool") == "semgrep"
                        and finding.get("tool") == "semgrep"
                    )
                    native_semgrep_sink = (
                        not previous_graph
                        and not graph_candidate
                        and (
                        previous.get("tool") == "semgrep" and finding.get("tool") in _NATIVE_SEMGREP_CORROBORATORS
                        or finding.get("tool") == "semgrep" and previous.get("tool") in _NATIVE_SEMGREP_CORROBORATORS
                        )
                    )
                    same_graph_sink = (
                        graph_candidate and previous_graph
                        and previous.get("tool") == finding.get("tool")
                    )
                    if same_semgrep_sink or native_semgrep_sink or same_graph_sink or previous_graph != graph_candidate or (
                        graph_candidate and previous_graph and previous.get("tool") != finding.get("tool")
                    ):
                        duplicate_index = previous_index
                        break
                if duplicate_index is not None:
                    break
        if duplicate_index is None:
            merged.append(finding)
            if (
                finding.get("category") == "security"
                and isinstance(path, str) and path
                and type(line) is int and line > 0
            ):
                for cwe in cwes:
                    index_by_sink.setdefault((path, line, cwe), []).append(len(merged) - 1)
            continue

        existing = merged[duplicate_index]
        same_semgrep_sink = (
            not graph_candidate
            and not is_graph_candidate(existing)
            and existing.get("tool") == "semgrep"
            and finding.get("tool") == "semgrep"
        )
        native_semgrep_sink = (
            not graph_candidate
            and not is_graph_candidate(existing)
            and (
                existing.get("tool") == "semgrep" and finding.get("tool") in _NATIVE_SEMGREP_CORROBORATORS
                or finding.get("tool") == "semgrep" and existing.get("tool") in _NATIVE_SEMGREP_CORROBORATORS
            )
        )
        if native_semgrep_sink and existing.get("tool") in _NATIVE_SEMGREP_CORROBORATORS:
            candidate, primary = finding, existing
        else:
            candidate = finding if graph_candidate or same_semgrep_sink else existing
            primary = existing if graph_candidate or same_semgrep_sink else finding
        if (
            not graph_candidate and not same_semgrep_sink
            and (not native_semgrep_sink or existing.get("tool") not in _NATIVE_SEMGREP_CORROBORATORS)
        ):
            merged[duplicate_index] = primary
        rule_ids = {str(primary.get("rule_id"))} if primary.get("rule_id") else set()
        previous_rule_ids = primary.get("also_matched_by", [])
        for item in previous_rule_ids if isinstance(previous_rule_ids, list) else []:
            if isinstance(item, str):
                rule_ids.add(item)
        if candidate.get("rule_id"):
            rule_ids.add(str(candidate["rule_id"]))
        if primary.get("rule_id"):
            primary["also_matched_by"] = sorted(rule_ids - {str(primary["rule_id"])})
        if candidate.get("evidence_type") == "confirmed_static_overflow":
            primary["confidence"] = "HIGH"
            primary["hint"] = False
            primary["confidence_basis"] = (
                "Aletheore proved that the copied ASCII string literal exceeds the fixed local array capacity"
            )
        evidence = primary.setdefault("corroborating_evidence", [])
        if isinstance(candidate.get("guard"), dict):
            # Keep the summary available to normalized finding consumers
            # (dashboard, JSON and PR comments) as well as detailed evidence.
            primary.setdefault("guard", candidate["guard"])
        if isinstance(evidence, list):
            evidence.append({
                "tool": candidate.get("tool"),
                "rule_id": candidate.get("rule_id"),
                "evidence_type": candidate.get("evidence_type"),
                "confidence": candidate.get("confidence"),
                **({"request_input_flow": True} if candidate.get("request_input_flow") is True else {}),
                "flow_source": candidate.get("flow_source"),
                "flow_hops": candidate.get("flow_hops", []),
                **({"guard": candidate["guard"]} if isinstance(candidate.get("guard"), dict) else {}),
                **({"proof": candidate["proof"]} if isinstance(candidate.get("proof"), dict) else {}),
            })
    return _deduplicate_native_rule_candidates(merged)


def _deduplicate_native_rule_candidates(findings: list[dict]) -> list[dict]:
    """Keep native primary findings when Semgrep reports the identical rule site."""
    native_tools = {
        "aletheore_parse_recursion", "aletheore_file_read_in_loop", "aletheore_unbounded_read",
        "aletheore_relative_path",
        "aletheore_regex_compile_loop",
        "aletheore_linear_membership",
        "aletheore_crlf_regex",
        "aletheore_subprocess_encoding",
        "aletheore_mutable_default",
        "aletheore_mutate_during_iteration",
        "aletheore_network_timeout",
        "aletheore_subprocess_timeout",
        "aletheore_swallowed_exception",
        "aletheore_unbounded_cache",
        "aletheore_xml_entity",
        "aletheore_saml",
        "aletheore_csp_policy",
        "aletheore_toctou",
    }
    merged: list[dict] = []
    index: dict[tuple[str, int, int | None, str, str], int] = {}

    def corroborate(primary: dict, secondary: dict) -> None:
        evidence = primary.setdefault("corroborating_evidence", [])
        if isinstance(evidence, list) and not any(
            isinstance(item, dict)
            and item.get("tool") == secondary.get("tool")
            and item.get("rule_id") == secondary.get("rule_id")
            for item in evidence
        ):
            evidence.append({
                "tool": secondary.get("tool"),
                "rule_id": secondary.get("rule_id"),
                "confidence": secondary.get("confidence"),
            })

    for finding in findings:
        path, line, rule_id, category = (
            finding.get("path"), finding.get("line"), finding.get("rule_id"), finding.get("category", "")
        )
        if not isinstance(path, str) or not path or type(line) is not int or line < 1 or not isinstance(rule_id, str):
            merged.append(finding)
            continue
        column = finding.get("column")
        column_key = column if type(column) is int and column > 0 else None
        identity = (path, line, column_key, rule_id, str(category))
        previous_index = index.get(identity)
        if previous_index is None:
            index[identity] = len(merged)
            merged.append(finding)
            continue
        previous = merged[previous_index]
        tools = {previous.get("tool"), finding.get("tool")}
        same_semgrep_rule = tools == {"semgrep"}
        native_semgrep_rule = "semgrep" in tools and len(tools) == 2 and bool(tools & native_tools)
        if not (same_semgrep_rule or native_semgrep_rule):
            merged.append(finding)
            continue
        if native_semgrep_rule and finding.get("tool") in native_tools:
            corroborate(finding, previous)
            merged[previous_index] = finding
        else:
            corroborate(previous, finding)
    return merged


_FINDING_CATEGORIES = (
    "security", "correctness", "supply-chain", "performance", "portability", "reliability", "other",
)


def _finding_category(finding: dict) -> str:
    category = finding.get("category")
    if isinstance(category, str) and category in _FINDING_CATEGORIES[:-1]:
        return category
    return "other"


def refresh_finding_summary(static_analysis: dict) -> None:
    """Recompute finding aggregates after evidence-stage scanners add context."""
    findings = static_analysis.get("findings")
    if not isinstance(findings, list):
        return
    valid_findings = [finding for finding in findings if isinstance(finding, dict)]
    static_analysis["tier_counts"] = {
        tier: sum(_finding_tier(finding) == tier for finding in valid_findings)
        for tier in ("HIGH", "MEDIUM", "INFO")
    }
    static_analysis["category_counts"] = {
        category: sum(_finding_category(finding) == category for finding in valid_findings)
        for category in _FINDING_CATEGORIES
    }


def downrank_findings_in_unreachable_modules(static_analysis: dict, dead_code: dict) -> None:
    """Keep findings from graph-unreachable modules visible as non-blocking hints.

    The module graph cannot prove function-level or route-level reachability.
    This only uses the dead-code pass's stronger file-level result (which also
    accounts for recognized entry points and route handlers), and never drops
    findings. Route annotation separately marks test-only paths as visible hints.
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
        refresh_finding_summary(static_analysis)


_ROUTE_HANDLER_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*\Z")
_NON_NAMED_ROUTE_HANDLERS = {"unknown", "include(...)", "resources(...)"}
_ROUTE_IMPORT_RESOLUTION_NODE_BUDGET = 250_000
_ROUTE_CALL_RESOLUTION_NODE_BUDGET = 250_000
_ROUTE_CALL_AST_NODE_BUDGET = 2_000_000
_ROUTE_CALL_NODE_TYPES = {
    "call", "call_expression", "method_invocation", "invocation_expression",
    "function_call_expression", "member_call_expression", "nullsafe_member_call_expression",
}
_ROUTE_SAFE_SELF_RECEIVERS = {"self", "this", "cls", "Self", "$this"}
_ROUTE_IMPLICIT_MEMBER_CALL_LANGUAGES = {"cpp", "csharp", "java", "kotlin", "ruby", "swift"}


def annotate_route_reachable_findings(
    static_analysis: dict,
    modules: list[dict],
    endpoints: list[dict],
    repo_path: Path | None = None,
    call_graph=None,
) -> None:
    """Attach route evidence only when a finding is inside a mapped handler.

    Module imports are useful for resolving a named handler imported by a
    route file, but they do not prove that arbitrary functions in those
    modules are called. Therefore a finding is annotated only when its line
    falls inside the uniquely resolved handler's extracted function range
    or a bounded AST call path from that handler. Only bare and explicit
    self/this calls are followed; ambiguous or unsupported receiver calls
    remain unknown.
    """
    findings = static_analysis.get("findings")
    if not isinstance(findings, list):
        findings = []
        static_analysis["findings"] = findings
    if repo_path is not None and call_graph is not None:
        from aletheore.static_analysis.graph_taint_c_cpp import find_c_cpp_memory_candidates

        memory_candidates, memory_skips = find_c_cpp_memory_candidates(repo_path, call_graph)
        if memory_candidates:
            findings.extend(memory_candidates)
            static_analysis["findings"] = _deduplicate_graph_candidates(findings)
            findings = static_analysis["findings"]
            paths = static_analysis.setdefault("dataflow_paths", [])
            if isinstance(paths, list):
                paths.extend({
                    "tool": finding["tool"], "rule_id": finding["rule_id"],
                    "category": (
                        "use-after-free"
                        if finding.get("rule_id") == "c-cpp-graph-use-after-free"
                        else
                        "request-input-to-ssrf"
                        if finding.get("rule_id") == "c-cpp-graph-untrusted-ssrf-url"
                        else "external-input-to-command-injection"
                        if finding.get("rule_id") == "c-cpp-graph-cross-file-command-injection"
                        else "external-input-to-path-traversal"
                        if finding.get("rule_id") == "c-cpp-graph-external-input-path-traversal"
                        else "external-input-to-sql-injection"
                        if finding.get("rule_id") == "c-cpp-graph-cross-file-sql-injection"
                        else "request-input-to-cors-origin-reflection"
                        if finding.get("rule_id") == "c-cpp-graph-cors-origin-reflection"
                        else "external-input-to-xxe"
                        if finding.get("rule_id") == "c-cpp-graph-xxe"
                        else "external-input-to-log-injection"
                        if finding.get("rule_id") == "c-cpp-graph-log-injection"
                        else "external-input-to-sensitive-data-in-logs"
                        if finding.get("rule_id") == "c-cpp-graph-sensitive-data-in-logs"
                        else "request-input-to-header-log-injection"
                        if finding.get("rule_id") == "c-cpp-graph-header-injection"
                        else "external-input-to-xss"
                        if finding.get("rule_id") == "c-cpp-graph-cross-file-xss"
                        else "external-input-to-format-string"
                        if finding.get("rule_id") == "c-cpp-graph-untrusted-format-string"
                        else "constant-to-buffer-copy"
                        if finding.get("rule_id") == "c-cpp-graph-constant-buffer-overflow"
                        else "constant-cap-write-to-buffer"
                        if finding.get("rule_id") == "c-cpp-graph-constant-write-buffer-overflow"
                        else "request-input-to-buffer"
                    ),
                    "source": finding["flow_source"], "hops": _hops_with_bindings(finding),
                    "sink": {"file": finding["path"], "line": finding["line"]},
                    "evidence_type": finding["evidence_type"],
                    **({"guard": finding["guard"]} if isinstance(finding.get("guard"), dict) else {}),
                } for finding in memory_candidates if "flow_source" in finding and "flow_hops" in finding)
            refresh_finding_summary(static_analysis)
        if memory_skips:
            skipped = static_analysis.setdefault("tools_skipped", [])
            if isinstance(skipped, list):
                skipped.extend({"tool": "internal_graph_memory", **item} for item in memory_skips)
    if not isinstance(findings, list):
        return

    if repo_path is not None and call_graph is not None:
        from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_csharp import find_csharp_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_go import find_go_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_php import find_php_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_ruby import find_ruby_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates
        from aletheore.static_analysis.graph_taint_swift import find_swift_graph_sql_candidates

        python_candidates, graph_taint_skips = find_python_graph_sql_candidates(repo_path, call_graph, endpoints)
        javascript_candidates, javascript_skips = find_javascript_graph_sql_candidates(repo_path, call_graph, endpoints)
        java_candidates, java_skips = find_java_graph_sql_candidates(repo_path, call_graph, endpoints)
        csharp_candidates, csharp_skips = find_csharp_graph_sql_candidates(repo_path, call_graph, endpoints)
        go_candidates, go_skips = find_go_graph_sql_candidates(repo_path, call_graph, endpoints)
        php_candidates, php_skips = find_php_graph_sql_candidates(repo_path, call_graph, endpoints)
        ruby_candidates, ruby_skips = find_ruby_graph_sql_candidates(repo_path, call_graph, endpoints)
        rust_candidates, rust_skips = find_rust_graph_sql_candidates(repo_path, call_graph, endpoints)
        kotlin_candidates, kotlin_skips = find_kotlin_graph_sql_candidates(repo_path, call_graph, endpoints)
        swift_candidates, swift_skips = find_swift_graph_sql_candidates(repo_path, call_graph, endpoints)
        candidates = [*python_candidates, *javascript_candidates, *java_candidates, *csharp_candidates, *go_candidates, *php_candidates, *ruby_candidates, *rust_candidates, *kotlin_candidates, *swift_candidates]
        graph_taint_skips.extend([*javascript_skips, *java_skips, *csharp_skips, *go_skips, *php_skips, *ruby_skips, *rust_skips, *kotlin_skips, *swift_skips])
        if candidates:
            findings.extend(candidates)
            static_analysis["findings"] = _deduplicate_graph_candidates(findings)
            findings = static_analysis["findings"]
            paths = static_analysis.setdefault("dataflow_paths", [])
            if isinstance(paths, list):
                paths.extend({
                    "tool": finding["tool"],
                    "rule_id": finding["rule_id"],
                    "category": (
                        "request-input-to-ssrf"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-ssrf",
                            "javascript-graph-cross-file-ssrf",
                            "java-graph-cross-file-ssrf",
                            "go-graph-cross-file-ssrf",
                            "csharp-graph-cross-file-ssrf",
                            "php-graph-cross-file-ssrf",
                            "ruby-graph-cross-file-ssrf",
                            "ruby-graph-route-ssrf",
                            "rust-graph-cross-file-ssrf",
                            "kotlin-graph-cross-file-ssrf",
                            "swift-graph-cross-file-ssrf",
                        }
                        else "request-input-to-command-injection"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-command-injection",
                            "python-graph-route-command-injection",
                            "javascript-graph-cross-file-command-injection",
                            "javascript-graph-route-command-injection",
                            "java-graph-cross-file-command-injection",
                            "java-graph-route-command-injection",
                            "go-graph-cross-file-command-injection",
                            "go-graph-route-command-injection",
                            "csharp-graph-cross-file-command-injection",
                            "csharp-graph-route-command-injection",
                            "php-graph-cross-file-command-injection",
                            "php-graph-route-command-injection",
                            "kotlin-graph-cross-file-command-injection",
                            "kotlin-graph-route-command-injection",
                            "ruby-graph-cross-file-command-injection",
                            "ruby-graph-route-command-injection",
                            "swift-graph-cross-file-command-injection",
                            "swift-graph-route-command-injection",
                            "rust-graph-cross-file-command-injection",
                            "rust-graph-route-command-injection",
                        }
                        else "request-input-to-path-traversal"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-path-traversal",
                            "python-graph-route-path-traversal",
                            "javascript-graph-cross-file-path-traversal",
                            "javascript-graph-route-path-traversal",
                            "java-graph-cross-file-path-traversal",
                            "go-graph-cross-file-path-traversal",
                            "go-graph-route-path-traversal",
                            "ruby-graph-cross-file-path-traversal",
                            "ruby-graph-route-path-traversal",
                            "php-graph-cross-file-path-traversal",
                            "php-graph-route-path-traversal",
                            "rust-graph-cross-file-path-traversal",
                            "rust-graph-route-path-traversal",
                            "kotlin-graph-cross-file-path-traversal",
                            "kotlin-graph-route-path-traversal",
                            "swift-graph-cross-file-path-traversal",
                            "swift-graph-route-path-traversal",
                            "csharp-graph-cross-file-path-traversal",
                            "csharp-graph-route-path-traversal",
                        }
                        else "request-input-to-xss"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-reflected-xss",
                            "php-graph-cross-file-reflected-xss",
                            "ruby-graph-cross-file-reflected-xss",
                            "ruby-graph-route-reflected-xss",
                            "rust-graph-cross-file-reflected-xss",
                            "kotlin-graph-cross-file-reflected-xss",
                            "swift-graph-cross-file-reflected-xss",
                            "go-graph-cross-file-reflected-xss",
                        }
                        else "request-input-to-xss"
                        if finding.get("rule_id") == "java-graph-cross-file-reflected-xss"
                        else "request-input-to-xss"
                        if finding.get("rule_id") == "csharp-graph-cross-file-reflected-xss"
                        else "request-input-to-xss"
                        if finding.get("rule_id") == "javascript-graph-cross-file-reflected-xss"
                        else "request-input-to-xpath-injection"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-xpath-injection",
                            "java-graph-route-xpath-injection",
                            "java-graph-cross-file-xpath-injection",
                            "ruby-graph-route-xpath-injection",
                            "ruby-graph-cross-file-xpath-injection",
                        }
                        else "request-input-to-open-redirect"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-open-redirect",
                            "python-graph-route-open-redirect",
                            "javascript-graph-cross-file-open-redirect",
                            "javascript-graph-route-open-redirect",
                            "go-graph-cross-file-open-redirect",
                            "go-graph-route-open-redirect",
                            "php-graph-cross-file-open-redirect",
                            "php-graph-route-open-redirect",
                            "java-graph-cross-file-open-redirect",
                            "java-graph-route-open-redirect",
                            "ruby-graph-cross-file-open-redirect",
                            "ruby-graph-route-open-redirect",
                            "csharp-graph-cross-file-open-redirect",
                            "csharp-graph-route-open-redirect",
                            "kotlin-graph-cross-file-open-redirect",
                            "kotlin-graph-route-open-redirect",
                            "rust-graph-cross-file-open-redirect",
                            "rust-graph-route-open-redirect",
                            "swift-graph-cross-file-open-redirect",
                            "swift-graph-route-open-redirect",
                        }
                        else "request-input-to-template-injection"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-template-injection",
                            "javascript-graph-cross-file-template-injection",
                            "ruby-graph-cross-file-template-injection",
                            "ruby-graph-route-template-injection",
                            "java-graph-cross-file-template-injection",
                        }
                        else "external-input-to-xxe"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-xxe",
                            "javascript-graph-cross-file-xxe",
                            "php-graph-cross-file-xxe",
                            "ruby-graph-route-xxe",
                            "ruby-graph-cross-file-xxe",
                            "java-graph-route-xxe",
                            "java-graph-cross-file-xxe",
                            "csharp-graph-cross-file-xxe",
                            "kotlin-graph-cross-file-xxe",
                            "swift-graph-cross-file-xxe",
                        }
                        else "request-input-to-redos"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-redos",
                            "javascript-graph-cross-file-redos",
                            "java-graph-cross-file-redos",
                            "java-graph-route-redos",
                        }
                        else "request-input-to-ldap-injection"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-ldap-injection",
                            "go-graph-cross-file-ldap-injection",
                            "go-graph-route-ldap-injection",
                            "ruby-graph-route-ldap-injection",
                            "ruby-graph-cross-file-ldap-injection",
                        }
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "python-graph-cross-file-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "javascript-graph-cross-file-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "java-graph-cross-file-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "ruby-graph-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "php-graph-cross-file-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "csharp-graph-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") == "go-graph-cross-file-nosql-injection"
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") in {
                            "rust-graph-cross-file-nosql-injection",
                            "rust-graph-route-nosql-injection",
                        }
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") in {
                            "kotlin-graph-cross-file-nosql-injection",
                            "kotlin-graph-route-nosql-injection",
                        }
                        else "request-input-to-nosql-injection"
                        if finding.get("rule_id") in {
                            "swift-graph-cross-file-nosql-injection",
                            "swift-graph-route-nosql-injection",
                        }
                        else "request-input-to-prototype-pollution"
                        if finding.get("rule_id") == "javascript-graph-prototype-pollution"
                        else "request-input-to-event-stream-injection"
                        if finding.get("rule_id") == "ruby-graph-event-stream-injection"
                        else "request-input-to-sql"
                        if finding.get("rule_id") in {
                            "ruby-graph-route-sql-injection",
                            "csharp-graph-route-sql-injection",
                            "csharp-graph-cross-file-sql-injection",
                        }
                        else "request-input-to-jndi-injection"
                        if finding.get("rule_id") in {
                            "java-graph-cross-file-jndi-injection",
                            "kotlin-graph-cross-file-jndi-injection",
                        }
                        else "request-input-to-ldap-injection"
                        if finding.get("rule_id") in {
                            "java-graph-cross-file-ldap-injection",
                            "kotlin-graph-cross-file-ldap-injection",
                            "csharp-graph-cross-file-ldap-injection",
                            "csharp-graph-route-ldap-injection",
                        }
                        else "request-input-to-xpath-injection"
                        if finding.get("rule_id") in {
                            "csharp-graph-cross-file-xpath-injection",
                            "csharp-graph-route-xpath-injection",
                        }
                        else "request-input-to-cors-origin-reflection"
                        if finding.get("rule_id") in {
                            "javascript-graph-cors-origin-reflection",
                            "python-graph-cors-origin-reflection",
                            "go-graph-cors-origin-reflection",
                            "java-graph-route-cors-origin-reflection",
                            "java-graph-cross-file-cors-origin-reflection",
                            "kotlin-graph-cors-origin-reflection",
                            "csharp-graph-cors-origin-reflection",
                            "swift-graph-cors-origin-reflection",
                            "php-graph-cors-origin-reflection",
                            "ruby-graph-cors-origin-reflection",
                            "rust-graph-cors-origin-reflection",
                            "c-cpp-graph-cors-origin-reflection",
                        }
                        else "request-input-to-header-log-injection"
                        if finding.get("rule_id") in {
                            "python-graph-cross-file-header-log-injection",
                            "javascript-graph-cross-file-header-log-injection",
                            "go-graph-cross-file-header-log-injection",
                            "csharp-graph-cross-file-header-log-injection",
                            "java-graph-cross-file-header-log-injection",
                            "java-graph-route-header-log-injection",
                            "php-graph-cross-file-header-log-injection",
                            "kotlin-graph-cross-file-header-log-injection",
                            "swift-graph-cross-file-header-log-injection",
                            "rust-graph-cross-file-header-log-injection",
                            "ruby-graph-header-log-injection",
                        }
                        else "request-input-to-sensitive-data-in-logs"
                        if finding.get("rule_id") in {
                            "python-graph-sensitive-data-in-logs",
                            "javascript-graph-sensitive-data-in-logs",
                            "go-graph-sensitive-data-in-logs",
                            "java-graph-sensitive-data-in-logs",
                            "csharp-graph-sensitive-data-in-logs",
                            "php-graph-sensitive-data-in-logs",
                            "ruby-graph-sensitive-data-in-logs",
                            "kotlin-graph-sensitive-data-in-logs",
                            "swift-graph-sensitive-data-in-logs",
                            "rust-graph-sensitive-data-in-logs",
                            "c-cpp-graph-sensitive-data-in-logs",
                        }
                        else "request-input-to-sql"
                    ),
                    "source": finding["flow_source"],
                    "hops": _hops_with_bindings(finding),
                    "sink": {"file": finding["path"], "line": finding["line"]},
                    "evidence_type": finding["evidence_type"],
                    **({"guard": finding["guard"]} if isinstance(finding.get("guard"), dict) else {}),
                } for finding in candidates)
            refresh_finding_summary(static_analysis)
        if graph_taint_skips:
            skipped = static_analysis.setdefault("tools_skipped", [])
            if isinstance(skipped, list):
                skipped.extend({"tool": "internal_graph_taint", **item} for item in graph_taint_skips)
    if findings:
        from aletheore.scope_filter import is_test_path

        marked_test_code = False
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            sink_path = finding.get("path")
            sink_is_test = isinstance(sink_path, str) and is_test_path(sink_path.replace("\\", "/"))
            flow_paths = []
            if finding.get("request_input_flow") is True:
                source = finding.get("flow_source")
                if isinstance(source, dict) and isinstance(source.get("file"), str):
                    flow_paths.append(source["file"])
                hops = finding.get("flow_hops")
                if isinstance(hops, list):
                    flow_paths.extend(
                        hop["file"] for hop in hops
                        if isinstance(hop, dict) and isinstance(hop.get("file"), str)
                    )
            flow_uses_test = any(is_test_path(path.replace("\\", "/")) for path in flow_paths)
            if sink_is_test or flow_uses_test:
                finding["test_code"] = True
                finding["hint"] = True
                finding["test_code_basis"] = (
                    "finding is in a test, fixture, or spec path"
                    if sink_is_test else "flow source or call path uses a test, fixture, spec, or fuzzing path"
                )
                marked_test_code = True
        if marked_test_code:
            refresh_finding_summary(static_analysis)

    if not modules:
        return

    if not findings:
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

    functions_by_path: dict[str, list[dict]] = {}
    functions_by_name: dict[str, dict[str, list[dict]]] = {}
    for path, module in modules_by_path.items():
        symbols = module.get("symbols", {})
        functions = symbols.get("functions", []) if isinstance(symbols, dict) else []
        if isinstance(functions, list):
            functions_by_path[path] = [symbol for symbol in functions if isinstance(symbol, dict)]
            by_name: dict[str, list[dict]] = {}
            for symbol in functions_by_path[path]:
                name = symbol.get("name")
                if isinstance(name, str):
                    by_name.setdefault(name, []).append(symbol)
            functions_by_name[path] = by_name

    function_ranges_by_path: dict[str, tuple[list[int], list[int], list[dict]]] = {}
    for path, functions in functions_by_path.items():
        ranges = sorted(
            [
                (symbol["start_line"], symbol["end_line"], symbol)
                for symbol in functions
                if isinstance(symbol.get("start_line"), int)
                and isinstance(symbol.get("end_line"), int)
            ],
            key=lambda item: (item[0], item[1]),
        )
        starts: list[int] = []
        prefix_max_ends: list[int] = []
        maximum_end = 0
        for start_line, end_line, _symbol in ranges:
            starts.append(start_line)
            maximum_end = max(maximum_end, end_line)
            prefix_max_ends.append(maximum_end)
        function_ranges_by_path[path] = (starts, prefix_max_ends, [item[2] for item in ranges])

    def functions_at_line(path: str, line: int) -> list[dict]:
        starts, prefix_max_ends, symbols = function_ranges_by_path.get(path, ([], [], []))
        index = bisect_right(starts, line) - 1
        matches: list[dict] = []
        while index >= 0 and prefix_max_ends[index] >= line:
            symbol = symbols[index]
            if symbol["end_line"] >= line:
                matches.append(symbol)
            index -= 1
        return matches

    def function_key(path: str, symbol: dict) -> tuple[str, str, int, int]:
        return path, str(symbol.get("name") or ""), symbol.get("start_line", 0), symbol.get("end_line", 0)

    root_routes: dict[tuple[str, str, int, int], list[dict]] = {}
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
        root_routes.setdefault(function_key(path, symbol), []).append(route)

    target_findings: dict[tuple[str, str, int, int], list[dict]] = {}
    finding_target_key: dict[int, tuple[str, str, int, int]] = {}
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        path, line = finding.get("path"), finding.get("line")
        if not isinstance(path, str) or not isinstance(line, int):
            continue
        path = path.replace("\\", "/")
        containing = functions_at_line(path, line)
        if not containing:
            continue
        smallest_span = min(symbol["end_line"] - symbol["start_line"] for symbol in containing)
        innermost = [
            symbol for symbol in containing
            if symbol["end_line"] - symbol["start_line"] == smallest_span
        ]
        if len(innermost) == 1:
            key = function_key(path, innermost[0])
            target_findings.setdefault(key, []).append(finding)
            finding_target_key[id(finding)] = key

    # Parse only function bodies encountered while following a route. The
    # whole repository was already indexed, but retaining every AST in AIR
    # would be expensive; this bounded lazy pass uses the same language matrix.
    from tree_sitter import Parser
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    call_cache_by_path: dict[str, dict[tuple[str, str, int, int], dict[str, set[bool]]] | None] = {}
    remaining_ast_nodes = [_ROUTE_CALL_AST_NODE_BUDGET]
    call_ast_cap_hit = [False]

    def call_names_for(key: tuple[str, str, int, int]) -> dict[str, set[bool]]:
        path = key[0]
        if path not in call_cache_by_path:
            module_path = Path(path)
            language = LANGUAGE_BY_EXTENSION.get(module_path.suffix.lower())
            if language is None or repo_path is None:
                call_cache_by_path[path] = None
            else:
                text = read_text_or_none(
                    repo_path / path, encoding="utf-8", errors="ignore", max_bytes=2 * 1024 * 1024
                )
                if text is None:
                    call_cache_by_path[path] = None
                else:
                    parser = Parser()
                    parser.language = language[1]
                    source = text.encode("utf-8", errors="ignore")
                    tree = parser.parse(source)
                    if tree.root_node.has_error:
                        call_cache_by_path[path] = None
                    else:
                        names_by_function = {
                            function_key(path, symbol): {}
                            for symbol in functions_by_path.get(path, [])
                            if isinstance(symbol.get("start_line"), int)
                            and isinstance(symbol.get("end_line"), int)
                        }
                        stack = [tree.root_node]
                        while stack and remaining_ast_nodes[0] > 0:
                            node = stack.pop()
                            remaining_ast_nodes[0] -= 1
                            if node.type in _ROUTE_CALL_NODE_TYPES:
                                line = node.start_point[0] + 1
                                owners = functions_at_line(path, line)
                                if owners:
                                    owner_span = min(symbol["end_line"] - symbol["start_line"] for symbol in owners)
                                    owner = [symbol for symbol in owners if symbol["end_line"] - symbol["start_line"] == owner_span]
                                    callee = next(
                                        (node.child_by_field_name(field) for field in ("function", "name", "method")
                                         if node.child_by_field_name(field) is not None),
                                        None,
                                    )
                                    if callee is None and node.named_children:
                                        callee = node.named_children[0]
                                    if len(owner) == 1 and callee is not None:
                                        callee_text = source[callee.start_byte:callee.end_byte].decode("utf-8", errors="ignore").strip()
                                        receiver_node = node.child_by_field_name("object") or node.child_by_field_name("receiver")
                                        receiver_text = (
                                            source[receiver_node.start_byte:receiver_node.end_byte].decode("utf-8", errors="ignore").strip()
                                            if receiver_node is not None else ""
                                        )
                                        qualified_self_call = False
                                        if receiver_text:
                                            qualified_self_call = receiver_text in _ROUTE_SAFE_SELF_RECEIVERS
                                        elif re.search(r"(?:\.|->|::)", callee_text):
                                            qualifier = re.split(r"\.|->|::", callee_text)[0].strip()
                                            qualified_self_call = qualifier in _ROUTE_SAFE_SELF_RECEIVERS
                                        else:
                                            qualified_self_call = True
                                        match = re.search(r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\Z", callee_text)
                                        owner_key = function_key(path, owner[0])
                                        if qualified_self_call and match and owner_key in names_by_function:
                                            # A bare call is represented by False;
                                            # a self/this call by True. Other object
                                            # receivers were already discarded above.
                                            raw_callee = callee_text
                                            is_qualified_self = bool(receiver_text) or bool(
                                                re.search(r"(?:self|this|cls|Self|\$this)\s*(?:\.|->|::)", raw_callee)
                                            )
                                            names_by_function[owner_key].setdefault(match.group(1), set()).add(
                                                is_qualified_self
                                            )
                            stack.extend(reversed(node.children))
                        if stack:
                            # Do not cache or use a partial call graph from a
                            # truncated AST walk; it could imply false paths.
                            call_cache_by_path[path] = None
                            call_ast_cap_hit[0] = True
                        else:
                            call_cache_by_path[path] = names_by_function
        names_by_function = call_cache_by_path[path]
        return names_by_function.get(key, {}) if names_by_function is not None else {}

    class_scope_cache: dict[tuple[str, str, int, int], tuple[str, int, int] | None] = {}

    def class_scope(key: tuple[str, str, int, int]) -> tuple[str, int, int] | None:
        if key in class_scope_cache:
            return class_scope_cache[key]
        path, _name, start_line, end_line = key
        module = modules_by_path.get(path, {})
        symbols = module.get("symbols", {}) if isinstance(module, dict) else {}
        classes = symbols.get("classes", []) if isinstance(symbols, dict) else []
        containing = [
            symbol for symbol in classes
            if isinstance(symbol, dict)
            and isinstance(symbol.get("start_line"), int)
            and isinstance(symbol.get("end_line"), int)
            and symbol["start_line"] <= start_line
            and end_line <= symbol["end_line"]
        ]
        if not containing:
            class_scope_cache[key] = None
            return None
        smallest = min(symbol["end_line"] - symbol["start_line"] for symbol in containing)
        matches = [symbol for symbol in containing if symbol["end_line"] - symbol["start_line"] == smallest]
        result = (str(matches[0].get("name") or ""), matches[0]["start_line"], matches[0]["end_line"]) if len(matches) == 1 else None
        class_scope_cache[key] = result
        return result

    graph_targets: dict[tuple[str, str, int, int], set[tuple[str, str, int, int]]] = {}
    if call_graph is not None:
        # Reuse Aletheore's resolved cross-file call edges to bridge imports and
        # language constructs the bounded local AST resolver cannot follow.
        # The graph proves reachability only; it does not by itself prove that
        # request data is passed through the call.
        def terminal_symbol(name: str) -> str:
            return re.split(r"(?:\.|::|#|->)", name)[-1]

        for edge in getattr(call_graph, "edges", ()):
            caller_matches = functions_at_line(edge.caller_file, edge.line)
            if not caller_matches:
                continue
            caller_name = terminal_symbol(str(edge.caller))
            caller_matches = [item for item in caller_matches if item.get("name") == caller_name] or caller_matches
            if len(caller_matches) != 1:
                continue
            callee_matches = functions_by_name.get(edge.callee_file, {}).get(terminal_symbol(str(edge.callee)), [])
            if edge.callee_line:
                exact = [item for item in callee_matches if item.get("start_line") == edge.callee_line]
                callee_matches = exact or [item for item in callee_matches if item.get("start_line", 0) <= edge.callee_line <= item.get("end_line", 0)]
            if len(callee_matches) != 1:
                continue
            source_key = function_key(edge.caller_file, caller_matches[0])
            target_key = function_key(edge.callee_file, callee_matches[0])
            graph_targets.setdefault(source_key, set()).add(target_key)

    def call_targets(key: tuple[str, str, int, int]) -> set[tuple[str, str, int, int]]:
        path = key[0]
        targets: set[tuple[str, str, int, int]] = set(graph_targets.get(key, ()))
        modules = modules_by_path.get(path, {})
        imports = modules.get("imports", []) if isinstance(modules, dict) else []
        imported_paths = [candidate for candidate in imports if isinstance(candidate, str) and candidate in modules_by_path]
        source_scope = class_scope(key)
        language = str(modules.get("language") or "") if isinstance(modules, dict) else ""
        call_refs = call_names_for(key)
        for name, receiver_modes in call_refs.items():
            for self_call in receiver_modes:
                local = list(functions_by_name.get(path, {}).get(name, []))
                if self_call:
                    local = [symbol for symbol in local if class_scope(function_key(path, symbol)) == source_scope and source_scope is not None]
                elif source_scope is not None and language in _ROUTE_IMPLICIT_MEMBER_CALL_LANGUAGES:
                    local = [symbol for symbol in local if class_scope(function_key(path, symbol)) == source_scope]
                else:
                    local = [symbol for symbol in local if class_scope(function_key(path, symbol)) is None]
                if len(local) == 1:
                    targets.add(function_key(path, local[0]))
                    continue
                if local or self_call:
                    continue
                imported = [
                    (candidate_path, symbol)
                    for candidate_path in imported_paths
                    for symbol in functions_by_name.get(candidate_path, {}).get(name, [])
                    if class_scope(function_key(candidate_path, symbol)) is None
                ]
                if len(imported) == 1:
                    candidate_path, symbol = imported[0]
                    targets.add(function_key(candidate_path, symbol))
        return targets

    route_matches: dict[tuple[str, str, int, int], list[dict]] = {}
    remaining_call_nodes = [_ROUTE_CALL_RESOLUTION_NODE_BUDGET]
    call_resolution_cap_hit = [False]
    for root, routes in root_routes.items():
        previous: dict[tuple[str, str, int, int], tuple[str, str, int, int] | None] = {root: None}
        pending_nodes = [root]
        pending_index = 0
        while pending_index < len(pending_nodes) and remaining_call_nodes[0] > 0:
            current = pending_nodes[pending_index]
            pending_index += 1
            remaining_call_nodes[0] -= 1
            for candidate in call_targets(current):
                if candidate in previous:
                    continue
                previous[candidate] = current
                pending_nodes.append(candidate)
        if pending_index < len(pending_nodes):
            call_resolution_cap_hit[0] = True
        for target in target_findings.keys() & previous.keys():
            reverse_path = [target]
            cursor = previous[target]
            while cursor is not None:
                reverse_path.append(cursor)
                cursor = previous[cursor]
            call_path = [node[1] for node in reversed(reverse_path)]
            for route in routes:
                route_matches.setdefault(target, []).append({**route, "call_path": call_path})

    promoted = False
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        path, line = finding.get("path"), finding.get("line")
        if not isinstance(path, str) or not isinstance(line, int):
            continue
        key = finding_target_key.get(id(finding))
        matches = route_matches.get(key, []) if key is not None else []
        if matches and key in root_routes:
            finding["route_handler_context"] = True
            finding["route_context_basis"] = "finding line is inside a uniquely mapped HTTP handler"
        elif matches:
            finding["route_call_context"] = True
            finding["route_context_basis"] = "bounded AST call path from a mapped route handler"
        if matches:
            finding["routes"] = matches[:5]
            confidence = str(finding.get("confidence", "")).upper()
            if (
                finding.get("tool") == "joern"
                and finding.get("evidence_type") == "cross_file_candidate"
                and finding.get("request_input_flow") is True
                and finding.get("category") == "security"
                and bool(finding.get("cwe"))
                and confidence == "LOW"
                and finding.get("test_code") is not True
                and finding.get("unreachable_module") is not True
            ):
                finding["confidence"] = "MEDIUM"
                finding["hint"] = True
                finding["route_taint_candidate"] = True
                finding["confidence_basis"] = (
                    "Joern request-to-sink CPG path is reachable from a uniquely mapped HTTP route; "
                    "sanitizer and framework coverage remain bounded"
                )
                promoted = True
            corroborating = finding.get("corroborating_evidence")
            native_graph_flow = (
                finding.get("tool") == "aletheore_graph"
                and finding.get("evidence_type") == "internal_graph_taint_candidate"
                and finding.get("request_input_flow") is True
            ) or (
                isinstance(corroborating, list)
                and any(
                    isinstance(item, dict)
                    and item.get("evidence_type") == "internal_graph_taint_candidate"
                    and item.get("request_input_flow") is True
                    and isinstance(item.get("flow_source"), dict)
                    for item in corroborating
                )
            )
            if (
                native_graph_flow
                and finding.get("category") == "security"
                and bool(finding.get("cwe"))
                and confidence == "LOW"
                and finding.get("test_code") is not True
                and finding.get("unreachable_module") is not True
            ):
                finding["confidence"] = "MEDIUM"
                finding["hint"] = False
                finding["route_taint_candidate"] = True
                finding["confidence_basis"] = (
                    "Aletheore's resolved cross-file request-to-sink path is reachable from a uniquely mapped HTTP route; alias and sanitizer coverage remain bounded"
                )
                promoted = True
            if (
                finding.get("evidence_type") == "confirmed_flow"
                and finding.get("request_input_flow") is True
                and finding.get("category") == "security"
                and bool(finding.get("cwe"))
                and confidence in {"LOW", "MEDIUM"}
                and finding.get("test_code") is not True
                and finding.get("unreachable_module") is not True
            ):
                finding["confidence"] = "HIGH"
                finding["hint"] = False
                finding["route_confirmed_flow"] = True
                finding["confidence_basis"] = (
                    "confirmed request-input taint flow is reachable from a uniquely mapped HTTP route"
                )
                promoted = True

    if promoted:
        refresh_finding_summary(static_analysis)

    if resolution_cap_hit[0]:
        skipped = static_analysis.setdefault("tools_skipped", [])
        if isinstance(skipped, list):
            skipped.append({
                "tool": "route_handler_context",
                "reason": "route handler import resolution reached its bounded graph-node budget; remaining handlers were left unannotated",
            })
    if call_resolution_cap_hit[0]:
        skipped = static_analysis.setdefault("tools_skipped", [])
        if isinstance(skipped, list):
            skipped.append({
                "tool": "route_handler_context",
                "reason": "route call resolution reached its bounded function-node budget; remaining handlers were left unannotated",
            })
    if call_ast_cap_hit[0]:
        skipped = static_analysis.setdefault("tools_skipped", [])
        if isinstance(skipped, list):
            skipped.append({
                "tool": "route_handler_context",
                "reason": "route call resolution reached its bounded AST-node budget; remaining functions were left unannotated",
            })

    # A path-sensitive proof means this exact tainted value is validated on
    # every path to the sink. Preserve the proof for audit consumers while
    # keeping proven-safe flows out of actionable vulnerability findings.
    from aletheore.static_analysis.graph_guard_facts import split_by_guard

    guarded, candidates = split_by_guard(findings, repo_path)
    if guarded:
        existing = static_analysis.get("guarded_flows")
        static_analysis["guarded_flows"] = [
            *(existing if isinstance(existing, list) else []),
            *guarded,
        ]
        static_analysis["findings"] = candidates
        refresh_finding_summary(static_analysis)


def check_static_analysis(
    repo_path: Path,
    run_bearer: bool = False,
    run_joern: bool = False,
    sonarqube_host_url: str | None = None,
    run_infrastructure: bool = False,
    run_language_tools: bool = False,
) -> dict:
    findings: list[dict] = []
    dataflow_paths: list[dict] = []
    tools_run: list[str] = []
    tools_skipped: list[dict] = []
    opted_in = {"bearer": run_bearer, "joern": run_joern, "infrastructure": run_infrastructure}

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
            for note in result.get("tools_skipped") or []:  # a scanner that ran but hit a limit
                if isinstance(note, str):
                    note = {"tool": name, "reason": note.removeprefix(f"{name}: ")}
                tools_skipped.append(note)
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
                dataflow_paths.extend(result.get("dataflow_paths", []))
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
            skipped = language_result.get("tools_skipped", [])
            if skipped:
                tools_skipped.extend(
                    {"tool": "language_tools", "reason": reason}
                    for reason in skipped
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

    if any(
        str(item.get("rule_id") or item.get("check_id") or "").rsplit(".", 1)[-1]
        in {"sql-injection-c-hint", "sql-injection-cpp-hint"}
        for item in findings if isinstance(item, dict)
    ):
        try:
            from aletheore.static_analysis.graph_taint_c_cpp import filter_proven_c_cpp_sql_findings

            findings = filter_proven_c_cpp_sql_findings(findings, repo_path)
        except Exception as exc:  # noqa: BLE001 - optional precision proof must not abort the scan
            tools_skipped.append({
                "tool": "c_cpp_sql_sanitizer_proof",
                "reason": f"C/C++ SQL sanitizer proof unavailable: {type(exc).__name__}: {exc}",
            })

    from aletheore.static_analysis.graph_guard_facts import split_by_guard

    guarded_flows, findings = split_by_guard(_deduplicate_graph_candidates(findings), repo_path)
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
        "guarded_flows": guarded_flows,
        "dataflow_paths": dataflow_paths,
    }



