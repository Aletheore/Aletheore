"""The AIR evidence contract.

AIR (air.json) is consumed by the CLI, the MCP server, the hosted dashboard,
the GitHub App worker, and anything a customer writes against it. Until this
module, "the schema" existed only as the literal dict built at the end of
scan_repository, and the only guard was EVIDENCE_VERSION - which said whether
two builds *claimed* the same schema, never whether the evidence in hand
actually had the shape a consumer was about to index into. A producer-side
change that renamed or dropped a key shipped silently and surfaced as a
KeyError deep inside an unrelated module.

This module makes the contract explicit and machine-checkable:

  - AIR_JSON_SCHEMA is the contract, written as JSON Schema (draft 2020-12)
    so it can be published for external consumers verbatim.
  - validate_evidence() checks evidence against it, returning readable paths
    rather than raising from wherever the first bad index happened to be.
  - schema_fingerprint() lets a test fail when the contract changes without
    a matching EVIDENCE_VERSION bump. That test is the actual mechanism -
    the schema alone documents drift, the fingerprint prevents it.

The validator implements only the JSON Schema subset used below (type,
properties, required, items). That is a deliberate trade: a real jsonschema
dependency would pull a transitive tree into a CLI whose install size users
notice, to check four keywords. If the schema ever needs more expressive
power than this, take the dependency rather than growing the validator.
"""

import hashlib
import json

_STR: dict = {"type": "string"}
_INT: dict = {"type": "integer"}
_NUM: dict = {"type": "number"}
_BOOL: dict = {"type": "boolean"}
_NULLABLE_INT: dict = {"type": ["integer", "null"]}
_NULLABLE_NUM: dict = {"type": ["number", "null"]}
_ANY_LIST: dict = {"type": "array"}
_ANY_OBJECT: dict = {"type": "object"}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    """An object schema. Everything listed is required unless `required` is
    given explicitly - AIR sections are built unconditionally by
    scan_repository, so "present" is the norm and optionality is the
    exception worth spelling out.
    """
    return {
        "type": "object",
        "properties": properties,
        "required": sorted(properties) if required is None else sorted(required),
    }


def _with_optional(schema: dict, *keys: str) -> dict:
    """`schema` with `keys` still declared but no longer required, for sections added after
    evidence was already being stored: older air.json files stay valid until rescanned."""
    schema["required"] = [k for k in schema["required"] if k not in keys]
    return schema


def _arr(items: dict | None = None) -> dict:
    return {"type": "array"} if items is None else {"type": "array", "items": items}


# Findings arrays deliberately require only the fields every consumer reads.
# Detectors add their own extra keys and must stay free to; over-specifying
# here would turn a harmless additive change into a CI failure.
_SECRET_FINDING = _obj({"path": _STR, "line": _INT, "pattern": _STR})
_CLOUD_POSTURE_FINDING = _obj({
    "tool": _STR, "provider": _STR, "check_id": _STR, "severity": _STR,
    "status": _STR, "resource_types": _arr(_STR), "hint": _BOOL,
    "evidence_type": _STR,
})
_CLOUD_POSTURE = _obj({
    "schema_version": _INT,
    "source": _STR,
    "summary": _obj({
        "records_total": _INT,
        "status_counts": _ANY_OBJECT,
        "provider_record_counts": _ANY_OBJECT,
        "failed_checks_imported": _INT,
    }),
    "findings": _arr(_CLOUD_POSTURE_FINDING),
})
_ERROR_TYPE = _obj({"name": _STR, "file": _STR, "line": _INT, "bases": _ANY_LIST})
_RAISE_SITE = _obj({"file": _STR, "line": _INT, "error_type": _STR, "function": _STR})
_HANDLER = _obj({"file": _STR, "line": _INT, "catches": _ANY_LIST, "function": _STR})
_ERROR_SUMMARY = _obj({"name": _STR, "defined_in": _STR, "raised": _INT, "caught": _INT})
_ENDPOINT = _with_optional(_obj({"file": _STR, "line": _INT, "method": {"type": ["string", "null"]}, "path": _STR, "operationId": {"type": ["string", "null"]}, "protocol": _STR, "service": _STR, "consumer": _STR, "request_schema_refs": _ANY_LIST, "response_schema_refs": _ANY_LIST, "handler": _STR, "handler_end_line": _NULLABLE_INT, "docstring": {"type": ["string", "null"]}, "auth": {"type": ["object", "null"]}, "middleware": _ANY_LIST, "request_type": {"type": ["string", "null"]}, "response_type": {"type": ["string", "null"]}, "status_codes": _ANY_LIST, "is_test": _BOOL, "operation": {"type": ["string", "null"]}, "field": {"type": ["string", "null"]}, "resolver": {"type": ["object", "null"]}, "field_provenance": _ANY_OBJECT}), "operationId", "protocol", "service", "consumer", "request_schema_refs", "response_schema_refs", "handler", "handler_end_line", "docstring", "auth", "middleware", "request_type", "response_type", "status_codes", "is_test", "operation", "field", "resolver", "field_provenance")
# One normalized shape across every static-analysis tool (SonarQube,
# Semgrep, Bearer, gosec, Bandit, Joern, Trivy, PMD) - every downstream consumer (MCP tool,
# PR-review merge, AIRview) reads this regardless of which tool produced
# it. severity/type are each tool's own taxonomy mapped down to this
# shared set - see the per-tool scanner modules in
# aletheore/static_analysis/ for the exact mapping.
_STATIC_ANALYSIS_FINDING = _obj(
    {
        "tool": _STR,
        "rule_id": _STR,
        "severity": _STR,  # "blocker" | "critical" | "major" | "minor" | "info"
        "type": _STR,  # "bug" | "vulnerability" | "code_smell" | "privacy"
        "path": _STR,
        "line": _INT,
        "message": _STR,
        # CWE tags are normalized to canonical identifiers for compliance
        # exports and downstream filtering; other scanners may omit them.
        "cwe": _arr(_STR),
        # Semgrep custom rules may provide actionable remediation and
        # classification metadata. Optional to preserve the normalized shape
        # from scanners that do not publish these fields.
        "fix": _STR,
        "references": _arr(_STR),
        # Low-precision deterministic patterns remain available in detailed
        # evidence while downstream review surfaces can keep them out of
        # blocking/inline findings.
        "hint": _BOOL,
        # Semgrep's declared rule confidence, normalized for output tiering.
        "confidence": _STR,
        # Semgrep's upstream category taxonomy is preserved when available;
        # non-Semgrep tools remain unclassified rather than being guessed.
        "category": _STR,
    },
    required=["tool", "rule_id", "severity", "type", "path", "line", "message"],
)

# Same "only what consumers read" discipline as the findings arrays above.
# The extractor emits more per column (unique, default); those stay
# unspecified so a later ORM or Prisma source can add its own keys without a
# version bump. `schema` itself is gated - see schema_map.skipped_schema -
# but the section is always present with these keys, so `checked` is the
# only thing a consumer ever branches on.
_SCHEMA_COLUMN = _obj({"name": _STR, "type": _STR, "primary_key": _BOOL, "nullable": _BOOL})
_SCHEMA_TABLE = _obj({"name": _STR, "columns": _arr(_SCHEMA_COLUMN), "file": _STR, "line": _INT})
_SCHEMA_RELATION = _obj(
    {
        "from_table": _STR,
        "from_column": _STR,
        "to_table": _STR,
        "to_column": _STR,
        "file": _STR,
        "line": _INT,
    }
)
_SCHEMA_INDEX = _obj({"name": _STR, "table": _STR, "columns": _ANY_LIST, "unique": _BOOL})
_SCHEMA_MAP = _obj(
    {
        "checked": _BOOL,
        "tables": _arr(_SCHEMA_TABLE),
        "relations": _arr(_SCHEMA_RELATION),
        "indexes": _arr(_SCHEMA_INDEX),
        "unsupported": _ANY_LIST,
        "sources": _ANY_LIST,
    }
)
# import_confidence is optional and, when present, a plain object mapping a
# resolved import target (a value already present in this module's own
# "imports") to "inferred" or "ambiguous" - see scanner/graph.py's
# _extract_module. Omitted entirely for a module with no non-exact edges,
# which is the common case and every module in six of Aletheore's eleven
# supported languages (js/ts, go, rust, ruby, c/cpp), whose resolvers are
# never ambiguous at all.
_MODULE = _obj(
    {
        "path": _STR,
        "language": _STR,
        "imports": _ANY_LIST,
        "imported_by": _ANY_LIST,
        "import_confidence": _ANY_OBJECT,
    },
    required=["path", "language", "imports", "imported_by"],
)
# Fields added after 0.8.1 (EVIDENCE_VERSION 0.9.0). All optional: evidence written before
# them stays valid, and readers use .get() with the default the field's absence implies.
_UNREADABLE_FILE = _obj({"path": _STR, "reason": _STR})
_NULLABLE_STR: dict = {"type": ["string", "null"]}
_NULLABLE_BOOL: dict = {"type": ["boolean", "null"]}
# Both dependency checks report which manifests they covered. manifest_dirs is only present
# when a manifest sits below the root; unreadable_manifest_dirs only when one could not be read.
_DEPENDENCY_CHECK_OPTIONAL = {
    "reason": _NULLABLE_STR,
    "note": _STR,
    "manifest_dirs": _ANY_LIST,
    "unreadable_manifest_dirs": _ANY_LIST,
}
_NETWORK_ACCESS_AUDIT = _with_optional(_obj(
    {
        "checked": _BOOL,
        "scope": _STR,
        "configured_services": _ANY_LIST,
        "expected_domains": _ANY_LIST,
        "attempts": _ANY_LIST,
        "unplanned_dns_lookups": _ANY_LIST,
        "external_processes": _ANY_LIST,
        "dropped_attempts": _INT,
        "dropped_processes": _INT,
    }
), "expected_domains", "unplanned_dns_lookups")
_LANGUAGE = _obj({"name": _STR, "file_count": _INT, "loc": _INT})
_OWNERSHIP = _obj({"email": _STR, "commit_count": _INT, "percent": _NUM})
_BRANCH = _obj({"name": _STR, "type": _STR})
_CLUSTER = _obj({"id": _INT, "modules": _ANY_LIST})
_COVERAGE_FILE = _obj(
    {
        "path": _STR,
        "covered_lines": _arr(_INT),
        "missed_lines": _arr(_INT),
        "covered_branches": _NULLABLE_INT,
        "missed_branches": _NULLABLE_INT,
    }
)
_COVERAGE_TOTALS = _obj(
    {
        "covered_lines": _INT,
        "total_lines": _INT,
        "line_percent": _NUM,
        "covered_branches": _NULLABLE_INT,
        "total_branches": _NULLABLE_INT,
        "branch_percent": _NULLABLE_NUM,
    }
)
_COVERAGE_REPORTED_TOTALS = _obj(
    {
        "covered_lines": _NULLABLE_INT,
        "total_lines": _NULLABLE_INT,
        "covered_branches": _NULLABLE_INT,
        "total_branches": _NULLABLE_INT,
    }
)

AIR_JSON_SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://aletheore.com/schemas/air.schema.json",
    "title": "Aletheore Intermediate Representation (AIR)",
    "description": "Deterministic repository evidence produced by `aletheore scan`.",
    "type": "object",
    "required": [
        "aletheore_version",
        "architecture",
        "git",
        "repo_path",
        "repository",
        "scanned_at",
        "security",
    ],
    "properties": {
        "aletheore_version": _STR,
        "coverage": _obj(
            {
                "format": _STR,
                "report_path": _STR,
                "files": _arr(_COVERAGE_FILE),
                "totals": _COVERAGE_TOTALS,
                "reported_totals": _COVERAGE_REPORTED_TOTALS,
            }
        ),
        # The CLI/library version that wrote the file (aletheore_version above is the schema version).
        "cli_version": _STR,
        # Problems found in .aletheore.json while scanning, as readable sentences.
        "config_warnings": _arr(_STR),
        "scanned_at": _STR,
        # The commit the scan describes and whether the working tree had edits on top of it; null when git cannot say.
        "scan_state": _obj({"commit": _NULLABLE_STR, "dirty": _NULLABLE_BOOL}),
        "repo_path": _STR,
        "repository": _with_optional(_obj(
            {
                "languages": _arr(_LANGUAGE),
                "frameworks": _ANY_LIST,
                "ai_usage": _obj(
                    {
                        "providers": _ANY_LIST,
                        "orchestration": _ANY_LIST,
                        "vector_stores": _ANY_LIST,
                        "local_inference": _ANY_LIST,
                        "mcp": _ANY_LIST,
                    }
                ),
                "policy_docs": _ANY_LIST,
                "build_tools": _ANY_LIST,
                "monorepo": _obj(
                    {
                        "detected": _BOOL,
                        "workspaces": _ANY_LIST,
                        # One entry per directory holding a manifest: {path, manifests, ecosystems, name?}.
                        "packages": _ANY_LIST,
                        # "workspaces" | "multiple manifests" | null.
                        "reason": _NULLABLE_STR,
                        # True when manifest discovery hit its cap.
                        "manifests_truncated": _BOOL,
                    },
                    required=["detected", "workspaces"],
                ),
                "service_catalog": _obj({"checked": _BOOL, "entities": _ANY_LIST, "coverage": _ANY_OBJECT}),
                "database": _obj(
                    {
                        "orm_frameworks": _ANY_LIST,
                        "migration_directories": _ANY_LIST,
                        "schema_files": _ANY_LIST,
                        "schema": _SCHEMA_MAP,
                    }
                ),
                "infrastructure": _with_optional(_obj(
                    {
                        "docker_compose_services": _ANY_LIST,
                        "kubernetes_manifests": _ANY_LIST,
                        "terraform_files": _ANY_LIST,
                        "helm_charts": _ANY_LIST,
                        "terraform_references": _ANY_OBJECT,
                    }
                ), "terraform_references"),
                "environment_variables": _with_optional(_obj({"declared": _ANY_LIST, "reads": _ANY_LIST, "read_coverage": _ANY_OBJECT, "declaration_sites": _ANY_LIST, "declaration_coverage": _ANY_OBJECT, "matches": _ANY_LIST}), "reads", "read_coverage", "declaration_sites", "declaration_coverage", "matches"),
                "modules": _arr(_MODULE),
                "dependency_graph": _obj({"nodes": _ANY_LIST, "edges": _ANY_LIST}),
                "unparseable_files": _ANY_LIST,
                # Files a scan stage could not read, as {path, reason}.
                "unreadable_files": _arr(_UNREADABLE_FILE),
                "api_endpoints": _obj({"checked": _BOOL, "endpoints": _arr(_ENDPOINT), "unresolved_includes": _ANY_LIST,
                                       "truncated": _BOOL, "total": _INT, "total_is_lower_bound": _BOOL, "contract_drift": _ANY_OBJECT},
                                      required=["checked", "endpoints"]),
                "http_clients": _obj({"checked": _BOOL, "routes_checked": _BOOL, "calls": _ANY_LIST, "matches": _ANY_LIST,
                                       "websocket_calls": _ANY_LIST, "websocket_matches": _ANY_LIST,
                                       "coverage": _obj({"unresolved_calls": _arr(_obj({
                                           "method": {"type": ["string", "null"]}, "client": _STR,
                                       }, required=[]))}, required=[])},
                                      required=["checked", "routes_checked", "calls", "matches", "coverage"]),
                "api_protocol_clients": _obj({"checked": _BOOL, "grpc_calls": _ANY_LIST, "grpc_matches": _ANY_LIST,
                                               "graphql_calls": _ANY_LIST, "graphql_matches": _ANY_LIST,
                                               "graphql_coverage": _obj({"contract_operations": _INT, "documents_seen": _INT,
                                                                          "operations_seen": _INT, "truncated": _BOOL,
                                                                          "skipped_files": _ANY_LIST, "limitations": _STR}),
                                               "coverage": _obj({"contract_operations": _INT, "source_files_seen": _INT,
                                                                  "truncated": _BOOL, "skipped_files": _ANY_LIST,
                                                                  "limitations": _STR})}),
                "event_messaging": _obj({"checked": _BOOL, "brokers": _ANY_LIST, "producers": _ANY_LIST, "consumers": _ANY_LIST, "links": _ANY_LIST, "asyncapi_contracts": _ANY_LIST, "contract_links": _ANY_LIST, "asyncapi_coverage": _ANY_OBJECT, "coverage": _ANY_OBJECT}),
                "dead_code": _obj(
                    {
                        "unreachable_modules": _ANY_LIST,
                        "unused_dependencies": _ANY_LIST,
                        "entry_points_detected": _ANY_LIST,
                        "reachable_by_call": _ANY_LIST,
                    },
                    # scans made before call edges were used have no reachable_by_call
                    required=["unreachable_modules", "unused_dependencies", "entry_points_detected"],
                ),
                "call_graph": _obj(
                    {
                        "checked": _BOOL,
                        "reason": _STR,
                        "version": _INT,
                        "languages": _ANY_LIST,
                        "files": _ANY_LIST,
                        "edges": _ANY_LIST,
                        "truncated": _BOOL,
                        "stats": _ANY_OBJECT,
                        # The scan the calls were read in, when a quick rescan kept an earlier scan's call graph.
                        "carried_from": _STR,
                    },
                    required=["checked"],
                ),
                "error_handling": _obj(
                    {
                        "checked": _BOOL,
                        "error_types": _arr(_ERROR_TYPE),
                        "raise_sites": _arr(_RAISE_SITE),
                        "handlers": _arr(_HANDLER),
                        "by_error_type": _arr(_ERROR_SUMMARY),
                        "truncated": _BOOL,
                        "tools_skipped": _arr(_STR),
                    },
                    required=["checked"],
                ),
            }
        ), "error_handling", "unreadable_files", "call_graph", "http_clients", "api_protocol_clients", "event_messaging"),
        # A repo with no commits yields {"available": False} and nothing
        # else, so `available` is the only unconditionally required key here.
        # Consumers must branch on it before reading anything below.
        "git": _obj(
            {
                "available": _BOOL,
                "branches": _arr(_BRANCH),
                "commit_cadence": _obj(
                    {
                        "weekly_counts": _ANY_LIST,
                        "trend": _STR,
                        "most_recent_week_partial": _BOOL,
                    }
                ),
                "ownership": _arr(_OWNERSHIP),
                "file_ownership": _ANY_OBJECT,
                "repo_age_days": _INT,
                "total_commits": _INT,
                "history_depth_limited": _BOOL,
                "hotspots": _ANY_LIST,
                "recently_updated": _ANY_LIST,
                "symbol_intent": _with_optional(_obj({"checked": _BOOL, "symbols": _ANY_LIST,
                                                        "coverage": _ANY_OBJECT, "reason": _STR}), "reason"),
                # Why git data is missing when available is false (no repository, no commits yet).
                "reason": _STR,
            },
            required=["available"],
        ),
        "security": _obj(
            {
                "secrets": _obj(
                    {
                        "scanned_files": _INT,
                        "findings": _arr(_SECRET_FINDING),
                        "history_scanned_commits": _INT,
                        "history_findings": _ANY_LIST,
                    }
                ),
                "dependency_inventory": _obj(
                    {
                        "checked": _BOOL,
                        "reason": _NULLABLE_STR,
                        "component_count": _INT,
                        "components": _arr(_obj({
                            "ecosystem": _STR,
                            "name": _STR,
                            "version": _STR,
                            "manifests": _ANY_LIST,
                        })),
                        **_DEPENDENCY_CHECK_OPTIONAL,
                    },
                    required=["checked", "reason", "component_count", "components"],
                ),
                "dependency_vulnerabilities": _obj(
                    {"checked": _BOOL, "findings": _ANY_LIST, **_DEPENDENCY_CHECK_OPTIONAL},
                    required=["checked", "findings"],
                ),
                "dependency_licenses": _obj(
                    {"checked": _BOOL, "findings": _ANY_LIST, **_DEPENDENCY_CHECK_OPTIONAL},
                    required=["checked", "findings"],
                ),
                "static_analysis": _with_optional(_obj(
                    {
                        "checked": _BOOL,
                        "tools_run": _ANY_LIST,
                        "tools_skipped": _ANY_LIST,
                        "tier_counts": _obj({"HIGH": _INT, "MEDIUM": _INT, "INFO": _INT}),
                        "category_counts": _obj({
                            "security": _INT,
                            "correctness": _INT,
                            "supply-chain": _INT,
                            "performance": _INT,
                            "portability": _INT,
                            "reliability": _INT,
                            "other": _INT,
                        }),
                        "findings": _arr(_STATIC_ANALYSIS_FINDING),
                        "guarded_flows": _ANY_LIST,
                        "dataflow_paths": _ANY_LIST,
                    }
                ), "tier_counts", "category_counts", "guarded_flows"),
                "network_access_audit": _NETWORK_ACCESS_AUDIT,
                # External Prowler cloud-account evidence is optional and has
                # no source-code path; imported findings remain explicit hints.
                "cloud_posture": _CLOUD_POSTURE,
            },
            required=[
                "secrets",
                "dependency_vulnerabilities",
                "dependency_licenses",
                "static_analysis",
            ],
        ),
        "architecture": _obj(
            {
                "clusters": _arr(_CLUSTER),
                "cross_cluster_edges": _ANY_LIST,
                "layer_violations": _obj(
                    {
                        "convention_detected": _BOOL,
                        "layers": _ANY_LIST,
                        "violations": _ANY_LIST,
                    }
                ),
                # null whenever the repo ships no architecture config, which
                # is the common case.
                "config_applied": {"type": ["object", "null"]},
            }
        ),
    },
}

_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


def _type_matches(value: object, expected: str) -> bool:
    python_type = _JSON_TYPES[expected]
    # bool is a subclass of int in Python; AIR distinguishes them and a
    # counter that started returning True would be a real defect.
    if expected in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, python_type)


def _validate(value: object, schema: dict, path: str, errors: list[str], deep: bool) -> None:
    expected = schema.get("type")
    if expected is not None:
        allowed = [expected] if isinstance(expected, str) else list(expected)
        if not any(_type_matches(value, option) for option in allowed):
            errors.append(
                f"{path}: expected {' or '.join(allowed)}, got {type(value).__name__}"
            )
            return

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required key missing")
        for key, subschema in schema.get("properties", {}).items():
            if key in value:
                _validate(value[key], subschema, f"{path}.{key}", errors, deep)

    elif isinstance(value, list) and deep:
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{index}]", errors, deep)


def validate_evidence(evidence: object, *, deep: bool = False) -> list[str]:
    """Problems found in `evidence`, as readable paths. Empty means valid.

    `deep=False` (the default, and what the read path uses) checks the
    section skeleton: every required key present, every container the right
    type. That is what a consumer about to index into evidence actually
    depends on, and it stays O(sections) regardless of repo size.

    `deep=True` additionally validates every element of every typed array.
    On a large repo that is tens of thousands of objects, so it is meant for
    the conformance test rather than the hot path.
    """
    errors: list[str] = []
    _validate(evidence, AIR_JSON_SCHEMA, "evidence", errors, deep)
    return errors


def schema_fingerprint() -> str:
    """Stable hash of the contract.

    Pinned by a test against EVIDENCE_VERSION so the schema cannot change
    without the version changing too - which is the whole point of having a
    version. See tests/test_air_schema.py.
    """
    canonical = json.dumps(AIR_JSON_SCHEMA, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]
