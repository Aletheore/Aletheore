# LLM and agent app scanner

`aletheore.static_analysis.llm_agent_scanner` looks for two things in Python
LLM and agent apps:

1. **Model output reaching something dangerous.** Text an LLM SDK call
   returned (OpenAI, Anthropic, LangChain, LiteLLM, Ollama, Google GenAI,
   LlamaIndex, Mistral) reaches a shell, `eval`/`exec`, a SQL query, raw HTML
   or a file path.
2. **Agent tools that do it with the model's arguments.** A function the
   model calls as a tool (LangChain, CrewAI, smolagents, agno, OpenAI Agents,
   Pydantic AI, AutoGen, LlamaIndex, MCP `@mcp.tool` and low-level
   `@server.call_tool`) passes a parameter the model chose to the same sinks.

Its findings question what an agent is allowed to do, so the rule is
precision first: a high-confidence finding is a claim that should hold when
someone reads the code, and anything weaker is labelled a hint.

Run it on its own (it is not wired into `aletheore scan` yet, see
[Wiring](#wiring)):

```bash
python -m aletheore.static_analysis.llm_agent_scanner PATH          # high-confidence findings
python -m aletheore.static_analysis.llm_agent_scanner PATH --hints  # plus hints
python -m aletheore.static_analysis.llm_agent_scanner PATH --json
```

## What a finding claims

Every high-confidence flow finding claims three things:

1. the value really is model output or a tool argument the model fills in;
2. it really reaches the sink named in the finding;
3. nothing on the way restricts what the value can be or do.

"Restricts" is read broadly, because a finding that ignores a check reads as
wrong. All of these count, even weak ones:

- an allowlist, equality, prefix, regex or containment test on the value,
  around the sink, in an `else` branch, or before an early `return`,
  `raise`, `st.stop()` or `sys.exit()`;
- a call to a helper named like a check (`validate_*`, `is_safe`,
  `check_*`, `require_*`, `ensure_*`, ...) on the value, on its own line, in
  a test, or as the value the code goes on with;
- a lookup in a fixed mapping (`PENDING.get(pid)` then `if not state:
  return`, or `TABLE[name]`), or a bound-parameter lookup query followed by an
  early exit;
- a sanitiser: `shlex.quote`, `int`, `html.escape`, `os.path.basename`,
  `secure_filename`, ...;
- a type the model can't put free text in: `int`/`bool`/`Literal`/`Enum`
  parameters and pydantic fields, and `Field(pattern=...)`;
- a person in the loop: `input()`, `click.confirm`, the framework's approval
  flags (`requires_confirmation_tools`, `needs_approval`,
  `external_execution`, ...), and a Streamlit/Gradio button pressed after the
  value was shown;
- an attempt at a sandbox: `exec(code, {"__builtins__": {...}})` is reported
  as a hint, not a finding.

Syntax-only checks (`ast.parse`, `sqlparse.parse`) don't restrict anything
and don't count.

## Rules

| Rule | Severity | Fires when |
|---|---|---|
| `llm-output-to-shell` | critical | the value is the command line (`shell=True`, `os.system`, `bash -c`), or the program in an argv |
| `llm-output-to-code-exec` | critical | the value reaches `eval`, `exec` or `compile` |
| `llm-output-to-sql` | major | the value is the query text of `execute` on a database object, `pd.read_sql`, `duckdb.sql`, `sqlalchemy.text` |
| `llm-output-to-html` | major | the value reaches `Markup`, `mark_safe`, `render_template_string`, a Jinja template source, `HTMLResponse`, `st.markdown(unsafe_allow_html=True)` |
| `llm-output-to-file-write` | major | the value is the path of a write, append or delete |
| `agent-unsandboxed-code-execution` | major | the agent is configured to run model-written code on the host: LangChain `ShellTool`/`PythonREPLTool`/`allow_dangerous_code=True`, AutoGen `LocalCommandLineCodeExecutor` or `use_docker=False`, CrewAI `code_execution_mode="unsafe"`, Open Interpreter `auto_run = True` |

Hints, kept out of the precision claim:

| Rule | Why it's only a hint |
|---|---|
| `llm-output-to-command-args` | the model picks arguments of a fixed program (`["git", "checkout", branch]`), or the argv comes from a helper the file doesn't show into; impact depends on the program |
| `llm-output-to-url` | the model picks a URL that is fetched (SSRF); often the tool's purpose |
| `llm-output-to-sql` (hint) | `.execute` on an object the file doesn't show is a database |
| `llm-output-to-code-exec` (hint) | `exec` with a restricted `__builtins__` |

## How it follows values

- **Sources** come from SDK call shapes and the file's imports, never from
  variable names. `chat.completions.create` and `responses.create` mean
  OpenAI-compatible; `messages.create` counts only with `anthropic` imported
  (Twilio has `messages.create` too); LangChain objects are tracked from
  their constructors through `prompt | llm | parser` chains, `invoke`,
  `with_structured_output` and agent factories.
- **Propagation** follows assignments, f-strings and `+`, string methods,
  `json.loads`, regex extraction, iteration, comprehensions, containers
  (`st.session_state["k"]` per key), closures, and functions and methods
  defined in the same file or imported from another module of the repo
  (summaries computed on demand). Any other call stops the flow. Methods are
  not shared across files: `obj.method()` needs `obj`'s type, and guessing
  would cost precision.
- **Metadata** (`usage`, `id`, `model`, `finish_reason`, ...) is not model
  text. A check on one field of a tool's arguments covers only that field.
- **Scope**: Python only. Tests, committed virtualenvs (`site-packages`) and
  vendored code are skipped. Files with no LLM SDK, agent framework or MCP
  import, and that call no repo function that returns model output, are
  skipped.

## Measured precision

Labelling rule: a finding is correct when all three claims above hold on
reading the code. Every high-confidence finding was read by hand; no
sampling.

Repos came from GitHub repository search for LLM and agent apps (text to
SQL, shell assistants, coding agents, MCP servers, data-analysis agents).
The scanner was frozen before each fresh set was run; what each set showed
was then fixed, and the fix checked against every earlier set so that no
correct finding was lost.

| Set | Repos | Findings | Correct | First-run precision | What the misses were |
|---|---|---|---|---|---|
| Build (frameworks, MCP servers) | 44 | 27 | 27 | used for building | |
| Tuning | 102 | 14 | 14 | used for tuning | |
| Fresh 1 | 84 | 40 | 9 | 23% | one repo's argv helper gave 27 of the 31 misses; a validator result, a lookup query, a read-only check |
| Fresh 2 | 160 | 19 | 14 | 74% | `st.stop()` exits, validator results, a review button, a restricted `eval` |
| Fresh 3 | 309 | 25 | 20 | 80% | an allowlist in an `else`, a mapping lookup, keyed session state, restricted `exec` |
| Fresh 4 | 275 | 42 | 28 | 67% | a sandboxing decorator (8 findings in one repo), a guard middleware, argv built across functions |
| Fresh 5 (after all fixes above) | 660 | 28 | 19 | 68% | a SQL helper returning `(clause, params)` (5 findings in one repo), a loop over literal `(column, value)` pairs, `ffmpeg` argv from a helper, a path sanitised with `.replace("/", "_")`, an agent that runs in a per-task container |

By what the value is, over the five fresh sets (first run, 154 findings):

| Source | Correct | Precision |
|---|---|---|
| Agent configuration (`agent-unsandboxed-code-execution`) | 20 of 20 | 100% |
| Model output (an SDK call's result) | 32 of 39 | 82% (5 of 5 in fresh set 5) |
| Tool arguments | 38 of 95 | 40% (12 of 21 in fresh set 5) |

Of the 55 wrong findings, 32 described the flow wrongly (27 of them one
repo's argv helper: the model's value was an argument, not the program) and
23 missed a check that was there. Every miss
in sets 1 to 4 was fixed after its set was labelled, and each fix was re-run on all
earlier sets: no finding that had been labelled correct was lost. Fresh set 5
was run on that fixed version (commit 8ce21fd0) and its misses are not fixed
yet. Each fresh set has shown new kinds of checks or flows, so tool-argument
flows are not at 95% and the first-run numbers are the honest estimate. Labels, with a reason for every wrong one, are in
[`benchmarks/llm-agent-scanner/labels.csv`](../benchmarks/llm-agent-scanner/labels.csv),
and the repo lists (shallow clones of each default branch, Dec 21 and 22,
2026) beside it.

One outside check agrees: a third-party Semgrep rule suite
(parvbajaj10/llm-security-semgrep, in fresh set 4) marks its own test lines
`ruleid:` (should fire) and `ok:` (must not). All 11 lines this scanner
flagged there are `ruleid:` lines; none is an `ok:` line.

Speed: a 4,000-file framework repo (agno) takes about 27 s; most app repos
take under a second.

## Wiring

The scanner returns the same `{"checked", "reason", "findings"}` shape as
the other `check_*` scanners, with `tool: "llm_agent"`. Adding it to
`_SCANNERS` in `static_analysis/__init__.py` is one line, left out here
because an open PR edits that file. Findings carry two extra keys:
`confidence` (`high` or `hint`) and `sources` (where the value came from).

## Not covered yet

- JavaScript and TypeScript (Vercel AI SDK tools, MCP TypeScript servers,
  LangChain.js).
- Flows that cross files through methods or objects, or through a database,
  a queue or a file.
- Prompt injection into prompts (untrusted text into a system prompt).
- Excessive permissions of a deployed agent (cloud credentials, tokens).
