import json
import os
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import toon

from aletheore import skill_hub
from aletheore.mcp_server import _compact_tool_schemas, build_server
from aletheore.search_index import IndexNotFoundError
from aletheore.schema_map import skipped_schema
from tests.air_fixtures import minimal_air_evidence


def tool_result_body(result):
    # mcp 2.x's call_tool() returns a CallToolResult object (with a .content
    # list of content blocks) instead of the raw (content_list, ...) tuple
    # FastMCP 1.x returned - this helper is the one place that shape leaks
    # into these tests, so it's the only place that needs to know about it.
    # Large or unsupported TOON shapes deliberately fall back to JSON in
    # _toon_result; try that representation before decoding compact TOON.
    encoded = result.content[0].text
    try:
        return json.loads(encoded)
    except json.JSONDecodeError:
        return toon.decode(encoded)


def make_repo_with_evidence(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    aletheore_dir = repo / ".aletheore"
    aletheore_dir.mkdir(parents=True)
    # Starts from minimal_air_evidence() (schema-valid, every collection
    # empty) rather than a hand-rolled dict - read_evidence now routes
    # through load_evidence_file, which validates full AIR schema shape,
    # not just the version stamp. A hand-rolled dict here previously got
    # away with omitting several required repository.* keys (ai_usage,
    # build_tools, frameworks, monorepo, policy_docs) because nothing ever
    # checked for them.
    evidence = minimal_air_evidence()
    evidence["scanned_at"] = "2026-07-15T10:00:00+00:00"
    evidence["repo_path"] = str(repo)
    evidence["repository"].update({
            "languages": [{"name": "python", "file_count": 2}],
            "modules": [
                {
                    "path": "a.py",
                    "imports": ["b.py"],
                    "imported_by": [],
                    "symbols": {
                        "functions": [{"name": "foo", "start_line": 1, "end_line": 1}],
                        "classes": [],
                    },
                },
                {
                    "path": "b.py",
                    "imports": [],
                    "imported_by": ["a.py"],
                    "symbols": {"functions": [], "classes": []},
                },
            ],
            "dependency_graph": {"nodes": ["a.py", "b.py"], "edges": [["a.py", "b.py"]]},
            "api_endpoints": {
                "checked": True,
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/health",
                        "framework": "fastapi",
                        "file": "a.py",
                        "line": 1,
                        "handler": "foo",
                        "unresolved": False,
                    }
                ],
            },
            "dead_code": {
                "unreachable_modules": [{"path": "unused.py", "reason": "no imports"}],
                "unused_dependencies": [],
                "entry_points_detected": ["a.py"],
            },
            "database": {
                "orm_frameworks": [],
                "migration_directories": [{"path": "migrations", "file_count": 4}],
                "schema_files": [],
                # Unchecked rather than omitted: this override replaces the
                # whole `database` object, so it has to restate every key
                # minimal_air_evidence() would have supplied - and the gated
                # shape is what an unentitled scan actually writes.
                "schema": skipped_schema("requires a paid plan"),
            },
            "infrastructure": {
                "docker_compose_services": [{"file": "docker-compose.yml", "services": ["web"]}],
                "kubernetes_manifests": [],
                "terraform_files": [],
                "helm_charts": [],
            },
            "environment_variables": {
                "declared": [{"name": "FOO", "source": ".env.example"}],
            },
    })
    evidence["git"].update({
        "branches": [{"name": "main", "ahead_of_main": 0}],
        "ownership": [{"path": "a.py", "top_author": "alice"}],
        "total_commits": 5,
        "repo_age_days": 30,
        "commit_cadence": {"weekly_counts": [1, 2, 1], "trend": "stable", "most_recent_week_partial": False},
        "hotspots": [
            {
                "path": "a.py",
                "churn_count": 3,
                "co_change_partners": [{"path": "b.py", "co_occurrences": 2}],
                "dependents_count": 0,
            }
        ],
    })
    evidence["security"]["secrets"].update({
        "findings": [],
        "history_scanned_commits": 0,
        "history_findings": [],
    })
    evidence["security"]["dependency_vulnerabilities"] = {
        "checked": True,
        "reason": None,
        "findings": [],
    }
    evidence["architecture"].update({
        "clusters": [{"id": 0, "modules": ["a.py", "b.py"]}],
        "cross_cluster_edges": [],
        "layer_violations": {"convention_detected": False, "layers": [], "violations": []},
    })
    (aletheore_dir / "air.json").write_text(json.dumps(evidence))
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    return repo


def test_read_evidence_caches_parsed_result_until_the_file_changes(tmp_path, monkeypatch):
    # Before this fix, every single MCP tool call re-read and re-parsed the
    # whole evidence file from disk, with no caching across calls in the
    # same long-lived MCP server process - real, entirely avoidable latency
    # on a large repo's multi-hundred-MB evidence file.
    import time

    from aletheore.mcp_server import read_evidence

    monkeypatch.setattr("aletheore.mcp_server._evidence_cache", {})
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"

    read_count = {"n": 0}
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self == evidence_path:
            read_count["n"] += 1
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)

    first = read_evidence(repo)
    second = read_evidence(repo)

    assert read_count["n"] == 1
    assert first is second

    time.sleep(0.01)
    updated = json.loads(real_read_text(evidence_path))
    updated["scanned_at"] = "2026-07-16T00:00:00+00:00 - a longer value to change file size too"
    evidence_path.write_text(json.dumps(updated))

    third = read_evidence(repo)

    assert read_count["n"] == 2
    assert third["scanned_at"].startswith("2026-07-16")


def test_read_evidence_rejects_a_malformed_but_version_compatible_file(tmp_path, monkeypatch):
    # read_evidence used to only check the version stamp, via its own bare
    # json.loads - a truncated or hand-edited air.json with a *compatible*
    # version passed straight through and only failed later as a raw
    # KeyError deep inside whichever tool first touched the missing/wrong
    # field, instead of one clear, actionable error naming what's wrong.
    from aletheore.evidence import MalformedEvidenceError
    from aletheore.mcp_server import read_evidence

    monkeypatch.setattr("aletheore.mcp_server._evidence_cache", {})
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    del evidence["repository"]
    evidence_path.write_text(json.dumps(evidence))

    with pytest.raises(MalformedEvidenceError):
        read_evidence(repo)


def test_read_evidence_rejects_an_incompatible_schema_version(tmp_path, monkeypatch):
    from aletheore.evidence import IncompatibleEvidenceVersionError
    from aletheore.mcp_server import read_evidence

    monkeypatch.setattr("aletheore.mcp_server._evidence_cache", {})
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["aletheore_version"] = "999.999.999"
    evidence_path.write_text(json.dumps(evidence))

    with pytest.raises(IncompatibleEvidenceVersionError):
        read_evidence(repo)


def test_read_evidence_rejects_evidence_with_no_version_field(tmp_path, monkeypatch):
    from aletheore.evidence import IncompatibleEvidenceVersionError
    from aletheore.mcp_server import read_evidence

    monkeypatch.setattr("aletheore.mcp_server._evidence_cache", {})
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    del evidence["aletheore_version"]
    evidence_path.write_text(json.dumps(evidence))

    with pytest.raises(IncompatibleEvidenceVersionError):
        read_evidence(repo)


@pytest.mark.asyncio
async def test_build_server_registers_expected_tools(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    # Every effect permitted, so this stays an inventory of the full tool
    # surface. What the *default* posture registers is covered in
    # tests/test_mcp_consent.py.
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))

    tools = await server.list_tools()
    names = {t.name for t in tools}

    expected = {
        "aletheore_imports",
        "aletheore_imported_by",
        "aletheore_page",
        "aletheore_symbols",
        "aletheore_branch",
        "aletheore_ownership",
        "aletheore_secrets",
        "aletheore_vulnerabilities",
        "aletheore_licenses",
        "aletheore_static_analysis",
        "aletheore_endpoints",
        "aletheore_cluster",
        "aletheore_layer_violations",
        "aletheore_dead_code",
        "aletheore_hotspots",
        "aletheore_decisions",
        "aletheore_database",
        "aletheore_infrastructure",
        "aletheore_environment_variables",
        "aletheore_http_clients",
        "aletheore_error_handling",
        "aletheore_changes",
        "aletheore_neighborhood",
        "aletheore_get_blast_radius",
        "aletheore_symbol_path",
        "aletheore_list",
        "aletheore_overview",
        "aletheore_search",
        "aletheore_ast_pattern",
        "aletheore_symbol_source",
        "aletheore_calls",
        "aletheore_locate",
        "aletheore_verify_citations",
        "aletheore_change_impact",
        "aletheore_explain",
        "aletheore_runtime_error",
        "aletheore_scan",
        "aletheore_healthcheck",
        "aletheore_dast",
        "aletheore_index",
        "aletheore_search_codebase",
        "aletheore_managed_audit",
        "aletheore_find_evidence_for_endpoint",
        "aletheore_find_evidence_for_symbol",
        "aletheore_find_evidence_for_dependency",
        "aletheore_list_skills",
        "aletheore_ask",
        "aletheore_find_skill",
        "aletheore_find_external_skills",
        "aletheore_search_skills",
        "aletheore_get_skill",
        "aletheore_get_skill_file",
        "aletheore_add_custom_skill",
        "aletheore_remove_custom_skill",
    }
    assert expected.issubset(names)
    assert len(names) == 54
    assert "aletheore_answer" not in names


def test_build_server_surfaces_instructions_in_the_handshake(tmp_path):
    # Unlike a resource the connecting agent would have to separately think
    # to fetch, `instructions` is surfaced in the MCP `initialize` handshake
    # itself - every client shows it to the agent before any tool is called.
    repo = make_repo_with_evidence(tmp_path)

    server = build_server(repo)

    assert server.instructions
    assert "aletheore_overview" in server.instructions
    assert "vocabulary" in server.instructions.lower()


# Every tool definition is sent to the agent on every turn, so their size is a recurring token cost. Measured on the
# full profile: 51,242 characters of compact JSON before the schema boilerplate was stripped, 36,769 after. The
# ceiling leaves room for a few new tools; raise it deliberately, not by accident.
FULL_PROFILE_DEFINITION_CHAR_CEILING = 40_000


@pytest.mark.asyncio
async def test_tool_definitions_carry_no_generator_boilerplate_and_stay_small(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    tools = await build_server(repo).list_tools()
    for tool in tools:
        schema = tool.input_schema
        assert "title" not in schema, tool.name
        for name, prop in (schema.get("properties") or {}).items():
            assert "title" not in prop, (tool.name, name)
            assert prop.get("default", 0) is not None, (tool.name, name)  # no `default: null`
            assert not any(o.get("type") == "null" for o in prop.get("anyOf", [])), (tool.name, name)
    size = sum(len(json.dumps(t.model_dump(by_alias=True, exclude_none=True), separators=(",", ":"))) for t in tools)
    assert size <= FULL_PROFILE_DEFINITION_CHAR_CEILING, size


@pytest.mark.asyncio
async def test_compaction_keeps_what_a_client_needs_to_call_the_tools(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    by_name = {t.name: t for t in await build_server(repo).list_tools()}
    imports = by_name["aletheore_imports"]
    assert imports.input_schema["required"] == ["target"]
    props = by_name["aletheore_page"].input_schema["properties"]
    # optional arguments stay typed (not a union with null) and keep their descriptions
    assert props["section"]["type"] == "string" and props["section"]["description"]
    assert props["offset"]["type"] == "integer" and props["limit"]["type"] == "integer"
    # read-only tools keep the hints a client uses to skip a permission prompt
    assert imports.annotations.read_only_hint is True and imports.annotations.open_world_hint is False
    assert imports.annotations.destructive_hint is None and imports.annotations.idempotent_hint is None

    scan = by_name["aletheore_scan"].input_schema["properties"]
    assert scan["check_infrastructure"]["type"] == "boolean"
    assert "cloud accounts" in scan["check_infrastructure"]["description"]
    assert scan["check_language_tools"]["type"] == "boolean"
    assert "project build scripts are not executed" in scan["check_language_tools"]["description"]


@pytest.mark.asyncio
async def test_aletheore_scan_passes_optional_scanner_flags(tmp_path, monkeypatch):
    from aletheore import mcp_server

    calls = []
    monkeypatch.setattr(mcp_server, "scan_repository", lambda *_args, **kwargs: calls.append(kwargs) or {})
    monkeypatch.setattr(mcp_server, "write_evidence", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "save_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_scan_summary", lambda _evidence: {})
    server = build_server(tmp_path)

    await server.call_tool(
        "aletheore_scan",
        {"check_infrastructure": True, "check_language_tools": True},
    )

    assert calls == [{
        "check_vulnerabilities": True,
        "scan_git_history": True,
        "check_licenses": True,
        "map_endpoints": True,
        "run_infrastructure": True,
        "run_language_tools": True,
    }]


def test_compaction_preserves_non_simple_any_of_schemas():
    tool = MagicMock()
    tool.annotations = None
    tool.parameters = {
        "properties": {
            "reference": {"anyOf": [{"$ref": "#/definitions/Reference"}, {"type": "null"}]},
            "nested": {"anyOf": [{"anyOf": [{"type": "string"}, {"type": "integer"}]}, {"type": "null"}]},
        }
    }
    server = MagicMock()
    server._tool_manager.list_tools.return_value = [tool]

    _compact_tool_schemas(server)

    assert "$ref" in tool.parameters["properties"]["reference"]["anyOf"][0]
    assert "anyOf" in tool.parameters["properties"]["nested"]


LEAN_TOOL_NAMES = {
    "aletheore_ask", "aletheore_imports", "aletheore_imported_by", "aletheore_symbols", "aletheore_get_blast_radius",
    "aletheore_list", "aletheore_overview", "aletheore_locate", "aletheore_symbol_source",
    "aletheore_page",  # the cut-result continue hint for imports/imported_by/symbols points at it
}


@pytest.mark.asyncio
async def test_lean_profile_exposes_exactly_the_direct_tools_agents_use_and_is_far_smaller(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    lean = await build_server(repo, profile="lean").list_tools()
    full = await build_server(repo).list_tools()
    assert {t.name for t in lean} == LEAN_TOOL_NAMES
    assert LEAN_TOOL_NAMES < {t.name for t in full}  # nothing is lean-only: it is a subset of the full profile

    def size(tools):
        return sum(len(json.dumps(t.model_dump(by_alias=True, exclude_none=True), separators=(",", ":"))) for t in tools)

    assert size(lean) * 3 < size(full)
    assert size(lean) <= 11_000, size(lean)


@pytest.mark.asyncio
async def test_lean_profile_tools_answer_and_the_profile_is_selectable(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, profile="lean")
    # the router tool in the lean profile does not point at tools the profile lacks
    result = await server.call_tool("aletheore_ask", {"question": "what is this repo"})
    assert "overview" in str(result).lower() or "repository" in str(result).lower()
    with pytest.raises(ValueError, match="lean"):
        build_server(repo, profile="nonsense")


@pytest.mark.asyncio
async def test_dynamic_query_tools_have_distinct_non_generic_descriptions(tmp_path):
    # Before this fix, every one of these 16 tools shared the same templated
    # description ("Query 'X' from the scanned repository's evidence.") with
    # no indication of what `target` means for that specific tool - an LLM
    # caller had no way to tell "target is a file path" from "target is a
    # branch name" from "this tool takes no target at all".
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    tools = await server.list_tools()
    by_name = {t.name: t for t in tools}

    dynamic_tool_names = [
        "aletheore_imports",
        "aletheore_imported_by",
        "aletheore_symbols",
        "aletheore_branch",
        "aletheore_ownership",
        "aletheore_secrets",
        "aletheore_vulnerabilities",
        "aletheore_licenses",
        "aletheore_static_analysis",
        "aletheore_endpoints",
        "aletheore_cluster",
        "aletheore_layer_violations",
        "aletheore_dead_code",
        "aletheore_hotspots",
        "aletheore_database",
        "aletheore_infrastructure",
        "aletheore_environment_variables",
        "aletheore_error_handling",
    ]
    descriptions = [by_name[name].description for name in dynamic_tool_names]

    assert len(set(descriptions)) == len(dynamic_tool_names)
    assert not any(d.startswith("Query '") for d in descriptions)
    assert "file path" in by_name["aletheore_imports"].description
    assert "branch name" in by_name["aletheore_branch"].description
    assert "Takes no target" in by_name["aletheore_vulnerabilities"].description


@pytest.mark.asyncio
async def test_answer_tool_present_with_adapter(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, answer_adapter=MagicMock(requires_consent=False))

    tools = await server.list_tools()
    names = {t.name for t in tools}

    assert "aletheore_answer" in names


def test_toon_result_falls_back_to_json_on_encoding_failure(monkeypatch):
    from aletheore.mcp_server import _toon_result
    from aletheore.toon_encoding import ToonEncodingError

    def _boom(_data):
        raise ToonEncodingError("simulated failure")

    monkeypatch.setattr("aletheore.mcp_server.to_toon", _boom)

    result = _toon_result({"symbols": ["a", "b"]})

    assert json.loads(result) == {"result": {"symbols": ["a", "b"]}}


@pytest.mark.asyncio
async def test_aletheore_search_codebase_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    with patch(
        "aletheore.mcp_server.search_index",
        return_value=[{"module_path": "a.py", "symbol_name": "foo"}],
    ):
        result = await server.call_tool(
            "aletheore_search_codebase", {"query": "where is foo", "k": 1}
        )

    assert tool_result_body(result)["result"] == [{"module_path": "a.py", "symbol_name": "foo"}]


@pytest.mark.asyncio
async def test_aletheore_search_codebase_returns_friendly_error_when_index_not_built(tmp_path):
    # Before this fix, this raised IndexNotFoundError straight through MCPServer's
    # own exception wrapping, which reused the CLI's own message ("run
    # 'aletheore index <path>' first") - correct advice for a human at a
    # terminal, useless for an agent that only has MCP tools and can't run
    # shell commands. It should be told to call aletheore_index instead.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    with patch(
        "aletheore.mcp_server.search_index",
        side_effect=IndexNotFoundError("no index found"),
    ):
        result = await server.call_tool("aletheore_search_codebase", {"query": "where is foo"})

    assert tool_result_body(result)["result"] == {
        "error": "no semantic index built yet for this repository - call the aletheore_index tool first"
    }


@pytest.mark.asyncio
async def test_aletheore_search_codebase_returns_friendly_error_on_dimension_mismatch(tmp_path):
    from aletheore.mcp_server import IndexDimensionMismatchError

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    with patch(
        "aletheore.mcp_server.search_index",
        side_effect=IndexDimensionMismatchError("the index at ... holds 1536-dimension vectors ..."),
    ):
        result = await server.call_tool("aletheore_search_codebase", {"query": "where is foo"})

    assert "1536-dimension" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_answer_returns_friendly_error_when_index_not_built(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, answer_adapter=MagicMock(requires_consent=False))

    with patch(
        "aletheore.mcp_server.answer_question",
        side_effect=IndexNotFoundError("no index found"),
    ):
        result = await server.call_tool("aletheore_answer", {"question": "what does foo do"})

    assert tool_result_body(result)["result"] == {
        "error": "no semantic index built yet for this repository - call the aletheore_index tool first"
    }


@pytest.mark.asyncio
async def test_aletheore_answer_returns_friendly_error_on_dimension_mismatch(tmp_path):
    # Same class of bug as aletheore_search_codebase above: answer_question
    # calls search_index too (see aletheore/answer.py), so it can raise the
    # same IndexDimensionMismatchError. Before this fix, aletheore_answer
    # only caught IndexNotFoundError and let this one escape as a raw
    # traceback.
    from aletheore.mcp_server import IndexDimensionMismatchError

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, answer_adapter=MagicMock(requires_consent=False))

    with patch(
        "aletheore.mcp_server.answer_question",
        side_effect=IndexDimensionMismatchError("the index at ... holds 1536-dimension vectors ..."),
    ):
        result = await server.call_tool("aletheore_answer", {"question": "what does foo do"})

    assert "1536-dimension" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_answer_tool_forbids_hosted_embeddings_by_default(tmp_path):
    # Regression test: aletheore_answer used to call answer_question with no
    # allow_hosted argument at all, so the question (and retrieved chunks)
    # still reached Aletheore's hosted embedding endpoint whenever a token
    # was configured, regardless of the operator's actual EFFECT_EXTERNAL
    # grant - unlike aletheore_index/aletheore_search_codebase, which this
    # same default-posture test already covers for their own hosted calls.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, answer_adapter=MagicMock(requires_consent=False))  # default effects, no `allow=` override

    with patch("aletheore.mcp_server.answer_question", return_value={"answer": "", "cited_chunks": [], "confidence_gated": True}) as mock_answer:
        await server.call_tool("aletheore_answer", {"question": "what does foo do"})

    assert mock_answer.call_args.kwargs["allow_hosted"] is False


@pytest.mark.asyncio
async def test_aletheore_answer_tool_permits_hosted_embeddings_when_external_is_allowed(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(
        repo, answer_adapter=MagicMock(requires_consent=False), allow=frozenset({"write", "network", "external"})
    )

    with patch("aletheore.mcp_server.answer_question", return_value={"answer": "", "cited_chunks": [], "confidence_gated": True}) as mock_answer:
        await server.call_tool("aletheore_answer", {"question": "what does foo do"})

    assert mock_answer.call_args.kwargs["allow_hosted"] is True


@pytest.mark.asyncio
async def test_aletheore_index_tool_builds_the_search_index(tmp_path):
    # Before this fix, aletheore_search_codebase/aletheore_answer required
    # .aletheore/index.lancedb, buildable only via the CLI's `aletheore
    # index` command - no MCP tool existed to build it, forcing an agent
    # using only MCP tools to shell out anyway.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    with patch("aletheore.search_index.build_index", return_value=7) as mock_build_index:
        result = await server.call_tool("aletheore_index", {})

    assert tool_result_body(result)["result"] == {"indexed_chunks": 7}
    mock_build_index.assert_called_once()


@pytest.mark.asyncio
async def test_aletheore_index_tool_forbids_hosted_embeddings_by_default(tmp_path):
    # Default MCP posture is EFFECT_WRITE + EFFECT_NETWORK only (mcp_server.py's
    # _DEFAULT_ALLOWED_EFFECTS) - EFFECT_EXTERNAL is off, so a logged-in user's
    # code must not silently reach the hosted embedding endpoint through MCP.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)  # default effects, no `allow=` override

    with patch("aletheore.search_index.build_index", return_value=3) as mock_build_index:
        await server.call_tool("aletheore_index", {})

    _, kwargs = mock_build_index.call_args
    assert kwargs["allow_hosted"] is False


@pytest.mark.asyncio
async def test_aletheore_index_tool_permits_hosted_embeddings_when_external_is_allowed(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))

    with patch("aletheore.search_index.build_index", return_value=3) as mock_build_index:
        await server.call_tool("aletheore_index", {})

    _, kwargs = mock_build_index.call_args
    assert kwargs["allow_hosted"] is True


@pytest.mark.asyncio
async def test_aletheore_index_tool_returns_error_instead_of_raising(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    def _raise(*args, **kwargs):
        raise RuntimeError("no embedding provider available")

    with patch("aletheore.search_index.build_index", side_effect=_raise):
        result = await server.call_tool("aletheore_index", {})

    assert tool_result_body(result)["result"] == {"error": "no embedding provider available"}


@pytest.mark.asyncio
async def test_aletheore_imports_tool_returns_correct_result(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_imports", {"target": "a.py"})

    assert tool_result_body(result) == {"result": ["b.py"]}


@pytest.mark.asyncio
async def test_aletheore_overview_returns_repo_summary(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_overview", {})

    body = tool_result_body(result)["result"]
    assert body["module_count"] == 2
    assert "languages" in body
    assert "git" in body


@pytest.mark.asyncio
async def test_aletheore_calls_lists_callers_and_callees_from_the_stored_call_graph(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["call_graph"] = {
        "checked": True, "version": 1, "languages": ["python"], "files": ["a.py"],
        "edges": [[0, "bar", 7, 0, "foo", 1, 0]], "truncated": False,
        "stats": {"call_sites": 1, "edges": 1, "external": 0, "unresolved": 0},
    }
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_calls", {"file": "a.py", "symbol": "foo", "direction": "callers"})

    text = result.content[0].text
    assert "bar" in text and "a.py:7" in text and "source: scan" in text


@pytest.mark.asyncio
async def test_aletheore_symbol_source_returns_exact_source(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "foo"})

    lines = result.content[0].text.split("\n")
    assert lines[0] == "a.py::foo L1-1" and lines[1:] == ["def foo():"]


@pytest.mark.asyncio
async def test_aletheore_symbol_source_reports_an_unknown_symbol_as_an_error_not_a_crash(tmp_path):
    # Real gap reported live (GitHub issue #846, verified against this exact
    # code before fixing): find_symbol_source raises SymbolNotFoundInEvidenceError
    # for a real module with no matching symbol, and this tool had no
    # try/except at all - unlike the CLI's own symbol-source command and
    # aletheore_ast_pattern right above this tool in the same file, both of
    # which catch their own evidence-lookup errors and return {"error": ...}.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "does_not_exist"})

    assert "does_not_exist" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_symbol_source_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "does/not/exist.py", "symbol": "foo"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_verify_citations_reports_verified_and_unverified(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    (repo / "a.py").write_text("def foo():\n    pass\n")
    server = build_server(repo)

    report = "See `a.py:1` for the real one and `nonexistent.py:5` for the fake one."
    result = await server.call_tool("aletheore_verify_citations", {"report_text": report})

    body = tool_result_body(result)["result"]
    assert body["total_citations"] == 2
    assert len(body["verified"]) == 1
    assert len(body["unverified"]) == 1
    assert body["unverified"][0]["file"] == "nonexistent.py"


@pytest.mark.asyncio
async def test_aletheore_change_impact_reports_the_changed_symbol_and_what_the_call_graph_could_not_see(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_change_impact", {"target": "a.py:foo"})

    body = tool_result_body(result)["result"]
    assert [(c["kind"], c["symbol"]) for c in body["changed"]] == [("symbol", "foo")]
    assert body["coverage"]["call_graph_available"] is False  # the fixture evidence has no call graph: said, not hidden
    assert any("behaviour change is not inferred" in line for line in body["limits"])


@pytest.mark.asyncio
async def test_aletheore_change_impact_reports_errors_as_tool_errors(tmp_path):
    server = build_server(make_repo_with_evidence(tmp_path))

    unknown = await server.call_tool("aletheore_change_impact", {"target": "no/such.py"})
    neither = await server.call_tool("aletheore_change_impact", {})
    bad_ref = await server.call_tool("aletheore_change_impact", {"diff_base": "--output=x"})

    assert "no/such.py" in tool_result_body(unknown)["result"]["error"]
    assert "targets" in tool_result_body(neither)["result"]["error"] or "diff" in tool_result_body(neither)["result"]["error"]
    assert "not a ref" in tool_result_body(bad_ref)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_runtime_error_resolves_the_innermost_frame(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    if (repo / "a.py").exists():
        os.utime(repo / "a.py", (0, 0))  # not modified after the fixture's scan date
    server = build_server(repo)

    trace = 'Traceback (most recent call last):\n  File "/srv/app/a.py", line 1, in foo\nValueError: bad\n'
    result = await server.call_tool("aletheore_runtime_error", {"trace": trace})

    body = tool_result_body(result)["result"]
    assert body["exception_type"] == "ValueError"
    resolution = body["frames"][-1]["resolution"]
    assert resolution["file"] == "a.py"
    assert resolution["symbol"] == "foo"
    assert resolution["confidence"] == "exact"


@pytest.mark.asyncio
async def test_aletheore_runtime_error_flags_text_without_frames_as_an_error(tmp_path):
    server = build_server(make_repo_with_evidence(tmp_path))

    result = await server.call_tool("aletheore_runtime_error", {"trace": "nothing useful"})

    assert "no stack frames" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_find_evidence_for_endpoint_returns_location(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_find_evidence_for_endpoint", {"method": "GET", "path": "/health"}
    )

    body = tool_result_body(result)["result"]
    assert body["file"] == "a.py"
    assert body["line"] == 1
    assert body["symbol"] == "foo"


@pytest.mark.asyncio
async def test_endpoint_evidence_carries_observed_traffic_only_after_traces_are_ingested(tmp_path):
    from aletheore.mcp_server import read_evidence
    from aletheore.trace_evidence.store import ingest

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)
    args = {"method": "GET", "path": "/health"}
    before = tool_result_body(await server.call_tool("aletheore_find_evidence_for_endpoint", args))["result"]
    assert "observed_traffic" not in before

    def attrs(**kv):
        return [{"key": k, "value": ({"intValue": str(v)} if isinstance(v, int) else {"stringValue": v})} for k, v in kv.items()]

    span = {"name": "GET /health", "kind": 2, "startTimeUnixNano": "1", "endTimeUnixNano": "2",
            "attributes": attrs(**{"http.request.method": "GET", "http.route": "/health", "url.path": "/health",
                                   "http.response.status_code": 200})}
    export = {"resourceSpans": [{"resource": {"attributes": attrs(**{"service.name": "svc"})},
                                 "scopeSpans": [{"scope": {"name": "lib"}, "spans": [span, span]}]}]}
    traces = tmp_path / "t.jsonl"
    traces.write_text(json.dumps(export) + "\n")
    ingest(repo, read_evidence(repo), [traces])

    after = tool_result_body(await server.call_tool("aletheore_find_evidence_for_endpoint", args))["result"]
    assert after["file"] == "a.py"
    traffic = after["observed_traffic"]
    assert (traffic["observed"], traffic["spans"], traffic["status_codes"]) == (True, 2, {"200": 2})


@pytest.mark.asyncio
async def test_aletheore_find_evidence_for_symbol_returns_location(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_find_evidence_for_symbol", {"symbol": "foo"})

    body = tool_result_body(result)["result"]
    assert body["file"] == "a.py"
    assert body["line"] == 1


@pytest.mark.asyncio
async def test_aletheore_find_evidence_for_dependency_returns_location(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_find_evidence_for_dependency", {"dependency": "b.py"})

    body = tool_result_body(result)["result"]
    assert body["file"] == "a.py"
    assert body["dependency"] == "b.py"


@pytest.mark.asyncio
async def test_aletheore_dead_code_tool_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_dead_code", {})

    assert tool_result_body(result)["result"]["unreachable_modules"][0]["path"] == "unused.py"


@pytest.mark.asyncio
async def test_aletheore_database_tool_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_database", {})

    assert tool_result_body(result)["result"]["migration_directories"][0]["path"] == "migrations"


@pytest.mark.asyncio
async def test_aletheore_infrastructure_tool_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_infrastructure", {})

    assert tool_result_body(result)["result"]["docker_compose_services"][0]["file"] == (
        "docker-compose.yml"
    )


@pytest.mark.asyncio
async def test_aletheore_environment_variables_tool_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_environment_variables", {})

    assert tool_result_body(result)["result"]["declared"][0]["name"] == "FOO"


@pytest.mark.asyncio
async def test_aletheore_environment_variables_supports_exact_name(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = tool_result_body(await server.call_tool("aletheore_environment_variables", {"target": "FOO"}))["result"]
    assert result["target"] == "FOO"
    assert result["declared"] == [{"name": "FOO", "source": ".env.example"}]
    result = tool_result_body(await server.call_tool("aletheore_environment_variables", {"target": "OTHER"}))["result"]
    assert result["declared"] == []


@pytest.mark.asyncio
async def test_aletheore_http_clients_supports_exact_path(tmp_path):
    from aletheore.http_client_calls import map_http_clients
    repo = make_repo_with_evidence(tmp_path)
    (repo/'client.js').write_text('fetch("/users"); fetch("/missing");')
    path = repo/'.aletheore'/'air.json'
    evidence = json.loads(path.read_text())
    routes = {'checked':True,'endpoints':[{'method':'GET','path':'/users','file':'api.py','line':1}]}
    evidence['repository']['api_endpoints'] = routes
    evidence['repository']['http_clients'] = map_http_clients(repo,routes)
    path.write_text(json.dumps(evidence))
    server = build_server(repo)
    result = tool_result_body(await server.call_tool('aletheore_http_clients', {'target':'/missing'}))['result']
    assert result['target'] == '/missing'
    assert result['unmatched_calls'][0]['path'] == '/missing'
    assert result['matches'] == []


@pytest.mark.asyncio
async def test_aletheore_hotspots_tool_returns_toon_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_hotspots", {})

    assert tool_result_body(result)["result"][0]["path"] == "a.py"


@pytest.mark.asyncio
async def test_aletheore_managed_audit_tool_calls_client(tmp_path, monkeypatch):
    repo = make_repo_with_evidence(tmp_path)
    # This tool uploads evidence off-machine, so it is withheld by default -
    # opt in explicitly to exercise it.
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))
    monkeypatch.setattr(
        "aletheore.mcp_server.run_managed_audit_request",
        lambda evidence, token: "# Report\n\nmanaged audit text",
    )

    result = await server.call_tool("aletheore_managed_audit", {"token": "real-token"})

    assert tool_result_body(result)["result"]["report"].startswith("# Report")


@pytest.mark.asyncio
async def test_aletheore_managed_audit_tool_falls_back_to_saved_credential(tmp_path, monkeypatch):
    # Before this fix, this tool only checked os.environ.get("ALETHEORE_API_TOKEN")
    # directly - a user who ran `aletheore login` (saved to the OS
    # keychain/credentials file, no env var set) got a false "no token
    # available" error through MCP even though the CLI's own `audit --managed`
    # worked fine for the exact same saved credential.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.setattr(
        "aletheore.mcp_server.get_api_key",
        lambda env_var, provider_name, **kwargs: "token-from-keychain",
    )
    captured = {}

    def fake_run_managed_audit_request(evidence, token):
        captured["token"] = token
        return "# Report"

    monkeypatch.setattr(
        "aletheore.mcp_server.run_managed_audit_request", fake_run_managed_audit_request
    )

    result = await server.call_tool("aletheore_managed_audit", {})

    assert captured["token"] == "token-from-keychain"
    assert tool_result_body(result)["result"]["report"].startswith("# Report")


@pytest.mark.asyncio
async def test_aletheore_ownership_tool_needs_no_target(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_ownership", {})

    assert tool_result_body(result) == {"result": [{"path": "a.py", "top_author": "alice"}]}


@pytest.mark.asyncio
async def test_aletheore_ownership_tool_accepts_an_optional_target(tmp_path):
    # Regression test: aletheore_ownership was wired as a zero-argument MCP
    # tool (requires_target=False), so it could never forward a target even
    # though find_ownership already branches on one for file-scoped ownership
    # via evidence["git"]["file_ownership"]. Confirms both ends of the fix -
    # a target is now accepted at all, and it actually reaches find_ownership.
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["git"]["file_ownership"] = {"a.py": [{"author": "alice", "commits": 3}]}
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    scoped = await server.call_tool("aletheore_ownership", {"target": "a.py"})
    aggregate = await server.call_tool("aletheore_ownership", {})

    assert tool_result_body(scoped) == {"result": [{"author": "alice", "commits": 3}]}
    assert tool_result_body(aggregate) == {"result": [{"path": "a.py", "top_author": "alice"}]}


@pytest.mark.asyncio
async def test_aletheore_imports_tool_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    # Real gap fixed alongside this test (GitHub issue #848): the generic
    # query-wrapper tools had no try/except at all around ModuleNotFoundInEvidenceError,
    # crashing instead of returning {"error": ...} the way the CLI's own
    # generic dispatcher (cli.py's _query) already does for the identical call.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_imports", {"target": "does/not/exist.py"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_changes_tool_reports_no_prior_snapshot(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_changes", {})

    assert tool_result_body(result)["result"]["message"].startswith("no prior snapshot")


@pytest.mark.asyncio
async def test_aletheore_changes_curated_default_caps_a_large_findings_list(tmp_path):
    # Real audit finding, worse than the full=True case: the curated diff
    # (the DEFAULT, not something an agent has to opt into) has no cap on
    # secrets/vulnerabilities/static_analysis/layer_violations/endpoints'
    # own new/resolved lists either - a scan that freshly enables a check
    # can report hundreds of "new" findings in one uncapped response.
    from aletheore.history import save_snapshot
    from tests.air_fixtures import minimal_air_evidence

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    old = minimal_air_evidence()
    # A real scan always carries a genuinely distinct scanned_at (the wall-clock time it finished); giving old
    # and new the same one (both "" from minimal_air_evidence()) made list_snapshots()'s ordering fall through
    # entirely to filesystem mtime as the tiebreaker - which a Windows CI runner does not reliably resolve at
    # the sub-write granularity two back-to-back save_snapshot() calls need, silently swapping old and new.
    old["scanned_at"] = "2026-07-20T00:00:00+00:00"
    save_snapshot(old, repo)

    new = minimal_air_evidence()
    new["scanned_at"] = "2026-07-21T00:00:00+00:00"
    new["security"]["secrets"]["findings"] = [
        {"path": f"config_{i}.py", "line": 1, "pattern": "aws_access_key_id", "match_preview": "AKIA...MNOP"}
        for i in range(5)
    ]
    save_snapshot(new, repo)

    result = await server.call_tool("aletheore_changes", {"max_items": 2})
    body = tool_result_body(result)["result"]

    assert len(body["secrets"]["new"]) == 2
    assert body["secrets"]["new_truncated"] is True
    assert "resolved_truncated" not in body["secrets"]


@pytest.mark.asyncio
async def test_aletheore_changes_full_caps_a_large_diff(tmp_path):
    # Real audit finding: compute_diff(full=True)'s raw path-level diff has
    # no size cap at all - every changed leaf path in the whole evidence
    # tree is reported, same unbounded-MCP-response shape as symbol_source/
    # neighborhood/list before their caps.
    from aletheore.history import save_snapshot
    from tests.air_fixtures import minimal_air_evidence

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    old = minimal_air_evidence()
    # A real scan always carries a genuinely distinct scanned_at (the wall-clock time it finished); giving old
    # and new the same one (both "" from minimal_air_evidence()) made list_snapshots()'s ordering fall through
    # entirely to filesystem mtime as the tiebreaker - which a Windows CI runner does not reliably resolve at
    # the sub-write granularity two back-to-back save_snapshot() calls need, silently swapping old and new.
    old["scanned_at"] = "2026-07-20T00:00:00+00:00"
    save_snapshot(old, repo)

    new = minimal_air_evidence()
    new["scanned_at"] = "2026-07-21T00:00:00+00:00"
    new["repository"]["modules"] = [
        {
            "path": f"mod_{i}.py",
            "imports": [],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        }
        for i in range(5)
    ]
    save_snapshot(new, repo)

    result = await server.call_tool("aletheore_changes", {"full": True, "max_items": 2})
    body = tool_result_body(result)["result"]

    assert len(body["added"]) == 2
    assert body["added_truncated"] is True


@pytest.mark.asyncio
async def test_aletheore_changes_full_max_items_zero_returns_everything(tmp_path):
    from aletheore.history import save_snapshot
    from tests.air_fixtures import minimal_air_evidence

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    old = minimal_air_evidence()
    # A real scan always carries a genuinely distinct scanned_at (the wall-clock time it finished); giving old
    # and new the same one (both "" from minimal_air_evidence()) made list_snapshots()'s ordering fall through
    # entirely to filesystem mtime as the tiebreaker - which a Windows CI runner does not reliably resolve at
    # the sub-write granularity two back-to-back save_snapshot() calls need, silently swapping old and new.
    old["scanned_at"] = "2026-07-20T00:00:00+00:00"
    save_snapshot(old, repo)

    new = minimal_air_evidence()
    new["scanned_at"] = "2026-07-21T00:00:00+00:00"
    new["repository"]["modules"] = [
        {
            "path": f"mod_{i}.py",
            "imports": [],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        }
        for i in range(5)
    ]
    save_snapshot(new, repo)

    result = await server.call_tool("aletheore_changes", {"full": True, "max_items": 0})
    body = tool_result_body(result)["result"]

    assert len(body["added"]) > 2
    assert body["added_truncated"] is False


@pytest.mark.asyncio
async def test_aletheore_changes_returns_clear_error_for_incompatible_snapshot(tmp_path):
    from aletheore.history import save_snapshot
    from tests.air_fixtures import minimal_air_evidence

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    evidence = minimal_air_evidence()
    save_snapshot(evidence, repo)  # first snapshot, compatible version

    bad = minimal_air_evidence()
    bad["aletheore_version"] = "0.0.1-does-not-exist"
    save_snapshot(bad, repo)  # second snapshot, incompatible

    result = await server.call_tool("aletheore_changes", {})

    body = tool_result_body(result)["result"]
    assert "error" in body
    assert "0.0.1-does-not-exist" in body["error"]


@pytest.mark.asyncio
async def test_aletheore_neighborhood_combines_imports_imported_by_and_cluster(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_neighborhood", {"target": "a.py"})

    assert tool_result_body(result)["result"] == {
        "target": "a.py",
        "imports": ["b.py"],
        "imports_truncated": False,
        "imports_total": 1,
        "imported_by": [],
        "imported_by_truncated": False,
        "imported_by_total": 0,
        "cluster": {"id": 0, "modules": ["a.py", "b.py"]},
    }


@pytest.mark.asyncio
async def test_aletheore_neighborhood_cluster_is_null_when_unclustered(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["architecture"]["clusters"] = []
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_neighborhood", {"target": "a.py"})

    assert tool_result_body(result)["result"]["cluster"] is None


@pytest.mark.asyncio
async def test_aletheore_neighborhood_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    # Real gap fixed alongside this test (GitHub issue #848): find_imports/
    # find_imported_by raise ModuleNotFoundInEvidenceError before the existing
    # try/except around find_cluster two lines down is ever reached, so an
    # unknown target crashed regardless of that later guard.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_neighborhood", {"target": "does/not/exist.py"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_neighborhood_ranks_a_large_dependent_list_by_centrality(tmp_path):
    # Real audit finding: imports/imported_by were returned raw and uncapped -
    # a 255-dependent hub on this project's own codebase rendered to 19.2k
    # characters. Centrality (each dependent's own import+imported_by degree)
    # surfaces the structurally important dependents first, instead of an
    # arbitrary prefix of evidence's own list order.
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["modules"] = [
        {
            "path": "hub.py",
            "imports": [],
            "imported_by": ["low_a.py", "high.py", "low_c.py"],
            "symbols": {"functions": [], "classes": []},
        },
        {
            "path": "low_a.py",
            "imports": ["hub.py"],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        },
        {
            "path": "high.py",
            "imports": ["hub.py", "x.py", "y.py"],
            "imported_by": ["z.py"],
            "symbols": {"functions": [], "classes": []},
        },
        {
            "path": "low_c.py",
            "imports": ["hub.py"],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        },
    ]
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_neighborhood", {"target": "hub.py", "max_items": 2})
    body = tool_result_body(result)["result"]

    assert body["imported_by"] == ["high.py", "low_a.py"]
    assert body["imported_by_truncated"] is True
    assert body["imports_truncated"] is False


@pytest.mark.asyncio
async def test_aletheore_neighborhood_max_items_zero_returns_everything(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["modules"] = [
        {
            "path": "hub.py",
            "imports": [],
            "imported_by": [f"dep_{i}.py" for i in range(25)],
            "symbols": {"functions": [], "classes": []},
        },
    ]
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_neighborhood", {"target": "hub.py", "max_items": 0})
    body = tool_result_body(result)["result"]

    assert len(body["imported_by"]) == 25
    assert body["imported_by_truncated"] is False


@pytest.mark.asyncio
async def test_aletheore_get_blast_radius_returns_direct_dependents(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_get_blast_radius", {"target": "b.py"})

    body = tool_result_body(result)["result"]
    assert body["target"] == "b.py"
    assert body["direct_dependents"] == ["a.py"]
    assert "confirmed_callers" not in body


@pytest.mark.asyncio
async def test_aletheore_get_blast_radius_with_symbol_confirms_real_callers(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    (repo / "a.py").write_text("from b import helper\nhelper()\n")
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_get_blast_radius", {"target": "b.py", "symbol": "helper"}
    )

    body = tool_result_body(result)["result"]
    assert body["symbol"] == "helper"
    assert body["confirmed_callers"] == ["a.py"]


@pytest.mark.asyncio
async def test_aletheore_get_blast_radius_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    # Real gap fixed alongside this test (GitHub issue #848).
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_get_blast_radius", {"target": "does/not/exist.py"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_symbols_tool_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbols", {"target": "does/not/exist.py"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_cluster_tool_reports_an_unknown_module_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_cluster", {"target": "does/not/exist.py"})

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_branch_tool_reports_an_unknown_branch_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_branch", {"target": "does-not-exist"})

    assert "does-not-exist" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_symbol_path_tool_reports_an_unknown_source_module_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_symbol_path",
        {"source": "does/not/exist.py", "source_symbol": "foo", "target": "a.py", "target_symbol": "bar"},
    )

    assert "does/not/exist.py" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_overview_reports_no_evidence_yet_as_an_error_not_a_crash(tmp_path):
    # The generic _guard_evidence_read_errors case: a fresh repo with no scan
    # yet used to crash read_evidence()'s FileNotFoundError straight through
    # every tool that didn't already catch it by hand.
    repo = tmp_path / "repo"
    repo.mkdir()
    server = build_server(repo)

    result = await server.call_tool("aletheore_overview", {})

    body = tool_result_body(result)["result"]
    assert "run 'aletheore scan" in body["error"]
    assert body["code"] == "no_scan"


def make_repo_with_files(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "search_repo"
    repo.mkdir()
    (repo / ".aletheore").mkdir()
    (repo / ".aletheore" / "air.json").write_text(json.dumps({"repository": {"modules": []}}))
    for rel_path, content in files.items():
        full_path = repo / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content)
    return repo


@pytest.mark.asyncio
async def test_aletheore_search_finds_a_literal_match(tmp_path):
    repo = make_repo_with_files(tmp_path, {"app/main.py": "def hello():\n    return 'world'\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "def hello"})

    matches = tool_result_body(result)["result"]["matches"]
    assert len(matches) == 1
    assert matches[0] == {"path": "app/main.py", "line": 1, "text": "def hello():"}


@pytest.mark.asyncio
async def test_aletheore_ast_pattern_finds_a_structural_match(tmp_path):
    repo = make_repo_with_files(
        tmp_path,
        {"app.py": "def plain():\n    pass\n\ndef guarded():\n    try:\n        pass\n    except ValueError:\n        pass\n"},
    )
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_ast_pattern",
        {
            "language": "python",
            "query": "(function_definition name: (identifier) @name body: (block (try_statement))) @whole",
        },
    )

    body = tool_result_body(result)["result"]
    assert body["truncated"] is False
    assert len(body["matches"]) == 1
    assert body["matches"][0]["captures"]["name"][0]["text"] == "guarded"


@pytest.mark.asyncio
async def test_aletheore_ast_pattern_reports_an_unknown_language_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_files(tmp_path, {"app.py": "pass\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_ast_pattern", {"language": "cobol", "query": "(anything)"})

    assert "unknown language" in tool_result_body(result)["result"]["error"].lower()


@pytest.mark.asyncio
async def test_aletheore_ast_pattern_reports_an_invalid_query_as_an_error_not_a_crash(tmp_path):
    repo = make_repo_with_files(tmp_path, {"app.py": "pass\n"})
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_ast_pattern", {"language": "python", "query": "(this_node_type_does_not_exist)"}
    )

    assert "invalid tree-sitter query" in tool_result_body(result)["result"]["error"].lower()


@pytest.mark.asyncio
async def test_aletheore_search_regex_mode(tmp_path):
    repo = make_repo_with_files(tmp_path, {"a.py": "x = 1\ny = 2\nz = 3\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": r"^[xy] = \d", "regex": True})

    matches = tool_result_body(result)["result"]["matches"]
    assert len(matches) == 2


@pytest.mark.asyncio
async def test_aletheore_search_respects_path_glob(tmp_path):
    repo = make_repo_with_files(
        tmp_path,
        {"src/a.py": "TARGET\n", "tests/b.py": "TARGET\n"},
    )
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_search", {"pattern": "TARGET", "path_glob": "src/*"}
    )

    matches = tool_result_body(result)["result"]["matches"]
    assert len(matches) == 1
    assert matches[0]["path"] == "src/a.py"


@pytest.mark.asyncio
async def test_aletheore_search_ignores_ignored_dirs(tmp_path):
    repo = make_repo_with_files(
        tmp_path,
        {"node_modules/lib.js": "TARGET\n", "app.js": "TARGET\n"},
    )
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "TARGET"})

    matches = tool_result_body(result)["result"]["matches"]
    assert len(matches) == 1
    assert matches[0]["path"] == "app.js"


@pytest.mark.asyncio
async def test_aletheore_search_rejects_invalid_regex_pattern(tmp_path):
    # Previously an invalid pattern raised an uncaught re.error - a crash,
    # not a normal tool result.
    repo = make_repo_with_files(tmp_path, {"a.py": "x = 1\n"})
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_search", {"pattern": "(unbalanced", "regex": True}
    )

    body = tool_result_body(result)["result"]
    assert "invalid regex" in body["error"]


@pytest.mark.asyncio
async def test_aletheore_search_times_out_on_catastrophic_backtracking(tmp_path):
    # (a+)+$ against a run of a's with no trailing match is the textbook
    # ReDoS case - measured ~23s for one 29-char line in the audit that
    # found this. The call must return within the search's time budget
    # (the worker process gets killed) rather than hang, and must say so
    # rather than silently reporting no match.
    evil_line = "a" * 30 + "!"
    repo = make_repo_with_files(tmp_path, {"evil.py": evil_line + "\n"})
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_search", {"pattern": r"(a+)+$", "regex": True}
    )

    body = tool_result_body(result)["result"]
    assert "time budget" in body["error"]


class _FakeSpawnProcess:
    """Stands in for a spawned child: after `startup_delay` seconds it
    "finishes importing" and runs the target on a thread, so a test can make
    startup arbitrarily slow without depending on real machine load."""

    def __init__(self, target, args, startup_delay, send_ready):
        self._target = target
        self._args = args
        self._startup_delay = startup_delay
        self._send_ready = send_ready
        self._thread = None
        self.terminated = False

    def start(self):
        import threading

        def run():
            time.sleep(self._startup_delay)
            if self._send_ready:
                self._target(*self._args)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive() and not self.terminated

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True

    def join(self, timeout=None):
        if not self.terminated and self._thread is not None:
            self._thread.join(timeout)


def _patch_spawn(monkeypatch, startup_delay, send_ready=True):
    import queue as queue_module

    from aletheore import mcp_server

    class FakeContext:
        def Queue(self):
            return queue_module.Queue()

        def Event(self):
            import threading

            return threading.Event()

        def Process(self, target, args):
            return _FakeSpawnProcess(target, args, startup_delay, send_ready)

    monkeypatch.setattr(mcp_server.multiprocessing, "get_context", lambda method: FakeContext())


def test_regex_search_worker_signals_ready_before_it_starts_searching(monkeypatch):
    # The ready signal must already be set when the (possibly GIL-hogging)
    # search begins. Sent through the result Queue instead, its background
    # feeder thread can be starved by a catastrophic regex and the parent
    # never sees it - the CI failure of the catastrophic-backtracking test
    # on a slow runner, reported as "failed to start" after the full wait.
    import queue as queue_module
    import threading

    from aletheore import mcp_server

    ready = threading.Event()
    results = queue_module.Queue()
    seen = {}

    def fake_search(*args):
        seen["ready_when_search_started"] = ready.is_set()
        return {"matches": []}

    monkeypatch.setattr(mcp_server, "_search_files", fake_search)

    mcp_server._run_search(Path("."), "x", True, None, results, ready)

    assert seen["ready_when_search_started"] is True
    assert results.get_nowait() == {"matches": []}


@pytest.mark.asyncio
async def test_aletheore_search_regex_startup_time_does_not_count_against_the_search_budget(
    tmp_path, monkeypatch
):
    # A spawned child re-imports the whole package before it can search. On a
    # loaded machine that alone can exceed the search budget, and a deadline
    # started at process.start() then reported a perfectly fast regex as
    # "likely catastrophic backtracking" (intermittent KeyError 'matches' on
    # macOS CI). Startup here takes 3x the search budget; the search itself
    # is instant, so it must still return its matches.
    from aletheore import mcp_server

    monkeypatch.setattr(mcp_server, "_SEARCH_TIMEOUT_SECONDS", 0.3)
    _patch_spawn(monkeypatch, startup_delay=0.9)
    repo = make_repo_with_files(tmp_path, {"a.py": "x = 1\ny = 2\nz = 3\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": r"^[xy] = \d", "regex": True})

    assert len(tool_result_body(result)["result"]["matches"]) == 2


@pytest.mark.asyncio
async def test_aletheore_search_regex_reports_a_worker_that_never_starts(tmp_path, monkeypatch):
    from aletheore import mcp_server

    monkeypatch.setattr(mcp_server, "_SEARCH_STARTUP_TIMEOUT_SECONDS", 0.5)
    _patch_spawn(monkeypatch, startup_delay=30.0, send_ready=False)
    repo = make_repo_with_files(tmp_path, {"a.py": "x = 1\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": r"x", "regex": True})

    body = tool_result_body(result)["result"]
    assert "failed to start" in body["error"]


@pytest.mark.asyncio
async def test_aletheore_search_caps_at_200_and_flags_truncated(tmp_path):
    content = "\n".join(f"MATCH_ME line {i}" for i in range(250))
    repo = make_repo_with_files(tmp_path, {"big.py": content})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "MATCH_ME"})

    result_body = tool_result_body(result)["result"]
    assert len(result_body["matches"]) == 200
    assert result_body["truncated"] is True


@pytest.mark.asyncio
async def test_aletheore_search_truncates_a_single_very_long_matched_line(tmp_path):
    # A minified bundle or a huge generated JSON line can match once and
    # still blow well past a reasonable result size on its own - the
    # 200-match count cap does nothing to stop this since it's one match,
    # not many.
    long_line = "MATCH_ME " + ("x" * 3000)
    repo = make_repo_with_files(tmp_path, {"bundle.min.js": long_line})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "MATCH_ME"})

    matches = tool_result_body(result)["result"]["matches"]
    assert len(matches) == 1
    assert len(matches[0]["text"]) < len(long_line)
    assert matches[0]["text"].startswith("MATCH_ME")
    assert matches[0]["text"].endswith("(line truncated)")


@pytest.mark.asyncio
async def test_aletheore_search_reports_real_newline_line_numbers_not_splitlines(tmp_path):
    # Real bug found in a backward audit, same class already fixed in
    # jobs.py/flash_review.py/semantic_checks.py: str.splitlines() also
    # breaks on \v, \f, \x1c-\x1e, NEL, LS, and PS, none of which a human,
    # an editor, or grep treat as a line boundary (they only ever split on
    # "\n"). A file containing one of those characters before a match used
    # to shift every reported line_no after it - a wrong file:line citation
    # from a tool whose own guarantee is "every result cites a real
    # file:line, nothing is invented."
    content = "one\x0ctwo\nMATCH_ME three\n"
    repo = make_repo_with_files(tmp_path, {"weird.py": content})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "MATCH_ME"})

    matches = tool_result_body(result)["result"]["matches"]
    assert matches == [{"path": "weird.py", "line": 2, "text": "MATCH_ME three"}]


@pytest.mark.asyncio
async def test_aletheore_search_stops_early_on_total_char_budget_even_under_the_match_cap(tmp_path):
    # Confirmed live: an unscoped search on a common word returned a result
    # an MCP client rejected for exceeding its own size limit, well under
    # the 200-match count cap (200 matches x long lines = ~600,000 chars in
    # this exact repro). The count cap alone can't catch this - only an
    # aggregate character budget does.
    long_line = "MATCH_ME " + ("x" * 3000)
    content = "\n".join(long_line for _ in range(200))
    repo = make_repo_with_files(tmp_path, {"big.js": content})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "MATCH_ME"})

    result_body = tool_result_body(result)["result"]
    total_chars = sum(len(m["text"]) for m in result_body["matches"])
    assert len(result_body["matches"]) < 200
    assert total_chars < 110_000
    assert result_body["truncated"] is True


@pytest.mark.asyncio
async def test_aletheore_search_respects_repo_config_ignored_paths(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    (repo / "vendor").mkdir()
    (repo / "vendor" / "bundle.js").write_text("needle in a vendored file")
    (repo / "real.py").write_text("needle in a real file")
    (repo / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/**"]}))
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "needle"})

    matches = tool_result_body(result)["result"]["matches"]
    matched_paths = {m["path"] for m in matches}
    assert "real.py" in matched_paths
    assert "vendor/bundle.js" not in matched_paths


def make_git_repo_with_source(tmp_path: Path) -> Path:
    repo = tmp_path / "git_repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "a@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Alice"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


@pytest.mark.asyncio
async def test_aletheore_scan_returns_compact_summary(tmp_path):
    repo = make_git_repo_with_source(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_scan", {})

    summary = tool_result_body(result)["result"]
    assert summary["module_count"] == 1
    assert "scanned_at" in summary
    assert summary["secrets"] == {
        "total_findings": 0,
        "real_findings": 0,
        "history_findings": 0,
    }
    assert summary["vulnerabilities"]["checked"] is True
    assert summary["layer_violations"]["convention_detected"] is False
    assert "cluster_count" in summary


@pytest.mark.asyncio
async def test_aletheore_scan_writes_a_history_snapshot(tmp_path):
    repo = make_git_repo_with_source(tmp_path)
    server = build_server(repo)

    await server.call_tool("aletheore_scan", {})

    history_files = list((repo / ".aletheore" / "history").glob("*.json"))
    assert len(history_files) == 1


@pytest.mark.asyncio
async def test_aletheore_scan_real_findings_excludes_placeholders(tmp_path):
    repo = make_git_repo_with_source(tmp_path)
    (repo / "tests").mkdir()
    # AWS's own docs use this exact value as their example key - a value
    # that actually looks like a placeholder, not just a path that does
    # (a random-looking key under tests/ is a real finding, see
    # test_find_secrets_does_not_downgrade_a_real_looking_secret_under_a_test_path).
    (repo / "tests" / "fixture.py").write_text('AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n')
    server = build_server(repo)

    result = await server.call_tool("aletheore_scan", {})

    summary = tool_result_body(result)["result"]
    assert summary["secrets"]["total_findings"] == 1
    assert summary["secrets"]["real_findings"] == 0


@pytest.mark.asyncio
async def test_aletheore_healthcheck_tool_returns_results(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["api_endpoints"] = {
        "checked": True,
        "endpoints": [
            {
                "method": "GET",
                "path": "/health",
                "framework": "flask",
                "file": "app.py",
                "line": 1,
                "handler": "health",
                "unresolved": False,
            }
        ],
    }
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    response = MagicMock()
    response.status = 200
    response.__enter__.return_value = response
    response.__exit__.return_value = False

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = await server.call_tool(
            "aletheore_healthcheck", {"base_url": "http://localhost:5000"}
        )

    body = tool_result_body(result)["result"]
    assert body["results"][0]["status_code"] == 200


@pytest.mark.asyncio
async def test_aletheore_dast_tool_scans_mapped_routes_and_saves_report(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["api_endpoints"] = {
        "checked": True,
        "endpoints": [{"method": "GET", "path": "/health", "file": "app.py", "line": 3}],
    }
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)
    scan = {"base_url": "http://localhost:5000", "results": [], "findings": []}
    output = repo / ".aletheore" / "dast" / "report.json"

    with (
        patch("aletheore.mcp_server.run_dast", return_value=scan) as run_scan,
        patch("aletheore.mcp_server.save_dast", return_value=output) as save_scan,
    ):
        result = await server.call_tool(
            "aletheore_dast",
            {
                "base_url": "http://localhost:5000",
                "crawl": True,
                "render_javascript": True,
                "max_pages": 12,
                "max_depth": 3,
                "headers": {"Authorization": "Bearer secret"},
            },
        )

    body = tool_result_body(result)["result"]
    assert body == {"saved_to": str(output), "scan": scan}
    run_scan.assert_called_once_with(
        evidence["repository"]["api_endpoints"]["endpoints"],
        "http://localhost:5000",
        crawl=True,
        render_javascript=True,
        max_pages=12,
        max_depth=3,
        headers={"Authorization": "Bearer secret"},
    )
    save_scan.assert_called_once_with(scan, repo)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "base_url",
    ["http://169.254.169.254/latest/meta-data/", "http://10.0.0.5:8080", "https://internal.example.com", "http://[fd00:ec2::254]/"],
)
async def test_aletheore_dast_tool_refuses_non_loopback_targets_by_default(tmp_path, monkeypatch, base_url):
    # Text in a scanned repository can steer an agent; the tool must not reach internal hosts on its say-so.
    monkeypatch.delenv("ALETHEORE_DAST_ALLOWED_HOSTS", raising=False)
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)
    with patch("aletheore.mcp_server.run_dast") as run_scan:
        result = await server.call_tool("aletheore_dast", {"base_url": base_url})
    run_scan.assert_not_called()
    assert "ALETHEORE_DAST_ALLOWED_HOSTS" in json.dumps(tool_result_body(result))


@pytest.mark.asyncio
async def test_aletheore_dast_tool_accepts_an_operator_allowed_host(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_DAST_ALLOWED_HOSTS", "staging.example.com, 10.0.0.5")
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)
    scan = {"base_url": "https://staging.example.com", "results": [], "findings": []}
    with (
        patch("aletheore.mcp_server.run_dast", return_value=scan) as run_scan,
        patch("aletheore.mcp_server.save_dast", return_value=repo / ".aletheore" / "dast" / "r.json"),
    ):
        await server.call_tool("aletheore_dast", {"base_url": "https://staging.example.com"})
        await server.call_tool("aletheore_dast", {"base_url": "http://10.0.0.5:8080"})
    assert run_scan.call_count == 2


@pytest.mark.asyncio
async def test_aletheore_dast_tool_requires_network_and_write_effects(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    for effects in (frozenset({"write"}), frozenset({"network"})):
        server = build_server(repo, allow=effects)
        names = {tool.name for tool in await server.list_tools()}
        assert "aletheore_dast" not in names


@pytest.mark.asyncio
async def test_aletheore_healthcheck_tool_rejects_file_scheme_base_url(tmp_path):
    # An LLM agent driven by untrusted content in a scanned repo (e.g. a
    # malicious README) could try to point this tool at file:// to read
    # local files instead of probing a real HTTP endpoint - this must
    # surface as a normal tool error, not silently open the local file.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool(
        "aletheore_healthcheck", {"base_url": "file:///etc/passwd"}
    )

    body = tool_result_body(result)["result"]
    assert "http or https" in body["error"]


@pytest.mark.asyncio
async def test_aletheore_list_modules(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_list", {"kind": "modules"})

    assert tool_result_body(result) == {
        "result": {"items": ["a.py", "b.py"], "total": 2, "truncated": False}
    }


@pytest.mark.asyncio
async def test_aletheore_list_unknown_kind_returns_an_error(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_list", {"kind": "nonsense"})

    assert "error" in tool_result_body(result)["result"]


@pytest.mark.asyncio
async def test_aletheore_list_modules_filters_by_substring(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_list", {"kind": "modules", "filter": "A."})

    assert tool_result_body(result) == {
        "result": {"items": ["a.py"], "total": 1, "truncated": False}
    }


@pytest.mark.asyncio
async def test_aletheore_list_modules_truncates_past_max_items(tmp_path):
    # Real audit finding: list_modules returns every module path with no cap
    # at all - 570 modules on this project's own codebase render to 27.4k
    # characters, the single largest unbounded-MCP-response case found.
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["modules"] = [
        {
            "path": f"mod_{i}.py",
            "imports": [],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        }
        for i in range(5)
    ]
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_list", {"kind": "modules", "max_items": 2})

    assert tool_result_body(result)["result"] == {
        "items": ["mod_0.py", "mod_1.py"],
        "total": 5,
        "truncated": True,
    }


@pytest.mark.asyncio
async def test_aletheore_list_modules_max_items_zero_returns_everything(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    evidence_path = repo / ".aletheore" / "air.json"
    evidence = json.loads(evidence_path.read_text())
    evidence["repository"]["modules"] = [
        {
            "path": f"mod_{i}.py",
            "imports": [],
            "imported_by": [],
            "symbols": {"functions": [], "classes": []},
        }
        for i in range(5)
    ]
    evidence_path.write_text(json.dumps(evidence))
    server = build_server(repo)

    result = await server.call_tool("aletheore_list", {"kind": "modules", "max_items": 0})

    assert tool_result_body(result)["result"] == {
        "items": ["mod_0.py", "mod_1.py", "mod_2.py", "mod_3.py", "mod_4.py"],
        "total": 5,
        "truncated": False,
    }


# --- background watching (aletheore mcp keeps evidence current) ------------


@pytest.fixture
def mcp_watchers():
    """The module-level registry of watchers this process started; always
    stopped afterwards so a failed assertion cannot leak a thread or the
    per-repo lock into the next test."""
    from aletheore import mcp_server

    mcp_server.stop_watchers()
    yield mcp_server._watchers
    mcp_server.stop_watchers()


def _wait_for(predicate, timeout: float = 15.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_build_server_does_not_watch_unless_asked(tmp_path, mcp_watchers):
    repo = make_repo_with_evidence(tmp_path)

    build_server(repo)

    assert mcp_watchers == {}


def test_watching_passes_the_operators_actual_external_grant_through(tmp_path, mcp_watchers):
    # Real gap found by an independent Strix pentest pass (2026-10-15):
    # ensure_watcher used to start the watcher with no allow_hosted
    # argument at all (defaulting all the way down to build_index's own
    # allow_hosted=True), so an operator who denied `external` still had
    # every watcher-triggered reindex hosted-embed changed source chunks
    # whenever a managed-audit token was saved. build_server now threads
    # the operator's actual EFFECT_EXTERNAL grant through
    # start_background_watch on both paths that can start the watcher:
    # the initial build_server(watch=True) call and the after-scan
    # callback.
    # Two separate repos: a declined start (mocked to return None, as below)
    # marks that repo_path as permanently declined for the rest of the
    # process, which would otherwise make a second build_server call for
    # the same path short-circuit before ever reaching start_background_watch
    # again.
    repo_without_external = make_repo_with_evidence(tmp_path / "a")
    repo_with_external = make_repo_with_evidence(tmp_path / "b")

    with patch("aletheore.mcp_server.start_background_watch", return_value=None) as mock_start:
        build_server(repo_without_external, allow=frozenset({"write", "network"}), watch=True)

    assert mock_start.call_args.kwargs["allow_hosted"] is False

    with patch("aletheore.mcp_server.start_background_watch", return_value=None) as mock_start:
        build_server(
            repo_with_external, allow=frozenset({"write", "network", "external"}), watch=True
        )

    assert mock_start.call_args.kwargs["allow_hosted"] is True


def test_watching_needs_the_write_effect_and_says_why_it_is_off(tmp_path, mcp_watchers, capsys):
    repo = make_repo_with_evidence(tmp_path)

    build_server(repo, allow=frozenset({"network"}), watch=True)

    captured = capsys.readouterr()
    assert mcp_watchers == {}
    assert "file watching off" in captured.err
    assert "ALETHEORE_MCP_ALLOW" in captured.err
    # stdout is the MCP transport; nothing but protocol may ever go there.
    assert captured.out == ""


def test_watching_starts_with_the_server_announces_on_stderr_and_never_touches_stdout(
    tmp_path, mcp_watchers, capsys
):
    repo = make_repo_with_evidence(tmp_path)

    build_server(repo, watch=True)

    assert repo in mcp_watchers and mcp_watchers[repo].running
    seen = ""

    def announced() -> bool:
        nonlocal seen
        seen += capsys.readouterr().err
        return "watching" in seen and "--no-watch" in seen

    assert _wait_for(announced), f"no announcement on stderr: {seen!r}"
    assert capsys.readouterr().out == ""


@pytest.mark.asyncio
async def test_the_first_scan_gives_the_watcher_the_evidence_it_needs(tmp_path, mcp_watchers, capsys):
    repo = make_git_repo_with_source(tmp_path)

    server = build_server(repo, watch=True)

    # No evidence yet: nothing to keep current, and it says so rather than
    # leaving the user to wonder whether "on by default" is true.
    assert mcp_watchers == {}
    assert "no evidence yet" in capsys.readouterr().err

    await server.call_tool(
        "aletheore_scan",
        {
            "check_vulnerabilities": False,
            "scan_git_history": False,
            "check_licenses": False,
            "map_endpoints": False,
        },
    )

    assert repo in mcp_watchers and mcp_watchers[repo].running


def test_the_server_instructions_tell_the_agent_about_freshness_and_the_off_switch(tmp_path):
    instructions = build_server(tmp_path, allow=frozenset({"write", "network"})).instructions
    assert "--no-watch" in instructions
    assert "ALETHEORE_MCP_WATCH=0" in instructions
    assert "aletheore_scan" in instructions.split("Freshness:")[1].split("\n\n")[0]


def test_the_watch_report_survives_a_console_that_cannot_encode_the_path(monkeypatch):
    """A Windows console on a legacy code page cannot encode every character a
    repository path may contain. That must cost a diagnostic line at worst, never
    the server."""
    import io

    from aletheore.mcp_server import _watch_report

    raw = io.BytesIO()
    legacy_console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", write_through=True)
    monkeypatch.setattr("sys.stderr", legacy_console)

    _watch_report("watching /home/日本語/repo (3 source files)")

    written = raw.getvalue().decode("cp1252")
    assert "watching" in written and "repo" in written


def test_the_watch_report_survives_a_closed_stderr(monkeypatch):
    import io

    from aletheore.mcp_server import _watch_report

    closed = io.StringIO()
    closed.close()
    monkeypatch.setattr("sys.stderr", closed)

    _watch_report("watching anything")  # ValueError would escape a bare print


@pytest.mark.asyncio
async def test_aletheore_index_reads_the_evidence_only_after_it_holds_the_write_lock(tmp_path):
    """The background watcher can rewrite the evidence while an index build is
    waiting for the lock; an index built from the earlier snapshot would never be
    refreshed, since the watcher only refreshes an index that already exists."""
    import threading

    from aletheore.watch import EVIDENCE_WRITE_LOCK

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)
    held_when_read: list[bool] = []

    def lock_is_held_by_this_thread() -> bool:
        # An RLock has no public "do I own it": probe from a second thread,
        # where a non-blocking acquire only fails if this thread holds it.
        outcome: list[bool] = []

        def probe() -> None:
            got = EVIDENCE_WRITE_LOCK.acquire(blocking=False)
            if got:
                EVIDENCE_WRITE_LOCK.release()
            outcome.append(not got)

        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        return outcome[0]

    def spy_read_evidence(_repo):
        held_when_read.append(lock_is_held_by_this_thread())
        return minimal_air_evidence()

    with patch("aletheore.mcp_server.read_evidence", side_effect=spy_read_evidence), patch(
        "aletheore.search_index.build_index", return_value=0
    ):
        await server.call_tool("aletheore_index", {})

    assert held_when_read == [True], "evidence was read without holding the write lock"


@pytest.mark.asyncio
async def test_aletheore_changes_names_the_actually_corrupt_snapshot(tmp_path):
    from aletheore.history import list_snapshots, save_snapshot
    from tests.air_fixtures import minimal_air_evidence

    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)
    save_snapshot(minimal_air_evidence(), repo)
    save_snapshot(minimal_air_evidence(), repo)
    snapshots = list_snapshots(repo)
    snapshots[-1].write_text("{not json")

    result = await server.call_tool("aletheore_changes", {})

    message = tool_result_body(result)["result"]["message"]
    assert str(snapshots[-1]) in message
    assert message.startswith("most recent snapshot")


@pytest.mark.asyncio
async def test_aletheore_search_rejects_empty_path_glob_with_structured_error(tmp_path):
    repo = make_repo_with_files(tmp_path, {"a.py": "TARGET\n"})
    server = build_server(repo)

    result = await server.call_tool("aletheore_search", {"pattern": "TARGET", "path_glob": ""})

    assert "path_glob" in tool_result_body(result)["result"]["error"]


@pytest.mark.asyncio
async def test_aletheore_symbol_source_returns_the_code_unescaped(tmp_path):
    # The agent pays for every character it reads. Source inside a quoted TOON string needs every quote and newline
    # escaped, which costs more tokens than the code itself; the tool returns a one-line header and the raw code.
    repo = make_repo_with_evidence(tmp_path)
    (repo / "a.py").write_text('def foo(): return "x\\y"\n')
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "foo"})

    assert result.content[0].text == 'a.py::foo L1-1\ndef foo(): return "x\\y"'


@pytest.mark.asyncio
async def test_tool_results_are_not_sent_twice(tmp_path):
    # Without this, the same text goes back as content and again as a JSON-wrapped structured copy, and the model
    # is shown the wrapped copy with every quote and newline escaped a second time.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_overview", {})

    assert result.structured_content is None and len(result.content) == 1


@pytest.mark.asyncio
async def test_aletheore_locate_returns_the_function_that_holds_the_query_words(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    (repo / "a.py").write_text("def foo(): return 1\n")
    os.utime(repo / "a.py", (1577836800, 1577836800))  # 2020, before the evidence's scanned_at
    server = build_server(repo)

    result = await server.call_tool("aletheore_locate", {"query": "foo"})

    assert result.content[0].text == "a.py::foo L1-1\ndef foo(): return 1"


@pytest.mark.asyncio
async def test_aletheore_locate_says_so_when_nothing_matches_and_points_at_search(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo)

    result = await server.call_tool("aletheore_locate", {"query": "no_such_identifier_anywhere"})

    text = result.content[0].text
    assert "no match" in text and "aletheore_search" in text


@pytest.mark.asyncio
async def test_nav_profile_exposes_only_the_three_navigation_tools(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, profile="nav")

    tools = await server.list_tools()

    assert {t.name for t in tools} == {"aletheore_locate", "aletheore_symbol_source", "aletheore_search"}


@pytest.mark.asyncio
async def test_nav_profile_instructions_are_short(tmp_path):
    # The instructions text is sent to the model on every session; the nav profile exists to keep that cost tiny.
    repo = make_repo_with_evidence(tmp_path)
    assert len(build_server(repo, profile="nav").instructions) < 600


@pytest.mark.asyncio
async def test_router_profile_exposes_one_tool_with_short_instructions(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, profile="router")

    assert {t.name for t in await server.list_tools()} == {"aletheore_ask"}
    assert len(server.instructions) < 700


@pytest.mark.asyncio
async def test_aletheore_ask_routes_names_the_query_and_admits_no_match(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, profile="router")

    hit = tool_result_body(await server.call_tool("aletheore_ask", {"question": "what breaks if I change b.py"}))
    assert hit["result"]["routed_to"] == "aletheore_get_blast_radius"
    assert hit["result"]["confidence"] == "high"
    assert hit["result"]["target"] == "b.py"

    vague = tool_result_body(await server.call_tool("aletheore_ask", {"question": "is it safe to rename this"}))
    assert vague["result"]["confidence"] == "low"

    miss = tool_result_body(await server.call_tool("aletheore_ask", {"question": "tell me a joke"}))
    assert miss["result"]["confidence"] == "none"
    assert miss["result"]["try"]


def test_an_unknown_profile_is_rejected(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    with pytest.raises(ValueError):
        build_server(repo, profile="turbo")


@pytest.mark.asyncio
async def test_aletheore_locate_warns_when_a_file_changed_after_the_scan(tmp_path):
    # Line ranges come from the scan. After the agent edits a file they can be off, and a wrong range is worse
    # than none, so the result says so.
    import os

    repo = make_repo_with_evidence(tmp_path)
    (repo / "a.py").write_text("def foo(): return 2\n")
    os.utime(repo / "a.py", (4102444800, 4102444800))  # year 2100, far after scanned_at
    server = build_server(repo)

    result = await server.call_tool("aletheore_locate", {"query": "foo"})

    text = result.content[0].text
    assert text.startswith("note: a.py changed since the last scan") and "a.py::foo L1-1" in text


def _set_a_py(repo, source: str, functions: list[dict], classes: list[dict]) -> None:
    (repo / "a.py").write_text(source)
    path = repo / ".aletheore" / "air.json"
    evidence = json.loads(path.read_text())
    evidence["repository"]["modules"][0]["symbols"] = {"functions": functions, "classes": classes}
    path.write_text(json.dumps(evidence))


@pytest.mark.asyncio
async def test_symbol_source_cuts_a_long_function_and_says_how_to_get_the_rest(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    source = "def foo():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    _set_a_py(repo, source, [{"name": "foo", "start_line": 1, "end_line": 201}], [])
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "foo", "max_lines": 30})

    lines = result.content[0].text.split("\n")
    assert lines[0] == "a.py::foo L1-201" and lines[1] == "def foo():"
    assert "x28 = 28" in lines[30] and "x29" not in result.content[0].text
    assert "171 more lines" in lines[-1] and "max_lines=0" in lines[-1]


@pytest.mark.asyncio
async def test_symbol_source_shows_a_long_class_as_its_head_plus_a_method_list(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    body = "class Big:\n    \"\"\"doc\"\"\"\n" + "".join(
        f"    def m{i}(self):\n" + "".join(f"        y{j} = {j}\n" for j in range(10)) for i in range(20)
    )
    methods = [{"name": f"m{i}", "start_line": 3 + i * 11, "end_line": 3 + i * 11 + 10} for i in range(20)]
    _set_a_py(repo, body, methods, [{"name": "Big", "start_line": 1, "end_line": 2 + 20 * 11}])
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "Big", "max_lines": 20})

    text = result.content[0].text
    assert text.startswith("a.py::Big L1-222\nclass Big:")
    assert "m0 L3-13" in text and "m19 L212-222" in text  # the method list names every method with its range
    assert "y9 = 9" not in text  # method bodies are not dumped
    assert "more lines; ask for one method by name" in text


@pytest.mark.asyncio
async def test_symbol_source_negative_max_lines_falls_back_to_the_default_cap(tmp_path):
    # Real audit finding (Flash Review): `max_lines <= 0` treated any
    # negative value the same as the documented "0 means everything"
    # sentinel - a caller computing a limit arithmetically (e.g. a
    # subtraction landing below zero) silently got the uncapped response
    # this cap exists to prevent. Only max_lines=0 means everything now.
    repo = make_repo_with_evidence(tmp_path)
    source = "def foo():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    _set_a_py(repo, source, [{"name": "foo", "start_line": 1, "end_line": 201}], [])
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "foo", "max_lines": -1})

    text = result.content[0].text
    assert "x199 = 199" not in text
    assert "more lines" in text


@pytest.mark.asyncio
async def test_symbol_source_methods_listing_excludes_a_nested_closure(tmp_path):
    # Real audit finding (Flash Review): a closure defined inside a method
    # (its own entry in symbols.functions, nested entirely within the
    # method's own line range) was listed in the class summary as if it
    # were itself a method of the class.
    repo = make_repo_with_evidence(tmp_path)
    body = "class Big:\n    \"\"\"doc\"\"\"\n" + "".join(
        f"    def m{i}(self):\n" + "".join(f"        y{j} = {j}\n" for j in range(10)) for i in range(20)
    )
    methods = [{"name": f"m{i}", "start_line": 3 + i * 11, "end_line": 3 + i * 11 + 10} for i in range(20)]
    # A closure nested inside m0's body (m0 spans lines 3-13): its own
    # range (5-6) falls entirely inside m0's, same shape a real `def
    # helper(): ...` inside a method produces.
    methods.append({"name": "inner_helper", "start_line": 5, "end_line": 6})
    _set_a_py(repo, body, methods, [{"name": "Big", "start_line": 1, "end_line": 2 + 20 * 11}])
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "Big", "max_lines": 20})

    text = result.content[0].text
    assert "m0 L3-13" in text
    assert "inner_helper" not in text


@pytest.mark.asyncio
async def test_symbol_source_max_lines_zero_returns_everything(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    source = "def foo():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    _set_a_py(repo, source, [{"name": "foo", "start_line": 1, "end_line": 201}], [])
    server = build_server(repo)

    result = await server.call_tool("aletheore_symbol_source", {"module": "a.py", "symbol": "foo", "max_lines": 0})

    assert "x199 = 199" in result.content[0].text and "more lines" not in result.content[0].text


# --- skill hub (aletheore_list_skills / _get_skill / _add_custom_skill) ----


@pytest.mark.asyncio
async def test_aletheore_list_skills_tool_returns_catalog(tmp_path):
    server = build_server(tmp_path)

    # No argument returns the shape of the library, not a thousand entries.
    overview = tool_result_body(await server.call_tool("aletheore_list_skills", {}))["result"]
    shelves = {shelf["shelf"]: shelf for shelf in overview}
    assert {"build", "quality", "ship-operate", "ai-agents", "product-design", "content-media"} <= set(shelves)
    quality_categories = {entry["category"]: entry["skills"] for entry in shelves["quality"]["categories"]}
    assert quality_categories["code-review"] >= 1
    assert "skill_id" not in shelves["quality"]

    # A category returns its skills, compactly.
    result = await server.call_tool("aletheore_list_skills", {"category": "code-review"})
    entries = tool_result_body(result)["result"]
    assert "code-review/security-focused" in [entry["skill_id"] for entry in entries]
    assert all({"skill_id", "title", "description"} <= set(entry) for entry in entries)


@pytest.mark.asyncio
async def test_aletheore_get_skill_tool_returns_content(tmp_path):
    server = build_server(tmp_path)

    result = await server.call_tool(
        "aletheore_get_skill", {"skill_id": "code-review/security-focused"}
    )

    body = tool_result_body(result)["result"]
    assert "security" in body["content"].lower()


@pytest.mark.asyncio
async def test_aletheore_get_skill_tool_unknown_id_is_clear_error(tmp_path):
    server = build_server(tmp_path)

    result = await server.call_tool("aletheore_get_skill", {"skill_id": "custom/nope"})

    assert "not found" in result.content[0].text.lower()


@pytest.mark.asyncio
async def test_aletheore_add_custom_skill_tool_then_list_shows_it(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path / "custom_skills")
    server = build_server(tmp_path)

    await server.call_tool(
        "aletheore_add_custom_skill", {"name": "my-review", "content": "steps"}
    )
    result = await server.call_tool("aletheore_list_skills", {"category": "custom"})

    skill_ids = [meta["skill_id"] for meta in tool_result_body(result)["result"]]
    assert "custom/my-review" in skill_ids

    overview = tool_result_body(await server.call_tool("aletheore_list_skills", {}))["result"]
    assert "Your skills" in [shelf["title"] for shelf in overview]


@pytest.mark.asyncio
async def test_aletheore_add_custom_skill_tool_unsafe_name_is_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path / "custom_skills")
    server = build_server(tmp_path)

    result = await server.call_tool(
        "aletheore_add_custom_skill", {"name": "../escape", "content": "steps"}
    )

    assert "invalid" in result.content[0].text.lower()


@pytest.mark.asyncio
async def test_aletheore_remove_custom_skill_tool(tmp_path, monkeypatch):
    from aletheore import skill_hub_sync

    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path / "custom_skills")
    monkeypatch.setattr(skill_hub_sync, "delete_custom_skill_best_effort", lambda name, **kw: None)
    server = build_server(tmp_path)

    await server.call_tool("aletheore_add_custom_skill", {"name": "my-review", "content": "x"})
    result = await server.call_tool("aletheore_remove_custom_skill", {"name": "my-review"})

    assert "removed" in result.content[0].text.lower() or "deleted" in result.content[0].text.lower()
    assert skill_hub.read_custom_skill_file("my-review") is None


@pytest.mark.asyncio
async def test_aletheore_remove_custom_skill_tool_unsafe_name_is_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path / "custom_skills")
    server = build_server(tmp_path)

    result = await server.call_tool(
        "aletheore_remove_custom_skill", {"name": "../escape"}
    )

    assert "invalid" in result.content[0].text.lower()


@pytest.mark.asyncio
async def test_aletheore_remove_custom_skill_tool_already_gone_is_clean_not_error(tmp_path, monkeypatch):
    from aletheore import skill_hub_sync

    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path / "custom_skills")
    monkeypatch.setattr(skill_hub_sync, "delete_custom_skill_best_effort", lambda name, **kw: None)
    server = build_server(tmp_path)

    result = await server.call_tool("aletheore_remove_custom_skill", {"name": "never-existed"})

    assert "not present" in result.content[0].text.lower() or "nothing to remove" in result.content[0].text.lower()


# --- Hallbook: search, companion files, and how agents are told about it ----


@pytest.mark.asyncio
async def test_aletheore_search_skills_tool_finds_a_skill_by_task(tmp_path):
    server = build_server(tmp_path)

    result = await server.call_tool("aletheore_search_skills", {"query": "flaky test debugging"})

    entries = tool_result_body(result)["result"]
    assert "debugging/systematic-debugging" in [entry["skill_id"] for entry in entries]
    assert all({"skill_id", "title", "description"} <= set(entry) for entry in entries)
    # Compact by construction: a page of results must not cost a page of skill text.
    assert all(len(entry["description"]) <= 160 for entry in entries)
    # License stays in get_skill; repeating it on every search row is wasted context.
    assert all("license" not in entry for entry in entries)


@pytest.mark.asyncio
async def test_aletheore_find_skill_tool_returns_a_skill_or_says_to_move_on(tmp_path):
    server = build_server(tmp_path)

    found = await server.call_tool(
        "aletheore_find_skill",
        {"task": "Break down this big feature into smaller pieces my agent team can work on in parallel, with dependencies between them"},
    )
    body = tool_result_body(found)["result"]
    assert body["confidence"] == "high"
    assert body["top"]["skill_id"] == "agent-workflows/task-coordination-strategies"
    assert body["skill"]["skill_id"] == body["top"]["skill_id"]
    assert len(body["alternatives"]) <= 3

    none = await server.call_tool("aletheore_find_skill", {"task": "zzzzq xylophonic flibbertigibbet"})
    assert tool_result_body(none)["result"]["confidence"] == "none"


@pytest.mark.asyncio
async def test_aletheore_search_skills_tool_clamps_limit_and_handles_no_match(tmp_path):
    server = build_server(tmp_path)

    many = await server.call_tool("aletheore_search_skills", {"query": "test", "limit": 1000})
    assert len(tool_result_body(many)["result"]) <= 25
    one = await server.call_tool("aletheore_search_skills", {"query": "test", "limit": 0})
    assert len(tool_result_body(one)["result"]) == 1
    none = await server.call_tool("aletheore_search_skills", {"query": "zzzzqqqq"})
    assert tool_result_body(none)["result"] == []


@pytest.mark.asyncio
async def test_aletheore_get_skill_tool_lists_companion_files_and_requirements(tmp_path):
    server = build_server(tmp_path)

    result = await server.call_tool("aletheore_get_skill", {"skill_id": "debugging/systematic-debugging"})

    body = tool_result_body(result)["result"]
    assert "condition-based-waiting.md" in body["files"]
    assert body["files_total"] >= len(body["files"])
    assert "subagents" in body["requires"]
    assert body["license"] == "MIT"


@pytest.mark.asyncio
async def test_aletheore_get_skill_file_tool_returns_text_or_a_clear_error(tmp_path):
    server = build_server(tmp_path)

    ok = await server.call_tool(
        "aletheore_get_skill_file",
        {"skill_id": "debugging/systematic-debugging", "path": "condition-based-waiting.md"},
    )
    assert len(ok.content[0].text) > 100

    escape = await server.call_tool(
        "aletheore_get_skill_file",
        {"skill_id": "debugging/systematic-debugging", "path": "../../../etc/passwd"},
    )
    assert "invalid file path" in escape.content[0].text
    assert "root:" not in escape.content[0].text

    missing_skill = await server.call_tool("aletheore_get_skill_file", {"skill_id": "nope/nothing", "path": "x.md"})
    assert "not found" in missing_skill.content[0].text.lower()

    custom = await server.call_tool("aletheore_get_skill_file", {"skill_id": "custom/x", "path": "x.md"})
    assert "no companion files" in custom.content[0].text


def test_server_instructions_tell_agents_to_search_hallbook_before_specialist_tasks():
    from aletheore.mcp_server import SERVER_INSTRUCTIONS

    assert "Hallbook" in SERVER_INSTRUCTIONS
    assert "aletheore_find_skill" in SERVER_INSTRUCTIONS
    assert "aletheore_search_skills" in SERVER_INSTRUCTIONS
    assert "aletheore_get_skill_file" in SERVER_INSTRUCTIONS


# --- tool-definition size (the definitions are re-sent to the agent on every turn) --------------------------------

# Measured on master: 35,459 characters over 46 tools. The paging sentence moved into the server instructions (33,821)
# and the four paging arguments moved off 18 tools onto one aletheore_page tool (26,979, 47 tools).
# aletheore_calls (call edges) adds one tool, 48 in all: 28,182 characters measured.
# aletheore_runtime_error (stack trace to symbols) adds one more, 49 in all: 28,469 characters measured; its `commit` argument adds 146: 28,615.
# aletheore_change_impact (callers, endpoints and tests a change reaches) adds one more, 50 in all: 29,214 characters measured.
# aletheore_http_clients adds the paged HTTP evidence query, 51 in all: 29,447 measured.
# The environment-variables and http-clients targets are now described: 29,541 plus the longest wording change.
# aletheore_explain (one symbol from the code graph index) adds one more tool, 52 in all: 29,887 characters measured.
# The full profile now also includes the permission-gated DAST tool and its
# bounded target/request parameters.
FULL_PROFILE_DEFINITION_CHAR_BUDGET = 32_000
# aletheore_explain also returns the function card (what it does): 56 characters more in its description, 29,960.
# aletheore_decisions adds one more tool, 53 in all: 30,271 characters measured with the symbol blast radius description.
# The decisions target argument is described: 30,332 measured.


async def _full_profile_tools(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, profile="full", allow=frozenset({"external", "network", "write"}))
    return server, await server.list_tools()


@pytest.mark.asyncio
async def test_paging_rule_is_stated_once_not_in_every_tool_description(tmp_path):
    server, tools = await _full_profile_tools(tmp_path)

    assert [t.name for t in tools if "size-capped and paged" in (t.description or "")] == []
    # The rule lives in the server instructions, where it is paid for once.
    assert "section" in server.instructions and "offset" in server.instructions
    assert "how to continue" in server.instructions


@pytest.mark.asyncio
async def test_full_profile_definitions_stay_within_budget(tmp_path):
    _, tools = await _full_profile_tools(tmp_path)
    size = sum(
        len(json.dumps({"name": t.name, "description": t.description, "inputSchema": t.input_schema}, separators=(",", ":")))
        for t in tools
    )
    assert size <= FULL_PROFILE_DEFINITION_CHAR_BUDGET, f"full profile definitions are {size} characters"


@pytest.mark.asyncio
async def test_tool_descriptions_do_not_carry_docstring_indentation_on_any_python(tmp_path):
    # Python 3.13+ strips a docstring's indentation at compile time; 3.11 and 3.12 keep it, so those versions sent about
    # 1,200 extra characters of leading spaces on every turn. _compact_tool_schemas normalizes them, so the definitions
    # are the same size everywhere. Simulate the older behaviour by re-indenting, then check it is undone exactly.
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, allow=frozenset({"external", "network", "write"}))
    tools = server._tool_manager.list_tools()
    expected = {t.name: t.description for t in tools}
    for tool in tools:
        first, *rest = (tool.description or "").split("\n")
        tool.description = "\n".join([first, *("        " + line if line.strip() else line for line in rest)])
    assert any("\n        " in (t.description or "") for t in tools)  # the re-indent really changed something

    _compact_tool_schemas(server)

    assert {t.name: t.description for t in tools} == expected


TARGET_SWEEP_CASES: dict[str, dict] = {
    "aletheore_ask": {"question": "What does nonexistent_symbol_xyz do?", "target": "no/such/module.py"},
    "aletheore_ast_pattern": {"language": "python", "query": "nonexistent_ast_pattern_xyz"},
    "aletheore_branch": {"target": "no/such/module.py"},
    "aletheore_calls": {"file": "no/such/module.py", "symbol": "nonexistent_symbol_xyz"},
    "aletheore_cluster": {"target": "no/such/module.py"},
    "aletheore_decisions": {"target": "no/such/module.py"},
    "aletheore_environment_variables": {"target": "NONEXISTENT_ENV_XYZ"},
    "aletheore_http_clients": {"target": "/nonexistent/endpoint/xyz"},
    "aletheore_find_evidence_for_dependency": {"dependency": "nonexistent-pkg-xyz"},
    "aletheore_find_evidence_for_endpoint": {"method": "GET", "path": "/nonexistent/endpoint/xyz"},
    "aletheore_find_evidence_for_symbol": {"symbol": "nonexistent_symbol_xyz"},
    "aletheore_get_blast_radius": {"target": "no/such/module.py", "symbol": "nonexistent_symbol_xyz"},
    "aletheore_get_skill": {"skill_id": "nonexistent-skill-xyz"},
    "aletheore_get_skill_file": {"skill_id": "nonexistent-skill-xyz", "path": "SKILL.md"},
    "aletheore_imported_by": {"target": "no/such/module.py"},
    "aletheore_imports": {"target": "no/such/module.py"},
    "aletheore_list": {"kind": "modules", "filter": "nonexistent_filter_xyz"},
    "aletheore_locate": {"query": "nonexistent_symbol_xyz"},
    "aletheore_neighborhood": {"target": "no/such/module.py"},
    "aletheore_ownership": {"target": "no/such/module.py"},
    "aletheore_page": {"tool": "aletheore_imports", "section": "imports", "target": "no/such/module.py"},
    "aletheore_search": {"pattern": "nonexistent_pattern_xyz"},
    "aletheore_search_codebase": {"query": "nonexistent_query_xyz"},
    "aletheore_search_skills": {"query": "nonexistent_skill_xyz"},
    "aletheore_secrets": {"target": "no/such/module.py"},
    "aletheore_symbol_path": {
        "source": "no/such/a.py",
        "source_symbol": "missing_a",
        "target": "no/such/b.py",
        "target_symbol": "missing_b",
    },
    "aletheore_symbol_source": {"module": "no/such/module.py", "symbol": "nonexistent_symbol_xyz"},
    "aletheore_symbols": {"target": "no/such/module.py"},
    "aletheore_verify_citations": {"report_text": "See `no/such/module.py:99` for details."},
    "aletheore_change_impact": {"target": "no/such/module.py"},
    "aletheore_explain": {"symbol": "no/such/module.py:nothing"},
    "aletheore_runtime_error": {"trace": "not a stack trace"},
}

EXEMPT_TOOLS: dict[str, str] = {
    "aletheore_add_custom_skill": "mutating write tool, not a target lookup",
    "aletheore_changes": "repo-wide git diff summary without a target parameter",
    "aletheore_database": "repo-wide database summary without a target parameter",
    "aletheore_dast": "bounded live HTTP scan against an explicitly supplied authorized base URL",
    "aletheore_dead_code": "repo-wide dead code summary without a target parameter",
    "aletheore_endpoints": "repo-wide endpoint list without a target parameter",
    "aletheore_error_handling": "repo-wide error handling summary without a target parameter",
    "aletheore_find_external_skills": "network skill search tool",
    "aletheore_find_skill": "task-description matcher, not a repo target lookup",
    "aletheore_healthcheck": "live HTTP healthcheck against a base_url (network)",
    "aletheore_hotspots": "repo-wide hotspots summary without a target parameter",
    "aletheore_index": "builds semantic search index for the repo",
    "aletheore_infrastructure": "repo-wide infrastructure summary without a target parameter",
    "aletheore_layer_violations": "repo-wide layer violations summary without a target parameter",
    "aletheore_licenses": "repo-wide license summary without a target parameter",
    "aletheore_list_skills": "lists installed skills by optional category",
    "aletheore_managed_audit": "external hosted audit tool",
    "aletheore_overview": "repo-wide overview without a target parameter",
    "aletheore_remove_custom_skill": "mutating write tool, not a target lookup",
    "aletheore_scan": "runs evidence scan over the whole repo",
    "aletheore_static_analysis": "repo-wide static analysis summary without a target parameter",
    "aletheore_vulnerabilities": "repo-wide vulnerability summary without a target parameter",
}


@pytest.mark.asyncio
async def test_mcp_tool_inventory_matches_sweep_and_exempt_table(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))
    registered = {t.name for t in await server.list_tools()}
    covered = set(TARGET_SWEEP_CASES) | set(EXEMPT_TOOLS)
    assert set(TARGET_SWEEP_CASES).isdisjoint(EXEMPT_TOOLS)
    assert covered == registered


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name,args", sorted(TARGET_SWEEP_CASES.items()))
async def test_mcp_target_tools_return_error_or_empty_on_unknown_target(tmp_path, tool_name, args):
    repo = make_repo_with_evidence(tmp_path)
    server = build_server(repo, allow=frozenset({"write", "network", "external"}))
    result = await server.call_tool(tool_name, args)
    body = tool_result_body(result)
    assert body is not None
    assert "Traceback (most recent call last)" not in str(body)
