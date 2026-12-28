from __future__ import annotations

import difflib
import hashlib
import json
import os
import tempfile
import platform
import shutil
import socket
import sys
import threading
import time
import tomllib
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Optional


import click
import tomli_w
import typer
import typer.rich_utils as _typer_rich_utils
import uvicorn
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from aletheore._lazy import lazy_module
from aletheore.cli_presentation import AletheoreGroup, SILENT_ROUTES
from aletheore.hook_config import python_hook
from aletheore.ui import markup as _markup
from aletheore.adapters.amp_cli import AmpCliAdapter
from aletheore.adapters.anthropic_native import AnthropicAdapter
from aletheore.adapters.claude_code import AdapterInvocationError, ClaudeCodeAdapter
from aletheore.adapters.codex_cli import CodexCliAdapter
from aletheore.adapters.cursor_agent import CursorAgentAdapter
from aletheore.adapters.gemini_cli import GeminiCliAdapter
from aletheore.adapters.goose import GooseAdapter
from aletheore.adapters.grok_build import GrokBuildAdapter
from aletheore.adapters.mistral_vibe import MistralVibeAdapter
from aletheore.adapters.openai_compatible import OpenAICompatibleAdapter
from aletheore.adapters.opencode import OpenCodeAdapter
from aletheore.citation_verifier import (
    _known_file_paths,
    citation_verification_section,
    extract_citations,
    format_citation,
    load_verifiable_evidence,
    local_line_count_fetcher,
    verify_citations,
)
from aletheore.credentials import HOSTED_EMBEDDINGS_DISCLOSURE, get_api_key
from aletheore.device_auth import infer_repo_full_name_from_cwd_git_remote
from aletheore.preferences import (
    has_shown_crash_reporting_notice,
    is_crash_reporting_enabled,
    crash_reporting_env_override,
    mark_crash_reporting_notice_shown,
    set_crash_reporting_enabled,
    stored_crash_reporting_enabled,
)
from aletheore import skill_hub
from aletheore.sentry_reporting import init_cli_sentry
from aletheore.evidence import (
    EvidenceWriteError,
    IncompatibleEvidenceVersionError,
    MalformedEvidenceError,
    check_evidence_writable,
    load_evidence,
    load_evidence_file,
    scan_repository,
    write_evidence,
)
from aletheore.git_exec import git_executable
from aletheore.git_intel.analyzer import GIT_ANALYSIS_RESOURCE_EXIT_CODE, GitAnalysisError
from aletheore.healthcheck import is_healthy_status, run_healthcheck, save_healthcheck
from aletheore.dast import (
    MAX_DAST_TIMEOUT_SECONDS,
    load_access_rules,
    load_openapi_endpoints,
    load_request_bodies,
    merge_endpoints,
    run_dast,
    save_dast,
    save_dast_sarif,
)
from aletheore.nuclei_import import import_nuclei_jsonl
from aletheore.dynamic_template_runner import run_dynamic_template_scan
from aletheore.prowler_import import import_prowler_ocsf
from aletheore.evidence_diff import real_new_secrets, vulnerability_check_skipped_in
from aletheore.history import compute_diff, list_snapshots, save_snapshot, to_sarif
from aletheore.managed_audit_client import ManagedAuditError, run_managed_audit_request
from aletheore.query import (
    BranchNotFoundInEvidenceError,
    CoverageTargetError,
    ModuleNotFoundInEvidenceError,
    QUERY_FUNCTIONS,
    SymbolNotFoundInEvidenceError,
    find_symbol_source,
)
from aletheore.repo_config import DISABLEABLE_CHECKS, load_repo_config
from aletheore.report import (
    AmbiguousAdapterError,
    NoAdapterAvailableError,
    run_reasoning_phase,
    select_adapter,
)
from aletheore.toon_encoding import ToonEncodingError, to_toon
from aletheore.watch import DEBOUNCE_SECONDS as WATCH_DEBOUNCE_SECONDS
from aletheore.watch import WATCH_ENV_VAR, watching_disabled_by_env
from aletheore.user_paths import user_home

httpx = lazy_module("httpx")
sentry_sdk = lazy_module("sentry_sdk")

KNOWN_ADAPTERS = [
    ClaudeCodeAdapter(),
    AnthropicAdapter(),
    OpenCodeAdapter(),
    CodexCliAdapter(),
    OpenAICompatibleAdapter(
        name="openai",
        base_url="https://api.openai.com/v1",
        api_key_env_var="OPENAI_API_KEY",
        model="gpt-5.2",
    ),
    OpenAICompatibleAdapter(
        name="mistral",
        base_url="https://api.mistral.ai/v1",
        api_key_env_var="MISTRAL_API_KEY",
        model="mistral-large-latest",
    ),
    MistralVibeAdapter(),
    OpenAICompatibleAdapter(
        name="grok",
        base_url="https://api.x.ai/v1",
        api_key_env_var="XAI_API_KEY",
        model="grok-4-latest",
    ),
    GrokBuildAdapter(),
    AmpCliAdapter(),
    CursorAgentAdapter(),
    GooseAdapter(),
    OpenAICompatibleAdapter(
        name="ollama",
        base_url="http://localhost:11434/v1",
        api_key_env_var="",
        model="llama3.1:8b",
        needs_key=False,
        requires_consent=False,
        supports_tool_choice=False,
    ),
    GeminiCliAdapter(),
    OpenAICompatibleAdapter(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key_env_var="GEMINI_API_KEY",
        model="gemini-3.5-flash",
    ),
    OpenAICompatibleAdapter(
        name="deepseek",
        base_url="https://api.deepseek.com",
        api_key_env_var="DEEPSEEK_API_KEY",
        model="deepseek-v4-pro",
        # deepseek-v4-pro runs in "thinking mode" by default, which rejects
        # tool_choice="required" (BadRequestError: "Thinking mode does not
        # support this tool_choice"), confirmed against the real API during
        # the 2026-07-26 PR-review-benchmark dry run. Falling back to the
        # default tool_choice ("auto") works, so disable forced tool_choice
        # for this adapter, mirroring the ollama entry above.
        supports_tool_choice=False,
    ),
]

MANUAL_DIR = str(Path(__file__).resolve().parent / "manual")

_typer_rich_utils.COLOR_SYSTEM = None  # monochrome --help as well
for _name in ("STYLE_OPTION", "STYLE_SWITCH", "STYLE_NEGATIVE_OPTION", "STYLE_NEGATIVE_SWITCH", "STYLE_METAVAR", "STYLE_USAGE", "STYLE_COMMANDS_TABLE_FIRST_COLUMN"):
    if hasattr(_typer_rich_utils, _name):
        setattr(_typer_rich_utils, _name, "bold")
console = Console(color_system=None)  # black and white: bold, dim and reverse only, on any terminal theme
# Crash-reporting notices only (main()'s first-run notice and "this was
# reported" line) - never for command output. Final-review finding:
# `aletheore mcp` uses stdout as a JSON-RPC protocol channel (see its own
# comment below), and `diff`/`--format sarif` output is routinely
# redirected or piped - an unrelated line on stdout would corrupt either.
_stderr_console = Console(stderr=True, color_system=None)

# Grouped rather than flat because this list is the CLI's only map of what
# `query` can actually do - every kind printed as one comma-separated run is
# unreadable, and a bare `aletheore query` previously got Typer's "Missing
# argument 'KIND'" with no kinds named at all. The grouping is also the
# answer to "why so few commands": every kind below reads the same air.json,
# which is the point, so they belong under one verb rather than each being
# promoted to its own top-level command.
QUERY_KIND_GROUPS: dict[str, list[str]] = {
    "Structure": [
        "imports",
        "imported-by",
        "symbols",
        "cluster",
        "layer-violations",
        "dead-code",
        "schema",
        "ast-pattern",
        "calls",
    ],
    "Security": ["secrets", "vulnerabilities", "licenses", "static-analysis"],
    "Runtime": ["endpoints", "http-clients", "observed", "database", "infrastructure", "environment-variables", "error-handling"],
    "History": ["branch", "ownership", "hotspots", "changes", "decisions"],
    "Evidence": [
        "coverage",
        "evidence-for-symbol",
        "evidence-for-endpoint",
        "evidence-for-dependency",
    ],
    "AI-assisted": ["answer", "search-codebase", "symbol-source"],
}

# Derived from the groups rather than maintained beside them - a kind added
# to QUERY_FUNCTIONS but forgotten in a group would otherwise silently vanish
# from the listing while still being dispatchable. The four kinds not in
# QUERY_FUNCTIONS ("changes", "search-codebase", "answer", "symbol-source")
# are dispatched by hand inside _query, so the check runs one way only.
QUERY_KIND_CHOICES = [kind for kinds in QUERY_KIND_GROUPS.values() for kind in kinds]

_MISSING_FROM_GROUPS = set(QUERY_FUNCTIONS) - set(QUERY_KIND_CHOICES)
if _MISSING_FROM_GROUPS:  # pragma: no cover - import-time invariant
    raise RuntimeError(
        "QUERY_KIND_GROUPS is missing query kinds that QUERY_FUNCTIONS defines: "
        f"{', '.join(sorted(_MISSING_FROM_GROUPS))} - add them to a group so "
        "`aletheore query` can list them"
    )


# Every command that takes a repository takes it positionally (`aletheore
# scan .`) except `query`, whose first positional is the kind and whose third
# is already a symbol name - PATH cannot be added there without breaking
# `query symbol-source <module> <symbol>`. So rather than leave `--path`
# working on exactly one command out of nine, it is accepted as an alias on
# all of them. `aletheore dashboard --path .` previously failed with "No such
# option '--path'. Did you mean '--port'?" purely because the user had just
# learned `--path` from `query`.
_PATH_OPTION = typer.Option(None, "--path", help="repository path (alias for the PATH argument)")


def _resolve_path(positional: str, option: Optional[str]) -> str:
    """The positional PATH unless --path was given, which wins.

    Not `option or positional` - an explicit `--path ""` is still a choice
    and should not silently fall back to the positional default.
    """
    chosen = positional if option is None else option
    try:
        if not chosen.strip():
            raise ValueError("repository path must not be empty")
        expanded = str(Path(chosen).expanduser()) if chosen.startswith("~") else chosen
        if option is not None and positional != "." and Path(positional).expanduser().resolve() != Path(expanded).resolve():
            _stderr_console.print(
                _markup('[bold red]error:[/bold red] the PATH argument ({}) and --path ({}) name different folders; give only one of them', repr(positional), repr(option))
            )
            raise typer.Exit(code=2)
        return expanded
    except (OSError, RuntimeError, ValueError) as exc:
        _stderr_console.print(Text(f"error: invalid repository path: {exc}"))
        raise typer.Exit(code=2) from exc


def _load_evidence_or_exit(repo: Path) -> dict:
    """The repo's evidence, or a one-line `error:` on stderr and exit 1 (never a traceback, and the
    'run aletheore scan' hint exactly once)."""
    if not repo.exists():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path does not exist: {}', repo))
        raise typer.Exit(code=1)
    if not repo.is_dir():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path is not a directory: {}', repo))
        raise typer.Exit(code=1)
    try:
        return load_evidence(repo)
    except (FileNotFoundError, IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        hint = "" if "aletheore scan" in str(exc) else " (run 'aletheore scan' first)"
        print(f"error: {exc}{hint}", file=sys.stderr)
        raise typer.Exit(code=1)


def _checked_dir(path: str) -> str:
    """Exit with a one-line error, not a traceback, when PATH isn't a directory."""
    p = Path(path)
    if not p.exists():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path does not exist: {}', p))
        raise typer.Exit(code=1)
    if not p.is_dir():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path is not a directory: {}', p))
        raise typer.Exit(code=1)
    return path


_YES_OPTION = typer.Option(
    False,
    "--yes",
    "-y",
    help="don't ask before using a folder that doesn't look like a project (your home folder, Desktop, ...)",
)


def _workspace_guard(path: str, yes: bool) -> None:
    """Stop and ask before a scan (or a config write) lands in a folder that is clearly not a project.

    Running `aletheore` from your Desktop or home folder would read everything in it. Flagged only for the file
    system root, your home folder and its standard personal folders, and only when no project files are present, so
    real repositories (even ones under Documents) are never questioned. In a terminal it asks; without one it
    refuses with a message, unless --yes or ALETHEORE_ASSUME_YES=1 is given.
    """
    from aletheore import ui

    reason = ui.broad_directory_reason(path)
    if reason is None or yes or os.environ.get("ALETHEORE_ASSUME_YES"):
        return
    resolved = Path(path).expanduser().resolve()
    _stderr_console.print(
        _markup('[bold]{}[/bold] is {}, not a project: no .git, package.json, pyproject.toml or other project files were found there. Using it would read everything inside.', resolved, reason)
    )
    hint = "Pass the project's path instead, for example `aletheore scan ~/code/my-project`."
    if ui.is_interactive():
        try:
            answer = input("Use this folder anyway? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer in ("y", "yes"):
            return
        _stderr_console.print(_markup('Cancelled. {}', hint))
        raise typer.Exit(code=1)
    _stderr_console.print(_markup('{} Or add --yes to use this folder anyway.', hint))
    raise typer.Exit(code=2)



def _confirm(prompt: str) -> bool:
    """y/N prompt that treats a closed stdin (CI, pipes) as "no" instead of crashing."""
    try:
        return input(prompt).strip().lower() == "y"
    except EOFError:
        console.print("\n[yellow]no interactive input available - treating as 'no'[/yellow]")
        return False


def _installed_version() -> str:
    import importlib.metadata

    try:
        return importlib.metadata.version("aletheore")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _version_tuple(version: str) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return None


def _query_kinds_panel() -> Panel:
    # A Table rather than manual padding in a Text: several groups are wider
    # than the panel, and hand-padded rows wrap back to column 0, leaving
    # "dead-code" and "evidence-for-dependency" hanging under the group
    # labels as if they were groups themselves. A table wraps the kind column
    # within its own bounds, so continuation lines stay aligned.
    header = Text()
    header.append("Usage: ", style="bold")
    header.append("aletheore query KIND [TARGET] [SYMBOL] [--path PATH]")

    kinds_table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2, 0, 0))
    kinds_table.add_column(style="bold cyan", no_wrap=True, vertical="top")
    kinds_table.add_column(overflow="fold")
    for group, kinds in QUERY_KIND_GROUPS.items():
        kinds_table.add_row(group, "  ".join(kinds))

    footer = Text()
    footer.append(
        f"All {len(QUERY_KIND_CHOICES)} read the same .aletheore/air.json - "
        "run 'aletheore scan' first.\n",
        style="dim",
    )
    footer.append("Run 'aletheore query --help' for options.\n", style="dim")
    footer.append(
        "Also top-level commands: locate, usages, dependents, tests-for, cycles (see 'aletheore --help').",
        style="dim",
    )

    return Panel(
        Group(header, "", kinds_table, "", footer),
        title="query kinds",
        border_style="cyan",
        width=78,
    )


def _sponsor_panel() -> Panel:
    # Shown only after 'audit' (see the sole call site below), which always
    # hands evidence to some external agent - an API Aletheore calls
    # directly, or a CLI tool the user already authenticated. A "nothing
    # leaves this machine" claim printed right after that would contradict
    # the consent prompt (or the CLI-adapter invocation) from the same run.
    body = Text()
    body.append("Aletheore is 100% open-source and free.\n\n", style="bold")
    body.append("If it saved you time, consider supporting development:\n")
    body.append("https://github.com/sponsors/ArihantK15", style="cyan underline")
    return Panel(body, border_style="magenta", width=78)


def _free_pr_review_nudge() -> str:
    # Lives in the top-level 'scan'/'audit' command bodies, not inside the
    # shared _scan()/_audit() helpers those commands call - a helper's
    # call count isn't this function's to assume, today or later, and a
    # promotional nudge printed from inside a reusable helper repeats
    # anywhere that helper gets reused. ('watch' was considered as an
    # example of exactly that risk, then checked and ruled out - it drives
    # re-indexing through its own aletheore.watch module, not _scan()/
    # _audit(), so it was never actually a live case here. Still the right
    # place for this to live, on the general principle, not that specific
    # example.)
    return (
        "\n[bold]Want this on every pull request automatically?[/bold] Aletheore's "
        "free tier reviews PRs with the same evidence-grounded findings this run just "
        "used. Install the GitHub App: "
        "[bold cyan]https://github.com/apps/aletheore/installations/new[/bold cyan]\n"
        "[dim](up to 20 free AI PR reviews a month per installation; "
        "shared global monthly budget; resets on the 1st, UTC)[/dim]"
    )


def _print_result(title: str, lines: list[str], color: str = "green") -> None:
    """No box: these lines are almost always absolute file paths of
    unpredictable length, and a boxed panel's normal wrapping breaks a
    too-long line by inserting a real newline wherever it runs out of box
    width, including mid-filename - corrupting the path if the line is
    ever copied. soft_wrap leaves wrapping to the terminal instead, which
    never inserts a literal character into the copyable text."""
    console.print(Text(f"✓ {title}", style=f"bold {color}"))
    for line in lines:
        console.print(_markup('  {}', line), soft_wrap=True)


def _print_query_result(result: object) -> None:
    # Falls back to plain JSON on a TOON encoding failure rather than
    # crashing `query` outright - a less compact result beats no result.
    try:
        print(to_toon({"result": result}))
    except ToonEncodingError as exc:
        console.print(_markup('[yellow]warning: TOON encoding failed ({}); falling back to JSON[/yellow]', exc))
        print(json.dumps({"result": result}, indent=2, default=str))


_COMMAND_SUMMARIES = [
    ("scan", "run the scanner, write evidence, no LLM call"),
    ("dast", "run bounded dynamic checks against an authorized web or API target"),
    ("demo", "take a guided tour of scans, queries and coding-agent evidence"),
    ("audit", "scan, then have a coding agent write a grounded report"),
    ("index", "build the semantic search index used by 'query search-codebase' and 'query answer'"),
    ("query", "answer a targeted question from existing evidence"),
    ("locate", "find where names are defined and print their source"),
    ("usages", "every call site and reference to a function or class"),
    ("facts", "what a function does: ordered calls, guards, returns, raises and fields, from the scan"),
    ("explain", "what a symbol is, who calls it, what it calls, and the tests that reach it"),
    ("path", "the chain of calls from one symbol to another, with each hop's confidence"),
    ("neighbors", "the symbols within a few calls of one symbol"),
    ("dependents", "every file that imports a file, directly or transitively"),
    ("tests-for", "every test file that exercises a file"),
    ("cycles", "every circular import dependency, with an example chain"),
    ("diff", "compare two evidence snapshots"),
    ("verify", "check a report's file:line citations against a repo's evidence"),
    ("mcp", "run an MCP server so an agent can query a repo directly"),
    ("mcp-install", "write MCP client config for Claude Code, Cursor, VS Code, Kiro, Opencode, Antigravity, Roo Code, Zed, Gemini CLI, Qwen Code, Codex CLI, Claude Desktop, or Windsurf"),
    ("dashboard", "a live local web UI over the same evidence"),
    ("healthcheck", "GET-only live check of mapped API endpoints"),
    ("ingest-traces", "map OpenTelemetry trace files onto endpoints and symbols"),
    ("runtime-error", "resolve a pasted stack trace to the functions it names in this repo"),
    ("impact", "what a change to a symbol, a file or the working-tree diff reaches: callers, endpoints, tests, risk"),
    ("coverage-diff", "which changed lines no test ran, from a coverage report and the git diff"),
    ("watch", "re-scan and re-index automatically as files change"),
    ("init", "scaffold a repository-local .aletheore.json config file"),
    ("hook", "commands for coding-agent hooks (read guard)"),
    ("tokens", "measure and reduce the tokens a coding agent re-reads every turn"),
    ("shield", "the local safety net for AI-written changes: setup, status, undo, off, check"),
    ("council", "a sealed room where people and their coding agents work together"),
    ("login", "authenticate and save a managed-audit API token"),
    ("logout", "clear the locally saved managed-audit and Hallbook tokens"),
    ("status", "installed version, update availability, and login state"),
    ("doctor", "which agent CLIs and optional scanners are installed"),
]


# Additional commands and aliases available in the "All commands" picker. The banner (and so the plain `aletheore`
# output) keeps its own list exactly as it was.
_PICKER_ONLY_SUMMARIES = [
    ("hallbook", "browse, search and read the licences of the library of vetted agent skills"),
    ("config", "manage local CLI preferences, such as crash reporting"),
    ("skill-hub", "alias for the Hallbook skills command group"),
    ("ingest-sarif", "import source-to-sink paths from a SARIF 2.1.0 report"),
    ("query-dataflow", "show scan-graph and imported source-to-sink paths, optionally filtered by file or line"),
    ("dataflow-edges", "show argument-to-parameter and return-to-caller edges across resolved calls"),
    ("intent", "show blame-linked commit and ADR context for current symbols"),
    ("messaging", "show statically matched message producer and consumer destinations"),
    ("service-graph", "map dependencies between already-scanned repositories"),
    ("cloud-report", "import a bounded, redacted cloud-posture report"),
]
_COMMAND_DESCRIPTIONS = dict(_COMMAND_SUMMARIES + _PICKER_ONLY_SUMMARIES)
# The picker groups every command above by task, each exactly once.
_COMMAND_GROUPS = [
    (
        "Scan and explore",
        ["scan", "dast", "demo", "index", "query", "locate", "usages", "explain", "path", "neighbors", "dependents", "tests-for", "cycles", "diff", "verify", "healthcheck", "ingest-traces", "runtime-error", "impact", "cloud-report"],
        ["scan", "demo", "index", "query", "locate", "usages", "facts", "explain", "path", "neighbors", "dependents", "tests-for", "cycles", "diff", "verify", "healthcheck", "ingest-traces", "runtime-error", "impact", "coverage-diff"],
    ),
    ("Dataflow, intent and services", ["ingest-sarif", "query-dataflow", "dataflow-edges", "intent", "messaging", "service-graph"]),
    ("Agents and skills", ["mcp", "mcp-install", "audit", "hallbook", "skill-hub", "hook", "tokens", "shield", "council"]),
    ("Dashboard and watch", ["dashboard", "watch", "init"]),
    ("Account", ["login", "logout", "status", "doctor", "config"]),
]


def _banner_panel() -> Panel:
    intro = Text(
        "Evidence-grounded repository audit — a deterministic scanner (tree-sitter + "
        "git log, no LLM) reads a repo and writes .aletheore/air.json. Every "
        "other command below reads from that same evidence, never re-scans blind.\n"
    )

    # A Table (not hand-joined Text) so a description that wraps to a second
    # line lands in its own column instead of falling back to the panel's
    # left edge - Rich only hanging-indents wrapped text inside a cell, not
    # inside a flat Text blob built from literal "\n"s.
    commands = Table.grid(padding=(0, 2, 0, 0))
    commands.add_column(style="bold", no_wrap=True)
    commands.add_column()
    for name, desc in _COMMAND_SUMMARIES:
        commands.add_row(f"  {name}", desc)

    footer = Text()
    footer.append("Run ")
    footer.append("aletheore <command> --help", style="bold")
    footer.append(" for details on any command.\n")
    footer.append("https://github.com/Aletheore/Aletheore", style="dim underline")
    footer.append("\nIssues or suggestions? ")
    footer.append("support@aletheore.com", style="dim underline")

    return Panel(
        Group(intro, commands, Text(""), footer),
        title="[bold]ALETHEORE[/bold]",
        title_align="left",
        width=78,
    )


_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


_OVERWRITABLE_PREFIXES = ("Checking dependency licenses:", "Embedding chunks:")


def _make_progress_printer(is_tty: bool | None = None) -> Callable[[str], None]:
    # License checks and hosted-embedding batches each report one message
    # per unit of repeating work (dozens of dependencies; up to hundreds of
    # embedding batches on a large repo - thrift alone needs 553 sequential
    # ones at the old char cap). In a real terminal those overwrite in place
    # via \r instead of scrolling, since they're the same phase repeating,
    # not a new step. \r only means "return to start of line" on an actual
    # TTY though - piped to a CI log or a file, it prints as a literal
    # character with no effect, so non-TTY output instead prints every
    # message on its own line: more lines, but a real, readable history in
    # a log rather than concatenated garbage.
    # Everything here goes to stderr: progress is not the command's result, and
    # a piped or CI run needs stdout to stay machine-usable.
    is_tty = sys.stderr.isatty() if is_tty is None else is_tty
    state = {"in_place": False, "frame": 0}

    def report(message: str) -> None:
        overwritable = is_tty and message.startswith(_OVERWRITABLE_PREFIXES)
        if overwritable:
            # A single phase repeating many times in place is the one spot
            # where a rotating glyph is actually visible (many updates over
            # time) rather than flashing past on a single-shot phase
            # announcement, so only this line gets a real spinner frame.
            spinner = _SPINNER_FRAMES[state["frame"] % len(_SPINNER_FRAMES)]
            state["frame"] += 1
            print(f"\r  {spinner} {message}" + " " * 15, end="", flush=True, file=sys.stderr)
            state["in_place"] = True
        else:
            if state["in_place"]:
                print(file=sys.stderr)
                state["in_place"] = False
            _stderr_console.print(_markup('  [green]→[/green] {}', message))

    def finish() -> None:
        # scan's own report() calls always end on a non-overwritable message
        # ("Mapping API endpoints", a final "Done"), which closes any
        # pending in-place line as a side effect - callers whose last update
        # can genuinely be the overwritable kind (index: the last batch
        # finishing is the last thing that happens) need an explicit way to
        # close it, or the next line printed via console.print directly
        # concatenates onto the same terminal line instead of starting a
        # new one.
        if state["in_place"]:
            print(file=sys.stderr)
            state["in_place"] = False

    report.finish = finish  # type: ignore[attr-defined]
    return report


class _ElapsedTicker:
    """Prints an elapsed-time indicator while a blocking call (e.g. an external
    coding-agent subprocess) runs, so a multi-minute wait doesn't look
    identical to a hang. On a real terminal this updates in place every few
    seconds; piped to a log/file (no TTY), it prints once at the start and
    once at the end instead of spamming a new line every interval."""

    def __init__(self, label: str, interval: float = 3.0, is_tty: bool | None = None) -> None:
        self._label = label
        self._interval = interval
        self._is_tty = sys.stdout.isatty() if is_tty is None else is_tty
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        start = time.monotonic()
        frame = 0
        while not self._stop.wait(self._interval):
            elapsed = int(time.monotonic() - start)
            spinner = _SPINNER_FRAMES[frame % len(_SPINNER_FRAMES)]
            frame += 1
            print(f"\r  {spinner} {self._label}... ({elapsed}s elapsed)" + " " * 10, end="", flush=True)

    def __enter__(self) -> "_ElapsedTicker":
        self._start = time.monotonic()
        if self._is_tty:
            self._thread.start()
        else:
            console.print(_markup('  [green]→[/green] {}...', self._label))
        return self

    def __exit__(self, *exc_info) -> None:
        if self._is_tty:
            self._stop.set()
            self._thread.join()
            print()
        else:
            elapsed = int(time.monotonic() - self._start)
            console.print(_markup('  [green]→[/green] {}: done ({}s elapsed)', self._label, elapsed))


def _resolve_check_toggles(
    repo: Path,
    check_vulnerabilities: bool | None,
    scan_git_history: bool | None,
    check_licenses: bool | None,
    map_endpoints: bool | None,
    map_schema: bool | None,
    check_static_analysis: bool | None,
) -> tuple[bool, bool, bool, bool, bool, bool]:
    """Each toggle is bool|None from the CLI: None means "no explicit flag
    passed", so the repo's .aletheore.json disabled_checks decides. An
    explicit --check-x/--no-check-x flag always overrides the config,
    regardless of which way it points."""
    disabled = set(load_repo_config(repo)["disabled_checks"])
    return (
        check_vulnerabilities if check_vulnerabilities is not None else "vulnerabilities" not in disabled,
        scan_git_history if scan_git_history is not None else "secrets_history" not in disabled,
        check_licenses if check_licenses is not None else "licenses" not in disabled,
        map_endpoints if map_endpoints is not None else "endpoints" not in disabled,
        map_schema if map_schema is not None else "schema" not in disabled,
        check_static_analysis if check_static_analysis is not None else "static_analysis" not in disabled,
    )


def _resolve_bearer_toggle(check_bearer: bool | None) -> bool:
    """Bearer is opt-in, unlike the other static-analysis scanners - real
    timing gap found live: its full-repo runtime doesn't scale cleanly
    with repo size (18.7s on a 241-file subtree, still running past 300s
    on this repo's own real ~3,331-file tree). An explicit
    --check-bearer/--no-check-bearer flag always wins. With neither
    passed: on an interactive terminal, ask - a human is right there to
    decide, and the warning below is real, not boilerplate. Non-
    interactive (CI, a script, the hosted worker's own subprocess
    invocation - none of which have a real stdin to answer a prompt)
    defaults to skipping it rather than hanging forever on an
    unanswerable question.
    """
    if check_bearer is not None:
        return check_bearer
    if not sys.stdin.isatty():
        return False
    console.print(
        "The [bold yellow]sensitive-data flow scanner[/bold yellow] finds real "
        "issues nothing else here does, but it's opt-in: its runtime doesn't scale cleanly "
        "with repo size and it can take significantly longer than Aletheore's other checks "
        "on a large repo."
    )
    return _confirm("Include the sensitive-data flow scan? [y/N]: ")


def _os_error_text(exc: Exception) -> str:
    """A short lowercase reason for an OSError (or a decode error), without the file name
    the caller already prints."""
    if isinstance(exc, OSError):
        return (exc.strerror or exc.__class__.__name__).lower()
    return str(exc)


def _scan(
    repo_path: str,
    check_vulnerabilities: bool | None,
    scan_git_history: bool | None,
    check_licenses: bool | None = None,
    map_endpoints: bool | None = None,
    map_schema: bool | None = None,
    check_static_analysis: bool | None = None,
    check_bearer: bool | None = None,
    check_joern: bool | None = None,
    edit_gitignore: bool = True,
    progress: Callable[[str], None] | None = None,
    check_infrastructure: bool | None = None,
    coverage_path: str | None = None,
    scip_paths: list[Path] | None = None,
    trust_repo_indexes: bool = False,
    scip_auto: bool | None = None,
    check_language_tools: bool = False,
    prowler_report_path: str | None = None,
) -> tuple[int, dict, Path]:
    repo = Path(repo_path).resolve()
    cloud_posture = None
    if prowler_report_path is not None:
        try:
            cloud_posture = import_prowler_ocsf(Path(prowler_report_path).expanduser().resolve())
        except (OSError, ValueError, RuntimeError) as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] cloud-posture report: {}', exc))
            return 1, {}, repo
    (
        resolved_vulnerabilities, resolved_git_history, resolved_licenses,
        resolved_endpoints, resolved_schema, resolved_static_analysis,
    ) = _resolve_check_toggles(
        repo, check_vulnerabilities, scan_git_history, check_licenses, map_endpoints, map_schema,
        check_static_analysis,
    )
    # Only worth asking about Bearer if static analysis is running at all -
    # --no-check-static-analysis already answers the question.
    resolved_bearer = resolved_static_analysis and _resolve_bearer_toggle(check_bearer)
    # Joern gets no interactive prompt, unlike Bearer - it requires a
    # whole separate toolchain (Joern + a JVM) almost no install will have
    # by default, so check_joern's own shutil.which self-skip already
    # covers the common case gracefully; nagging every scan with a prompt
    # for a capability that's rarely even installed would be more
    # annoying than useful. Plain opt-in flag only.
    resolved_joern = resolved_static_analysis and bool(check_joern)
    resolved_infrastructure = resolved_static_analysis and bool(check_infrastructure)

    if repo.is_dir():
        # A read-only folder fails here, in a second, instead of after the scan.
        try:
            check_evidence_writable(repo)
        except EvidenceWriteError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1, {}, repo

    try:
        coverage_evidence = _coverage_evidence_for_scan(repo, coverage_path)
    except (OSError, ValueError) as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] coverage report: {}', exc))
        return 1, {}, repo

    if progress is None:  # a caller with its own progress (Shield's first scan) keeps the terminal quiet
        _stderr_console.print(_markup('Scanning {}...', repo))
    scip_notes: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="aletheore-exact-") as scip_dir:
            auto_paths, scip_notes = _run_scip_indexers(repo, Path(scip_dir), scip_auto)
            evidence = _scan_repository_with(
                repo, resolved_vulnerabilities, resolved_git_history, resolved_licenses, resolved_endpoints, resolved_schema,
                resolved_static_analysis, resolved_bearer, resolved_joern, progress, edit_gitignore, [*(scip_paths or []), *auto_paths],
                trust_repo_indexes, resolved_infrastructure,
                check_language_tools=check_language_tools,
            )
        if coverage_evidence is not None:
            evidence["coverage"] = coverage_evidence
        if cloud_posture is not None:
            evidence.setdefault("security", {})["cloud_posture"] = cloud_posture
    except GitAnalysisError as exc:
        console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return GIT_ANALYSIS_RESOURCE_EXIT_CODE, {}, repo
    try:
        evidence_path = write_evidence(evidence, repo, edit_gitignore=edit_gitignore)
    except EvidenceWriteError as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return 1, {}, repo
    try:
        snapshot_path = save_snapshot(evidence, repo)
    except OSError as exc:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] evidence was written to {} but the snapshot could not be saved to {}: {}', evidence_path, repo / '.aletheore' / 'history', (exc.strerror or exc.__class__.__name__).lower())
        )
        return 1, {}, repo
    result_lines = [f"Evidence written to {evidence_path}", f"Snapshot saved to {snapshot_path}"]
    reachability_line = _sca_reachability_summary(evidence)
    if reachability_line:
        result_lines.append(reachability_line)
    result_lines.extend(_static_analysis_result_lines(evidence))
    if evidence.get("security", {}).get("secrets", {}).get("history_scan_timed_out"):
        result_lines.append(
            "[yellow]Warning: secrets history scan timed out - findings reflect a partial scan[/yellow]"
        )
    result_lines.extend(_scip_result_lines(evidence))
    if cloud_posture is not None:
        result_lines.append(
            f"Cloud posture report: {cloud_posture['summary']['failed_checks_imported']} failed check(s) imported as hints"
        )
    result_lines.extend(f"Exact edges: {n}" for n in scip_notes)
    _print_result("Scan complete", result_lines)
    return 0, evidence, evidence_path


def _sca_reachability_summary(evidence: dict) -> str | None:
    """Show graph-backed SCA usage counts in the normal scan CLI."""
    findings = (
        evidence.get("security", {})
        .get("dependency_vulnerabilities", {})
        .get("findings", [])
    )
    if not isinstance(findings, list):
        return None
    supported_order = ("go", "npm", "crates.io", "pypi", "maven", "nuget", "packagist", "rubygems", "swifturl")
    supported_ecosystems = set(supported_order)
    groups: dict[str, list[str]] = {}
    for item in findings:
        if not isinstance(item, dict) or not isinstance(item.get("reachability"), dict):
            continue
        ecosystem = str(item.get("ecosystem") or "unknown").casefold()
        status = str(item["reachability"].get("status") or "unknown")
        groups.setdefault(ecosystem, []).append(status)
    if not groups:
        return None
    labels_by_ecosystem = {
        "go": (
            ("reachable", "reachable"),
            ("conditionally_reachable", "conditionally reachable"),
            ("referenced_unresolved", "referenced; reachability unresolved"),
            ("no_static_reference", "no static reference found"),
            ("unknown", "unknown"),
        ),
        "npm": (
            ("vulnerable_symbol_reachable", "route-reachable affected exports"),
            ("vulnerable_symbol_call_unresolved", "affected export calls with unresolved reachability"),
            ("no_static_vulnerable_symbol_call", "no listed affected export call found"),
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct package call found"),
            ("unknown", "unknown"),
        ),
        "crates.io": (
            ("vulnerable_symbol_reachable", "route-reachable affected functions"),
            ("vulnerable_symbol_unresolved", "affected function calls with unresolved reachability"),
            ("no_static_vulnerable_symbol_call", "no listed affected function call found"),
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct package call found"),
            ("unknown", "unknown"),
        ),
        "pypi": (
            ("vulnerable_symbol_reachable", "route-reachable affected functions"),
            ("vulnerable_symbol_call_unresolved", "affected API calls with unresolved reachability"),
            ("no_static_affected_symbol_call", "no listed affected API call found"),
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct package call found"),
            ("unknown", "unknown"),
        ),
        "maven": (
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct package call found"),
            ("unknown", "unknown"),
        ),
        "nuget": (
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no exact-namespace package call found"),
            ("unknown", "unknown"),
        ),
        "packagist": (
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct autoloaded package call found"),
            ("unknown", "unknown"),
        ),
        "rubygems": (
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct package call found"),
            ("unknown", "unknown"),
        ),
        "swifturl": (
            ("package_call_reachable", "route-reachable package calls"),
            ("package_call_unresolved", "package calls with unresolved route reachability"),
            ("no_static_package_call", "no direct module-qualified package call found"),
            ("unknown", "unknown"),
        ),
    }
    parts = []
    for ecosystem in supported_order:
        statuses = groups.get(ecosystem, [])
        if not statuses:
            continue
        counts = {status: statuses.count(status) for status, _ in labels_by_ecosystem[ecosystem]}
        summary = ", ".join(
            f"{counts[key]} {label}" for key, label in labels_by_ecosystem[ecosystem] if counts[key]
        )
        parts.append(f"{ecosystem} {summary}")
    for ecosystem in sorted(set(groups) - supported_ecosystems):
        unknown = groups[ecosystem].count("unknown")
        if unknown:
            parts.append(f"{ecosystem} {unknown} unknown (no reachability adapter)")
    return f"SCA reachability: {'; '.join(parts)} (advisory findings retained)"


def _static_analysis_result_lines(evidence: dict) -> list[str]:
    """Show finding tiers and concrete scanner omissions in the normal scan CLI."""
    security = evidence.get("security") if isinstance(evidence, dict) else None
    static = security.get("static_analysis") if isinstance(security, dict) else None
    if not isinstance(static, dict) or static.get("checked") is not True:
        return []
    tier_counts = static.get("tier_counts")
    tier_counts = tier_counts if isinstance(tier_counts, dict) else {}
    counts = {
        tier: value if type(value) is int and value >= 0 else 0
        for tier, value in (
            ("HIGH", tier_counts.get("HIGH")),
            ("MEDIUM", tier_counts.get("MEDIUM")),
            ("INFO", tier_counts.get("INFO")),
        )
    }
    raw_skipped = static.get("tools_skipped")
    skipped = raw_skipped if isinstance(raw_skipped, list) else []
    skip_label = f"; {len(skipped)} scanner skip(s)" if skipped else ""
    raw_guarded = static.get("guarded_flows")
    guarded_count = len(raw_guarded) if isinstance(raw_guarded, list) else 0
    guarded_label = f"; {guarded_count} proven-safe flow(s)" if guarded_count else ""
    lines = [
        f"Static analysis: {counts['HIGH']} HIGH, {counts['MEDIUM']} MEDIUM, "
        f"{counts['INFO']} INFO{skip_label}{guarded_label}"
    ]
    for item in skipped[:3]:
        if isinstance(item, dict):
            tool = str(item.get("tool") or "scanner")[:80]
            reason = str(item.get("reason") or "coverage unavailable")[:300]
            lines.append(f"Skipped: {tool}: {reason}")
        else:
            lines.append(f"Skipped: {str(item)[:300]}")
    if len(skipped) > 3:
        lines.append(f"{len(skipped) - 3} more scanner skip(s); see .aletheore/air.json")
    return lines


def _run_scip_indexers(repo: Path, out_dir: Path, scip_auto: bool | None) -> tuple[list[Path], list[str]]:
    """Run the exact-edge analysis the user has allowed. --exact-edges is explicit consent to everything, --no-exact-edges
    and ALETHEORE_NO_EXACT_EDGES allow nothing. Otherwise a terminal is asked once about downloads and once per
    repository about running its build; with no terminal, only already-downloaded tools run and no project build does.
    The repository's exact_edges.mode can lower this, never raise it."""
    from aletheore.scip import consent, provision, sandbox
    from aletheore.scip.run import run_indexers

    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    plan = consent.resolve(
        repo, scip_auto, load_repo_config(repo)["exact_edges"]["mode"], interactive,
        ask=lambda q: typer.confirm(q, default=False, err=True) if interactive else False,
        sandboxed=sandbox.available() is not None,
    )
    provision.set_downloads(plan.downloads)
    try:
        paths, notes = run_indexers(repo, out_dir, plan.mode, say=lambda m: _stderr_console.print(m, markup=False))
    finally:
        provision.set_downloads(None)
    return paths, [*plan.notes, *notes]


def _scan_repository_with(repo, vulnerabilities, git_history, licenses, endpoints, schema, static_analysis, bearer, joern, progress,
                          edit_gitignore, scip_paths, trust_repo_indexes=False, infrastructure=False,
                          check_language_tools=False):
    return scan_repository(
        repo,
        check_vulnerabilities=vulnerabilities,
        scan_git_history=git_history,
        check_licenses=licenses,
        map_endpoints=endpoints,
        map_schema=schema,
        check_static_analysis=static_analysis,
        run_bearer=bearer,
        run_joern=joern,
        run_infrastructure=infrastructure,
        run_language_tools=check_language_tools,
        progress=progress or _make_progress_printer(),
        edit_gitignore=edit_gitignore,
        scip_paths=scip_paths,
        trust_repo_indexes=trust_repo_indexes,
    )


def _scip_result_lines(evidence: dict) -> list[str]:
    """One line per index the scan read (empty when none was used), so exact-edge coverage is never silent. Never names
    the tools that produced it."""
    scip = (evidence.get("repository", {}).get("call_graph") or {}).get("exact_edges") or {}
    lines = []
    for entry in scip.get("indexes", []):
        langs = ", ".join(entry.get("languages") or []) or Path(entry.get("path") or "index").stem
        label = f"Exact edges ({langs})"
        if entry.get("error"):
            lines.append(f"{label}: not used ({entry['error']}); Aletheore's own call analysis kept")
            continue
        notes = []
        if entry.get("rejected"):
            notes.append(f"{len(entry['rejected'])} documents rejected")
        if entry.get("stale"):
            notes.append("older than the source it covers")
        lines.append(f"{label}: {entry.get('files', 0)} files, {entry.get('edges', 0)} exact edges" + (f" ({'; '.join(notes)})" if notes else ""))
    return lines


def _coverage_evidence_for_scan(repo: Path, explicit_path: str | None) -> dict | None:
    from aletheore.coverage_reports import (
        CoverageReportError,
        coverage_report_to_evidence,
        discover_coverage_reports,
        infer_coverage_format,
        parse_coverage_report,
    )

    if explicit_path is not None:
        if not explicit_path.strip():
            raise CoverageReportError("--coverage path must not be empty")
        path = Path(explicit_path).expanduser()
        if not path.is_absolute():
            path = repo / path
        report_format = infer_coverage_format(path)
        selection = "explicit"
        other_reports: list[tuple[Path, str]] = []
    else:
        reports = discover_coverage_reports(repo)
        if not reports:
            _stderr_console.print(
                "Coverage report: none found at conventional paths; coverage evidence omitted."
            )
            return None
        path, report_format = reports[0]
        selection = "auto-detected"
        other_reports = reports[1:]

    _stderr_console.print(_markup("Coverage report: {} {}", selection, path))
    if other_reports:
        ignored = ", ".join(str(candidate) for candidate, _ in other_reports)
        _stderr_console.print(
            _markup("Coverage report: other conventional reports not used: {}", ignored)
        )
    try:
        report = parse_coverage_report(path, report_format, repo)
        return coverage_report_to_evidence(report, path, repo)
    except (CoverageReportError, OSError, ValueError) as exc:
        if selection == "explicit":
            raise  # the user named this file: say what is wrong with it
        # a report found by convention may be stale, partial or planted in a checkout: it must never block the scan
        _stderr_console.print(_markup("Coverage report: {} could not be used ({}); coverage evidence omitted.", path, exc))
        return None


def _audit(
    repo_path: str,
    forced_agent: str | None,
    check_vulnerabilities: bool | None,
    scan_git_history: bool | None,
    check_licenses: bool | None = None,
    map_endpoints: bool | None = None,
    map_schema: bool | None = None,
    check_static_analysis: bool | None = None,
    check_bearer: bool | None = None,
    check_joern: bool | None = None,
    check_infrastructure: bool | None = None,
    prowler_report_path: str | None = None,
) -> int:
    if forced_agent is not None:
        # Fail before the (slow) scan, not after it: a mistyped or missing agent
        # cannot succeed whatever the scan finds.
        known_names = [a.name for a in KNOWN_ADAPTERS]
        if forced_agent not in known_names:
            _stderr_console.print(
                _markup('[bold red]error:[/bold red] unknown agent {}; choose one of: {}', repr(forced_agent), ', '.join(known_names))
            )
            return 2
        try:
            select_adapter(KNOWN_ADAPTERS, forced_name=forced_agent, interactive=False)
        except (NoAdapterAvailableError, AmbiguousAdapterError) as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
    scan_exit_code, _evidence, evidence_path = _scan(
        repo_path, check_vulnerabilities, scan_git_history, check_licenses, map_endpoints, map_schema,
        check_static_analysis, check_bearer, check_joern,
        check_infrastructure=check_infrastructure,
        prowler_report_path=prowler_report_path,
    )
    if scan_exit_code != 0:
        return scan_exit_code
    repo = Path(repo_path).resolve()

    try:
        adapter = select_adapter(
            KNOWN_ADAPTERS, forced_name=forced_agent, interactive=sys.stdin.isatty()
        )
    except (NoAdapterAvailableError, AmbiguousAdapterError) as exc:
        console.print(_markup('[bold red]error:[/bold red] {}', exc))
        console.print(_markup('Evidence is still available at {} for manual use.', evidence_path))
        return 1

    if adapter.requires_consent:
        console.print(
            _markup("[bold yellow]This will send this repository's evidence (not source code) to {}'s API.[/bold yellow]", adapter.name)
        )
        if not _confirm("Continue? [y/N]: "):
            console.print("Cancelled - no data was sent.")
            return 0

    console.print(_markup('Running audit with [bold]{}[/bold]...', adapter.name))
    try:
        with _ElapsedTicker(f"Waiting on {adapter.name}"):
            report_path = run_reasoning_phase(adapter, repo_path=str(repo), manual_dir=MANUAL_DIR)
    except AdapterInvocationError as exc:
        console.print(_markup('[bold red]error:[/bold red] {}', exc))
        console.print(_markup('Evidence is still available at {} for manual use.', evidence_path))
        return 1
    except OSError as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] could not write the audit report: {}', _os_error_text(exc)))
        console.print(_markup('Evidence is still available at {} for manual use.', evidence_path))
        return 1

    report_file = Path(report_path)
    try:
        report_text = report_file.read_text(encoding="utf-8")
        verification_section = citation_verification_section(report_text, repo)
        report_file.write_text(report_text + verification_section, encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] could not update {}: {}', report_file, _os_error_text(exc))
        )
        return 1

    result_lines = [f"Report written to {report_path}"]
    if "could not be verified" in verification_section:
        result_lines.append(
            "[yellow]Some citations in this report could not be verified - see the "
            "Citation Verification section[/yellow]"
        )
    _print_result("Audit complete", result_lines)
    console.print()
    console.print(_sponsor_panel())
    return 0


def _managed_audit(
    repo_path: str,
    token: str | None,
    check_vulnerabilities: bool | None,
    scan_git_history: bool | None,
    check_licenses: bool | None = None,
    map_endpoints: bool | None = None,
    map_schema: bool | None = None,
    check_static_analysis: bool | None = None,
    check_bearer: bool | None = None,
    check_joern: bool | None = None,
    check_infrastructure: bool | None = None,
    prowler_report_path: str | None = None,
) -> int:
    resolved_token = token or get_api_key(
        "ALETHEORE_API_TOKEN", "aletheore-managed-audit", disclosure=HOSTED_EMBEDDINGS_DISCLOSURE
    )
    if not resolved_token:
        console.print("[bold red]error:[/bold red] no managed-audit token available")
        return 1

    scan_exit_code, evidence, evidence_path = _scan(
        repo_path,
        check_vulnerabilities,
        scan_git_history,
        check_licenses,
        map_endpoints,
        map_schema,
        check_static_analysis,
        check_bearer,
        check_joern,
        check_infrastructure=check_infrastructure,
        prowler_report_path=prowler_report_path,
    )
    if scan_exit_code != 0:
        return scan_exit_code
    repo = Path(repo_path).resolve()
    repo_full_name = infer_repo_full_name_from_cwd_git_remote(cwd=str(repo))

    console.print("Running managed audit (using Aletheore's shared key)...")
    try:
        with _ElapsedTicker("Waiting on the managed audit service"):
            report_text = run_managed_audit_request(evidence, resolved_token, repo_full_name=repo_full_name)
    except (ManagedAuditError, httpx.HTTPError, KeyError, ValueError) as exc:
        console.print(_markup('[bold red]error:[/bold red] managed audit failed: {}', exc))
        console.print(_markup('Evidence is still available at {} for manual use.', evidence_path))
        return 1

    report_path = repo / ".aletheore" / "audit-report.md"
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_text, encoding="utf-8")
    except OSError as exc:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] could not write {}: {}', report_path, _os_error_text(exc))
        )
        return 1
    _print_result("Managed audit complete", [f"Report written to {report_path}"])
    return 0


def _check_for_update(installed_version: str, http_client: httpx.Client | None = None) -> str:
    client = http_client or httpx.Client(base_url="https://pypi.org")
    try:
        response = client.get("/pypi/aletheore/json", timeout=5.0)
        response.raise_for_status()
        latest_version = response.json()["info"]["version"]
    except (httpx.HTTPError, KeyError, ValueError):
        return "couldn't check for updates"
    if latest_version == installed_version:
        return "up to date"
    latest, installed = _version_tuple(latest_version), _version_tuple(installed_version)
    if latest is not None and installed is not None and installed > latest:
        return "up to date"
    return f"update available: {latest_version}"


def _print_update_notice_if_available() -> None:
    # Only on the bare invocation - previously the only way to learn a
    # newer version existed was to already know to run 'aletheore status'.
    # Deliberately not added to scan/audit/query/diff/verify/mcp/etc.: the
    # privacy policy promises 'aletheore scan' makes no network calls of
    # its own, and the same reasoning extends to every other command whose
    # job is local evidence work, not talking to Aletheore's own infra.
    # Silent on "up to date" or a failed check - this is a friendly nudge,
    # not something worth cluttering the banner over when there's nothing
    # to report.
    # CI and offline machines can opt out: the check blocks up to 5s with no network.
    installed_version = _installed_version()
    if os.environ.get("ALETHEORE_NO_UPDATE_CHECK") or installed_version == "unknown":
        return
    version_note = _check_for_update(installed_version)
    if not version_note.startswith("update available: "):
        return
    latest_version = version_note.removeprefix("update available: ")
    console.print(
        _markup('\n[bold yellow]Update available:[/bold yellow] {} → {}. Run [cyan]pipx upgrade aletheore[/cyan] (or [cyan]pip install --upgrade aletheore[/cyan]).', installed_version, latest_version)
    )


def _fetch_whoami(
    token: str,
    api_base_url: str | None = None,
    http_client: httpx.Client | None = None,
) -> dict | None:
    from aletheore.device_auth import _resolved_api_base_url

    client = http_client or httpx.Client(base_url=api_base_url or _resolved_api_base_url())
    try:
        response = client.get(
            "/v1/whoami", headers={"Authorization": f"Bearer {token}"}, timeout=5.0
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


def _query_schema(repo_path: str) -> int:
    """The database schema as a mermaid erDiagram.

    Printed as mermaid rather than TOON because the whole point of this
    section is the picture - the raw tables/relations arrays are already
    reachable through the evidence file for anything that wants them.
    """
    from aletheore.wiki_diagrams import build_schema_diagram

    repo = Path(repo_path).resolve()
    try:
        evidence = load_evidence(repo)
    except (FileNotFoundError, IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return 1

    schema = evidence["repository"]["database"]["schema"]
    if not schema["checked"]:
        console.print(_markup('[yellow]schema mapping not run:[/yellow] {}', schema['reason']))
        return 1
    diagram = build_schema_diagram(evidence)
    if diagram is None:
        console.print("no tables found - no migration directories were detected in this repo")
        return 0
    print(diagram)
    return 0


def _query_changes(repo_path: str, full: bool) -> int:
    repo = Path(repo_path).resolve()
    snapshots = list_snapshots(repo)

    if len(snapshots) < 2:
        print("no prior snapshot to compare against - run 'aletheore scan' again later to compare")
        return 0

    try:
        old = load_evidence_file(snapshots[-2])
    except json.JSONDecodeError:
        print(f"error: previous snapshot is unreadable ({snapshots[-2]})", file=sys.stderr)
        return 1
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        new = load_evidence_file(snapshots[-1])
    except json.JSONDecodeError:
        print(f"error: most recent snapshot is unreadable ({snapshots[-1]})", file=sys.stderr)
        return 1
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    diff = compute_diff(old, new, full=full)
    print(json.dumps(diff, indent=2))
    return 0


def _index(repo_path: str) -> int:
    repo = Path(repo_path).resolve()
    try:
        evidence = load_evidence(repo)
    except FileNotFoundError as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return 1
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return 1
    console.print(
        "Building semantic search index (embedding via local Ollama, "
        "falling back to OpenAI if unavailable)..."
    )
    # Same reasoning as _scan's cache-hit message: only a chunk whose text
    # actually changed gets re-embedded (see search_index.build_index), so a
    # repeat index of a mostly-unchanged repo is much faster than the first
    # one - said explicitly here so a fast rebuild reads as the cache
    # working, not as something having been skipped.
    console.print(
        "[dim]Only chunks that changed since the last index are re-embedded - "
        "the first index of a repo is the slow one.[/dim]"
    )
    from aletheore.search_index import build_index

    report = _make_progress_printer()

    def on_progress(done: int, total: int) -> None:
        report(f"Embedding chunks: {done}/{total}")

    try:
        count = build_index(repo, evidence, on_progress=on_progress)
    except Exception as exc:
        report.finish()  # type: ignore[attr-defined]
        _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
        return 1
    report.finish()  # type: ignore[attr-defined]
    console.print(_markup('[green]Indexed {} chunks.[/green]', count))
    return 0


_QUERY_TARGET_HINTS = {
    "calls": "a repo-relative file path, optionally FILE:SYMBOL, e.g. src/app.py:Server.handle",
    "imports": "a repo-relative file path, e.g. src/app.py",
    "imported-by": "a repo-relative file path, e.g. src/app.py",
    "symbols": "a repo-relative file path, e.g. src/app.py",
    "cluster": "a repo-relative file path, e.g. src/app.py (the cluster that file belongs to)",
    "secrets": "a repo-relative file path to filter by, e.g. src/config.py",
    "coverage": "a repo-relative, absolute, or Windows-style file path, e.g. src/app.py",
    "branch": "a branch name, e.g. main",
    "evidence-for-symbol": "a function or class name",
    "evidence-for-endpoint": "'METHOD /path' such as 'GET /users', or a bare path such as /users",
    "evidence-for-dependency": "an import or package name, e.g. flask",
    "ast-pattern": "a tree-sitter query",
    "observed": "'METHOD /path' (a template or a concrete path), a function name, or FILE:NAME; omit for the whole picture",
    "environment-variables": "an exact setting name; omit for all settings",
    "http-clients": "an exact source file or route path; omit for all HTTP evidence",
}


def _warn_unmatched_under(evidence: dict, under: list[str]) -> None:
    """--under that matches no scanned file would otherwise silently produce an empty answer."""
    from aletheore.scope_filter import normalize_under

    paths = [m["path"] for m in evidence.get("repository", {}).get("modules", []) if m.get("path")]
    for raw in under:
        if raw.strip() in ("", "/", "\\") or raw.strip().strip("./\\") == "" and raw.strip() not in (".", "./"):
            print(f"warning: --under {raw!r} is the whole repository, so nothing is narrowed (use '.' for that on purpose)", file=sys.stderr)
    for prefix in normalize_under(under):
        if not any(p.startswith(prefix) for p in paths):
            print(f"warning: no files under {prefix.rstrip('/')} in this scan", file=sys.stderr)


def _query(
    kind: str,
    target: str | None,
    repo_path: str,
    full: bool = False,
    forced_agent: str | None = None,
    k: int = 10,
    symbol: str | None = None,
    language: str | None = None,
    exclude: list[str] | None = None,
    under: list[str] | None = None,
    no_tests: bool = False,
) -> int:
    if kind not in QUERY_KIND_CHOICES:
        # Suggestion first, listing after: a typo ("secret", "hotspot") is the
        # common case and one close match answers it without making the user
        # read 23 names. cutoff is difflib's default 0.6, which accepts
        # "secret"->"secrets" while rejecting an unrelated word - a wrong
        # suggestion is worse than none, since it sends the user off to run
        # something they never meant.
        suggestions = difflib.get_close_matches(kind, QUERY_KIND_CHOICES, n=1)
        _stderr_console.print(_markup("[bold red]error:[/bold red] '{}' is not a valid query kind.", kind))
        if suggestions:
            _stderr_console.print(_markup('Did you mean [bold cyan]{}[/bold cyan]?\n', suggestions[0]))
        _stderr_console.print(_query_kinds_panel())
        return 1

    if not Path(repo_path).exists():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path does not exist: {}', Path(repo_path).resolve()))
        return 1
    if not Path(repo_path).is_dir():
        _stderr_console.print(_markup('[bold red]error:[/bold red] path is not a directory: {}', Path(repo_path).resolve()))
        return 1

    if kind == "schema":
        return _query_schema(repo_path)

    if kind == "changes":
        return _query_changes(repo_path, full)

    if kind == "search-codebase":
        if target is None:
            print("error: query type 'search-codebase' requires a natural-language query", file=sys.stderr)
            return 1
        from aletheore.search_index import (
            IndexDimensionMismatchError,
            IndexNotFoundError,
            search_index,
        )

        try:
            result = search_index(Path(repo_path).resolve(), target, k=k, language=language)
        except IndexNotFoundError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        except IndexDimensionMismatchError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        if any(item.get("keyword_only") for item in result):
            console.print("[dim]keyword-only: embeddings still building[/dim]")
        _print_query_result(result)
        return 0

    if kind == "ast-pattern":
        if target is None:
            print("error: query type 'ast-pattern' requires a tree-sitter query as TARGET", file=sys.stderr)
            return 1
        if language is None:
            print("error: query type 'ast-pattern' requires --language (which grammar to compile the query against)", file=sys.stderr)
            return 1
        from aletheore.ast_pattern import (
            InvalidPatternError,
            UnknownLanguageError,
            search_ast_pattern,
        )

        ignored_paths = load_repo_config(Path(repo_path).resolve())["ignored_paths"]
        try:
            result = search_ast_pattern(Path(repo_path).resolve(), language, target, ignored_paths)
        except UnknownLanguageError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        except InvalidPatternError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] invalid tree-sitter query: {}', exc))
            return 1
        _print_query_result(result)
        return 0

    if kind == "answer":
        if target is None:
            print("error: query type 'answer' requires a natural-language question", file=sys.stderr)
            return 1
        try:
            adapter = select_adapter(
                KNOWN_ADAPTERS, forced_name=forced_agent, interactive=sys.stdin.isatty()
            )
        except (NoAdapterAvailableError, AmbiguousAdapterError) as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        if adapter.requires_consent:
            console.print(
                _markup("[bold yellow]This will send retrieved code chunks and your question to {}'s API.[/bold yellow]", adapter.name)
            )
            if not _confirm("Continue? [y/N]: "):
                console.print("Cancelled - no data was sent.")
                return 0
        from aletheore.answer import answer_question
        from aletheore.search_index import IndexDimensionMismatchError, IndexNotFoundError

        try:
            result = answer_question(Path(repo_path).resolve(), target, adapter, k=k)
        except IndexNotFoundError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        except IndexDimensionMismatchError as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
        _print_query_result(result)
        return 0

    repo = Path(repo_path).resolve()
    if kind == "calls":
        if target is None:
            print("error: query type 'calls' requires a repo-relative file path (aletheore query calls src/app.py:handle)", file=sys.stderr)
            return 1
        from aletheore.call_edges.query import find_calls

        try:
            stored = load_evidence(repo)
        except Exception:  # noqa: BLE001 - no scan yet: compute on demand
            stored = None
        _print_query_result(find_calls(repo, target, symbol, stored))
        return 0
    if kind == "decisions":
        if target is None:
            print("error: query type 'decisions' requires a repo-relative file path (aletheore query decisions src/app.py)", file=sys.stderr)
            return 1
        from aletheore.decisions import find_decisions

        try:
            result = find_decisions(repo, target)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        _print_query_result(result)
        return 0
    evidence = _load_evidence_or_exit(repo)

    if kind == "observed":
        from aletheore.trace_evidence.query import ObservedTargetError, find_observed
        from aletheore.trace_evidence.store import TraceStoreError, load as load_traces

        try:
            stored = load_traces(repo)
            result = find_observed(stored, evidence, target)
        except (TraceStoreError, ObservedTargetError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not result.get("traces_ingested"):
            print(f"error: {result['message']}", file=sys.stderr)
            return 1
        _print_query_result(result)
        return 0

    if kind == "symbol-source":
        if target is None or symbol is None:
            print(
                "error: query type 'symbol-source' requires a repo-relative file path and a function or class name "
                "(aletheore query symbol-source src/app.py my_function)",
                file=sys.stderr,
            )
            return 1
        try:
            result = find_symbol_source(evidence, repo, target, symbol)
        except (ModuleNotFoundInEvidenceError, SymbolNotFoundInEvidenceError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        _print_query_result(result)
        return 0

    func, requires_target = QUERY_FUNCTIONS[kind]
    if requires_target and target is None:
        hint = _QUERY_TARGET_HINTS.get(kind)
        print(
            f"error: query type '{kind}' requires a target argument" + (f": {hint}" if hint else ""),
            file=sys.stderr,
        )
        return 1

    try:
        if kind in ("evidence-for-endpoint", "evidence-for-symbol", "evidence-for-dependency"):
            result = func(evidence, target, repo)
        else:
            result = func(evidence, target)
    except (ModuleNotFoundInEvidenceError, BranchNotFoundInEvidenceError, CoverageTargetError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if kind == "evidence-for-endpoint":
        from aletheore.trace_evidence.query import attach_observed_traffic

        attach_observed_traffic(result, evidence, repo)

    if kind.startswith("evidence-for-"):
        from aletheore.query import evidence_target_not_found_message

        if isinstance(result, dict) and not result.get("file") and result.get("evidence_status") == "unavailable":
            print(f"error: {evidence_target_not_found_message(evidence, kind, target)}", file=sys.stderr)
            return 1

    if kind == "secrets" and not result:
        total = len(evidence["security"]["secrets"]["findings"])
        print(
            f"note: no secret findings for the path {target!r}. TARGET is a repo-relative file path used as a "
            f"filter, not a keyword (there is no 'all'); this scan recorded {total} secret finding(s) in total "
            "across all files.",
            file=sys.stderr,
        )

    if exclude or under or no_tests:
        from aletheore.scope_filter import SCOPABLE, scope_result

        if kind not in SCOPABLE:
            print(
                f"error: --under/--exclude/--no-tests are supported for: {', '.join(sorted(SCOPABLE))}",
                file=sys.stderr,
            )
            return 1
        _warn_unmatched_under(evidence, under or [])
        result = scope_result(kind, result, exclude or [], under or [], no_tests)
    print(json.dumps(result, indent=2))
    return 0


def _diff(
    old_path: str,
    new_path: str,
    full: bool,
    fail_on_new_secrets: bool,
    fail_on_new_vulnerabilities: bool = False,
    fail_on_new_layer_violations: bool = False,
    output_format: str = "json",
) -> int:
    if output_format not in ("json", "sarif"):
        print(f"error: unknown --format {output_format!r} (expected 'json' or 'sarif')", file=sys.stderr)
        return 2
    if output_format == "sarif" and full:
        print("error: --format sarif is incompatible with --full (SARIF needs the curated diff)", file=sys.stderr)
        return 2

    old_file = Path(old_path)
    new_file = Path(new_path)

    for candidate in (old_file, new_file):
        if not candidate.exists():
            print(f"error: evidence file not found: {candidate}", file=sys.stderr)
            return 2
        if not candidate.is_file():
            print(f"error: {candidate} is a directory, expected an air.json file", file=sys.stderr)
            return 2

    try:
        old = load_evidence_file(old_file)
    except (json.JSONDecodeError, UnicodeDecodeError):
        print(f"error: {old_file} is not valid JSON", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: could not read {old_file}: {exc}", file=sys.stderr)
        return 2
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        new = load_evidence_file(new_file)
    except (json.JSONDecodeError, UnicodeDecodeError):
        print(f"error: {new_file} is not valid JSON", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: could not read {new_file}: {exc}", file=sys.stderr)
        return 2
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    diff = compute_diff(old, new, full=full)
    print(json.dumps(to_sarif(diff) if output_format == "sarif" else diff, indent=2))

    if fail_on_new_secrets or fail_on_new_vulnerabilities or fail_on_new_layer_violations:
        curated = diff if not full else compute_diff(old, new, full=False)
        should_fail = False

        if fail_on_new_secrets:
            should_fail = should_fail or bool(real_new_secrets(curated))

        if fail_on_new_vulnerabilities:
            skipped_in = " and ".join(vulnerability_check_skipped_in(old, new))
            if skipped_in:
                # The vulnerability check was off in at least one snapshot, so
                # "new" findings only reflect it being toggled, not a real change.
                print(
                    f"note: --fail-on-new-vulnerabilities not enforced: the vulnerability check was skipped in "
                    f"{skipped_in} snapshot. Diff two scans that both ran it (no --no-check-vulnerabilities).",
                    file=sys.stderr,
                )
            else:
                should_fail = should_fail or bool(curated["vulnerabilities"]["new"])

        if fail_on_new_layer_violations:
            should_fail = should_fail or bool(curated["layer_violations"]["new"])

        if should_fail:
            return 1

    return 0


def _verify_citation_entry(citation: dict, *, verified: bool) -> dict:
    entry: dict = {
        "file": citation["file"],
        "line": citation["line"],
        "verified": verified,
    }
    if "end_line" in citation:
        entry["end_line"] = citation["end_line"]
    reason = citation.get("reason")
    if not verified and not reason:
        # verify_citations leaves these two without a reason; name them here so every failure has one.
        reason = "line numbers start at 1" if citation["line"] < 1 else "file not found in the scan"
    if reason:
        entry["reason"] = reason
    return entry


def _verify_citations_in_report_order(report_text: str, evidence: dict, result: dict) -> list[dict]:
    """Every citation with its result, in the order the report lists them (not verified-then-unverified)."""
    def key(c: dict) -> tuple:
        return (c["file"], c["line"], c.get("end_line"))

    outcome = {key(c): _verify_citation_entry(c, verified=True) for c in result["verified"]}
    outcome.update({key(c): _verify_citation_entry(c, verified=False) for c in result["unverified"]})
    ordered = [outcome[key(c)] for c in extract_citations(report_text, _known_file_paths(evidence)) if key(c) in outcome]
    return ordered


def _verify(report_path: str, repo_path: str, as_json: bool = False) -> int:
    err_console = _stderr_console if as_json else console
    report_file = Path(report_path)
    if not report_file.exists():
        err_console.print(_markup('[bold red]error:[/bold red] report file not found: {}', report_file))
        return 1

    repo = Path(repo_path).resolve()
    evidence = load_verifiable_evidence(repo)
    if evidence is None:
        evidence_path = repo / ".aletheore" / "air.json"
        err_console.print(
            _markup("[bold red]error:[/bold red] no usable evidence at {} - run 'aletheore scan {}' first", evidence_path, repo)
        )
        return 1

    try:
        report_text = report_file.read_text(encoding="utf-8")
    except OSError as exc:
        # The .exists() check above only proves the file was there at that
        # moment - it can vanish, lose permissions, or (on a race with
        # something else writing it) become briefly unreadable before this
        # read runs. Same class of bug as the MCP crashes fixed alongside
        # this: a real, unhandled exception two lines below a check that
        # looks like it already guarded against exactly this.
        err_console.print(_markup('[bold red]error:[/bold red] could not read {}: {}', report_file, exc))
        return 1
    except UnicodeDecodeError as exc:
        err_console.print(_markup('[bold red]error:[/bold red] {} is not valid UTF-8: {}', report_file, exc))
        return 1
    result = verify_citations(report_text, evidence, fetch_line_count=local_line_count_fetcher(repo))
    total = result["total_citations"]
    verified = len(result["verified"])
    unverified = result["unverified"]

    if as_json:
        citations = _verify_citations_in_report_order(report_text, evidence, result)
        typer.echo(
            json.dumps(
                {
                    "report": str(report_file),
                    "citations": citations,
                    "total": total,
                    "verified": verified,
                    "unverified": len(unverified),
                    "all_verified": result["all_verified"],
                    "line_bounds_checked": result["line_bounds_checked"],
                },
                indent=2,
            )
        )
        return 1 if unverified else 0

    if total == 0:
        console.print(_markup('No `file:line` citations found in {}.', report_file))
        return 0

    console.print(_markup('{} of {} citations in {} verified against {}.', verified, total, report_file, repo))
    if unverified:
        console.print("[bold red]Unverified citations:[/bold red]")
        for citation in unverified:
            console.print(f"  - {format_citation(citation)}", markup=False)
        return 1

    console.print("[bold green]All citations verified.[/bold green]")
    return 0


def _dast(
    repo_path: str,
    base_url: str,
    timeout: float,
    openapi_spec: str | None = None,
    header_options: list[str] | None = None,
    output_format: str = "json",
    output_path: str | None = None,
    crawl: bool = False,
    max_pages: int = 50,
    max_depth: int = 2,
    allow_write_methods: bool = False,
    request_bodies_path: str | None = None,
    role_header_options: list[str] | None = None,
    access_rules_path: str | None = None,
    render_javascript: bool = False,
    nuclei_report_path: str | None = None,
    run_template_checks: bool = False,
    template_scan_timeout: int = 90,
) -> int:
    repo = Path(repo_path).resolve()
    if output_format not in {"json", "sarif"}:
        print("error: --format must be 'json' or 'sarif'", file=sys.stderr)
        return 1
    if allow_write_methods != (request_bodies_path is not None):
        print("error: --allow-write-methods and --request-bodies must be supplied together", file=sys.stderr)
        return 1
    request_bodies = None
    if request_bodies_path is not None:
        try:
            request_bodies = load_request_bodies(Path(request_bodies_path).expanduser().resolve())
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    if bool(role_header_options) != (access_rules_path is not None):
        print("error: --role-header and --access-rules must be supplied together", file=sys.stderr)
        return 1
    role_headers: dict[str, dict[str, str]] = {}
    for option in role_header_options or []:
        role, separator, header = option.partition("=")
        if separator and role.strip() and not header:
            role_headers.setdefault(role.strip(), {})
            continue
        name, header_separator, value = header.partition(":")
        if not separator or not header_separator or not role.strip() or not name.strip():
            print("error: each --role-header must use 'role=Name: value' format", file=sys.stderr)
            return 1
        role = role.strip()
        name = name.strip()
        if name.lower() in {existing.lower() for existing in role_headers.get(role, {})}:
            print(f"error: duplicate header for role {role!r}", file=sys.stderr)
            return 1
        role_headers.setdefault(role, {})[name] = value.strip()
    access_rules = None
    if access_rules_path is not None:
        try:
            access_rules = load_access_rules(Path(access_rules_path).expanduser().resolve())
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    spec_endpoints: list[dict] = []
    if openapi_spec is not None:
        try:
            spec_endpoints = load_openapi_endpoints(
                Path(openapi_spec).expanduser().resolve(),
                include_write_methods=allow_write_methods,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    try:
        evidence = load_evidence(repo)
    except FileNotFoundError as exc:
        if openapi_spec is None and not crawl:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        endpoints = spec_endpoints
    except (IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    else:
        static_endpoints = evidence["repository"].get("api_endpoints", {}).get("endpoints", [])
        endpoints = merge_endpoints(static_endpoints, spec_endpoints)
    headers: dict[str, str] = {}
    for option in header_options or []:
        name, separator, value = option.partition(":")
        if not separator or not name.strip():
            print("error: each --header must use 'Name: value' format", file=sys.stderr)
            return 1
        name = name.strip()
        if name.lower() in {key.lower() for key in headers}:
            print(f"error: duplicate --header name {name!r}", file=sys.stderr)
            return 1
        headers[name] = value.strip()
    nuclei_import = None
    if nuclei_report_path is not None:
        try:
            nuclei_import = import_nuclei_jsonl(
                Path(nuclei_report_path).expanduser().resolve(), base_url
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    try:
        result = run_dast(
            endpoints,
            base_url,
            timeout=timeout,
            headers=headers,
            crawl=crawl,
            render_javascript=render_javascript,
            max_pages=max_pages,
            max_depth=max_depth,
            allow_write_methods=allow_write_methods,
            request_bodies=request_bodies,
            role_headers=role_headers or None,
            access_rules=access_rules,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if nuclei_import is not None:
        result["findings"].extend(nuclei_import["findings"])
        result["template_report"] = nuclei_import["summary"]
    if run_template_checks:
        template_scan = run_dynamic_template_scan(base_url, timeout=template_scan_timeout)
        result["findings"].extend(template_scan.get("findings", []))
        result["template_scan"] = template_scan.get("summary", {
            "checked": False,
            "reason": template_scan.get("reason"),
            "findings_imported": 0,
            "out_of_scope_ignored": 0,
        })
    if output_format == "sarif":
        output = save_dast_sarif(result, repo, Path(output_path) if output_path else None)
    else:
        output = save_dast(result, repo, output_path=Path(output_path) if output_path else None)
    print(f"DAST results saved to {output}")
    if result.get("template_report"):
        imported = result["template_report"]
        print(
            "Imported {} in-scope template finding(s); ignored {} out-of-scope result(s).".format(
                imported["findings_imported"], imported["out_of_scope_ignored"]
            )
        )
    if result.get("template_scan"):
        template_summary = result["template_scan"]
        if template_summary.get("checked"):
            print(f"Extended HTTP checks imported {template_summary.get('findings_imported', 0)} in-scope finding(s).")
        else:
            print(f"Extended HTTP checks were not completed: {template_summary.get('reason') or 'unknown error'}.")
    if result["truncated"]:
        print("Route coverage capped at 200 endpoints.")
    if result.get("crawl", {}).get("enabled"):
        crawl_mode = "JavaScript-rendered" if result["crawl"].get("javascript_rendering") else "same-origin HTML"
        print(f"Crawled {result['crawl']['pages_visited']} {crawl_mode} page(s).")
        if result["crawl"]["truncated"]:
            print("Crawl stopped at a configured page, link, or browser-request limit.")
        if result["crawl"].get("browser_requests_truncated"):
            print("Rendered browser request limit reached.")
        if result["crawl"].get("state_changing_links_skipped"):
            print(f"Did not follow {len(result['crawl']['state_changing_links_skipped'])} link(s) that look like sign-out or delete actions.")
        if result["crawl"].get("response_truncations"):
            print(f"{result['crawl']['response_truncations']} page response(s) were capped at 64 KiB.")
    if not result["results"]:
        print("No concrete routes were found. Run `aletheore scan`, provide an OpenAPI spec, or enable `--crawl`.")
        return 1 if run_template_checks and not result.get("template_scan", {}).get("checked") else 0
    route_count = result.get("routes_considered", len(result["results"]))
    skipped_routes = result.get("routes_skipped", 0)
    print(f"Checked {route_count} route(s); {skipped_routes} skipped; {len(result['findings'])} observations.")
    print(
        f"Requests attempted: {result.get('requests_attempted', 0)}; query probes: "
        f"{result.get('query_probes_attempted', 0)}/{result.get('query_probes_planned', 0)}; "
        f"active checks skipped after missing-method responses: "
        f"{result.get('active_check_routes_skipped', 0)}; response truncations: "
        f"{result.get('response_truncations', 0)}."
    )
    if result.get("write_methods_enabled"):
        print(
            f"Explicit write probes: {result.get('write_operations_probed', 0)} operation(s), "
            f"{result.get('write_request_count', 0)} request(s)."
        )
        if result.get("body_fields_unprobed", 0):
            print(
                f"Request body probe limit left {result['body_fields_unprobed']} field(s) untested; "
                "review the endpoint result for affected routes."
            )
    if result.get("authorization_rules_checked"):
        print(
            f"Authorization checks: {result['authorization_rules_checked']} rule(s), "
            f"{result.get('authorization_role_requests', 0)} role request(s)."
        )
    for finding in result["findings"]:
        location = f"{finding.get('method') or 'GET'} {finding.get('path') or '/'}"
        print(f"[{finding['severity'].upper()}] {location}: {finding['message']}")
    errors = sum(bool(entry.get("error")) for entry in result["results"])
    if errors:
        print(f"{errors} route(s) could not be reached.")
    if run_template_checks and not result.get("template_scan", {}).get("checked"):
        return 1
    return 0


def _healthcheck_summary(
    result: dict, checked: int, healthy: int, unhealthy: int, unreachable: int, skipped: int = 0
) -> dict:
    return {
        "base_url": result["base_url"],
        "checked_at": result["checked_at"],
        "results": result["results"],
        "summary": {
            "checked": checked,
            "healthy": healthy,
            "unhealthy": unhealthy,
            "unreachable": unreachable,
            "skipped": skipped,
        },
    }


def _healthcheck(repo_path: str, base_url: str, as_json: bool = False) -> int:
    repo = Path(repo_path).resolve()
    try:
        evidence = load_evidence(repo)
    except (FileNotFoundError, IncompatibleEvidenceVersionError, MalformedEvidenceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    endpoints = evidence["repository"].get("api_endpoints", {}).get("endpoints", [])
    try:
        result = run_healthcheck(endpoints, base_url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    save_healthcheck(result, repo)

    if not endpoints:
        if as_json:
            print(json.dumps(_healthcheck_summary(result, 0, 0, 0, 0, sum(1 for e in result['results'] if e.get('skipped'))), indent=2))
        else:
            print(
                "No API endpoints are mapped in .aletheore/air.json, so there is nothing to check. "
                "Run `aletheore scan` on a repo that defines HTTP routes first."
            )
        return 0

    checked = 0
    healthy = 0
    unhealthy = 0
    unreachable = 0
    skipped = 0
    for entry in result["results"]:
        method = entry.get("method") or "?"
        if entry.get("skipped"):
            skipped += 1
            if not as_json:
                print(f"{method:6} {entry['path']:40} SKIPPED ({entry['reason']})")
            continue
        checked += 1
        note = f" ({entry['note']})" if entry.get("note") else ""
        if not entry["reachable"]:
            unreachable += 1
            status = f"UNREACHABLE: {entry.get('error') or 'no response'}"
        elif entry.get("healthy", is_healthy_status(entry["status_code"])):
            healthy += 1
            status = str(entry["status_code"])
        else:
            unhealthy += 1
            status = f"{entry['status_code']} UNHEALTHY: responded {entry['status_code']}"
        if not as_json:
            print(f"{method:6} {entry['path']:40} {status} {entry['latency_ms']}ms{note}")

    if as_json:
        print(json.dumps(_healthcheck_summary(result, checked, healthy, unhealthy, unreachable, skipped), indent=2))
    elif not checked:
        print("\nNo concrete endpoints to check (every mapped endpoint is an unresolved routing indirection).")
    else:
        print(f"\n{healthy} of {checked} endpoint(s) healthy (2xx or 3xx).")
        if unhealthy:
            print(f"{unhealthy} responded with an error status (4xx or 5xx).")
        if unreachable:
            print(f"{unreachable} unreachable (no HTTP response).")
    if not checked:
        return 0
    return 0 if healthy == checked else 1


def _mcp(repo_path: str, forced_agent: str | None = None, watch: bool = True, profile: str = "full") -> int:
    from aletheore.mcp_server import build_server

    repo = Path(repo_path).resolve()
    answer_adapter = None
    if forced_agent is not None:
        try:
            answer_adapter = select_adapter(
                KNOWN_ADAPTERS, forced_name=forced_agent, interactive=False
            )
        except (NoAdapterAvailableError, AmbiguousAdapterError) as exc:
            _stderr_console.print(_markup('[bold red]error:[/bold red] {}', exc))
            return 1
    # Watching is on by default: the server is the long-lived process an agent
    # drives, so it is where stale evidence hurts and where the watcher's
    # lifetime is obvious (it ends with the server). Announced on stderr by
    # build_server, and switched off by --no-watch or ALETHEORE_MCP_WATCH=0.
    server = build_server(
        repo,
        answer_adapter=answer_adapter,
        watch=watch and not watching_disabled_by_env(),
        profile=profile,
    )
    # stderr, never stdout - an MCP client treats this process's stdout as the
    # JSON-RPC channel from the moment it starts, so anything written there
    # that isn't a protocol message would corrupt the stream.
    print(
        "MCP server ready, waiting for a client on stdio "
        "(this process produces no further output until one connects)",
        file=sys.stderr,
    )
    server.run(transport="stdio")
    return 0


def _aletheore_command() -> str:
    # A bare "aletheore" only resolves if the launching process inherits the
    # same PATH the install happened under - true for a terminal-launched
    # coding tool, false for most GUI-launched ones (they don't source
    # .zshrc/.bashrc, so a pip-installed-in-a-venv or pipx-installed
    # aletheore silently isn't on PATH from the tool's point of view, and
    # the MCP server fails to start with no explanation). Writing the
    # already-resolved absolute path removes that dependency entirely.
    #
    # Prefer the console script sitting next to *this exact* interpreter
    # (sys.executable) over a bare shutil.which() PATH search: which()
    # returns whatever "aletheore" resolves to on the current PATH, which
    # can be a different install than the one actually running this
    # command right now (e.g. this venv's binary invoked by absolute path
    # without activating the venv first, while some other aletheore sits
    # earlier on PATH) - sys.executable is never ambiguous like that.
    # Falls back to a PATH search, then the bare name, only if neither
    # resolves - preserving today's behavior rather than writing something
    # obviously broken.
    # Windows console scripts are aletheore.exe (in Scripts/), never a bare "aletheore".
    parent = Path(sys.executable).parent
    directories = [parent, parent / "Scripts"] if sys.platform == "win32" else [parent]
    names = ("aletheore.exe", "aletheore") if sys.platform == "win32" else ("aletheore", "aletheore.exe")
    for directory in directories:
        for name in names:
            sibling = directory / name
            if sibling.is_file():
                return str(sibling)
    return shutil.which("aletheore") or "aletheore"


def _stdio_entry(repo_path: Path, include_type: bool) -> dict:
    entry: dict = {"command": _aletheore_command(), "args": ["mcp", str(repo_path)]}
    if include_type:
        entry = {"type": "stdio", **entry}
    return entry


def _opencode_entry(repo_path: Path) -> dict:
    return {"type": "local", "command": [_aletheore_command(), "mcp", str(repo_path)], "enabled": True}


_MCP_CLIENT_CONFIGS: dict[str, tuple[str, str, Callable[[Path], dict]]] = {
    "claude-code": (".mcp.json", "mcpServers", lambda p: _stdio_entry(p, include_type=True)),
    "cursor": (".cursor/mcp.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    "vscode": (".vscode/mcp.json", "servers", lambda p: _stdio_entry(p, include_type=True)),
    "kiro": (".kiro/settings/mcp.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    "opencode": ("opencode.json", "mcp", _opencode_entry),
    # Verified against Google's own docs (antigravity.google/docs/ide/mcp/):
    # workspace-local config lives at .agents/mcp_config.json under
    # "mcpServers", entries shaped {"command", "args"} with no "type" field -
    # identical shape to Cursor's entry, just a different path.
    "antigravity": (".agents/mcp_config.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against Roo Code's own docs ("Using MCP in Roo Code",
    # docs.roocode.com): project-level MCP config lives at .roo/mcp.json
    # under "mcpServers", with stdio entries shaped {"command", "args"} -
    # same shape as Cursor's entry.
    "roo": (".roo/mcp.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against Zed's own docs (zed.dev/docs/ai/mcp and
    # zed.dev/docs/configuring-zed#project-settings): project-level settings
    # live at .zed/settings.json and read local MCP servers under
    # "context_servers" with {"command", "args"} (no "type" field).
    "zed": (".zed/settings.json", "context_servers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against Gemini CLI's own docs (geminicli.com/docs/tools/mcp-server):
    # project config lives at .gemini/settings.json under "mcpServers", entries
    # shaped {"command", "args"} with no "type" field. The same file holds Gemini
    # CLI's other settings, which the merge in _write_json_mcp_client_config keeps.
    "gemini-cli": (".gemini/settings.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against Qwen Code's docs (qwenlm.github.io/qwen-code-docs/en/users/features/mcp/):
    # project settings live at .qwen/settings.json under "mcpServers" with stdio
    # entries shaped {"command", "args"} (no "type" field), matching Gemini CLI.
    "qwen-code": (".qwen/settings.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against JetBrains Junie's own docs
    # (https://junie.jetbrains.com/docs/junie-cli-mcp-configuration.html):
    # project-level MCP config lives at .junie/mcp/mcp.json under "mcpServers",
    # with stdio entries shaped {"command", "args"} (no "type" field) - same
    # shape as Cursor's entry.
    "junie": (".junie/mcp/mcp.json", "mcpServers", lambda p: _stdio_entry(p, include_type=False)),
    # Verified against Kilo Code's own docs
    # (kilo.ai/docs/features/mcp/using-mcp-in-kilo-code): project config lives
    # at .kilo/kilo.json (or root kilo.json if it already exists) under "mcp",
    # with local entries shaped {"type": "local", "command": [...], "enabled": true}
    # - the same shape as opencode.
    "kilo-code": (".kilo/kilo.json", "mcp", _opencode_entry),
}


def _claude_desktop_config_path() -> Path | None:
    """Claude Desktop's MCP config, verified against Anthropic's own
    quickstart docs (modelcontextprotocol.io/quickstart/user) - unlike
    every other target, it's a single global file, not scoped under the
    repo being installed into. Desktop ships for macOS and Windows only
    (no Linux build exists), so this returns None there rather than
    guessing at a path nothing documents - same discipline already
    applied to PyCharm's config below.
    """
    if sys.platform == "darwin":
        return user_home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if sys.platform == "win32":
        # The Microsoft Store (MSIX) build keeps its config in a virtualised
        # AppData under Packages/, not in %APPDATA%.
        local = os.environ.get("LOCALAPPDATA")
        if local:
            for packaged in sorted((Path(local) / "Packages").glob("Claude_*")):
                candidate = packaged / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
                if candidate.parent.is_dir():
                    return candidate
        appdata = os.environ.get("APPDATA")
        return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
    return None


def _windsurf_config_path() -> Path | None:
    """Windsurf's Cascade MCP config, verified against Windsurf's own docs
    (docs.devin.ai/windsurf/plugins/cascade/mcp#mcp_config-json) - like
    Claude Desktop, it's a single user-level global file, not scoped under
    the repo being installed into. Docs specify ~/.config/devin/mcp_config.json
    (or $XDG_CONFIG_HOME/devin/mcp_config.json) on macOS and Linux, and
    %APPDATA%/devin/mcp_config.json on Windows; returns None on any other
    platform or if APPDATA is unset on Windows.
    """
    if sys.platform in ("darwin", "linux"):
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else user_home() / ".config"
        return base / "devin" / "mcp_config.json"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return Path(appdata) / "devin" / "mcp_config.json" if appdata else None
    return None


def _global_mcp_server_name(repo_path: Path) -> str:
    digest = hashlib.sha256(str(repo_path.resolve()).encode("utf-8")).hexdigest()[:16]
    return f"aletheore-{repo_path.name}-{digest}"


def _claude_desktop_server_name(repo_path: Path) -> str:
    """A key for this repo's entry in Claude Desktop's one global,
    shared-across-every-project config file.

    Real gap found via audit: keying purely by `repo_path.name` (e.g.
    "aletheore-backend") still collides for two different repos that
    happen to share a directory basename - a common real pattern
    (`~/work/client-a/backend` and `~/work/client-b/backend`), which is
    exactly the class of silent-overwrite bug this keying scheme was
    written to prevent, just not fully closed. A short hash of the full
    resolved path guarantees uniqueness regardless of basename, same
    convention search_index.py's own per-repo cache key already uses.
    """
    return _global_mcp_server_name(repo_path)


_GLOBAL_MCP_CLIENTS: dict[str, tuple[str, Callable[[], Path | None], str]] = {
    "claude-desktop": (
        "Claude Desktop",
        _claude_desktop_config_path,
        "Claude Desktop is only available on macOS and Windows",
    ),
    "windsurf": (
        "Windsurf",
        _windsurf_config_path,
        "Windsurf's MCP config path is only documented for macOS, Linux, and Windows",
    ),
}


def _config_path_escapes_repo(config_path: Path, repo_path: Path) -> bool:
    """True if config_path - once any symlinked component along it (the
    file itself, or an intermediate directory like .cursor/.vscode/.kiro)
    is resolved - would land outside repo_path.

    Real bug this closes: `mcp-install` is commonly run against a freshly
    cloned or downloaded repository, which is attacker-controlled input
    the same way a scanned repo's source is everywhere else in this
    codebase (see the SSRF/sandboxing hardening history) - but the write
    path here (`config_path.exists()`/`.write_text()`) followed a symlink
    transparently, both for the config file itself and for any parent
    directory in its path. A malicious repo shipping `.mcp.json` (or
    `.cursor`, `.vscode`, `.kiro/settings`) as a symlink to an arbitrary
    path outside the repo had that target silently overwritten - not
    merely a file inside the scanned repo, any file the OS user running
    this command can write to (a shell rc file, another project's real
    config, anything). Path.resolve() with a nonexistent final segment
    still resolves every existing parent component, which is exactly the
    case that matters: the config file usually doesn't exist yet, but a
    symlinked *directory* component already does.
    """
    try:
        resolved = config_path.resolve()
    except OSError:
        return True
    return not resolved.is_relative_to(repo_path)


def _write_config_file_no_symlink_follow(config_path: Path, content: str) -> None:
    _write_bytes_no_symlink_follow(config_path, content.encode("utf-8"))


def _write_bytes_no_symlink_follow(config_path: Path, data: bytes) -> None:
    """Writes content to config_path's leaf file without ever following a
    symlink there, closing the TOCTOU gap _config_path_escapes_repo's
    separate resolve()-then-check-then-write shape leaves open: a plain
    `write_text()` call, made afterwards, still follows a symlink
    transparently if one was put in place (or swapped in) between the
    check and this call. O_NOFOLLOW makes the open() syscall itself fail
    atomically when the leaf is a symlink, rather than resolving and
    checking as two separate steps with a real (if narrow, for a local,
    single-user CLI run) window between them.

    Deliberately narrower than a fully race-proof write: an intermediate
    *directory* component (.cursor/.vscode/.kiro) swapped for a symlink
    in that same window is still followed by the mkdir(parents=True)/open
    calls below - closing that too needs walking and O_NOFOLLOW-checking
    every parent component individually, which _config_path_escapes_repo
    already does for the common case (a symlinked directory that exists
    at scan time, the actual malicious-repo shape found and fixed here).

    O_NOFOLLOW is POSIX-only - os doesn't define it on Windows, where this
    CLI also runs (claude-desktop is a supported target there). `getattr`
    with a 0 fallback means the flag simply has no effect on a platform
    that lacks it, falling back to the pre-existing follow-symlink
    behavior rather than crashing with AttributeError on every write.
    """
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    if not no_follow and config_path.is_symlink():
        # Windows has no O_NOFOLLOW; refuse a symlinked leaf explicitly instead.
        raise OSError("refusing to write through a symlink")
    fd = os.open(str(config_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | no_follow, 0o644)
    # Bytes, so the line endings and BOM the caller chose are written exactly (no per-platform translation).
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _read_config_text(config_path: Path) -> tuple[str, str, str]:
    """(text, newline, bom) of an existing config file. The text is decoded without its BOM and normalised to
    "\n"; newline is "\r\n" when the file used CRLF and bom is "\ufeff" when it started with one, so a rewrite
    keeps both."""
    raw = config_path.read_bytes()
    text = raw.decode("utf-8-sig")
    bom = "\ufeff" if raw.startswith(b"\xef\xbb\xbf") else ""
    return text.replace("\r\n", "\n"), ("\r\n" if b"\r\n" in raw else "\n"), bom


def _loads_jsonc(text: str) -> object:
    """json.loads that also accepts // and /* */ comments and trailing commas,
    which VS Code and opencode configs routinely contain. Comments are not
    preserved when the file is written back."""
    out: list[str] = []
    i, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(_strip_trailing_commas("".join(out)))


def _strip_trailing_commas(text: str) -> str:
    """Remove a trailing comma before `}` or `]`, but only outside string
    literals - a blind regex over the whole text would also strip a comma
    that happens to appear inside a string value immediately before one of
    those characters (e.g. a glob pattern like "*.{js,}"), corrupting it.
    `text` has already had comments stripped, so no comment-skipping is
    needed here, just the same in_str tracking."""
    out: list[str] = []
    i, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == ",":
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _write_json_mcp_client_config(
    config_path: Path,
    top_level_key: str,
    entry: dict,
    *,
    server_name: str = "aletheore",
    repo_path: Path | None = None,
) -> tuple[str, bool]:
    """Returns (message, security_skip) - security_skip is True only for the
    symlink-escapes-the-repo case, never for an ordinary skip (bad existing
    JSON, wrong shape, ...), so a caller can tell "this needs attention
    because something tried to write outside the repo" apart from "this
    file just wasn't in a shape we could merge into"."""
    # repo_path is None for claude-desktop's target: that config file is
    # deliberately global (shared across every project on this machine,
    # not under any one repo), so there's no repo boundary to check -
    # every other target writes a per-repo path and must pass repo_path.
    if repo_path is not None and _config_path_escapes_repo(config_path, repo_path):
        return f"skipped (path escapes the repo via a symlink): {config_path}", True
    newline = "\n"
    bom = ""
    if config_path.exists():
        try:
            existing_text, newline, bom = _read_config_text(config_path)
            data = _loads_jsonc(existing_text)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            # RecursionError: a pathologically nested file overflows json's parser; treat it as unparseable.
            return f"skipped (existing file is not valid JSON): {config_path}", False
        if not isinstance(data, dict):
            return f"skipped (existing file's top level is not a JSON object): {config_path}", False
        try:
            json.loads(existing_text)
        except json.JSONDecodeError:
            # Parses only as JSONC: rewriting it as strict JSON would silently
            # delete the user's comments, so leave the file alone and show the
            # exact entry to paste instead.
            snippet = json.dumps({top_level_key: {server_name: entry}}, indent=2)
            return (
                f"skipped (existing file has comments or trailing commas that rewriting would destroy): "
                f"{config_path}\n  Add this entry yourself, merging into the existing \"{top_level_key}\" object:\n"
                + "\n".join(f"    {line}" for line in snippet.splitlines())
            ), False
    else:
        data = {}

    servers = data.get(top_level_key, {})
    if not isinstance(servers, dict):
        return f"skipped (existing '{top_level_key}' is not a JSON object): {config_path}", False

    already_present = server_name in servers
    servers[server_name] = entry
    data[top_level_key] = servers

    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = bom + (json.dumps(data, indent=2) + "\n").replace("\n", newline)
    if repo_path is not None:
        try:
            _write_config_file_no_symlink_follow(config_path, content)
        except OSError:
            return f"skipped (path escapes the repo via a symlink): {config_path}", True
    else:
        # claude-desktop's global config has no repo boundary to enforce -
        # a symlink here is the user's own, legitimate choice (e.g.
        # dotfiles synced through a symlinked config directory), not
        # attacker-controlled repo content, so it's followed as before.
        with open(config_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
    return f"{'updated' if already_present else 'wrote'} {config_path}", False


def _toml_has_comment(text: str) -> bool:
    """True when the TOML text has a real comment: a `#` outside any string (so "#fff" or a URL fragment in a
    value does not count). Follows TOML's string forms: basic "..." and multi-line \"\"\"...\"\"\" (both honour
    backslash escapes, so an escaped quote does not close them) and literal '...' / '''...''' (no escapes)."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            return True
        if c in "\"'":
            multi = text.startswith(c * 3, i)
            delimiter = c * 3 if multi else c
            i += len(delimiter)
            while i < n:
                if c == '"' and text[i] == "\\":
                    i += 2
                    continue
                if text.startswith(delimiter, i):
                    i += len(delimiter)
                    break
                if not multi and text[i] == "\n":
                    break  # an unterminated single-line string ends at the line
                i += 1
        else:
            i += 1
    return False


def _write_toml_mcp_client_config(
    config_path: Path, top_level_key: str, entry: dict, *, repo_path: Path | None = None
) -> tuple[str, bool]:
    """Returns (message, security_skip) - see _write_json_mcp_client_config's
    docstring."""
    if repo_path is not None and _config_path_escapes_repo(config_path, repo_path):
        return f"skipped (path escapes the repo via a symlink): {config_path}", True
    newline = "\n"
    bom = ""
    if config_path.exists():
        try:
            toml_text, newline, bom = _read_config_text(config_path)
            data = tomllib.loads(toml_text)
        except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
            return f"skipped (existing file is not valid TOML): {config_path}", False
        if not isinstance(data, dict):
            return f"skipped (existing file's top level is not a TOML table): {config_path}", False
    else:
        data = {}

    servers = data.get(top_level_key, {})
    if not isinstance(servers, dict):
        return f"skipped (existing '{top_level_key}' is not a TOML table): {config_path}", False

    already_present = "aletheore" in servers
    servers["aletheore"] = entry
    data[top_level_key] = servers

    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = bom + tomli_w.dumps(data).replace("\n", newline)
    if config_path.exists():
        original = config_path.read_bytes()  # bytes: the backup must be exact, CRLF and BOM included
        if _toml_has_comment(original.decode("utf-8", errors="replace")):
            console.print(
                _markup('[yellow]Warning:[/yellow] {} has comments; rewriting it as TOML does not preserve them. The original is kept next to it as {}.bak.', config_path, config_path.name)
            )
        backup_path = config_path.with_name(config_path.name + ".bak")
        try:
            if repo_path is not None:
                # One atomic O_NOFOLLOW open, same as the config itself: a check followed by a write would
                # leave a window for a symlink to be swapped in.
                _write_bytes_no_symlink_follow(backup_path, original)
            else:
                backup_path.write_bytes(original)
        except OSError:
            return f"skipped (could not write a backup, so the file was left untouched): {config_path}", False
    if repo_path is not None:
        try:
            _write_config_file_no_symlink_follow(config_path, content)
        except OSError:
            return f"skipped (path escapes the repo via a symlink): {config_path}", True
    else:
        with open(config_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
    return f"{'updated' if already_present else 'wrote'} {config_path}", False


def _kilo_code_config_path(repo_path: Path) -> Path:
    root_config = repo_path / "kilo.json"
    if root_config.exists() or root_config.is_symlink():
        return root_config
    return repo_path / ".kilo" / "kilo.json"


def _kilo_code_jsonc_path(repo_path: Path) -> Path | None:
    for candidate in (repo_path / ".kilo" / "kilo.jsonc", repo_path / "kilo.jsonc"):
        if candidate.exists() or candidate.is_symlink():
            return candidate
    return None


def _mcp_target_path(target: str, repo_path: Path) -> Path | None:
    if target == "codex-cli":
        return repo_path / ".codex" / "config.toml"
    if target == "kilo-code":
        return _kilo_code_config_path(repo_path)
    if target in _GLOBAL_MCP_CLIENTS:
        return _GLOBAL_MCP_CLIENTS[target][1]()
    return repo_path / _MCP_CLIENT_CONFIGS[target][0]


def _format_mcp_target_line(target: str, target_path: Path) -> str:
    suffix = "   (machine-global: shared by every project)" if target in _GLOBAL_MCP_CLIENTS else ""
    return f"  {target_path}{suffix}"


def _plan_mcp_target(target: str, repo_path: Path) -> tuple[Path | None, str, str | None]:
    """Return (config_path, action_summary, entry_preview) without writing anything."""
    if target == "codex-cli":
        config_path = repo_path / ".codex" / "config.toml"
        entry = {"command": _aletheore_command(), "args": ["mcp", str(repo_path)]}
        preview = tomli_w.dumps({"mcp_servers": {"aletheore": entry}}).strip()
        if _config_path_escapes_repo(config_path, repo_path):
            return config_path, "would skip (path escapes the repo via a symlink)", None
        if not config_path.exists():
            return config_path, "would create", preview
        try:
            toml_text, _, _ = _read_config_text(config_path)
            data = tomllib.loads(toml_text)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            return config_path, "would skip (existing file is not valid TOML)", None
        if not isinstance(data, dict):
            return config_path, "would skip (existing file's top level is not a TOML table)", None
        servers = data.get("mcp_servers", {})
        if not isinstance(servers, dict):
            return config_path, "would skip (existing 'mcp_servers' is not a TOML table)", None
        if servers.get("aletheore") == entry:
            return config_path, "unchanged (entry already present)", None
        if "aletheore" in servers:
            return config_path, "would merge (update existing entry)", preview
        return config_path, "would merge into existing file", preview

    if target in _GLOBAL_MCP_CLIENTS:
        _, path_getter, unsupported_reason = _GLOBAL_MCP_CLIENTS[target]
        config_path = path_getter()
        if config_path is None:
            return None, f"would skip ({unsupported_reason})", None
        top_level_key = "mcpServers"
        server_name = _global_mcp_server_name(repo_path)
        entry = _stdio_entry(repo_path, include_type=False)
        boundary = None
    else:
        relative_path, top_level_key, entry_builder = _MCP_CLIENT_CONFIGS[target]
        config_path = _kilo_code_config_path(repo_path) if target == "kilo-code" else repo_path / relative_path
        server_name = "aletheore"
        entry = entry_builder(repo_path)
        boundary = repo_path

    preview = json.dumps({top_level_key: {server_name: entry}}, indent=2)
    if target == "kilo-code" and not (config_path.exists() or config_path.is_symlink()):
        jsonc_path = _kilo_code_jsonc_path(repo_path)
        if jsonc_path is not None:
            return jsonc_path, "would skip (existing file is JSONC and rewriting would destroy comments or trailing commas)", preview
    if boundary is not None and _config_path_escapes_repo(config_path, boundary):
        return config_path, "would skip (path escapes the repo via a symlink)", None
    if not config_path.exists():
        return config_path, "would create", preview
    try:
        existing_text, _, _ = _read_config_text(config_path)
        data = _loads_jsonc(existing_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return config_path, "would skip (existing file is not valid JSON)", None
    if not isinstance(data, dict):
        return config_path, "would skip (existing file's top level is not a JSON object)", None
    try:
        json.loads(existing_text)
    except json.JSONDecodeError:
        return config_path, "would skip (existing file has comments or trailing commas)", preview
    servers = data.get(top_level_key, {})
    if not isinstance(servers, dict):
        return config_path, f"would skip (existing '{top_level_key}' is not a JSON object)", None
    if servers.get(server_name) == entry:
        return config_path, "unchanged (entry already present)", None
    if server_name in servers:
        return config_path, "would merge (update existing entry)", preview
    return config_path, "would merge into existing file", preview


def _mcp_install(path: str, targets: list[str], yes: bool = False, dry_run: bool = False) -> int:
    from aletheore import ui

    repo_path = Path(path).resolve()
    all_targets = [*_MCP_CLIENT_CONFIGS.keys(), "codex-cli", *_GLOBAL_MCP_CLIENTS.keys()]
    selected = targets or all_targets
    unknown = [target for target in selected if target not in all_targets]
    if unknown:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] unknown target(s): {}. Valid targets: {}', ', '.join(unknown), ', '.join(all_targets))
        )
        return 1

    if dry_run:
        console.print("Dry run (no files written):", markup=False)
        for target in selected:
            target_path, action, preview = _plan_mcp_target(target, repo_path)
            if target_path is None:
                console.print(f"  {target}: {action}", markup=False, soft_wrap=True)
            else:
                suffix = "   (machine-global: shared by every project)" if target in _GLOBAL_MCP_CLIENTS else ""
                console.print(f"  {target}: {action} {target_path}{suffix}", markup=False, soft_wrap=True)
            if preview is not None:
                for line in preview.splitlines():
                    console.print(f"    {line}", markup=False, soft_wrap=True)
        return 0

    if not targets and not yes and ui.is_interactive():
        console.print("This will write MCP client config to:", markup=False)
        for target in selected:
            target_path = _mcp_target_path(target, repo_path)
            if target_path is None:
                continue
            console.print(_format_mcp_target_line(target, target_path), markup=False, soft_wrap=True)
        try:
            answer = input("Write these? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            console.print("Cancelled. Pass --target to choose clients, or --yes to skip this question.")
            return 1

    # Real audit finding: a target skipped because its config path escapes
    # the repo via a symlink (the exact attacker-controlled-repo case
    # _config_path_escapes_repo exists for) printed a warning but still
    # exited 0. Any target that was requested but not written now fails the
    # run; the one exception is Claude Desktop being unavailable on this OS
    # when nobody asked for it by name (the default all-targets run).
    any_security_skip = False
    written: set[str] = set()
    failed: list[str] = []
    for target in selected:
        config_path = None
        try:
            if target == "codex-cli":
                config_path = repo_path / ".codex" / "config.toml"
                entry = {"command": _aletheore_command(), "args": ["mcp", str(repo_path)]}
                message, security_skip = _write_toml_mcp_client_config(
                    config_path, "mcp_servers", entry, repo_path=repo_path
                )
            elif target in _GLOBAL_MCP_CLIENTS:
                _, path_getter, unsupported_reason = _GLOBAL_MCP_CLIENTS[target]
                config_path = path_getter()
                if config_path is None:
                    message, security_skip = f"skipped ({unsupported_reason})", False
                else:
                    entry = _stdio_entry(repo_path, include_type=False)
                    # Global file shared across every project on this machine -
                    # unlike every other target's per-repo file, keying this
                    # entry as plain "aletheore" would mean installing for a
                    # second repo silently overwrites the first repo's entry
                    # under the same key. See _global_mcp_server_name.
                    message, security_skip = _write_json_mcp_client_config(
                        config_path, "mcpServers", entry,
                        server_name=_global_mcp_server_name(repo_path),
                    )
            else:
                relative_path, top_level_key, entry_builder = _MCP_CLIENT_CONFIGS[target]
                config_path = _kilo_code_config_path(repo_path) if target == "kilo-code" else repo_path / relative_path
                entry = entry_builder(repo_path)
                if (
                    target == "kilo-code"
                    and not (config_path.exists() or config_path.is_symlink())
                    and (jsonc_path := _kilo_code_jsonc_path(repo_path)) is not None
                ):
                    snippet = json.dumps({top_level_key: {"aletheore": entry}}, indent=2)
                    message, security_skip = (
                        f"skipped (existing file is JSONC and rewriting would destroy comments or trailing commas): "
                        f"{jsonc_path}\n  Add this entry yourself, merging into the existing \"{top_level_key}\" object:\n"
                        + "\n".join(f"    {line}" for line in snippet.splitlines())
                    ), False
                else:
                    message, security_skip = _write_json_mcp_client_config(
                        config_path, top_level_key, entry, repo_path=repo_path
                    )
        except OSError as exc:
            where = f" {config_path}" if config_path is not None else ""
            message, security_skip = f"skipped (could not write{where}: {_os_error_text(exc)})", False
        any_security_skip = any_security_skip or security_skip
        console.print(_markup('[bold green]{}[/bold green]: {}', target, message))
        if message.startswith(("wrote ", "updated ")):
            written.add(target)
        elif not (
            (target in _GLOBAL_MCP_CLIENTS and not targets and _GLOBAL_MCP_CLIENTS[target][1]() is None)
            or (
                target in ("zed", "kilo-code", "gemini-cli")
                and not targets
                and message.startswith((
                    "skipped (existing file has comments",
                    "skipped (existing file is JSONC",
                    "skipped (existing file is not valid JSON",
                ))
            )
        ):
            failed.append(target)

    if not written:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] nothing was written; skipped or failed: {}', ', '.join(failed) or 'none')
        )
        return 1

    console.print(
        "\n[yellow]Note:[/yellow] these files contain absolute paths to this machine's aletheore "
        "and repo. They are not portable - add them to .gitignore rather than committing them "
        "for teammates or other operating systems."
    )
    console.print(
        "\nRestart or reload your coding tool so it picks up the new MCP server - "
        "Aletheore's tools will then be available without running 'aletheore mcp' yourself."
    )
    if "claude-code" in written:
        console.print(
            "\n[bold]Claude Code:[/bold] .mcp.json above is picked up automatically on reload - "
            "no extra step needed. Prefer registering it yourself instead (or want a command to "
            "verify the same server), paste this:"
        )
        # soft_wrap: a copy-pasteable shell command containing a full repo
        # path must not get a real newline inserted at the console width.
        console.print(_markup('  claude mcp add aletheore -- {} mcp {}', _aletheore_command(), repo_path), soft_wrap=True)
        console.print(
            "\n[bold]PyCharm / other JetBrains IDEs:[/bold] not auto-configured - there's no single "
            "stable, documented file format to script against yet. Instead: open Settings | Tools | "
            "AI Assistant | Model Context Protocol, and use \"Import a Claude MCP config\", pointing "
            "at the .mcp.json written above."
        )
    console.print(
        _markup("[bold]vim / Neovim / Emacs / other terminal editors:[/bold] no native MCP client exists in any of them - support depends entirely on whichever AI plugin you have installed (e.g. avante.nvim, codecompanion.nvim). Point that plugin's own MCP config at: aletheore mcp {}", repo_path)
    )
    if "codex-cli" in written:
        console.print(
            "[bold]OpenAI Codex CLI:[/bold] wrote .codex/config.toml, but Codex only reads "
            "project-scoped MCP config for projects it already trusts (in an untrusted project the "
            "server is silently not loaded) - accept Codex's trust prompt for this directory, or "
            "register it for every project instead:"
        )
        console.print(_markup('  codex mcp add aletheore -- {} mcp {}', _aletheore_command(), repo_path), soft_wrap=True)
        console.print(
            "Also note: writing .codex/config.toml reformats it - any hand-written comments are not "
            "preserved; the original is kept as config.toml.bak."
        )
    for target, (display_name, _, _) in _GLOBAL_MCP_CLIENTS.items():
        if target in written:
            console.print(
                _markup('[bold]{}:[/bold] wrote a config shared across every project on this machine, keyed as "{}" so installing for a different repo later won\'t overwrite this one. Fully quit and reopen {} to pick it up - MCP servers only load at startup.', display_name, _global_mcp_server_name(repo_path), display_name)
            )
    if any_security_skip:
        _stderr_console.print(
            "\n[bold red]error:[/bold red] at least one target was skipped because its config path "
            "escapes the repo via a symlink - see the per-target lines above for which one."
        )
        return 1
    if failed:
        _stderr_console.print(
            _markup('\n[bold red]error:[/bold red] not configured: {} - see the lines above.', ', '.join(failed))
        )
        return 1
    return 0


def _port_is_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32":
            # On Windows SO_REUSEADDR lets a second socket bind a port that is
            # already in use, so the check would always pass; claim it exclusively.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except (OSError, OverflowError):
            return False


def _watch(repo_path: str, debounce: float) -> int:
    from aletheore.watch import watch as run_watch

    repo = Path(repo_path).resolve()

    def report(message: str) -> None:
        console.print(_markup('[dim]{}[/dim] {}', time.strftime('%H:%M:%S'), message))

    if not (repo / ".aletheore" / "air.json").exists():
        # Nothing to keep current yet: scan once now, otherwise the watcher would sit idle
        # (and the dashboard/MCP/query commands empty) until the first file edit.
        report("no scan found yet; running an initial scan")
        scan_exit_code, _evidence, _path = _scan(str(repo), None, None)
        if scan_exit_code != 0:
            return scan_exit_code

    try:
        run_watch(repo, report, debounce_seconds=debounce)
    except OSError as exc:
        hint = ""
        if getattr(exc, "errno", None) == 28 or "inotify" in str(exc).lower():
            hint = (
                " The OS file-watch limit was reached; raise fs.inotify.max_user_watches "
                "(Linux) or point 'aletheore watch' at a smaller directory."
            )
        _stderr_console.print(_markup('[bold red]error:[/bold red] could not watch {}: {}.{}', repo, exc, hint))
        return 1
    except KeyboardInterrupt:
        # Ctrl-C is how this command is meant to end, so it exits 0 with a
        # word rather than a traceback - the dashboard's own Ctrl-C handling
        # was a bug worth not repeating.
        console.print("stopped")
    return 0


def _offer_scan_before_dashboard(repo: Path) -> bool:
    """The dashboard only shows what a scan wrote, so with no scan it would open empty and say nothing. In a terminal
    offer to scan first; anywhere else say what to run. True when there is now evidence to show."""
    from aletheore import ui

    hint = f"aletheore scan {repo}"
    console.print(_markup('[bold]No scan found for {}.[/bold] The dashboard shows what a scan finds, so it would open empty.', repo))
    if not ui.is_interactive():
        console.print(_markup('Run this first, then open the dashboard again:\n\n  {}\n', hint))
        return False
    try:
        scan_now = typer.confirm("Scan it now?", default=True)
    except EOFError:  # input closed: treated as "no". Ctrl-C (click.Abort) is left to abort as it does at any prompt.
        scan_now = False
    if not scan_now:
        console.print(_markup('Run this when you are ready, then open the dashboard again:\n\n  {}\n', hint))
        return False
    exit_code, _evidence, _evidence_path = _scan(str(repo), None, None)
    return exit_code == 0


def _dashboard(repo_path: str, port: int) -> int:
    from aletheore.dashboard import build_app

    repo = Path(repo_path).resolve()
    host = "127.0.0.1"

    # Checked and reported *before* printing success or opening a browser tab -
    # otherwise a stale process already bound to this port (e.g. a dashboard
    # left running for a different repo) silently answers instead, and a
    # browser reload looks like a normal working dashboard while actually
    # showing a completely unrelated repo's data. Confirmed as a real bug,
    # not hypothetical: this exact sequence was hit against a real stale
    # process on the default port.
    if not 1 <= port <= 65535:
        _stderr_console.print(_markup('[bold red]error:[/bold red] --port must be between 1 and 65535 (got {}).', port))
        return 1
    if not _port_is_available(host, port):
        _stderr_console.print(
            _markup("[bold red]error:[/bold red] port {} is already in use - probably another aletheore dashboard (or something else) is already bound to it.\nPass --port to use a different one, or stop whatever's using {}.", port, port)
        )
        return 1

    if not (repo / ".aletheore" / "air.json").exists():
        if not _offer_scan_before_dashboard(repo):
            return 1

    app = build_app(repo)
    url = f"http://{host}:{port}"
    console.print(_markup('[green]Dashboard running at[/green] {}', url))
    # Opened shortly after the server starts listening, not before - the tab
    # would otherwise race uvicorn's bind and hit connection-refused.
    if os.environ.get("ALETHEORE_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    # A plain uvicorn.run() hung on Ctrl-C for as long as a browser tab was
    # open: the dashboard's /events SSE stream never ends on its own, so
    # uvicorn sat at "Waiting for connections to close" forever and the user
    # had to press Ctrl-C a second time - which force-quits mid-shutdown and
    # printed two tracebacks. Reproduced directly: one SIGINT produced zero
    # tracebacks and never exited.
    #
    # sse_starlette is supposed to handle this itself and does not (see
    # dashboard._sleep_unless_shutting_down for the ContextVar bug in 3.0.3),
    # so the signal is ours. Starlette's own on_shutdown hook is too late -
    # uvicorn waits for connections to close *before* running lifespan
    # shutdown, which is the exact wait being blocked. handle_exit fires at
    # signal time, which is early enough for the stream to notice and end.
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
    original_handle_exit = server.handle_exit

    def handle_exit(sig, frame):  # noqa: ANN001 - matches uvicorn's signature
        app.state.shutdown_event.set()
        original_handle_exit(sig, frame)

    server.handle_exit = handle_exit
    server.run()
    return 0


app = typer.Typer(
    cls=AletheoreGroup,
    name="aletheore",
    help="Evidence-grounded repository audit — a deterministic scanner, MCP server, live "
    "dashboard, and a GitHub Action that posts PR diffs.",
    add_completion=True,
    no_args_is_help=False,
)


def _version_callback(value: bool) -> None:
    if value:
        console.print(_markup('aletheore {}', _installed_version()))
        raise typer.Exit(code=0)


def _run_cli(args: list[str]) -> int:
    """Run one of this CLI's own commands from the menu, exactly as if it had been typed."""
    from typer.main import get_command

    try:
        # Let Typer format its own usage errors and exits. New Typer versions
        # use a separate Click runtime, so external click exception types and
        # context globals are not interchangeable with Typer's.
        get_command(app).main(args=args, prog_name="aletheore", standalone_mode=True)
        return 0
    except click.exceptions.Exit as exc:
        return exc.exit_code
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except click.Abort:
        console.print("Cancelled.")
        return 1
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


def _menu_header() -> Text:
    from aletheore import ui

    header = ui.command_header("", width=console.width, height=console.height)
    header.append("\n")
    version = _installed_version()
    folder = Path.cwd()
    shown = str(folder)
    home = str(user_home())
    if shown == home:
        shown = "~"
    elif shown.startswith(home + os.sep):
        shown = "~" + shown[len(home):]
    reason = ui.broad_directory_reason(folder)
    note = f"   ({reason}, not a project)" if reason else ""
    lead = f"version {version}   folder "
    # A deep path would wrap and push the menu down: keep its tail, which is the part that names the project.
    room = console.width - len(lead) - len(note)
    mark = "…" if ui.supports_unicode(console.file) else "..."
    if len(shown) > room:
        # Keep at least a few characters of the tail; on a terminal too narrow even for that, show only the mark.
        shown = mark + shown[-(room - len(mark)):] if room > len(mark) + 2 else mark
    header.append("\n" + lead + shown, style="dim")
    if note:
        header.append(note, style="bold")
    return header


def _pause() -> None:
    console.print("\n[dim]Press any key to return to the menu[/dim]")
    try:
        click.getchar()
    except (KeyboardInterrupt, EOFError):
        pass


def _clear_screen() -> None:
    """Wipe the visible screen before the menu is drawn again, so earlier output never piles up above a new logo.
    Only in a real interactive terminal: a pipe, a log or a test never gets control codes."""
    from aletheore import ui

    if console.is_terminal and ui.is_interactive():
        console.clear()


def _ask(question: str) -> str:
    """Ask one question on the terminal; an empty answer (or Ctrl-C) means "never mind"."""
    try:
        return typer.prompt(question, default="", show_default=False).strip()
    except (typer.Abort, click.Abort, EOFError):
        return ""


_MAIN_MENU = [
    ("scan", "Scan this folder", "build the evidence, no LLM call"),
    ("query", "Explore the evidence", "see what you can ask about the code"),
    ("audit", "Audit with an agent", "scan, then a grounded written report"),
    ("skills", "Find a Hallbook skill", "search or browse the skills your agent can use"),
    ("council", "Council: a room for you and your agents", "sealed rooms; set up, invite, join, open"),
    ("connect", "Connect your coding agent", "Claude Code, Codex, Cursor, Antigravity, ..."),
    ("dashboard", "Open the dashboard", "a live local view"),
    ("account", "Account", "sign in, sign out, status"),
    ("meter", "Token savings meter", "view measured local savings and estimates"),
    ("commands", "All commands", "every command, grouped by task"),
    ("demo", "Take the guided demo", "scan, query and coding-agent evidence"),
    ("quit", "Quit", ""),
]

# Menu actions use the same CLI entry points: defaults for simple commands, prompts for required input,
# and submenus discovered from Click for command groups. The MCP protocol server opens its usage screen.
_COMMAND_RUNS = {
    "demo": ["demo"],
    "scan": ["scan", "."], "audit": ["audit", "."], "query": ["query"], "dashboard": ["dashboard", "."],
    "init": ["init", "."], "cycles": ["cycles"], "login": ["login"], "logout": ["logout"], "status": ["status"], "doctor": ["doctor"],
    "index": ["index", "."], "watch": ["watch", "."], "coverage-diff": ["coverage-diff", "."],
}
_COMMAND_PROMPTS = {
    "diff": ["Baseline evidence file (old air.json)", "Evidence file to compare (new air.json)"],
    "verify": ["Report to check (path to a markdown file)"],
    "healthcheck": ["Base URL of the running server (for example http://localhost:8000)"],
    "dast": ["Base URL of the application you are authorized to assess"],
    "locate": ["Symbol or definition to find"],
    "usages": ["Symbol to find usages of"],
    "facts": ["File path or function name to show facts for (run `aletheore scan` first)"],
    "explain": ["Symbol to explain (run `aletheore scan` first)"],
    "path": ["Symbol the chain starts at (run `aletheore scan` first)", "Symbol the chain ends at"],
    "neighbors": ["Symbol to expand (run `aletheore scan` first)"],
    "dependents": ["File to find dependents of"],
    "tests-for": ["File to find candidate tests for"],
    "ingest-sarif": ["SARIF 2.1.0 report file (run `aletheore scan` first)"],
    "ingest-traces": ["OTLP trace file (JSON or protobuf) or directory (run `aletheore scan` first)"],
    "runtime-error": ["Repository path (run `aletheore scan` first); the stack trace comes from --file or stdin"],
    "impact": ["File, or FILE:SYMBOL, to trace (run `aletheore scan` first); none with --diff"],
    "cloud-report": ["Redacted cloud posture report file (JSON)"],
}
_COMMAND_HELP = ("mcp", "council", "query-dataflow", "dataflow-edges", "intent", "messaging", "service-graph")


def _click_command(path: list[str]):
    """Return a Click command from the same tree used by the CLI entry point."""
    from typer.main import get_command

    command = get_command(app)
    for part in path:
        children = getattr(command, "commands", None)
        if not children or part not in children:
            return None
        command = children[part]
    return command


def _prompt_and_run(child_path: list[str], child, remembered: dict | None = None) -> bool:
    """Ask for the values a command needs, then run it. False when the person left a required value blank.

    `remembered` holds earlier answers by parameter name; enter on a prompt reuses the remembered one."""
    args, options = [], []
    for parameter in child.params:
        optional_argument = isinstance(parameter, typer.core.TyperArgument) and parameter.default is None
        if not parameter.required and not optional_argument:
            continue
        suffix = " (leave blank for the default)" if not parameter.required else ""
        previous = (remembered or {}).get(parameter.name, "")
        if previous:
            suffix = f" (enter for {previous})"
        answer = _ask(f"{parameter.human_readable_name} for {' '.join(child_path)}{suffix}") or previous
        if remembered is not None and answer:
            remembered[parameter.name] = answer
            if parameter.name == "host":
                remembered.setdefault("me", answer)  # the host handle is who you are for the later steps
        if not answer:
            if parameter.required:
                console.print("[dim]Command cancelled; no value was entered.[/dim]")
                return False
            continue
        if isinstance(parameter, typer.core.TyperOption):
            options.append(f"{parameter.opts[0]}={answer}")
        else:
            args.append(answer)
    separator = ["--"] if any(arg.startswith("-") for arg in args) else []
    _run_cli([*child_path, *options, *separator, *args])
    return True


def _command_group_flow(path: list[str], group, kwargs: dict, pause=None) -> bool:
    """Browse and run every nested command exposed by a Click command group."""
    from aletheore import ui

    children = getattr(group, "commands", {}) or {}
    rows = [
        ui.MenuItem(name, name, (command.help or "").partition("\n")[0])
        for name, command in children.items()
    ]
    rows.append(ui.MenuItem("", "Back"))
    start = 0
    while True:
        _clear_screen()
        heading = ui.command_header(" / ".join(part.title() for part in path),
                                    width=console.width, height=console.height, subtitle="choose a command")
        choice = ui.choose(rows, console, header=heading, start=start, numbers=False,
                           footer="up/down to move, enter to open or run, q to go back", **kwargs)
        if choice is None or not choice.key:
            return False
        start = [row.key for row in rows].index(choice.key)
        child = children[choice.key]
        child_path = [*path, choice.key]
        if getattr(child, "commands", None):
            if _command_group_flow(child_path, child, kwargs, pause):
                return True
            continue

        route = tuple("hallbook" if name == "skill-hub" else name for name in child_path)
        if route == ("tokens", "meter"):
            _meter_flow(kwargs, _pause if pause is None else pause)
            continue
        if route in SILENT_ROUTES:
            # Event consumers cannot be run from an arrow-key picker: they wait on stdin.
            _run_cli([*child_path, "--help"])
            return True

        if _prompt_and_run(child_path, child):
            return True


def _command_args(name: str, answers: list[str]) -> list[str]:
    if name == "healthcheck":
        return ["healthcheck", ".", "--base-url", answers[0]]
    if name == "dast":
        return ["dast", ".", "--base-url", answers[0], "--crawl"]
    separator = ["--"] if any(answer.startswith("-") for answer in answers) else []
    return [name, *separator, *answers]


def _query_flow(kwargs: dict) -> bool:
    """Explore every query kind from the same catalogue shown by `query --help`."""
    from aletheore import ui

    rows = [ui.MenuItem(kind, kind, group) for group, kinds in QUERY_KIND_GROUPS.items() for kind in kinds]
    rows.append(ui.MenuItem("", "Back"))
    start = 0
    while True:
        _clear_screen()
        header = ui.command_header("Explore the evidence", width=console.width, height=console.height,
                                   subtitle="choose a query; results read the current project's evidence")
        picked = ui.choose(rows, console, header=header, start=start, numbers=False,
                           footer="up/down to move, enter to choose, q to go back", **kwargs)
        if picked is None or not picked.key:
            return False
        start = [row.key for row in rows].index(picked.key)
        kind = picked.key
        required = QUERY_FUNCTIONS.get(kind, (None, False))[1] or kind in (
            "answer", "search-codebase", "symbol-source", "ast-pattern", "calls"
        )
        target = None
        if required or kind not in ("schema", "changes"):
            target = _ask(_QUERY_TARGET_HINTS.get(kind, "Target or filter") + ("" if required else " (optional; blank for all)"))
            if required and not target:
                continue
        values = [kind, *([target] if target else [])]
        options = []
        if kind == "symbol-source":
            symbol = _ask("Function or class name")
            if not symbol:
                continue
            values.append(symbol)
        elif kind == "ast-pattern":
            language = _ask("Language grammar (for example python)")
            if not language:
                continue
            options.append(f"--language={language}")
        elif kind == "answer":
            agent = _ask("Agent name (optional; blank to detect installed agents)")
            if agent:
                options.append(f"--agent={agent}")
        separator = ["--"] if any(value.startswith("-") for value in values) else []
        _run_cli(["query", *options, *separator, *values])
        return True


def _connect_flow(kwargs: dict) -> bool:
    """Pick one coding agent to connect to this folder. True when something ran."""
    from aletheore import ui

    targets = [*_MCP_CLIENT_CONFIGS.keys(), "codex-cli", *_GLOBAL_MCP_CLIENTS.keys()]
    # Single agents first: Enter on the first row must not fan out to every agent. Claude Desktop keeps one
    # global config outside the folder, so say so.
    sub = [ui.MenuItem(name, name, "global config, outside this folder" if name in _GLOBAL_MCP_CLIENTS else "")
           for name in targets]
    sub.append(ui.MenuItem("all", "All of them", f"writes config for all {len(targets)} above, including machine-global ones"))
    sub.append(ui.MenuItem("back", "Back"))
    choice = ui.choose(sub, console, header=ui.command_header("Connect your coding agent",
                       width=console.width, height=console.height, subtitle=str(Path.cwd())),
                       footer="up/down to move, enter to choose, q to go back", **kwargs)
    if choice is None or choice.key == "back":
        return False
    _run_cli(["mcp-install", "."] if choice.key == "all" else ["mcp-install", ".", "--target", choice.key])
    return True


def _account_flow(kwargs: dict) -> bool:
    from aletheore import ui

    sub = [ui.MenuItem("status", "Status", "version and sign-in state"),
           ui.MenuItem("login", "Sign in", "with your GitHub account"),
           ui.MenuItem("logout", "Sign out", ""),
           ui.MenuItem("back", "Back")]
    choice = ui.choose(sub, console, header=ui.command_header("Account", width=console.width, height=console.height),
                       footer="up/down to move, enter to choose, q to go back", **kwargs)
    if choice is None or choice.key == "back":
        return False
    _run_cli([choice.key])
    return True


def _skills_flow(kwargs: dict) -> None:
    from aletheore.skills_browser import SkillsBrowser

    SkillsBrowser(console, read_key=kwargs.get("read_key"), ask=_ask, clear=_clear_screen).run()


_COUNCIL_MENU = [
    ("setup", "Set up this device", "your identity and four safety words"),
    ("start", "Start a room", "for a project folder; you are the host"),
    ("rooms", "My rooms", "the rooms you are in"),
    ("invite-link", "Invite someone", "a one-time link; you approve them before they get in"),
    ("requests", "Who is waiting to join", "people who used your link"),
    ("approve-join", "Let someone in", "after you compare the four safety words"),
    ("join-link", "Join with a link", "ask to join someone's room"),
    ("view", "Open a room", "the live view"),
    ("agents", "Which agents can join", "Claude Code, Codex, OpenCode and others on this machine"),
]

_COUNCIL_AGENT_SETUP = """Council has six tools for coding agents, in an MCP server called council-control. An agent can start a room,
make an invitation and define an area. It cannot approve anyone, reject anyone or touch keys: only you can let someone in,
after you compare the four safety words.

Claude Code:  claude mcp add council-control -- council mcp-control --me YOURNAME
Codex:        in ~/.codex/config.toml add [mcp_servers.council-control] with command = "council"
              and args = ["mcp-control", "--me", "YOURNAME"]
Others:       point the agent's MCP settings at: council mcp-control --me YOURNAME"""


def _council_flow(kwargs: dict, pause: Callable[[], None]) -> None:
    """The Council menu: the steps a person takes, in order, each asking only for what it needs."""
    from aletheore import ui

    group = _click_command(["council"])
    commands = getattr(group, "commands", None)
    if not commands:
        console.print(_COUNCIL_INSTALL_HINT.format(name="its packages"), markup=False)
        pause()
        return
    rows = [ui.MenuItem(key, label, description) for key, label, description in _COUNCIL_MENU if key in commands]
    rows += [ui.MenuItem("agent", "Let your agent set rooms up", "the council-control tools, and how to add them"),
             ui.MenuItem("all", "All Council commands", "everything Council can do"),
             ui.MenuItem("back", "Back")]
    start = 0
    remembered: dict = {}
    while True:
        _clear_screen()
        header = ui.command_header("Council", width=console.width, height=console.height,
                                   subtitle="sealed rooms for people and their coding agents")
        picked = ui.choose(rows, console, header=header, start=start, numbers=False,
                           footer="up/down to move, enter to choose, q to go back", **kwargs)
        if picked is None or picked.key == "back":
            return
        start = [row.key for row in rows].index(picked.key)
        if picked.key == "all":
            _command_group_flow(["council"], group, kwargs, pause)
            continue
        if picked.key == "agent":
            console.print(_COUNCIL_AGENT_SETUP, markup=False)
        elif not _prompt_and_run(["council", picked.key], commands[picked.key], remembered):
            continue
        pause()


def _meter_flow(kwargs: dict, pause: Callable[[], None]) -> None:
    """Show the branded report with project selection and explicit read-guard actions."""
    from aletheore import read_guard_setup, ui

    project = Path.cwd()
    while True:
        _clear_screen()
        args = ["tokens", "meter", "--path", str(project)]
        _run_cli(args)
        enabled = read_guard_setup.is_installed(project)
        rows = [ui.MenuItem("refresh", "Refresh", "read the latest local observations"),
                ui.MenuItem("guard", "Disable read guard" if enabled else "Enable read guard",
                            "remove Aletheore's hooks" if enabled else "review changes before enabling Claude Code hooks"),
                ui.MenuItem("project", "Choose project", "view another project's savings and settings"),
                ui.MenuItem("back", "Back")]
        picked = ui.choose(rows, console, footer="up/down to move, enter to choose, q to go back", **kwargs)
        if picked is None or picked.key == "back":
            return
        if picked.key == "guard":
            _run_cli([*args, "--disable-read-guard" if enabled else "--enable-read-guard"])
            pause()
        elif picked.key == "project":
            answer = _ask("Project directory")
            if answer:
                try:
                    chosen = Path(answer).expanduser().resolve()
                    if not chosen.is_dir():
                        raise ValueError(f"Project directory does not exist: {chosen}")
                except (OSError, RuntimeError, ValueError) as exc:
                    console.print(Text(f"error: invalid project directory: {exc}"))
                    pause()
                else:
                    project = chosen


def _run_command(name: str, kwargs: dict, pause=None) -> bool:
    """Run one command picked from the "All commands" list. True when it printed something worth reading."""
    if name == "mcp-install":
        return _connect_flow(kwargs)
    if name == "query":
        return _query_flow(kwargs)
    if name == "council":
        _council_flow(kwargs, _pause if pause is None else pause)
        return False
    command = _click_command([name])
    if getattr(command, "commands", None):
        return _command_group_flow([name], command, kwargs, pause)
    if name in _COMMAND_RUNS:
        _run_cli(_COMMAND_RUNS[name])
        return True
    if name in _COMMAND_PROMPTS:
        answers = []
        for question in _COMMAND_PROMPTS[name]:
            answer = _ask(question)
            if not answer:
                return False
            answers.append(answer)
        _run_cli(_command_args(name, answers))
        return True
    _run_cli([name, "--help"])
    return True


def _commands_flow(kwargs: dict, pause: Callable[[], None]) -> None:
    """The "All commands" picker: the task groups first, then the commands in the chosen group."""
    from aletheore import ui

    groups = [ui.MenuItem(title, title, ", ".join(names)) for title, names in _COMMAND_GROUPS]
    groups.append(ui.MenuItem("", "Back"))
    group_start = 0
    while True:
        _clear_screen()
        header = ui.command_header("All commands", width=console.width, height=console.height,
                                   subtitle="grouped by what you are doing")
        picked = ui.choose(groups, console, header=header, start=group_start,
                           footer="up/down to move, enter to open, q to go back", numbers=False, **kwargs)
        if picked is None or not picked.key:
            return
        group_start = [g.key for g in groups].index(picked.key)
        names = dict(_COMMAND_GROUPS)[picked.key]
        rows = [ui.MenuItem(name, name, _COMMAND_DESCRIPTIONS[name]) for name in names]
        rows.append(ui.MenuItem("", "Back"))
        start = 0
        while True:
            _clear_screen()
            header = ui.command_header(picked.label, width=console.width, height=console.height,
                                       subtitle="enter runs a command or opens it")
            command = ui.choose(rows, console, header=header, start=start, numbers=False,
                                footer="up/down to move, enter to run, q to go back", **kwargs)
            if command is None or not command.key:
                break
            start = [r.key for r in rows].index(command.key)
            if _run_command(command.key, kwargs, pause):
                pause()
                return


def _run_menu(read_key=None, pause=None) -> None:
    """The arrow-key home screen shown by a bare `aletheore` in a terminal."""
    from aletheore import ui

    kwargs = {"read_key": read_key} if read_key is not None else {}
    pause = _pause if pause is None else pause
    items = [ui.MenuItem(*row) for row in _MAIN_MENU]
    start = 0
    first = True
    while True:
        if not first:
            _clear_screen()
        first = False
        picked = ui.choose(items, console, header=_menu_header(), start=start, **kwargs)
        if picked is None or picked.key == "quit":
            return
        start = [i.key for i in items].index(picked.key)
        if picked.key == "scan":
            _run_cli(["scan", "."])
        elif picked.key == "query":
            if not _query_flow(kwargs):
                continue
        elif picked.key == "audit":
            _run_cli(["audit", "."])
        elif picked.key == "skills":
            _skills_flow(kwargs)
            continue
        elif picked.key == "council":
            _council_flow(kwargs, pause)
            continue
        elif picked.key == "connect":
            if not _connect_flow(kwargs):
                continue
        elif picked.key == "dashboard":
            _run_cli(["dashboard", "."])
        elif picked.key == "account":
            if not _account_flow(kwargs):
                continue
        elif picked.key == "meter":
            _meter_flow(kwargs, pause)
            continue
        elif picked.key == "commands":
            _commands_flow(kwargs, pause)
            continue
        elif picked.key == "demo":
            _run_cli(["demo"])
            continue
        pause()


@app.callback(invoke_without_command=True)
def _main_callback(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="show the installed version and exit",
    ),
) -> None:
    if ctx.invoked_subcommand is None:
        from aletheore import ui

        if ui.is_interactive():
            _print_update_notice_if_available()
            _run_menu()
            raise typer.Exit(code=0)
        console.print(_banner_panel())
        _print_update_notice_if_available()
        raise typer.Exit(code=0)


@app.command(help="audit a repository")
def audit(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
    agent: Optional[str] = typer.Option(
        None, "--agent", help="force a specific agent adapter by name (ignored with --managed)"
    ),
    managed: bool = typer.Option(
        False,
        "--managed",
        help="run the audit using Aletheore's shared managed key instead of BYOK",
    ),
    token: Optional[str] = typer.Option(
        None,
        "--token",
        help="managed-audit API token, or set ALETHEORE_API_TOKEN (only has effect with --managed)",
    ),
    check_vulnerabilities: Optional[bool] = typer.Option(
        None,
        "--check-vulnerabilities/--no-check-vulnerabilities",
        help="Dependency-vulnerability check (on by default, or set by "
        ".aletheore.json's disabled_checks); Go/RustSec affected-symbol, PyPI affected-import, and structured npm affected-export reachability plus npm/Cargo/Maven/NuGet/Packagist/RubyGems/SwiftPM package-call reachability are added when supported; other ecosystems show unknown reachability",
    ),
    scan_git_history: Optional[bool] = typer.Option(
        None,
        "--scan-git-history/--no-scan-git-history",
        help="walk git history for secrets (on by default, or set by "
        ".aletheore.json's disabled_checks)",
    ),
    check_licenses: Optional[bool] = typer.Option(
        None,
        "--check-licenses/--no-check-licenses",
        help="dependency-license check (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    map_schema: Optional[bool] = typer.Option(
        None,
        "--map-schema/--no-map-schema",
        help="map database schema from migrations (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    map_endpoints: Optional[bool] = typer.Option(
        None,
        "--map-endpoints/--no-map-endpoints",
        help="static API endpoint mapping (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    check_static_analysis: Optional[bool] = typer.Option(
        None,
        "--check-static-analysis/--no-check-static-analysis",
        help="run the static analysis scanners, including the opt-in ones "
        "(on by default, or set by .aletheore.json's disabled_checks; each scanner self-skips "
        "if it isn't installed, and the server-based one self-skips unless SONARQUBE_HOST_URL is set)",
    ),
    check_bearer: Optional[bool] = typer.Option(
        None,
        "--check-bearer/--no-check-bearer",
        help="include the sensitive-data/PII flow scanner in static analysis - opt-in, "
        "since its full-repo runtime doesn't scale cleanly with repo size. With neither flag "
        "passed: asks interactively on a real terminal, defaults to skipped otherwise (CI, "
        "scripts, the hosted worker)",
    ),
    check_joern: Optional[bool] = typer.Option(
        None,
        "--check-joern/--no-check-joern",
        help="include Go control-flow checks and HTTP-input-to-command data-flow paths in static "
        "analysis - opt-in, off by default with no prompt: requires its separate install "
        "separately, and a CPG build is real per-scan JVM/parsing cost",
    ),
    check_infrastructure: Optional[bool] = typer.Option(
        None,
        "--check-infrastructure/--no-check-infrastructure",
        help="include opt-in local infrastructure checks when installed; no cloud-account scan",
    ),
    cloud_posture_report: Optional[str] = typer.Option(
        None, "--cloud-posture-report",
        help="import an operator-run JSON-OCSF posture report into AIR; does not run a cloud scan",
    ),
    legacy_cloud_posture_report: Optional[str] = typer.Option(
        None, "--prowler-report", hidden=True, help="legacy alias for --cloud-posture-report",
    ),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    _workspace_guard(path, yes)
    if cloud_posture_report is not None and legacy_cloud_posture_report is not None:
        console.print("[bold red]error:[/bold red] use only one cloud-posture report option")
        raise typer.Exit(code=1)
    cloud_posture_report = cloud_posture_report or legacy_cloud_posture_report
    if managed:
        if agent is not None:
            console.print(
                "[bold yellow]warning:[/bold yellow] --agent has no effect with --managed "
                "(the managed audit always uses Aletheore's own service, not a local agent) - ignored."
            )
        raise typer.Exit(
            code=_managed_audit(
                path,
                token,
                check_vulnerabilities,
                scan_git_history,
                check_licenses,
                map_endpoints,
                map_schema,
                check_static_analysis,
                check_bearer,
                check_joern,
                check_infrastructure,
                cloud_posture_report,
            )
        )
    if token is not None:
        console.print(
            "[bold yellow]warning:[/bold yellow] --token has no effect without --managed - ignored."
        )
    exit_code = _audit(
        path, agent, check_vulnerabilities, scan_git_history, check_licenses, map_endpoints, map_schema,
        check_static_analysis, check_bearer, check_joern,
        check_infrastructure, cloud_posture_report,
    )
    if exit_code == 0:
        _stderr_console.print(_free_pr_review_nudge())
    raise typer.Exit(code=exit_code)


@app.command(help="run only the deterministic scan phase")
def scan(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
    check_vulnerabilities: Optional[bool] = typer.Option(
        None,
        "--check-vulnerabilities/--no-check-vulnerabilities",
        help="Dependency-vulnerability check (on by default, or set by "
        ".aletheore.json's disabled_checks); Go/RustSec affected-symbol, PyPI affected-import, and structured npm affected-export reachability plus npm/Cargo/Maven/NuGet/Packagist/RubyGems/SwiftPM package-call reachability are added when supported; other ecosystems show unknown reachability",
    ),
    scan_git_history: Optional[bool] = typer.Option(
        None,
        "--scan-git-history/--no-scan-git-history",
        help="walk git history for secrets (on by default, or set by "
        ".aletheore.json's disabled_checks)",
    ),
    check_licenses: Optional[bool] = typer.Option(
        None,
        "--check-licenses/--no-check-licenses",
        help="dependency-license check (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    map_schema: Optional[bool] = typer.Option(
        None,
        "--map-schema/--no-map-schema",
        help="map database schema from migrations (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    map_endpoints: Optional[bool] = typer.Option(
        None,
        "--map-endpoints/--no-map-endpoints",
        help="static API endpoint mapping (on by default, or set by .aletheore.json's disabled_checks)",
    ),
    check_static_analysis: Optional[bool] = typer.Option(
        None,
        "--check-static-analysis/--no-check-static-analysis",
        help="run the static analysis scanners, including the opt-in ones "
        "(on by default, or set by .aletheore.json's disabled_checks; each scanner self-skips "
        "if it isn't installed, and the server-based one self-skips unless SONARQUBE_HOST_URL is set)",
    ),
    check_bearer: Optional[bool] = typer.Option(
        None,
        "--check-bearer/--no-check-bearer",
        help="include the sensitive-data/PII flow scanner in static analysis - opt-in, "
        "since its full-repo runtime doesn't scale cleanly with repo size. With neither flag "
        "passed: asks interactively on a real terminal, defaults to skipped otherwise (CI, "
        "scripts, the hosted worker)",
    ),
    check_joern: Optional[bool] = typer.Option(
        None,
        "--check-joern/--no-check-joern",
        help="include bounded cross-file CPG taint and the Go cache-trust query in static analysis "
        "(Go, C/C++, C#, Java, JavaScript/TypeScript, Kotlin, PHP, Python, Ruby, Rust, Swift) - "
        "opt-in, off by default with no prompt: requires a compatible Joern toolchain, and CPG builds "
        "add per-scan JVM/parsing cost",
    ),
    check_infrastructure: Optional[bool] = typer.Option(
        None,
        "--check-infrastructure/--no-check-infrastructure",
        help="include opt-in local infrastructure checks when installed; no cloud-account scan",
    ),
    cloud_posture_report: Optional[str] = typer.Option(
        None, "--cloud-posture-report",
        help="import an operator-run JSON-OCSF posture report into AIR; does not run a cloud scan",
    ),
    legacy_cloud_posture_report: Optional[str] = typer.Option(
        None, "--prowler-report", hidden=True, help="legacy alias for --cloud-posture-report",
    ),
    check_language_tools: bool = typer.Option(
        False,
        "--check-language-tools",
        help="include installed, language-specific compiler and linter checks in static analysis (opt-in)",
    ),
    coverage: Optional[str] = typer.Option(
        None,
        "--coverage",
        metavar="PATH",
        help="coverage report path (relative to the repository or absolute); conventional reports are detected automatically",
    ),
    explain_network: bool = typer.Option(
        False, "--explain-network",
        help="show potential network traffic for the resolved scan settings, then exit without scanning",
    ),
    exact_edges: Optional[bool] = typer.Option(
        None, "--exact-edges/--no-exact-edges",
        help="resolve calls exactly with each language's own tooling. A terminal is asked once to allow downloads and once "
        "per repository to allow analysis that runs the project's build (Rust, C#); with no terminal only "
        "already-downloaded tools run and no build does. --exact-edges allows everything for this scan "
        "(downloads, project builds, indexes named in .aletheore.json) whatever the repository's own file says, "
        "--no-exact-edges skips it. Without it, exact_edges.mode in .aletheore.json can only lower what is allowed",
    ),
    exact_index: Optional[list[Path]] = typer.Option(
        None, "--exact-index",
        help="a prebuilt index file (repeatable) to read exact call edges from; files it covers use its edges, "
        "every other file keeps Aletheore's own. Also settable as exact_edges.index in .aletheore.json",
    ),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    os.environ.setdefault("ALETHEORE_FACTS_WORKERS", "auto")   # a CLI process has a guarded main, so a worker pool is safe here
    for scip_file in exact_index or []:
        if not scip_file.is_file():
            _stderr_console.print(_markup('[bold red]error:[/bold red] exact-edges index not found: {}', scip_file))
            raise typer.Exit(code=1)
    if explain_network:
        from aletheore.network_plan import scan_network_plan

        toggles = _resolve_check_toggles(
            Path(path).resolve(), check_vulnerabilities, scan_git_history,
            check_licenses, map_endpoints, map_schema, check_static_analysis,
        )
        plan = scan_network_plan(
            vulnerabilities=toggles[0], licenses=toggles[2], static_analysis=toggles[5],
            exact_edges=exact_edges is not False and not os.environ.get("ALETHEORE_NO_EXACT_EDGES"),
        )
        console.print("[bold]Potential scan network traffic[/bold] (explanation only; no scan runs)")
        for entry in plan:
            state = "CONDITIONAL" if entry["enabled"] else "DISABLED / UNAVAILABLE"
            console.print(f"\n{state}: {entry['service']}", markup=False)
            console.print(entry["sends"], markup=False)
            domains = entry.get("domains", [])
            if domains:
                console.print("Python DNS domains: " + ", ".join(domains), markup=False)
            console.print(f"Disable: {entry['disable']}", markup=False)
        console.print(
            "\nEnabled paths may make requests; exact counts depend on inputs and caches. "
            "Aletheore's deterministic core does not upload source or air.json. "
            "External scanner behavior depends on its installation and configuration; "
            "Python DNS lookups are recorded and compared with configured service domains, but this is not a firewall "
            "or a complete packet trace. Native child-process traffic and cached DNS resolutions are outside that comparison. "
            "Audit, index, healthcheck, and DAST "
            "have separate network behavior.", markup=False,
        )
        return
    _workspace_guard(path, yes)
    if cloud_posture_report is not None and legacy_cloud_posture_report is not None:
        console.print("[bold red]error:[/bold red] use only one cloud-posture report option")
        raise typer.Exit(code=1)
    cloud_posture_report = cloud_posture_report or legacy_cloud_posture_report
    exit_code, _evidence, _evidence_path = _scan(
        path, check_vulnerabilities, scan_git_history, check_licenses, map_endpoints, map_schema,
        check_static_analysis, check_bearer, check_joern,
        check_infrastructure=check_infrastructure, coverage_path=coverage,
        scip_paths=[p.resolve() for p in exact_index or []],
        trust_repo_indexes=bool(exact_edges) or bool(os.environ.get("ALETHEORE_TRUST_REPO_INDEXES")),
        scip_auto=exact_edges,
        check_language_tools=check_language_tools,
        prowler_report_path=cloud_posture_report,
    )
    if exit_code == 0:
        _stderr_console.print(_free_pr_review_nudge())
    raise typer.Exit(code=exit_code)


@app.command(help="explore a small synthetic repository with the real local scanner")
def demo(
    plain: bool = typer.Option(False, "--plain", help="print the full demo report instead of the interactive tour"),
) -> None:
    from aletheore import ui

    if not plain and ui.is_interactive():
        from aletheore.demo_walkthrough import DemoWalkthrough

        # Keep monochrome styling (bold/reverse) in the tour. The plain command
        # console disables ANSI styling entirely, which flattens the hierarchy.
        tour_console = Console(file=console.file, color_system="standard", no_color=True, highlight=False)
        raise typer.Exit(code=DemoWalkthrough(tour_console, run_command=_run_cli, ask=_ask).run())
    import shlex
    import subprocess  # nosec B404 - exception types only; demo owns fixed Git calls

    from aletheore.demo import create_demo
    from aletheore.query import (
        ModuleNotFoundInEvidenceError, SymbolNotFoundInEvidenceError,
        find_blast_radius, find_hotspots, find_symbol_source,
    )
    from aletheore.tests_for import TestsForError, tests_for_report

    console.print(
        "[bold]Aletheore demo[/bold] — synthetic Python checkout example. "
        "Creating local sample history and scanning it; no clone, hosted model, "
        "registry checks, or external scanners."
    )
    try:
        repo, evidence = create_demo()
    except (OSError, subprocess.SubprocessError, GitAnalysisError) as exc:
        detail = (exc.stderr or exc.stdout) if isinstance(exc, subprocess.CalledProcessError) else None
        console.print(f"Demo failed: {exc}", markup=False)
        if detail:
            console.print(detail.strip(), markup=False)
        raise typer.Exit(code=1)
    try:
        source = find_symbol_source(evidence, repo, "pricing.py", "total")
        impact = find_blast_radius(evidence, repo, "pricing.py", "total")
        candidates = tests_for_report(evidence, repo, "pricing.py", summary_only=True)
    except (OSError, ModuleNotFoundInEvidenceError, SymbolNotFoundInEvidenceError, TestsForError) as exc:
        console.print(f"Demo could not read its sample evidence: {exc}", markup=False)
        console.print(f"Sample and evidence kept at: {repo}", markup=False, soft_wrap=True)
        console.print("Run aletheore demo again to create a fresh sample.")
        raise typer.Exit(code=1)
    console.print("\n[bold]1. Your task: change pricing.py::total[/bold]")
    console.print(f"pricing.py:{source['start_line']}-{source['end_line']}", markup=False)
    console.print(source["source"], markup=False, highlight=False)
    console.print("Before changing this function, trace its callers and find tests to investigate.")
    console.print("\n[bold]2. Follow the dependency graph[/bold] (importer → dependency)")
    for source, target in evidence["repository"]["dependency_graph"]["edges"]:
        console.print(f"  {source} → {target}", markup=False)
    console.print(
        f"\n{impact['affected_total']} files depend on pricing.py: "
        f"{impact['direct_total']} directly, {impact['transitive_total']} transitively.",
        markup=False,
    )
    console.print("Direct: " + ", ".join(impact["direct_dependents"]), markup=False)
    console.print("Transitive: " + ", ".join(impact["transitive_dependents"]), markup=False)
    console.print("Confirmed caller of total: " + ", ".join(impact["confirmed_callers"]), markup=False)
    console.print("These are resolved static imports, not a guarantee of every runtime impact.")
    console.print("\n[bold]3. Find candidate tests[/bold]")
    console.print(candidates, markup=False, highlight=False)
    console.print("Imports and filenames suggest candidates; they do not prove runtime coverage.")
    console.print("The tests-for command below includes full coverage and freshness details.")
    console.print("The demo did not run these tests. Inspect and run them before relying on a change.")
    console.print("\n[bold]4. See why this file deserves attention[/bold]")
    table = Table(title="Hotspots — computed from the sample's synthetic commit history")
    table.add_column("File")
    table.add_column("Commits", justify="right")
    table.add_column("Direct dependents", justify="right")
    for hotspot in find_hotspots(evidence, None):
        table.add_row(hotspot["path"], str(hotspot["churn_count"]), str(hotspot["dependents_count"]))
    console.print(table)
    console.print(f"\nSample and evidence kept at: {repo}", markup=False, soft_wrap=True)
    quote_command = subprocess.list2cmdline if os.name == "nt" else shlex.join
    console.print("\n[bold]Keep exploring the sample[/bold] — run these commands:")
    # Soft wrapping leaves each shell command intact when copied or redirected,
    # including quoted temporary paths with spaces. Short relative commands then
    # avoid repeating an often very long macOS temporary-directory prefix.
    commands = [
        ["cd", str(repo)],
        ["aletheore", "locate", "total"],
        ["aletheore", "dependents", "pricing.py"],
        ["aletheore", "tests-for", "pricing.py"],
        ["aletheore", "query", "hotspots"],
        ["aletheore", "dashboard"],
    ]
    for command in commands:
        console.print(quote_command(command), markup=False, highlight=False, soft_wrap=True)
    console.print("\n[bold]Try your own repository next[/bold]")
    console.print("Normal scans can enable network checks that this sample skipped. Inspect the plan first.")
    own_repo = r"C:\path\to\your-repo" if os.name == "nt" else "/path/to/your-repo"
    for command in (["cd", own_repo], ["aletheore", "scan", "--explain-network"], ["aletheore", "scan"]):
        console.print(quote_command(command), markup=False, highlight=False, soft_wrap=True)
    console.print("Delete this temporary directory when finished. Crash-reporting preferences still apply.")


@app.command(
    help="re-scan and re-index automatically whenever source files change"
)
def watch(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
    debounce: float = typer.Option(
        WATCH_DEBOUNCE_SECONDS,
        "--debounce",
        min=0.0,
        help="seconds of quiet before rebuilding, so one burst of saves is one rebuild",
    ),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    _workspace_guard(path, yes)
    raise typer.Exit(code=_watch(path, debounce))


@app.command(help="scaffold a .aletheore.json config file in a repository")
def init(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    _workspace_guard(path, yes)
    config_path = Path(path) / ".aletheore.json"
    if config_path.exists():
        _stderr_console.print(_markup('[bold red]error:[/bold red] {} already exists - not overwriting it.', config_path))
        raise typer.Exit(code=1)

    default_config = {
        "layer_markers": {},
        "cluster_resolution": 1.0,
        "dead_code_entry_points": [],
        "accepted_secrets": [],
        "ignored_paths": [],
        "disabled_checks": [],
        "severity_threshold": None,
        "exact_edges": {"index": [], "mode": "all"},
    }
    try:
        config_path.write_text(json.dumps(default_config, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] could not write {}: {}', config_path, _os_error_text(exc))
        )
        raise typer.Exit(code=1)
    console.print(_markup('[bold green]Wrote {}[/bold green]', config_path))
    # A Table (not console.print per key) so a description that wraps to a
    # second line lands under the key column instead of the terminal's left
    # edge - plain console.print has no concept of a hanging indent.
    keys = Table.grid(padding=(0, 2, 0, 0))
    keys.add_column(style="bold", no_wrap=True)
    keys.add_column()
    keys.add_row(
        "  layer_markers",
        "folder-name -> layer-order int, for custom layer-violation conventions "
        '(e.g. {"domain": 0, "infrastructure": 2})',
    )
    keys.add_row("  cluster_resolution", "tunes architecture cluster detection (default 1.0)")
    keys.add_row("  dead_code_entry_points", "extra file paths to treat as entry points")
    keys.add_row(
        "  accepted_secrets", "baseline of reviewed secret findings to suppress (leave empty for now)"
    )
    keys.add_row(
        "  ignored_paths",
        'glob patterns excluded from every check (e.g. ["vendor/**", "*.gen.go"])',
    )
    keys.add_row(
        "  disabled_checks",
        f"checks to skip by default: {', '.join(sorted(DISABLEABLE_CHECKS))}",
    )
    keys.add_row(
        "  severity_threshold",
        "critical/high/medium/low - filters dependency-vulnerability findings in PR "
        "comments only (air.json always keeps everything)",
    )
    keys.add_row(
        "  exact_edges",
        "index lists exact-edges index files; mode is all, safe or off (default all)",
    )
    console.print(keys)


@app.command(
    help=(
        "build a local semantic search index over the repository's code "
        "(requires a prior 'aletheore scan'; embeds via a local Ollama instance, "
        "falling back to OpenAI if Ollama is unavailable - needed by 'query search-codebase'/"
        "'query answer' and the aletheore_search_codebase/aletheore_answer MCP tools)"
    )
)
def index(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    raise typer.Exit(code=_index(path))


def _warn_ignored_query_flags(
    kind: str,
    full: bool,
    agent: Optional[str],
    k_given: Optional[int],
    language: Optional[str],
    exclude: list[str],
    under: list[str],
    no_tests: bool,
) -> None:
    from aletheore.scope_filter import SCOPABLE

    relevant = {
        "--full": {"changes"},
        "--agent": {"answer"},
        "--k": {"search-codebase", "answer"},
        "--language": {"search-codebase", "ast-pattern"},
        "--exclude": set(SCOPABLE),
        "--under": set(SCOPABLE),
        "--no-tests": set(SCOPABLE),
    }
    given = {
        "--full": full,
        "--agent": agent is not None,
        "--k": k_given is not None,
        "--language": language is not None,
        "--exclude": bool(exclude),
        "--under": bool(under),
        "--no-tests": no_tests,
    }
    for flag, used in given.items():
        if used and kind not in relevant[flag]:
            if flag in ("--exclude", "--under", "--no-tests"):
                if kind in QUERY_FUNCTIONS:
                    continue  # _query rejects these for the kinds it dispatches itself
                print(
                    f"warning: {flag} has no effect for 'query {kind}' "
                    f"(it applies to: {', '.join(sorted(SCOPABLE))})",
                    file=sys.stderr,
                )
            else:
                print(
                    f"warning: {flag} has no effect for 'query {kind}' (it applies to: "
                    f"{', '.join(sorted(relevant[flag]))})",
                    file=sys.stderr,
                )


@app.command(
    help=(
        "query an existing air.json. Related top-level commands answer common questions directly: "
        "locate, usages, dependents, tests-for and cycles"
    )
)
def query(
    # Optional rather than required: a bare `aletheore query` previously hit
    # Typer's "Missing argument 'KIND'", which names no kinds at all, leaving
    # every capability discoverable only via --help. Defaulting to None turns
    # the most likely first invocation into the listing the user was after.
    # Exit code stays 0 - asking what the kinds are is a successful question,
    # not a usage error. An *unknown* kind still exits 1, via _query.
    kind: Optional[str] = typer.Argument(
        # Computed, not a hardcoded count in the help text itself - a
        # hardcoded "23" here previously drifted to 24 real kinds the
        # moment one more was added and nobody thought to grep for it.
        None, help=f"one of the {len(QUERY_KIND_CHOICES)} query kinds; omit to list them by category"
    ),
    target: Optional[str] = typer.Argument(
        None,
        help=(
            "target for kinds that need one: a repo-relative file path (imports, imported-by, symbols, cluster), "
            "a branch name, a symbol or dependency name, or 'METHOD /path' or a bare /path for evidence-for-endpoint. "
            "For 'secrets' it is a file-path filter, not a keyword: there is no 'all'"
        ),
    ),
    symbol: Optional[str] = typer.Argument(None, help="symbol name for 'symbol-source' or 'calls'"),
    repo_path: str = typer.Option(".", "--path", help="repository path"),
    full: bool = typer.Option(
        False, "--full", help="show the full raw diff instead of the curated summary (only 'changes')"
    ),
    agent: Optional[str] = typer.Option(None, "--agent", help="provider for 'answer'"),
    k_given: Optional[int] = typer.Option(None, "--k", min=1, help="number of semantic search results (default 10)"),
    language: Optional[str] = typer.Option(
        None,
        "--language",
        help="restrict 'search-codebase' to one language, e.g. python; required for 'ast-pattern'",
    ),
    exclude: list[str] = typer.Option([], "--exclude", help="'dead-code'/'error-handling': leave out paths with this exact directory or file name; repeatable"),
    under: list[str] = typer.Option([], "--under", help="'dead-code'/'error-handling': only paths below this directory; repeatable"),
    no_tests: bool = typer.Option(False, "--no-tests", help="'dead-code'/'error-handling': leave out test files"),
) -> None:
    if kind is None:
        console.print(_query_kinds_panel())
        raise typer.Exit(code=0)
    _warn_ignored_query_flags(kind, full, agent, k_given, language, exclude, under, no_tests)
    repo_path = _resolve_path(repo_path, None)
    raise typer.Exit(
        code=_query(kind, target, repo_path, full, agent, 10 if k_given is None else k_given, symbol, language, exclude, under, no_tests)
    )


@app.command(
    help=(
        "list every file that imports a file, directly or through other imports, as one complete deduplicated list, "
        "e.g. aletheore dependents src/click/_compat.py --under src --no-tests, or aletheore dependents internal/js --packages"
    )
)
def dependents(
    file: str = typer.Argument(..., help="file path exactly as it appears in the scan, or a directory to treat all its files as one package"),
    path: str = typer.Argument(".", help="repository path"),
    exclude: list[str] = typer.Option(
        [], "--exclude", help="leave out files under a directory with this exact name, or with this exact file name; repeatable"
    ),
    under: list[str] = typer.Option([], "--under", help="only list files below this directory; repeatable"),
    no_tests: bool = typer.Option(False, "--no-tests", help="leave out test files (tests/ directories and test-shaped file names)"),
    packages: bool = typer.Option(False, "--packages", help="list one line per directory (package) instead of one per file"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.dependents import DependentsError, dependents_data, dependents_report

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    from aletheore.code_graph.source import evidence_on_index

    evidence = evidence_on_index(evidence, repo)  # imports from the code graph index when it is from this scan
    _warn_unmatched_under(evidence, under)
    try:
        if as_json:
            typer.echo(json.dumps(dependents_data(evidence, repo, file, exclude, under, no_tests, packages), ensure_ascii=False))
        else:
            print(dependents_report(evidence, repo, file, exclude, under, no_tests, packages))
    except DependentsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)


@app.command(
    help=(
        "every circular import dependency in the repo, with a concrete example chain for each one, "
        "as one complete answer - e.g. aletheore cycles"
    )
)
def cycles(
    path: str = typer.Argument(".", help="repository path"),
    exclude: list[str] = typer.Option(
        [], "--exclude", help="leave out files under a directory with this exact name, or with this exact file name; repeatable"
    ),
    under: list[str] = typer.Option([], "--under", help="only list files below this directory; repeatable"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.cycles import cycles_data, cycles_report

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    _warn_unmatched_under(evidence, under)
    if as_json:
        typer.echo(json.dumps(cycles_data(evidence, repo, exclude, under), ensure_ascii=False))
    else:
        print(cycles_report(evidence, repo, exclude, under))


def _print_impact(result: dict) -> None:
    """The change-impact result as readable text: what changed, who is reached, what the answer cannot see."""
    if result.get("message"):
        print(result["message"])
    print(f"changed ({len(result['changed'])}):")
    for seed in result["changed"]:
        where = f"{seed['file']}:{seed['symbol']}" if seed["symbol"] else seed["file"]
        lines = f" lines {seed['lines'][0]}-{seed['lines'][1]}" if seed.get("lines") else ""
        print(f"  {seed['kind']:9} {where}{lines}")
    walk = result["callers"]
    print(f"callers ({walk['total_found']} found, depth reached {walk['depth_reached']}"
          f"{', more beyond the depth' if walk['depth_capped'] else ''}{', list cut' if walk['truncated'] else ''}):")
    for caller in walk["callers"]:
        print(f"  depth {caller['depth']}  {caller['file']}:{caller['symbol']}  (call at {caller['call_site']}) [{caller['confidence']}]")
    if result["endpoints"]:
        print("endpoints affected:")
        for endpoint in result["endpoints"]:
            traffic = endpoint.get("observed_traffic") or {}
            seen = f"  [observed: {traffic['spans']} spans]" if traffic.get("observed") else ""
            mapped = "" if endpoint["handler_mapped"] else "  [handler not mapped]"
            print(f"  {endpoint['method']} {endpoint['path']}  {endpoint['file']} {endpoint['handler']}  via {endpoint['via']}{seen}{mapped}")
    if result.get("http_clients"):
        print("HTTP client candidates (path matches):")
        for client in result["http_clients"]:
            ambiguous = ", ambiguous" if client.get("ambiguous") else ""
            confidence = client.get("confidence", "matched")
            note = f"; {client['call_note']}" if client.get("call_note") else ""
            contract = ", contract" if client.get('evidence_type') == 'contract-candidate' else ""
            print(f"  {client['method']} {client['literal_path']}  {client['call_file']}:{client['call_line']} -> {client['endpoint_file']}:{client['endpoint_line']} [{confidence}{contract}{ambiguous}{note}]")
    tests = result["tests"]
    if tests["by_call_path"] or tests["candidates"] or tests["untested"]:
        print("tests:")
        for test in tests["by_call_path"]:
            print(f"  reaches it   {test['file']}:{test['symbol']}  (depth {test['depth']})")
        for test in tests["candidates"]:
            print(f"  candidate    {test['file']}  ({test['basis']})")
        if tests["candidates_truncated"]:
            print(f"  ... {tests['candidates_total'] - len(tests['candidates'])} more candidates not shown (--candidates 0 lists all)")
        for item in tests["untested"]:
            print(f"  no test      {item['file']}:{item['symbol']}  ({item['kind']})")
    if result["importers"]:
        print("importers (imports a changed file; not shown to call it):")
        for item in result["importers"]:
            print(f"  {item['file']}  (imports {item['imports']})")
    refs = result.get("referenced_by")
    if refs and (refs["subclasses"] or refs["type_and_value_users"]):
        print("referenced without a call (one hop; not followed further):")
        for item in refs["subclasses"]:
            print(f"  subclass     {item['file']}:{item['symbol']}  (inherits {item['target']})")
        for item in refs["type_and_value_users"]:
            print(f"  {item['kind']:<12} {item['file']}:{item['symbol']}  (names {item['target']}, line {item['line']})")
        if refs["truncated"]:
            print(f"  ... more not shown; {refs['total']} in all")
    if result["signature_changes"]:
        print("signature changes (incompatible):")
        for item in result["signature_changes"]:
            print(f"  {item['file']}:{item['function']}  {item['old_params']} -> {item['new_params']}")
    risk = result["risk"]
    scored = risk.get("file_risk")
    print(f"risk: {risk['level']}" + (f" (file risk {scored['score']:.2f} in {scored['file']})" if scored else ""))
    size = risk.get("change_size")
    if size:
        print(f"  change size: {size['band']}, {size['lines_added']} lines added "
              f"(about {size['later_traced_fix_rate']:.0%} of such changes had a later fix rewrite those lines)")
    for reason in risk["reasons"]:
        print(f"  - [{reason['kind']}, {reason['tier']}] {reason['text']}")
    for note in risk.get("notes", []):
        print(f"  note: {note}")
    print("limits:")
    for line in result["limits"]:
        print(f"  - {line}")


@app.command(name="service-graph", help="Map HTTP, WebSocket, gRPC, GraphQL, event and declared catalog dependency candidates between already-scanned repositories.")
def service_graph_command(
    repositories: list[str] = typer.Argument(..., help="Paths to two or more scanned repositories"),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
) -> None:
    from aletheore.service_graph import build_service_graph
    from aletheore.scan_state import scan_state

    if len(repositories) < 2:
        raise typer.BadParameter("provide at least two scanned repositories")
    pairs = [(Path(path).resolve(), _load_evidence_or_exit(Path(path).resolve())) for path in repositories]
    try:
        result = build_service_graph(pairs, current_states=[scan_state(path) for path, _ in pairs])
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if as_json:
        print(json.dumps(result, indent=2))
        return
    print(f"{len(result['services'])} repositories, {len(result['candidates'])} cross-repository dependency candidates:")
    for service in result['services']:
        if service['freshness'] != 'same_commit_clean':
            print(f"  note: {service['path']}: scan freshness {service['freshness'].replace('_', ' ')}")
    for edge in result['candidates']:
        ambiguous = ' [ambiguous]' if edge['ambiguous'] else ''
        if edge.get('evidence_type') == 'event-destination-candidate':
            print(f"  {edge['source_repository']}/{edge.get('source_file')}:{edge.get('source_line')} -> "
                  f"{edge['target_repository']}/{edge.get('target_file')}:{edge.get('target_line')} "
                  f"[{edge['broker']} {edge['destination_type']} {edge['destination']}][matched]{ambiguous}")
            continue
        if edge.get('evidence_type') == 'catalog-declaration':
            relation = f" via {edge['api_ref']}" if edge.get('api_ref') else ""
            print(f"  {edge['source_repository']}/{edge.get('source_catalog_file')} ({edge['source_entity']}) -> "
                  f"{edge['target_repository']}/{edge.get('target_catalog_file')} ({edge['target_entity']}) "
                  f"[{edge['relationship']}{relation}]{ambiguous}")
            continue
        if edge.get('evidence_type') == 'cross-service-grpc-candidate':
            print(f"  {edge['source_repository']}/{edge.get('call_file')}:{edge.get('call_line')} -> "
                  f"{edge['target_repository']}/{edge.get('contract_file')}:{edge.get('contract_line')} "
                  f"{edge.get('service')} {edge.get('rpc')} [inferred][contract]{ambiguous}")
            continue
        if edge.get('evidence_type') == 'cross-service-graphql-candidate':
            print(f"  {edge['source_repository']}/{edge.get('call_file')}:{edge.get('call_line')} -> "
                  f"{edge['target_repository']}/{edge.get('contract_file')}:{edge.get('contract_line')} "
                  f"{edge.get('operation')} {edge.get('field')} [inferred][contract]{ambiguous}")
            continue
        if edge.get('evidence_type') == 'cross-service-websocket-candidate':
            print(f"  {edge['source_repository']}/{edge.get('call_file')}:{edge.get('call_line')} -> "
                  f"{edge['target_repository']}/{edge.get('endpoint_file')}:{edge.get('endpoint_line')} "
                  f"WEBSOCKET {edge.get('endpoint_path')} [inferred]{ambiguous}")
            continue
        contract = ' [contract]' if edge.get('match_evidence_type') == 'contract-candidate' else ''
        print(f"  {edge['source_repository']}/{edge['call_file']}:{edge['call_line']} -> "
              f"{edge['target_repository']}/{edge['endpoint_file']}:{edge['endpoint_line']} "
              f"{edge['method']} {edge['literal_path']} [inferred]{contract}{ambiguous}")
    if result['unmatched_calls']:
        print(f"  {len(result['unmatched_calls'])} call sites without cross-repository candidates (see --json for details)")
    if result.get('unmatched_grpc_calls'):
        print(f"  {len(result['unmatched_grpc_calls'])} gRPC call sites without cross-repository candidates (see --json for details)")
    if result.get('unmatched_graphql_calls'):
        print(f"  {len(result['unmatched_graphql_calls'])} GraphQL root fields without cross-repository candidates (see --json for details)")
    if result.get('unmatched_websocket_calls'):
        print(f"  {len(result['unmatched_websocket_calls'])} WebSocket call sites without cross-repository candidates (see --json for details)")
    for limit in result['limitations']:
        print(f"  note: {limit}")


@app.command(
    name="impact",
    help=(
        "what a change reaches: callers (transitively), affected endpoints, tests that reach it and symbols no test reaches, "
        "incompatible signature changes, a risk level with its reasons, and what the call graph could not see. "
        "e.g. aletheore impact src/app/billing.py:Billing.charge   or   aletheore impact --diff"
    ),
)
def impact(
    targets: Optional[list[str]] = typer.Argument(None, help="FILE or FILE:SYMBOL as in the scan; omit with --diff"),
    path_option: Optional[str] = _PATH_OPTION,
    diff: bool = typer.Option(False, "--diff", help="trace the change in the working tree (against HEAD), or against --base"),
    base: Optional[str] = typer.Option(None, "--base", help="with --diff: compare BASE...HEAD instead of the working tree"),
    depth: int = typer.Option(3, "--depth", min=1, max=10, help="how many caller hops to follow"),
    limit: int = typer.Option(200, "--limit", min=1, help="most callers to list (the total is always counted)"),
    candidates: int = typer.Option(25, "--candidates", min=0, help="most import and filename candidate tests to list, strongest first (0 lists all)"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
) -> None:
    from aletheore.change_impact import ImpactError, change_impact
    from aletheore.diff_symbols import DiffError, git_changes

    from aletheore.code_graph.source import evidence_on_index

    repo = Path(_resolve_path(".", path_option)).resolve()
    evidence = evidence_on_index(_load_evidence_or_exit(repo), repo, calls=True)  # calls from the code graph index when it is from this scan
    try:
        if base is not None and not diff:
            raise ImpactError("--base only applies with --diff")
        changes = git_changes(repo, base) if diff else None
        result = change_impact(evidence, repo, targets=targets or (), changes=changes, base_ref=base, depth=depth, limit=limit,
                               candidate_limit=candidates or None)
    except (ImpactError, DiffError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=False))
    else:
        _print_impact(result)


@app.command(
    name="coverage-diff",
    help=(
        "which added or changed lines no test ran, from a coverage report and the git diff. "
        "e.g. aletheore coverage-diff --base main --fail-under 80"
    ),
)
def coverage_diff(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    base: Optional[str] = typer.Option(None, "--base", help="compare BASE...HEAD instead of the working tree"),
    coverage: Optional[str] = typer.Option(
        None, "--coverage", metavar="PATH",
        help="coverage report (relative to the repository or absolute); conventional reports are detected automatically",
    ),
    fail_under: Optional[float] = typer.Option(
        None, "--fail-under", min=0, max=100, help="exit 1 if less than this percentage of the changed lines ran",
    ),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
) -> None:
    from aletheore.coverage_reports import discover_coverage_reports, infer_coverage_format, parse_coverage_report
    from aletheore.diff_symbols import DiffError
    from aletheore.patch_coverage import line_ranges, patch_changes, patch_coverage

    repo = Path(_resolve_path(path, path_option)).resolve()
    _checked_dir(str(repo))
    try:
        if coverage is not None:
            report_path = Path(coverage).expanduser()
            if not report_path.is_absolute():
                report_path = repo / report_path
            report_format = infer_coverage_format(report_path)
        else:
            found = discover_coverage_reports(repo)
            if not found:
                raise ValueError("no coverage report found at the usual paths; name one with --coverage PATH")
            report_path, report_format = found[0]
        report = parse_coverage_report(report_path, report_format, repo)
        result = patch_coverage(repo, report, report_path.resolve(), patch_changes(repo, base))
    except (DiffError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=2)

    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=False))
    else:
        if result["total"]:
            typer.echo(f"{result['covered']} of {result['total']} changed lines ran ({result['percent']}%)")
        else:
            typer.echo("No changed line is measured by the coverage report.")
        for file in result["files"]:
            if file["uncovered_lines"]:
                typer.echo(f"  {file['path']}: {line_ranges(file['uncovered_lines'])}")
        for heading, key in (("Changed but not in the report:", "not_in_report"),
                             ("Edited after the report was written, so its line numbers may be off:", "changed_after_report")):
            if result[key]:
                typer.echo(heading)
                for name in result[key]:
                    typer.echo(f"  {name}")
    # from the counts, not the rounded percentage: 2 of 3 must not pass 66.67
    if fail_under is not None and result["total"] and result["covered"] * 100 < fail_under * result["total"]:
        raise typer.Exit(code=1)


def _stdin_is_tty() -> bool:
    """Whether stdin is an interactive terminal (a seam tests can patch,
    since the test runner replaces sys.stdin itself)."""
    return bool(getattr(sys.stdin, "isatty", lambda: False)())


@app.command(
    name="runtime-error",
    help=(
        "resolve a stack trace (Python, Node, Java or Go) to the functions it names in this repo, "
        "e.g. pytest 2>&1 | aletheore runtime-error"
    ),
)
def runtime_error(
    path: str = typer.Argument(".", help="repository path (needs a prior `aletheore scan`)"),
    path_option: Optional[str] = _PATH_OPTION,
    trace_file: Optional[str] = typer.Option(None, "--file", help="read the stack trace from this file instead of stdin"),
    commit: Optional[str] = typer.Option(
        None, "--commit",
        help="the commit the crashing code was built from; frames in files that changed since it are downgraded",
    ),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
) -> None:
    from aletheore.runtime_resolve import CommitError, resolve_runtime_error

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    if trace_file is not None:
        try:
            text = Path(trace_file).expanduser().read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"error: could not read {trace_file}: {exc}", file=sys.stderr)
            raise typer.Exit(code=1)
    else:
        if _stdin_is_tty():
            # Typed in a terminal with nothing piped in, the read below
            # waits silently and looks frozen. Say what to do, then keep
            # reading so a pasted trace still works (#1983).
            print(
                "paste a stack trace, then press Ctrl-D "
                "(Ctrl-Z then Enter on Windows), or use --file",
                file=sys.stderr,
            )
        text = sys.stdin.read()
    try:
        result = resolve_runtime_error(evidence, text, commit=commit)
    except CommitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    if result is None:
        print("error: no stack frames found in the text given", file=sys.stderr)
        raise typer.Exit(code=1)
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
        return
    _print_resolved_trace(result)
    for cause in result.get("causes", []):
        print("caused by:")
        _print_resolved_trace(cause)


def _print_resolved_trace(result: dict) -> None:
    print(f"{result['exception_type']}: {result['exception_value']}".rstrip(": "))
    for entry in reversed(result["frames"]):  # innermost first
        frame, resolution = entry["frame"], entry["resolution"]
        where = f"{frame['file']}:{frame['line']}"
        if resolution["confidence"] == "unavailable":
            note = "library frame" if not frame["in_app"] else "not in this repo's scan"
            print(f"  {where}  [{note}]")
        elif resolution["confidence"] == "weak":
            print(f"  {where}  [weak] {resolution['suggestion']}")
        else:
            symbol = f" in {resolution['symbol']}" if resolution["symbol"] else ""
            shown_line = resolution["line"] or frame["line"]
            print(f"  {resolution['file']}:{shown_line}{symbol}  [{resolution['confidence']}]")
            if resolution["suggestion"]:
                print(f"      note: {resolution['suggestion']}")


@app.command(
    name="ingest-traces",
    help=(
        "read OpenTelemetry OTLP trace files (JSON or protobuf), map their HTTP spans onto the scanned endpoints and symbols, "
        "and store what real traffic reached; then ask with `aletheore query observed`, "
        "e.g. aletheore ingest-traces traces.jsonl"
    ),
)
def ingest_traces(
    traces: list[str] = typer.Argument(None, help="OTLP trace file(s) or director(ies) of .json/.jsonl/.ndjson (JSON) or .pb/.binpb (protobuf) files"),
    path_option: Optional[str] = typer.Option(
        None, "--path", help="repository the traces came from, default the current directory (needs a prior `aletheore scan`)"
    ),
    listen: Optional[int] = typer.Option(
        None, "--listen", help="instead of files, receive OTLP/HTTP traces on this port (0 picks a free one) until ctrl-c"
    ),
    host: str = typer.Option("127.0.0.1", "--host", help="with --listen: interface to bind (no authentication; keep it loopback)"),
    flush_seconds: float = typer.Option(10.0, "--flush-seconds", help="with --listen: how often to save what has arrived"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON summary instead of text (file mode only)"),
) -> None:
    from aletheore.trace_evidence.store import TraceStoreError, ingest

    repo = Path(_resolve_path(".", path_option)).resolve()
    if listen is not None:
        if not 0 <= listen <= 65535:
            print(f"error: --listen must be between 0 and 65535 (got {listen})", file=sys.stderr)
            raise typer.Exit(code=1)
        if as_json:
            print("error: --json cannot be used with --listen", file=sys.stderr)
            raise typer.Exit(code=1)
        if flush_seconds <= 0:
            print("error: --flush-seconds must be greater than zero", file=sys.stderr)
            raise typer.Exit(code=1)
        if traces:
            print("error: give trace files or --listen, not both", file=sys.stderr)
            raise typer.Exit(code=1)
        from aletheore.trace_evidence import live

        evidence = _load_evidence_or_exit(repo)
        try:
            doc = live.run(repo, evidence, host, listen, flush_seconds)
        except TraceStoreError as exc:
            print(f"error: {exc}", file=sys.stderr)
            raise typer.Exit(code=1)
        except OSError as exc:
            print(f"error: could not listen on {host}:{listen}: {exc}", file=sys.stderr)
            raise typer.Exit(code=1)
        spans = doc["spans"]
        print(f"saved {doc['read']['spans']} spans: {spans['http_server']} HTTP server spans, {spans['mapped']} mapped, {spans['unmapped']} unmapped")
        print("ask with: aletheore query observed [TARGET]")
        return
    if not traces:
        print("error: give OTLP trace files or directories, or --listen PORT", file=sys.stderr)
        raise typer.Exit(code=1)
    sources = [Path(t).expanduser().resolve() for t in traces]
    missing = [str(p) for p in sources if not p.exists()]
    if missing:
        print(f"error: not found: {', '.join(missing)}", file=sys.stderr)
        raise typer.Exit(code=1)
    evidence = _load_evidence_or_exit(repo)
    try:
        doc = ingest(repo, evidence, sources)
    except TraceStoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    if as_json:
        summary = {
            "read": doc["read"],
            "spans": doc["spans"],
            "endpoints_observed": len(doc["endpoints"]),
            "symbols_observed": len(doc["symbols"]),
            "unmapped_reasons": doc["unmapped_reasons"],
            "stored": ".aletheore/otel-traces.json",
        }
        print(json.dumps(summary, ensure_ascii=False))
        return
    spans = doc["spans"]
    print(
        f"read {doc['read']['spans']} spans from {doc['read']['files']} file(s): {spans['http_server']} HTTP server spans, "
        f"{spans['mapped']} mapped to an endpoint, {spans['ambiguous']} ambiguous, {spans['unmapped']} unmapped"
    )
    print(f"{len(doc['endpoints'])} endpoint(s) and {len(doc['symbols'])} symbol(s) observed")
    for reason, count in doc["unmapped_reasons"].items():
        print(f"  unmapped: {reason} x{count}")
    if doc["read"]["skipped_lines"]:
        print(f"  skipped {doc['read']['skipped_lines']} line(s) that were not valid JSON")
    for name in doc["read"]["not_otlp_json"]:
        print(f"  not OTLP traces: {name}")
    for name in doc["read"]["unreadable_files"]:
        print(f"  could not read: {name}")
    print("ask with: aletheore query observed [TARGET]")


@app.command(
    name="tests-for",
    help=(
        "every test file that exercises a file - via the import graph, its naming convention or a resolved call path "
        "- as one complete answer, e.g. aletheore tests-for src/click/_compat.py, or the tests for everything changed "
        "since a ref: aletheore tests-for --since main"
    ),
)
def tests_for(
    file: Optional[str] = typer.Argument(None, help="file path exactly as it appears in the scan (omit with --since)"),
    path: str = typer.Argument(".", help="repository path"),
    since: Optional[str] = typer.Option(
        None, "--since", help="select tests for every file changed since this git ref, committed or not"
    ),
    call_depth: Optional[int] = typer.Option(
        None,
        "--call-depth",
        help="how many resolved call hops to follow from the file's symbols (default: the built-in depth of 2)",
    ),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.tests_for import DEFAULT_CALL_DEPTH, TestsForError, call_graph_index
    from aletheore.tests_for import tests_for_data, tests_for_report
    from aletheore.tests_for import tests_for_since_data, tests_for_since_report

    from aletheore.code_graph.source import evidence_on_index

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = evidence_on_index(_load_evidence_or_exit(repo), repo, calls=True)  # imports and calls from the code graph index when it is from this scan
    try:
        depth = DEFAULT_CALL_DEPTH if call_depth is None else call_depth
        if depth < 1:
            raise TestsForError("--call-depth must be 1 or more")
        if file and since:
            raise TestsForError("give a file to look up, or --since REF, not both")
        graph = call_graph_index(evidence)
        if since:
            if as_json:
                typer.echo(json.dumps(tests_for_since_data(evidence, repo, since, call_depth=depth, graph=graph), ensure_ascii=False))
            else:
                print(tests_for_since_report(evidence, repo, since, call_depth=depth, graph=graph))
            return
        if not file:
            raise TestsForError("give a file to look up, or --since REF for every file changed since a ref")
        if as_json:
            typer.echo(json.dumps(tests_for_data(evidence, repo, file, call_depth=depth, graph=graph), ensure_ascii=False))
        else:
            print(tests_for_report(evidence, repo, file, call_depth=depth, graph=graph))
    except TestsForError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)


@app.command(
    help=(
        "every call site and reference to a function or class, across the whole repo, as one complete answer "
        "with the matching source line - e.g. aletheore usages parse_config --under src --exclude tests"
    )
)
def usages(
    symbol: str = typer.Argument(
        ..., help="function or class name as it appears in the scan; FILE:NAME or Class.method picks one definition"
    ),
    path: str = typer.Argument(".", help="repository path"),
    exclude: list[str] = typer.Option(
        [], "--exclude", help="leave out hits under a directory with this exact name, or in this exact file name; repeatable"
    ),
    under: list[str] = typer.Option([], "--under", help="only show hits below this directory; repeatable"),
    resolved_only: bool = typer.Option(
        False, "--resolved-only",
        help="list only the call sites the call graph resolved, not the textual matches (a definition the call graph cannot answer keeps its textual matches)",
    ),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.usages import UsagesError, usages_data, usages_report

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    try:
        _warn_unmatched_under(evidence, under)
        if as_json:
            typer.echo(json.dumps(usages_data(evidence, repo, symbol, exclude, under), ensure_ascii=False))
        else:
            print(usages_report(evidence, repo, symbol, exclude, under, resolved_only))
    except UsagesError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)


def _open_code_graph(repo: Path):
    """(store, freshness) for the repo's code graph index, or a one-line error and exit 1."""
    from aletheore.code_graph import queries
    from aletheore.code_graph.store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path

    if not repo.is_dir():
        print(f"error: path is not a directory: {repo}", file=sys.stderr)
        raise typer.Exit(code=1)
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
        if store.meta() is None:
            store.close()
            raise CodeGraphUnavailable("no code graph index")
    except CodeGraphUnavailable as exc:
        print(f"error: {exc}; run 'aletheore scan' first", file=sys.stderr)
        raise typer.Exit(code=1)
    try:
        evidence = load_evidence(repo)
    except (FileNotFoundError, IncompatibleEvidenceVersionError, MalformedEvidenceError):
        evidence = None
    fresh = queries.freshness(store, evidence, repo)
    if fresh["stale"]:
        print(f"warning: the code graph index may be stale ({fresh['reason']}); run 'aletheore scan'", file=sys.stderr)
    return store


def _one_symbol(store, selector: str, repo: Path | None = None):
    from aletheore.code_graph import queries

    try:
        found = queries.resolve_selector(store, selector, str(repo) if repo else None)
    except queries.GraphQueryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    if len(found) > 1:
        print(f"error: '{selector}' names {len(found)} definitions; pick one by its full id (FILE:NAME can still be ambiguous):", file=sys.stderr)
        for s in found:
            print(f"  {s.id}  ({s.kind}, {s.path}:{s.start_line})", file=sys.stderr)
        raise typer.Exit(code=1)
    return found[0]


def _edge_line(row: dict) -> str:
    return f"  {row['id'] or row['path'] + '::' + row['name'] + ' (unresolved)'}  [{row['confidence']}]  line {row['line']}"


@app.command(help="what a function does: ordered calls, guards, returns, raises and fields, from the scan")
def facts(
    target: str = typer.Argument(..., help="a repo-relative file path, or a function name (Class.method or just method)"),
    path: str = typer.Argument(".", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from dataclasses import asdict

    from aletheore.function_facts import store as facts_store
    from aletheore.function_facts.render import render_function

    repo = Path(_checked_dir(_resolve_path(path, path_option))).resolve()
    files = facts_store.load(repo)
    if not files:
        print("not indexed yet, run aletheore scan", file=sys.stderr)
        raise typer.Exit(code=1)
    wanted = target.replace("\\", "/").lstrip("./")
    by_file = [f for f in files if f.file == wanted]
    funcs = [fn for f in by_file for fn in f.functions] or [
        fn for f in files for fn in f.functions
        if fn.qualified_name == target or fn.qualified_name.endswith("." + target)
    ]
    if not funcs:
        why = {"too_large": "it is over 1 MB", "minified": "it looks minified", "unreadable": "it could not be read", "failed": "reading it failed"}
        skipped = next((why.get(f.skipped, f.skipped) for f in by_file if f.skipped), "")
        print(f"no facts for {target}" + (f": the scan skipped this file because {skipped}" if skipped else ""), file=sys.stderr)
        raise typer.Exit(code=1)
    if as_json:
        typer.echo(json.dumps([asdict(fn) for fn in funcs], ensure_ascii=False, indent=2))
        return
    for fn in funcs:
        print(render_function(fn, budget_chars=4000))
        print()


@app.command(help="what a symbol is, who calls it, what it calls and the tests that reach it, from the code graph index")
def explain(
    symbol: str = typer.Argument(..., help="a name, FILE:NAME, Class.method or a full path::name id"),
    path: str = typer.Argument(".", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.code_graph import queries

    repo = Path(_resolve_path(path, path_option)).resolve()
    store = _open_code_graph(repo)
    try:
        with store.snapshot():
            data = queries.explain(store, _one_symbol(store, symbol, repo))
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    sy = data["symbol"]
    print(f"{sy['id']}  ({sy['kind']}, {sy['path']}:{sy['start_line']}-{sy['end_line']}, {'public' if sy['public'] else 'not public'})")
    for label, key in (("Callers", "callers"), ("Callees", "callees")):
        block = data[key]
        by = ", ".join(f"{n} {c}" for c, n in sorted(block["by_confidence"].items()))
        print(f"\n{label} ({block['total']}{': ' + by if by else ''}):")
        for row in block["rows"]:
            print(_edge_line(row))
        if block["left_out"]:
            print(f"  ... {block['left_out']} more")
    print("\nTests reaching it: " + (", ".join(data["tests"]) if data["tests"] else "none found within two calls"))
    if data["signals"]:
        owners = ", ".join(o["email"] for o in data["signals"]["owners"][:3])
        print(f"File churn: {data['signals']['churn_count']} changes" + (f"; owners: {owners}" if owners else ""))
    if data["facts"]["total"]:
        print(f"\nRecorded inside it ({data['facts']['total']}):")
        for row in data["facts"]["rows"]:
            print(f"  {row['kind'].split('.', 1)[1]}  line {row['line']}  {row['name']}".rstrip())
        if data["facts"]["left_out"]:
            print(f"  ... {data['facts']['left_out']} more")
    for label, key in (("Referenced by, without a call", "referenced_by"), ("References, without a call", "references")):
        block = data.get(key) or {}
        if not block.get("total"):
            continue
        by = ", ".join(f"{n} {k}" for k, n in sorted(block["by_kind"].items()))
        print(f"\n{label} ({block['total']}: {by}):")
        for row in block["rows"]:
            print(_edge_line(row) + f"  {row['kind']}")
        if block["left_out"]:
            print(f"  ... {block['left_out']} more")
    if data["note"]:
        print(f"\nNote: {data['note']}")


@app.command(help="the chain of calls from one symbol to another, with each hop's confidence and the weakest hop")
def path(
    source: str = typer.Argument(..., help="where the chain starts: a name, FILE:NAME or Class.method"),
    target: str = typer.Argument(..., help="where it should end"),
    repo_path: str = typer.Argument(".", help="repository path"),
    any_direction: bool = typer.Option(False, "--any-direction", help="also walk calls backwards (relatedness, not a call chain)"),
    max_hops: int = typer.Option(12, "--max-hops", min=1, help="longest chain to look for"),
    references: bool = typer.Option(False, "--references", help="also step through references: base classes, type annotations, functions handed on as values"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.code_graph import queries

    repo = Path(_resolve_path(repo_path, path_option)).resolve()
    store = _open_code_graph(repo)
    try:
        with store.snapshot():
            a, b = _one_symbol(store, source, repo), _one_symbol(store, target, repo)
            data = queries.find_path(store, a.id, b.id, any_direction=any_direction, max_hops=max_hops, references=references)
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False))
        return
    if not data["found"]:
        print(f"No path from {a.id} to {b.id} within {max_hops} calls ({data['searched']} edges searched).")
        return
    print(f"{a.id} -> {b.id}: {len(data['hops'])} call(s)")
    for h in data["hops"]:
        kind = f" {h['kind']}" if h["kind"] not in ("calls", "imports") else ""
        print(f"  {h['src']} -> {h['dst']}  [{h['confidence']}{kind}]  {h['path']}:{h['line']}")
    if data["weakest"]:
        w = data["weakest"]
        print(f"Weakest hop: {w['src']} -> {w['dst']} [{w['confidence']}] at {w['path']}:{w['line']}")


@app.command(help="the symbols within a few calls of one symbol, from the code graph index")
def neighbors(
    symbol: str = typer.Argument(..., help="a name, FILE:NAME, Class.method or a full path::name id"),
    path: str = typer.Argument(".", help="repository path"),
    depth: int = typer.Option(2, "--depth", min=1, help="how many calls out to look"),
    up: bool = typer.Option(False, "--up", help="only callers"),
    down: bool = typer.Option(False, "--down", help="only callees"),
    references: bool = typer.Option(False, "--references", help="also follow references: base classes, type annotations, functions handed on as values"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.code_graph import queries

    if up and down:
        print("error: pass --up or --down, not both", file=sys.stderr)
        raise typer.Exit(code=1)
    repo = Path(_resolve_path(path, path_option)).resolve()
    store = _open_code_graph(repo)
    try:
        with store.snapshot():
            sy = _one_symbol(store, symbol, repo)
            data = queries.neighbors(store, sy.id, depth, "up" if up else "down" if down else "both", references=references)
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False))
        return
    print(f"{sy.id}: {data['direction']}, depth {depth}")
    if not data["levels"]:
        print("  nothing within that range")
    for lvl in data["levels"]:
        print(f"\nDepth {lvl['depth']} ({lvl['total']}):")
        for n in lvl["nodes"]:
            print(f"  {n['id']}  [{n['confidence']}]")
        if lvl["left_out"]:
            print(f"  ... {lvl['left_out']} more")


@app.command(
    help=(
        "find where names are defined and print the matching functions with their source, "
        "e.g. aletheore locate 'write_usage HelpFormatter'"
    )
)
def locate(
    query: str = typer.Argument(..., help="names to look for, as plain words"),
    path: str = typer.Argument(".", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    from aletheore.code_locator import locate_data, locate_result

    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    if as_json:
        data = locate_data(evidence, repo, query)
        typer.echo(json.dumps(data, ensure_ascii=False))
        matched = bool(data["matches"])
    else:
        report, matched = locate_result(evidence, repo, query)
        print(report)
    if not matched:
        # Same convention as `usages`: nothing found is a non-zero exit.
        raise typer.Exit(code=1)


@app.command(help="import source-to-sink paths from a SARIF 2.1.0 report")
def ingest_sarif(
    report: str = typer.Argument(..., help="SARIF report produced by a local analysis tool"),
    path: str = typer.Option(".", "--path", help="repository the report refers to"),
) -> None:
    from aletheore.dataflow_evidence import DataflowError, import_sarif

    repo = Path(_checked_dir(path)).resolve()
    try:
        result = import_sarif(report, repo)
    except DataflowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    typer.echo(json.dumps({"paths_imported": len(result["paths"]), **result["coverage"],
                           "stored": ".aletheore/dataflow.json"}, ensure_ascii=False))


@app.command(help="show scan-graph and imported source-to-sink paths, optionally filtered by file or line")
def query_dataflow(
    target: Optional[str] = typer.Argument(None, help="file path or file:line to match"),
    path: str = typer.Option(".", "--path", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    from aletheore.dataflow_evidence import DataflowError, query_dataflow

    repo = Path(_checked_dir(path)).resolve()
    try:
        result = query_dataflow(repo, target)
    except DataflowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise typer.Exit(code=1)
    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=False))
        return
    typer.echo(f"{len(result['paths'])} source-to-sink path(s)")
    for index, row in enumerate(result["paths"], 1):
        hops = [row.get("source", {}), *row.get("hops", []), row.get("sink", {})]
        chain = " -> ".join(f"{hop.get('file')}:{hop.get('line') or '?'}" for hop in hops)
        typer.echo(f"{index}. {row.get('tool')}:{row.get('rule_id')} {chain}")
        if row.get("message"):
            typer.echo(f"   {row['message']}")
        guard = row.get("guard")
        if isinstance(guard, dict) and isinstance(guard.get("status"), str):
            typer.echo(f"   Guard proof: {guard['status']}")
        for hop in row.get("hops") or []:
            bindings = hop.get("bindings") if isinstance(hop, dict) else None
            if not isinstance(bindings, list) or not bindings:
                continue
            parts = []
            for item in bindings[:8]:
                if not isinstance(item, dict):
                    continue
                parameter = item.get("parameter") or "(no parameter)"
                parts.append(f"{str(item.get('argument') or '?')[:60]} -> {str(parameter)[:60]} [{item.get('status') or 'unknown'}]")
            complete = "" if hop.get("bindings_complete") else " (incomplete)"
            typer.echo(f"   {hop.get('file')}:{hop.get('line') or '?'} binds {', '.join(parts)}{complete}")


@app.command("dataflow-edges", help="show argument-to-parameter and return-to-caller edges across resolved calls")
def dataflow_edges(
    target: Optional[str] = typer.Argument(None, help="file, function name, or FILE:LINE to match"),
    path: str = typer.Option(".", "--path", help="repository path"),
    language: list[str] = typer.Option([], "--language", "-l", help="only this language; repeatable"),
    status: Optional[str] = typer.Option(None, "--status", help="only edges with this status: exact, inferred or unknown"),
    kind: Optional[str] = typer.Option(None, "--kind", help="only this kind: argument, receiver, return or call"),
    follow: Optional[str] = typer.Option(None, "--from", help="FILE:LINE of a call: follow its values across functions"),
    max_hops: int = typer.Option(12, "--max-hops", min=1, max=64, help="longest path --from follows"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    from aletheore.static_analysis.graph_dataflow_edges import (
        LANGUAGES,
        export_dataflow_edges,
        filter_records,
        trace,
    )

    if status not in {None, "exact", "inferred", "unknown"}:
        print("error: --status must be exact, inferred or unknown", file=sys.stderr)
        raise typer.Exit(code=2)
    if kind not in {None, "argument", "receiver", "return", "call"}:
        print("error: --kind must be argument, receiver, return or call", file=sys.stderr)
        raise typer.Exit(code=2)
    unknown_languages = sorted(set(language) - set(LANGUAGES))
    if unknown_languages:
        print(f"error: unsupported language(s) {', '.join(unknown_languages)}; choose from {', '.join(LANGUAGES)}",
              file=sys.stderr)
        raise typer.Exit(code=2)
    repo = Path(path).resolve()
    if not repo.is_dir():
        print(f"error: {path} is not a directory", file=sys.stderr)
        raise typer.Exit(code=1)
    document = export_dataflow_edges(repo, languages=language or None)
    if follow is not None:
        try:
            result = trace(document, follow, max_hops=max_hops)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            raise typer.Exit(code=2)
        if as_json:
            typer.echo(json.dumps(result, ensure_ascii=False))
            return
        typer.echo(f"{len(result['paths'])} data-flow path(s) from {follow}")
        for index, row in enumerate(result["paths"], 1):
            typer.echo(f"{index}. weakest link: {row['weakest']}")
            for hop in row["hops"]:
                typer.echo("   " + _dataflow_edge_line(hop))
        for stop in result["stops"]:
            unknown = stop["unknown"]
            where = unknown.get("call") or {}
            typer.echo(f"stopped at {where.get('file')}:{where.get('line')}: {unknown['reason']} ({unknown.get('detail', '')})")
        return
    result = filter_records(document, target, status, kind)
    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=False))
        return
    typer.echo(f"{len(result['edges'])} data-flow edge(s), {len(result['unknown'])} unknown")
    for record in result["edges"]:
        typer.echo(_dataflow_edge_line(record))
    for record in result["unknown"]:
        where = record.get("call") or {}
        candidates = ", ".join(f"{item['function']} ({item['file']}:{item['line']})" for item in record.get("candidates", []))
        typer.echo(f"unknown {record['kind']} at {where.get('file')}:{where.get('line')}: {record['reason']}"
                   + (f"; candidates: {candidates}" if candidates else "")
                   + (f"; {record['detail']}" if record.get("detail") else ""))
    if result["coverage"]["truncated"]:
        typer.echo(f"note: stopped after {result['coverage']['limit']} records")


def _dataflow_edge_line(record: dict) -> str:
    frm, to = record.get("from") or {}, record.get("to") or {}
    if record["kind"] == "return":
        use = to.get("binding", "")
        targets = ", ".join(to.get("targets") or [])
        return (f"[{record['status']}] return {frm.get('expression')!r} from {frm.get('function')} ({frm.get('file')}:"
                f"{frm.get('line')}) -> {use}{(' ' + targets) if targets else ''} at {to.get('file')}:{to.get('line')}")
    return (f"[{record['status']}] {record['kind']} {frm.get('expression')!r} at {frm.get('file')}:{frm.get('line')} -> "
            f"{to.get('function')}({to.get('parameter')}) at {to.get('file')}:{to.get('parameter_line') or to.get('line')}")


@app.command(help="show statically matched message producer and consumer destinations")
def messaging(
    path: str = typer.Argument(".", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
    path_option: Optional[str] = _PATH_OPTION,
) -> None:
    repo = Path(_resolve_path(path, path_option)).resolve()
    evidence = _load_evidence_or_exit(repo)
    rows = ((evidence.get("repository") or {}).get("event_messaging") or {})
    if as_json:
        typer.echo(json.dumps(rows, ensure_ascii=False))
        return
    if rows.get("checked") is not True:
        typer.echo("event messaging was not checked in this scan; run 'aletheore scan' again")
        return
    links = rows.get("links") or []
    typer.echo(f"{len(links)} statically matched producer/consumer destination(s)")
    for row in links:
        typer.echo(f"{row['broker']}:{row['destination']} ({len(row['producers'])} producer(s), {len(row['consumers'])} consumer(s))")
        for role, key in (("producer", "producers"), ("consumer", "consumers")):
            for site in row.get(key) or []:
                symbol = f" ({site['symbol']})" if site.get("symbol") else ""
                typer.echo(f"  {role} {site.get('file')}:{site.get('line')}{symbol}")


def _with_live_file_intent(repo: Path, evidence: dict, data: dict, target: str) -> dict:
    """A file the stored scan did not reach (a repo too big for its time budget) is computed now, for that file alone."""
    wanted = target.replace("\\", "/").lstrip("./") if target else ""
    modules = [m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path") == wanted]
    if not modules or any(row.get("file") == wanted for row in data.get("symbols", [])):
        return data
    from aletheore.symbol_intent import build_symbol_intent
    live = build_symbol_intent(repo, modules)
    if not live.get("checked") or not live.get("symbols"):
        return data
    return {**data, "checked": True, "symbols": [*data.get("symbols", []), *live["symbols"]]}


def _intent_coverage_note(coverage: dict) -> str | None:
    """Say so when the history scan covered only part of the repository (it stops at a time or size limit)."""
    reasons = []
    if coverage.get("shallow_history"):
        reasons.append("this is a shallow clone, so older history is missing")
    if coverage.get("time_limited"):
        reasons.append("the history scan hit its time limit")
    if coverage.get("symbols_truncated"):
        reasons.append("the symbol cap was reached")
    if any(isinstance(row, dict) and row.get("reason") == "file cap reached" for row in coverage.get("files_skipped") or []):
        reasons.append("the file cap was reached")
    if not reasons:
        return None
    return (f"Partial coverage: {coverage.get('files_blame_checked', 0)} file(s) checked; " + ", ".join(reasons) +
            ". Symbols outside that part show no history here; --json has the full coverage block.")


@app.command(help="show blame-linked commit and ADR context for current symbols")
def intent(
    target: Optional[str] = typer.Argument(None, help="symbol name or file path to filter"),
    path: str = typer.Option(".", "--path", help="repository path"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    evidence = _load_evidence_or_exit(Path(path).resolve())
    data = ((evidence.get("git") or {}).get("symbol_intent") or
            {"checked": False, "reason": "symbol intent has not been recorded", "symbols": [], "coverage": {}})
    if target:
        data = _with_live_file_intent(Path(path).resolve(), evidence, data, target)
        needle = target.casefold().replace("\\", "/")
        symbols = [row for row in data.get("symbols", []) if
                   needle in row.get("file", "").casefold() or needle in row.get("symbol", "").casefold() or
                   any(needle in c.get("summary", "").casefold() for c in row.get("commits", [])) or
                   any(needle in d.get("title", "").casefold() or needle in d.get("id", "").casefold()
                       for d in row.get("decisions", []))]
        data = {**data, "symbols": symbols, "query": target}
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False))
        return
    if not data.get("checked"):
        typer.echo(data.get("reason", "symbol intent was not checked"))
        return
    typer.echo(f"{len(data['symbols'])} symbol(s) with history or decision links")
    note = _intent_coverage_note(data.get("coverage") or {})
    if note:
        typer.echo(note)
    for row in data["symbols"]:
        typer.echo(f"{row['file']}:{row['start_line']} {row['symbol']}")
        for commit in row.get("commits", []):
            typer.echo(f"  {commit['sha'][:12]} {commit['summary']}")
        for adr in row.get("decisions", []):
            typer.echo(f"  ADR {adr['id']}: {adr['title']} ({adr['confidence']})")


@app.command(
    help=(
        "compare two air.json files. Exit codes: 0 = no gate failed, 1 = a --fail-on-new-* gate failed, "
        "2 = usage or input error (missing file, invalid JSON, wrong schema)"
    )
)
def diff(
    old: str = typer.Argument(..., help="path to the baseline air.json"),
    new: str = typer.Argument(..., help="path to the comparison air.json"),
    full: bool = typer.Option(False, "--full", help="show the full raw diff instead of the curated summary"),
    output_format: str = typer.Option(
        "json", "--format", help="output format: 'json' (default) or 'sarif' for code-scanning tools"
    ),
    fail_on_new_secrets: bool = typer.Option(
        False,
        "--fail-on-new-secrets",
        help="exit 1 if a new real (non-placeholder) secret finding appears",
    ),
    fail_on_new_vulnerabilities: bool = typer.Option(
        False,
        "--fail-on-new-vulnerabilities",
        help=(
            "exit 1 if a new dependency vulnerability finding appears (not enforced, with a note, "
            "when the vulnerability check was skipped in either snapshot)"
        ),
    ),
    fail_on_new_layer_violations: bool = typer.Option(
        False,
        "--fail-on-new-layer-violations",
        help="exit 1 if a new layer-convention violation appears",
    ),
) -> None:
    raise typer.Exit(
        code=_diff(
            old,
            new,
            full,
            fail_on_new_secrets,
            fail_on_new_vulnerabilities,
            fail_on_new_layer_violations,
            output_format,
        )
    )


@app.command(help="check a report's file:line citations against a repository's evidence")
def verify(
    report: str = typer.Argument(..., help="path to a markdown report to check"),
    repo_path: str = typer.Option(".", "--path", help="repository the report's citations refer to"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
) -> None:
    """Works on a report from any tool, not just aletheore's own audit -
    it only reads the report's text and the repo's own air.json, both of
    which are just files. Exits 1 if any citation can't be verified, for
    use as a CI gate on hand-written or third-party reports too.
    With --json, prints each citation and its result as JSON."""
    _checked_dir(repo_path)
    raise typer.Exit(code=_verify(report, repo_path, as_json=as_json))


@app.command(
    help=(
        "run an MCP server scoped to a repository; it re-scans in the background "
        "when source files change unless --no-watch is given"
    )
)
def mcp(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
    agent: Optional[str] = typer.Option(
        None,
        "--agent",
        help="provider for the aletheore_answer tool; that tool is registered only when --agent is given",
    ),
    no_watch: bool = typer.Option(
        False,
        "--no-watch",
        help=(
            "do not re-scan in the background when source files change "
            f"(same as {WATCH_ENV_VAR}=0); always off under --profile nav regardless of this flag"
        ),
    ),
    profile: str = typer.Option(
        "full",
        "--profile",
        help=(
            "tool set to expose: full (every tool, with background watching), nav (three "
            "code-navigation tools, small enough to load up front, with background watching off) or "
            "router (one tool, aletheore_ask, that picks the right query; watching off) or "
            "lean (the router plus nine direct code tools, about a fifth of full's definitions; watching off)"
        ),
    ),
) -> None:
    if profile not in ("full", "nav", "router", "lean"):
        _stderr_console.print(
            _markup('[bold red]error:[/bold red] unknown profile {}; choose full, nav, router or lean', repr(profile))
        )
        raise typer.Exit(code=2)
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    _workspace_guard(path, yes)
    # Real audit finding (Flash Review): `--profile nav` silently disabled
    # watching with no indication - --no-watch's own help text describes
    # watching as the default, and nothing said choosing nav also turns it
    # off. A one-line note here, only when the user didn't already say
    # --no-watch (so it's genuinely a consequence of the profile, not
    # something they already asked for), makes it visible instead of silent.
    if profile == "nav" and not no_watch:
        # stderr: stdout is the JSON-RPC channel from here on.
        _stderr_console.print(
            "[dim]--profile nav does not watch for file changes; re-run the scan yourself after edits, "
            "or use --profile full for background watching.[/dim]"
        )
    raise typer.Exit(code=_mcp(path, agent, watch=not no_watch and profile == "full", profile=profile))


@app.command(
    name="mcp-install",
    help="write MCP client config so a coding agent auto-launches this repo's MCP server",
)
def mcp_install(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help=(
            "skip questions: the 'Write these? [y/N]' list shown in a terminal when no --target is given, "
            "and the check for folders that don't look like a project"
        ),
    ),
    target: list[str] = typer.Option(
        [],
        "--target",
        help=(
            "which client(s) to configure (default: all); one of: "
            f"{', '.join([*_MCP_CLIENT_CONFIGS.keys(), 'codex-cli', *_GLOBAL_MCP_CLIENTS.keys()])}"
        ),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="show which config files would be created, merged into, or left unchanged without writing anything",
    ),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    if not dry_run:
        _workspace_guard(path, yes)
    raise typer.Exit(code=_mcp_install(path, target, yes, dry_run=dry_run))


@app.command(help="run a live local dashboard scoped to a repository")
def dashboard(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    yes: bool = _YES_OPTION,
    port: int = typer.Option(8420, "--port", help="port to serve the dashboard on"),
    export: Optional[str] = typer.Option(None, "--export", help="write the architecture map to one standalone HTML file instead of serving it"),
    no_source: bool = typer.Option(False, "--no-source", help="with --export, leave the code out so the file is safe to share"),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    if export:
        from aletheore.map_export import export_html

        try:
            written = export_html(Path(path).resolve(), Path(export), include_source=not no_source)
        except RuntimeError as exc:
            _stderr_console.print(_markup("[bold red]error:[/bold red] {}", str(exc)))
            raise typer.Exit(code=1)
        console.print(_markup("Wrote {} ({} KB). Open it in any browser; it needs no server.", str(written), written.stat().st_size // 1024))
        raise typer.Exit(code=0)
    _workspace_guard(path, yes)
    raise typer.Exit(code=_dashboard(path, port))


@app.command(help="run low-impact DAST checks against a running application you are authorized to test")
def dast(
    path: str = typer.Argument(".", help="repository path with mapped API endpoints"),
    path_option: Optional[str] = _PATH_OPTION,
    base_url: Optional[str] = typer.Option(
        None,
        "--base-url",
        help="root URL of the authorized running instance, e.g. http://localhost:8000",
    ),
    timeout: float = typer.Option(
        5.0,
        "--timeout",
        min=0.1,
        max=MAX_DAST_TIMEOUT_SECONDS,
        help="request timeout in seconds",
    ),
    openapi_spec: Optional[str] = typer.Option(
        None,
        "--openapi",
        help="local OpenAPI 3.x or Swagger 2.0 JSON/YAML file; GET routes are added to mapped routes",
    ),
    headers: list[str] = typer.Option(
        [],
        "--header",
        help="request header as 'Name: value' (repeatable); credentials are not saved to findings",
    ),
    output_format: str = typer.Option("json", "--format", help="result format: json or sarif"),
    output: Optional[str] = typer.Option(None, "--output", help="write to this file instead of the default .aletheore/dast path"),
    crawl: bool = typer.Option(False, "--crawl", help="discover same-origin HTML links and GET forms"),
    render_javascript: bool = typer.Option(
        False, "--render-javascript", help="render pages with optional Playwright to discover client-side links (requires --crawl and Chromium)",
    ),
    max_pages: int = typer.Option(50, "--max-pages", min=1, max=200, help="maximum HTML pages to visit when --crawl is enabled"),
    max_depth: int = typer.Option(2, "--max-depth", min=0, max=5, help="maximum same-origin link depth when --crawl is enabled"),
    allow_write_methods: bool = typer.Option(
        False, "--allow-write-methods", help="allow POST/PUT/PATCH/DELETE probes; these may change server data",
    ),
    request_bodies: Optional[str] = typer.Option(
        None, "--request-bodies", help="local JSON body map; required together with --allow-write-methods",
    ),
    role_headers: list[str] = typer.Option(
        [], "--role-header", help="role credential as 'role=Name: value'; use 'anonymous=' for no credentials (repeatable)",
    ),
    access_rules: Optional[str] = typer.Option(
        None, "--access-rules", help="local JSON map of GET routes to allowed role names",
    ),
    template_report: Optional[str] = typer.Option(
        None,
        "--template-report",
        help="import a JSONL template report and keep only findings on this target origin; does not run the scanner",
    ),
    legacy_template_report: Optional[str] = typer.Option(
        None,
        "--nuclei-report",
        hidden=True,
        help="legacy alias for --template-report",
    ),
    run_template_checks: bool = typer.Option(
        False,
        "--extended-http-checks",
        help="run optional local HTTP templates against this explicitly authorized base URL with strict request bounds; templates may send state-changing HTTP methods",
    ),
    template_scan_timeout: int = typer.Option(
        90,
        "--extended-timeout",
        min=1,
        max=300,
        help="maximum wall time in seconds for --extended-http-checks",
    ),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    if base_url is None:
        console.print("[bold red]error:[/bold red] --base-url is required. Supply the root URL of an application you are authorized to assess.")
        console.print("\n  aletheore dast . --base-url http://localhost:8000", style="cyan")
        raise typer.Exit(code=1)
    if template_report is not None and legacy_template_report is not None:
        console.print("[bold red]error:[/bold red] use only one template report option")
        raise typer.Exit(code=1)
    template_report = template_report or legacy_template_report
    raise typer.Exit(
        code=_dast(
            path, base_url, timeout, openapi_spec, headers, output_format, output,
            crawl, max_pages, max_depth, allow_write_methods, request_bodies,
            role_headers, access_rules, render_javascript, template_report, run_template_checks,
            template_scan_timeout,
        )
    )


@app.command(name="cloud-report", help="import a bounded, redacted cloud-posture report")
def cloud_report(
    report: str = typer.Argument(..., help="JSON-OCSF report generated by a separately authorized assessment"),
    output: Optional[str] = typer.Option(None, "--output", help="write normalized JSON to this file; otherwise print it"),
) -> None:
    """Import external posture evidence; this command never accesses cloud credentials or APIs."""
    try:
        normalized = import_prowler_ocsf(Path(report).expanduser())
    except (OSError, ValueError) as exc:
        _stderr_console.print(_markup("[bold red]error:[/bold red] {}", exc))
        raise typer.Exit(code=1)
    rendered = json.dumps(normalized, indent=2, sort_keys=True)
    if output:
        destination = Path(output).expanduser().resolve()
        source = Path(report).expanduser().resolve()
        if destination == source:
            _stderr_console.print("[bold red]error:[/bold red] output must not replace the source report")
            raise typer.Exit(code=1)
        try:
            destination.write_text(rendered + "\n", encoding="utf-8")
        except OSError as exc:
            _stderr_console.print(_markup("[bold red]error:[/bold red] output could not be written: {}", exc))
            raise typer.Exit(code=1)
        console.print(_markup("Imported {} failed cloud check(s) to {}.", normalized["summary"]["failed_checks_imported"], destination))
    else:
        typer.echo(rendered)


@app.command(help="GET-only live health check of mapped API endpoints")
def healthcheck(
    path: str = typer.Argument(".", help="repository path"),
    path_option: Optional[str] = _PATH_OPTION,
    # Optional rather than required so the missing case can explain itself.
    # Typer's own required-option error is a bare "Missing option
    # '--base-url'", which says nothing about what a base URL is for here -
    # this command probes endpoints already mapped in evidence against a
    # *running* instance, so the value is the root of a server the user has
    # started, not the repository and not a URL found in the code.
    base_url: Optional[str] = typer.Option(
        None,
        "--base-url",
        help="base URL of the running instance to check, e.g. http://localhost:8000",
    ),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON instead of the text report"),
) -> None:
    path = _resolve_path(path, path_option)
    _checked_dir(path)
    if base_url is None:
        _stderr_console.print(
            "[bold red]error:[/bold red] --base-url is required - it is the root URL of a "
            "*running* instance of this repo, which healthcheck probes using the endpoints "
            "already mapped in .aletheore/air.json."
        )
        _stderr_console.print("\n  aletheore healthcheck . --base-url http://localhost:8000", style="cyan")
        _stderr_console.print(
            "\nOnly GET endpoints are probed, and no request body is ever sent.", style="dim"
        )
        raise typer.Exit(code=1)
    raise typer.Exit(code=_healthcheck(path, base_url, as_json=as_json))


config_app = typer.Typer(help="manage local CLI preferences")
app.add_typer(config_app, name="config")

hook_app = typer.Typer(help="commands for coding-agent hooks")
app.add_typer(hook_app, name="hook")


@hook_app.command(
    "pre-read",
    help="PreToolUse hook for Read: denies a full re-read of a file that is unchanged on disk "
    "since the agent already read it in full this session. Opt-in via ALETHEORE_READ_GUARD=1; "
    "silent and a no-op otherwise, and never fails.",
)
def hook_pre_read() -> None:
    from aletheore.read_guard import main_pre as hook_main

    hook_main()


@hook_app.command(
    "post-read",
    help="PostToolUse hook for Read: records a file's current on-disk hash after a full read so "
    "a later identical read can be recognized as redundant. Opt-in via ALETHEORE_READ_GUARD=1; "
    "silent and a no-op otherwise, and never fails.",
)
def hook_post_read() -> None:
    from aletheore.read_guard import main_post as hook_main

    hook_main()


@hook_app.command(
    "evidence",
    help="PreToolUse/PostToolUse hook: tells the agent what the scan knows about a file it is about to edit "
    "or has just read (importers, reach, tests, owner, churn). Once per file per session; silent when the "
    "scan has nothing to say, and never fails. Prefer the settings from `evidence-snippet`, which call the "
    "fast module entry point instead of this command.",
)
def hook_evidence(
    mode: str = typer.Option("inject", "--mode", help="inject (short block) or pointer (one line)"),
) -> None:
    from aletheore.evidence_hook import main as hook_main

    hook_main(["--mode", mode])


@hook_app.command(
    "evidence-snippet",
    help="print the Claude Code settings.json hooks block that turns the evidence hook on",
)
def hook_evidence_snippet(
    mode: str = typer.Option("inject", "--mode", help="inject (short block) or pointer (one line)"),
) -> None:
    import json as _json

    if mode not in ("inject", "pointer"):
        _stderr_console.print(_markup('[bold red]error:[/bold red] unknown mode {}; choose inject or pointer', repr(mode)))
        raise typer.Exit(code=2)
    entry = lambda matcher: [{"matcher": matcher, "hooks": [python_hook("aletheore.evidence_hook", "--mode", mode)]}]  # noqa: E731
    typer.echo(
        _json.dumps(
            {"hooks": {"PreToolUse": entry("Edit|MultiEdit|Write"), "PostToolUse": entry("Read")}}, indent=2
        )
    )

from aletheore.tokens_cli import tokens_app  # noqa: E402

app.add_typer(tokens_app, name="tokens")

from aletheore.shield_cli import shield_app  # noqa: E402

app.add_typer(shield_app, name="shield")


_COUNCIL_INSTALL_HINT = "Council could not load: {name} is missing from this install. Reinstall Aletheore: pip install --upgrade --force-reinstall aletheore"
# What a person does first, in that order; the rest of Council's commands follow in the order Council defines them.
_COUNCIL_FIRST = ("setup", "start", "rooms", "invite-link", "requests", "approve-join", "reject-join", "join-link", "join", "view",
                  "say", "ask", "discuss", "agents", "status")


class _CouncilGroup(typer.core.TyperGroup):
    """`aletheore council ...`: Council's own commands, loaded only when something asks for them.

    Importing Council costs about a second, so the real command tree is built on first use. Until then (and if its packages are
    missing from a damaged install) this group has no subcommands, which the menus and --help handle."""

    _real = None

    def _load(self):
        if self._real is None:
            from typer.main import get_command

            from aletheore.council.cli import app as council_app

            self._real = get_command(council_app)
        return self._real

    @property
    def commands(self) -> dict:
        try:
            real = self._load().commands
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] == "aletheore":
                raise  # a broken Aletheore install must show up, not look like a missing package
            return {}  # a package is missing from this install: no subcommands, and --help still works
        first = [name for name in _COUNCIL_FIRST if name in real]
        return {name: real[name] for name in [*first, *(n for n in real if n not in first)]}

    @commands.setter
    def commands(self, value) -> None:  # click assigns one while building the group; the real commands come from Council
        pass

    def list_commands(self, ctx):
        return list(self.commands)

    def get_command(self, ctx, cmd_name):
        return self.commands.get(cmd_name)

    def parse_args(self, ctx, args):
        ctx.args = list(args)  # Council's own parser handles its options, including --help
        return []

    def invoke(self, ctx):
        try:
            real = self._load()
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] == "aletheore":
                raise
            hint = _COUNCIL_INSTALL_HINT.format(name=exc.name)
            if ctx.args in ([], ["--help"], ["-h"]):  # asking what it is must work even when a package is missing
                console.print("Usage: aletheore council [OPTIONS] COMMAND [ARGS]...", markup=False)
                console.print(hint, markup=False)
                raise typer.Exit(code=0)
            console.print(hint, markup=False)
            raise typer.Exit(code=1)
        # standalone_mode=False makes click return a command's exit code instead of exiting with it, and this group's own caller
        # ignores the return value: without this a refused registration code or an unreachable server would exit 0.
        code = real.main(args=list(ctx.args), prog_name="aletheore council", standalone_mode=False)
        if isinstance(code, int) and not isinstance(code, bool) and code:
            raise typer.Exit(code=code)
        return code


council_app = typer.Typer(cls=_CouncilGroup, help="a sealed room where people and their coding agents work together")


@council_app.callback()
def _council_callback() -> None:
    pass


app.add_typer(council_app, name="council", help="a sealed room where people and their coding agents work together")


@config_app.command(
    "crash-reporting",
    help="show or change whether unhandled CLI errors are reported to Aletheore",
)
def config_crash_reporting(
    state: Optional[str] = typer.Argument(
        None, help="'on' or 'off' - omit to show the current state"
    ),
) -> None:
    env_override = crash_reporting_env_override()
    if state is None:
        current = "on" if is_crash_reporting_enabled() else "off"
        console.print(_markup('Crash reporting: {}', current))
        if env_override is not None:
            stored = "on" if stored_crash_reporting_enabled() else "off"
            console.print(
                _markup('(set by the ALETHEORE_CRASH_REPORTING={} environment variable, which overrides the saved preference: {})', env_override, stored)
            )
        raise typer.Exit(code=0)

    normalized = state.strip().lower()
    if normalized not in ("on", "off"):
        _stderr_console.print(_markup("[bold red]error:[/bold red] expected 'on' or 'off', got '{}'", state))
        raise typer.Exit(code=1)

    if not set_crash_reporting_enabled(normalized == "on"):
        _stderr_console.print(
            "[bold red]error:[/bold red] could not save the preference "
            "(is the config directory writable?); crash reporting was not changed"
        )
        raise typer.Exit(code=1)
    console.print(_markup('[bold green]Crash reporting turned {}.[/bold green]', normalized))
    if env_override is not None:
        effective = "on" if is_crash_reporting_enabled() else "off"
        console.print(
            _markup('Note: the ALETHEORE_CRASH_REPORTING={} environment variable overrides this setting, so crash reporting stays {} while it is set.', env_override, effective)
        )


def _plain_width() -> int:
    """Columns available to plain command output: the terminal's width, or 100 when there is no terminal."""
    return max(shutil.get_terminal_size((100, 24)).columns, 40)


def _skill_line(meta: skill_hub.SkillMeta, width: int) -> str:
    """`id  Title` on one line: the id is never cut unless it alone is wider than the line, the title gives way."""
    from aletheore import ui

    head = f"{meta.skill_id}  "
    if len(head) >= width - 1:
        return ui.truncate(meta.skill_id, width)
    return head + ui.truncate(meta.title, width - len(head))


_EXTRAS_MIN_WIDTH = 70  # below this a third line per result would wrap or crowd the list, so it is left out


def _skill_extras_line(meta: skill_hub.SkillMeta, width: int) -> str | None:
    """`    needs: a, b; also: x, y` for a skill that requires something or has alternates; None when it has
    neither or the terminal is narrow. The full lists are always in the MCP search result."""
    from aletheore import ui

    if width < _EXTRAS_MIN_WIDTH:
        return None
    parts = []
    if meta.requires:
        parts.append("needs: " + ", ".join(meta.requires))
    alternates = getattr(meta, "alternates", None)
    if alternates:
        parts.append("also: " + ", ".join(alternates))
    if not parts:
        return None
    return "    " + ui.truncate("; ".join(parts), width - 4)


skill_hub_app = typer.Typer(help="browse and manage Aletheore Hallbook, the skill hub")
app.add_typer(skill_hub_app, name="hallbook")
# The feature was called "skill-hub" before the rename to Hallbook. Kept as a
# hidden alias so existing scripts keep working without a second name in --help.
app.add_typer(skill_hub_app, name="skill-hub", hidden=True)


def _hallbook_error(message: str) -> None:
    """Print `error: ...` the way every other command does (text escaped, never wrapped) and exit 1."""

    _stderr_console.print(_markup('[bold red]error:[/bold red] {}', message), soft_wrap=True)
    raise typer.Exit(code=1)


def _check_category_or_exit(category: Optional[str]) -> None:
    try:
        skill_hub.check_category(category)
    except ValueError as exc:
        _hallbook_error(str(exc))


def _skill_not_found(skill_id: str) -> None:
    """`error: skill not found: x` with up to five ids it may have meant, then exit 1."""
    message = f"skill not found: {skill_id}"
    suggestions = skill_hub.suggest_skill_ids(skill_id)
    if suggestions:
        message += ". Did you mean: " + ", ".join(suggestions) + "?"
    _hallbook_error(message)


@skill_hub_app.command("list", help="list curated and custom skills")
def skill_hub_list(
    category: Optional[str] = typer.Option(None, "--category", help="filter to one category"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    # typer.echo, not console.print: titles come from skill frontmatter (or a
    # custom skill's file name) and must not be parsed as Rich markup.
    _check_category_or_exit(category)
    metas = skill_hub.list_skills(category)
    if as_json:
        payload = [
            {
                "skill_id": meta.skill_id,
                "title": meta.title,
                "category": meta.category,
                "shelf": meta.shelf,
                "description": meta.description,
                "license": meta.license,
                "quality": meta.quality,
            }
            for meta in metas
        ]
        typer.echo(json.dumps(payload, ensure_ascii=False))
        return
    # A pipe gets every line whole; a terminal gets lines cut to its width so none wraps.
    width = _plain_width() if sys.stdout.isatty() else None
    for meta in metas:
        line = f"{meta.skill_id}  {meta.title}"
        typer.echo(line if width is None else _skill_line(meta, width))


@skill_hub_app.command("get", help="print a skill's content")
def skill_hub_get(skill_id: str) -> None:
    try:
        skill = skill_hub.get_skill(skill_id)
    except skill_hub.SkillNotFoundError as exc:
        _skill_not_found(str(exc))
    # Raw write, not console.print: Rich would parse the body as markup
    # (deleting bracketed text like "[borkweb/skills]", or raising
    # MarkupError on a stray "[/x]") and hard-wrap long lines. The output
    # must be the skill body byte for byte, so no extra newline either when
    # the body already ends with one.
    typer.echo(skill.content, nl=not skill.content.endswith("\n"))


@skill_hub_app.command("categories", help="show the shelves and categories, with skill counts")
def skill_hub_categories(
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    overview = skill_hub.list_overview()
    if as_json:
        typer.echo(json.dumps(overview, ensure_ascii=False))
        return
    for shelf in overview:
        typer.echo(f"{shelf['title']} ({shelf['skills']})")
        for entry in shelf["categories"]:
            typer.echo(f"  {entry['category']}  {entry['skills']}")


@skill_hub_app.command("search", help="find skills by what you are about to do, e.g. 'flaky test'")
def skill_hub_search(
    query: list[str] = typer.Argument(..., help="words describing the task"),
    category: Optional[str] = typer.Option(None, "--category", help="only search this category"),
    limit: int = typer.Option(10, "--limit", min=1, max=50, help="maximum results"),
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    _check_category_or_exit(category)
    text = " ".join(query).strip()
    if len(text) < 2 or not skill_hub._tokens(text):
        _hallbook_error("the search needs at least 2 characters, or a few words describing the task (for example: flaky test)")
    capped = skill_hub.cap_query(text)
    if capped != text:
        typer.echo(f"Note: the query was cut to its first {len(capped)} characters.", err=True)
    results = skill_hub.search_skills(capped, category=category, limit=limit)
    if as_json:
        # Ranking order, untruncated. The cut-query note above already went to stderr,
        # so stdout is only the JSON array ("[]" when nothing matched).
        payload = [
            {
                "skill_id": meta.skill_id,
                "title": meta.title,
                "category": meta.category,
                "description": meta.description,
                "shelf": meta.shelf,
                "license": meta.license,
                "quality": meta.quality,
                "alternates": list(meta.alternates),
            }
            for meta in results
        ]
        typer.echo(json.dumps(payload, ensure_ascii=False))
        return
    if not results:
        typer.echo("No skills matched. Try fewer or different words, or run 'aletheore hallbook categories'.")
        return
    from aletheore import ui

    width = _plain_width()
    for meta in results:
        typer.echo(_skill_line(meta, width))
        if " ".join(meta.description.split()):
            typer.echo("    " + ui.truncate(meta.description, width - 4))
        extras = _skill_extras_line(meta, width)
        if extras:
            typer.echo(typer.style(extras, dim=True))


@skill_hub_app.command(
    "snippet", help="print the short instruction to paste into AGENTS.md / CLAUDE.md so your agent uses Hallbook"
)
def skill_hub_snippet() -> None:
    typer.echo(skill_hub.AGENT_INSTRUCTION_SNIPPET, nl=False)


@skill_hub_app.command(
    "suggest",
    help="suggest a Hallbook skill for a UserPromptSubmit hook (reads JSON on stdin)",
    context_settings={"help_option_names": ["-h", "--help"]},
)
def skill_hub_suggest(
    mode: str = typer.Option("hint", "--mode", help="hint or inject"),
) -> None:
    # One implementation for the Typer command and the fast pre-import path.
    from aletheore.hallbook_hook import main

    main(["--mode", mode])


@skill_hub_app.command(
    "hook", help="print the Claude Code UserPromptSubmit settings snippet to paste"
)
def skill_hub_hook(
    mode: str = typer.Option("hint", "--mode", help="hint or inject"),
) -> None:
    if mode not in skill_hub.HOOK_MODES:
        _stderr_console.print(
            _markup("[bold red]error:[/bold red] unknown mode '{}'; use one of: {}", mode, ', '.join(skill_hub.HOOK_MODES)),
            soft_wrap=True,
        )
        raise typer.Exit(code=2)
    settings = {
        "hooks": {
            "UserPromptSubmit": [{"hooks": [python_hook("aletheore.hallbook_hook", "--mode", mode)]}]
        }
    }
    typer.echo(json.dumps(settings, ensure_ascii=False))
    typer.echo(
        "Paste this into .claude/settings.json (project) or ~/.claude/settings.json (user).",
        err=True,
    )


@skill_hub_app.command("files", help="list a skill's companion files (references, scripts, templates)")
def skill_hub_files(
    skill_id: str,
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    try:
        skill_hub.get_skill(skill_id)
    except skill_hub.SkillNotFoundError as exc:
        _skill_not_found(str(exc))
    files, total = skill_hub.list_skill_files(skill_id)
    if as_json:
        typer.echo(json.dumps({"skill": skill_id, "files": files, "total": total}, ensure_ascii=False))
        return
    if not files:
        typer.echo("No companion files.")
        return
    for rel in files:
        typer.echo(rel)
    if total > len(files):
        typer.echo(f"... and {total - len(files)} more (showing the first {len(files)}).")


@skill_hub_app.command("get-file", help="print one companion file of a skill")
def skill_hub_get_file(skill_id: str, path: str) -> None:
    try:
        text = skill_hub.read_skill_file(skill_id, path)
    except skill_hub.SkillNotFoundError as exc:
        _skill_not_found(str(exc))
    except skill_hub.SkillFileError as exc:
        _hallbook_error(str(exc))
    typer.echo(text, nl=not text.endswith("\n"))


def _info_field(label: str, value: str, width: int) -> list[str]:
    """`Label    value`, wrapped under the value; a long unbroken value (a URL) stays whole so it can be copied."""
    import textwrap

    head = f"{label:<11}"
    return textwrap.wrap(
        value, width=max(width, len(head) + 20), initial_indent=head, subsequent_indent=" " * len(head),
        break_long_words=False, break_on_hyphens=False,
    ) or [head.rstrip()]


def _print_skill_info(info: dict, width: int) -> None:
    from aletheore import ui

    typer.echo(ui.truncate(info["title"], width))
    typer.echo(info["skill_id"])
    typer.echo("")
    if info["custom"]:
        typer.echo("This is a custom skill you added: its text is yours, it is not vetted by Aletheore,")
        typer.echo("and there is no licence information for it.")
        return
    rows = [
        ("Shelf", info["shelf_title"] or "none"),
        ("Category", info["category"]),
        ("License", info["license"] or "not recorded"),
        ("Copyright", info["copyright"] or skill_hub.NOT_RECORDED),
        ("Source", info["source_url"] or "not recorded"),
        ("Needs", ", ".join(info["requires"]) or "nothing"),
        ("Files", f"{info['files_total']} ({info['scripts']} {'script' if info['scripts'] == 1 else 'scripts'})"),
    ]
    for label, value in rows:
        for line in _info_field(label, value, width):
            typer.echo(line)
    typer.echo("")
    import textwrap

    typer.echo(textwrap.fill(
        f"Full licence text: aletheore hallbook info {info['skill_id']} --licence", width=max(width, 40),
        break_long_words=False, break_on_hyphens=False,
    ))


def _print_catalogue_summary(width: int) -> None:
    summary = skill_hub.catalogue_summary()
    typer.echo(f"Hallbook catalogue: {summary['total']} skills")
    typer.echo("")
    typer.echo("Licences")
    for licence, count in summary["licenses"]:
        typer.echo(f"  {licence:<14}{count}")
    typer.echo("")
    typer.echo("Shelves")
    for shelf in summary["shelves"]:
        typer.echo(f"  {shelf['title']:<18}{shelf['skills']}")
    typer.echo("")
    typer.echo("Copyright holders and sources for every skill are in:")
    typer.echo(summary["notice_path"] if summary["notice_present"] else f"{summary['notice_path']} (not found)")
    typer.echo("")
    typer.echo("Details of one skill: aletheore hallbook info SKILL")


@skill_hub_app.command("info", help="show a skill's licence, copyright holder and source (no argument: the catalogue in numbers)")
def skill_hub_info(
    skill: Optional[str] = typer.Argument(
        None, help="a skill id such as debugging/systematic-debugging, or its bare name if that is unambiguous"
    ),
    licence: bool = typer.Option(False, "--licence", "--license", help="print the skill's full licence text"),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="print machine-readable JSON (cannot be combined with --licence)",
    ),
) -> None:
    if as_json and licence:
        _hallbook_error("--json cannot be combined with --licence")
    width = _plain_width()
    if skill is not None:
        skill = skill.strip()
        if not skill:
            _hallbook_error("a skill name is required, for example: aletheore hallbook info debugging/systematic-debugging")
    if skill is None:
        if licence:
            _hallbook_error("--licence needs a skill: aletheore hallbook info SKILL --licence")
        if as_json:
            typer.echo(json.dumps(skill_hub.catalogue_summary(), ensure_ascii=False))
            return
        _print_catalogue_summary(width)
        return
    skill_id, suggestions = skill_hub.resolve_skill_id(skill)
    if skill_id is None:
        if suggestions and "/" not in skill and all(s.split("/", 1)[-1] == skill for s in suggestions):
            _hallbook_error(f"'{skill}' is ambiguous. Use the full id: " + ", ".join(suggestions))
        _skill_not_found(skill)
    if licence:
        if skill_id.startswith(skill_hub._CUSTOM_PREFIX):
            typer.echo(f"{skill_id} is a custom skill you added: there is no licence information for it.")
            return
        try:
            text = skill_hub.skill_license_text(skill_id)
        except skill_hub.SkillNotFoundError:
            _skill_not_found(skill_id)
        if text is None:
            try:
                spdx = skill_hub.skill_info(skill_id)["license"] or "not recorded"
            except skill_hub.SkillNotFoundError:
                _skill_not_found(skill_id)
            typer.echo(f"{skill_id} ships no licence file. Its SPDX licence id is {spdx}.")
            return
        typer.echo(text, nl=not text.endswith("\n"))
        return
    try:
        info = skill_hub.skill_info(skill_id)
    except skill_hub.SkillNotFoundError:
        _skill_not_found(skill_id)
    if as_json:
        typer.echo(json.dumps(info, ensure_ascii=False))
        return
    _print_skill_info(info, width)


_ADD_NAME_HELP = (
    "name for the skill: letters, digits, - and _, up to 64 characters. It is stored as custom/NAME"
)
_ADD_FILE_HELP = (
    "a markdown file with the skill's instructions (UTF-8 text, up to 1 MB; frontmatter is optional)"
)


@skill_hub_app.command("add", help="add a custom skill from a local markdown file")
def skill_hub_add(
    name: str = typer.Argument(..., help=_ADD_NAME_HELP),
    file: Path = typer.Argument(..., help=_ADD_FILE_HELP),
) -> None:
    try:
        content = skill_hub.read_custom_skill_source(file)
        skill_hub.sanitize_skill_name(name)
        warnings = skill_hub.custom_skill_warnings(content)
        skill_id, note = skill_hub.add_custom_skill_with_sync(name, content)
    except ValueError as exc:
        _hallbook_error(str(exc))
    for warning in warnings:
        _stderr_console.print(_markup('[bold]WARNING:[/bold] {}.', warning), soft_wrap=True)
    console.print(_markup('[bold green]Added custom skill[/bold green] {}', skill_id))
    if note:
        typer.echo(note)


@skill_hub_app.command("remove", help="remove a custom skill")
def skill_hub_remove(name: str) -> None:
    try:
        existed, note = skill_hub.remove_custom_skill_with_sync(name)
    except ValueError as exc:
        _hallbook_error(str(exc))
    if existed:
        console.print(_markup('[bold green]Removed custom skill[/bold green] custom/{}', name))
    else:
        console.print(_markup('custom/{} was not present - nothing to remove.', name))
    if note:
        typer.echo(note)


@app.command(help="authenticate with GitHub via device flow and save a personal API token")
def login() -> None:
    from aletheore.credentials import DEFAULT_CREDENTIALS_PATH, has_api_key, save_api_token
    from aletheore.device_auth import (
        DeviceFlowError,
        mint_cli_token,
        mint_personal_token,
        poll_for_access_token,
        request_device_code,
        resolve_installation,
    )

    # A purely local check (no network round-trip, unlike status()'s whoami
    # call) - just enough to tell the user up front that a token is already
    # saved, before running the whole device flow. Previously this command
    # gave no sign it knew a token already existed until after a brand new
    # one had already been minted and saved.
    if has_api_key(
        "ALETHEORE_API_TOKEN", "aletheore-managed-audit", credentials_path=DEFAULT_CREDENTIALS_PATH
    ):
        console.print("A token is already saved locally - continuing will replace it.\n")

    import os as _os

    if _os.environ.get("ALETHEORE_API_URL"):
        console.print(
            _markup('[yellow]Using ALETHEORE_API_URL={} instead of app.aletheore.com (for testing against your own server).[/yellow]\n', _os.environ['ALETHEORE_API_URL'])
        )

    try:
        code = request_device_code()
        console.print("First, authenticate with GitHub:")
        console.print(_markup('  1. Go to: [bold]{}[/bold]', code.verification_uri))
        console.print(_markup('  2. Enter code: [bold cyan]{}[/bold cyan]', code.user_code))
        console.print("Waiting for authorization...")
        github_token = poll_for_access_token(code)

        # Hostname plus a short machine id: two machines that share a hostname must not replace each other's token
        # (the server treats an identical label as "the same machine logging in again").
        import uuid

        # ALETHEORE_LOGIN_LABEL lets two test "machines" on one computer log in without replacing each other.
        label = _os.environ.get("ALETHEORE_LOGIN_LABEL") or f"{socket.gethostname()}-{uuid.getnode() & 0xFFFF:04x} (device flow)"

        # Mint and save a personal token before any installation lookup.
        # This has no dependency on an Aletheore GitHub App installation, so
        # it is what lets an account with zero installations still log in
        # for Hallbook purposes. It is best-effort, though: a Hallbook
        # failure (network error, the endpoint 404ing before it is deployed,
        # a timeout, the per-account token cap or rate limit) must never
        # block a paid user's managed-audit login below, so any failure here
        # is a warning and the installation block still runs.
        personal_token_saved = False
        try:
            personal_token = mint_personal_token(github_token, label)
            save_api_token("aletheore-personal", personal_token)
            personal_token_saved = True
        except Exception as exc:  # noqa: BLE001 - best-effort by design
            console.print(
                _markup('[bold yellow]warning:[/bold yellow] Hallbook personal login unavailable right now ({}) - continuing without it.', type(exc).__name__)
            )

        if personal_token_saved:
            console.print(
                "[dim]Custom skills you add sync to your Aletheore account and are available on your other machines.[/dim]"
            )
            # Pull-merge custom skills from the server now that a personal
            # token exists. Never raises (see skill_hub_sync), so it cannot
            # affect the login outcome. Skipped without a personal token:
            # there is nothing to pull or push with.
            from aletheore import skill_hub_sync

            skill_hub_sync.pull_merge_custom_skills()

        # Installation resolution (for the managed-audit token) is
        # best-effort from here on: a GitHub account with no Aletheore
        # installation must not make the whole command exit non-zero
        # when the personal token above already satisfies login. Only
        # the specific "no installations found" DeviceFlowError is
        # downgraded to a warning here - any other failure in this block
        # (a genuine network error, a bad response, etc.) still propagates
        # to the outer handlers below exactly as before.
        installation_account_login: str | None = None
        try:
            resolved = resolve_installation(github_token)
            if isinstance(resolved, dict):
                installation = resolved
            else:
                console.print("Multiple paid installations found - pick one:")
                for index, candidate in enumerate(resolved, start=1):
                    console.print(_markup('  {}. {}', index, candidate['account_login']))
                while True:
                    try:
                        raw = input(f"Enter a number [1-{len(resolved)}]: ").strip()
                    except EOFError:
                        console.print("[bold red]error:[/bold red] no interactive input to choose an installation")
                        raise typer.Exit(code=1)
                    if raw.isdigit() and 1 <= int(raw) <= len(resolved):
                        installation = resolved[int(raw) - 1]
                        break
                    console.print(
                        _markup('[bold red]error:[/bold red] enter a number between 1 and {}', len(resolved))
                    )

            token = mint_cli_token(github_token, installation["installation_id"], label)
            save_api_token("aletheore-managed-audit", token)
            installation_account_login = installation["account_login"]
        except DeviceFlowError:
            if not personal_token_saved:
                # Neither token was saved, so nothing about this login
                # succeeded - say so instead of claiming a Hallbook login.
                console.print(
                    "[bold red]error:[/bold red] No Aletheore GitHub App installation "
                    "found, and Hallbook login is unavailable right now - nothing "
                    "was saved. Retry in a moment."
                )
                raise typer.Exit(code=1)
            console.print(
                "[bold yellow]warning:[/bold yellow] No Aletheore GitHub App "
                "installation found - install it for the full feature set; "
                "you're logged in for Hallbook."
            )

        if installation_account_login is not None:
            console.print(
                _markup('[bold green]Logged in.[/bold green] Token saved for [bold]{}[/bold]. This replaces any previously saved token.', installation_account_login)
            )
            console.print(HOSTED_EMBEDDINGS_DISCLOSURE)
        else:
            console.print(
                "[bold green]Logged in.[/bold green] Personal token saved for Hallbook."
            )
    except DeviceFlowError as exc:
        console.print(_markup('[bold red]error:[/bold red] {}', exc))
        raise typer.Exit(code=1) from exc
    except httpx.HTTPStatusError as exc:
        # The server answered with an error status, so the connection is fine: show its reason instead of a
        # misleading "check your connection" hint.
        from aletheore.device_auth import describe_login_http_error

        console.print(_markup('[bold red]error:[/bold red] {}', describe_login_http_error(exc)), soft_wrap=True)
        raise typer.Exit(code=1) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        console.print(_markup('[bold red]error:[/bold red] login failed ({}: {}) - check your connection and retry', type(exc).__name__, exc))
        raise typer.Exit(code=1) from exc


def _logout_revoke_failed(exc: Exception, all_devices: bool) -> None:
    """The server-side revoke did not go through. For --all-devices that is an error (keep the token so the user can
    retry); for a plain logout it is a warning and the local token is still removed."""
    if all_devices:
        # The user asked to revoke every token. Removing the only local token now would leave nothing to
        # authenticate a retry with, and the other tokens would stay valid. Keep it.
        console.print(
            _markup("[bold red]error:[/bold red] couldn't revoke your personal tokens on the server ({}). You are still logged in on this machine; retry `aletheore logout --all-devices` when you are online.", type(exc).__name__)
        )
        raise typer.Exit(code=1) from exc
    # A plain offline logout must still log the user out locally;
    # the server-side revoke failing is a warning, not a blocker.
    console.print(
        _markup("[bold yellow]warning:[/bold yellow] couldn't revoke the personal token on the server ({}) - it was removed from this machine, but it has no expiry and stays valid on the server until it is revoked. To revoke it, log in again and run `aletheore logout --all-devices`.", type(exc).__name__)
    )


def _revoke_managed_audit_token_best_effort() -> None:
    """Revokes the locally saved managed-audit token on the server so a login/logout cycle does not leak an active
    token toward the installation's cap. Never blocks logout: any failure prints one line and the caller still clears
    the local token. Only the token saved by `aletheore login` is revoked, never one supplied via ALETHEORE_API_TOKEN."""
    import aletheore.credentials as credentials
    from aletheore.device_auth import revoke_managed_audit_token

    managed_token = credentials._load_saved_key("aletheore-managed-audit", credentials.DEFAULT_CREDENTIALS_PATH)
    if not managed_token:
        return
    try:
        revoke_managed_audit_token(managed_token)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return  # already revoked on the server; nothing left to do
        reason = f"HTTP {exc.response.status_code}"
    except Exception as exc:  # noqa: BLE001 - best-effort by design
        reason = type(exc).__name__
    else:
        return
    console.print(
        _markup("[bold yellow]warning:[/bold yellow] couldn't revoke the CLI token on the server ({}) - it was removed from this machine but may still count toward your token limit. You can revoke it in the dashboard at https://aletheore.com.", reason)
    )


@app.command(help="clear the locally saved managed-audit and Hallbook tokens")
def logout(
    all_devices: bool = typer.Option(
        False, "--all-devices", help="also revoke every personal token on the server, not just this one"
    ),
) -> None:
    import aletheore.credentials as credentials

    # Both slots: the managed-audit token and the Hallbook personal token.
    # status() reports them independently, and a user running logout
    # expects to be logged out of both.
    personal_slot = "aletheore-personal"
    # Revoke server-side first, while the token still exists locally. Same
    # guarded read status() uses: never prompts, since logout is not an
    # interactive ask-for-a-token moment.
    personal_token: str | None = None
    if credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN",
        personal_slot,
        credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
    ):
        personal_token = credentials.get_api_key(
            "ALETHEORE_PERSONAL_TOKEN",
            personal_slot,
            credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
            prompt_fn=lambda _msg: "",
        )
    if personal_token:
        from aletheore.device_auth import revoke_personal_token

        try:
            revoke_personal_token(personal_token, all_devices=all_devices)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                _logout_revoke_failed(exc, all_devices)
            # 401: the server already revoked this token (for example by an earlier logout elsewhere), so there is
            # nothing left to revoke; fall through and clear the dead token from this machine.
        except Exception as exc:  # noqa: BLE001 - best-effort by design
            _logout_revoke_failed(exc, all_devices)
    elif all_devices:
        # --all-devices needs a personal token to authenticate the revoke-all
        # call. With none saved (even if a managed-audit token is), there is
        # nothing to authenticate with, so say so instead of silently logging
        # out locally and skipping the revoke the user explicitly asked for.
        console.print(
            "Not logged in to Hallbook - nothing to revoke. Any managed-audit login on this machine was left as it is; "
            "run `aletheore logout` (without --all-devices) to remove that too."
        )
        return

    _revoke_managed_audit_token_best_effort()

    removed_any = False
    for slot in ("aletheore-managed-audit", personal_slot):
        if credentials.clear_api_key(slot, credentials_path=credentials.DEFAULT_CREDENTIALS_PATH):
            removed_any = True
    if removed_any:
        console.print("[bold green]Logged out.[/bold green] Saved tokens removed.")
    else:
        console.print("Not logged in - nothing to clear.")


# (name, the executables its static_analysis wrapper looks up, install hint)
_DOCTOR_SCANNERS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("semgrep", ("semgrep",), "pipx install semgrep"),
    ("gosec", ("gosec",), "go install github.com/securego/gosec/v2/cmd/gosec@latest"),
    ("bandit", ("bandit",), "pipx install bandit"),
    ("trivy", ("trivy",), "see https://trivy.dev/docs/latest/getting-started/installation/"),
    ("pmd", ("pmd",), "see https://docs.pmd-code.org/latest/pmd_userdocs_installation.html"),
    ("bearer", ("bearer",), "see https://docs.bearer.com/reference/installation/"),
    ("joern", ("joern", "joern-parse", "joern-export", "gosrc2cpg"), "see https://docs.joern.io/installation/"),
    ("checkov", ("checkov",), "pipx install checkov"),
    ("prowler", ("prowler",), "pipx install prowler"),
    (
        "sonar-scanner",
        ("sonar-scanner",),
        "see https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/scanners/sonarscanner/",
    ),
)


def _doctor_item(name: str, path: str | None) -> dict:
    return {"name": name, "found": path is not None, "path": os.path.abspath(path) if path else None}


def _doctor_report() -> dict:
    """Locate everything Aletheore can use. Nothing is executed and nothing touches the network."""
    try:
        git_path = git_executable()
    except FileNotFoundError:
        git_path = None
    # Only the local CLI adapters have something to locate. The API adapters are configured by key, and
    # ollama's is_available() makes an HTTP request, which this command must not do.
    agents = [
        _doctor_item(adapter.name, shutil.which(adapter.executable) if adapter.is_available() else None)
        for adapter in KNOWN_ADAPTERS
        if hasattr(adapter, "executable")
    ]
    scanners = []
    for name, executables, hint in _DOCTOR_SCANNERS:
        paths = [shutil.which(executable) for executable in executables]
        item = _doctor_item(name, paths[0] if all(paths) else None)
        if not item["found"]:
            item["install_hint"] = hint
        scanners.append(item)
    ollama = _doctor_item("ollama", shutil.which("ollama"))
    if not ollama["found"]:
        ollama["install_hint"] = "see https://ollama.com/download"
    return {
        "python": {"name": "python", "found": True, "path": sys.executable, "version": platform.python_version()},
        "git": _doctor_item("git", git_path),
        "agents": agents,
        "scanners": scanners,
        "semantic_index": ollama,
    }


@app.command(help="report which agent CLIs, optional scanners, and Ollama are installed")
def doctor(
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    report = _doctor_report()
    # typer.echo, not the Rich console: one line per item, never wrapped, and paths are never read as markup.
    if as_json:
        typer.echo(json.dumps(report, indent=2))
        return

    def _line(item: dict) -> str:
        if item["found"]:
            state = f"found      {item['path']}"
        else:
            state = "not found"
            if "install_hint" in item:
                state += f" - install: {item['install_hint']}"
        return f"  {item['name']:<14} {state}"

    python = report["python"]
    typer.echo(f"Python {python['version']}  {python['path']}")
    typer.echo(_line(report["git"]))
    typer.echo("Agent CLIs")
    for item in report["agents"]:
        typer.echo(_line(item))
    typer.echo("Optional scanners")
    for item in report["scanners"]:
        typer.echo(_line(item))
    typer.echo("Semantic index (aletheore index falls back to OpenAI if Ollama is unavailable)")
    typer.echo(_line(report["semantic_index"]))


@app.command(help="show installed version, update availability, and login state")
def status(
    as_json: bool = typer.Option(False, "--json", help="print machine-readable JSON"),
) -> None:
    import aletheore.credentials as credentials

    installed_version = _installed_version()
    version_note = (
        "couldn't check for updates"
        if installed_version == "unknown"
        else _check_for_update(installed_version)
    )
    env_override = crash_reporting_env_override()
    crash_reporting_enabled = is_crash_reporting_enabled()

    who = None
    managed_audit_logged_in = credentials.has_api_key(
        "ALETHEORE_API_TOKEN",
        "aletheore-managed-audit",
        credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
    )
    if managed_audit_logged_in:
        token = credentials.get_api_key(
            "ALETHEORE_API_TOKEN",
            "aletheore-managed-audit",
            credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
            prompt_fn=lambda _msg: "",
        )
        who = _fetch_whoami(token)

    # Independent of the managed-audit/installation check above: Hallbook
    # login only needs the personal token slot, which login() now always
    # saves regardless of whether any Aletheore GitHub App installation
    # was found. No network round-trip here (unlike the whoami call
    # above) - there is no installation-scoped identity endpoint for a
    # bare personal token, so this is a purely local presence check.
    hallbook_logged_in = credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN",
        "aletheore-personal",
        credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
    )

    if as_json:
        # Never include the token itself.
        typer.echo(json.dumps({
            "version": installed_version,
            "update": version_note,
            "crash_reporting": {"enabled": crash_reporting_enabled, "env_override": env_override},
            "managed_audit": {
                "logged_in": managed_audit_logged_in,
                "verified": who is not None,
                "account_login": who.get("account_login") if who else None,
                "plan": who.get("plan") if who else None,
            },
            "hallbook": {"logged_in": hallbook_logged_in},
        }, indent=2))
        return

    console.print(_markup('Aletheore v{} ({})', installed_version, version_note))

    crash_reporting_state = "on" if crash_reporting_enabled else "off"
    if env_override is not None:
        crash_reporting_state += (
            f" (set by ALETHEORE_CRASH_REPORTING={env_override}, which overrides the saved preference)"
        )
    elif crash_reporting_state == "off":
        crash_reporting_state += " (run 'aletheore config crash-reporting on' to enable)"
    console.print(_markup('Crash reporting: {}', crash_reporting_state))

    if not managed_audit_logged_in:
        console.print("Not logged in - run [bold]aletheore login[/bold]")
    elif who is None:
        console.print("A token is saved locally, but it couldn't be verified right now.")
    else:
        console.print(
            _markup('Logged in as: [bold]{}[/bold] ({} plan)', who.get('account_login', '?'), who.get('plan', '?'))
        )

    if hallbook_logged_in:
        console.print("Hallbook: logged in")
    else:
        console.print("Hallbook: not logged in - run [bold]aletheore login[/bold]")


def main() -> None:
    # Windows: PEP 528 already forces UTF-8 for the literal interactive
    # console since Python 3.6, but that guarantee doesn't extend to
    # redirected/piped output (`aletheore scan > out.txt`, or any non-tty
    # stdout) - those fall back to the OS's legacy locale-default codepage,
    # the exact same gap already fixed for file I/O throughout this
    # codebase (see write_evidence). Every print()/console.print() call
    # here can carry non-ASCII, repo-derived content (file paths, endpoint
    # routes, exception messages, commit metadata), so stdout/stderr are
    # pinned to UTF-8 once, here, rather than passing encoding at each of
    # this CLI's dozens of individual print() call sites. errors=
    # "backslashreplace" (not the default "strict") means a
    # still-unencodable byte degrades to a visible escape in the rare
    # non-UTF-8-terminal case, matching this file's off-crash-path
    # printed-error philosophy, rather than crashing the CLI while it's
    # trying to report an unrelated error.
    from aletheore._launcher import configure_stdio

    configure_stdio()

    # A deleted working directory (a removed git worktree, a cleaned-up
    # scratch dir) makes os.getcwd() raise FileNotFoundError, and every
    # command resolves a relative path (the default "." included) through
    # it - so each one would otherwise die in Path.resolve() with a raw
    # traceback and a crash report for what is a user environment problem,
    # not an Aletheore bug (Sentry ALETHEORE-CLI-2). Checked once here,
    # before Sentry initialises, so nothing is reported.
    try:
        os.getcwd()
    except OSError:  # FileNotFoundError on POSIX; a plain OSError (WinError 3) on Windows
        _stderr_console.print(
            "[bold red]error:[/bold red] the current working directory no "
            "longer exists. cd into an existing directory and run the "
            "command again."
        )
        raise SystemExit(1)

    init_cli_sentry()
    # With crash reporting off (the env var or the saved preference) there is
    # nothing to disclose, and a read-only command must not write
    # preferences.json just to remember that.
    if is_crash_reporting_enabled() and not has_shown_crash_reporting_notice():
        # Product decision (2026-10-08, closing the privacy-stance tension
        # the backward PR audit of #915-977 flagged on PR #961): stays
        # opt-out (on by default), but both disclosure points - this one
        # and the per-crash one below - must say explicitly that ONLY
        # crash data is ever reported, not general usage/telemetry, so
        # "on by default" is never mistaken for broader tracking.
        _stderr_console.print(
            "[dim]Aletheore monitors for crashes only - never general "
            "usage - to help fix bugs across environments we can't all "
            "test. Disable with `aletheore config crash-reporting off`.[/dim]"
        )
        # Show the notice during a preview without creating a preferences file.
        args = sys.argv[1:]
        if "--" in args:
            args = args[:args.index("--")]
        if not (args[:1] == ["mcp-install"] and "--dry-run" in args):
            mark_crash_reporting_notice_shown()

    try:
        app()
    except BrokenPipeError:
        # A consumer such as `head` can close its pipe before the CLI finishes.
        # Replace the stream to prevent a second exception during Python's final flush.
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        raise SystemExit(0)
    except (OSError, UnicodeError) as exc:
        _stderr_console.print(Text(f"error: {exc}"))
        raise SystemExit(1) from exc
    except (typer.Exit, click.exceptions.Exit, SystemExit, KeyboardInterrupt):
        raise
    except Exception as exc:
        if is_crash_reporting_enabled():
            # A broken Sentry SDK environment (no network, a bad DSN after
            # a future rotation, etc.) must never replace or mask the
            # user's real crash with a second, unrelated one - reporting
            # is a side effect, not a precondition for the exception
            # continuing to propagate normally.
            try:
                sentry_sdk.capture_exception(exc)
            except Exception:
                # A broken Sentry SDK environment (no network, a bad DSN
                # after a future rotation, etc.) must never replace or
                # mask the user's real crash - but silently swallowing it
                # entirely gave no way to notice the capture path itself
                # is broken (ast_pattern.py already fixed this exact
                # "except: pass" pattern once, for the same reason - see
                # its own comment on the convention). Diagnostic only, to
                # stderr; the user's real exception still propagates
                # unchanged below.
                _stderr_console.print(
                    "[dim]Note: could not report this crash to Aletheore.[/dim]"
                )
            else:
                _stderr_console.print(
                    "\n[dim]This crash report (error details, stack trace, "
                    "OS and Python version) was sent to help fix it. No "
                    "usage data is collected. Disable with "
                    "`aletheore config crash-reporting off`.[/dim]"
                )
        raise


if __name__ == "__main__":
    main()
