"""Shared return-value and alias flow for the native graph-taint passes.

The per-language passes follow resolved argument-to-parameter edges.  This
module adds the reverse direction and the aliasing that real code needs:

* **Return summaries.**  For each function and taint class (general, HTML,
  path, ...) the engine proves whether the returned value carries a request
  source, which parameters reach it, and whether a sanitizer removes the taint
  first.  A caller then taints ``x = helper(arg)`` only when the summary says so
  instead of tainting every call that merely receives a tainted argument.
* **Write summaries.**  A helper that stores a parameter into another
  parameter (``out.append(v)``, ``self.q = v``, ``*out = v``) taints the caller's
  argument after the call.
* **Alias events.**  Field stores, container stores, container mutators,
  augmented assignment, destructuring, loop variables and ``with`` bindings
  become ordered "events" interleaved with ordinary assignments.

Summaries are deliberately *absent* (the caller falls back to the older
"any tainted argument taints the result" rule) whenever the callee returns
instance state, exceeds the return budget, or is part of a recursion cycle.
A summary therefore only ever sharpens a decision the engine fully understands.
"""

from __future__ import annotations

import re
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable, Iterable

from tree_sitter import Node

from aletheore.call_edges.model import CallEdge

MAX_RETURN_EXPRESSIONS = 64
MAX_SUMMARY_DEPTH = 24
MAX_FIXPOINT_ROUNDS = 6

_PATH_RE = re.compile(r"^[$@]{0,2}[A-Za-z_][\w$]*(?:\.[A-Za-z_$][\w$]*)*$")


def compact_path(text: str, strip: str = "") -> str:
    """Normalize an access path such as ``this -> q`` or ``$this->q`` to ``this.q``."""
    value = re.sub(r"\s+", "", text).replace("->", ".").replace("?.", ".").replace("!.", ".").replace("::", ".")
    value = value.replace("&.", ".")
    return value.lstrip(strip) if strip else value


def is_path_text(text: str) -> bool:
    return bool(_PATH_RE.match(text))


def make_path_of(
    path_types: frozenset[str] | set[str],
    identifier_types: frozenset[str] | set[str],
    strip: str = "",
) -> Callable[[Node, bytes], str | None]:
    """Build ``path_of``: identifiers and plain member chains become dotted paths."""
    accepted = frozenset(path_types) | frozenset(identifier_types)

    def path_of(node: Node, source: bytes) -> str | None:
        if node.type not in accepted:
            return None
        text = compact_path(_text(source, node), strip)
        return text if is_path_text(text) else None

    return path_of


def make_base_of(
    identifier_types: frozenset[str] | set[str],
    descend: dict[str, str | None],
    path_of: Callable[[Node, bytes], str | None] | None = None,
) -> Callable[[Node, bytes], str | None]:
    """Build ``base_of``: walk ``a.b[i]().c`` down to the root identifier ``a``."""
    identifiers = frozenset(identifier_types)

    def base_of(node: Node, source: bytes) -> str | None:
        current: Node | None = node
        for _ in range(64):
            if current is None:
                return None
            if path_of is not None:
                path = path_of(current, source)
                if path:
                    return path_root(path)
            if current.type in identifiers:
                return compact_path(_text(source, current), "")
            if current.type not in descend:
                return None
            field = descend[current.type]
            current = (
                current.child_by_field_name(field) if field is not None
                else (current.named_children[0] if current.named_children else None)
            )
        return None

    return base_of


_TYPE_WORDS = {"var", "val", "let", "auto", "dynamic", "const", "mut", "readonly", "final", "ref", "out", "in", "static"}


_STRINGISH = {"string", "str", "charsequence", "char*", "constchar*", "stdstring", "nsstring", "stringbuilder", "cstring"}
_NUMBERISH = {
    "int", "integer", "long", "short", "byte", "float", "double", "number", "decimal", "uint", "ulong", "size_t",
    "int32", "int64", "uint32", "uint64", "nsinteger", "cgfloat", "ushort", "sbyte", "char",
}
_BOOLISH = {"bool", "boolean"}


def norm_type(text: str | None) -> str | None:
    """Coarse family of a type: ``string``, ``number``, ``bool``, or the lowercase class name."""
    if not text:
        return None
    flat = re.sub(r"\b(const|final|readonly|var|let|val|mut|ref|out|in)\b|[&\s?]", "", text).lower()
    flat = re.sub(r"<.*>", "", flat).replace("::", ".")
    flat = flat.rsplit(".", 1)[-1] if "." in flat and "*" not in flat else flat
    if flat in _STRINGISH or flat.rstrip("*") in {"char", "wchar_t"} and flat.endswith("*"):
        return "string"
    if flat in _NUMBERISH:
        return "number"
    return "bool" if flat in _BOOLISH else flat or None


def argument_kind(node: Node, source: bytes, declared: dict[str, str]) -> str | None:
    """Coarse type of one argument expression, or ``None`` when it cannot be told statically."""
    kind = node.type
    text = source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
    if "string" in kind or kind in {"string_literal", "interpreted_string_literal", "raw_string_literal"}:
        return "string"
    if any(word in kind for word in ("integer", "decimal", "float", "real", "number", "numeric")):
        return "number"
    if kind in {"true", "false", "boolean_literal", "boolean"} or text in {"true", "false"}:
        return "bool"
    if kind in {"identifier", "simple_identifier", "type_identifier"}:
        return norm_type(declared.get(text))
    if kind in {"object_creation_expression", "constructor_invocation"}:
        created = node.child_by_field_name("type")
        return norm_type(source[created.start_byte:created.end_byte].decode("utf-8", errors="replace")) if created is not None else None
    return None


def constructor_suffix(parameter_types: list[str | None]) -> str:
    """Name suffix that tells constructor overloads apart: ``/2:string,number``."""
    return f"/{len(parameter_types)}:" + ",".join(norm_type(item) or "?" for item in parameter_types)


def pick_constructor(by_key: dict, class_name: str, arguments: list[Node], source: bytes, declared: dict[str, str]):
    """The constructor overload a call can only be, or ``None`` when the arguments leave it open."""
    candidates = [
        (key, item) for (_path, key), item in by_key.items()
        if "/" in key and key.split("/", 1)[0].rsplit(".", 2)[-2:] == [class_name, class_name]
        and len(item.parameters) == len(arguments)
    ]
    if len(candidates) == 1:
        return candidates[0][1]
    kinds = [argument_kind(argument, source, declared) for argument in arguments]
    fitting = []
    for key, item in candidates:
        signature = key.split(":", 1)[1].split(",") if ":" in key and key.split(":", 1)[1] else []
        if all(kind is None or wanted in {"?", kind} for kind, wanted in zip(kinds, signature)):
            fitting.append(item)
    return fitting[0] if len(fitting) == 1 else None


def type_name(text: str) -> str | None:
    """``Box`` out of ``Box``, ``Box<T>``, ``a.b.Box``, ``&mut Box``, ``Box?``, ``*Box``, ``const Box &``."""
    text = re.sub(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>", "", text)
    words = [word for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text) if word not in _TYPE_WORDS]
    return words[-1] if words and "[" not in text and "(" not in text else None


def path_root(name: str) -> str:
    return name.split(".", 1)[0]


@dataclass(frozen=True)
class ReturnSummary:
    """What a call to one function does to taint of one class."""

    returns_source: bool
    params: frozenset[str]
    source_file: str | None = None
    source_line: int | None = None
    # (target access path rooted at a parameter, source parameters, from_source)
    writes: tuple[tuple[str, frozenset[str], bool], ...] = ()
    # receiver-relative field keys (``.q``; ``""`` for the whole object) that reach the return value
    reads: frozenset[str] = frozenset()
    # targets (rooted at a parameter or the receiver) an unconditional clean store always overwrites
    clears: tuple[str, ...] = ()
    # the function returns a new object literal: (field, parameters feeding it, fed by a request source)
    fields: tuple[tuple[str, frozenset[str], bool], ...] = ()
    object_type: str | None = None
    # True when ``reads`` was computed, so a tainted receiver no longer taints the result by itself
    state_aware: bool = False

    def to_dict(self) -> dict:
        return {
            "returns_source": self.returns_source,
            "returned_parameters": sorted(self.params),
            "source": {"file": self.source_file, "line": self.source_line} if self.returns_source else None,
            "read_fields": sorted(self.reads) if self.state_aware else None,
            "clears": list(self.clears),
            "returned_object_fields": [
                {"field": field, "from_parameters": sorted(sources), "from_source": from_source}
                for field, sources, from_source in self.fields
            ],
            "writes": [
                {"target": target, "from_parameters": sorted(sources), "from_source": from_source}
                for target, sources, from_source in self.writes
            ],
        }


@dataclass(frozen=True)
class ClassModel:
    """One taint class (general, html, path, ...) as a language module defines it."""

    name: str
    # (function, seeds, before_byte, effects) -> tainted names
    names_at: Callable[..., set[str]]
    is_source: Callable[[Node, bytes], bool]
    contains: Callable[[Node, bytes, set[str]], bool]
    # True when the node itself is a call that sanitizes this class
    clean: Callable[[Node, bytes], bool]
    # Optional: a returned expression is "clean" by a rule wider than clean()
    clean_return: Callable[[Node, bytes], bool] | None = None


@dataclass(frozen=True)
class Binding:
    """An ordered alias event: ``targets`` become tainted when any ``values`` flow."""

    start_byte: int
    targets: tuple[str, ...]
    values: tuple[Node, ...]
    always: bool = False
    strong: bool = False  # exact-path store: a clean value un-taints the path


@dataclass
class LanguageAdapter:
    """Everything the engine needs to know about one grammar."""

    language: str
    walk_scope: Callable[[Node], Iterable[Node]]
    # explicit and implicit returned expressions; None means "unknown, no summary"
    return_expressions: Callable[[object], list[Node] | None]
    # (call node, source) -> (positional nodes, keyword nodes)
    arguments: Callable[[Node, bytes], tuple[list[Node], dict[str, Node]]]
    edge_call: Callable[[object, CallEdge], Node | None]
    # extra ordered alias bindings found in a function body
    bindings: Callable[[object], list[Binding]]
    # call node -> (method/function name, receiver node or None)
    call_parts: Callable[[Node, bytes], tuple[str, Node | None]]
    path_types: frozenset[str]
    identifier_types: frozenset[str]
    mutators: frozenset[str]
    state_pattern: re.Pattern[str]
    this_names: frozenset[str] = frozenset()
    # parameters that stand for the receiver and never bind to a positional argument
    receiver_parameters: Callable[[object], frozenset[str]] = lambda function: frozenset()
    # value-carrying nodes whose own text is an access path (identifier, member chain)
    path_of: Callable[[Node, bytes], str | None] | None = None
    # base variable of an lvalue/receiver expression (a[i] -> a, a.b.c -> a)
    base_of: Callable[[Node, bytes], str | None] | None = None
    # extra named-argument binding for languages with labels (Swift, Kotlin, ...)
    bind_extra: Callable[[object, Node, object, dict[str, Node]], None] | None = None
    # (edge, by_key) -> callee function; defaults to an exact (file, name) lookup
    resolve_target: Callable[[CallEdge, dict], object | None] | None = None
    # names a function rebinds with a plain assignment (``p = v``); such a write is local
    plain_targets: Callable[[object], frozenset[str]] = lambda function: frozenset()
    # parameters passed by reference (C# out/ref, Swift inout, PHP &$p): rebinding is caller-visible
    reference_parameters: Callable[[object], frozenset[str]] = lambda function: frozenset()
    # wrappers that do not change which location an expression names (``&x``, ``(x)``, ``x!``)
    transparent_types: frozenset[str] = frozenset()
    # opt in to object-level tracking: methods summarize which receiver fields they read and write
    state_reads: bool = False
    # unqualified names that denote fields of the receiver inside this method (Java ``q`` for ``this.q``)
    implicit_fields: Callable[[object], frozenset[str]] = lambda function: frozenset()
    # call node -> True when it constructs a new object (its writes describe the result, not a receiver)
    # (call, caller function, functions by key) -> the constructor it runs, for calls the call graph does not resolve
    constructor_target: Callable[[Node, object, dict], object | None] = lambda call, function, by_key: None
    # constructor invocations that are not call nodes (C++ ``Box b(x);``): nodes standing in for a call
    constructor_nodes: Callable[[object], tuple[Node, ...]] = lambda function: ()
    # constructor call node -> the variable path that receives the new object (``b`` in ``Box b = new Box(x)``)
    constructed_variable: Callable[[Node, bytes], str | None] = lambda call, source: None
    # object literal expression (``Box { q: v }``, ``&Box{q: v}``) -> {field: value node}, else None
    object_fields: Callable[[Node, bytes], dict[str, Node] | None] = lambda node, source: None
    # call -> {field: argument node} for constructors with no body to summarize (Kotlin ``class Box(val q: String)``)
    constructor_fields: Callable[[Node, object], dict[str, Node]] = lambda call, function: {}
    # function -> {variable path: class name} from annotations, declarations, parameters and bound literals
    declared_types: Callable[[object], dict[str, str]] = lambda function: {}
    # object literal expression -> the class it builds (``Self`` and ``Box`` for ``Box { .. }``)
    object_type: Callable[[Node, bytes], str | None] = lambda node, source: None
    # sigil in front of implicit field names (Ruby ``@q`` is field ``q``)
    field_prefix: str = ""


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


@dataclass
class _Entry:
    call: Node
    target: object
    summary: ReturnSummary
    bindings: dict[str, Node]
    constructor: bool = False
    constructed: str | None = None


@dataclass(frozen=True)
class Step:
    """An alias event positioned among ordinary assignments."""

    start_byte: int
    binding: Binding | None = None
    entry_write: tuple | None = None


class Flow:
    """Per-language summary cache and call-effect factory."""

    def __init__(
        self,
        adapter: LanguageAdapter,
        by_key: dict[tuple[str, str], object],
        outgoing: dict[tuple[str, str], list[CallEdge]],
        models: dict[str, ClassModel],
    ) -> None:
        self.adapter = adapter
        self.by_key = by_key
        self.by_owner_and_name: dict[tuple[str, str], list[object]] = {}
        for (_file, qualified), function in by_key.items():
            parts = re.split(r"\.|::", qualified)
            if len(parts) >= 2:
                self.by_owner_and_name.setdefault((parts[-2], parts[-1]), []).append(function)
        self.outgoing = outgoing
        self.models = models
        self._summaries: dict[tuple[tuple[str, str], str], ReturnSummary | None] = {}
        self._active: set[tuple[tuple[str, str], str]] = set()
        self._provisional: dict[tuple[tuple[str, str], str], ReturnSummary | None] = {}
        self._hit: set[tuple[tuple[str, str], str]] = set()
        self._diverged: set[tuple[tuple[str, str], str]] = set()
        self._volatile = False
        self._effects: dict[tuple[tuple[str, str], str], "CallEffects"] = {}
        self._implicit: dict[tuple[str, str], frozenset[str]] = {}

    # -- public -----------------------------------------------------------------

    def effects(self, function, model: ClassModel) -> "CallEffects":
        key = (function.key, model.name)
        cached = self._effects.get(key)
        if cached is None:
            cached = CallEffects(self, function, model)
            self._effects[key] = cached
        return cached

    def summary(self, function, model: ClassModel) -> ReturnSummary | None:
        """Summary of one function. Recursion cycles are solved by iterating to a fixpoint.

        A call back into a function still being summarized sees its provisional summary
        (nothing flows at first). The cycle head recomputes until its summary stops changing;
        results computed against a provisional value are not cached. A cycle that does not
        converge, or exceeds the depth budget, keeps the conservative rule (``None``).
        """
        key = (function.key, model.name)
        if key in self._summaries:
            return self._summaries[key]
        if key in self._active:
            if key in self._diverged:
                return None
            self._volatile = True
            self._hit.add(key)
            return self._provisional.get(key) or self._bottom(function)
        if len(self._active) >= MAX_SUMMARY_DEPTH:
            return None
        self._active.add(key)
        saved, self._volatile = self._volatile, False
        try:
            with use_fx(None):
                result = self._compute(function, model)
                if key in self._hit:
                    self._hit.discard(key)
                    result = self._settle(function, model, key, result)
        finally:
            self._active.discard(key)
        self._effects.pop(key, None)
        if key in self._diverged:
            self._diverged.discard(key)
            result = None
            self._volatile = bool(self._hit)
        elif self._volatile and not self._hit:
            self._volatile = False
        if not self._volatile:
            self._summaries[key] = result
        self._provisional.pop(key, None)
        self._volatile = self._volatile or saved
        return result

    def _settle(self, function, model: ClassModel, key, result):
        for _ in range(MAX_FIXPOINT_ROUNDS):
            if result is None:
                return None
            self._provisional[key] = result
            self._effects.pop(key, None)
            self._hit.discard(key)
            again = self._compute(function, model)
            if again == result:
                return result
            result = again
        self._diverged.add(key)
        return None

    def _bottom(self, function) -> ReturnSummary:
        return ReturnSummary(False, frozenset(), state_aware=self.adapter.state_reads)

    def describe(self, function) -> dict:
        """JSON-friendly summaries for every taint class (validation and fixtures)."""
        return {
            name: (summary.to_dict() if (summary := self.summary(function, model)) is not None else None)
            for name, model in self.models.items()
        }

    def returned_sources(self, function) -> list[ReturnSummary]:
        """Summaries of resolved callees that hand a request source back to ``function``."""
        found: list[ReturnSummary] = []
        for model in self.models.values():
            for entry in self.effects(function, model).entries().values():
                if entry.summary.returns_source:
                    found.append(entry.summary)
        return found

    def returned_source_hops(self, function, source_file: str) -> tuple[dict, ...]:
        """Return a resolved call path to a helper that returns a request source."""
        pending = deque([(function, ())])
        seen = {function.key}
        while pending:
            current, hops = pending.popleft()
            for edge in self.outgoing.get(current.key, ()):
                target = self.by_key.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line or target.key in seen:
                    continue
                returns_source = any(
                    (summary := self.summary(target, model)) is not None
                    and summary.returns_source
                    and summary.source_file == source_file
                    for model in self.models.values()
                )
                if not returns_source:
                    continue
                next_hops = (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})
                if target.path == source_file:
                    return next_hops
                seen.add(target.key)
                pending.append((target, next_hops))
        return ()

    def transfer(self, function, call: Node, target, names: set[str], model: ClassModel) -> frozenset[str]:
        """Callee seed names (parameters and carried access paths) for one resolved call."""
        fx = self.effects(function, model)
        bindings = self.bind(function, call, target)
        seeds: set[str] = set()
        for parameter, argument in bindings.items():
            if fx.flows(argument, names):
                seeds.add(parameter)
            path = self._path(argument, function.source)
            if path:
                prefix = path + "."
                seeds.update(parameter + name[len(path):] for name in names if name.startswith(prefix))
        return frozenset(seeds)

    def bind(self, function, call: Node, target) -> dict[str, Node]:
        """Map callee parameter names to the caller's argument nodes for one call."""
        adapter = self.adapter
        # Native taint adapters predate the shared graph binder. Several flatten
        # named arguments into a positional list (notably C# and Swift), which can
        # move taint to the wrong parameter. Use exact graph bindings when every
        # argument is accounted for. For spreads, variadics, malformed arity, and
        # other uncertain shapes retain conservative propagation so a possible
        # security flow is not silently dropped.
        from aletheore.static_analysis.graph_dataflow_binding import bind_call

        exact = bind_call(adapter.language, function, call, target, adapter.call_parts)
        if exact.complete and not any(item.element for item in exact.bindings):
            bound = exact.exact()
            if exact.receiver is not None:
                parameter, receiver, _rule = exact.receiver
                if receiver is not None:
                    names = {parameter.name} if parameter is not None else adapter.this_names
                    for name in names:
                        bound.setdefault(name, receiver)
            if adapter.bind_extra is not None:
                adapter.bind_extra(function, call, target, bound)
            return bound

        positional, keywords = adapter.arguments(call, function.source)
        skip = adapter.receiver_parameters(target)
        parameters = [name for name in target.parameters if name not in skip]
        bound: dict[str, Node] = {}
        for index, parameter in enumerate(parameters):
            argument = keywords.get(parameter)
            if argument is None and index < len(positional):
                argument = positional[index]
            if argument is not None:
                bound[parameter] = argument
        if adapter.bind_extra is not None:
            adapter.bind_extra(function, call, target, bound)
        receiver = adapter.call_parts(call, function.source)[1]
        if receiver is not None:
            for name in skip | adapter.this_names:
                bound.setdefault(name, receiver)
        return bound

    # -- internals --------------------------------------------------------------

    def _path(self, node: Node, source: bytes) -> str | None:
        transparent = self.adapter.transparent_types
        while node.type in transparent and node.named_children:
            node = node.named_children[0]
        if self.adapter.path_of is not None:
            return self.adapter.path_of(node, source)
        text = _text(source, node)
        return compact_path(text) if is_path_text(text) else None

    def base(self, node: Node, source: bytes) -> str | None:
        if self.adapter.base_of is not None:
            return self.adapter.base_of(node, source)
        path = self._path(node, source)
        return path_root(path) if path else None

    def _compute(self, function, model: ClassModel) -> ReturnSummary | None:
        adapter = self.adapter
        returns = adapter.return_expressions(function)
        if returns is None or len(returns) > MAX_RETURN_EXPRESSIONS:
            return None
        source = function.source
        receivers = adapter.receiver_parameters(function)
        receiver_pattern = (
            re.compile(r"\b(?:" + "|".join(re.escape(name) for name in sorted(receivers)) + r")\b") if receivers else None
        )
        # an entry is a node, or ``(node, byte)`` when the value is read at a later position
        # than where the node sits (a Go bare return reads its named results at the return)
        returns = [item if isinstance(item, tuple) else (item, item.start_byte) for item in returns]
        if not adapter.state_reads:
            for expression, _at in returns:
                text = _text(source, expression)
                if adapter.state_pattern.search(text) or (receiver_pattern is not None and receiver_pattern.search(text)):
                    return None
        fx = self.effects(function, model)
        parameters = [
            name for name in function.parameters
            if name not in adapter.receiver_parameters(function) and name not in adapter.this_names
        ]
        returns_source = False
        source_line: int | None = None
        flowing: set[str] = set()
        sourced_returns: set[int] = set()
        object_fields: dict[str, tuple[set[str], bool]] = {}
        literal_returns: set[int] = set()
        for index, (expression, at) in enumerate(returns):
            literal = adapter.object_fields(expression, source)
            if literal is None:
                continue
            literal_returns.add(index)
            for field, value in literal.items():
                sources_, from_source_ = object_fields.setdefault(field, (set(), False))
                if self._returns_value(fx, model, value, model.names_at(function, set(), value.start_byte, fx)):
                    object_fields[field] = (sources_, True)
                for parameter in parameters:
                    if self._returns_value(fx, model, value, model.names_at(function, {parameter}, value.start_byte, fx)):
                        object_fields[field][0].add(parameter)
        for index, (expression, at) in enumerate(returns):
            if index in literal_returns:
                continue
            names = model.names_at(function, set(), at, fx)
            if self._returns_value(fx, model, expression, names):
                sourced_returns.add(index)
                returns_source = True
                source_line = source_line or expression.start_point[0] + 1
        for parameter in parameters:
            for index, (expression, at) in enumerate(returns):
                if index in sourced_returns or index in literal_returns:
                    continue
                names = model.names_at(function, {parameter}, at, fx)
                if self._returns_value(fx, model, expression, names):
                    flowing.add(parameter)
                    break
        writes = self._writes(function, model, fx, parameters)
        reads = self._reads(function, model, fx, returns) if adapter.state_reads else frozenset()
        clears = self._clears(function, model, fx, writes) if adapter.state_reads else ()
        if returns_source:
            source_line = source_line or function.line
        return ReturnSummary(
            reads=reads, state_aware=adapter.state_reads, clears=clears,
            fields=tuple(sorted(
                (field, frozenset(sources_), from_source_) for field, (sources_, from_source_) in object_fields.items()
            )),
            object_type=self._literal_type(function, returns, literal_returns),
            returns_source=returns_source,
            params=frozenset(flowing),
            source_file=function.path if returns_source else None,
            source_line=source_line if returns_source else None,
            writes=writes,
        )

    @staticmethod
    def _returns_value(fx: "CallEffects", model: ClassModel, expression: Node, names: set[str]) -> bool:
        if model.clean_return is not None and model.clean_return(expression, fx.function.source):
            return False
        return fx.flows(expression, names)

    def implicit(self, function) -> frozenset[str]:
        key = function.key
        cached = self._implicit.get(key)
        if cached is None:
            cached = self._implicit[key] = frozenset(self.adapter.implicit_fields(function))
        return cached

    _BRANCHING = (
        "if", "else", "elif", "for", "while", "do_", "switch", "case", "try", "catch", "except", "finally",
        "match", "when", "guard", "ternary", "conditional", "loop", "lambda", "closure", "rescue", "ensure",
        "unless", "until", "foreach", "defer", "go_statement", "select", "arrow",
    )

    def _unconditional(self, function, start_byte: int) -> bool:
        node = function.node.descendant_for_byte_range(start_byte, start_byte + 1)
        while node is not None and node != function.node:
            kind = node.type
            if any(kind == word or kind.startswith(word + "_") or kind.endswith("_" + word) or ("_" + word + "_") in kind
                   for word in self._BRANCHING):
                return False
            node = node.parent
        return True

    def _clears(self, function, model: ClassModel, fx: "CallEffects", writes) -> tuple[str, ...]:
        """State a method always overwrites with a clean value, so a caller can drop that taint."""
        adapter = self.adapter
        roots = set(function.parameters) | self._receiver_roots(function)
        implicit = self.implicit(function)
        candidates = {
            target for binding in adapter.bindings(function) if binding.strong for target in binding.targets
            if path_root(target) in roots
        } | set(implicit)
        if not candidates:
            return ()
        view = _UnconditionalView(fx, self, function)
        remaining = model.names_at(function, set(candidates), function.node.end_byte + 1, view)
        written = {target for target, _sources, _source in writes}
        state_root = self._state_root(function)
        cleared = []
        for name in sorted(candidates - remaining):
            target = f"{state_root}.{name.removeprefix(adapter.field_prefix)}" if name in implicit and state_root else name
            if target not in written and not any(w.startswith(target + ".") for w in written):
                cleared.append(target)
        return tuple(cleared)

    def _literal_type(self, function, returns, literal_returns) -> str | None:
        found = set()
        for index in literal_returns:
            name = self.adapter.object_type(returns[index][0], function.source)
            if name == "Self":
                owner = re.split(r"\.|::", function.name)
                name = owner[-2] if len(owner) >= 2 else None
            if name:
                found.add(name)
        return next(iter(found)) if len(found) == 1 else None

    def _receiver_roots(self, function) -> set[str]:
        adapter = self.adapter
        return set(adapter.this_names) | set(adapter.receiver_parameters(function))

    def _state_root(self, function) -> str | None:
        adapter = self.adapter
        explicit = sorted(adapter.receiver_parameters(function))
        if explicit:
            return explicit[0]
        implicit = sorted(adapter.this_names)
        return implicit[0] if implicit else None

    def _reads(self, function, model: ClassModel, fx: "CallEffects", returns: list) -> frozenset[str]:
        """Receiver fields (as ``.field`` keys, ``""`` for the object itself) the return value can carry."""
        adapter = self.adapter
        roots = self._receiver_roots(function)
        implicit = self.implicit(function)
        if not roots and not implicit:
            return frozenset()
        source = function.source
        found: set[str] = set()
        for expression, at in returns:
            candidates: dict[str, str] = {}  # key -> seed name inside the callee
            stack = [expression]
            while stack:
                node = stack.pop()
                if node.type in adapter.path_types or node.type in adapter.identifier_types:
                    path = self._path(node, source)
                    if path:
                        root = path_root(path)
                        if root in roots:
                            candidates[path[len(root):]] = path
                            if node.type in adapter.path_types:
                                continue
                        elif root in implicit:
                            candidates["." + path.removeprefix(adapter.field_prefix)] = path
                            if node.type in adapter.path_types:
                                continue
                stack.extend(node.named_children)
            for key, seed in candidates.items():
                if key in found:
                    continue
                names = model.names_at(function, {seed}, at, fx)
                if self._returns_value(fx, model, expression, names):
                    found.add(key)
        return frozenset(found)

    def _writes(self, function, model: ClassModel, fx: "CallEffects", parameters: list[str]):
        adapter = self.adapter
        implicit = self.implicit(function) if adapter.state_reads else frozenset()
        state_root = self._state_root(function) if implicit else None
        roots = set(function.parameters) | set(adapter.this_names) | set(adapter.receiver_parameters(function))
        collected: dict[str, tuple[set[str], bool]] = {}
        end = function.node.end_byte + 1
        rebound = adapter.plain_targets(function) - adapter.reference_parameters(function)
        sourced = model.names_at(function, set(), end, fx)
        for name in sourced:
            if path_root(name) in roots and name not in rebound:
                collected.setdefault(name, (set(), True))
            elif state_root is not None and path_root(name) in implicit and path_root(name) not in function.parameters:
                collected.setdefault(f"{state_root}.{name.removeprefix(adapter.field_prefix)}", (set(), True))
        for parameter in parameters:
            names = model.names_at(function, {parameter}, end, fx)
            for name in names:
                root = path_root(name)
                # A callee may write through a parameter (``target.value = v``).
                # Only a rebinding of the parameter itself is local; a nested
                # access path rooted at that parameter is caller-visible state.
                if root in roots and name != parameter and name not in rebound:
                    sources, from_source = collected.get(name, (set(), False))
                    collected[name] = (sources | {parameter}, from_source)
                elif state_root is not None and root in implicit and root not in function.parameters:
                    target = f"{state_root}.{name.removeprefix(adapter.field_prefix)}"
                    sources, from_source = collected.get(target, (set(), False))
                    collected[target] = (sources | {parameter}, from_source)
        return tuple(sorted(
            (name, frozenset(sources), from_source)
            for name, (sources, from_source) in collected.items()
        ))


def adapter_variable(effects: "CallEffects", entry: "_Entry") -> bool:
    return bool(effects.flow.adapter.constructed_variable(entry.call, effects.source))


class _UnconditionalView:
    """Effects restricted to steps that run on every path through the function."""

    def __init__(self, fx: "CallEffects", flow: "Flow", function) -> None:
        self._fx = fx
        self._steps = [step for step in fx.steps() if flow._unconditional(function, step.start_byte)]

    def steps(self) -> list:
        return self._steps

    def __getattr__(self, name: str):
        return getattr(self._fx, name)


class CallEffects:
    """Resolved-call summaries and alias events for one function and one class."""

    def __init__(self, flow: Flow, function, model: ClassModel) -> None:
        self.flow = flow
        self.function = function
        self.model = model
        self.source = function.source
        self._entries: dict[tuple[int, int], _Entry] | None = None
        self._steps: list | None = None
        self._field_ctors: set[tuple[int, int]] | None = None
        self._masked: dict[tuple[tuple[int, int], ...], bytes] = {}

    # -- resolved calls ---------------------------------------------------------

    def entries(self) -> dict[tuple[int, int], _Entry]:
        if self._entries is not None:
            return self._entries
        self._entries = {}
        flow = self.flow
        for edge in flow.outgoing.get(self.function.key, ()):
            resolver = flow.adapter.resolve_target
            target = resolver(edge, flow.by_key) if resolver is not None else flow.by_key.get((edge.callee_file, edge.callee))
            if target is None or target.line != edge.callee_line:
                continue
            call = flow.adapter.edge_call(self.function, edge)
            if call is None:
                continue
            summary = flow.summary(target, self.model)
            if summary is None:
                continue
            key = (call.start_byte, call.end_byte)
            if key in self._entries:
                # two edges on one call node are ambiguous: stay conservative
                del self._entries[key]
                self._entries[key] = None  # type: ignore[assignment]
                continue
            built = flow.adapter.constructor_target(call, self.function, flow.by_key) is target
            self._entries[key] = _Entry(
                call, target, summary, flow.bind(self.function, call, target),
                constructor=built,
                constructed=flow.adapter.constructed_variable(call, self.source) if built else None,
            )
        adapter = flow.adapter
        for call in (*self.function.calls, *adapter.constructor_nodes(self.function)):
            key = (call.start_byte, call.end_byte)
            if key in self._entries:
                continue
            target = adapter.constructor_target(call, self.function, flow.by_key)
            if target is None:
                continue
            summary = flow.summary(target, self.model)
            if summary is None:
                continue
            self._entries[key] = _Entry(
                call, target, summary, flow.bind(self.function, call, target),
                constructor=True, constructed=adapter.constructed_variable(call, self.source),
            )
        self._resolve_typed_receivers()
        self._entries = {key: value for key, value in self._entries.items() if value is not None}
        return self._entries

    def _resolve_typed_receivers(self) -> None:
        """Resolve ``b.m()`` when ``b`` was built by a constructor in this function (``b = Box(...)``)."""
        flow = self.flow
        adapter = flow.adapter
        types: dict[str, str] = dict(adapter.declared_types(self.function))
        for entry in self._entries.values():
            if entry is not None and not entry.constructor and entry.summary.object_type:
                variable = adapter.constructed_variable(entry.call, self.source)
                if variable:
                    types.setdefault(variable, entry.summary.object_type)
        for entry in self._entries.values():
            if entry is not None and entry.constructor and entry.constructed:
                owner = re.split(r"\.|::", entry.target.name)
                if len(owner) >= 2:
                    types[entry.constructed] = owner[-2]
        for entry in list(self._entries.values()):
            if entry is not None and not entry.constructor and "" in entry.summary.reads:
                # a fluent method returns the receiver, so the variable holding the result has the same class
                owner = re.split(r"\.|::", entry.target.name)
                variable = adapter.constructed_variable(entry.call, self.source)
                if variable and len(owner) >= 2:
                    types.setdefault(variable, owner[-2])
        if not types:
            return
        for call in self.function.calls:
            key = (call.start_byte, call.end_byte)
            if key in self._entries:
                continue
            name, receiver = adapter.call_parts(call, self.source)
            path = flow._path(receiver, self.source) if receiver is not None else None
            owner = types.get(path or "")
            if not name or owner is None:
                continue
            matches = flow.by_owner_and_name.get((owner, name), [])
            if len(matches) != 1:
                continue
            summary = flow.summary(matches[0], self.model)
            if summary is not None:
                self._entries[key] = _Entry(call, matches[0], summary, flow.bind(self.function, call, matches[0]))

    # -- flow queries -----------------------------------------------------------

    def flows(self, node: Node, names: set[str]) -> bool:
        """Whether ``node`` evaluates to a tainted value given the tainted ``names``."""
        model = self.model
        entries = self.entries()
        masked_ranges: list[tuple[int, int]] = []
        called: list[_Entry] = []
        stack = [node]
        while stack:
            current = stack.pop()
            key = (current.start_byte, current.end_byte)
            entry = entries.get(key)
            if entry is not None and current.type == entry.call.type:
                masked_ranges.append(key)
                called.append(entry)
                continue
            if key in self.field_constructors():
                masked_ranges.append(key)  # the new object's fields are tracked on the receiving variable
                continue
            if model.clean(current, self.source):
                masked_ranges.append(key)
                continue
            stack.extend(current.named_children)
        source = self._mask(masked_ranges) if masked_ranges else self.source
        if model.is_source(node, source) or model.contains(node, source, names):
            return True
        if self._path_hit(node, source, names):
            return True
        for entry in called:
            summary = entry.summary
            if entry.constructor:
                if entry.constructed is not None:
                    continue  # the object's fields are tracked on the receiving variable
                if any(
                    from_source or any(
                        (argument := entry.bindings.get(parameter)) is not None and self.flows(argument, names)
                        for parameter in sources
                    )
                    for _target, sources, from_source in summary.writes
                ):
                    return True
                continue
            if summary.fields and not summary.params and not summary.returns_source and adapter_variable(self, entry):
                continue  # the returned object's fields are tracked on the receiving variable
            if summary.returns_source:
                return True
            receiver = self.flow.adapter.call_parts(entry.call, self.source)[1]
            if receiver is not None and self._receiver_flows(receiver, summary, names):
                return True
            if receiver is None and summary.state_aware and summary.reads and self._own_state_flows(summary, names):
                return True
            for parameter in summary.params:
                argument = entry.bindings.get(parameter)
                if argument is not None and self.flows(argument, names):
                    return True
        return False

    def field_constructors(self) -> set[tuple[int, int]]:
        if self._field_ctors is None:
            adapter = self.flow.adapter
            self._field_ctors = {
                (call.start_byte, call.end_byte) for call in self.function.calls
                if adapter.constructor_fields(call, self.function)
                and adapter.constructed_variable(call, self.source)
            }
        return self._field_ctors

    def _unresolved_call_reads(self, member: Node, source: bytes, names: set[str]) -> bool:
        """``a.b.method(...)`` with an unresolved method may read any field stored under ``a.b``."""
        adapter = self.flow.adapter
        calls = {(item.start_byte, item.end_byte) for item in self.function.calls}
        entries = self.entries()
        for call in (member.parent, member):
            if call is None or (call.start_byte, call.end_byte) not in calls or (call.start_byte, call.end_byte) in entries:
                continue
            receiver = adapter.call_parts(call, source)[1]
            if receiver is None or (call is member.parent and receiver.start_byte != member.start_byte):
                continue
            path = self.flow._path(receiver, source)
            if path and any(name == path or name.startswith(path + ".") or path.startswith(name + ".") for name in names):
                return True
        return False

    def _caller_targets(self, entry: _Entry, target: str) -> list[tuple[str, None]]:
        """Caller-side names for a callee path rooted at a parameter or the receiver."""
        flow = self.flow
        adapter = flow.adapter
        root = path_root(target)
        suffix = target[len(root):]
        state_roots = set(adapter.this_names) | set(adapter.receiver_parameters(entry.target))
        if root in state_roots and entry.constructed is not None:
            return [(entry.constructed + suffix, None)]
        argument = entry.bindings.get(root)
        if argument is not None:
            path = flow._path(argument, self.source)
            if path is not None:
                return [(path + suffix, None)]
            temporary = any(
                call.start_byte == argument.start_byte and call.end_byte == argument.end_byte
                for call in self.function.calls
            )
            base = None if temporary else flow.base(argument, self.source)
            if base:
                return [(base, None)]
            if root in state_roots and "" in entry.summary.reads:
                # a fluent call on a temporary hands the object back: it lives in the variable receiving the result
                variable = adapter.constructed_variable(entry.call, self.source)
                if variable:
                    return [(variable + suffix, None)]
            return []
        if root in state_roots and adapter.call_parts(entry.call, self.source)[1] is None:
            # an unqualified call inside the class acts on the caller's own object
            caller_root = flow._state_root(self.function)
            if caller_root is None:
                return []
            found = [(caller_root + suffix, None)]
            head = suffix[1:].split(".", 1)[0] if suffix.startswith(".") else ""
            prefix = adapter.field_prefix
            if head and prefix + head in flow.implicit(self.function):
                found.append((prefix + suffix[1:], None))
            return found
        return []

    def _receiver_flows(self, receiver: Node, summary: ReturnSummary, names: set[str]) -> bool:
        """Whether a tainted receiver can hand taint back through this call."""
        if not summary.state_aware or "" in summary.reads:
            # without field summaries a tainted receiver object may hand back state the summary cannot see
            return self.flows(receiver, names)
        if not summary.reads:
            return False
        model = self.model
        if model.is_source(receiver, self.source) or model.contains(receiver, self.source, names):
            return True  # the whole object is tainted
        path = self.flow._path(receiver, self.source)
        if path is None:
            return self.flows(receiver, names)
        return self._reads_hit(path, summary.reads, names)

    @staticmethod
    def _reads_hit(path: str, reads: frozenset[str], names: set[str]) -> bool:
        for key in reads:
            target = path + key
            for name in names:
                if name == target or name.startswith(target + ".") or target.startswith(name + "."):
                    return True
        return False

    def _own_state_flows(self, summary: ReturnSummary, names: set[str]) -> bool:
        """An unqualified call reads the caller's own fields (``this.q`` or bare ``q``)."""
        flow = self.flow
        root = flow._state_root(self.function)
        if root is None:
            return False
        if "" in summary.reads and (root in names or any(name.startswith(root + ".") for name in names)):
            return True
        if self._reads_hit(root, summary.reads, names):
            return True
        implicit = flow.implicit(self.function)
        prefix = flow.adapter.field_prefix
        return any(
            key.startswith(".") and prefix + key[1:].split(".", 1)[0] in implicit
            and any(name == prefix + key[1:] or name.startswith(prefix + key[1:] + ".") for name in names)
            for key in summary.reads
        )

    def _mask(self, ranges: list[tuple[int, int]]) -> bytes:
        key = tuple(sorted(set(ranges)))
        cached = self._masked.get(key)
        if cached is None:
            buffer = bytearray(self.source)
            for start, end in key:
                buffer[start:end] = b" " * (end - start)
            cached = bytes(buffer)
            if len(self._masked) < 256:
                self._masked[key] = cached
        return cached

    def _path_hit(self, node: Node, source: bytes, names: set[str]) -> bool:
        paths = [name for name in names if "." in name or name.startswith("@")]
        bases = {path_root(name) for name in paths}
        if not paths:
            return False
        adapter = self.flow.adapter
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type in adapter.path_types:
                text = self.flow._path(current, source)
                if text:
                    for name in paths:
                        if text == name or text.startswith(name + "."):
                            return True
                    if self._unresolved_call_reads(current, source, names):
                        return True
                    stack.extend(child for child in current.named_children if child.type in adapter.path_types)
                    continue
            elif current.type in adapter.identifier_types and _text(source, current) in bases:
                parent = current.parent
                is_base = parent is not None and parent.type in adapter.path_types and parent.start_byte == current.start_byte
                if not is_base:
                    return True
            stack.extend(current.named_children)
        return False

    # -- ordered alias events ---------------------------------------------------

    def steps(self) -> list:
        """Ordinary assignments merged with alias events by source position."""
        if self._steps is not None:
            return self._steps
        function, flow = self.function, self.flow
        adapter = flow.adapter
        events: list[Step] = [Step(binding.start_byte, binding=binding) for binding in adapter.bindings(function)]
        resolved_calls = self.entries()
        for call in function.calls:
            name, receiver = adapter.call_parts(call, self.source)
            if receiver is None or name not in adapter.mutators:
                continue
            if (call.start_byte, call.end_byte) in resolved_calls:
                continue  # a resolved user method is described by its own summary
            base = flow.base(receiver, self.source)
            if not base:
                continue
            positional, keywords = adapter.arguments(call, self.source)
            values = tuple([*positional, *keywords.values()])
            if values:
                path = flow._path(receiver, self.source)
                events.append(Step(call.start_byte, binding=Binding(
                    call.start_byte, (path or base,), values,
                )))
        for entry in self.entries().values():
            if not entry.summary.fields or entry.constructor:
                continue
            variable = adapter.constructed_variable(entry.call, self.source)
            if not variable:
                continue
            for field, sources, from_source in entry.summary.fields:
                values = tuple(entry.bindings[name] for name in sources if name in entry.bindings)
                events.append(Step(entry.call.start_byte, binding=Binding(
                    entry.call.start_byte, (f"{variable}.{field}",), values, always=from_source, strong=True,
                )))
        for call in function.calls:
            fields = adapter.constructor_fields(call, function)
            variable = adapter.constructed_variable(call, self.source) if fields else None
            if variable:
                for field, argument in fields.items():
                    events.append(Step(call.start_byte, binding=Binding(
                        call.start_byte, (f"{variable}.{field}",), (argument,), strong=True,
                    )))
        for entry in self.entries().values():
            for target in entry.summary.clears:
                for caller_target, _value_nodes in self._caller_targets(entry, target):
                    events.append(Step(entry.call.start_byte, binding=Binding(
                        entry.call.start_byte, (caller_target,), (), strong=True,
                    )))
            for target, sources, from_source in entry.summary.writes:
                values = tuple(entry.bindings[name] for name in sources if name in entry.bindings)
                if not (values or from_source):
                    continue
                for caller_target, _value_nodes in self._caller_targets(entry, target):
                    events.append(Step(entry.call.start_byte, binding=Binding(
                        entry.call.start_byte, (caller_target,), values, always=from_source,
                    )))
        merged = [*self.function.assignments, *events]
        merged.sort(key=lambda item: item.start_byte)
        self._steps = merged
        return merged

    def apply(self, step, names: set[str]) -> bool:
        """Apply an alias event; return True when ``step`` was one (so loops can skip it)."""
        if not isinstance(step, Step):
            return False
        binding = step.binding
        if binding is None:
            return True
        flowing = binding.always or any(self.flows(value, names) for value in binding.values)
        if flowing:
            names.update(binding.targets)
        elif binding.strong:
            for target in binding.targets:
                names.discard(target)
                prefix = target + "."
                for name in [name for name in names if name.startswith(prefix)]:
                    names.discard(name)
        return True


# -- helpers the language modules call -----------------------------------------


def fx_steps(function, fx: CallEffects | None):
    return function.assignments if fx is None else fx.steps()


_CONDITIONAL_WRITE_NODES = frozenset({
    "if_statement", "if_expression", "if", "unless", "elif_clause", "else_clause", "elsif",
    "else_if_clause", "switch_statement", "switch_expression", "switch_case", "case_clause", "case",
    "match_statement", "match_expression", "when_expression", "conditional_expression", "ternary_expression",
    "for_statement", "for_in_statement", "enhanced_for_statement", "foreach_statement", "while_statement",
    "while_expression", "loop_expression", "try_statement", "catch_clause", "except_clause", "rescue",
    "rescue_modifier", "finally_clause", "select_statement",
})


def conditional_write_may_skip(node: Node, function_node: Node) -> bool:
    """Whether a write can be skipped on another path reaching its function sink."""
    parent = node.parent
    while parent is not None and parent != function_node:
        if parent.type in _CONDITIONAL_WRITE_NODES:
            return True
        parent = parent.parent
    return False


def fx_event(step, names: set[str], fx: CallEffects | None) -> bool:
    """True when ``step`` was an alias event applied to ``names`` (caller should ``continue``)."""
    return fx is not None and fx.apply(step, names)


def fx_flows(
    fx: CallEffects | None,
    node: Node,
    source: bytes,
    names: set[str],
    is_source: Callable[[Node, bytes], bool],
    contains: Callable[[Node, bytes, set[str]], bool],
) -> bool:
    if fx is None:
        return is_source(node, source) or contains(node, source, names)
    return fx.flows(node, names)


_ACTIVE: ContextVar["CallEffects | None"] = ContextVar("graph_taint_active_effects", default=None)


@contextmanager
def use_fx(fx: "CallEffects | None"):
    """Make sink helpers that call ``contains`` see helper returns for one taint class."""
    token = _ACTIVE.set(fx)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def fx_contains(base: Callable[[Node, bytes, set[str]], bool]) -> Callable[[Node, bytes, set[str]], bool]:
    """Wrap a language ``contains`` helper so an active effects context extends it."""

    def contains(node: Node, source: bytes, names: set[str]) -> bool:
        fx = _ACTIVE.get()
        if fx is not None and fx.source is source:
            return fx.flows(node, names)
        return base(node, source, names)

    contains.__name__ = getattr(base, "__name__", "contains")
    contains.base = base  # type: ignore[attr-defined]
    return contains
