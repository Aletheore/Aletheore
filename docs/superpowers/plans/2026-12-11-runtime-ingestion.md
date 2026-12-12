# Runtime Error Resolution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn a pasted stack trace (or an exception event) into frames resolved to symbols in the scanned repository, as a CLI command and an MCP tool.

**Architecture:** Master already ingests OTel *traffic* (`trace_evidence/`: OTLP reader, endpoint/symbol mapper, store, `ingest-traces`, `query observed`). It has nothing for *errors*. This plan adds only that: a text stack-trace parser, a frame-to-symbol resolver that reuses `trace_evidence.mapper.SymbolIndex`/`_same_file` path rules, and thin CLI and MCP wrappers.

**Tech Stack:** Python 3.11+, pytest, existing `typer` CLI and `MCPServer` registration.

**Spec:** `docs/superpowers/specs/2026-12-11-engineering-intelligence-design.md` (build order step 1, narrowed after overlap check below).

## Overlap check (2026-12-11)

- Open PRs: #1592 (council test), #1591 (licences/vulns), #1586 (Ruby call edges), #1584 (VS Code extension). None touch `runtime_events.py`, `trace_evidence/`, `mcp_server.py`, `cli.py` or `code_locator.py`. No file overlap.
- Master has moved 315 commits ahead of the current branch, with large changes to `cli.py` (+541) and `mcp_server.py` (+176). **Start from a fresh worktree off `origin/master`, not from `feat/context-persistence-implementation`.** The current working tree has uncommitted edits to `cli.py`, `answer.py`, `licenses.py` and others, which must not be disturbed.
- Dropped from the earlier draft: the separate OTel event parser and the generic path matcher. `trace_evidence/otlp.py` already reads OTLP spans, and `mapper.py` already matches `code.filepath` on a directory boundary. Reuse them.
- Deferred: carrying OTLP span *exception events* through `trace_evidence/otlp.py` (it has no exception handling today). Separate follow-up, after this lands.

## Global Constraints

- Local-first: no network calls, no new dependencies.
- Keep only exception type, message and frames (file, line, function). Drop everything else in the input.
- Public CLI repo (AGPL). Tests in `src/tests/`, run `pytest` from `src/`.
- Never return a half-filled result: no usable frame means `None` or an explicit error.
- Every resolved frame has `confidence` of `exact`, `inferred`, `weak` or `unavailable`, built with `normalize_resolution`.
- Do not modify `trace_evidence/` behaviour. Importing from it is fine.
- If the MCP budget test (`test_mcp_budget.py`) fails after adding the tool, raise the budget with a one-line reason, as commit 41b82cf6 did.

## Review Focus

- Plain text or empty string with no frames: returns `None`, never raises.
- Absolute or foreign-machine paths (`/home/ci/app/x.py`, `C:\proj\app\x.py`): match on a directory boundary.
- Two repo files with the same basename: result is `weak`, never `exact`.
- Library frames (`site-packages`, `node_modules`, stdlib): parsed, marked not in-app, never resolved.
- A 5 MB trace: capped at 200 frames, returns promptly.

---

### Task 1: Text stack-trace parser

**Files:**
- Create: `src/aletheore/runtime_trace.py`
- Test: `src/tests/test_runtime_trace.py`

**Interfaces:**
- Produces: `parse_stack_trace(text: str) -> dict | None`, returning `{"exception_type": str, "exception_value": str, "frames": list[Frame]}` or `None`. `Frame` is `{"file": str, "line": int, "function": str | None, "in_app": bool}`, outermost first, innermost last, at most 200.

- [ ] **Step 1: Write failing tests:** `test_python_traceback`, `test_node_stack`, `test_java_stack`, `test_go_panic`, `test_no_frames_returns_none`, `test_third_party_frames_marked_not_in_app`, `test_windows_path`, `test_caps_frames_at_200`. Example: Python `File "/srv/app/handler.py", line 42, in handle` ending `ZeroDivisionError: division by zero` gives innermost `("/srv/app/handler.py", 42, "handle")` and `exception_type == "ZeroDivisionError"`.
- [ ] **Step 2: Run** `pytest tests/test_runtime_trace.py -v` from `src/`. Expected: FAIL, module not found.
- [ ] **Step 3: Implement `parse_stack_trace`:** one compiled regex per language (Python, Node `at f (x:L:C)`, Java `at a.b.C.m(File.java:L)`, Go `x.go:L +0x`). `in_app=False` when the path contains `site-packages`, `node_modules`, `dist-packages`, `/usr/lib/`, or the Java frame starts with `java.`/`jdk.`. Exception type and message from the last `Type: message` line; default type `"Error"`.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: parse stack traces from python, node, java and go`.

### Task 2: Frame-to-symbol resolver

**Files:**
- Create: `src/aletheore/runtime_resolve.py`
- Test: `src/tests/test_runtime_resolve.py`

**Interfaces:**
- Consumes: Frame dicts (Task 1); the evidence dict (`evidence["repository"]["modules"]`); `aletheore.trace_evidence.mapper._same_file`; `aletheore.code_locator._symbols_of` and `_innermost`.
- Produces: `resolve_frames(evidence: dict, frames: list[dict]) -> list[dict]`, one `normalize_resolution(kind="symbol", ...)` dict per frame. No repo match, or `in_app` false, gives `confidence="unavailable"`.

- [ ] **Step 1: Write failing tests** on a hand-built evidence dict: `test_exact_suffix_match_gets_innermost_function`, `test_line_outside_any_symbol_is_inferred` (`symbol is None`), `test_ambiguous_basename_is_weak` (`a/util.py` and `b/util.py`), `test_windows_path_matches`, `test_not_in_app_frame_unavailable`, `test_unknown_file_unavailable`, `test_views_py_does_not_match_legacy_views_py`.
- [ ] **Step 2: Run** `pytest tests/test_runtime_resolve.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `resolve_frames`:** normalise separators to `/`, filter modules with `_same_file`; one module gives `exact` when a function covers the line, else `inferred`; more than one gives `weak`.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: resolve runtime frames to repository symbols`.

### Task 3: Entry point, CLI command and MCP tool

**Files:**
- Modify: `src/aletheore/runtime_resolve.py` (add entry point)
- Modify: `src/aletheore/cli.py` (new `runtime-error` command; copy the registration pattern of `ingest-traces` near line 3296 on master, including its picker entry and argument-help dict near lines 457 and 2331)
- Modify: `src/aletheore/mcp_server.py` (new `_register_runtime_error_tool`, added beside `_register_verify_citations_tool(...)`)
- Test: `src/tests/test_runtime_resolve.py`, `src/tests/test_mcp_server.py`, the CLI test file that covers `ingest-traces`

**Interfaces:**
- Produces: `resolve_runtime_error(evidence: dict, text: str) -> dict | None`, returning `{"exception_type", "exception_value", "frames": [{"frame": Frame, "resolution": dict}]}`. CLI: `aletheore runtime-error [PATH] [--file FILE]`, reads stdin when no file, exit 1 when nothing parses. MCP: `aletheore_runtime_error(trace: str)`, read-only annotations, result through `_toon_result`, failures through `_error_result({"error": ...})`.

- [ ] **Step 1: Write failing tests:** `test_resolve_runtime_error_from_text`, `test_resolve_runtime_error_none_when_no_frames`; an MCP test on a tiny scanned repo asserting the innermost frame's `symbol`; a CLI stdin test (exit 0 with symbol printed, exit 1 for garbage).
- [ ] **Step 2: Run** the three test files. Expected: new tests FAIL.
- [ ] **Step 3: Implement** the entry point, the CLI command and the MCP tool as wrappers with no parsing logic.
- [ ] **Step 4: Run** `pytest tests/test_runtime_resolve.py tests/test_mcp_server.py tests/test_mcp_budget.py -v` plus the CLI test file. Expected: PASS.
- [ ] **Step 5: Run the full suite** `pytest -q` from `src/`. Expected: no new failures.
- [ ] **Step 6: Commit** `feat: runtime-error command and MCP tool`.

---

## Self-review notes

- Spec coverage: build-order step 1 for errors. Persisting runtime records into the evidence packet, the Sentry API connector and OTLP exception events are deferred. Measurement waits for the debug-path tool.
- Types: `Frame`, `parse_stack_trace`, `resolve_frames`, `resolve_runtime_error` are named the same across tasks.
- Review Focus mapped: no-frames (Tasks 1, 3), foreign paths and boundary (Task 2), duplicate basenames (Task 2), library frames (Tasks 1, 2), oversized input (Task 1).
- Not verified: the exact shape of the `ingest-traces` registration; the implementer should copy it from master.
