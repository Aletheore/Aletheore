"""One-line descriptions for every argument of every MCP tool.

Shown to the calling agent in each tool's JSON schema (the `description` of each
property), so it can tell, for example, that `target` is a repo-relative file path
for one tool and a branch name for another. Applied when a tool is registered (see
`describe_arguments`); a test fails when a tool gains an argument without an entry
here. Argument names are the tools' public interface and are never renamed.
"""

import inspect
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import Field

_FILE_PATH = "Repo-relative file path as in the evidence, e.g. src/app.py (aletheore_list kind=modules lists them)."

# The paging arguments the evidence-query tools share.
_PAGING = {
    # Short on purpose: these four are repeated on every evidence-query tool, so each word is paid for 18 times per turn.
    # A truncated result names the sections it cut, which is where an agent learns what to pass for `section`.
    "section": "List to page through: dotted path from the result ('$' for the root). Empty returns the summary.",
    "offset": "Items to skip in `section` (default 0).",
    "limit": "Max items to return from `section`.",
    "filter": "With `section`: keep only items containing this text (case-insensitive).",
}

_TARGET_FILE = {"target": _FILE_PATH}

ARGUMENT_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "aletheore_decisions": {"target": "A file path relative to the repository root."},
    "aletheore_ask": {
        "question": (
            "The question in plain words, e.g. 'which modules under src/api does nothing import' or "
            "'what breaks if I change src/core/db.py'. It is routed to the matching exact query."
        ),
        "target": (
            "Optional file or directory the question is about, repo-relative as listed in the evidence "
            "(a file for impact, tests, owner and dependency questions; a directory to limit a list). "
            "Leave empty when the question names it or covers the whole repo."
        ),
    },
    "aletheore_locate": {
        "query": "The names to find, as plain words: function, class or variable names, e.g. 'write_usage HelpFormatter'.",
    },
    "aletheore_imports": dict(_TARGET_FILE),
    "aletheore_imported_by": dict(_TARGET_FILE),
    "aletheore_symbols": dict(_TARGET_FILE),
    "aletheore_branch": {"target": "Git branch name exactly as listed in the evidence, e.g. main (aletheore_list kind=branches)."},
    "aletheore_ownership": {
        "target": "Optional repo-relative file path for that file's owners; leave empty for the repo-wide breakdown.",
    },
    "aletheore_environment_variables": {
        "target": "Optional exact variable name.",
    },
    "aletheore_http_clients": {
        "target": "Optional file path or URL path to filter by.",
    },
    "aletheore_secrets": {
        "target": "Repo-relative file path to filter the findings by, e.g. src/config.py.",
    },
    "aletheore_cluster": {
        "target": "Repo-relative file path; returns the architecture cluster that file belongs to.",
    },
    "aletheore_page": {
        "tool": "The evidence tool whose cut result you are paging, e.g. aletheore_endpoints.",
        "target": "The same target you gave that tool, if it takes one (none for a repo-wide result).",
        **_PAGING,
    },
    "aletheore_changes": {
        "full": "True for the raw path-level diff of the last two scans; False (default) for the curated summary.",
        "max_items": "Cap on each findings list (default 200); 0 returns everything.",
    },
    "aletheore_neighborhood": {
        "target": _FILE_PATH,
        "max_items": "Cap on imports and imported_by (default 20); 0 returns everything.",
    },
    "aletheore_get_blast_radius": {
        "target": "Repo-relative file path whose change you want to assess, e.g. src/app.py.",
        "symbol": "Optional function name defined in target; adds the functions that call it, directly or through other calls.",
    },
    "aletheore_symbol_path": {
        "source": "Repo-relative file path that defines source_symbol.",
        "source_symbol": "Function or class name defined in source where the path starts.",
        "target": "Repo-relative file path that defines target_symbol.",
        "target_symbol": "Function or class name defined in target where the path ends.",
    },
    "aletheore_list": {
        "kind": "What to list: 'modules' (file paths), 'clusters' (architecture cluster ids) or 'branches' (git branch names).",
        "filter": "Optional case-insensitive substring that narrows 'modules'; ignored for the other kinds.",
        "max_items": "Cap on the result (default 200); 0 returns everything.",
    },
    "aletheore_find_skill": {
        "task": "One sentence describing what you are about to do: the technology and the kind of work.",
        "category": "Optional Hallbook category to search within, e.g. 'debugging' or 'security'.",
    },
    "aletheore_find_external_skills": {
        "task": "Short task description, shared with skills.sh only with user authorization; exclude private context, code, logs and secrets. Limited to 200 characters.",
        "limit": "Maximum external recommendations to return (default 5, clamped to 1–8).",
    },
    "aletheore_search_skills": {
        "query": "What you are about to do, in keywords, e.g. 'flaky test' or 'stripe webhooks'.",
        "category": "Optional Hallbook category to search within.",
        "limit": "Maximum matches to return (1 to 25, default 8).",
    },
    "aletheore_list_skills": {
        "category": "Category to list, e.g. 'debugging' or 'custom' for your own skills; leave empty for the library overview.",
    },
    "aletheore_get_skill": {"skill_id": "Skill id as returned by the search and list tools, e.g. debugging/systematic-debugging."},
    "aletheore_get_skill_file": {
        "skill_id": "Skill id as returned by the search and list tools.",
        "path": "File path relative to the skill, as listed in the `files` field of aletheore_get_skill.",
    },
    "aletheore_search": {
        "pattern": "Text to find (literal by default, a regular expression when regex is true).",
        "regex": "True to treat pattern as a regular expression instead of literal text.",
        "path_glob": "Optional glob that limits the search to matching repo-relative paths, e.g. 'src/*.py'.",
    },
    "aletheore_lsp_references": {
        "file": "Repo-relative path of the file that declares the symbol, e.g. src/app.py.",
        "line": "1-based line of the declaration (the line that holds the symbol's name).",
        "symbol": "The declared name alone, e.g. my_function (not path::name).",
        "include_tests": "True to also count test, example and docs files as callers (default false).",
    },
    "aletheore_ast_pattern": {
        "language": "Language of the files to search: python, javascript, typescript, go, rust, java, kotlin, ruby, php, c, cpp, csharp or swift.",
        "query": "Tree-sitter S-expression query with at least one @capture naming what to return.",
    },
    "aletheore_symbol_source": {
        "module": "Repo-relative file path exactly as listed in the evidence, e.g. src/app.py.",
        "symbol": "Function or class name alone, e.g. my_function (not path::name).",
        "max_lines": "Lines of source to return before cutting a long symbol (default 120); 0 returns everything.",
    },
    "aletheore_calls": {
        "file": "Repo-relative file path as in the scan.",
        "symbol": "Function, Class.method or class; empty for the whole file.",
        "direction": "callers, callees or both.",
        "limit": "Max edges per side, 1-200.",
    },
    "aletheore_verify_citations": {
        "report_text": "The full report text; every file:line citation in it is checked against the evidence and file lengths.",
    },
    "aletheore_change_impact": {
        "target": "FILE or FILE:SYMBOL; several separated by spaces.",
        "diff_base": "'working' for uncommitted changes, or a ref (BASE...HEAD).",
        "depth": "Caller hops, 1-10.",
        "limit": "Most callers listed, 1-1000.",
    },
    "aletheore_explain": {
        "symbol": "Name, FILE:NAME, Class.method, path::name.",
    },
    "aletheore_runtime_error": {
        "trace": "Stack trace text as printed.",
        "commit": "Commit the crashing code was built from, if known; files changed since it are downgraded.",
    },
    "aletheore_find_evidence_for_endpoint": {
        "method": "HTTP verb of the endpoint, e.g. GET.",
        "path": "Route path exactly as listed in the evidence, e.g. /users/{id}.",
    },
    "aletheore_find_evidence_for_symbol": {"symbol": "Function or class name to resolve to its source evidence."},
    "aletheore_find_evidence_for_dependency": {"dependency": "Import or package name to resolve, e.g. flask."},
    "aletheore_scan": {
        "check_vulnerabilities": "Check dependencies against available vulnerability advisories (needs network).",
        "scan_git_history": "Walk git history for secrets as well as the working tree.",
        "check_licenses": "Check dependency licenses (needs network).",
        "map_endpoints": "Map the API endpoints the code declares.",
        "check_infrastructure": "Run optional local infrastructure-policy checks; this does not scan cloud accounts.",
        "check_language_tools": "Run installed language-specific compilers and linters; project build scripts are not executed.",
    },
    "aletheore_healthcheck": {"base_url": "Base URL of a running instance, e.g. http://localhost:8000; mapped GET endpoints are requested against it."},
    "aletheore_dast": {
        "base_url": "HTTP(S) base URL of an application you are authorized to assess; loopback only by default, or a host listed in ALETHEORE_DAST_ALLOWED_HOSTS set by the operator; no credentials, query, or fragment.",
        "crawl": "Discover same-origin pages under the base path using bounded GET requests.",
        "render_javascript": "Run page scripts only for same-origin discovery; requires crawl and optional Playwright/Chromium.",
        "max_pages": "Maximum pages to visit when crawling (1–200).",
        "max_depth": "Maximum same-origin link depth when crawling (0–5).",
        "headers": "Optional request headers for an authorized target; values are never written to the report.",
    },
    "aletheore_search_codebase": {
        "query": "What you are looking for, in the repository's own terms (identifiers, file names, concepts).",
        "k": "Number of results to return (default 10).",
        "language": "Optional language filter, matching repository.languages in the evidence, e.g. python.",
    },
    "aletheore_managed_audit": {
        # Description text only, not a credential.
        "token": "Optional Aletheore API token; by default the saved login or ALETHEORE_API_TOKEN is used.",  # nosec B105
    },
    "aletheore_add_custom_skill": {
        "name": "Name for the skill: letters, digits, '-' and '_' only, at most 64 characters.",
        "content": "The skill text (Markdown, at most 1 MB).",
    },
    "aletheore_remove_custom_skill": {"name": "Name of the custom skill to delete, without the 'custom/' prefix."},
    "aletheore_answer": {
        "question": "A natural-language question about this repository.",
        "k": "Number of retrieved code chunks to answer from (default 5).",
    },
}


def describe_arguments(tool_name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """`fn` with its signature annotated so each argument carries its description in the tool schema.

    Arguments with no entry are left alone (the test suite fails on those); entries naming an
    argument the function does not have are ignored, so one shared table can serve a family of tools.
    """
    descriptions = ARGUMENT_DESCRIPTIONS.get(tool_name)
    if not descriptions:
        return fn
    signature = inspect.signature(fn)
    parameters = []
    for parameter in signature.parameters.values():
        text = descriptions.get(parameter.name)
        if text:
            annotation = Any if parameter.annotation is inspect.Parameter.empty else parameter.annotation
            parameter = parameter.replace(annotation=Annotated[annotation, Field(description=text)])
        parameters.append(parameter)
    fn.__signature__ = signature.replace(parameters=parameters)  # type: ignore[attr-defined]
    return fn
