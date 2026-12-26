"""Path-sensitive guard facts: does a validation check provably protect a sink?

For one sink call inside one function the engine answers, per tainted value reaching it:

* which checks validate that exact value (or an alias that shares its value),
* whether each check dominates the sink (holds on every path that reaches it),
* how branches and overwrites change that guarantee,
* and an overall ``status``:

  ``proven``    every tainted value at the sink carries a strong check of a kind that protects
                the sink class, established on all paths;
  ``unguarded`` a path reaches the sink with a tainted value no check protects (no check,
                a check on another branch, a check overwritten before the sink, ...);
  ``unknown``   the graph cannot decide (weak checks, escaping values, constructs the engine
                does not model, a sink it cannot reach).

Only ``proven`` flows may be promoted to "guarded"; ``unguarded`` and ``unknown`` stay candidates.

The engine is a structured abstract interpretation over the tree-sitter AST. State maps each
access path to a *value id*; a copy (``y = x``) shares the id, any other write mints a new id,
and a check adds a (kind, assurance) fact to the id it validates. Branches are joined by
intersecting facts (a path that was rewritten differently on two branches gets a fresh id),
early exits make a branch unreachable, loops and ``try`` blocks are handled conservatively.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tree_sitter import Node

from aletheore.static_analysis.graph_guard_models import (
    EXIT_CALLS,
    PREDICATES,
    PROTECTS,
    regex_guarantee,
)

SCHEMA = "aletheore.graph-guard-facts/1"

_IF = {"if_statement", "if_expression", "if", "unless", "if_modifier", "unless_modifier", "guard_statement", "elsif", "elif_clause", "else_if_clause"}
_LOOP = {
    "while_statement", "while", "until", "for_statement", "for_in_statement", "enhanced_for_statement",
    "foreach_statement", "for_expression", "while_expression", "loop_expression", "for_range_loop", "for",
    "repeat_while_statement", "while_modifier", "until_modifier", "do_statement_loop",
}
_SWITCH = {
    "switch_statement", "switch_expression", "match_statement", "match_expression", "when_expression", "case",
    "expression_switch_statement", "type_switch_statement", "select_statement",
}
_TRY = {"try_statement", "begin", "rescue_modifier"}
_EXIT_TYPES = {
    "return_statement", "return_expression", "return", "throw_statement", "throw_expression", "raise_statement",
    "throw", "raise",
}
_BREAK = {"break_statement", "break_expression", "break"}
_CONTINUE = {"continue_statement", "continue_expression", "continue"}
_BLOCK = {
    "block", "statement_block", "compound_statement", "statements", "statement_list", "then", "else", "do",
    "body_statement", "function_body", "control_structure_body", "else_clause", "declaration_list", "switch_block",
    "switch_body", "match_block", "switch_section", "block_statement",
}
_WRAPPER = {"expression_statement", "parenthesized_expression", "parenthesized_statements", "unary_op_parenthesized", "condition_clause"}
_LAMBDA = {
    "lambda", "lambda_expression", "lambda_literal", "arrow_function", "anonymous_function", "function_expression",
    "closure_expression", "block_argument", "anonymous_function_creation_expression", "arrow_function_expression",
    "function_literal", "func_literal",
}
_NESTED_FUNCTION = {
    "function_definition", "function_declaration", "method_declaration", "function_item", "class_declaration",
    "method", "singleton_method", "local_function_statement", "class_definition",
}
_OPERATOR_AND = {"&&", "and"}
_OPERATOR_OR = {"||", "or"}
_NOT_TYPES = {
    "not_operator", "unary_expression", "prefix_unary_expression", "unary_op_expression", "unary", "prefix_expression",
    "not", "logical_not",
}
_BOOL_BINARY = {
    "binary_expression", "boolean_operator", "binary", "conjunction_expression", "disjunction_expression",
    "logical_expression", "infix_expression", "logical_and_expression", "logical_or_expression", "binary_operator",
}
_THROWING_CONVERSIONS = {
    "python": {"int", "float", "Decimal", "decimal"},
    "java": {"parseInt", "parseLong", "parseShort", "parseByte", "parseDouble", "parseFloat"},
    "csharp": {"Parse", "ToInt32", "ToInt64", "ToDecimal", "ToDouble", "ToSingle"},
    "ruby": {"Integer", "Float"},
}
# calls that hand back the same string value they were given
_IDENTITY_METHODS = {"as_str", "as_ref", "clone", "to_string", "to_owned", "borrow", "as_deref", "toString", "to_s", "string", "String"}
_IDENTITY_FUNCTIONS = {"python": {"str"}, "php": {"strval"}, "ruby": {"String"}, "kotlin": {"String"}, "swift": {"String"}}
_STATEMENT_ROOTS = {
    "expression_statement", "return_statement", "assignment", "local_variable_declaration", "variable_declaration",
    "let_declaration", "short_var_declaration", "assignment_statement", "property_declaration", "variable_declarator",
}
_REF_PREFIXES = ("&", "*", "ref ", "out ", "in ", "inout ")
_RESULT_TESTS = {"is_ok": "ok", "is_some": "ok", "isSuccess": "ok", "is_err": "fail", "is_none": "fail", "isFailure": "fail"}
_ASSERT_CALLS = {"assert", "assertTrue", "require", "check", "checkArgument", "checkState", "precondition", "Assert", "assert_", "debug_assert"}
def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- state

@dataclass
class _State:
    bind: dict[str, int] = field(default_factory=dict)
    kinds: dict[int, frozenset] = field(default_factory=dict)
    conv: dict[str, tuple] = field(default_factory=dict)  # result var -> (ok facts, failure facts, style)
    # Unresolved repository calls are attached to value ids, so aliases share
    # the uncertainty while overwrites and control-flow branches do not leak it.
    opaque: dict[int, tuple[tuple[int, str, str], ...]] = field(default_factory=dict)

    def copy(self) -> "_State":
        return _State(dict(self.bind), dict(self.kinds), dict(self.conv), dict(self.opaque))


@dataclass
class CheckOccurrence:
    """One recognised validation predicate evaluated at ``node``."""

    path: str
    kind: str
    assurance: str
    node: Node
    value_id: int = -1
    aliases: tuple[str, ...] = ()
    branch: str = ""  # "pass-on-true", "pass-on-false"


@dataclass
class GuardCheck:
    """A check linked to the value it validates, and what it does for the sink."""

    line: int
    expression: str
    kind: str
    assurance: str
    validates: str          # the checked path
    aliases: list[str]      # other paths sharing that value when the check ran
    branch: str             # which outcome passes the check
    dominates: str          # "yes" | "no" | "unknown"
    reason: str
    file: str = ""          # where the check lives when it is not in the sink's own function
    function: str = ""

    def to_dict(self) -> dict:
        out = {
            "line": self.line, "expression": self.expression, "kind": self.kind, "assurance": self.assurance,
            "validates": self.validates, "aliases": self.aliases, "passes_when": self.branch,
            "dominates_sink": self.dominates, "reason": self.reason,
        }
        if self.file:
            out["file"] = self.file
            out["function"] = self.function
        return out


@dataclass
class GuardFact:
    """Result for one sink: the graph fact the scanner consumes."""

    status: str                      # "proven" | "unguarded" | "unknown"
    sink_line: int
    sink_class: str
    values: list[dict]               # per tainted value at the sink
    checks: list[GuardCheck]
    reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "status": self.status, "sink_line": self.sink_line, "sink_class": self.sink_class,
            "values": self.values, "checks": [check.to_dict() for check in self.checks], "reasons": self.reasons,
        }

    @property
    def proven(self) -> bool:
        return self.status == "proven"


@dataclass
class EntryParam:
    """What a caller already proved about the value bound to one parameter."""

    kinds: frozenset = frozenset()
    checks: list = field(default_factory=list)


@dataclass
class GuardSummary:
    """What a resolved helper guarantees about its parameters (and fields of them) when it returns.

    ``on_return`` holds on every normal return (throwing/exiting paths do not return); ``when_true`` and
    ``when_false`` hold when the returned boolean (or ok/err result) is truthy / falsy; ``returns`` are the
    checks the returned value itself has passed.
    """

    function: str
    file: str
    line: int
    on_return: dict = field(default_factory=dict)
    when_true: dict = field(default_factory=dict)
    when_false: dict = field(default_factory=dict)
    returns: frozenset = frozenset()
    style: str = "bool"          # "bool" | "error" (ok/err result)
    never_returns: bool = False

    def to_dict(self) -> dict:
        def render(table: dict) -> dict:
            return {path: sorted(f"{kind}:{assurance}" for kind, assurance in kinds) for path, kinds in sorted(table.items()) if kinds}
        return {
            "function": self.function, "file": self.file, "line": self.line, "style": self.style,
            "validates_on_return": render(self.on_return), "validates_when_true": render(self.when_true),
            "validates_when_false": render(self.when_false),
            "returned_value_checks": sorted(f"{kind}:{assurance}" for kind, assurance in self.returns),
            "never_returns": self.never_returns,
        }


class _Unreachable(Exception):
    pass


# --------------------------------------------------------------------------- engine

class GuardAnalysis:
    """Walks one function and answers guard questions about one sink."""

    def __init__(
        self,
        language: str,
        adapter,
        function,
        sink: Node,
        tainted: set[str],
        sink_class: str,
        call_effect: Callable[[Node], "CallGuardEffect | None"] | None = None,
        entry: "dict[str, EntryParam] | None" = None,
        summaries: "Callable[[Node], tuple[GuardSummary, dict[str, Node]] | None] | None" = None,
    ) -> None:
        self.summaries = summaries
        self.collect = False
        self.returns: list[tuple[_State, Node | None, str]] = []
        self.entry = entry or {}
        self.param_ids: dict[str, int] = {}
        self.language = language
        self.adapter = adapter
        self.function = function
        self.source: bytes = function.source
        self.sink = sink
        self.tainted = set(tainted)
        self.sink_class = sink_class
        self.call_effect = call_effect
        self._next = 0
        self.parents: dict[int, set[int]] = {}
        self.birth: dict[int, tuple[str, int]] = {}  # id -> (path, line) of the write that made it
        self.occurrences: list[CheckOccurrence] = []
        self.sink_state: _State | None = None
        self.flags: list[str] = []
        self.escaped: dict[str, int] = {}
        self._loops: list[dict] = []
        self._immutable_container_cache: dict[str, bool] = {}
        self._predicates = PREDICATES.get(language, [])
        self._exit_calls = EXIT_CALLS.get(language, frozenset())
        # This is a whole-file scan. Compute it once per function analysis,
        # rather than once per isNaN occurrence in a potentially large file.
        self._js_isnan_shadowed = (
            language == "javascript" and self._js_global_binding_is_shadowed("isNaN")
        )
        self._js_process_shadowed = (
            language == "javascript" and self._js_global_binding_is_shadowed("process")
        )
        self._go_panic_shadowed = language == "go" and self._go_builtin_binding_is_shadowed("panic")
        self._rust_exit_macro_shadowed = language == "rust" and self._rust_exit_macro_binding_is_shadowed()
        self._java_system_shadowed = language == "java" and self._declared_binding_is_shadowed("System")
        self._csharp_environment_shadowed = language == "csharp" and self._declared_binding_is_shadowed("Environment")
        self._python_shadowed_names = self._python_declared_bindings() if language == "python" else set()
        self._python_imported_exit_aliases = self._python_exit_import_aliases() if language == "python" else {}
        self._ruby_shadowed_exit_names = self._ruby_declared_exit_methods() if language == "ruby" else set()

    # -- ids -------------------------------------------------------------------

    def _fresh(self, path: str = "", node: Node | None = None, parents: tuple[int, ...] = ()) -> int:
        self._next += 1
        ident = self._next
        self.parents[ident] = set(parents)
        if path and node is not None:
            self.birth[ident] = (path, node.start_point[0] + 1)
        return ident

    def _id(self, state: _State, path: str) -> int:
        ident = state.bind.get(path)
        if ident is None:
            ident = self._fresh()
            state.bind[path] = ident
            state.kinds[ident] = frozenset()
        return ident

    def _rewrite(self, state: _State, path: str, node: Node) -> int:
        """Any write to ``path`` mints a new value; sub-paths (``path.field``) are forgotten."""
        for other in [name for name in state.bind if name == path or name.startswith(path + ".")]:
            if other != path:
                del state.bind[other]
        ident = self._fresh(path, node)
        state.bind[path] = ident
        state.kinds[ident] = frozenset()
        state.conv.pop(path, None)
        return ident

    def _ancestors(self, ident: int) -> set[int]:
        seen: set[int] = set()
        stack = [ident]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            stack.extend(self.parents.get(current, ()))
        return seen

    def _join(self, left: _State | None, right: _State | None) -> _State | None:
        if left is None:
            return right
        if right is None:
            return left
        out = _State()
        memo: dict[tuple[int | None, int | None], int] = {}
        for path in set(left.bind) | set(right.bind):
            a, b = left.bind.get(path), right.bind.get(path)
            if a is not None and a == b:
                ident = a
                out.kinds[ident] = left.kinds.get(a, frozenset()) & right.kinds.get(b, frozenset())
            else:
                key = (a, b)
                ident = memo.get(key)
                if ident is None:
                    ident = self._fresh(parents=tuple(item for item in (a, b) if item is not None))
                    memo[key] = ident
                    ka = left.kinds.get(a, frozenset()) if a is not None else frozenset()
                    kb = right.kinds.get(b, frozenset()) if b is not None else frozenset()
                    out.kinds[ident] = ka & kb if a is not None and b is not None else frozenset()
            out.bind[path] = ident
        out.conv = {name: value for name, value in left.conv.items() if right.conv.get(name) == value}
        for ident in set(left.opaque) | set(right.opaque):
            out.opaque[ident] = tuple(sorted(set(left.opaque.get(ident, ())) | set(right.opaque.get(ident, ()))))
        return out

    # -- syntax helpers --------------------------------------------------------

    def _path(self, node: Node | None) -> str | None:
        if node is None:
            return None
        path_of = self.adapter.path_of
        if path_of is not None:
            found = path_of(node, self.source)
            if found:
                return found
        base_of = self.adapter.base_of
        if base_of is not None and node.type in self.adapter.identifier_types:
            return base_of(node, self.source)
        if node.type in self.adapter.identifier_types:
            return _text(self.source, node)
        if "call" in node.type or node.type in {"method_invocation", "invocation_expression", "function_call_expression"}:
            name, receiver = self.adapter.call_parts(node, self.source)
            positional, keywords = self.adapter.arguments(node, self.source)
            if receiver is not None and name in _IDENTITY_METHODS and not positional and not keywords:
                return self._path(receiver)
            if receiver is None and name in _IDENTITY_FUNCTIONS.get(self.language, ()) and len(positional) == 1 and not keywords:
                return self._path(positional[0])
            return None
        # transparent wrappers: (x), &x, x!, *x, ref x -- but never through a negation
        if node.type in {"parenthesized_expression", "parenthesized_statements", "reference_expression",
                         "pointer_expression", "unary_expression", "prefix_expression", "non_null_expression",
                         "postfix_expression", "as_expression", "cast_expression", "argument", "value_argument",
                         "expression_list", "equals_value_clause", "address_of_expression"} \
                and len(node.named_children) == 1 and not self._is_not(node):
            if node.type in {"unary_expression", "prefix_expression"} and not _text(self.source, node).lstrip().startswith(_REF_PREFIXES):
                return None  # `-x`, `~x`, `+x` compute a new value; only reference/dereference operators keep the identity
            return self._path(node.named_children[0])
        return None

    def _unwrap(self, node: Node | None) -> Node | None:
        while node is not None and node.type in _WRAPPER and len(node.named_children) == 1:
            node = node.named_children[0]
        return node

    def _statements(self, node: Node | None) -> list[Node]:
        if node is None:
            return []
        node = self._unwrap(node) if node.type in _WRAPPER else node
        if node is None:
            return []
        if node.type in _BLOCK:
            out: list[Node] = []
            for child in node.named_children:
                if child.type == "comment":
                    continue
                if child.type in _BLOCK and child.type not in {"switch_section"}:
                    out.extend(self._statements(child))
                else:
                    out.append(child)
            return out
        return [node]

    def _operator(self, node: Node) -> str:
        op = node.child_by_field_name("operator") or node.child_by_field_name("op")
        if op is not None:
            return _text(self.source, op)
        named = node.named_children
        if len(named) >= 2:
            for child in node.children:
                if not child.is_named and child.start_byte >= named[0].end_byte and child.end_byte <= named[-1].start_byte:
                    return _text(self.source, child)
        return ""

    def _operands(self, node: Node) -> tuple[Node | None, Node | None]:
        left = node.child_by_field_name("left") or node.child_by_field_name("lhs")
        right = node.child_by_field_name("right") or node.child_by_field_name("rhs")
        if left is None or right is None:
            named = node.named_children
            if len(named) >= 2:
                left, right = named[0], named[-1]
        return left, right

    def _is_exit_call(self, node: Node) -> bool:
        call = self._unwrap(node)
        if call is None:
            return False
        if call.type in {"call", "call_expression", "method_invocation", "invocation_expression", "function_call_expression",
                         "macro_invocation"} or "call" in call.type:
            if call.type == "macro_invocation":
                head = call.child_by_field_name("macro") or (call.named_children[0] if call.named_children else None)
                macro_name = _text(self.source, head).strip().rstrip("!")
                # Rust macros are path-qualified names. A project macro named
                # panic (or custom::panic!) is not the standard terminating macro.
                if self.language == "rust":
                    if macro_name not in {"panic", "unreachable"} or self._rust_exit_macro_shadowed:
                        return False
                name, receiver = macro_name, None
            else:
                name, receiver = self.adapter.call_parts(call, self.source)
            qualified = (_text(self.source, receiver) + "." + name) if receiver is not None else name
            if self.language == "javascript" and qualified == "process.exit" and self._js_process_shadowed:
                return False
            if self.language == "go" and name == "panic" and self._go_panic_shadowed:
                return False
            if self.language == "java" and qualified == "System.exit" and self._java_system_shadowed:
                return False
            if self.language == "csharp" and qualified == "Environment.Exit" and self._csharp_environment_shadowed:
                return False
            if self.language == "python":
                if qualified == name and name in {"exit", "quit"} and name in self._python_shadowed_names:
                    return False
                if qualified in {"sys.exit", "os._exit", "os.abort"} and qualified.split(".", 1)[0] in self._python_shadowed_names:
                    return False
                if qualified == name and name in self._python_imported_exit_aliases:
                    return name not in self._python_shadowed_names and self._python_imported_exit_aliases[name] in self._exit_calls
            if self.language == "ruby" and name in self._ruby_shadowed_exit_names:
                receiver_text = _text(self.source, receiver).strip() if receiver is not None else ""
                if receiver is None or receiver_text == "self":
                    return False
            return name in self._exit_calls or qualified in self._exit_calls
        if call.type in {"exit_statement", "die_statement"}:
            return True
        return False

    # -- statements ------------------------------------------------------------

    def run(self) -> None:
        function = self.function
        state = _State()
        for parameter in function.parameters:
            ident = self._fresh()
            state.bind[parameter] = ident
            given = self.entry.get(parameter)
            state.kinds[ident] = given.kinds if given is not None else frozenset()
            self.param_ids[parameter] = ident
        body = function.node.child_by_field_name("body") or next(
            (child for child in function.node.children if child.type in _BLOCK), None
        )
        if body is None:
            self.flags.append("function has no analysable body")
            if self.collect:
                self.returns.append((state.copy(), None, "fallthrough"))
            return
        statements = self._statements(body)
        tail = None
        if self.collect and statements and self._is_tail_expression(statements[-1], body):
            tail = statements[-1]
            statements = statements[:-1]
        final = self._block(statements, state)
        if self.collect and final is not None:
            if tail is not None:
                self._apply_expression_effects(tail, final)
                self.returns.append((final.copy(), tail, "return"))
            else:
                self.returns.append((final.copy(), None, "fallthrough"))

    def _is_tail_expression(self, node: Node, body: Node) -> bool:
        """The value a function yields without an explicit ``return`` (Rust/Ruby tails, expression bodies)."""
        if node.type in _EXIT_TYPES or node.type in _IF or node.type in _LOOP or node.type in _SWITCH or node.type in _TRY \
                or node.type in _BLOCK or node.type in _NESTED_FUNCTION or node.type == "comment":
            return False
        if self.language == "rust":
            return node.type != "expression_statement" and not node.type.endswith("_declaration") and node.type != "let_declaration"
        if body.type not in _BLOCK and body.type not in {"block", "statements"}:
            return True  # expression-bodied function
        if self.language == "ruby":
            return node.type not in {"assignment", "operator_assignment"}
        if self.language == "swift":
            return len(self._statements(body)) == 1 and node.type not in {"property_declaration", "assignment"}
        return False

    def _block(self, statements: list[Node], state: _State | None) -> _State | None:
        for statement in statements:
            if state is None:
                return None
            state = self._stmt(statement, state)
        return state

    def _contains_sink(self, node: Node) -> bool:
        return node.start_byte <= self.sink.start_byte and self.sink.end_byte <= node.end_byte

    def _stmt(self, node: Node, state: _State) -> _State | None:
        node = self._unwrap(node) or node
        kind = node.type
        if kind == "comment":
            return state
        if kind in _LAMBDA or kind in {"class_declaration", "class_definition"}:
            if self._contains_sink(node):
                self.flags.append("sink is inside a nested closure or class body")
            self._escape_names_in(node, state)
            return state
        if kind in _NESTED_FUNCTION and node is not self.function.node:
            if self._contains_sink(node):
                self.flags.append("sink is inside a nested function")
            self._escape_names_in(node, state)
            return state
        if kind in _BREAK or (kind == "control_transfer_statement" and _text(self.source, node).startswith("break")):
            if self._loops:
                self._loops[-1]["breaks"].append(state.copy())
            return None
        # Tree-sitter also uses ``next`` for Ruby's loop-control keyword. Keep
        # that language-specific: JavaScript ``next()`` and ``value.next()``
        # are ordinary calls and must never make the rest of a function
        # unreachable.
        if kind in _CONTINUE or (kind == "next" and self.language == "ruby") or (
            kind == "control_transfer_statement" and _text(self.source, node).startswith("continue")
        ):
            return None
        if kind in _EXIT_TYPES or kind == "control_transfer_statement":
            self._capture_sink(node, state)
            self._apply_expression_effects(node, state)
            if self.collect and self._is_return(node):
                self.returns.append((state.copy(), self._return_expression(node), "return"))
            return None
        if kind == "assert_statement" and node.named_children:
            facts_true, _facts_false = self._facts(node.named_children[0], state)
            self._apply_expression_effects(node, state)
            return self._assume(state, facts_true, "pass-on-true")
        if kind in _IF and not self._is_expression_if(node):
            return self._if(node, state)
        if kind in _LOOP or (kind == "do_statement" and self.language in {"java", "csharp", "c_cpp", "javascript", "php"}):
            return self._loop(node, state)
        if kind in _SWITCH:
            return self._switch(node, state)
        if kind in _TRY or (kind == "do_statement" and self.language == "swift") or (
            kind == "try_expression" and self.language == "kotlin"
        ):
            return self._try(node, state)
        if kind in _BLOCK:
            return self._block(self._statements(node), state)
        # simple statement
        self._capture_sink(node, state)
        assertion = self._assertion_condition(node)
        if assertion is not None:
            condition, alternate = assertion
            saved = self.source
            if alternate is not None:
                self.source = alternate
            try:
                facts_true, _facts_false = self._facts(condition, state)
            finally:
                self.source = saved
            for fact in facts_true:
                fact.node = node
            self._apply_expression_effects(node, state)
            return self._assume(state, facts_true, "pass-on-true")
        if self._is_exit_call(node):
            self._apply_expression_effects(node, state)
            return None
        self._apply_expression_effects(node, state)
        return state

    def _is_return(self, node: Node) -> bool:
        if node.type == "control_transfer_statement":
            return _text(self.source, node).lstrip().startswith("return")
        return node.type in {"return_statement", "return_expression", "return"}

    def _return_expression(self, node: Node) -> Node | None:
        values = [child for child in node.named_children if not child.type.endswith("keyword")]
        if not values:
            return None
        value = values[-1] if node.type == "control_transfer_statement" else values[0]
        if value.type in {"expression_list", "argument_list", "arguments"} and len(value.named_children) == 1:
            value = value.named_children[0]
        return value

    def _assertion_condition(self, node: Node) -> "tuple[Node, bytes | None] | None":
        call = self._unwrap(node)
        if call is not None and call.type == "macro_invocation" and self.language == "rust":
            return self._rust_assertion(call)
        if call is None or not ("call" in call.type or call.type in {"method_invocation", "invocation_expression"}):
            return None
        name, _receiver = self.adapter.call_parts(call, self.source)
        if name not in _ASSERT_CALLS:
            return None
        positional, _keywords = self.adapter.arguments(call, self.source)
        return (positional[0], None) if positional else None

    def _rust_assertion(self, call: Node) -> "tuple[Node, bytes | None] | None":
        """``assert!(cond, ..)``: macro arguments are a token tree, so re-parse the first argument as an expression."""
        head = call.child_by_field_name("macro") or (call.named_children[0] if call.named_children else None)
        macro = _text(self.source, head).strip().rstrip("!")
        if macro not in {"assert", "debug_assert", "assert_eq", "debug_assert_eq"}:
            return None
        tree_node = next((child for child in call.named_children if child.type == "token_tree"), None)
        if tree_node is None:
            return None
        inner = _text(self.source, tree_node).strip()[1:-1]
        depth, cuts, quote = 0, [], False
        for index, char in enumerate(inner):
            if char == '"':
                quote = not quote
            elif not quote and char in "([{":
                depth += 1
            elif not quote and char in ")]}":
                depth -= 1
            elif not quote and char == "," and depth == 0:
                cuts.append(index)
        cut = cuts[0] if cuts else len(inner)
        from tree_sitter import Parser
        from aletheore.scanner.graph import RUST_LANGUAGE
        if macro.endswith("_eq"):
            if not cuts:
                return None
            second_end = cuts[1] if len(cuts) > 1 else len(inner)
            expression = inner[:cut] + " == " + inner[cut + 1:second_end]
        else:
            expression = inner[:cut]
        wrapped = ("fn __guard() { let _ = " + expression + "; }").encode()
        tree = Parser(RUST_LANGUAGE).parse(wrapped)
        self._keep = getattr(self, "_keep", [])
        self._keep.append(tree)
        declaration = next((item for item in _walk(tree.root_node) if item.type == "let_declaration"), None)
        value = declaration.child_by_field_name("value") if declaration is not None else None
        return (value, wrapped) if value is not None else None

    def _is_expression_if(self, node: Node) -> bool:
        """``x = a if c else b`` style expressions are not statements."""
        parent = node.parent
        return parent is not None and parent.type in {"assignment", "assignment_expression", "variable_declarator"} \
            and node.type != "if"

    def _capture_sink(self, node: Node, state: _State) -> None:
        if self.sink_state is None and self._contains_sink(node):
            self.sink_state = state.copy()

    # -- conditions ------------------------------------------------------------

    def _if(self, node: Node, state: _State) -> _State | None:
        kind = node.type
        # Go's grammar calls the statement before the semicolon in an if
        # header ``init_statement`` (for example ``if err := check(x); ...``).
        # Other grammars use ``initializer``. Both must update the same flow
        # state so error-returning validator summaries can reach the condition.
        init = node.child_by_field_name("initializer") or node.child_by_field_name("init_statement")
        if init is not None:
            state = self._stmt(init, state)
            if state is None:
                return None
        cond = node.child_by_field_name("condition")
        if cond is None:
            named = [child for child in node.named_children if child.type not in _BLOCK]
            cond = named[0] if named else None
        if cond is None:
            self.flags.append("conditional with no recognisable condition")
            return state
        negate = kind in {"unless", "unless_modifier"}
        branches = self._branches(node, cond)
        if kind in {"if_modifier", "unless_modifier"}:
            body = node.child_by_field_name("body") or node.named_children[0]
            cond = node.child_by_field_name("condition") or node.named_children[-1]
            branches = ([body], [])
        elif kind == "guard_statement":
            # guard cond else { exit }: the else block runs when the condition fails
            then_nodes: list[Node] = []
            else_nodes = [child for child in node.named_children if child is not cond and child.type in _BLOCK]
            branches = (then_nodes, else_nodes)
        then_nodes, else_nodes = branches
        if self._contains_sink(cond):
            self.flags.append("sink is inside a branch condition")
            self.sink_state = self.sink_state or state.copy()
        true_facts, false_facts = self._facts(cond, state)
        if negate:
            true_facts, false_facts = false_facts, true_facts
        self._effects_of_condition(cond, state)
        then_state = self._assume(state, true_facts, "pass-on-true")
        else_state = self._assume(state, false_facts, "pass-on-false")
        then_out = self._block(then_nodes, then_state)
        else_out = self._block(else_nodes, else_state) if else_nodes else else_state
        return self._join(then_out, else_out)

    def _branches(self, node: Node, cond: Node) -> tuple[list[Node], list[Node]]:
        then = node.child_by_field_name("consequence") or node.child_by_field_name("body")
        # Go's grammar labels the alternate block ``else``; several other
        # grammars call the same branch ``alternative``. Preserve both so
        # checks in an else branch receive the false-condition facts.
        alternatives = [child for index, child in enumerate(node.children)
                        if node.field_name_for_child(index) in {"alternative", "else"}]
        if then is None:
            rest = [
                child for child in node.named_children
                if child.start_byte >= cond.end_byte and not (child.type == "else" and not child.named_children)
            ]
            then = rest[0] if rest else None
            if not alternatives and len(rest) > 1:
                alternatives = [rest[1]]
        then_nodes = self._statements(then)
        else_nodes = self._else_chain(alternatives)
        return then_nodes, else_nodes

    def _else_chain(self, alternatives: list[Node]) -> list[Node]:
        """Alternatives (``elif``/``else`` clauses or a nested ``if``) as a statement list."""
        if not alternatives:
            return []
        first, rest = alternatives[0], alternatives[1:]
        if first.type in {"elif_clause", "else_if_clause", "elsif"}:
            # an elif is an if whose else is the remaining chain
            return [_SyntheticIf(first, rest)]  # type: ignore[list-item]
        if first.type in {"else_clause", "else"}:
            inner = [child for child in first.named_children if child.type != "comment"]
            if len(inner) == 1 and inner[0].type in _IF:
                return [inner[0]]
            body = first.child_by_field_name("body")
            return self._statements(body) if body is not None else [
                item for child in inner for item in self._statements(child)
            ]
        return self._statements(first)

    def _assume(self, state: _State, facts: list[CheckOccurrence], branch: str) -> _State | None:
        out = state.copy()
        for fact in facts:
            ident = self._id(out, fact.path)
            fact.value_id = ident
            fact.branch = branch
            fact.aliases = tuple(sorted(path for path, other in out.bind.items() if other == ident and path != fact.path))
            out.kinds[ident] = out.kinds.get(ident, frozenset()) | {(fact.kind, fact.assurance)}
            self.occurrences.append(fact)
        return out

    def _facts(self, node: Node | None, state: _State) -> tuple[list[CheckOccurrence], list[CheckOccurrence]]:
        """(facts when the condition is true, facts when it is false)."""
        if node is None:
            return [], []
        node = self._unwrap(node) or node
        kind = node.type
        if kind in {"parenthesized_expression", "parenthesized_statements"} and len(node.named_children) == 1:
            return self._facts(node.named_children[0], state)
        if kind in _NOT_TYPES and self._is_not(node):
            operand = node.named_children[-1] if node.named_children else None
            true_f, false_f = self._facts(operand, state)
            return false_f, true_f
        if kind in _BOOL_BINARY:
            op = self._operator(node)
            if op in _OPERATOR_AND or op in _OPERATOR_OR:
                left, right = self._operands(node)
                lt, lf = self._facts(left, state)
                rt, rf = self._facts(right, state)
                if op in _OPERATOR_AND:
                    return lt + rt, self._common(lf, rf)
                return self._common(lt, rt), lf + rf
        return self._leaf(node, state)

    def _is_not(self, node: Node) -> bool:
        if node.type == "not_operator":
            return True
        if node.type not in _NOT_TYPES:
            return False
        text = _text(self.source, node).lstrip()
        return text.startswith("!") or bool(re.match(r"not\b", text)) or node.type in {"not", "logical_not"}

    @staticmethod
    def _common(left: list[CheckOccurrence], right: list[CheckOccurrence]) -> list[CheckOccurrence]:
        keys = {(item.path, item.kind, item.assurance) for item in right}
        return [item for item in left if (item.path, item.kind, item.assurance) in keys]

    def _leaf(self, node: Node, state: _State) -> tuple[list[CheckOccurrence], list[CheckOccurrence]]:
        kind = node.type
        # equality with a literal, error-variable tests, membership
        if kind in _BOOL_BINARY or kind in {"comparison_operator", "equality_expression", "binary_expression", "in_expression"}:
            found = self._comparison(node, state)
            if found is not None:
                return found
        # calls
        if "call" in kind or kind in {"method_invocation", "invocation_expression", "function_call_expression"}:
            found = self._call_predicate(node)
            if found is not None:
                return found
        if kind in {"let_condition", "if_let_expression"}:
            text = _text(self.source, node)
            match = re.match(r"\s*(?:let\s+)?(Ok|Err|Some|None)\b", text)
            value = node.child_by_field_name("value") or (node.named_children[-1] if node.named_children else None)
            if match and value is not None:
                found = self._result_facts(value, state)
                if found is not None:
                    return (found[1], found[0]) if match.group(1) in {"Err", "None"} else found
        found = self._result_facts(node, state)
        if found is not None:
            return found
        # `.test(x)` style: handled in the call path; member truthiness carries no fact
        return [], []

    def _comparison(self, node: Node, state: _State):
        op = self._operator(node)
        left, right = self._operands(node)
        if left is None or right is None:
            return None
        # Swift's grammar reads `a == nil || c` as `a == (nil || c)`: re-associate to `(a == nil) || c`
        if right.type in {"disjunction_expression", "conjunction_expression"} and op in {"==", "!=", "===", "!=="}:
            inner_left, inner_right = self._operands(right)
            if inner_left is not None and inner_right is not None:
                head = self._compare(op, left, inner_left, node, state)
                tail_true, tail_false = self._facts(inner_right, state)
                head_true, head_false = head if head is not None else ([], [])
                if right.type == "disjunction_expression":
                    return self._common(head_true, tail_true), head_false + tail_false
                return head_true + tail_true, self._common(head_false, tail_false)
        return self._compare(op, left, right, node, state)

    def _compare(self, op: str, left: Node, right: Node, node: Node, state: _State):
        if self.language == "c_cpp" and op in {"==", "!=", "===", "!=="}:
            call, zero = (left, right) if "call" in left.type else (right, left) if "call" in right.type else (None, None)
            if call is not None and _text(self.source, zero).strip() in {"0", "0L", "0l", "0U", "0u"}:
                name, receiver = self.adapter.call_parts(call, self.source)
                positional, keywords = self.adapter.arguments(call, self.source)
                if (
                    name == "strcmp" and receiver is None and not keywords and len(positional) == 2
                    and self._c_cpp_uses_standard_strcmp(node)
                ):
                    left_path = self._path(positional[0])
                    right_path = self._path(positional[1])
                    left_literal = _literal_string(_text(self.source, positional[0]))
                    right_literal = _literal_string(_text(self.source, positional[1]))
                    path = left_path if right_literal is not None else right_path if left_literal is not None else None
                    if path is not None:
                        fact = CheckOccurrence(path, "allowlist", "strong", node)
                        equal = op in {"==", "==="}
                        return ([fact], []) if equal else ([], [fact])
        if op in {"in", "not in", "!in"} or (op == "is" and False):
            path = self._path(left)
            if path is None:
                return None
            assurance = "strong" if self._allow_container(right) else "weak"
            fact = CheckOccurrence(path, "allowlist", assurance, node)
            return ([fact], []) if op == "in" else ([], [fact])
        if op in {"==", "===", "!=", "!==", "equals", "is", "is not"}:
            positive = op in {"==", "===", "is", "equals"}
            lit, other = (right, left) if self._is_literal(right) else (left, right) if self._is_literal(left) else (None, None)
            if lit is not None and not self._is_null(lit):
                path = self._path(other)
                if path:
                    fact = CheckOccurrence(path, "allowlist", "strong", node)
                    return ([fact], []) if positive else ([], [fact])
            # err == nil / err != nil after a conversion that returns an error
            if lit is not None and self._is_null(lit):
                name = self._path(other)
                if name and name in state.conv:
                    ok_facts, fail_facts = self._conv_facts(state, name, node)
                    return (ok_facts, fail_facts) if positive else (fail_facts, ok_facts)
            if self._is_null(left) or self._is_null(right):
                call = right if self._is_null(left) else left
                found = self._call_predicate(self._unwrap(call) or call, null_test=True)
                if found is not None:
                    true_f, false_f = found
                    positive_null = op in {"==", "===", "equals", "is"}
                    # `conv(x) != null` means the conversion succeeded
                    return (false_f, true_f) if positive_null else (true_f, false_f)
        return None


    def _c_cpp_uses_standard_strcmp(self, use: Node) -> bool:
        """Require the standard declaration and no earlier local or macro shadow."""
        if re.search(rb"^\s*#\s*include\s*[<\"](?:string\.h|cstring)[>\"]", self.source, re.MULTILINE) is None:
            return False
        # A macro can replace even a standard-library call. Conservatively
        # reject an earlier define; a later directive cannot affect this use.
        prefix = self.source[:use.start_byte]
        prefix = re.sub(rb"\\\r?\n", b"", prefix)
        prefix = re.sub(rb"/\*[\s\S]*?\*/|//[^\r\n]*", b" ", prefix)
        if re.search(rb"^\s*#\s*define\s+strcmp\b", prefix, re.MULTILINE):
            return False
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        for item in _walk(root):
            if item.type not in {"declaration", "function_definition"}:
                continue
            declarator = item.child_by_field_name("declarator")
            if declarator is not None and any(
                child.type in self.adapter.identifier_types and _text(self.source, child) == "strcmp"
                for child in _walk(declarator)
            ):
                return False
        return True

    def _conv_facts(self, state: _State, name: str, node: Node):
        """Facts held when the remembered result variable is ok / failed, for values not rewritten since."""
        ok_triples, fail_triples, _style = state.conv[name]
        def live(triples):
            return [CheckOccurrence(path, kind, assurance, node) for path, ident, kind, assurance in triples
                    if state.bind.get(path) == ident]
        return live(ok_triples), live(fail_triples)

    # -- resolved helper summaries --------------------------------------------------

    def _summary_paths(self, call: Node, table: str, state: _State) -> list[tuple[str, str, str]]:
        """(caller path, kind, assurance) for one of a resolved callee's guarantee tables."""
        resolved = self.summaries(call) if self.summaries is not None else None
        if resolved is None:
            return []
        summary, bound = resolved
        mapping = {}
        for parameter, argument in bound.items():
            path = self._path(self._unwrap(argument) or argument)
            if path:
                mapping[parameter] = path
        out: list[tuple[str, str, str]] = []
        for callee_path, kinds in getattr(summary, table).items():
            root = callee_path.split(".")[0]
            base = mapping.get(root)
            if base is None:
                continue
            for kind, assurance in kinds:
                out.append((base + callee_path[len(root):], kind, assurance))
        return out

    def _summary_of(self, call: Node):
        resolved = self.summaries(call) if self.summaries is not None else None
        return resolved[0] if resolved is not None else None

    def _summary_facts(self, call: Node, state: _State):
        summary = self._summary_of(call)
        if summary is None:
            return None
        ok = [CheckOccurrence(path, kind, assurance, call) for path, kind, assurance in self._summary_paths(call, "when_true", state)]
        failed = [CheckOccurrence(path, kind, assurance, call) for path, kind, assurance in self._summary_paths(call, "when_false", state)]
        return ok, failed

    def _result_facts(self, node: Node, state: _State):
        """``is_ok()`` / ``is_err()`` / bare result variable / helper call used as a condition."""
        node = self._unwrap(node) or node
        if "call" in node.type or node.type in {"method_invocation", "invocation_expression", "function_call_expression"}:
            name, receiver = self.adapter.call_parts(node, self.source)
            if receiver is not None and name in _RESULT_TESTS:
                inner = self._unwrap(receiver) or receiver
                if "call" in inner.type or inner.type in {"method_invocation", "invocation_expression"}:
                    found = self._summary_facts(inner, state)
                else:
                    path = self._path(inner)
                    found = self._conv_facts(state, path, node) if path and path in state.conv else None
                if found is not None:
                    return (found[1], found[0]) if _RESULT_TESTS[name] == "fail" else found
            found = self._summary_facts(node, state)
            callee = node.named_children[0] if node.named_children else None
            if found is not None and callee is not None and callee.type in {"unary_expression", "prefix_expression", "prefix_unary_expression"} \
                    and self._is_not(callee):
                # Kotlin/Swift read `!ok(x)` as `(!ok)(x)`: the negation covers the whole call
                return found[1], found[0]
            return found
        path = self._path(node)
        if path and path in state.conv and state.conv[path][2] == "bool":
            return self._conv_facts(state, path, node)
        return None

    def _is_null(self, node: Node) -> bool:
        return node.type in {"null", "null_literal", "nil", "nil_literal", "none", "None", "null_expression"} or _text(
            self.source, node) in {"null", "nil", "None", "NULL", "nullptr", "undefined"}

    def _is_literal(self, node: Node) -> bool:
        kind = node.type
        return ("string" in kind and "interpol" not in kind and "template" not in kind) or any(
            word in kind for word in ("integer", "number", "decimal", "float")
        ) or self._is_null(node)

    def _allow_container(self, node: Node) -> bool:
        kind = node.type
        text = _text(self.source, node)
        if kind == "composite_literal":
            literal = next((child for child in node.named_children if child.type == "literal_value"), None)
            return literal is not None and self._literal_container_entry(literal)
        if any(word in kind for word in ("list", "array", "set", "tuple", "dictionary", "hash", "collection", "slice_expression", "composite_literal")):
            return bool(node.named_children) and all(self._literal_container_entry(child) for child in node.named_children)
        if kind in {"identifier", "constant", "name", "simple_identifier", "member_expression", "attribute", "field_expression",
                    "scoped_identifier", "navigation_expression", "member_access_expression", "selector_expression"}:
            return self._immutable_literal_container(text)
        return False

    def _literal_container_entry(self, node: Node) -> bool:
        """Only literal contents make an inline membership container a proof."""
        if self._is_literal(node):
            return True
        if node.type in {"pair", "pair_pattern", "key_value_pair", "dictionary_element", "literal_element"}:
            return bool(node.named_children) and all(self._literal_container_entry(child) for child in node.named_children)
        if any(word in node.type for word in ("list", "array", "set", "tuple", "dictionary", "hash", "collection", "composite_literal", "literal_value")):
            return bool(node.named_children) and all(self._literal_container_entry(child) for child in node.named_children)
        return False

    def _immutable_literal_container(self, path: str) -> bool:
        """Recognise only narrow immutable literal declarations, never names alone.

        A conventional name such as ``ALLOWED`` says nothing about who populated or
        mutated the value. These deliberately small declaration forms are the ones
        whose syntax establishes both literal contents and immutable membership.
        Anything outside them remains a weak candidate.
        """
        cached = self._immutable_container_cache.get(path)
        if cached is not None:
            return cached
        leaf = path.split(".")[-1].split("::")[-1].lstrip("$")
        if leaf in {str(param).lstrip("$") for param in getattr(self.function, "parameters", ())}:
            self._immutable_container_cache[path] = False
            return False
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        writes: list[Node] = []
        for candidate in _walk(root):
            if any(target.split(".")[-1].split("::")[-1].lstrip("$") == leaf for target in self._targets_of(candidate)):
                writes.append(candidate)
                if len(writes) > 1:
                    self._immutable_container_cache[path] = False
                    return False
        if len(writes) != 1:
            self._immutable_container_cache[path] = False
            return False
        name = re.escape(leaf)
        # Match only the syntax node that actually writes this binding. Searching
        # the whole file could mistake a comment or string containing declaration-
        # looking text for evidence about a different runtime assignment.
        source = _text(self.source, writes[0])
        atom = r"(?:'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|\d+|true|false|null|nil|None)"
        items = rf"{atom}(?:\s*,\s*{atom})*\s*,?"
        literal = rf"(?:\[\s*{items}\s*\]|\{{\s*{items}\s*\}})"
        patterns = {
            "python": rf"\b{name}\s*=\s*frozenset\(\s*{literal}\s*\)",
            "javascript": rf"\b(?:const\s+)?{name}\s*=\s*Object\.freeze\(\s*{literal}\s*\)",
            "java": rf"\b{ name }\s*=\s*(?:Set|List)\.of\(\s*{items}\s*\)",
            "kotlin": rf"\bval\s+{name}\s*=\s*(?:setOf|listOf)\(\s*{items}\s*\)",
            "swift": rf"\blet\s+{name}\s*=\s*{literal}",
            "rust": rf"\b(?:const|static)\s+{name}\s*:.+?=\s*&?{literal}",
            "php": rf"\bconst\s+{name}\s*=\s*{literal}",
        }
        pattern = patterns.get(self.language)
        result = bool(pattern and re.search(pattern, source, re.DOTALL))
        self._immutable_container_cache[path] = result
        return result

    def _call_predicate(self, node: Node, null_test: bool = False):
        name, receiver = self.adapter.call_parts(node, self.source)
        callee = node.named_children[0] if node.named_children else None
        if callee is not None and callee.type in {"prefix_expression", "unary_expression", "prefix_unary_expression"} \
                and self._is_not(callee) and callee.named_children:
            # Swift's grammar reads `!a.b(x)` as `(!a.b)(x)`: recover the callee and negate the call
            inner = callee.named_children[-1]
            parts = [child for child in inner.named_children if child.type != "navigation_suffix"] if inner.named_children else []
            suffix = next((child for child in inner.named_children if child.type == "navigation_suffix"), None)
            if parts and suffix is not None:
                found = self._call_predicate_with(node, _text(self.source, suffix.named_children[-1]), parts[0], null_test)
                return None if found is None else (found[1], found[0])
        if not name:
            return None
        if receiver is not None and self._is_not(receiver) and receiver.named_children:
            # Kotlin's grammar reads `!x.matches(..)` as `(!x).matches(..)`: the negation covers the whole call
            inner = self._call_predicate_with(node, name, receiver.named_children[-1], null_test)
            return None if inner is None else (inner[1], inner[0])
        return self._call_predicate_with(node, name, receiver, null_test)

    def _call_predicate_with(self, node: Node, name: str, receiver: Node | None, null_test: bool):
        positional, _keywords = self.adapter.arguments(node, self.source)
        receiver_text = _text(self.source, receiver) if receiver is not None else ""
        receiver_head = re.split(r"[.:>\-]+", receiver_text)[-1] if receiver_text else None
        for entry in self._predicates:
            entry_name, kind, spec, assurance, receivers = entry
            if name != entry_name:
                continue
            regex_receiver = kind == "regex" and bool(receiver_text) and _literal_pattern(receiver_text) is not None
            if receivers is not None and not regex_receiver and receiver_head not in receivers and (None not in receivers or receiver_text):
                continue
            if (
                self.language == "javascript" and entry_name == "isNaN" and receiver is None
                and self._js_isnan_shadowed
            ):
                continue
            if kind == "regex":
                fact = self._regex_fact(node, receiver, positional, _keywords, receivers is not None and not regex_receiver, spec)
                if fact is None:
                    continue
                return [fact], []
            target = receiver if spec == "recv" else (positional[int(spec[3:])] if int(spec[3:]) < len(positional) else None)
            path = self._path(target)
            if not path:
                continue
            if kind == "allowlist":
                container = receiver if spec != "recv" and receiver is not None and not receivers else None
                if container is None:
                    index = 1 if spec == "arg0" else 0
                    container = positional[index] if index < len(positional) else None
                assurance = "strong" if container is not None and self._allow_container(container) else "weak"
            fact = CheckOccurrence(path, kind, assurance, node)
            if entry_name == "isNaN":
                return [], [fact]
            return [fact], []
        return None

    def _js_global_binding_is_shadowed(self, name: str) -> bool:
        """Refuse global built-in models when source declares the same JS binding.

        A false proof from a locally defined `isNaN` is worse than leaving a
        real built-in check unknown. Scan the whole file conservatively; a
        declaration in another scope may cost precision but cannot add trust.
        """
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        if name in self.function.parameters:
            return True
        declaration_types = {
            "function_declaration", "generator_function_declaration", "class_declaration",
            "function_expression", "generator_function",
        }
        for candidate in _walk(root):
            if candidate.type in declaration_types:
                declared = candidate.child_by_field_name("name")
                if declared is not None and _text(self.source, declared) == name:
                    return True
            elif candidate.type == "variable_declarator":
                declared = candidate.child_by_field_name("name")
                if declared is not None and (
                    _text(self.source, declared) == name
                    or any(_text(self.source, child) == name for child in _walk(declared))
                ):
                    return True
            elif candidate.type == "assignment_expression":
                left = candidate.child_by_field_name("left")
                if left is not None and (
                    _text(self.source, left) == name or _text(self.source, left).endswith("." + name)
                ):
                    return True
            elif candidate.type in {"formal_parameters", "parameters"}:
                if any(_text(self.source, child) == name for child in _walk(candidate)):
                    return True
            elif candidate.type == "catch_clause":
                # Catch parameters are lexical bindings too (e.g. catch (isNaN)).
                parameter = candidate.child_by_field_name("parameter")
                if parameter is not None and any(_text(self.source, child) == name for child in _walk(parameter)):
                    return True
            elif candidate.type in {"import_specifier", "import_clause"}:
                if any(_text(self.source, child) == name for child in _walk(candidate)):
                    return True
        return False

    def _go_builtin_binding_is_shadowed(self, name: str) -> bool:
        """Refuse Go builtin models when file or package scope shadows the identifier."""
        if name in getattr(self.function, "package_scope_names", frozenset()):
            return True
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        for candidate in _walk(root):
            if candidate.type in {"parameter_declaration", "function_declaration", "method_declaration"}:
                declared_names = candidate.children_by_field_name("name")
                if any(_text(self.source, declared) == name for declared in declared_names):
                    return True
            elif candidate.type in {"var_spec", "const_spec", "type_spec"}:
                if any(_text(self.source, declared) == name for declared in candidate.children_by_field_name("name")):
                    return True
            elif candidate.type == "short_var_declaration":
                left = candidate.child_by_field_name("left")
                if left is not None and any(
                    child.type in {"identifier", "type_identifier"} and _text(self.source, child) == name
                    for child in (left.named_children if left.type == "expression_list" else (left,))
                ):
                    return True
            elif candidate.type == "import_spec":
                alias = candidate.child_by_field_name("name")
                if alias is not None and _text(self.source, alias) == name:
                    return True
        return False

    def _rust_exit_macro_binding_is_shadowed(self) -> bool:
        """Fail closed when Rust's terminating macros may be locally replaced/imported."""
        if getattr(self.function, "rust_exit_macro_scope_uncertain", False):
            return True
        # `#[macro_use] mod macros;` injects exported macros into the lexical
        # scope without a `use panic` item in this file. We do not resolve
        # macro namespaces here, so any such import makes the builtin model
        # uncertain for this source file.
        if re.search(rb"#\s*\[\s*macro_use(?:\s*\([^]]*\))?\s*\]", self.source):
            return True
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        for candidate in _walk(root):
            if candidate.type == "macro_definition":
                name = candidate.child_by_field_name("name")
                if name is None and candidate.named_children:
                    name = candidate.named_children[0]
                if name is not None and _text(self.source, name) in {"panic", "unreachable"}:
                    return True
            # Macro imports can rename an external macro into the standard
            # spelling, including grouped imports such as `use crate::{panic}`.
            # Conservatively refuse those proofs until resolved.
            elif candidate.type == "use_declaration":
                text = _text(self.source, candidate)
                if re.search(r"\b(?:panic|unreachable)\b", text):
                    return True
        return False

    def _declared_binding_is_shadowed(self, name: str) -> bool:
        """Conservatively detect a local or type declaration shadowing a qualified exit root."""
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        declaration_types = {
            "class_declaration", "interface_declaration", "enum_declaration", "struct_declaration",
            "record_declaration", "parameter", "formal_parameter", "catch_formal_parameter",
            "variable_declarator", "import_declaration", "using_directive",
        }
        for candidate in _walk(root):
            if candidate.type not in declaration_types:
                continue
            if candidate.type in {"import_declaration", "using_directive"} and any(
                item.type == "identifier" and _text(self.source, item) == name for item in _walk(candidate)
            ):
                return True
            declared = candidate.child_by_field_name("name")
            if declared is not None and _text(self.source, declared) == name:
                return True
        return False

    def _python_declared_bindings(self) -> set[str]:
        """Collect Python names that can shadow builtins or the ``sys``/``os`` modules."""
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        names: set[str] = set()

        def add_binding_target(target: Node) -> None:
            if target.type == "identifier":
                names.add(_text(self.source, target))
            elif target.type in {"pattern_list", "tuple_pattern", "list_pattern", "list_splat_pattern", "dictionary_splat_pattern", "as_pattern"}:
                for child in target.named_children:
                    add_binding_target(child)

        for candidate in _walk(root):
            if candidate.type in {"function_definition", "class_definition"}:
                declared = candidate.child_by_field_name("name")
                if declared is not None:
                    names.add(_text(self.source, declared))
            elif candidate.type == "parameters":
                for parameter in candidate.named_children:
                    bound = parameter.child_by_field_name("name")
                    if bound is not None:
                        add_binding_target(bound)
                    else:
                        add_binding_target(parameter)
            elif candidate.type in {"assignment", "augmented_assignment", "named_expression", "for_statement"}:
                target = candidate.child_by_field_name("left") or candidate.child_by_field_name("target")
                if target is not None:
                    add_binding_target(target)
            elif candidate.type in {"with_item", "except_clause"}:
                pattern = next((item for item in candidate.named_children if item.type == "as_pattern"), None)
                if pattern is not None and pattern.named_children:
                    target = pattern.named_children[-1]
                    names.update(_text(self.source, item) for item in _walk(target) if item.type == "identifier")
            elif candidate.type == "import_statement":
                for spec in candidate.named_children:
                    imported = spec.child_by_field_name("name") if spec.type == "aliased_import" else spec
                    alias = spec.child_by_field_name("alias") if spec.type == "aliased_import" else None
                    imported_text = _text(self.source, imported)
                    bound = _text(self.source, alias) if alias is not None else imported_text.split(".", 1)[0]
                    if imported_text.split(".", 1)[0] != bound or bound not in {"sys", "os"}:
                        names.add(bound)
            elif candidate.type == "import_from_statement":
                module_node = candidate.child_by_field_name("module_name")
                module = _text(self.source, module_node)
                for spec in candidate.named_children:
                    if spec.id == getattr(module_node, "id", None):
                        continue
                    imported = spec.child_by_field_name("name") if spec.type == "aliased_import" else spec
                    alias = spec.child_by_field_name("alias") if spec.type == "aliased_import" else None
                    imported_text = _text(self.source, imported).rsplit(".", 1)[-1]
                    bound = _text(self.source, alias) if alias is not None else imported_text
                    actual_terminator = (module == "sys" and imported_text == "exit") or (
                        module == "os" and imported_text in {"_exit", "abort"}
                    )
                    if not actual_terminator:
                        names.add(bound)
        return names

    def _python_exit_import_aliases(self) -> dict[str, str]:
        """Map explicit ``from os/sys import`` exit aliases to their terminator."""
        root = self.function.node
        while root.parent is not None:
            root = root.parent

        def visible_import(node: Node) -> bool:
            current = node.parent
            while current is not None:
                if current.id == self.function.node.id:
                    return True
                if current.type in {"function_definition", "class_definition", "lambda"}:
                    return False
                if current.id == root.id:
                    return True
                current = current.parent
            return False

        aliases: dict[str, str] = {}
        for candidate in _walk(root):
            if candidate.type != "import_from_statement" or not visible_import(candidate):
                continue
            module_node = candidate.child_by_field_name("module_name")
            module = _text(self.source, module_node)
            if module.startswith("."):
                continue  # a package-relative module named os/sys is not the stdlib
            for spec in candidate.named_children:
                if spec.id == getattr(module_node, "id", None):
                    continue
                imported = spec.child_by_field_name("name") if spec.type == "aliased_import" else spec
                alias = spec.child_by_field_name("alias") if spec.type == "aliased_import" else None
                imported_name = _text(self.source, imported).rsplit(".", 1)[-1]
                bound = _text(self.source, alias) if alias is not None else imported_name
                if module == "sys" and imported_name == "exit":
                    aliases[bound] = "sys.exit"
                elif module == "os" and imported_name in {"_exit", "abort"}:
                    aliases[bound] = f"os.{imported_name}"
        return aliases

    def _ruby_declared_exit_methods(self) -> set[str]:
        """Find local method definitions that can override Ruby's Kernel exits."""
        root = self.function.node
        while root.parent is not None:
            root = root.parent
        names: set[str] = set()
        for candidate in _walk(root):
            if candidate.type in {"method", "singleton_method"}:
                declared = candidate.child_by_field_name("name")
                if declared is not None:
                    value = _text(self.source, declared)
                    if value in {"exit", "abort", "raise", "fail"}:
                        names.add(value)
            elif candidate.type == "call":
                method = candidate.child_by_field_name("method")
                args = candidate.child_by_field_name("arguments")
                if method is not None and _text(self.source, method) == "define_method" and args is not None:
                    names.update(
                        value for item in args.named_children
                        if (value := _text(self.source, item).strip(":'\" ")) in {"exit", "abort", "raise", "fail"}
                    )
            elif candidate.type == "alias":
                declared = candidate.child_by_field_name("name") or (candidate.named_children[0] if candidate.named_children else None)
                if declared is not None:
                    value = _text(self.source, declared).strip(":'\" ")
                    if value in {"exit", "abort", "raise", "fail"}:
                        names.add(value)
        names.update(getattr(self.function, "ruby_exit_overrides", frozenset()))
        return names

    def _regex_fact(self, call: Node, receiver: Node | None, positional: list[Node], keywords: dict, receiver_is_library: bool, spec: str = ""):
        operands = list(positional) + list(keywords.values()) + ([] if receiver is None or receiver_is_library else [receiver])
        pattern = None
        value = None
        regex_flags = ""
        dynamic_regex_flags = False
        if spec == "recv" and receiver is not None and not receiver_is_library and self._path(receiver):
            value = self._path(receiver)
            operands = [item for item in operands if item.id != receiver.id]
        for operand in operands:
            text = _text(self.source, operand)
            regex_literal = _javascript_regex_literal(text) if self.language == "javascript" else None
            if regex_literal is not None:
                literal, regex_flags = regex_literal
            else:
                literal = _literal_pattern(text, self.language)
                if literal is not None:
                    literal = _regex_string_pattern(text, literal, self.language)
            if literal is not None and pattern is None:
                pattern = literal
            elif value is None and self._path(operand) and not text.lstrip().startswith("."):
                value = self._path(operand)
        if value is None:
            return None
        if pattern is None:
            return CheckOccurrence(value, "regex", "weak", call)
        if self.language == "javascript":
            name, _receiver = self.adapter.call_parts(call, self.source)
            if name == "RegExp" and len(positional) > 1:
                flags = _literal_string(_text(self.source, positional[1]))
                if flags is None:
                    dynamic_regex_flags = True
                else:
                    regex_flags = flags
            # Unicode-aware case folding can make an ASCII range such as
            # [a-z] accept non-ASCII code points (for example U+212A KELVIN
            # SIGN). The alphabet proof below assumes the literal ASCII set.
            unicode_case_fold = "i" in regex_flags and "u" in regex_flags
            if dynamic_regex_flags or any(flag in regex_flags for flag in "mgyv") or unicode_case_fold:
                return CheckOccurrence(value, "regex", "weak", call)
        name, _recv = self.adapter.call_parts(call, self.source)
        full = name in {"fullmatch", "matches", "regex_match", "MatchString"} and name != "MatchString" or name in {
            "fullmatch", "matches", "regex_match"}
        guarantee = regex_guarantee(pattern, self.language, full)
        if guarantee is None:
            return CheckOccurrence(value, "regex", "weak", call)
        return CheckOccurrence(value, guarantee, "strong", call)

    # -- loops, switch, try ------------------------------------------------------

    def _assigned_in(self, node: Node) -> set[str]:
        names: set[str] = set()
        for item in _walk(node):
            for target in self._targets_of(item):
                names.add(target)
        return names

    def _loop(self, node: Node, state: _State) -> _State | None:
        assigned = self._assigned_in(node)
        head = state.copy()
        for path in assigned:
            for other in [name for name in head.bind if name == path or name.startswith(path + ".")]:
                ident = self._fresh(other, node)
                head.bind[other] = ident
                head.kinds[ident] = frozenset()
        for item in _walk(node):
            self._escape_calls(item, head)
        cond = node.child_by_field_name("condition")
        body = node.child_by_field_name("body")
        for init_field in ("initializer", "left", "pattern"):
            pass
        initializer = node.child_by_field_name("initializer")
        if initializer is not None:
            head = self._stmt(initializer, head) or head
        loop_ctx = {"breaks": []}
        self._loops.append(loop_ctx)
        true_facts, false_facts = ([], [])
        if cond is not None:
            if self._contains_sink(cond):
                self.flags.append("sink is inside a loop condition")
                self.sink_state = self.sink_state or head.copy()
            true_facts, false_facts = self._facts(cond, head)
            self._effects_of_condition(cond, head)
        if body is None:
            body = next((child for child in reversed(node.named_children) if child.type in _BLOCK), None)
        body_state = self._assume(head, true_facts, "pass-on-true") if cond is not None else head.copy()
        self._block(self._statements(body), body_state)
        self._loops.pop()
        exit_state: _State | None
        if loop_ctx["breaks"]:
            exit_state = head
            for broken in loop_ctx["breaks"]:
                exit_state = self._join(exit_state, broken)
            return exit_state
        if cond is not None and node.type in {"while_statement", "while", "until", "for_statement", "while_expression"}:
            return self._assume(head, false_facts, "pass-on-false")
        return head

    def _switch(self, node: Node, state: _State) -> _State | None:
        subject = node.child_by_field_name("value") or node.child_by_field_name("condition") or node.child_by_field_name("expr")
        if subject is not None and self._contains_sink(subject):
            self.flags.append("sink is inside a switch subject")
            self.sink_state = self.sink_state or state.copy()
        sections = self._switch_sections(node)
        out: _State | None = None
        has_default = False
        previous: _State | None = None
        loop_ctx = {"breaks": []}
        self._loops.append(loop_ctx)
        falls_through = self.language in {"java", "javascript", "php", "c_cpp"}
        for section in sections:
            if self._is_default(section):
                has_default = True
            start = self._join(state.copy(), previous) if previous is not None else state.copy()
            ended = self._block(self._section_body(section), start)
            if falls_through:
                previous = ended
            else:
                out = self._join(out, ended) if (out is not None or ended is not None) else None
                previous = None
        self._loops.pop()
        out = self._join(out, previous) if falls_through else out
        if falls_through:
            out = previous
        for broken in loop_ctx["breaks"]:
            out = self._join(out, broken)
        if not has_default:
            out = self._join(out, state)
        return out

    def _switch_sections(self, node: Node) -> list[Node]:
        body = node.child_by_field_name("body")
        container = body if body is not None else node
        sections = [
            child for child in container.named_children
            if "case" in child.type or "entry" in child.type or child.type in {"when", "else", "match_arm", "default_case",
                                                                              "switch_default", "switch_section", "switch_block_statement_group",
                                                                              "expression_case", "communication_case"}
        ]
        if not sections and container is not node:
            sections = [child for child in container.named_children if child.type in {"switch_block", "match_block"}]
            sections = [c for s in sections for c in s.named_children]
        return sections

    def _is_default(self, section: Node) -> bool:
        text = _text(self.source, section).lstrip()
        return section.type in {"default_case", "switch_default", "else", "else_clause"} or bool(
            re.match(r"(?:default\b|else\b|case\s+_\s*:|_\s*(?:=>|:)|when\s+else\b)", text)
        )

    def _section_body(self, section: Node) -> list[Node]:
        out: list[Node] = []
        for child in section.named_children:
            if child.type in {"switch_label", "case_pattern", "switch_pattern", "match_pattern", "pattern", "expression_list", "when_subject",
                              "when_condition", "type_list"} or child.start_byte < 0:
                continue
            if section.child_by_field_name("value") is not None and child.id == section.child_by_field_name("value").id:
                continue
            if section.child_by_field_name("pattern") is not None and child.id == section.child_by_field_name("pattern").id:
                continue
            out.extend(self._statements(child))
        return out

    def _try(self, node: Node, state: _State) -> _State | None:
        body = node.child_by_field_name("body")
        handlers = [child for child in node.named_children
                    if child.type in {"except_clause", "catch_clause", "catch_block", "rescue", "rescue_clause"}]
        finalizers = [child for child in node.named_children if child.type in {"finally_clause", "finally_block", "ensure"}]
        body_nodes = self._statements(body) if body is not None else [
            child for child in node.named_children
            if child not in handlers and child not in finalizers and child.type not in {"catch_clause"}
        ]
        assigned = set()
        for statement in body_nodes:
            assigned |= self._assigned_in(statement)
        handler_entry = state.copy()
        for path in assigned:
            for other in [name for name in handler_entry.bind if name == path or name.startswith(path + ".")]:
                ident = self._fresh(other, node)
                handler_entry.bind[other] = ident
                handler_entry.kinds[ident] = frozenset()
        body_out = self._block(body_nodes, state.copy())
        outs = [body_out]
        for handler in handlers:
            handler_body = handler.child_by_field_name("body") or next(
                (child for child in reversed(handler.named_children) if child.type in _BLOCK), None
            )
            statements = self._statements(handler_body) if handler_body is not None else [
                child for child in handler.named_children if child.type not in {"identifier", "type_identifier", "catch_declaration"}
            ]
            outs.append(self._block(statements, handler_entry.copy()))
        merged: _State | None = None
        for item in outs:
            merged = self._join(merged, item) if merged is not None or item is not None else None
        for final in finalizers:
            statements = self._statements(final.child_by_field_name("body") or next(iter(final.named_children), None))
            if merged is not None:
                merged = self._block(statements, merged)
        return merged

    # -- expression effects ------------------------------------------------------

    def _targets_of(self, node: Node) -> list[str]:
        """Access paths a single node writes (assignment, declaration, update)."""
        kind = node.type
        out: list[str] = []
        if kind in {"assignment", "assignment_expression", "augmented_assignment", "assignment_statement", "short_var_declaration",
                    "compound_assignment_expr", "operator_assignment", "update_expression", "inc_dec_statement"}:
            left = node.child_by_field_name("left") or (node.named_children[0] if node.named_children else None)
            out.extend(self._lvalues(left))
        elif kind in {"variable_declarator", "let_declaration", "init_declarator", "var_spec", "const_spec", "const_item", "static_item"}:
            target = (node.child_by_field_name("name") or node.child_by_field_name("pattern")
                      or node.child_by_field_name("declarator"))
            out.extend(self._lvalues(target))
        elif kind in {"property_declaration"}:
            for child in node.named_children:
                if child.type in {"pattern", "variable_declaration"}:
                    out.extend(self._lvalues(child))
                    break
        return out

    def _lvalues(self, node: Node | None) -> list[str]:
        if node is None:
            return []
        if node.type in {"expression_list", "tuple_pattern", "pattern_list", "list_splat_pattern", "left_assignment_list",
                         "tuple_expression", "array_pattern", "list_pattern", "destructuring_pattern", "pattern"}:
            found: list[str] = []
            for child in node.named_children:
                found.extend(self._lvalues(child))
            return found
        for name in ("pattern", "bound_identifier", "declarator", "name"):
            inner = node.child_by_field_name(name)
            if inner is not None and node.type in {"pointer_declarator", "reference_declarator", "variable_declaration", "pattern", "mut_pattern"}:
                return self._lvalues(inner)
        if node.type in {"pointer_declarator", "reference_declarator", "variable_declaration", "mut_pattern"} and node.named_children:
            return self._lvalues(node.named_children[-1] if node.type != "variable_declaration" else node.named_children[0])
        path = self._path(node)
        if path:
            return [path]
        base = self.adapter.base_of(node, self.source) if self.adapter.base_of is not None else None
        return [base] if base else []

    def _apply_expression_effects(self, node: Node, state: _State) -> None:
        """Calls first, then assignments: in ``x = helper(x)`` the helper checks the old ``x``, then ``x`` is rebound."""
        for item in _walk_scope(node):
            if item.type in _LAMBDA:
                self._escape_names_in(item, state)
                continue
        for item in _walk_scope(node):
            if "call" in item.type or item.type in {"method_invocation", "invocation_expression", "function_call_expression"}:
                self._call_effects(item, state)
        for item in _walk_scope(node):
            if item.type in _LAMBDA:
                continue
            targets = self._targets_of(item)
            if targets:
                value = self._value_of(item)
                for target in targets:
                    self._assign(state, target, value, item)

    def _effects_of_condition(self, cond: Node, state: _State) -> None:
        for item in _walk_scope(cond):
            if "call" in item.type or item.type in {"method_invocation", "invocation_expression", "function_call_expression"}:
                self._call_effects(item, state)

    def _value_of(self, node: Node) -> Node | None:
        value = node.child_by_field_name("right") or node.child_by_field_name("value") or node.child_by_field_name("initializer")
        if value is not None:
            return value
        if node.type in {"variable_declarator", "init_declarator", "property_declaration"} and len(node.named_children) >= 2:
            last = node.named_children[-1]
            if last.type not in {"variable_declaration", "type_annotation", "pattern", "user_type", "modifiers", "binding_pattern_kind"}:
                return last
        return None

    def _assign(self, state: _State, target: str, value: Node | None, node: Node) -> None:
        compound = node.type in {"augmented_assignment", "update_expression", "inc_dec_statement", "operator_assignment",
                                 "compound_assignment_expr"} or (
            node.type in {"assignment_expression", "assignment_statement"} and self._operator(node) not in {"=", ":=", ""}
        )
        source_path = self._path(self._unwrap(value)) if value is not None and not compound else None
        if source_path and source_path != target and node.type != "update_expression":
            ident = self._id(state, source_path)
            for other in [name for name in state.bind if name == target or name.startswith(target + ".")]:
                del state.bind[other]
            state.bind[target] = ident
            state.conv.pop(target, None)
            return
        new_id = self._rewrite(state, target, node)
        if value is not None and not compound:
            conv = self._conversion(value, state)
            if conv is not None:
                _path, kind = conv
                state.kinds[new_id] = frozenset({(kind, "strong")})
            self._record_conv_error(node, value, state)
            self._record_summary_result(node, target, value, new_id, state)

    def _record_summary_result(self, node: Node, target: str, value: Node, new_id: int, state: _State) -> None:
        """``v = helper(x)``: the value inherits the helper's returned checks; ``ok = helper(x)`` remembers its result facts."""
        if self.summaries is None:
            return
        value = self._unwrap(value) or value
        if value.type == "expression_list" and len(value.named_children) == 1:
            value = value.named_children[0]
        inner = value
        if inner.type in {"await_expression", "try_expression", "try_statement"} and inner.named_children:
            inner = inner.named_children[-1]
        if not ("call" in inner.type or inner.type in {"method_invocation", "invocation_expression", "function_call_expression"}):
            return
        summary = self._summary_of(inner)
        if summary is None:
            return
        targets = self._targets_of(node)
        left = node.child_by_field_name("left")
        if left is not None and left.type == "expression_list" and len(left.named_children) >= 2:
            names = [self._path(item) for item in left.named_children]
            first, last = names[0], names[-1]
        else:
            first = last = targets[0] if targets else target
        if target == first and summary.returns and not self._conditionally_evaluated(inner):
            state.kinds[new_id] = state.kinds.get(new_id, frozenset()) | summary.returns
        if target == last:
            ok = tuple((path, self._id(state, path), kind, assurance) for path, kind, assurance in self._summary_paths(inner, "when_true", state))
            failed = tuple((path, self._id(state, path), kind, assurance) for path, kind, assurance in self._summary_paths(inner, "when_false", state))
            if ok or failed:
                state.conv[target] = (ok, failed, summary.style)

    def _conversion(self, value: Node, state: _State):
        call = self._unwrap(value)
        if call is None or not ("call" in call.type or call.type in {"method_invocation", "invocation_expression", "function_call_expression"}):
            return None
        from aletheore.static_analysis.graph_taint_models import is_numeric_sanitizer
        name, receiver = self.adapter.call_parts(call, self.source)
        if name and is_numeric_sanitizer(self.language, name, _text(self.source, receiver) if receiver is not None else ""):
            return None, "numeric"
        return None

    def _record_conv_error(self, node: Node, value: Node, state: _State) -> None:
        """``n, err := strconv.Atoi(x)``: remember that ``err == nil`` proves ``x`` numeric."""
        left = node.child_by_field_name("left")
        if left is None or left.type != "expression_list" or len(left.named_children) < 2:
            return
        if value.type == "expression_list" and len(value.named_children) == 1:
            value = value.named_children[0]
        call = self._unwrap(value)
        if call is None or call.type != "call_expression":
            return
        name, receiver = self.adapter.call_parts(call, self.source)
        from aletheore.static_analysis.graph_taint_models import is_numeric_sanitizer
        if not name or not is_numeric_sanitizer(self.language, name, _text(self.source, receiver) if receiver is not None else ""):
            return
        positional, _ = self.adapter.arguments(call, self.source)
        argument = self._path(positional[0]) if positional else None
        error = self._path(left.named_children[-1])
        if argument and error:
            state.conv[error] = (((argument, self._id(state, argument), "numeric", "strong"),), (), "error")

    def _call_effects(self, call: Node, state: _State) -> None:
        name, receiver = self.adapter.call_parts(call, self.source)
        positional, keywords = self.adapter.arguments(call, self.source)
        definite = not self._conditionally_evaluated(call)
        if definite and self.summaries is not None:
            summary = self._summary_of(call)
            if summary is not None:
                triples = self._summary_paths(call, "on_return", state)
                if summary.style == "error" and self._propagates(call):
                    triples += self._summary_paths(call, "when_true", state)
                for path, kind, assurance in triples:
                    ident = self._id(state, path)
                    state.kinds[ident] = state.kinds.get(ident, frozenset()) | {(kind, assurance)}
                    self.occurrences.append(CheckOccurrence(path, kind, assurance, call, ident, branch="pass-on-return"))
        # a throwing numeric conversion validates its argument when the call returns normally
        if definite and name in _THROWING_CONVERSIONS.get(self.language, ()):
            subject = positional[0] if positional else receiver
            path = self._path(subject)
            if path and (receiver is None or self.language != "java" or _text(self.source, receiver).split(".")[-1] in {
                "Integer", "Long", "Short", "Byte", "Double", "Float"}):
                ident = self._id(state, path)
                state.kinds[ident] = state.kinds.get(ident, frozenset()) | {("numeric", "strong")}
        effect = self.call_effect(call) if self.call_effect is not None else None
        if effect is not None:
            for path, kind, assurance in effect.validates_on_return:
                ident = self._id(state, path)
                state.kinds[ident] = state.kinds.get(ident, frozenset()) | {(kind, assurance)}
                self.occurrences.append(CheckOccurrence(path, kind, assurance, call, ident, branch="pass-on-return"))
            for path in effect.rewrites:
                self._rewrite(state, path, call)
            if effect.exits:
                return
        has_edge = self.summaries is not None and getattr(self.summaries, "has_call_edge", lambda _call: False)(call)
        repo_receiver = self.summaries is not None and getattr(self.summaries, "is_local_method", lambda _call: False)(call)
        if effect is None and self.summaries is not None and name in getattr(self.summaries, "local_names", ()) \
                and not has_edge and (receiver is None or repo_receiver) \
                and self.summaries(call) is None and not (call.start_byte == self.sink.start_byte and call.end_byte == self.sink.end_byte):
            for argument in positional + list(keywords.values()):
                argument_path = self._path(self._unwrap(argument) or argument)
                if argument_path:
                    ident = self._id(state, argument_path)
                    record = (call.start_point[0] + 1, name, argument_path)
                    state.opaque[ident] = tuple(sorted(set(state.opaque.get(ident, ())) | {record}))
        mutators = self.adapter.mutators
        if receiver is not None and name in mutators:
            path = self._path(receiver)
            if path:
                self._rewrite(state, path, call)
        # arguments handed over by reference may be rewritten by the callee
        if call.start_byte == self.sink.start_byte and call.end_byte == self.sink.end_byte:
            return
        prefixes = {
            "rust": ("&mut ",), "csharp": ("ref ", "out "), "swift": ("&",), "go": ("&",), "c_cpp": ("&",),
            "php": (), "kotlin": (), "java": (), "javascript": (), "python": (), "ruby": (),
        }.get(self.language, ())
        for argument in positional + list(keywords.values()):
            wrapper = argument
            by_ref = bool(prefixes) and self._passed_by_reference(wrapper, prefixes)
            if by_ref and effect is None:
                path = self._ref_path(wrapper)
                if path:
                    self.escaped[path] = call.start_point[0] + 1
                    self._rewrite(state, path, call)

    def _conditionally_evaluated(self, call: Node) -> bool:
        """True when ``call`` may be skipped: right of ``&&``/``||``, or inside a ternary/conditional branch."""
        child, parent = call, call.parent
        while parent is not None and parent.type not in _BLOCK and parent.type not in {"module", "program", "source_file"}:
            if parent.type in _BOOL_BINARY and self._operator(parent) in (_OPERATOR_AND | _OPERATOR_OR):
                left, right = self._operands(parent)
                if right is not None and child.start_byte >= right.start_byte and child.end_byte <= right.end_byte:
                    return True
            if parent.type in {"conditional_expression", "ternary_expression", "if_expression", "elvis_expression",
                               "null_coalescing_expression", "binary_expression"} and parent.type != "binary_expression":
                condition = parent.child_by_field_name("condition")
                if condition is None or not (child.start_byte >= condition.start_byte and child.end_byte <= condition.end_byte):
                    return True
            if parent.type in _STATEMENT_ROOTS:
                break
            child, parent = parent, parent.parent
        return False

    def _propagates(self, call: Node) -> bool:
        """``f(x)?`` / ``f(x).unwrap()`` / ``f(x).expect(..)``: a failed result stops the function."""
        parent = call.parent
        if parent is not None and parent.type == "try_expression":
            return True
        if parent is not None and parent.type in {"field_expression", "member_expression", "navigation_expression"}:
            outer = parent.parent
            if outer is not None and "call" in outer.type:
                name, _receiver = self.adapter.call_parts(outer, self.source)
                return name in {"unwrap", "expect", "getOrThrow"}
        return False

    def _passed_by_reference(self, argument: Node, prefixes: tuple[str, ...]) -> bool:
        """``&mut x`` / ``ref x`` / ``out x`` / ``inout &x``: the callee may rewrite the argument."""
        for node in (argument, argument.parent):
            if node is None:
                continue
            if node is argument.parent and node.type not in {"argument", "value_argument", "argument_list"} \
                    or (node is argument.parent and node.end_byte != argument.end_byte):
                continue
            if _text(self.source, node).lstrip().startswith(prefixes):
                return True
        return False

    def _ref_path(self, node: Node) -> str | None:
        while node.named_children and node.type in {
            "reference_expression", "address_of_expression", "pointer_expression", "unary_expression", "prefix_expression",
            "argument", "value_argument",
        }:
            node = node.named_children[-1]
        return self._path(node)

    def _escape_calls(self, item: Node, state: _State) -> None:
        pass

    def _escape_names_in(self, node: Node, state: _State) -> None:
        """A closure or nested function that mentions a value may rewrite it later."""
        for item in _walk(node):
            if item.type in self.adapter.identifier_types:
                name = _text(self.source, item)
                if name in state.bind and self._assigned_names_in(node, name):
                    self._rewrite(state, name, item)
                    self.escaped[name] = node.start_point[0] + 1

    def _assigned_names_in(self, node: Node, name: str) -> bool:
        return name in self._assigned_in(node)

    # -- results -----------------------------------------------------------------

    # -- summaries -----------------------------------------------------------------

    def _param_roots(self) -> set[str]:
        roots = set(self.function.parameters)
        roots |= set(getattr(self.adapter, "this_names", ()) or ())
        return roots

    def _kinds_by_path(self, state: _State) -> dict[str, frozenset]:
        """Checks that hold on each parameter (or field of one) in ``state`` and were not overwritten in this function."""
        roots = self._param_roots()
        out: dict[str, frozenset] = {}
        for path, ident in state.bind.items():
            if path.split(".")[0] not in roots:
                continue
            if any(ancestor in self.birth for ancestor in self._ancestors(ident)):
                continue
            kinds = state.kinds.get(ident, frozenset())
            if kinds:
                out[path] = kinds
        return out

    def _classify_return(self, expression: Node | None, state: _State):
        """(site kind, value node, state when truthy, state when falsy); a ``None`` state means that outcome is impossible here."""
        if expression is None:
            return "opaque", None, state, state, None
        node = self._unwrap(expression) or expression
        text = _text(self.source, node).strip()
        lowered = text.lower()
        value = node
        if node.type == "expression_list" and node.named_children:
            value = node.named_children[0]
            node = node.named_children[-1]
            text = _text(self.source, node).strip()
            lowered = text.lower()
        error_style = None
        if lowered in {"true"} or re.match(r"^(ok|some)\s*\(", text):
            error_style = "error" if text.startswith("Ok") else None
            return "ok", value, state, None, error_style
        if lowered in {"false"} or re.match(r"^(err)\s*\(", text) or text == "None":
            return "fail", None, None, state, "error" if text.startswith("Err") else None
        if self.language == "go":
            if text == "nil":
                return "ok", value, state, None, "error"
            if re.match(r"^(errors\.New|fmt\.Errorf|&?[A-Za-z_.]*Error\b)", text):
                return "fail", None, None, state, "error"
        if self.language == "rust" and node.type == "call_expression":
            callee = _text(self.source, node.named_children[0]) if node.named_children else ""
            if callee in {"Ok", "Some"}:
                inner = node.named_children[-1].named_children[0] if node.named_children[-1].named_children else None
                return "ok", inner, state, None, "error" if callee == "Ok" else None
            if callee in {"Err"}:
                return "fail", None, None, state, "error"
        found = self._facts(node, state)
        facts_true, facts_false = found
        truthy = self._assume(state, facts_true, "pass-on-true")
        falsy = self._assume(state, facts_false, "pass-on-false")
        return "cond", value, truthy, falsy, None

    def summary(self) -> GuardSummary:
        function = self.function
        summary = GuardSummary(function.name, function.path, function.line)
        if not self.returns:
            summary.never_returns = True
            return summary
        on_return: list[dict] = []
        when_true: list[dict] = []
        when_false: list[dict] = []
        returned: list[frozenset] = []
        style = "bool"
        for state, expression, _kind in self.returns:
            site, value, truthy, falsy, error_style = self._classify_return(expression, state)
            if error_style == "error":
                style = "error"
            on_return.append(self._kinds_by_path(state))
            if truthy is not None:
                when_true.append(self._kinds_by_path(truthy))
            if falsy is not None:
                when_false.append(self._kinds_by_path(falsy))
            if site != "fail":
                returned.append(self._returned_checks(value, state))
        summary.on_return = self._intersect(on_return)
        summary.when_true = self._intersect(when_true)
        summary.when_false = self._intersect(when_false)
        summary.returns = frozenset.intersection(*returned) if returned else frozenset()
        summary.style = style
        return summary

    @staticmethod
    def _intersect(tables: list[dict]) -> dict:
        if not tables:
            return {}
        first, rest = tables[0], tables[1:]
        out = {}
        for path, kinds in first.items():
            common = kinds
            for table in rest:
                common = common & table.get(path, frozenset())
            if common:
                out[path] = common
        return out

    def _returned_checks(self, value: Node | None, state: _State) -> frozenset:
        if value is None:
            return frozenset()
        node = self._unwrap(value) or value
        path = self._path(node)
        if path and path in state.bind:
            return state.kinds.get(state.bind[path], frozenset())
        if "call" in node.type or node.type in {"method_invocation", "invocation_expression", "function_call_expression"}:
            conv = self._conversion(node, state)
            if conv is not None:
                return frozenset({(conv[1], "strong")})
            summary = self._summary_of(node)
            if summary is not None:
                return summary.returns
        return frozenset()

    def result(self) -> GuardFact:
        sink_line = self.sink.start_point[0] + 1
        reasons = list(dict.fromkeys(self.flags))
        state = self.sink_state
        if state is None:
            reasons.append("the sink is not reachable from the function entry in the modelled control flow")
            return GuardFact("unknown", sink_line, self.sink_class, [], [], reasons)
        referenced = self._sink_paths()
        values: list[dict] = []
        checks: list[GuardCheck] = []
        statuses: list[str] = []
        used_occurrences: set[int] = set()
        for path in referenced:
            ident = state.bind.get(path)
            if ident is None:
                ident = self._id(state, path)
            kinds = state.kinds.get(ident, frozenset())
            lineage = self._ancestors(ident)
            strong = [kind for kind, assurance in kinds if assurance == "strong" and self.sink_class in PROTECTS.get(kind, frozenset())]
            weak = [kind for kind, assurance in kinds if assurance != "strong"]
            path_proof = None
            if self.language == "python" and self.sink_class == "path":
                from aletheore.static_analysis.python_path_containment import source_path_containment_check

                path_proof = source_path_containment_check(self.source, sink_line, path)
                if path_proof is not None:
                    strong.append("path-containment")
            related = [
                (index, occ) for index, occ in enumerate(self.occurrences)
                if occ.value_id in lineage or occ.path == path
                or (occ.path.split(".")[0] == path.split(".")[0] and occ.value_id in lineage)
            ]
            if path_proof is not None:
                for _index, occurrence in related:
                    if occurrence.kind == "path-containment" and occurrence.path == path \
                            and occurrence.node.start_point[0] + 1 == path_proof[0]:
                        occurrence.assurance = "strong"
            if strong:
                status = "proven"
                note = f"checked by {', '.join(sorted(set(strong)))} on every path to the sink"
            elif path in self.escaped:
                status = "unknown"
                note = f"the value is passed by reference or captured by a closure (line {self.escaped[path]}), so a check cannot be proven to still hold"
            elif weak:
                status = "unknown"
                note = "only weak checks (" + ", ".join(sorted(set(weak))) + ") guard it; they do not prove safety"
            elif state.opaque.get(ident):
                line, callee, passed_path = min(state.opaque[ident])
                status = "unknown"
                note = (f"the value ({passed_path}) is passed to {callee}() at line {line}, a function in this repository the call graph could not "
                        "resolve, so it may validate the value there; absence of a check cannot be asserted")
            elif reasons:
                status = "unknown"
                note = reasons[0]
            else:
                status = "unguarded"
                note = "a path reaches the sink with no protecting check on this value"
            statuses.append(status)
            value_checks = []
            for index, occ in related:
                used_occurrences.add(index)
                value_checks.append(self._describe(occ, path, ident, lineage, state, status))
            checks.extend(value_checks)
            if path_proof is not None and not any(
                occ.kind == "path-containment" and occ.path == path
                and occ.node.start_point[0] + 1 == path_proof[0]
                for _index, occ in related
            ):
                proof_line, expression = path_proof
                checks.append(GuardCheck(
                    proof_line, expression, "path-containment", "strong", path,
                    sorted(other for other, bound in state.bind.items() if bound == ident and other != path),
                    "pass-on-true", "yes",
                    "the canonicalized sink value is checked against a trusted root on every path",
                ))
            values.append({
                "value": path, "status": status, "note": note,
                "aliases": sorted(other for other, bound in state.bind.items() if bound == ident and other != path),
                "protected_by": sorted(set(strong)),
            })
        if not referenced:
            reasons.append("no tainted value reaches the sink arguments in the modelled function")
            return GuardFact("unknown", sink_line, self.sink_class, values, checks, reasons)
        if reasons and "proven" in statuses and any(item != "proven" for item in statuses):
            overall = "unknown" if "unknown" in statuses else "unguarded"
        elif all(item == "proven" for item in statuses):
            overall = "unknown" if reasons and any("closure" in item or "nested" in item or "condition" in item for item in reasons) else "proven"
        elif "unknown" in statuses:
            overall = "unknown"
        else:
            overall = "unguarded"
        # checks made by callers on the way to this function, for the parameters the sink values derive from
        for path in referenced:
            ident = state.bind.get(path)
            lineage = self._ancestors(ident) if ident is not None else set()
            for parameter, param_id in self.param_ids.items():
                given = self.entry.get(parameter)
                if given is None or param_id not in lineage:
                    continue
                for inherited in given.checks:
                    carried = any(
                        (item.kind, item.assurance) in state.kinds.get(ident, frozenset()) for item in [inherited]
                    )
                    reason = "checked in the caller before the value is passed down" + (
                        "" if carried else "; the value was rewritten afterwards, so the check no longer applies")
                    checks.append(GuardCheck(
                        inherited.line, inherited.expression, inherited.kind, inherited.assurance, inherited.validates,
                        list(inherited.aliases), inherited.branch, "yes" if carried and inherited.assurance == "strong"
                        else "unknown" if carried else "no", reason, inherited.file, inherited.function,
                    ))
        # the same check can relate to several values; keep one entry per occurrence
        unique: dict[tuple, GuardCheck] = {}
        for check in checks:
            unique.setdefault((check.file, check.line, check.expression, check.validates, check.branch), check)
        return GuardFact(overall, sink_line, self.sink_class, values, list(unique.values()), reasons)

    def _describe(self, occ: CheckOccurrence, path: str, ident: int, lineage: set[int], state: _State, status: str) -> GuardCheck:
        kinds = state.kinds.get(ident, frozenset())
        carried = (occ.kind, occ.assurance) in kinds
        if occ.value_id in lineage and carried:
            dominates, reason = "yes", "holds on every path that reaches the sink"
        elif occ.value_id in lineage:
            dominates, reason = "no", "validated on only some paths to the sink (another branch skips the check)"
        else:
            rewrites = [line for born, (written, line) in self.birth.items()
                        if written.split(".")[0] == occ.path.split(".")[0] and born in lineage and line > occ.node.start_point[0]]
            if rewrites or any(written == path for written, _line in self.birth.values()):
                line = min(rewrites) if rewrites else max(line for written, line in self.birth.values() if written == path)
                dominates, reason = "no", f"the value was rewritten at line {line} after the check, so the check no longer applies"
            else:
                dominates, reason = "no", "the check validates a different value than the one reaching the sink"
        if occ.assurance != "strong" and dominates == "yes":
            dominates, reason = "unknown", "the check holds on every path but is too weak to prove safety (" + occ.kind + ")"
        return GuardCheck(
            occ.node.start_point[0] + 1, _text(self.source, occ.node).strip().splitlines()[0][:120], occ.kind, occ.assurance,
            occ.path, list(occ.aliases), occ.branch, dominates, reason,
        )

    def _sink_paths(self) -> list[str]:
        found: list[str] = []
        positional, keywords = self.adapter.arguments(self.sink, self.source) if (
            "call" in self.sink.type or self.sink.type in {"method_invocation", "invocation_expression", "function_call_expression"}
        ) else ([], {})
        roots = positional + list(keywords.values())
        _name, receiver = self.adapter.call_parts(self.sink, self.source) if roots or "call" in self.sink.type else ("", None)
        if receiver is not None:
            roots.append(receiver)
        if not roots:
            roots = [self.sink]
        for root in roots:
            for path in self._paths_in(root):
                if self._is_tainted(path) and path not in found:
                    found.append(path)
        return found

    def _paths_in(self, node: Node) -> list[str]:
        out: list[str] = []
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type in self.adapter.identifier_types or (
                self.adapter.path_types and current.type in self.adapter.path_types
            ):
                path = self._path(current)
                if path:
                    out.append(path)
                    continue
            stack.extend(reversed(current.named_children))
        return out

    def _is_tainted(self, path: str) -> bool:
        return any(path == name or path.startswith(name + ".") or name.startswith(path + ".") for name in self.tainted)


@dataclass
class CallGuardEffect:
    """What one resolved call does to the checks the caller already knows."""

    validates_on_return: tuple[tuple[str, str, str], ...] = ()  # (path, kind, assurance)
    rewrites: tuple[str, ...] = ()
    exits: bool = False


class _SyntheticIf:
    """An ``elif`` clause presented as the ``if`` it is."""

    def __init__(self, clause: Node, rest: list[Node]) -> None:
        self.clause = clause
        self.rest = rest
        self.type = "if_statement"
        self.start_byte = clause.start_byte
        self.end_byte = clause.end_byte
        self.start_point = clause.start_point
        self.parent = clause.parent
        self.children = clause.children
        self.named_children = clause.named_children

    def child_by_field_name(self, name: str):
        if name == "consequence":
            return self.clause.child_by_field_name("consequence") or self.clause.child_by_field_name("body")
        return self.clause.child_by_field_name(name)

    def field_name_for_child(self, index: int):
        return self.clause.field_name_for_child(index)

    def __getattr__(self, name: str):
        return getattr(self.clause, name)


def _walk(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _walk_scope(node: Node):
    """Walk ``node`` without descending into closures or nested functions."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and (current.type in _LAMBDA or current.type in _NESTED_FUNCTION):
            continue
        stack.extend(reversed(current.children))


def _literal_pattern(text: str, language: str = "") -> str | None:
    """The pattern of a regex literal, a regex constructor, or a plain string literal."""
    text = text.strip()
    constructor = re.match(
        r"(?:Regex\(|Pattern\.compile\(|re\.compile\(|new RegExp\(|regexp\.MustCompile\(|Regex::new\(|std::regex\(|regex\()\s*"
        r"(?:@|r#?|R)?(?:\"\"\"|'''|\"|'|`)(.*?)(?:\"\"\"|'''|\"|'|`)#?\s*\)", text, re.S)
    if constructor:
        return constructor.group(1)
    match = re.fullmatch(r"(?:@|r|R)?(?:\"\"\"|'''|\"|'|`)(.*?)(?:\"\"\"|'''|\"|'|`)", text, re.S)
    if match:
        inner = match.group(1)
        if language == "php":
            delimited = re.fullmatch(r"([/#~@!%])(.*)\1[a-zA-Z]*", inner, re.S)
            if delimited:
                return delimited.group(2)
        return inner
    match = re.fullmatch(r"/(.+)/[a-z]*", text, re.S)
    if match:
        return match.group(1)
    match = re.fullmatch(r"%r\{(.+)\}[a-z]*", text, re.S)
    return match.group(1) if match else None


def _regex_string_pattern(text: str, literal: str, language: str) -> str:
    """Interpret escaped backslashes in source strings before regex analysis."""
    stripped = text.strip()
    if language == "go" and "`" in stripped:
        return literal
    if language == "csharp" and (re.search(r"@\s*['\"]", stripped) or stripped.startswith('"""')):
        return literal
    if language == "ruby" and re.search(r"%r\s*\{", stripped):
        return literal
    if language == "python" and re.search(r"(?i)\br(?=['\"])", stripped):
        return literal
    if language == "rust" and re.search(r"\br#+['\"]", stripped):
        return literal
    if language == "c_cpp" and re.search(r"R['\"]", stripped):
        return literal
    # JavaScript slash-delimited regex literals are already regex source.
    if language == "javascript" and stripped.startswith("/"):
        return literal
    # _literal_pattern returns source text for string literals. Runtime regex
    # APIs receive one slash for each escaped pair in those source strings.
    return literal.replace("\\\\", "\\")


def _javascript_regex_literal(text: str) -> tuple[str, str] | None:
    """Preserve JavaScript literal flags when reading a regex proof candidate."""
    text = text.strip()
    if not text.startswith("/"):
        return None
    escaped = False
    in_character_class = False
    for index in range(1, len(text)):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "[":
            in_character_class = True
        elif char == "]":
            in_character_class = False
        elif char == "/" and not in_character_class:
            flags = text[index + 1 :]
            return (text[1:index], flags) if re.fullmatch(r"[a-z]*", flags) else None
    return None


def _literal_string(text: str) -> str | None:
    match = re.fullmatch(r"(?:\"([^\"]*)\"|'([^']*)'|`([^`]*)`)", text.strip(), re.S)
    return next((value for value in match.groups() if value is not None), None) if match else None


def analyze_sink(
    language: str,
    adapter,
    function,
    sink: Node,
    tainted: set[str],
    sink_class: str = "generic",
    call_effect: Callable[[Node], CallGuardEffect | None] | None = None,
    entry: "dict[str, EntryParam] | None" = None,
    summaries: "Callable[[Node], tuple[GuardSummary, dict[str, Node]] | None] | None" = None,
) -> GuardFact:
    """Guard fact for ``sink`` (a call node) in ``function``; ``tainted`` are the paths carrying request data."""
    if sink_class not in {"sql", "command", "path", "html", "ssrf", "redirect", "ldap", "cors_origin", "generic"}:
        raise ValueError(f"unknown sink class {sink_class!r}")
    analysis = GuardAnalysis(language, adapter, function, sink, tainted, sink_class, call_effect, entry, summaries)
    try:
        analysis.run()
    except RecursionError:
        analysis.flags.append("function nesting exceeded the analysis depth")
    return analysis.result()


_RULE_CLASS = (
    ("sql", "sql"), ("nosql", "generic"), ("ssrf", "ssrf"), ("command", "command"), ("path", "path"),
    ("xss", "html"), ("redirect", "redirect"), ("ldap", "ldap"), ("cors-origin-reflection", "cors_origin"),
    ("xpath", "generic"), ("template", "generic"),
)


def sink_class_for_rule(rule_id: str) -> str:
    """Map a graph-taint rule id to the sink class its guards must protect."""
    lowered = rule_id.casefold()
    for needle, name in _RULE_CLASS:
        if needle in lowered:
            return name
    return "generic"


def _resolve_edge_target(flow, edge):
    resolver = flow.adapter.resolve_target
    return resolver(edge, flow.by_key) if resolver is not None else flow.by_key.get((edge.callee_file, edge.callee))


def attach_inferred(flow, call_graph, normalize=None) -> None:
    """Give ``flow`` the call-graph edges that are not trusted (inferred receivers, dispatch candidates).

    The guard analysis uses them only to name a helper that probably validates: it caps the result at
    ``unknown`` (weak) instead of ``proven``, because the target may be wrong.
    """
    found: dict = {}
    for edge in getattr(call_graph, "edges", ()) or ():
        if edge.confidence in {"resolved", "exact"} or not edge.callee_file:
            continue
        caller = normalize(edge.caller) if normalize else edge.caller
        found.setdefault((edge.caller_file, caller), []).append(edge)
    flow.inferred = found


def _call_table(flow, function) -> dict:
    cache = flow.__dict__.setdefault("_guard_calls", {})
    table = cache.get(function.key)
    if table is None:
        table = {}
        for edges, trusted in ((flow.outgoing.get(function.key, ()), True),
                               (getattr(flow, "inferred", {}).get(function.key, ()), False)):
            for edge in edges:
                call = flow.adapter.edge_call(function, edge)
                target = _resolve_edge_target(flow, edge)
                if call is not None and target is not None:
                    entry = table.setdefault((call.start_byte, call.end_byte), [])
                    if all(item[0].key != target.key for item in entry):
                        entry.append((target, trusted))
        cache[function.key] = table
    return table


def function_summary(language: str, flow, function) -> "GuardSummary | None":
    """The helper summary for ``function`` (cached on ``flow``); ``None`` while it is being computed (recursion) or on failure."""
    cache = flow.__dict__.setdefault("_guard_summaries", {})
    if function.key in cache:
        return cache[function.key]
    cache[function.key] = None  # recursion guard: a cycle contributes nothing
    try:
        analysis = GuardAnalysis(language, flow.adapter, function, function.node, set(), "generic", None, None,
                                 summaries_for(language, flow, function))
        analysis.collect = True
        analysis.run()
        result = analysis.summary()
    except Exception:
        result = None
    cache[function.key] = result
    return result


def _weaken(summary: GuardSummary) -> GuardSummary:
    def weak(table: dict) -> dict:
        return {path: frozenset((kind, "weak") for kind, _assurance in kinds) for path, kinds in table.items()}
    return GuardSummary(summary.function, summary.file, summary.line, weak(summary.on_return), weak(summary.when_true),
                        weak(summary.when_false), frozenset((kind, "weak") for kind, _a in summary.returns),
                        summary.style, summary.never_returns)


def _merge(summaries: list[GuardSummary]) -> GuardSummary:
    """What holds whichever of several candidate callees runs: the intersection of their guarantees."""
    first = summaries[0]
    if len(summaries) == 1:
        return first
    def meet(tables: list[dict]) -> dict:
        return GuardAnalysis._intersect(tables)
    return GuardSummary(
        first.function, first.file, first.line,
        meet([item.on_return for item in summaries]), meet([item.when_true for item in summaries]),
        meet([item.when_false for item in summaries]), frozenset.intersection(*[item.returns for item in summaries]),
        "error" if any(item.style == "error" for item in summaries) else "bool",
        all(item.never_returns for item in summaries),
    )


def summaries_for(language: str, flow, function):
    """Resolver handing a call inside ``function`` its callee's helper summary and parameter bindings."""
    table = _call_table(flow, function)

    def resolve(call: Node):
        candidates = table.get((call.start_byte, call.end_byte))
        if not candidates:
            return None
        found = []
        for target, _trusted in candidates:
            summary = function_summary(language, flow, target)
            if summary is None or target.parameters != candidates[0][0].parameters:
                return None
            found.append(summary)
        merged = _merge(found)
        if not all(trusted for _target, trusted in candidates):
            merged = _weaken(merged)
        return merged, _exact_bind(language, flow, function, call, candidates[0][0])

    method_names = {key[1] for key in flow.by_key if "." in key[1]}

    def is_local_method(call: Node) -> bool:
        name, receiver = flow.adapter.call_parts(call, function.source)
        if not name or receiver is None:
            return False
        receiver_text = _text(function.source, receiver).strip()
        owner = function.name.rsplit(".", 1)[0] if "." in function.name else ""
        if receiver_text in {"$this", "this", "self", "Self"}:
            return bool(owner and f"{owner}.{name}" in method_names)
        if language != "go" or not re.fullmatch(r"[A-Za-z_]\w*", receiver_text):
            return False

        types: set[str] = set()
        for node in _walk(function.node):
            if node.type in {"parameter_declaration", "var_spec"}:
                declared = node.child_by_field_name("name")
                type_node = node.child_by_field_name("type")
                if declared is not None and _text(function.source, declared) == receiver_text and type_node is not None:
                    names = re.findall(r"[A-Za-z_]\w*", _text(function.source, type_node))
                    if names:
                        types.add(names[-1])
            elif node.type == "short_var_declaration":
                left = node.child_by_field_name("left")
                right = node.child_by_field_name("right")
                if left is None or right is None or receiver_text not in {
                    _text(function.source, child).strip() for child in left.named_children
                }:
                    continue
                value = right
                if value.type == "expression_list" and len(value.named_children) == 1:
                    value = value.named_children[0]
                if value.type == "unary_expression" and _text(function.source, value).lstrip().startswith("&") and len(value.named_children) == 1:
                    value = value.named_children[0]
                type_node = value.child_by_field_name("type") if value.type == "composite_literal" else None
                if value.type == "call_expression":
                    called = value.child_by_field_name("function")
                    arguments = value.child_by_field_name("arguments")
                    if (
                        called is not None and _text(function.source, called) == "new"
                        and arguments is not None and len(arguments.named_children) == 1
                    ):
                        type_node = arguments.named_children[0]
                while type_node is not None and type_node.type in {"pointer_type", "parenthesized_type"} and type_node.named_children:
                    type_node = type_node.named_children[-1]
                if type_node is not None and type_node.type in {
                    "qualified_type", "qualified_identifier", "selector_expression",
                }:
                    type_node = type_node.child_by_field_name("name") or type_node.child_by_field_name("field")
                if type_node is not None and type_node.type in {"type_identifier", "field_identifier"}:
                    types.add(_text(function.source, type_node))
        return any(f"{type_name}.{name}" in method_names for type_name in types)

    resolve.local_names = {key[1].replace("::", ".").rsplit(".", 1)[-1] for key in flow.by_key}
    resolve.has_call_edge = lambda call: bool(table.get((call.start_byte, call.end_byte)))
    resolve.is_local_method = is_local_method
    return resolve


def _exact_bind(language: str, flow, caller, call: Node, target) -> dict[str, Node]:
    """Only the argument-to-parameter bindings the data-flow binder proves exact (see ``graph_dataflow_binding``).

    A spread, keyword splat, variadic element or arity mismatch binds nothing here, so a check never crosses a call
    through a parameter the argument might not reach.
    """
    from aletheore.static_analysis.graph_dataflow_binding import exact_parameter_map

    adapter = flow.adapter
    return exact_parameter_map(adapter.language, caller, call, target, adapter.call_parts, adapter.this_names)


def _unknown(sink: Node, rule_id: str, reason: str) -> dict:
    return {
        "schema": SCHEMA, "status": "unknown", "sink_line": sink.start_point[0] + 1,
        "sink_class": sink_class_for_rule(rule_id), "values": [], "checks": [], "reasons": [reason],
    }


def hop_entry(language: str, flow, caller, call: Node, target, caller_entry: "dict[str, EntryParam]") -> "dict[str, EntryParam] | None":
    """Facts about the target's parameters after ``caller`` calls it at ``call``; ``None`` when the caller cannot be analysed."""
    adapter = flow.adapter
    analysis = GuardAnalysis(language, adapter, caller, call, set(), "generic", None, caller_entry,
                             summaries_for(language, flow, caller))
    analysis.run()
    state = analysis.sink_state
    if state is None:
        return None
    given: dict[str, EntryParam] = {}
    for parameter, argument in _exact_bind(language, flow, caller, call, target).items():
        path = analysis._path(analysis._unwrap(argument) or argument)
        if not path or path not in state.bind:
            continue
        ident = state.bind[path]
        lineage = analysis._ancestors(ident)
        kinds = state.kinds.get(ident, frozenset())
        inherited: list[GuardCheck] = []
        for occurrence in analysis.occurrences:
            if occurrence.value_id in lineage and (occurrence.kind, occurrence.assurance) in kinds:
                inherited.append(GuardCheck(
                    occurrence.node.start_point[0] + 1, _text(analysis.source, occurrence.node).strip().splitlines()[0][:120],
                    occurrence.kind, occurrence.assurance, occurrence.path, list(occurrence.aliases), occurrence.branch,
                    "yes", "holds on every path that reaches the call", caller.path, caller.name,
                ))
        for name, passed in caller_entry.items():
            if analysis.param_ids.get(name) in lineage:
                inherited.extend(passed.checks)
        if kinds or inherited:
            given[parameter] = EntryParam(kinds, inherited)
    return given


def guard_annotation(language: str, flow, root, hops, current, sink: Node, tainted: set[str], rule_id: str) -> dict:
    """The ``guard`` block a finding carries, following the reported call path from ``root`` down to the sink.

    Never raises: a failure is reported as ``unknown``.
    """
    try:
        adapter = flow.adapter
        entry: dict[str, EntryParam] = {}
        function = root
        hop_evidence: list[dict] = []
        for hop in hops:
            edge = next((item for item in flow.outgoing.get(function.key, ())
                         if item.line == hop.get("line") and item.callee == hop.get("callee")), None)
            if edge is None:
                return _unknown(sink, rule_id, "the reported call path could not be matched to the call graph")
            resolver = adapter.resolve_target
            target = resolver(edge, flow.by_key) if resolver is not None else flow.by_key.get((edge.callee_file, edge.callee))
            call = adapter.edge_call(function, edge)
            if target is None or call is None:
                return _unknown(sink, rule_id, "a call on the reported path could not be resolved to its callee")
            hop_evidence.append(_hop_evidence(flow, function, call, target, edge))
            next_entry = hop_entry(language, flow, function, call, target, entry)
            if next_entry is None:
                return _unknown(sink, rule_id, f"the call at line {call.start_point[0] + 1} is not reachable in the modelled control flow")
            entry, function = next_entry, target
        fact = analyze_sink(language, adapter, current, sink, set(tainted), sink_class_for_rule(rule_id), None, entry,
                            summaries_for(language, flow, current))
        block = fact.to_dict()
    except Exception as error:  # the scan must not fail because a guard proof could not be built
        return _unknown(sink, rule_id, f"guard analysis did not complete: {type(error).__name__}")
    block["schema"] = SCHEMA
    block["hop_bindings"] = hop_evidence
    return block


def _hop_evidence(flow, caller, call: Node, target, edge) -> dict:
    """Which argument reached which parameter at one hop of the reported path, with its status."""
    from aletheore.static_analysis.graph_dataflow_edges import hop_bindings

    try:
        return {"line": call.start_point[0] + 1, **hop_bindings(flow.adapter.language, flow, caller, call, target, edge)}
    except Exception as error:  # noqa: BLE001 - evidence must not fail the guard proof
        return {"line": call.start_point[0] + 1, "complete": False, "bindings": [],
                "reason": f"binding evidence could not be built: {type(error).__name__}"}


def _guard_proves_native_sql(item: dict) -> bool:
    guard = item.get("guard")
    if (
        not isinstance(guard, dict) or guard.get("status") != "proven"
        or guard.get("sink_class") != "sql" or item.get("request_input_flow") is not True
    ):
        return False
    if item.get("tool") == "aletheore_graph" and item.get("evidence_type") == "internal_graph_taint_candidate":
        return True
    corroborating = item.get("corroborating_evidence")
    return isinstance(corroborating, list) and any(
        isinstance(entry, dict)
        and entry.get("tool") == "aletheore_graph"
        and entry.get("evidence_type") == "internal_graph_taint_candidate"
        for entry in corroborating
    )


def _sql_finding_site(item: dict, repo_path: Path | None) -> tuple[Path | str, int, int] | None:
    rule_id = str(item.get("rule_id") or item.get("check_id") or "").rsplit(".", 1)[-1].casefold()
    cwes = item.get("cwe")
    is_sql_rule = "sql-injection" in rule_id or (
        isinstance(cwes, list) and any(str(cwe).upper() == "CWE-89" for cwe in cwes)
    )
    raw_path = item.get("path")
    line = item.get("line")
    if line is None:
        start = item.get("start")
        line = start.get("line") if isinstance(start, dict) else None
    column = item.get("column")
    if column is None:
        start = item.get("start")
        column = start.get("col") if isinstance(start, dict) else None
    if (
        not is_sql_rule or not isinstance(raw_path, str)
        or not isinstance(line, int) or line < 1
        or not isinstance(column, int) or column < 1
    ):
        return None
    candidate = Path(raw_path)
    if repo_path is not None:
        root = repo_path.resolve()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            return None
        return candidate, line, column
    return Path(candidate).as_posix(), line, column


def split_by_guard(
    findings: list[dict], repo_path: Path | None = None,
) -> tuple[list[dict], list[dict]]:
    """Split annotated findings into (proven guarded, candidates).

    Only a ``proven`` guard moves a finding to the first list; ``unguarded``, ``unknown`` and findings with no
    guard block stay candidates, so uncertainty never silently suppresses a flow. A proven native SQL guard
    also removes a Semgrep SQL alert at the exact same file, line, and column; this lets Aletheore's own path-sensitive
    analysis reduce a duplicate rule alert without trusting Semgrep to model sanitizer control flow.
    """
    proven = [item for item in findings if (item.get("guard") or {}).get("status") == "proven"]
    proven_sql_sites = {
        site for item in findings if _guard_proves_native_sql(item)
        if (site := _sql_finding_site(item, repo_path)) is not None
    }
    candidates = []
    for item in findings:
        if (item.get("guard") or {}).get("status") == "proven":
            continue
        site = _sql_finding_site(item, repo_path)
        is_semgrep = str(item.get("tool") or "").casefold() == "semgrep"
        if is_semgrep and site is not None and site in proven_sql_sites:
            continue
        candidates.append(item)
    return proven, candidates
