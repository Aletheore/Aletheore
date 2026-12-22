"""Python analysis for the LLM and agent app scanner (llm_agent_scanner.py).

Finds two kinds of untrusted value and follows them, inside one file, into
dangerous sinks:

* model output: what an LLM SDK call returns (OpenAI, Anthropic, LangChain,
  LiteLLM, Ollama, Google GenAI, LlamaIndex), and
* tool arguments: the parameters of a function registered as an agent or MCP
  tool, which the model fills in.

The design goal is precision, not recall: a finding claims that a value the
model chose reaches a shell, an interpreter, a SQL query, raw HTML or a file
path with no check in between. Every rule below only fires when that claim
is true from the code in the file, so the analysis is deliberately narrow:

* sources are recognised only from SDK call shapes and imports in the file,
  never from variable names;
* taint moves through assignments, string building, string methods, JSON
  parsing, regex extraction, iteration and functions or methods defined in
  the same file, and stops at any other call;
* a value that goes through a sanitiser (shlex.quote, int, html.escape,
  os.path.basename, ...) is clean;
* a sink inside a branch that tests the tainted value (an allowlist, a
  prefix or regex check, a path containment check), or after such a check
  that returns or raises, is treated as guarded and not reported;
* a function that asks a human first (input(), click.confirm, ...) is
  treated as guarded.

Anything weaker than that is emitted with confidence "hint" and kept out of
the precision claim. See docs/llm-agent-scanner.md for the scope and the
measured precision.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from typing import ClassVar

# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------

# Top-level packages whose import marks a file as an LLM or agent file.
LLM_PACKAGES = frozenset(
    {
        "openai",
        "anthropic",
        "litellm",
        "ollama",
        "groq",
        "mistralai",
        "cohere",
        "together",
        "google",  # google.genai / google.generativeai, checked below
        "langchain",
        "langchain_core",
        "langchain_community",
        "langchain_openai",
        "langchain_anthropic",
        "langchain_ollama",
        "langchain_google_genai",
        "langchain_groq",
        "langchain_mistralai",
        "langchain_aws",
        "langchain_experimental",
        "llama_index",
        "crewai",
        "crewai_tools",
        "smolagents",
        "autogen",
        "autogen_agentchat",
        "autogen_core",
        "autogen_ext",
        "mcp",
        "fastmcp",
        "agents",
        "pydantic_ai",
        "agno",
        "strands",
        "semantic_kernel",
        "instructor",
        "dspy",
    }
)

# Frameworks whose decorators and base classes register agent tools.
TOOL_PACKAGES = frozenset(
    {
        "langchain",
        "langchain_core",
        "langchain_community",
        "crewai",
        "crewai_tools",
        "smolagents",
        "mcp",
        "fastmcp",
        "agents",
        "pydantic_ai",
        "agno",
        "strands",
        "llama_index",
        "autogen",
        "autogen_agentchat",
        "autogen_core",
        "semantic_kernel",
    }
)

# client.<chain>(...) shapes that return model output. These attribute
# chains belong to OpenAI-compatible SDKs (openai, groq, together, litellm's
# proxy client, DeepSeek, ...) and nothing else in common use.
_OPENAI_CHAINS = (
    ("chat", "completions", "create"),
    ("chat", "completions", "parse"),
    ("beta", "chat", "completions", "parse"),
    ("beta", "chat", "completions", "stream"),
    ("chat", "completions", "stream"),
    ("responses", "create"),
    ("responses", "parse"),
)
# Shapes that only mean "LLM" when the file imports the matching SDK.
_GUARDED_CHAINS = (
    (("messages", "create"), "anthropic"),
    (("messages", "stream"), "anthropic"),
    (("beta", "messages", "create"), "anthropic"),
    (("completions", "create"), "openai"),
    (("models", "generate_content"), "google.genai"),
    (("aio", "models", "generate_content"), "google.genai"),
    (("chat", "complete"), "mistralai"),
    (("chat", "complete_async"), "mistralai"),
)
# Module-level functions that return model output, by qualified name.
_SOURCE_FUNCTIONS = frozenset(
    {
        "openai.ChatCompletion.create",
        "openai.ChatCompletion.acreate",
        "openai.Completion.create",
        "openai.Completion.acreate",
        "litellm.completion",
        "litellm.acompletion",
        "litellm.text_completion",
        "ollama.chat",
        "ollama.generate",
        "ollama.AsyncClient.chat",
    }
)
# Classes from LLM packages whose instances produce model output when invoked.
_LLM_CLASS_RE = re.compile(
    r"^(Chat[A-Z]\w*|Azure(Chat)?OpenAI|OpenAI|Ollama|OllamaLLM|Anthropic|AnthropicLLM|Bedrock\w*|VertexAI|"
    r"Gemini\w*|GenerativeModel|HuggingFace(Endpoint|Hub|Pipeline)|LlamaCpp|Groq|Cohere|MistralAI|Together\w*|"
    r"Replicate|LiteLLM|init_chat_model|LLM)$"
)
_LLM_INVOKE_METHODS = frozenset(
    {
        "invoke",
        "ainvoke",
        "predict",
        "apredict",
        "predict_messages",
        "run",
        "arun",
        "batch",
        "abatch",
        "stream",
        "astream",
        "generate",
        "agenerate",
        "complete",
        "acomplete",
        "chat",
        "achat",
        "stream_complete",
        "stream_chat",
        "generate_content",
        "generate_content_async",
        "send_message",
        "query",
        "aquery",
        "kickoff",
        "kickoff_async",
    }
)
# Runnables built from an LLM object (prompt | llm, LLMChain(llm=...),
# create_sql_query_chain(llm, db), ...) are LLM objects too.
_RUNNABLE_FACTORY_RE = re.compile(r"(Chain|Agent|Executor|Engine)$|^(create_|from_llm$|as_query_engine$|as_chat_engine$)")

# Result fields that are API metadata, not text the model wrote.
_METADATA_FIELDS = frozenset(
    {
        "usage",
        "id",
        "created",
        "model",
        "object",
        "system_fingerprint",
        "finish_reason",
        "stop_reason",
        "stop_sequence",
        "index",
        "logprobs",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "response_metadata",
        "usage_metadata",
        "type",
        "role",
        "status",
    }
)

# --------------------------------------------------------------------------
# Propagation
# --------------------------------------------------------------------------

# Methods that return text derived from the receiver.
_STR_METHODS = frozenset(
    {
        "strip",
        "lstrip",
        "rstrip",
        "lower",
        "upper",
        "casefold",
        "title",
        "capitalize",
        "replace",
        "split",
        "rsplit",
        "splitlines",
        "partition",
        "rpartition",
        "format",
        "format_map",
        "encode",
        "decode",
        "removeprefix",
        "removesuffix",
        "expandtabs",
        "group",
        "groups",
        "groupdict",
        "get",
        "pop",
        "values",
        "items",
        "copy",
        "model_dump",
        "dict",
        "model_dump_json",
        "json",
        "text",
        "read",
        "content",
    }
)
# Calls that return text derived from their arguments.
_PASSTHROUGH_CALLS = frozenset(
    {
        "str",
        "repr",
        "list",
        "tuple",
        "dict",
        "sorted",
        "reversed",
        "json.loads",
        "json.dumps",
        "yaml.safe_load",
        "yaml.load",
        "re.search",
        "re.match",
        "re.fullmatch",
        "re.findall",
        "re.finditer",
        "re.sub",
        "re.split",
        "textwrap.dedent",
        "textwrap.indent",
        "shlex.split",
        "os.path.join",
        "os.path.expanduser",
        "os.path.abspath",
        "os.path.normpath",
        "pathlib.Path",
        "Path",
        "PurePath",
        "os.fspath",
        "ast.literal_eval",
        "html.unescape",
        "urllib.parse.unquote",
        "base64.b64decode",
        "compile",
        "codecs.decode",
        "next",
        "iter",
    }
)
# Calls whose result is clean whatever goes in.
_SANITIZERS = frozenset(
    {
        "int",
        "float",
        "bool",
        "len",
        "isinstance",
        "hash",
        "abs",
        "round",
        "shlex.quote",
        "pipes.quote",
        "html.escape",
        "markupsafe.escape",
        "escape",
        "bleach.clean",
        "nh3.clean",
        "os.path.basename",
        "secure_filename",
        "werkzeug.utils.secure_filename",
        "uuid.UUID",
        "datetime.fromisoformat",
        "sqlparse.format",
        "sqlalchemy.bindparam",
        "type",
        "id",
        "print",
        "logging.info",
    }
)
_SANITIZER_METHODS = frozenset(
    {
        "isdigit",
        "isalnum",
        "isnumeric",
        "startswith",
        "endswith",
        "count",
        "find",
        "index",
        "__len__",
        "name",  # Path(x).name drops directories, like basename
    }
)

# --------------------------------------------------------------------------
# Guards
# --------------------------------------------------------------------------

# A call in an if-test that takes the tainted value counts as a check unless
# it is one of these (they say nothing about what the value contains).
_NON_GUARD_CALLS = frozenset(
    {
        "isinstance",
        "len",
        "hasattr",
        "type",
        "bool",
        "str",
        "callable",
        "print",
        "id",
        # existence and type-of-path tests say nothing about where a path points
        "exists",
        "lexists",
        "isfile",
        "isdir",
        "is_file",
        "is_dir",
        "isabs",
        "is_absolute",
        "getsize",
        "makedirs",
        "mkdir",
        # logging the value is not checking it
        "info",
        "debug",
        "warning",
        "error",
        "log",
        "log_info",
        "log_debug",
        "write",
        "append",
        "code",
        "markdown",
    }
)
_CONFIRM_CALLS = frozenset(
    {
        "input",
        "click.confirm",
        "typer.confirm",
        "Confirm.ask",
        "rich.prompt.Confirm.ask",
        "questionary.confirm",
        "inquirer.confirm",
        "getpass.getpass",
    }
)
_GUARD_DECORATOR_RE = re.compile(
    r"(?i)(airlock|sandbox|guard|polic|permission|approv|confirm|secure|safe|allow|restrict|authori[sz]|human)"
)
# Agent setups that put a check in front of every tool call: LangChain agent
# middleware, LangGraph interrupt_before, tool guardrails.
_AGENT_GATE_KWARGS = frozenset({"interrupt_before", "interrupt_on", "tool_input_guardrails", "approval_func"})
_ARGV_PARAM_RULE = "argv-param"  # internal: a parameter used as a whole argv
_SHELL_PROGRAMS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh"})
_EXIT_CALLS = frozenset({"sys.exit", "exit", "quit", "os._exit", "st.stop", "streamlit.stop", "abort", "flask.abort"})
# Streamlit/Gradio controls: a sink under "if st.button(...)" runs only after a
# person pressed it, so a value shown before the press was reviewed.
_REVIEW_CALL_RE = re.compile(r"^(st|streamlit|gr|gradio)\.(button|form_submit_button|checkbox|toggle)$|\.form_submit_button$")
# A helper that returns the value it validated: its result is clean.
_VALIDATOR_RESULT_RE = re.compile(r"(?i)^_*(validate|validated|sanitize|sanitise|ensure_safe|safe_|check_and)")
# A helper named like this, called on the value before the sink, is a check.
_GUARD_HELPER_RE = re.compile(
    r"(?i)(valid|safe|sanit|allow|permit|whitelist|blacklist|deny|block|restrict|contain|within|secure|"
    r"is_relative_to|commonpath|confirm|approve|authori[sz]|check_|ensure_|verify|guard|policy|forbid|require_|assert_)"
)

# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Origin:
    """Where a tainted value came from."""

    kind: str  # "model" | "tool_arg" | "param"
    line: int
    detail: str
    param: int = -1  # parameter position for kind == "param"
    field: str = ""  # arguments["shell"] -> ".shell": a check on one field isn't a check on another

    def base(self) -> Origin:
        return replace(self, field="") if self.field else self


@dataclass
class RawFinding:
    rule_id: str
    line: int
    col: int
    sink: str
    origins: tuple[Origin, ...]
    confidence: str  # "high" | "hint"
    function: str
    via: tuple[int, ...] = ()


@dataclass
class FuncSummary:
    returns_model: tuple[Origin, ...] = ()
    passthrough: frozenset[int] = frozenset()  # params whose taint reaches the return value
    # param index -> list of (rule_id, sink line, sink name, confidence)
    param_sinks: dict[int, list[tuple[str, int, str, str]]] = field(default_factory=dict)


Taint = frozenset  # frozenset[Origin]
_EMPTY: frozenset = frozenset()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _attr_chain(node: ast.expr) -> tuple[list[str], ast.expr]:
    """For a.b.c returns (["a","b","c"], Name a); stops at the first
    non-attribute node and returns it as the base."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    parts.reverse()
    return parts, node


def _dotted(node: ast.expr) -> str | None:
    parts, base = _attr_chain(node)
    if isinstance(base, ast.Name):
        return ".".join(parts)
    return None


def _target_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        out: list[str] = []
        for elt in target.elts:
            out.extend(_target_names(elt))
        return out
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, ast.Attribute):
        dotted = _dotted(target)
        return [dotted] if dotted else []
    return []


def _ends_with(parts: list[str], chain: tuple[str, ...]) -> bool:
    return len(parts) > len(chain) and tuple(parts[-len(chain) :]) == chain


def _is_test_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    return any(p in {"tests", "test", "testing", "__tests__"} for p in parts[:-1])


def _const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _with_field(taint: frozenset, key: str) -> frozenset:
    # One level is enough to tell arguments["shell"] from arguments["command"];
    # deeper paths (node = node["children"] in a loop) would only grow.
    if len(taint) > _MAX_ORIGINS:
        return taint
    return frozenset(o if o.field else replace(o, field=f".{key}") for o in taint)


_MAX_ORIGINS = 64


def _splits_text(call: ast.expr) -> bool:
    """shlex.split(text) / text.split(): the text's first word is the program."""
    if not isinstance(call, ast.Call):
        return False
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr == "split":
        return True
    return (_dotted(func) or "") in {"shlex.split", "split"}


def _is_empty_const(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in ("", None, 0, False, True, b"")
    return isinstance(node, (ast.List, ast.Tuple, ast.Dict)) and not getattr(node, "elts", getattr(node, "keys", None))


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


# --------------------------------------------------------------------------
# File analysis
# --------------------------------------------------------------------------


class _FileContext:
    """Imports, LLM objects and functions of one file."""

    def __init__(self, tree: ast.Module, module_name: str = "", import_nodes: list[ast.stmt] | None = None):
        self.tree = tree
        self.module_name = module_name
        self.aliases: dict[str, str] = {}  # local name -> qualified name
        self.imported_roots: set[str] = set()
        self.imported_modules: set[str] = set()
        if import_nodes is None:
            import_nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        for node in import_nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.imported_roots.add(alias.name.split(".")[0])
                    self.imported_modules.add(alias.name)
                    local = alias.asname or alias.name.split(".")[0]
                    self.aliases[local] = alias.name if alias.asname else alias.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                self.imported_roots.add(node.module.split(".")[0])
                self.imported_modules.add(node.module)
                for alias in node.names:
                    self.aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.level > 0 and module_name:
                # from .db import run_query, resolved against this file's
                # package so it can match a summary from that file.
                package = module_name.split(".")[: -node.level]
                if node.level > len(module_name.split(".")):
                    continue
                base = ".".join(package + ([node.module] if node.module else []))
                for alias in node.names:
                    self.aliases[alias.asname or alias.name] = f"{base}.{alias.name}" if base else alias.name
        sdk_roots = (self.imported_roots & LLM_PACKAGES) - {"google"}
        uses_google_genai = any(m.startswith(("google.genai", "google.generativeai")) for m in self.imported_modules)
        self.is_llm_file = bool(sdk_roots) or uses_google_genai
        self.has_tool_framework = bool(self.imported_roots & TOOL_PACKAGES)

    def qualify(self, node: ast.expr) -> str | None:
        """Qualified name of a Name/Attribute callee, through imports."""
        dotted = _dotted(node)
        if dotted is None:
            return None
        head, _, rest = dotted.partition(".")
        if head in self.aliases:
            q = self.aliases[head]
            return f"{q}.{rest}" if rest else q
        return dotted

    def imports(self, module_prefix: str) -> bool:
        return any(m == module_prefix or m.startswith(module_prefix + ".") for m in self.imported_modules)

    def from_llm_package(self, qualified: str | None) -> bool:
        if not qualified:
            return False
        if qualified.startswith(("google.genai", "google.generativeai")):
            return True
        root = qualified.split(".")[0]
        return root in LLM_PACKAGES and root != "google"


_APPROVAL_KW_RE = re.compile(r"(?i)^(requires?_confirmation(_tools)?|needs?_approval|requires?_approval|require_human|human_in_the_loop|confirm|approval_required|requires_user_approval|external_execution|requires_user_input)$")


def _call_requests_approval(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg and _APPROVAL_KW_RE.match(kw.arg):
            v = kw.value
            if isinstance(v, ast.Constant) and v.value in (False, None):
                continue
            if isinstance(v, (ast.List, ast.Tuple)) and not v.elts:
                continue
            return True
    return False


class _FunctionInfo:
    def __init__(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Module, qualname: str, cls: str | None):
        self.node = node
        self.qualname = qualname
        self.cls = cls
        if isinstance(node, ast.Module):
            self.params: list[str] = []
            self.param_annotations: list[ast.expr | None] = []
        else:
            args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            self.params = [a.arg for a in args]
            self.param_annotations = [a.annotation for a in args]
        self.is_tool = False
        self.tool_reason = ""
        self.approval = False  # the framework asks a human before running it
        self.parent: ast.AST | None = None  # enclosing function for nested defs
        self.calls: set[str] = set()
        self.direct_source = False
        self.indexed = False


_SKIP_TOOL_PARAMS = frozenset({"self", "cls", "ctx", "context", "run_manager", "config", "callbacks", "tool_context"})
_CLEAN_ANNOTATIONS = frozenset({"int", "float", "bool", "complex", "datetime", "date", "UUID", "Decimal"})
_CONTEXT_ANNOTATION_RE = re.compile(r"(Context|RunContext|ToolContext|CallbackManager|RunnableConfig)")


def _annotation_is_clean(ann: ast.expr | None) -> bool:
    """int/bool/float/Literal[...] parameters can't carry an injection."""
    if ann is None:
        return False
    if isinstance(ann, ast.Name):
        return ann.id in _CLEAN_ANNOTATIONS
    if isinstance(ann, ast.Attribute):
        return ann.attr in _CLEAN_ANNOTATIONS
    if isinstance(ann, ast.Subscript):
        base = _dotted(ann.value) or ""
        if base.split(".")[-1] == "Literal":
            return True
        if base.split(".")[-1] in {"Optional", "Annotated"}:
            inner = ann.slice
            if isinstance(inner, ast.Tuple) and inner.elts:
                inner = inner.elts[0]
            return _annotation_is_clean(inner)
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left_none = isinstance(ann.left, ast.Constant) and ann.left.value is None
        right_none = isinstance(ann.right, ast.Constant) and ann.right.value is None
        return (left_none or _annotation_is_clean(ann.left)) and (right_none or _annotation_is_clean(ann.right))
    return False


def _annotated_has_pattern(ann: ast.expr) -> bool:
    if isinstance(ann, ast.Subscript) and (_dotted(ann.value) or "").split(".")[-1] == "Annotated":
        for elt in ann.slice.elts[1:] if isinstance(ann.slice, ast.Tuple) else []:
            if isinstance(elt, ast.Call) and (_kw(elt, "pattern") is not None or _kw(elt, "regex") is not None):
                return True
    return False


def _annotation_is_context(ann: ast.expr | None) -> bool:
    if ann is None:
        return False
    text = ast.unparse(ann)
    return bool(_CONTEXT_ANNOTATION_RE.search(text))


@dataclass
class ExternalSummary:
    """A module-level function's summary, exported for other files."""

    path: str
    line: int
    params: list[str]
    summary: FuncSummary


class PythonFileAnalyzer:
    def __init__(self, source: str, path: str, module_name: str = "", external: dict[str, ExternalSummary] | None = None):
        self.path = path
        self.source = source
        self.tree = ast.parse(source)
        self.module_name = module_name
        self.external = external if external is not None else {}
        # One walk; the setup steps below iterate these lists.
        self._calls: list[ast.Call] = []
        self._assigns: list[ast.Assign] = []
        imports: list[ast.stmt] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call):
                self._calls.append(node)
            elif isinstance(node, ast.Assign):
                self._assigns.append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                imports.append(node)
        self.ctx = _FileContext(self.tree, module_name, imports)
        self.functions: dict[str, _FunctionInfo] = {}  # qualname -> info
        self.by_simple: dict[str, list[str]] = {}  # simple name -> qualnames (module level)
        self.class_methods: dict[str, dict[str, str]] = {}  # class -> method -> qualname
        self.class_bases: dict[str, list[str]] = {}
        self.class_llm_attrs: dict[str, set[str]] = {}
        self.class_approval: set[str] = set()
        self.file_gated = False
        self.module_llm_names: set[str] = set()
        self.summaries: dict[str, FuncSummary] = {}
        self._in_progress: set[str] = set()
        self._called_names: set[str] | None = None
        self._maybe_source: dict[str, bool] = {}
        self._class_nodes: dict[str, ast.ClassDef] | None = None
        self.findings: list[RawFinding] = []
        self._collect()

    # ---------------------------------------------------------------- setup

    def _collect(self) -> None:
        module_info = _FunctionInfo(self.tree, "<module>", None)
        self.functions["<module>"] = module_info

        def visit_body(body: list[ast.stmt], prefix: str, cls: str | None, parent: ast.AST | None = None) -> None:
            for stmt in body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qual = f"{prefix}{stmt.name}"
                    info = _FunctionInfo(stmt, qual, cls)
                    info.parent = parent
                    self.functions[qual] = info
                    if cls is None:
                        self.by_simple.setdefault(stmt.name, []).append(qual)
                    else:
                        self.class_methods.setdefault(cls, {})[stmt.name] = qual
                    self._mark_decorated_tool(info)
                    visit_body(stmt.body, f"{qual}.", None, stmt)
                elif isinstance(stmt, ast.ClassDef):
                    self.class_bases[stmt.name] = [ast.unparse(b) for b in stmt.bases]
                    # A toolkit that wires its tools through the framework's
                    # approval mechanism (agno requires_confirmation_tools,
                    # openai-agents needs_approval, ...) may ask a human
                    # first; the flow is not "unchecked" then.
                    if self.ctx.has_tool_framework:
                        for sub in ast.walk(stmt):
                            if isinstance(sub, ast.Call) and sub.keywords and _call_requests_approval(sub):
                                self.class_approval.add(stmt.name)
                                break
                    visit_body(stmt.body, f"{prefix}{stmt.name}.", stmt.name, parent)
                elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith)):
                    for sub in ("body", "orelse", "finalbody", "handlers"):
                        block = getattr(stmt, sub, None) or []
                        for item in block:
                            if isinstance(item, ast.ExceptHandler):
                                visit_body(item.body, prefix, cls, parent)
                        visit_body([s for s in block if isinstance(s, ast.stmt)], prefix, cls, parent)

        visit_body(self.tree.body, "", None)
        self._mark_class_tools()
        self._mark_registered_tools()
        self._mark_file_gate()
        self._collect_llm_objects()

    _SOURCE_HINT_ATTRS = frozenset(
        {"create", "parse", "stream", "complete", "complete_async", "generate_content", "completion", "acompletion"}
        | set(_LLM_INVOKE_METHODS)
    )

    def _index_all_calls(self) -> None:
        """Give every function the names it calls (nested defs included, as
        they are walked inline) and whether one could be an LLM SDK call.
        Syntactic and over-approximate: used only to skip functions that
        can't see model output."""
        funcs = [i for q, i in self.functions.items() if q != "<module>"]
        funcs.sort(key=lambda i: (i.node.end_lineno or i.node.lineno) - i.node.lineno, reverse=True)
        owner: dict[int, _FunctionInfo] = {}
        for info in funcs:
            for line in range(info.node.lineno, (info.node.end_lineno or info.node.lineno) + 1):
                owner[line] = info
        by_node = {id(i.node): i for i in funcs}
        module = self.functions["<module>"]
        for call in self._calls:
            info = owner.get(call.lineno, module)
            names: list[str] = []
            f = call.func
            if isinstance(f, ast.Attribute):
                names.append("." + f.attr)
                d = _dotted(f)
                if d:
                    names.append(d)
            elif isinstance(f, ast.Name):
                names.append(f.id)
            direct = self._could_be_source(call, info)
            while info is not None:
                info.calls.update(names)
                if direct:
                    info.direct_source = True
                parent = info.parent
                info = by_node.get(id(parent)) if parent is not None and not isinstance(info.node, ast.Module) else None
        for info in self.functions.values():
            info.indexed = True

    def _could_be_source(self, call: ast.Call, info: _FunctionInfo) -> bool:
        if not self.ctx.is_llm_file:
            return False
        llm_names = set(self.module_llm_names)
        if info.cls:
            llm_names |= self.class_llm_attrs.get(info.cls, set())
        if self._source_of_call(call, llm_names):
            return True
        # an LLM object built in this function (llm = ChatOpenAI(); llm.invoke)
        qualified = self.ctx.qualify(call.func)
        return bool(qualified and self.ctx.from_llm_package(qualified) and _LLM_CLASS_RE.match(qualified.split(".")[-1]))

    def maybe_source(self, qual: str, _seen: set[str] | None = None) -> bool:
        """Could this function see model output (directly, or through a
        function it calls)? Over-approximate; used to skip work only."""
        memo = self._maybe_source
        if qual in memo:
            return memo[qual]
        info = self.functions.get(qual)
        if info is None:
            return False
        memo[qual] = False  # recursion
        if not info.indexed:
            self._index_all_calls()
        result = info.direct_source
        if not result:
            for name in info.calls:
                if name.startswith("."):
                    method = name[1:]
                    for methods in self.class_methods.values():
                        target = methods.get(method)
                        if target and target != qual and self.maybe_source(target):
                            result = True
                            break
                elif name in self.by_simple:
                    if any(q != qual and self.maybe_source(q) for q in self.by_simple[name]):
                        result = True
                else:
                    head, _, rest = name.partition(".")
                    target = self.ctx.aliases.get(head)
                    if target and target.split(".")[0] not in LLM_PACKAGES:
                        full = f"{target}.{rest}" if rest else target
                        if self.external and hasattr(self.external, "maybe_source") and self.external.maybe_source(full):
                            result = True
                if result:
                    break
        memo[qual] = result
        return result

    def _mark_decorated_tool(self, info: _FunctionInfo) -> None:
        node = info.node
        assert not isinstance(node, ast.Module)
        if not self.ctx.has_tool_framework:
            return
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and _call_requests_approval(dec):
                info.approval = True
            target = dec.func if isinstance(dec, ast.Call) else dec
            # @Airlock(sandbox=True), @requires_permission(...), @guarded:
            # a wrapper that may check or sandbox the call.
            dec_name = (_dotted(target) or "").split(".")[-1]
            if _GUARD_DECORATOR_RE.search(dec_name) or (
                isinstance(dec, ast.Call) and any(k.arg and "sandbox" in k.arg.lower() for k in dec.keywords)
            ):
                info.approval = True
            qualified = self.ctx.qualify(target) or ""
            parts, _ = _attr_chain(target)
            last = parts[-1] if parts else ""
            root = qualified.split(".")[0]
            if last in {"tool", "function_tool"} and len(parts) == 1 and root in TOOL_PACKAGES:
                info.is_tool, info.tool_reason = True, f"@{last} from {qualified.rsplit('.', 1)[0]}"
            elif len(parts) >= 2 and last in {"tool", "tool_plain"}:
                info.is_tool, info.tool_reason = True, f"@{'.'.join(parts)}"
            elif last == "call_tool" and len(parts) >= 2 and root in {"mcp", "fastmcp"} | {parts[0]} and self.ctx.imports("mcp"):
                # mcp low-level Server: @server.call_tool() async def h(name, arguments)
                info.is_tool, info.tool_reason = True, f"@{'.'.join(parts)} (MCP call_tool handler)"
            elif last in {"register_for_llm", "register_for_execution", "kernel_function"}:
                info.is_tool, info.tool_reason = True, f"@{'.'.join(parts)}"

    _TOOL_BASES: ClassVar[dict[str, tuple[str, ...] | None]] = {
        "BaseTool": ("_run", "_arun"),
        "Tool": ("forward",),
        "Toolkit": None,
    }

    def _mark_class_tools(self) -> None:
        if not self.ctx.has_tool_framework:
            return
        for cls, bases in self.class_bases.items():
            for base in bases:
                simple = base.split(".")[-1].split("[")[0]
                qualified = self.ctx.aliases.get(base.split(".")[0], "")
                if simple not in self._TOOL_BASES or qualified.split(".")[0] not in TOOL_PACKAGES:
                    continue
                methods = self.class_methods.get(cls, {})
                entry = self._TOOL_BASES[simple]
                if entry is None:  # agno Toolkit: public methods are tools
                    names = [m for m in methods if not m.startswith("_")]
                else:
                    names = [m for m in entry if m in methods]
                for name in names:
                    info = self.functions[methods[name]]
                    info.is_tool, info.tool_reason = True, f"{name} of {cls}({simple})"

    def _mark_file_gate(self) -> None:
        """An agent in this file built with a per-tool-call check (middleware
        named like a guard, interrupt_before, tool guardrails): its tools
        are checked before they run, so none of this file's tools is
        reported as unchecked."""
        if not self.ctx.has_tool_framework:
            return
        for call in self._calls:
            for kw in call.keywords:
                if kw.arg in _AGENT_GATE_KWARGS and not _is_empty_const(kw.value):
                    self.file_gated = True
                if kw.arg == "middleware" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    text = ast.unparse(kw.value)
                    if _GUARD_DECORATOR_RE.search(text) or "HumanInTheLoop" in text:
                        self.file_gated = True
        if self.file_gated:
            for info in self.functions.values():
                if info.is_tool:
                    info.approval = True

    def _mark_registered_tools(self) -> None:
        """Tool(func=f), StructuredTool.from_function(f), FunctionTool(f),
        FunctionTool.from_defaults(fn=f), register_function(f, ...)."""
        if not self.ctx.has_tool_framework:
            return
        for node in self._calls:
            qualified = self.ctx.qualify(node.func) or ""
            parts = qualified.split(".")
            if parts[0] not in TOOL_PACKAGES:
                continue
            tail = parts[-1]
            candidates: list[ast.expr] = []
            if tail in {"Tool", "StructuredTool", "FunctionTool"} or tail in {"from_function", "from_defaults"}:
                for name in ("func", "fn", "coroutine", "async_fn"):
                    value = _kw(node, name)
                    if value is not None:
                        candidates.append(value)
                if tail in {"FunctionTool", "from_function"} and node.args:
                    candidates.append(node.args[0])
            elif tail == "register_function" and node.args:
                candidates.append(node.args[0])
            for cand in candidates:
                if isinstance(cand, ast.Name):
                    for qual in self.by_simple.get(cand.id, []):
                        info = self.functions[qual]
                        info.is_tool, info.tool_reason = True, f"registered with {tail}"

    def _collect_llm_objects(self) -> None:
        if not self.ctx.is_llm_file:
            return
        owner = self._line_owner_classes()
        for sub in self._assigns:
            if not isinstance(sub.value, (ast.Call, ast.BinOp)):
                continue
            selfs = [d for t in sub.targets if (d := _dotted(t)) and d.startswith("self.")]
            if not selfs:
                continue
            cls = owner.get(sub.lineno)
            if cls and self._is_llm_ctor(sub.value, set()):
                self.class_llm_attrs.setdefault(cls, set()).update(selfs)
        for stmt in self.tree.body:
            if isinstance(stmt, ast.Assign) and self._is_llm_ctor(stmt.value, self.module_llm_names):
                for t in stmt.targets:
                    self.module_llm_names.update(_target_names(t))

    def _line_owner_classes(self) -> dict[int, str]:
        """Line -> innermost class whose body holds it."""
        classes = [n for n in ast.walk(self.tree) if isinstance(n, ast.ClassDef)]
        classes.sort(key=lambda c: (c.end_lineno or c.lineno) - c.lineno, reverse=True)
        owner: dict[int, str] = {}
        for c in classes:
            for line in range(c.lineno, (c.end_lineno or c.lineno) + 1):
                owner[line] = c.name
        return owner

    def _is_llm_ctor(self, value: ast.expr, llm_names: set[str]) -> bool:
        """An expression that evaluates to an LLM object: a constructor of an
        LLM class, or a runnable built from one."""
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.BitOr):
            return self._is_llm_ctor(value.left, llm_names) or self._is_llm_ctor(value.right, llm_names)
        if isinstance(value, ast.Name):
            return value.id in llm_names
        if isinstance(value, ast.Attribute):
            d = _dotted(value)
            return bool(d and d in llm_names)
        if not isinstance(value, ast.Call):
            return False
        qualified = self.ctx.qualify(value.func)
        if qualified and self.ctx.from_llm_package(qualified):
            simple = qualified.split(".")[-1]
            if _LLM_CLASS_RE.match(simple) and qualified.split(".")[0] not in {"openai", "anthropic"}:
                return True
            if qualified.startswith(("google.generativeai.GenerativeModel", "google.genai")) and simple == "GenerativeModel":
                return True
        # model.with_structured_output(...), llm.bind_tools(...), etc.
        if isinstance(value.func, ast.Attribute) and self._is_llm_ctor(value.func.value, llm_names):
            return value.func.attr in {"with_structured_output", "bind_tools", "bind", "with_retry", "with_config", "pipe"}
        name = ""
        if isinstance(value.func, (ast.Name, ast.Attribute)):
            name = (_dotted(value.func) or "").split(".")[-1]
        if name and _RUNNABLE_FACTORY_RE.search(name):
            args = list(value.args) + [k.value for k in value.keywords]
            if any(self._is_llm_ctor(a, llm_names) for a in args):
                return qualified is not None and self.ctx.from_llm_package(qualified) or name.startswith("create_")
        return False

    # ------------------------------------------------------------- sources

    def _source_of_call(self, call: ast.Call, llm_names: set[str]) -> str | None:
        parts, base = _attr_chain(call.func)
        if not parts:
            return None
        for chain in _OPENAI_CHAINS:
            if _ends_with(parts, chain) or (not isinstance(base, ast.Name) and tuple(parts) == chain):
                return ".".join(chain)
        for chain, module in _GUARDED_CHAINS:
            if (_ends_with(parts, chain) or (not isinstance(base, ast.Name) and tuple(parts) == chain)) and self.ctx.imports(module):
                if module == "anthropic" and self.ctx.imports("twilio"):
                    continue
                return ".".join(chain)
        qualified = self.ctx.qualify(call.func)
        if qualified in _SOURCE_FUNCTIONS:
            return qualified
        if qualified and qualified.startswith("litellm.") and qualified.split(".")[-1] in {"completion", "acompletion"}:
            return qualified
        # llm.invoke(...) / chain.run(...) / llm(...) on an LLM object
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in _LLM_INVOKE_METHODS
            and self._is_llm_ctor(call.func.value, llm_names)
        ):
            return f"{ast.unparse(call.func.value)}.{call.func.attr}"
        if isinstance(call.func, (ast.Name, ast.Attribute)):
            d = _dotted(call.func)
            if d and d in llm_names:
                return f"{d}(...)"
        return None

    # ------------------------------------------------------------ analysis

    def class_node(self, name: str) -> ast.ClassDef | None:
        if self._class_nodes is None:
            self._class_nodes = {n.name: n for n in ast.walk(self.tree) if isinstance(n, ast.ClassDef)}
        return self._class_nodes.get(name)

    def constrained_type(self, ann: ast.expr | None) -> tuple[bool, set[str]]:
        """For a parameter annotation naming a class: (whole value is
        constrained, constrained field names). An Enum can only hold its
        members; a pydantic/dataclass field typed int/bool/Literal/Enum or
        declared with Field(pattern=...) can't carry free text."""
        cls, an = self._resolve_class(ann)
        if cls is None or an is None:
            return False, set()
        bases = {ast.unparse(b).split(".")[-1] for b in cls.bases}
        if bases & {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"}:
            return True, set()
        fields: set[str] = set()
        for stmt in cls.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                if _annotation_is_clean(stmt.annotation) or an._ann_is_enum(stmt.annotation) or isinstance(stmt.value, ast.Call) and _kw(stmt.value, "pattern") is not None or _annotated_has_pattern(stmt.annotation):
                    fields.add(name)
        return False, fields

    def _ann_is_enum(self, ann: ast.expr) -> bool:
        whole, _ = self.constrained_type(ann) if isinstance(ann, (ast.Name, ast.Attribute)) else (False, set())
        return whole

    def _resolve_class(self, ann: ast.expr | None) -> tuple[ast.ClassDef | None, PythonFileAnalyzer | None]:
        if ann is None:
            return None, None
        if isinstance(ann, ast.Subscript) and (_dotted(ann.value) or "").split(".")[-1] in {"Optional", "Annotated"}:
            inner = ann.slice.elts[0] if isinstance(ann.slice, ast.Tuple) and ann.slice.elts else ann.slice
            return self._resolve_class(inner)
        if not isinstance(ann, (ast.Name, ast.Attribute)):
            return None, None
        dotted = _dotted(ann) or ""
        local = self.class_node(dotted)
        if local is not None:
            return local, self
        qualified = self.ctx.qualify(ann)
        if qualified and hasattr(self.external, "class_node"):
            return self.external.class_node(qualified)
        return None, None

    def summary_for(self, qual: str) -> FuncSummary | None:
        """Summary of a function in this file, computed on first use.

        A function still being summarised (recursion) reads as empty, which
        can only drop findings, never add one."""
        if qual in self.summaries:
            return self.summaries[qual]
        info = self.functions.get(qual)
        if info is None or qual == "<module>":
            return None
        if qual in self._in_progress:
            return FuncSummary()
        self._in_progress.add(qual)
        try:
            summary = _FunctionPass(self, info, mode="summary").run_summary()
        finally:
            self._in_progress.discard(qual)
        self.summaries[qual] = summary
        return summary

    def exported_functions(self) -> dict[str, str]:
        """Dotted name -> qualname for this file's module-level functions."""
        if not self.module_name:
            return {}
        return {
            f"{self.module_name}.{qual}": qual
            for qual, info in self.functions.items()
            if qual != "<module>" and info.cls is None and "." not in qual
        }

    def uses_external_source(self) -> bool:
        for local, target in self.ctx.aliases.items():
            if target.split(".")[0] in LLM_PACKAGES or not self._name_is_called(local):
                continue
            ext = self.external.get(target)
            if ext and (ext.summary.returns_model or ext.summary.param_sinks):
                return True
        return False

    def _name_is_called(self, local: str) -> bool:
        if self._called_names is None:
            self._called_names = {
                (_dotted(n.func) or "").split(".")[0] for n in ast.walk(self.tree) if isinstance(n, ast.Call)
            }
        return local in self._called_names

    def is_relevant(self) -> bool:
        return self.ctx.is_llm_file or self.uses_external_source() or any(i.is_tool for i in self.functions.values())

    def report(self) -> list[RawFinding]:
        for qual, info in self.functions.items():
            if not (info.is_tool or self.maybe_source(qual)):
                continue
            _FunctionPass(self, info, mode="report").run_report()
        # One finding per (rule, sink line).
        seen: dict[tuple[str, int], RawFinding] = {}
        for f in self.findings:
            key = (f.rule_id, f.line)
            prev = seen.get(key)
            if prev is None or (prev.confidence == "hint" and f.confidence == "high"):
                seen[key] = f
        return sorted(seen.values(), key=lambda f: (f.line, f.rule_id))

    def analyze(self) -> list[RawFinding]:
        if not self.is_relevant():
            return []
        return self.report()


# --------------------------------------------------------------------------
# Per-function pass
# --------------------------------------------------------------------------

_SHELL_FUNCS = {
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.Popen",
    "subprocess.getoutput",
    "subprocess.getstatusoutput",
}
_ALWAYS_SHELL = {
    "os.system": "os.system",
    "os.popen": "os.popen",
    "subprocess.getoutput": "subprocess.getoutput",
    "subprocess.getstatusoutput": "subprocess.getstatusoutput",
    "asyncio.create_subprocess_shell": "asyncio.create_subprocess_shell",
    "commands.getoutput": "commands.getoutput",
    "pexpect.run": "pexpect.run",
    "pexpect.spawn": "pexpect.spawn",
}
_EXEC_PROGRAM = {
    "asyncio.create_subprocess_exec",
    "os.execv",
    "os.execvp",
    "os.execl",
    "os.execlp",
    "os.spawnv",
    "os.spawnvp",
    "os.spawnl",
    "os.spawnlp",
    "pty.spawn",
}
_CODE_EXEC = {"eval": "eval", "exec": "exec", "compile": "compile"}
_SQL_METHODS = {"execute", "executemany", "executescript", "exec_driver_sql", "mogrify"}
_SQL_RECEIVER_RE = re.compile(
    r"(?i)^(self\.)?_?(c|cur|curs|cursor|conn|connection|con|db|database|engine|session|sess|sqlite|duckdb|pg|sql)"
    r"(_\w+)?\d*$"
)
_DB_PACKAGES = frozenset(
    {
        "sqlite3",
        "aiosqlite",
        "psycopg2",
        "psycopg",
        "asyncpg",
        "pymysql",
        "MySQLdb",
        "mysql",
        "sqlalchemy",
        "sqlmodel",
        "duckdb",
        "snowflake",
        "clickhouse_driver",
        "clickhouse_connect",
        "databricks",
        "pyodbc",
        "cx_Oracle",
        "oracledb",
        "peewee",
        "django",
        "psycopg_pool",
        "pymssql",
        "trino",
        "pyhive",
        "google",
        "langchain_community",
    }
)
_SQL_FUNCS = {
    "pandas.read_sql",
    "pandas.read_sql_query",
    "pd.read_sql",
    "pd.read_sql_query",
    "duckdb.sql",
    "duckdb.query",
    "duckdb.execute",
    "sqlalchemy.text",
}
_HTML_FUNCS = {
    "markupsafe.Markup": "Markup",
    "flask.Markup": "Markup",
    "jinja2.Markup": "Markup",
    "django.utils.safestring.mark_safe": "mark_safe",
    "flask.render_template_string": "render_template_string",
    "jinja2.Template": "jinja2.Template",
    "fastapi.responses.HTMLResponse": "HTMLResponse",
    "starlette.responses.HTMLResponse": "HTMLResponse",
}
_FILE_WRITE_FUNCS = {
    "os.remove": "os.remove",
    "os.unlink": "os.unlink",
    "os.rmdir": "os.rmdir",
    "shutil.rmtree": "shutil.rmtree",
    "shutil.move": "shutil.move",
}
_PATH_WRITE_METHODS = {"write_text", "write_bytes", "unlink", "rmdir", "touch"}


class _FunctionPass:
    def __init__(self, analyzer: PythonFileAnalyzer, info: _FunctionInfo, mode: str):
        self.a = analyzer
        self.info = info
        self.mode = mode
        self.env: dict[str, frozenset] = {}
        self.llm_names: set[str] = set(analyzer.module_llm_names)
        if info.cls:
            self.llm_names |= analyzer.class_llm_attrs.get(info.cls, set())
        self.guard_stack: list[ast.expr] = []
        self.obj_class: dict[str, str] = {}  # var -> class defined in this file
        self.clean_fields: dict[str, set[str]] = {}  # param -> constrained model fields
        self.guarded_names: set[str] = set()
        self.guarded_origins: set[Origin] = set()
        self.check_results: dict[str, set[str]] = {}
        self.fixed_argv: set[str] = set()
        self.argv_from_call: set[str] = set()  # argv built by a helper we can't see into
        self.pending_lookups: dict[str, set[str]] = {}  # cursor -> values bound in a lookup query
        # Containers filled entry by entry (state["k"] = v): base -> key text -> taint
        self.keyed: dict[str, dict[str, frozenset]] = {}
        self.dict_literals: dict[str, ast.Dict] = {}
        self.list_literals: dict[str, ast.List | ast.Tuple] = {}
        self.argv_exprs: dict[str, ast.expr] = {}  # name -> list or list concatenation it was built from
        self.confirmed = False
        self.returns: set[Origin] = set()
        self.summary = FuncSummary()
        self.via: dict[str, tuple[int, ...]] = {}
        self._seed_scope_objects()

    def _seed_scope_objects(self) -> None:
        """Objects created in the module or the enclosing function (db =
        Database(...), llm = ChatOpenAI(...)) are visible to this function."""
        scopes = [self.a.tree.body]
        if self.info.parent is not None:
            scopes.append(self.info.parent.body)  # type: ignore[attr-defined]
        for body in scopes:
            for stmt in body:
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
                    cls = self._local_class_of(stmt.value)
                    for t in stmt.targets:
                        for name in _target_names(t):
                            if cls:
                                self.obj_class[name] = cls
                            if self.a._is_llm_ctor(stmt.value, self.llm_names):
                                self.llm_names.add(name)

    # ---------------------------------------------------------- entry points

    def _seed(self, as_params: bool) -> None:
        node = self.info.node
        if isinstance(node, ast.Module):
            return
        if not as_params and self.info.is_tool and (self.info.approval or self.info.cls in self.a.class_approval):
            return
        for i, (name, ann) in enumerate(zip(self.info.params, self.info.param_annotations)):
            if name in _SKIP_TOOL_PARAMS or _annotation_is_context(ann):
                continue
            if self.info.is_tool and not as_params:
                if _annotation_is_clean(ann):
                    continue
                whole, fields = self.a.constrained_type(ann)
                if whole:
                    continue
                if fields:
                    self.clean_fields[name] = fields
                self.env[name] = frozenset({Origin("tool_arg", node.lineno, f"{name} of tool {node.name} ({self.info.tool_reason})")})
            elif as_params:
                self.env[name] = frozenset({Origin("param", node.lineno, name, i)})
        if node.args.vararg and self.info.is_tool and not as_params:
            self.env[node.args.vararg.arg] = frozenset({Origin("tool_arg", node.lineno, f"*{node.args.vararg.arg} of tool {node.name}")})
        if node.args.kwarg and self.info.is_tool and not as_params:
            self.env[node.args.kwarg.arg] = frozenset({Origin("tool_arg", node.lineno, f"**{node.args.kwarg.arg} of tool {node.name}")})

    def _body(self) -> list[ast.stmt]:
        return self.info.node.body

    def run_summary(self) -> FuncSummary:
        self._seed(as_params=True)
        self._block(self._body())
        model = tuple(sorted((o for o in self.returns if o.kind == "model"), key=lambda o: o.line))
        passthrough = frozenset(o.param for o in self.returns if o.kind == "param")
        self.summary.returns_model = model
        self.summary.passthrough = passthrough
        return self.summary

    def run_report(self) -> None:
        self._seed(as_params=False)
        self._block(self._body())

    # ------------------------------------------------------------ statements

    def _block(self, body: list[ast.stmt]) -> None:
        for stmt in body:
            self._stmt(stmt)

    def _assign(self, targets: list[ast.expr], value: ast.expr | None, line: int) -> None:
        taint = self.taint(value) if value is not None else _EMPTY
        # err = self._check_command(cmd); if err: return  -> cmd is checked
        checked: set[str] = set()
        if self._is_lookup(value):
            # state = PENDING.get(pid); if not state: return  -> pid was looked up
            key = value.args[0] if isinstance(value, ast.Call) else value.slice  # type: ignore[union-attr]
            checked = self._tainted_names_in(key)
            if isinstance(value, ast.Subscript):
                self._mark_checked(checked)  # TABLE[pid] raises on an unknown key
        elif isinstance(value, (ast.Call, ast.Await)):
            if self._is_check_call(value):
                checked = self._guard_names(value, enclosing=False)
        elif isinstance(value, (ast.UnaryOp, ast.Compare, ast.BoolOp)):
            checked = self._guard_names(value, enclosing=False)
        elif isinstance(value, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            # unknown = [t for t in wanted if t not in names]; if unknown: return
            conds = [c for comp in value.generators for c in comp.ifs]
            if conds:
                checked = self._guard_names(value, enclosing=False)
        is_llm = value is not None and self.a._is_llm_ctor(value, self.llm_names)
        for target in targets:
            names = _target_names(target)
            if isinstance(target, ast.Subscript):
                base = _dotted(target.value)
                if base:
                    # Track the entry by its key, so state["report"] = model
                    # output doesn't make state["report_time"] model output.
                    key = ast.unparse(target.slice)
                    if base not in self.env or base in self.keyed:
                        entries = self.keyed.setdefault(base, {})
                        if taint:
                            entries[key] = taint
                        else:
                            entries.pop(key, None)
                    if taint:
                        self.env[base] = self.env.get(base, _EMPTY) | taint
                continue
            for name in names:
                self.keyed.pop(name, None)
                if isinstance(value, ast.Dict):
                    self.dict_literals[name] = value
                else:
                    self.dict_literals.pop(name, None)
                if isinstance(value, (ast.List, ast.Tuple)):
                    self.list_literals[name] = value
                elif not isinstance(target, ast.Subscript):
                    self.list_literals.pop(name, None)
                if isinstance(value, (ast.List, ast.Tuple, ast.BinOp)):
                    self.argv_exprs[name] = value
                else:
                    self.argv_exprs.pop(name, None)
                if taint:
                    self.env[name] = taint
                    self.via[name] = self._via_of(value) + (line,)
                else:
                    self.env.pop(name, None)
                    self.via.pop(name, None)
                if is_llm:
                    self.llm_names.add(name)
                cls_name = self._local_class_of(value)
                if cls_name:
                    self.obj_class[name] = cls_name
                else:
                    self.obj_class.pop(name, None)
                if checked:
                    self.check_results[name] = checked
                else:
                    self.check_results.pop(name, None)
                # argv lists whose program is fixed: cmd = ["grep", "-rn"]
                if isinstance(value, (ast.List, ast.Tuple)) and value.elts and not isinstance(value.elts[0], ast.Starred):
                    if not self.taint(value.elts[0]):
                        self.fixed_argv.add(name)
                    else:
                        self.fixed_argv.discard(name)
                elif isinstance(value, ast.BinOp) and isinstance(value.left, (ast.List, ast.Tuple)) and value.left.elts:
                    # ["tmux"] + args
                    if not self.taint(value.left.elts[0]):
                        self.fixed_argv.add(name)
                elif not (isinstance(value, ast.BinOp) and _dotted(value.left) in self.fixed_argv):
                    self.fixed_argv.discard(name)
                if isinstance(value, ast.Call) and not _splits_text(value):
                    self.argv_from_call.add(name)
                else:
                    self.argv_from_call.discard(name)

    def _via_of(self, expr: ast.expr | None) -> tuple[int, ...]:
        if expr is None:
            return ()
        best: tuple[int, ...] = ()
        for sub in ast.walk(expr):
            d = _dotted(sub) if isinstance(sub, (ast.Name, ast.Attribute)) else None
            if d and d in self.via and len(self.via[d]) > len(best):
                best = self.via[d]
        return best[-6:]

    def _stmt(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.ClassDef):
            return  # analysed on its own
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # A nested def closes over this scope: walk it inline so a sink in
            # the closure sees the outer values (its own parameters shadow).
            if isinstance(self.info.node, ast.Module):
                return
            saved_env, saved_returns = dict(self.env), set(self.returns)
            for a in stmt.args.posonlyargs + stmt.args.args + stmt.args.kwonlyargs:
                self.env.pop(a.arg, None)
            self._block(stmt.body)
            self.env, self.returns = saved_env, saved_returns
            return
        if isinstance(stmt, ast.Assign):
            self._scan_expr(stmt.value)
            self._assign(stmt.targets, stmt.value, stmt.lineno)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                self._scan_expr(stmt.value)
                self._assign([stmt.target], stmt.value, stmt.lineno)
        elif isinstance(stmt, ast.AugAssign):
            self._scan_expr(stmt.value)
            taint = self.taint(stmt.value)
            for name in _target_names(stmt.target):
                if taint:
                    self.env[name] = self.env.get(name, _EMPTY) | taint
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            self._scan_expr(stmt.iter)
            taint = self.taint(stmt.iter)
            for name in _target_names(stmt.target):
                if taint:
                    self.env[name] = taint
                    self.via[name] = self._via_of(stmt.iter) + (stmt.lineno,)
            self._block(stmt.body)
            self._block(stmt.orelse)
        elif isinstance(stmt, ast.While):
            self._scan_expr(stmt.test)
            self._guarded_block(stmt.test, stmt.body)
            self._block(stmt.orelse)
        elif isinstance(stmt, ast.If):
            self._scan_expr(stmt.test)
            self._guarded_block(stmt.test, stmt.body)
            # "if x not in ALLOWED: refuse  else: run(x)": the else branch is
            # checked by the same test, so it runs under it too. (An
            # allowlist-shaped test only ever suppresses; it never adds.)
            if stmt.orelse and not (len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If)):
                self._guarded_block(stmt.test, stmt.orelse)
            else:
                self._block(stmt.orelse)
            if self._exits(stmt.body):
                names = self._guard_names(stmt.test, enclosing=False)
                for sub in ast.walk(stmt.test):
                    if isinstance(sub, ast.Name) and sub.id in self.check_results:
                        names |= self.check_results[sub.id]
                    if isinstance(sub, (ast.Name, ast.Attribute)):
                        d = _dotted(sub)
                        if d in self.pending_lookups:
                            names |= self.pending_lookups.pop(d)
                self._mark_checked(names)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                self._scan_expr(item.context_expr)
                if item.optional_vars is not None:
                    self._assign([item.optional_vars], item.context_expr, stmt.lineno)
            self._block(stmt.body)
        elif isinstance(stmt, ast.Try):
            self._block(stmt.body)
            for handler in stmt.handlers:
                self._block(handler.body)
            self._block(stmt.orelse)
            self._block(stmt.finalbody)
        elif isinstance(stmt, ast.Return):
            if stmt.value is not None:
                self._scan_expr(stmt.value)
                # A value returned after a check (if not is_safe(sql): return
                # ...) reaches callers checked.
                if not self._is_guarded(stmt.value):
                    self.returns |= set(self.taint(stmt.value))
        elif isinstance(stmt, ast.Assert):
            self._scan_expr(stmt.test)
            self._mark_checked(self._guard_names(stmt.test, enclosing=False))
        elif isinstance(stmt, ast.Expr):
            self._scan_expr(stmt.value)
            # validate_path(p) / require_pane(pane) / check_x(v) on its own
            # line raises on bad input: it checks what follows.
            if self._is_check_call(stmt.value):
                self._mark_checked(self._guard_names(stmt.value, enclosing=False))
            # list.append(tainted) / dict.update(tainted) taints the container
            value = stmt.value
            if isinstance(value, ast.Await):
                value = value.value
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute)
                and value.func.attr in {"append", "extend", "insert", "update", "add"}
            ):
                base = _dotted(value.func.value)
                taint = _EMPTY
                for arg in value.args:
                    taint |= self.taint(arg)
                if base and taint:
                    self.env[base] = self.env.get(base, _EMPTY) | taint
        elif isinstance(stmt, ast.Match):
            self._scan_expr(stmt.subject)
            for case in stmt.cases:
                self._block(case.body)

    def _mark_checked(self, names: set[str]) -> None:
        self.guarded_names |= names
        for name in names:
            self.guarded_origins |= set(self.env.get(name, _EMPTY))

    def _guarded_block(self, test: ast.expr, body: list[ast.stmt]) -> None:
        self.guard_stack.append(test)
        reviewed: set[Origin] = set()
        if any(
            isinstance(n, ast.Call) and _REVIEW_CALL_RE.search(_dotted(n.func) or "") for n in ast.walk(test)
        ):
            # Values that exist before the press were on screen to review;
            # model output produced inside the branch was not.
            for taint in self.env.values():
                reviewed |= set(taint)
            reviewed -= self.guarded_origins
        self.guarded_origins |= reviewed
        try:
            self._block(body)
        finally:
            self.guard_stack.pop()
            self.guarded_origins -= reviewed

    @staticmethod
    def _exits(body: list[ast.stmt]) -> bool:
        if not body:
            return False
        last = body[-1]
        if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
            return True
        # st.stop(), sys.exit(1), abort(400): the rest of the function doesn't run
        if isinstance(last, ast.Expr) and isinstance(last.value, ast.Call):
            name = _dotted(last.value.func) or ""
            return name in _EXIT_CALLS
        return False

    # --------------------------------------------------------------- guards

    def _is_guard_test(self, test: ast.expr) -> bool:
        return bool(self._guard_names(test, enclosing=False))

    def _guard_names(self, test: ast.expr, enclosing: bool, dispatch_ok: bool = True) -> set[str]:
        # Bind comprehension variables (t in [t for t in wanted if t not in
        # names]) so a check written as a comprehension is seen, and count it
        # as a check on the iterable too.
        comps = [n for n in ast.walk(test) if isinstance(n, ast.comprehension)]
        if not comps:
            return self._guard_names_inner(test, enclosing, dispatch_ok)
        saved = dict(self.env)
        iter_names: dict[str, set[str]] = {}
        try:
            for comp in comps:
                taint = self.taint(comp.iter)
                for name in _target_names(comp.target):
                    if taint:
                        self.env[name] = taint
                        iter_names[name] = self._tainted_names_in(comp.iter) - {name}
            names = self._guard_names_inner(test, enclosing, dispatch_ok)
            for name in list(names):
                if name in iter_names:
                    names |= iter_names[name]
            return {n for n in names if n in saved}
        finally:
            self.env = saved

    def _guard_names_inner(self, test: ast.expr, enclosing: bool, dispatch_ok: bool = True) -> set[str]:
        memo: dict[int, frozenset] = {}
        real_taint = self.taint

        def taint(node: ast.expr) -> frozenset:
            key = id(node)
            if key not in memo:
                memo[key] = real_taint(node)
            return memo[key]

        self.taint = taint  # type: ignore[method-assign]
        try:
            return self._guard_names_body(test, enclosing, dispatch_ok)
        finally:
            del self.taint

    def _guard_names_body(self, test: ast.expr, enclosing: bool, dispatch_ok: bool = True) -> set[str]:
        """Tainted names whose content the test checks.

        Only operands that are tainted themselves count, so a test on a
        response's metadata (finish_reason == "stop") is not a check on the
        text. For an enclosing if, "```" in text (the sink runs when the text
        contains something) does not restrict the value and is not a check;
        the same test before an early return or raise is one (a denylist).
        """
        names: set[str] = set()
        for node in ast.walk(test):
            if isinstance(node, ast.Compare):
                if all(isinstance(o, ast.Constant) and o.value is None for o in node.comparators):
                    continue
                for i, op in enumerate(node.ops):
                    if not isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)):
                        continue
                    left = node.left if i == 0 else node.comparators[i - 1]
                    right = node.comparators[i]
                    if isinstance(left, (ast.Constant, ast.JoinedStr)) and (
                        (enclosing and isinstance(op, ast.In)) or (not enclosing and isinstance(op, ast.NotIn))
                    ):
                        # "x" in text around the sink, or "key" not in args
                        # before a raise: a presence or required-key test,
                        # not a check on what the value contains.
                        continue
                    if isinstance(op, (ast.Eq, ast.NotEq)) and any(_is_empty_const(o) for o in (left, right)):
                        continue  # emptiness test, not a content check
                    if not dispatch_ok and isinstance(op, (ast.Eq, ast.NotEq)) and any(
                        isinstance(o, ast.Constant) for o in (left, right)
                    ):
                        continue
                    for operand in (left, right):
                        if self.taint(operand):
                            names |= self._tainted_names_in(operand)
            elif isinstance(node, ast.Call):
                callee = self.a.ctx.qualify(node.func) or ""
                simple = callee.split(".")[-1]
                if simple in _NON_GUARD_CALLS or callee in _CONFIRM_CALLS:
                    continue
                if not isinstance(node.func, ast.Attribute) and not _GUARD_HELPER_RE.search(simple) and not simple.startswith(("is_", "has_", "match", "search", "fullmatch")):
                    continue
                for arg in [*node.args, *(k.value for k in node.keywords)]:
                    if self.taint(arg):
                        names |= self._tainted_names_in(arg)
                if isinstance(node.func, ast.Attribute):
                    method = node.func.attr
                    recv_tainted = bool(self.taint(node.func.value))
                    if recv_tainted and method not in _STR_METHODS - {"startswith", "endswith"}:
                        names |= self._tainted_names_in(node.func.value)
        return names

    def _local_class_of(self, value: ast.expr | None) -> str | None:
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in self.a.class_methods:
            return value.func.id
        return None

    def _method_qual(self, func: ast.expr) -> tuple[str | None, int]:
        """Qualname of a same-file function or method a call resolves to,
        and the argument offset (1 for bound methods)."""
        if isinstance(func, ast.Name):
            quals = self.a.by_simple.get(func.id)
            return (quals[-1] if quals else None), 0
        if isinstance(func, ast.Attribute):
            recv = func.value
            cls = None
            if isinstance(recv, ast.Name) and recv.id == "self":
                cls = self.info.cls
            else:
                d = _dotted(recv)
                if d:
                    cls = self.obj_class.get(d)
            if cls:
                return self.a.class_methods.get(cls, {}).get(func.attr), 1
        return None, 0

    def _is_check_call(self, value: ast.expr) -> bool:
        if isinstance(value, ast.Await):
            value = value.value
        if not isinstance(value, ast.Call):
            return False
        name = (_dotted(value.func) or "").split(".")[-1]
        return bool(_GUARD_HELPER_RE.search(name)) or name.startswith(("is_", "has_"))

    def _tainted_names_in(self, expr: ast.expr) -> set[str]:
        out: set[str] = set()
        for sub in ast.walk(expr):
            if isinstance(sub, (ast.Name, ast.Attribute)):
                d = _dotted(sub)
                if d and d in self.env:
                    out.add(d)
        return out

    def _is_guarded(self, sink_expr: ast.expr) -> bool:
        if self.confirmed:
            return True
        used = self._tainted_names_in(sink_expr)
        sink_origins = set(self.taint(sink_expr))
        if used & self.guarded_names:
            return True
        if self._origins_checked(sink_origins, self.guarded_origins):
            return True
        for test in self.guard_stack:
            names = self._guard_names(test, enclosing=True)
            for sub in ast.walk(test):
                if isinstance(sub, ast.Name) and sub.id in self.check_results:
                    names |= self.check_results[sub.id]
            if used & names:
                return True
            # A check on another value from the same source (parts[0] in
            # ALLOWED, then run(cmd)) guards the sink; an equality dispatch
            # on a sibling field (tool_call.function.name == "run") doesn't.
            test_origins: set[Origin] = set()
            for name in self._guard_names(test, enclosing=True, dispatch_ok=False):
                test_origins |= set(self.env.get(name, _EMPTY))
            if self._origins_checked(sink_origins, test_origins):
                return True
        return False

    @staticmethod
    def _origins_checked(sink: set[Origin], checked: set[Origin]) -> bool:
        """A check on arguments covers arguments["x"]; one on arguments["a"]
        doesn't cover arguments["b"]."""
        if not checked:
            return False
        for o in sink:
            if o in checked or o.base() in checked:
                return True
            if o.field:
                parts = o.field.split(".")
                for i in range(1, len(parts)):
                    if replace(o, field=".".join(parts[:i])) in checked:
                        return True
        return False

    # ---------------------------------------------------------------- taint

    def taint(self, expr: ast.expr | None) -> frozenset:
        if expr is None:
            return _EMPTY
        if isinstance(expr, ast.Name):
            return self.env.get(expr.id, _EMPTY)
        if isinstance(expr, ast.Attribute):
            d = _dotted(expr)
            if d and d in self.env:
                return self.env[d]
            if expr.attr in _METADATA_FIELDS:
                return _EMPTY
            if expr.attr in _SANITIZER_METHODS:
                return _EMPTY
            if isinstance(expr.value, ast.Name) and expr.attr in self.clean_fields.get(expr.value.id, ()):
                return _EMPTY
            return self.taint(expr.value)
        if isinstance(expr, ast.Subscript):
            if isinstance(expr.slice, ast.Constant) and expr.slice.value in _METADATA_FIELDS:
                return _EMPTY
            base = _dotted(expr.value)
            if base in self.keyed:
                return self.keyed[base].get(ast.unparse(expr.slice), _EMPTY)
            inner = self.taint(expr.value)
            key = _const_str(expr.slice)
            return _with_field(inner, key) if key and inner else inner
        if isinstance(expr, ast.JoinedStr):
            out = _EMPTY
            for value in expr.values:
                if isinstance(value, ast.FormattedValue):
                    out |= self.taint(value.value)
            return out
        if isinstance(expr, ast.BinOp):
            if isinstance(expr.op, (ast.Add, ast.Mod)):
                return self.taint(expr.left) | self.taint(expr.right)
            return _EMPTY
        if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
            out = _EMPTY
            for elt in expr.elts:
                out |= self.taint(elt)
            return out
        if isinstance(expr, ast.Dict):
            out = _EMPTY
            for v in expr.values:
                out |= self.taint(v)
            return out
        if isinstance(expr, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return self._comp_taint(expr, expr.elt)
        if isinstance(expr, ast.DictComp):
            return self._comp_taint(expr, expr.value)
        if isinstance(expr, ast.IfExp):
            return self.taint(expr.body) | self.taint(expr.orelse)
        if isinstance(expr, ast.BoolOp):
            if isinstance(expr.op, ast.Or):
                out = _EMPTY
                for v in expr.values:
                    out |= self.taint(v)
                return out
            return self.taint(expr.values[-1])
        if isinstance(expr, ast.Await):
            return self.taint(expr.value)
        if isinstance(expr, ast.Starred):
            return self.taint(expr.value)
        if isinstance(expr, ast.NamedExpr):
            taint = self.taint(expr.value)
            if taint:
                self.env[expr.target.id] = taint
            return taint
        if isinstance(expr, ast.Call):
            return self._call_taint(expr)
        return _EMPTY

    def _comp_taint(self, comp: ast.expr, elt: ast.expr) -> frozenset:
        saved = dict(self.env)
        try:
            for gen in comp.generators:  # type: ignore[attr-defined]
                taint = self.taint(gen.iter)
                for name in _target_names(gen.target):
                    if taint:
                        self.env[name] = taint
                    else:
                        self.env.pop(name, None)
            return self.taint(elt)
        finally:
            self.env = saved

    def _call_taint(self, call: ast.Call) -> frozenset:
        source = self.a._source_of_call(call, self.llm_names)
        if source:
            return frozenset({Origin("model", call.lineno, source)})
        qualified = self.a.ctx.qualify(call.func) or ""
        simple = qualified.split(".")[-1] if qualified else ""
        if qualified in _SANITIZERS or simple in {"quote", "escape", "secure_filename", "basename"}:
            return _EMPTY
        if qualified in _CONFIRM_CALLS:
            return _EMPTY
        if simple and _VALIDATOR_RESULT_RE.search(simple):
            # validated = _validate_readonly_sql(sql): what comes back is the
            # checked value (or the call raised).
            return _EMPTY
        args_taint = _EMPTY
        for arg in call.args:
            args_taint |= self.taint(arg)
        for kw in call.keywords:
            args_taint |= self.taint(kw.value)
        if qualified in _PASSTHROUGH_CALLS:
            return args_taint
        if qualified == "getattr" and call.args:
            return self.taint(call.args[0])
        if isinstance(call.func, ast.Attribute):
            method = call.func.attr
            recv = self.taint(call.func.value)
            if method in _SANITIZER_METHODS:
                return _EMPTY
            if method == "join":
                return recv | args_taint
            base = _dotted(call.func.value)
            if method in {"get", "pop"} and base in self.keyed and call.args:
                return self.keyed[base].get(ast.unparse(call.args[0]), _EMPTY)
            if method in {"get", "pop"} and recv and call.args and _const_str(call.args[0]):
                return _with_field(recv, _const_str(call.args[0]) or "")
            if recv and (method in _STR_METHODS or method.startswith(("strip", "parse"))):
                return recv
            # "sep".join(tainted) / "{}".format(tainted)
            if isinstance(call.func.value, ast.Constant) and method in {"join", "format"}:
                return args_taint
            # self.method(...) / obj.method(...) on a class in this file
            qual, offset = self._method_qual(call.func)
            if qual:
                return self._apply_summary(qual, call, offset=offset)
            # re.compile(...).search(tainted)
            if method in {"search", "match", "fullmatch", "findall", "finditer", "sub"} and args_taint:
                return args_taint
        if isinstance(call.func, ast.Name):
            quals = self.a.by_simple.get(call.func.id)
            if quals:
                return self._apply_summary(quals[-1], call, offset=0)
        ext = self.a.external.get(qualified) if qualified else None
        if ext is not None:
            out = frozenset(ext.summary.returns_model)
            for i, arg in enumerate(self._args_for(call, ext.params, 0)):
                if arg is not None and i in ext.summary.passthrough:
                    out |= self.taint(arg)
            return out
        return _EMPTY

    def _apply_summary(self, qual: str, call: ast.Call, offset: int) -> frozenset:
        summary = self.a.summary_for(qual)
        info = self.a.functions.get(qual)
        if summary is None or info is None:
            return _EMPTY
        out = frozenset(summary.returns_model)
        for i, arg in enumerate(self._positional_args(call, info, offset)):
            if arg is not None and i in summary.passthrough:
                out |= self.taint(arg)
        return out

    @staticmethod
    def _positional_args(call: ast.Call, info: _FunctionInfo, offset: int) -> list[ast.expr | None]:
        return _FunctionPass._args_for(call, info.params, offset)

    @staticmethod
    def _args_for(call: ast.Call, params: list[str], offset: int) -> list[ast.expr | None]:
        args: list[ast.expr | None] = [None] * len(params)
        start = offset if params[:1] in (["self"], ["cls"]) else 0
        for i, arg in enumerate(call.args):
            if isinstance(arg, ast.Starred):
                break
            if start + i < len(args):
                args[start + i] = arg
        for kw in call.keywords:
            if kw.arg in params:
                args[params.index(kw.arg)] = kw.value
        return args

    # ---------------------------------------------------------------- sinks

    def _scan_expr(self, expr: ast.expr) -> None:
        for node in ast.walk(expr):
            if isinstance(node, ast.Call):
                callee = self.a.ctx.qualify(node.func) or ""
                if callee in _CONFIRM_CALLS or callee.endswith(("Confirm.ask", ".confirm")):
                    self.confirmed = True
                self._check_sink(node)
                self._check_call_into_helper(node)

    def _emit(self, rule: str, call: ast.Call, sink_name: str, value: ast.expr, confidence: str = "high") -> None:
        taint = self.taint(value)
        if not taint or self._is_guarded(value):
            return
        if self.mode == "summary":
            for origin in taint:
                if origin.kind == "param":
                    self.summary.param_sinks.setdefault(origin.param, []).append((rule, call.lineno, sink_name, confidence))
            return
        real = tuple(sorted((o for o in taint if o.kind != "param"), key=lambda o: o.line))
        if not real:
            return
        self.a.findings.append(
            RawFinding(rule, call.lineno, call.col_offset, sink_name, real, confidence, self.info.qualname, self._via_of(value))
        )

    def _check_call_into_helper(self, call: ast.Call) -> None:
        """A tainted argument passed to a helper in this file whose parameter
        reaches a sink: report at the call site."""
        qual, offset = self._method_qual(call.func)
        if not qual:
            qualified = self.a.ctx.qualify(call.func) if isinstance(call.func, (ast.Name, ast.Attribute)) else None
            ext = self.a.external.get(qualified) if qualified else None
            if ext is not None and ext.summary.param_sinks:
                for i, arg in enumerate(self._args_for(call, ext.params, 0)):
                    if arg is None or i not in ext.summary.param_sinks:
                        continue
                    for rule, line, sink_name, confidence in ext.summary.param_sinks[i]:
                        rule, confidence = self._resolve_argv_rule(rule, confidence, arg)
                        if rule is None:
                            continue
                        fake = ast.Call(func=call.func, args=[], keywords=[])
                        fake.lineno, fake.col_offset = call.lineno, call.col_offset
                        self._emit(rule, fake, f"{sink_name} in {ext.path} line {line}", arg, confidence)
            return
        if qual == self.info.qualname:
            return
        summary = self.a.summary_for(qual)
        info = self.a.functions.get(qual)
        if not summary or not info or not summary.param_sinks:
            return
        for i, arg in enumerate(self._positional_args(call, info, offset)):
            if arg is None or i not in summary.param_sinks:
                continue
            for rule, line, sink_name, confidence in summary.param_sinks[i]:
                rule, confidence = self._resolve_argv_rule(rule, confidence, arg)
                if rule is None:
                    continue
                fake = ast.Call(func=call.func, args=[], keywords=[])
                fake.lineno, fake.col_offset = call.lineno, call.col_offset
                before = len(self.a.findings)
                self._emit(rule, fake, f"{sink_name} in {info.qualname} (line {line})", arg, confidence)
                if self.mode == "report" and len(self.a.findings) > before:
                    f = self.a.findings[-1]
                    f.line = line  # report at the sink itself
                    f.via = f.via + (call.lineno,)

    def _check_sink(self, call: ast.Call) -> None:
        callee = self.a.ctx.qualify(call.func) or ""
        simple = callee.split(".")[-1]
        args = call.args

        # --- shell ------------------------------------------------------
        if callee in _ALWAYS_SHELL and args:
            self._emit("llm-output-to-shell", call, _ALWAYS_SHELL[callee], args[0])
            return
        if callee in _SHELL_FUNCS:
            cmd = args[0] if args else _kw(call, "args")
            if cmd is None:
                return
            if _is_true(_kw(call, "shell")):
                self._emit("llm-output-to-shell", call, f"{callee}(shell=True)", cmd)
            elif (payload := self._shell_c_payload(cmd)) is not None and self.taint(payload):
                self._emit("llm-output-to-shell", call, f"{callee} (shell -c)", payload)
            else:
                self._argv_sink(call, callee, cmd)
            return
        if callee in _EXEC_PROGRAM and args:
            payload = self._shell_c_payload(args[0] if isinstance(args[0], ast.Starred) else ast.List(elts=list(args), ctx=ast.Load()))
            if payload is not None and self.taint(payload):
                self._emit("llm-output-to-shell", call, f"{callee} (shell -c)", payload)
                return
            first = args[0]
            argv = first if isinstance(first, ast.Starred) else ast.List(elts=list(args), ctx=ast.Load())
            self._argv_sink(call, callee, argv)
            return
        if isinstance(call.func, ast.Attribute) and call.func.attr == "exec_command" and args and "paramiko" in self.a.ctx.imported_roots:
            self._emit("llm-output-to-shell", call, "paramiko exec_command", args[0])
            return

        # --- code execution --------------------------------------------
        if isinstance(call.func, ast.Name) and call.func.id in _CODE_EXEC and call.func.id not in self.a.ctx.aliases and args:
            if call.func.id not in self.a.by_simple:
                # exec(code, {"__builtins__": {...}}): a restricted namespace
                # is an attempt at a sandbox (a weak one), so the "nothing in
                # between" claim doesn't hold; report it as a hint.
                confidence = "hint" if self._restricts_builtins(call) else "high"
                self._emit("llm-output-to-code-exec", call, _CODE_EXEC[call.func.id], args[0], confidence)
            return
        if callee in {"builtins.eval", "builtins.exec"} and args:
            self._emit("llm-output-to-code-exec", call, callee, args[0])
            return

        # --- SQL ---------------------------------------------------------
        if isinstance(call.func, ast.Attribute) and call.func.attr in _SQL_METHODS and args:
            recv = ast.unparse(call.func.value)
            # cursor.execute("... WHERE name = ?", [table]) then
            # "if not cursor.fetchone(): raise": a lookup that checks the value.
            if len(args) > 1 and self.taint(args[1]):
                self.pending_lookups.setdefault(recv, set()).update(self._tainted_names_in(args[1]))
            query = args[0]
            if isinstance(query, ast.Call) and (self.a.ctx.qualify(query.func) or "").split(".")[-1] == "text" and query.args:
                query = query.args[0]
            db_file = bool(self.a.ctx.imported_roots & _DB_PACKAGES)
            db_recv = bool(_SQL_RECEIVER_RE.match(recv)) or recv.endswith("cursor()") or ".connect(" in recv
            confidence = "high" if db_file and db_recv else "hint"
            self._emit("llm-output-to-sql", call, f"{recv}.{call.func.attr}", query, confidence)
            return
        if callee in _SQL_FUNCS and args:
            self._emit("llm-output-to-sql", call, callee, args[0])
            return
        if isinstance(call.func, ast.Attribute) and call.func.attr == "sql" and args:
            recv = ast.unparse(call.func.value)
            if re.match(r"(?i)^(self\.)?(spark|duckdb|con|conn|db)\w*$", recv):
                self._emit("llm-output-to-sql", call, f"{recv}.sql", args[0])
                return

        # --- HTML / templates --------------------------------------------
        if callee in _HTML_FUNCS and args:
            self._emit("llm-output-to-html", call, _HTML_FUNCS[callee], args[0])
            return
        if simple in {"from_string"} and isinstance(call.func, ast.Attribute) and "jinja2" in self.a.ctx.imported_roots and args:
            self._emit("llm-output-to-html", call, "jinja2 Environment.from_string", args[0])
            return
        if simple in {"markdown", "write"} and _is_true(_kw(call, "unsafe_allow_html")) and args:
            self._emit("llm-output-to-html", call, f"{ast.unparse(call.func)}(unsafe_allow_html=True)", args[0])
            return

        # --- file paths ----------------------------------------------------
        if isinstance(call.func, ast.Name) and call.func.id == "open" and "open" not in self.a.ctx.aliases and args:
            mode = _const_str(args[1]) if len(args) > 1 else _const_str(_kw(call, "mode"))
            if mode and any(ch in mode for ch in "wax+"):
                self._emit("llm-output-to-file-write", call, f"open(mode={mode!r})", args[0])
            return
        if callee in _FILE_WRITE_FUNCS and args:
            target = args[-1] if callee == "shutil.move" else args[0]
            self._emit("llm-output-to-file-write", call, _FILE_WRITE_FUNCS[callee], target)
            return
        if isinstance(call.func, ast.Attribute) and call.func.attr in _PATH_WRITE_METHODS:
            recv = call.func.value
            if isinstance(recv, ast.Call) and (self.a.ctx.qualify(recv.func) or "").split(".")[-1] in {"Path", "PurePath"} and recv.args:
                self._emit("llm-output-to-file-write", call, f"Path.{call.func.attr}", recv.args[0])
            elif isinstance(recv, (ast.Name, ast.Attribute)) and self.taint(recv) and self._is_path_name(recv):
                self._emit("llm-output-to-file-write", call, f"Path.{call.func.attr}", recv)
            return

        # --- hints: requests to a model-chosen URL -------------------------
        if callee in {"requests.get", "requests.post", "httpx.get", "httpx.post", "urllib.request.urlopen"} and args:
            self._emit("llm-output-to-url", call, callee, args[0], "hint")

    def _is_lookup(self, value: ast.expr | None) -> bool:
        """MAPPING.get(tainted) or MAPPING[tainted] on a mapping the model
        doesn't control."""
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get" and value.args:
            container, key = value.func.value, value.args[0]
        elif isinstance(value, ast.Subscript):
            container, key = value.value, value.slice
        else:
            return False
        if not isinstance(container, (ast.Name, ast.Attribute)) or self.taint(container):
            return False
        return bool(self.taint(key))

    def _argv_role(self, argv: ast.expr, _depth: int = 0) -> str:
        """Where the model's value sits in an argv: "program" (it picks what
        runs), "args" (arguments of a fixed program), "unknown" (built by a
        helper or passed in), or "" (no model value)."""
        if isinstance(argv, ast.Starred):
            argv = argv.value
        if not self.taint(argv):
            return ""
        if isinstance(argv, (ast.List, ast.Tuple)):
            if not argv.elts:
                return ""
            first = argv.elts[0]
            if isinstance(first, ast.Starred):
                return self._argv_role(first.value) or "args"
            return "program" if self.taint(first) else "args"
        if isinstance(argv, ast.BinOp) and isinstance(argv.op, ast.Add):
            left = self._argv_role(argv.left, _depth + 1)
            if left == "program":
                return "program"
            if isinstance(argv.left, (ast.List, ast.Tuple)) or (isinstance(argv.left, ast.Name) and argv.left.id in self.fixed_argv):
                return "args"
            return left or "unknown"
        if isinstance(argv, ast.Name):
            built = self.argv_exprs.get(argv.id)
            if isinstance(built, ast.BinOp) and _depth < 8:
                return self._argv_role(built, _depth + 1) or "args"
            if argv.id in self.list_literals:
                literal = self.list_literals[argv.id]
                if literal.elts and not isinstance(literal.elts[0], ast.Starred):
                    return "program" if self.taint(literal.elts[0]) else "args"
            if argv.id in self.fixed_argv:
                return "args"
            if argv.id in self.argv_from_call:
                return "unknown"
            taint = self.env.get(argv.id, _EMPTY)
            if taint and all(o.kind == "param" for o in taint):
                return "unknown"  # a parameter: the caller decides
            return "program"
        if isinstance(argv, ast.Call):
            return "program" if _splits_text(argv) else "unknown"
        if isinstance(argv, (ast.BoolOp, ast.IfExp)):
            parts = argv.values if isinstance(argv, ast.BoolOp) else [argv.body, argv.orelse]
            roles = {self._argv_role(p, _depth + 1) for p in parts} - {""}
            if "program" in roles:
                return "program"
            return "args" if roles == {"args"} else "unknown"
        return "program"

    def _resolve_argv_rule(self, rule: str, confidence: str, arg: ast.expr) -> tuple[str | None, str]:
        if rule != _ARGV_PARAM_RULE:
            return rule, confidence
        role = self._argv_role(arg)
        if role == "program":
            return "llm-output-to-shell", confidence
        if role in {"args", "unknown"}:
            if self.mode == "summary" and role == "unknown":
                return _ARGV_PARAM_RULE, confidence
            return "llm-output-to-command-args", "hint"
        return None, confidence

    def _argv_sink(self, call: ast.Call, callee: str, argv: ast.expr) -> None:
        role = self._argv_role(argv)
        if role == "program":
            self._emit("llm-output-to-shell", call, f"{callee} (program)", argv)
        elif role == "args":
            self._emit("llm-output-to-command-args", call, f"{callee} (arguments)", argv, "hint")
        elif role == "unknown":
            bare = argv.value if isinstance(argv, ast.Starred) else argv
            if self.mode == "summary" and isinstance(bare, ast.Name) and bare.id in self.info.params and bare.id not in self.argv_exprs:
                # Decided at the call site, where the argv's shape is known.
                self._emit(_ARGV_PARAM_RULE, call, f"{callee} (argv)", argv)
            else:
                self._emit("llm-output-to-command-args", call, f"{callee} (argv from a helper)", argv, "hint")

    def _shell_c_payload(self, argv: ast.expr | None) -> ast.expr | None:
        """["bash", "-c", cmd] / [shell_path, "/c", cmd]: the element after the
        shell's command flag is run as a shell command line."""
        if isinstance(argv, ast.Starred):
            argv = argv.value
        if isinstance(argv, ast.Name):
            argv = self.list_literals.get(argv.id)
        if not isinstance(argv, (ast.List, ast.Tuple)) or len(argv.elts) < 3:
            return None
        program = argv.elts[0]
        prog = _const_str(program)
        prog_name = (prog or _dotted(program) or "").replace("\\", "/").split("/")[-1].lower()
        is_shell = prog_name in _SHELL_PROGRAMS or prog_name.removesuffix(".exe") in _SHELL_PROGRAMS or (
            prog is None and "shell" in prog_name
        )
        if not is_shell:
            return None
        for i, elt in enumerate(argv.elts[1:-1], start=1):
            if (_const_str(elt) or "") in {"-c", "/c", "/C", "-Command", "-command", "-lc", "-ic"}:
                return argv.elts[i + 1]
        return None

    def _restricts_builtins(self, call: ast.Call) -> bool:
        globals_arg = call.args[1] if len(call.args) > 1 else _kw(call, "globals")
        if globals_arg is None:
            return False
        if isinstance(globals_arg, ast.Name):
            name = globals_arg.id
            for node in ast.walk(self.info.node):  # ns["__builtins__"] = {...}
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if (
                            isinstance(t, ast.Subscript)
                            and isinstance(t.value, ast.Name)
                            and t.value.id == name
                            and _const_str(t.slice) == "__builtins__"
                        ):
                            return (_dotted(node.value) or "") not in {"__builtins__", "builtins"}
            value = self.dict_literals.get(name)
            if value is None:
                return False
            globals_arg = value
        if isinstance(globals_arg, ast.Dict):
            for k, v in zip(globals_arg.keys, globals_arg.values):
                if _const_str(k) == "__builtins__":
                    full = (_dotted(v) or "") in {"__builtins__", "builtins", "builtins.__dict__", "__builtins__.__dict__"}
                    return not full
        return False

    def _is_path_name(self, recv: ast.expr) -> bool:
        d = (_dotted(recv) or "").split(".")[-1].lower()
        return any(k in d for k in ("path", "file", "dest", "target", "out"))


def dangerous_agent_config(analyzer: PythonFileAnalyzer) -> list[RawFinding]:
    """Agent setups that run model-written code or commands on the host by
    configuration: a fact about the code, no flow needed."""
    ctx = analyzer.ctx
    out: list[RawFinding] = []
    if not ctx.is_llm_file:
        return out
    nodes: list[ast.AST] = [*analyzer._calls, *analyzer._assigns]
    for node in nodes:
        if isinstance(node, ast.Call):
            qualified = ctx.qualify(node.func) or ""
            root = qualified.split(".")[0]
            simple = qualified.split(".")[-1]
            detail = None
            if root.startswith("langchain") and simple in {"ShellTool", "PythonREPLTool", "PythonAstREPLTool", "PythonREPL"}:
                detail = f"{simple} gives the agent a shell or Python interpreter on the host"
            elif root.startswith("langchain") and _is_true(_kw(node, "allow_dangerous_code")):
                detail = f"{simple}(allow_dangerous_code=True) runs model-written code on the host"
            elif root.startswith("autogen") and simple == "LocalCommandLineCodeExecutor":
                detail = "LocalCommandLineCodeExecutor runs model-written code on the host, outside a container"
            elif root.startswith("crewai") and _const_str(_kw(node, "code_execution_mode")) == "unsafe":
                detail = 'code_execution_mode="unsafe" runs model-written code on the host'
            elif root.startswith("crewai") and simple == "CodeInterpreterTool" and _is_true(_kw(node, "unsafe_mode")):
                detail = "CodeInterpreterTool(unsafe_mode=True) runs model-written code on the host"
            elif root == "smolagents" and _const_str(_kw(node, "executor_type")) == "local" and _kw(node, "additional_authorized_imports") is not None:
                imports = _kw(node, "additional_authorized_imports")
                if isinstance(imports, (ast.List, ast.Tuple)) and any(_const_str(e) == "*" for e in imports.elts):
                    detail = 'additional_authorized_imports=["*"] lets model-written code import anything'
            if detail is None and isinstance(node, ast.Call):
                cfg = _kw(node, "code_execution_config")
                if isinstance(cfg, ast.Dict) and root.startswith("autogen"):
                    for k, v in zip(cfg.keys, cfg.values):
                        if _const_str(k) == "use_docker" and isinstance(v, ast.Constant) and v.value is False:
                            detail = 'code_execution_config use_docker=False runs model-written code on the host'
            if detail:
                out.append(RawFinding("agent-unsandboxed-code-execution", node.lineno, node.col_offset, detail, (), "high", "<module>"))
        elif isinstance(node, ast.Assign):
            # interpreter.auto_run = True (Open Interpreter: no confirmation)
            for t in node.targets:
                d = _dotted(t) or ""
                if d.endswith(".auto_run") and _is_true(node.value) and "interpreter" in ctx.imported_roots:
                    out.append(
                        RawFinding(
                            "agent-unsandboxed-code-execution",
                            node.lineno,
                            node.col_offset,
                            "auto_run = True runs model-written code without asking",
                            (),
                            "high",
                            "<module>",
                        )
                    )
    return out


def analyze_python_source(
    source: str, path: str, module_name: str = "", external: dict[str, ExternalSummary] | None = None
) -> list[RawFinding]:
    """Analyse one file on its own (external summaries optional)."""
    try:
        analyzer = PythonFileAnalyzer(source, path, module_name, external)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    try:
        return analyzer.analyze() + dangerous_agent_config(analyzer)
    except RecursionError:
        return []


def module_name_for(rel_path: str) -> str:
    parts = rel_path[:-3].replace("\\", "/").split("/") if rel_path.endswith(".py") else rel_path.split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(p for p in parts if p)


class _ExternalIndex:
    """Cross-file summaries, computed lazily: pkg.mod.func (or an
    unambiguous dotted suffix of it) -> that function's summary."""

    def __init__(self, analyzers: list[PythonFileAnalyzer]):
        self._where: dict[str, tuple[PythonFileAnalyzer, str]] = {}
        exported: dict[str, tuple[PythonFileAnalyzer, str]] = {}
        for an in analyzers:
            for dotted, qual in an.exported_functions().items():
                exported[dotted] = (an, qual)
        self._where = _with_suffix_keys(exported)
        self._cache: dict[str, ExternalSummary | None] = {}
        modules = {an.module_name: an for an in analyzers if an.module_name}
        # module suffixes too (src.pkg.models -> pkg.models), when unique
        counts: dict[str, int] = {}
        for name in list(modules):
            parts = name.split(".")
            for i in range(1, len(parts)):
                counts[".".join(parts[i:])] = counts.get(".".join(parts[i:]), 0) + 1
        for name, an in list(modules.items()):
            parts = name.split(".")
            for i in range(1, len(parts)):
                key = ".".join(parts[i:])
                if counts[key] == 1 and key not in modules:
                    modules[key] = an
        self._modules = modules

    def class_node(self, key: str):
        module, _, name = key.rpartition(".")
        an = self._modules.get(module)
        if an is None:
            return None, None
        node = an.class_node(name)
        return (node, an) if node is not None else (None, None)

    def maybe_source(self, key: str) -> bool:
        hit = self._where.get(key)
        return bool(hit) and hit[0].maybe_source(hit[1])

    def get(self, key: str | None) -> ExternalSummary | None:
        if not key:
            return None
        if key in self._cache:
            return self._cache[key]
        hit = self._where.get(key)
        if hit is None:
            self._cache[key] = None
            return None
        self._cache[key] = None  # recursion across files reads as empty
        an, qual = hit
        summary = an.summary_for(qual)
        info = an.functions[qual]
        result = None
        if summary is not None and (summary.returns_model or summary.passthrough or summary.param_sinks):
            result = ExternalSummary(an.path, getattr(info.node, "lineno", 0), list(info.params), summary)
        self._cache[key] = result
        return result


def analyze_python_repo(files: list[tuple[str, str]]) -> dict[str, list[RawFinding]]:
    """Analyse (rel_path, source) pairs with summaries shared across files.

    Imports of another file's module-level functions (absolute, by any
    unambiguous dotted suffix of its path, or relative) use that function's
    summary. Methods are not shared across files: resolving obj.method()
    needs the object's type, which a file doesn't show, and a guess would
    cost precision.
    """
    analyzers: list[PythonFileAnalyzer] = []
    for rel, source in files:
        try:
            analyzers.append(PythonFileAnalyzer(source, rel, module_name_for(rel)))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
    index = _ExternalIndex(analyzers)
    results: dict[str, list[RawFinding]] = {}
    for an in analyzers:
        an.external = index
        try:
            if not an.is_relevant():
                continue
            found = an.report() + dangerous_agent_config(an)
        except RecursionError:
            continue
        if found:
            results[an.path] = found
    return results


def _with_suffix_keys(exported: dict) -> dict:
    """Register pkg.mod.func also as mod.func etc. when that suffix names one
    function only (src/ layouts import as pkg.mod, not src.pkg.mod)."""
    out = dict(exported)
    counts: dict[str, int] = {}
    candidates: dict = {}
    for full, ext in exported.items():
        parts = full.split(".")
        for i in range(1, len(parts) - 1):
            key = ".".join(parts[i:])
            counts[key] = counts.get(key, 0) + 1
            candidates[key] = ext
    for key, n in counts.items():
        if n == 1 and key not in out:
            out[key] = candidates[key]
    return out
