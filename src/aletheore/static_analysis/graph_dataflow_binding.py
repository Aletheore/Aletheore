"""Exact argument-to-parameter binding for one resolved call, in all 13 graph languages.

``Flow.bind`` (graph_taint_flow) maps parameter *names* to argument nodes by position and keyword. That is the
right over-approximation for taint candidates, but it is not evidence: a parameter the adapter could not name (a
destructured ``{a}`` in JavaScript, a tuple pattern in Rust) shifts every later position, ``f(*args)`` binds the
splat to the first parameter, a C# ``name:`` argument is read as positional, and nothing says which arguments were
left over or which parameters fell back to their default.

This module reads the callee's parameter list and the call's argument list as written and returns one
``ArgBinding`` per parameter, each with the rule that produced it (``positional``, ``keyword``, ``label``,
``receiver``, ``variadic``, ``trailing_lambda`` ...) and a status:

``exact``    the argument provably initializes that parameter for this call;
``default``  no argument is passed, the parameter takes its declared default (no data flows from the call);
``unknown``  the binding cannot be read from the source: a spread or splat argument, an arity or label mismatch,
             a keyword the callee does not declare, a multi-value call feeding several parameters.

An ``unknown`` binding is never guessed. Consumers (the guard facts, the CLI) treat it as "no evidence".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tree_sitter import Node

# extractor group (graph_taint_return_export._LANGUAGES key) -> languages it covers
GROUPS: dict[str, tuple[str, ...]] = {
    "python": ("python",),
    "javascript": ("javascript", "typescript"),
    "java": ("java",),
    "kotlin": ("kotlin",),
    "csharp": ("csharp",),
    "go": ("go",),
    "php": ("php",),
    "ruby": ("ruby",),
    "rust": ("rust",),
    "swift": ("swift",),
    "c_cpp": ("c", "cpp"),
}
LANGUAGES: tuple[str, ...] = tuple(sorted(language for languages in GROUPS.values() for language in languages))

_WRAPPERS = {"parenthesized_expression", "argument", "value_argument", "await_expression", "await"}


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _children_text(node: Node, source: bytes) -> list[str]:
    return [_text(source, child).strip() for child in node.children]


@dataclass(frozen=True)
class Param:
    """One declared parameter, in declaration order."""

    name: str
    index: int                 # position among the callee's declared parameters, receiver excluded
    kind: str                  # positional | positional_only | keyword_only | variadic | keyword_variadic | block | receiver
    node: Node | None = None
    has_default: bool = False
    label: str | None = None   # Swift external label ("_" when unlabelled); the keyword a named argument uses elsewhere
    by_reference: bool = False
    destructured: bool = False

    @property
    def line(self) -> int:
        return self.node.start_point[0] + 1 if self.node is not None else 0

    @property
    def col(self) -> int:
        return self.node.start_point[1] if self.node is not None else 0


@dataclass(frozen=True)
class Arg:
    """One argument as written at the call site."""

    node: Node                 # the value expression
    index: int                 # position in the argument list as written
    label: str | None = None   # keyword / named-argument / Swift label
    spread: str | None = None  # positional | keyword | block (``&blk``) | None
    by_reference: bool = False
    trailing_lambda: bool = False
    block: bool = False        # Ruby ``do ... end`` / ``{ ... }`` block attached to the call


@dataclass(frozen=True)
class ArgBinding:
    param: Param
    arg: Arg | None
    rule: str
    status: str                # exact | default | unknown
    reason: str = ""
    element: bool = False      # the argument is one element of a variadic parameter


@dataclass
class CallBinding:
    bindings: list[ArgBinding] = field(default_factory=list)
    receiver: tuple[Param | None, Node | None, str] | None = None  # (receiver parameter, receiver node, rule)
    leftover: list[tuple[Arg, str]] = field(default_factory=list)  # arguments no parameter receives
    params_readable: bool = True
    reasons: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """Every passed argument is accounted for and no binding is unknown."""
        return self.params_readable and not self.leftover and all(item.status != "unknown" for item in self.bindings)

    def exact(self) -> dict[str, Node]:
        """Parameter name -> argument node, for exact bindings only (a variadic parameter keeps its first element)."""
        found: dict[str, Node] = {}
        for item in self.bindings:
            if item.status == "exact" and item.arg is not None:
                found.setdefault(item.param.name, item.arg.node)
        return found


# ---------------------------------------------------------------------------------------------- parameter readers


def _python_params(function) -> list[Param] | None:
    node = function.node
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    source = function.source
    found: list[Param] = []
    keyword_only = False
    receiver_skipped = False
    receiver = _python_has_receiver(node, source)
    for child in params.named_children:
        kind, has_default, name_node = "positional", False, child
        if child.type == "comment":
            continue
        if child.type == "keyword_separator":
            keyword_only = True
            continue
        if child.type == "positional_separator":
            found = [Param(p.name, p.index, "positional_only" if p.kind == "positional" else p.kind, p.node, p.has_default, p.label)
                     for p in found]
            continue
        inner = child
        if child.type in {"default_parameter", "typed_default_parameter"}:
            has_default = True
            inner = child.child_by_field_name("name") or child
        elif child.type == "typed_parameter":
            inner = next(iter(child.named_children), child)
        if inner.type == "list_splat_pattern":
            kind, keyword_only = "variadic", True
            name_node = next(iter(inner.named_children), inner)
        elif inner.type == "dictionary_splat_pattern":
            kind = "keyword_variadic"
            name_node = next(iter(inner.named_children), inner)
        elif inner.type == "identifier":
            name_node = inner
            if keyword_only:
                kind = "keyword_only"
        else:
            return None  # a construct the binder does not read (tuple parameters in old grammars)
        name = _text(source, name_node)
        if receiver and not receiver_skipped and kind == "positional" and not found:
            receiver_skipped = True
            found.append(Param(name, -1, "receiver", child))
            continue
        found.append(Param(name, len([p for p in found if p.kind != "receiver"]), kind, child, has_default, name))
    return found


def _python_has_receiver(node: Node, source: bytes) -> bool:
    owner = node.parent
    decorators: list[str] = []
    if owner is not None and owner.type == "decorated_definition":
        decorators = [_text(source, item).lstrip("@").strip() for item in owner.named_children if item.type == "decorator"]
        owner = owner.parent
    if any(item.split("(", 1)[0].rsplit(".", 1)[-1] == "staticmethod" for item in decorators):
        return False
    return owner is not None and owner.type == "block" and owner.parent is not None and owner.parent.type == "class_definition"


def _js_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        single = node.child_by_field_name("parameter")
        if single is None:
            return []
        return [Param(_text(source, single), 0, "positional", single, label=_text(source, single))]
    found: list[Param] = []
    for child in params.named_children:
        if child.type in {"comment", "decorator"}:
            continue
        pattern, has_default, kind = child, False, "positional"
        if child.type in {"required_parameter", "optional_parameter"}:
            pattern = child.child_by_field_name("pattern") or (child.named_children[0] if child.named_children else child)
            has_default = child.type == "optional_parameter" or child.child_by_field_name("value") is not None
        if pattern.type == "this":
            found.append(Param("this", -1, "receiver", child))
            continue
        if pattern.type == "assignment_pattern":
            has_default = True
            pattern = pattern.child_by_field_name("left") or pattern
        if pattern.type == "rest_pattern":
            kind = "variadic"
            pattern = next(iter(pattern.named_children), pattern)
        destructured = pattern.type in {"object_pattern", "array_pattern"}
        name = _text(source, pattern) if not destructured else _text(source, pattern).replace("\n", " ")
        found.append(Param(name, len([p for p in found if p.kind != "receiver"]), kind, child, has_default,
                           None if destructured else name, destructured=destructured))
    return found


def _java_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    found: list[Param] = []
    for child in params.named_children:
        if child.type == "receiver_parameter":
            found.append(Param("this", -1, "receiver", child))
            continue
        if child.type == "formal_parameter":
            name = child.child_by_field_name("name")
            if name is None:
                return None
            found.append(Param(_text(source, name), len([p for p in found if p.kind != "receiver"]), "positional", child))
        elif child.type == "spread_parameter":
            declarator = next((item for item in child.named_children if item.type == "variable_declarator"), None)
            name = declarator.child_by_field_name("name") if declarator is not None else None
            if name is None:
                return None
            found.append(Param(_text(source, name), len([p for p in found if p.kind != "receiver"]), "variadic", child))
        elif child.type in {"line_comment", "block_comment"}:
            continue
        else:
            return None
    return found


def _kotlin_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = next((child for child in node.children if child.type == "function_value_parameters"), None)
    if params is None:
        return []
    found: list[Param] = []
    pending_modifiers: list[str] = []
    for child in params.children:
        if child.type == "parameter_modifiers":
            pending_modifiers.extend(_children_text(child, source))
            continue
        if child.type == "parameter":
            ident = next((item for item in child.children if item.type in {"identifier", "simple_identifier"}), None)
            if ident is None:
                return None
            inline = [_text(source, item).strip() for item in child.children if item.type == "parameter_modifiers"]
            modifiers = " ".join(pending_modifiers + inline)
            pending_modifiers = []
            kind = "variadic" if re.search(r"\bvararg\b", modifiers) else "positional"
            name = _text(source, ident)
            found.append(Param(name, len(found), kind, child, False, name))
            continue
        if child.type == "=" and found:
            last = found[-1]
            found[-1] = Param(last.name, last.index, last.kind, last.node, True, last.label)
        elif child.type not in {"(", ")", ",", "line_comment", "multiline_comment", "comment"} and child.is_named:
            # a default value expression follows "=" as a sibling
            continue
    return found


def _csharp_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        params = next((child for child in node.named_children if child.type == "parameter_list"), None)
    if params is None:
        return []
    found: list[Param] = []
    children = list(params.children)
    for at, child in enumerate(children):
        if not child.is_named or child.type in {"comment", "attribute_list", "params"}:
            continue
        if child.type == "identifier" and at and children[at - 1].type.endswith("_type"):
            continue  # the name of a bare ``params T[] name`` array, read with its type below
        if child.type != "parameter":
            following = children[at + 1] if at + 1 < len(children) else None
            if (at and children[at - 1].type == "params" and following is not None
                    and following.type == "identifier"):
                # this grammar lays ``params T[] name`` out flat in the list: the variadic array parameter
                label = _text(source, following)
                found.append(Param(label, len([p for p in found if p.kind != "receiver"]), "variadic", child, False,
                                   label))
                continue
            return None
        name = child.child_by_field_name("name")
        if name is None:
            return None
        modifiers = {
            _text(source, item).strip() for item in child.children
            if item.type in {"modifier", "parameter_modifier", "params", "this", "ref", "out", "in", "scoped"}
            or _text(source, item).strip() in {"params", "this", "ref", "out", "in"}
        }
        has_default = any(item.type == "equals_value_clause" for item in child.children) or any(
            item.type == "=" for item in child.children)
        if "this" in modifiers and not found:
            found.append(Param(_text(source, name), -1, "receiver", child, by_reference=bool(modifiers & {"ref", "in"})))
            continue
        kind = "variadic" if "params" in modifiers else "positional"
        label = _text(source, name)
        found.append(Param(label, len([p for p in found if p.kind != "receiver"]), kind, child, has_default, label,
                           by_reference=bool(modifiers & {"ref", "out", "in"})))
    return found


def _go_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    found: list[Param] = []
    for child in params.named_children:
        if child.type == "comment":
            continue
        if child.type not in {"parameter_declaration", "variadic_parameter_declaration"}:
            return None
        kind = "variadic" if child.type == "variadic_parameter_declaration" else "positional"
        names = child.children_by_field_name("name")
        if not names:
            found.append(Param("_", len(found), kind, child))
            continue
        for name in names:
            found.append(Param(_text(source, name), len(found), kind, name))
    return found


def _go_receiver(function) -> Param | None:
    receiver = function.node.child_by_field_name("receiver")
    if receiver is None:
        return None
    for item in receiver.named_children:
        if item.type == "parameter_declaration":
            name = item.child_by_field_name("name")
            return Param(_text(function.source, name) if name is not None else "_", -1, "receiver", item)
    return None


def _php_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    found: list[Param] = []
    for child in params.named_children:
        if child.type == "comment":
            continue
        if child.type not in {"simple_parameter", "variadic_parameter", "property_promotion_parameter"}:
            return None
        name = child.child_by_field_name("name")
        if name is None:
            return None
        label = _text(source, name).lstrip("$")
        kind = "variadic" if child.type == "variadic_parameter" else "positional"
        has_default = child.child_by_field_name("default_value") is not None
        by_reference = child.child_by_field_name("reference_modifier") is not None or any(
            item.type == "reference_modifier" for item in child.children)
        found.append(Param(label, len(found), kind, child, has_default, label, by_reference))
    return found


def _ruby_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    found: list[Param] = []
    kinds = {
        "identifier": "positional", "optional_parameter": "positional", "splat_parameter": "variadic",
        "keyword_parameter": "keyword_only", "hash_splat_parameter": "keyword_variadic", "block_parameter": "block",
        "destructured_parameter": "positional", "forward_parameter": "variadic", "hash_splat_nil": "keyword_variadic",
    }
    for child in params.named_children:
        if child.type == "comment":
            continue
        if child.type not in kinds:
            return None
        kind = kinds[child.type]
        if child.type == "identifier":
            name_node = child
        else:
            name_node = child.child_by_field_name("name") or next(
                (item for item in child.named_children if item.type == "identifier"), None)
        if child.type in {"forward_parameter", "hash_splat_nil"}:
            name = _text(source, child)
        elif name_node is None:
            name = "*" if kind == "variadic" else "**" if kind == "keyword_variadic" else "&" if kind == "block" else _text(source, child)
        else:
            name = _text(source, name_node).lstrip("*&")
        has_default = child.type == "optional_parameter" or (
            child.type == "keyword_parameter" and child.child_by_field_name("value") is not None)
        found.append(Param(name, len(found), kind, child, has_default, name if kind == "keyword_only" else None,
                           destructured=child.type == "destructured_parameter"))
    return found


def _rust_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    found: list[Param] = []
    for child in params.named_children:
        if child.type in {"line_comment", "block_comment", "attribute_item"}:
            continue
        if child.type == "self_parameter":
            found.append(Param("self", -1, "receiver", child, by_reference="&" in _text(source, child)))
            continue
        if child.type == "variadic_parameter":
            found.append(Param("...", len([p for p in found if p.kind != "receiver"]), "variadic", child))
            continue
        if child.type != "parameter":
            return None
        pattern = child.child_by_field_name("pattern")
        if pattern is None:
            return None
        inner = pattern
        while inner.type in {"mut_pattern", "ref_pattern", "reference_pattern"} and inner.named_children:
            inner = inner.named_children[-1]
        destructured = inner.type != "identifier"
        found.append(Param(_text(source, inner if not destructured else pattern),
                           len([p for p in found if p.kind != "receiver"]), "positional", child,
                           destructured=destructured))
    return found


def _swift_params(function) -> list[Param] | None:
    node, source = function.node, function.source
    found: list[Param] = []
    pending_default = False
    for child in node.children:
        if child.type == "parameter":
            name = child.child_by_field_name("name")
            if name is None:
                return None
            external = child.child_by_field_name("external_name")
            internal = _text(source, name)
            label = _text(source, external) if external is not None else internal
            text = _text(source, child)
            kind = "variadic" if text.rstrip().endswith("...") else "positional"
            found.append(Param(internal, len(found), kind, child, False, label,
                               by_reference=bool(re.search(r"\binout\b", text))))
            pending_default = True
            continue
        if child.type == "=" and pending_default and found:
            last = found[-1]
            found[-1] = Param(last.name, last.index, last.kind, last.node, True, last.label, last.by_reference)
        if child.type in {")", "->", "function_body", "throws"}:
            pending_default = False
    return found


def _c_params(function) -> list[Param] | None:
    from aletheore.static_analysis.graph_taint_c_cpp import _function_declarator

    node, source = function.node, function.source
    declarator = _function_declarator(node)
    params = declarator.child_by_field_name("parameters") if declarator is not None else None
    if params is None:
        return []
    found: list[Param] = []
    children = [child for child in params.named_children if child.type != "comment"]
    if len(children) == 1 and children[0].type == "parameter_declaration" and _text(source, children[0]).strip() == "void":
        return []
    for child in children:
        if child.type == "variadic_parameter" or _text(source, child).strip() == "...":
            found.append(Param("...", len(found), "variadic", child))
            continue
        if child.type not in {"parameter_declaration", "optional_parameter_declaration", "variadic_parameter_declaration"}:
            return None
        inner = child.child_by_field_name("declarator")
        by_reference = False
        while inner is not None and inner.type in {
            "pointer_declarator", "reference_declarator", "array_declarator", "abstract_reference_declarator",
            "abstract_pointer_declarator", "parenthesized_declarator", "function_declarator",
        }:
            by_reference = by_reference or inner.type in {"reference_declarator", "abstract_reference_declarator"}
            nxt = inner.child_by_field_name("declarator")
            if nxt is None:
                nxt = next((item for item in inner.named_children if item.type in {"identifier", "field_identifier"} or
                            item.type.endswith("declarator")), None)
            inner = nxt
        name = _text(source, inner) if inner is not None and inner.type in {"identifier", "field_identifier"} else "_"
        kind = "variadic" if child.type == "variadic_parameter_declaration" else "positional"
        found.append(Param(name, len(found), kind, child, child.type == "optional_parameter_declaration",
                           by_reference=by_reference))
    return found


_PARAMS = {
    "python": _python_params, "javascript": _js_params, "java": _java_params, "kotlin": _kotlin_params,
    "csharp": _csharp_params, "go": _go_params, "php": _php_params, "ruby": _ruby_params, "rust": _rust_params,
    "swift": _swift_params, "c_cpp": _c_params,
}


def implicit_constructor_params(group: str, node: Node, source: bytes) -> list[Param] | None:
    """The parameters of a constructor the language writes for a type with no constructor body: a Kotlin primary
    constructor, a Rust tuple struct, a Swift struct's memberwise initializer. ``None`` when the type has none."""
    if group == "kotlin" and node.type == "class_declaration":
        primary = next((child for child in node.children if child.type == "primary_constructor"), None)
        holder = next((child for child in primary.children if child.type == "class_parameters"), None) if primary else None
        if holder is None:
            return None
        found: list[Param] = []
        for child in holder.named_children:
            if child.type != "class_parameter":
                continue
            ident = next((item for item in child.children if item.type in {"identifier", "simple_identifier"}), None)
            if ident is None:
                return None
            name = _text(source, ident)
            vararg = any("vararg" in _text(source, item) for item in child.children if item.type in {"modifiers", "parameter_modifiers"})
            found.append(Param(name, len(found), "variadic" if vararg else "positional", child,
                               any(item.type == "=" for item in child.children), name))
        return found
    if group == "rust" and node.type == "struct_item":
        body = node.child_by_field_name("body")
        if body is None or body.type != "ordered_field_declaration_list":
            return None
        types = [child for child in body.named_children if child.type not in {"visibility_modifier", "attribute_item", "line_comment", "block_comment"}]
        return [Param(str(index), index, "positional", item) for index, item in enumerate(types)]
    if group == "swift" and node.type == "class_declaration" and node.children and _text(source, node.children[0]) == "struct":
        body = node.child_by_field_name("body")
        if body is None:
            return None
        found = []
        for child in body.named_children:
            if child.type in {"init_declaration"} or (child.type == "function_declaration" and _text(source, child.child_by_field_name("name")) == "init"):
                return None  # a written initializer replaces the memberwise one
            if child.type != "property_declaration" or child.child_by_field_name("computed_value") is not None:
                continue
            modifiers = " ".join(_text(source, item) for item in child.children if item.type == "modifiers")
            if re.search(r"\b(static|class|lazy)\b", modifiers):
                continue
            binding = next((item for item in child.children if item.type == "value_binding_pattern"), None)
            pattern = child.child_by_field_name("name")
            ident = pattern.child_by_field_name("bound_identifier") if pattern is not None else None
            if binding is None or ident is None:
                return None
            has_value = child.child_by_field_name("value") is not None
            if _text(source, binding).strip() == "let" and has_value:
                continue  # a constant with a value is not a memberwise parameter
            name = _text(source, ident)
            annotation = next((item for item in child.children if item.type == "type_annotation"), None)
            optional_var = (_text(source, binding).strip() == "var" and annotation is not None
                            and _text(source, annotation).rstrip().endswith(("?", "!")))
            # an optional `var` defaults to nil in the memberwise initializer
            found.append(Param(name, len(found), "positional", child, has_value or optional_var, name))
        return found
    return None


def parameter_specs(group: str, function) -> list[Param] | None:
    """The callee's declared parameters in order (receiver first when there is one), ``None`` when unreadable."""
    try:
        found = _PARAMS[group](function)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None
    if found is None:
        return None
    if group == "go":
        receiver = _go_receiver(function)
        if receiver is not None:
            found = [receiver, *found]
    return found


# ----------------------------------------------------------------------------------------------- argument readers


def _python_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    if arguments is None:
        return []
    if arguments.type == "generator_expression":
        return [Arg(arguments, 0)]
    found: list[Arg] = []
    for index, child in enumerate(item for item in arguments.named_children if item.type != "comment"):
        if child.type == "keyword_argument":
            name, value = child.child_by_field_name("name"), child.child_by_field_name("value")
            found.append(Arg(value if value is not None else child, index, _text(source, name)))
        elif child.type == "list_splat":
            found.append(Arg(next(iter(child.named_children), child), index, spread="positional"))
        elif child.type == "dictionary_splat":
            found.append(Arg(next(iter(child.named_children), child), index, spread="keyword"))
        else:
            found.append(Arg(child, index))
    return found


def _js_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    if arguments is None:
        return []
    if arguments.type == "template_string":
        return [Arg(arguments, 0, spread="template")]
    found: list[Arg] = []
    for index, child in enumerate(item for item in arguments.named_children if item.type != "comment"):
        if child.type == "spread_element":
            found.append(Arg(next(iter(child.named_children), child), index, spread="positional"))
        else:
            found.append(Arg(child, index))
    return found


def _list_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    if arguments is None:
        arguments = next((child for child in call.named_children if child.type in {"argument_list", "arguments"}), None)
    if arguments is None:
        return []
    return [Arg(child, index) for index, child in enumerate(
        item for item in arguments.named_children if item.type not in {"comment", "line_comment", "block_comment"})]


def _kotlin_args(call: Node, source: bytes) -> list[Arg]:
    found: list[Arg] = []
    outer_lambdas: list[Node] = []
    parent = call.parent
    if (parent is not None and parent.type == "call_expression" and parent.named_children
            and parent.named_children[0] == call):
        # `f(x) { ... }` parses as call(call(f, (x)), lambda): the trailing lambda belongs to the inner call
        outer_lambdas = [item for item in parent.named_children[1:] if item.type in {"annotated_lambda", "lambda_literal"}]
    first = call.named_children[0] if call.named_children else None
    if first is not None and first.type == "call_expression" and any(
            item.type in {"annotated_lambda", "lambda_literal"} for item in call.named_children[1:]):
        outer_lambdas = [item for item in call.named_children[1:] if item.type in {"annotated_lambda", "lambda_literal"}]
        call = first
    suffix = next((item for item in call.named_children if item.type == "call_suffix"), None)
    holder = suffix if suffix is not None else call
    values = holder.child_by_field_name("arguments") or next(
        (item for item in holder.named_children if item.type == "value_arguments"), None)
    index = 0
    for argument in (values.named_children if values is not None else ()):
        if argument.type != "value_argument":
            continue
        named = [item for item in argument.named_children]
        tokens = [item.type for item in argument.children]
        label = None
        if "=" in tokens and len(named) >= 2 and named[0].type in {"identifier", "simple_identifier", "value_argument_label"}:
            label = _text(source, named[0]).strip()
        value = named[-1] if named else argument
        found.append(Arg(value, index, label, spread="positional" if "*" in tokens else None))
        index += 1
    lambdas = [item for item in holder.named_children if item.type in {"annotated_lambda", "lambda_literal"}]
    for item in [*lambdas, *outer_lambdas]:
        found.append(Arg(item, index, trailing_lambda=True))
        index += 1
    return found


def _csharp_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    if arguments is None:
        arguments = next((child for child in call.named_children if child.type == "argument_list"), None)
    found: list[Arg] = []
    for index, argument in enumerate(item for item in (arguments.named_children if arguments is not None else ())
                                     if item.type != "comment"):
        if argument.type != "argument":
            found.append(Arg(argument, index))
            continue
        label = None
        name_colon = argument.child_by_field_name("name") or next(
            (item for item in argument.named_children if item.type == "name_colon"), None)
        if name_colon is not None:
            label = _text(source, name_colon).rstrip(":").strip()
        texts = _children_text(argument, source)
        value = argument.child_by_field_name("expression") or (argument.named_children[-1] if argument.named_children else argument)
        found.append(Arg(value, index, label, by_reference=any(item in {"ref", "out", "in"} for item in texts)))
    return found


def _go_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    found: list[Arg] = []
    for index, child in enumerate(item for item in (arguments.named_children if arguments is not None else ())
                                  if item.type != "comment"):
        if child.type == "variadic_argument":
            found.append(Arg(next(iter(child.named_children), child), index, spread="positional"))
        else:
            found.append(Arg(child, index))
    return found


def _php_args(call: Node, source: bytes) -> list[Arg]:
    args = call.child_by_field_name("arguments") or next(
        (child for child in call.named_children if child.type == "arguments"), None)
    found: list[Arg] = []
    for index, argument in enumerate(item for item in (args.named_children if args is not None else ()) if item.type != "comment"):
        if argument.type == "variadic_placeholder":
            found.append(Arg(argument, index, spread="placeholder"))
            continue
        if argument.type != "argument":
            found.append(Arg(argument, index))
            continue
        name = argument.child_by_field_name("name")
        spread = "positional" if any(item.type in {"variadic_unpacking", "..."} for item in argument.children) else None
        value_children = [item for item in argument.named_children if item is not name and item.type not in {"variadic_unpacking"}]
        unpack = next((item for item in argument.named_children if item.type == "variadic_unpacking"), None)
        value = (next(iter(unpack.named_children), unpack) if unpack is not None else
                 value_children[-1] if value_children else argument)
        found.append(Arg(value, index, _text(source, name) if name is not None else None, spread,
                         by_reference=any(item.type == "reference_modifier" for item in argument.children)))
    return found


def _ruby_args(call: Node, source: bytes) -> list[Arg]:
    arguments = call.child_by_field_name("arguments")
    found: list[Arg] = []
    index = 0
    for child in (arguments.named_children if arguments is not None else ()):
        if child.type == "comment":
            continue
        if child.type == "pair":
            key, value = child.child_by_field_name("key"), child.child_by_field_name("value")
            label = _text(source, key).strip().rstrip(":").lstrip(":").strip("\"'") if key is not None else None
            if key is not None and key.type in {"hash_key_symbol", "simple_symbol", "string"} or _text(source, child).find(":") > 0:
                found.append(Arg(value if value is not None else child, index, label))
            else:
                found.append(Arg(child, index, spread="hash"))
        elif child.type == "splat_argument":
            found.append(Arg(next(iter(child.named_children), child), index, spread="positional"))
        elif child.type == "hash_splat_argument":
            found.append(Arg(next(iter(child.named_children), child), index, spread="keyword"))
        elif child.type == "block_argument":
            found.append(Arg(next(iter(child.named_children), child), index, spread="block", block=True))
        elif child.type == "forward_argument":
            found.append(Arg(child, index, spread="positional"))
        else:
            found.append(Arg(child, index))
        index += 1
    block = call.child_by_field_name("block")
    if block is not None:
        found.append(Arg(block, index, block=True))
    return found


def _swift_args(call: Node, source: bytes) -> list[Arg]:
    suffix = next((item for item in call.named_children if item.type == "call_suffix"), None)
    if suffix is None:
        return []
    found: list[Arg] = []
    values = next((item for item in suffix.named_children if item.type == "value_arguments"), None)
    index = 0
    for argument in (values.named_children if values is not None else ()):
        if argument.type != "value_argument":
            continue
        value = argument.child_by_field_name("value")
        label_node = argument.child_by_field_name("name")
        label = _text(source, label_node).strip().rstrip(":").strip() if label_node is not None else None
        if value is None:
            value = argument.named_children[-1] if argument.named_children else argument
        found.append(Arg(value, index, label, by_reference=_text(source, value).lstrip().startswith("&")))
        index += 1
    for item in suffix.named_children:
        if item.type in {"lambda_literal", "annotated_lambda"}:
            found.append(Arg(item, index, trailing_lambda=True))
            index += 1
    return found


def _c_args(call: Node, source: bytes) -> list[Arg]:
    from aletheore.static_analysis.graph_taint_c_cpp import _c_arguments

    positional, _keywords = _c_arguments(call, source)
    return [Arg(item, index) for index, item in enumerate(positional) if item is not None]


_ARGS = {
    "python": _python_args, "javascript": _js_args, "java": _list_args, "kotlin": _kotlin_args,
    "csharp": _csharp_args, "go": _go_args, "php": _php_args, "ruby": _ruby_args, "rust": _list_args,
    "swift": _swift_args, "c_cpp": _c_args,
}


def argument_specs(group: str, call: Node, source: bytes) -> list[Arg]:
    return _ARGS[group](call, source)


# -------------------------------------------------------------------------------------------------------- binding

_KEYWORD_GROUPS = {"python", "kotlin", "csharp", "php", "ruby"}
_IMPLICIT_THIS = {"javascript": "this", "java": "this", "kotlin": "this", "csharp": "this", "php": "this", "ruby": "self",
                  "swift": "self", "c_cpp": "this"}
_CONSTRUCTOR_TYPES = {"new_expression", "object_creation_expression", "constructor_invocation"}


def _unwrap(node: Node | None) -> Node | None:
    while node is not None and node.type in _WRAPPERS and len(node.named_children) == 1:
        node = node.named_children[0]
    return node


def _is_multi_value_call(group: str, arg: Arg) -> bool:
    node = _unwrap(arg.node)
    return group == "go" and node is not None and node.type == "call_expression"


def bind_call(group: str, caller, call: Node, target, call_parts=None, params: list[Param] | None = None) -> CallBinding:
    """Bind the arguments written at ``call`` (inside ``caller``) to the parameters of ``target``."""
    result = CallBinding()
    if params is None:
        params = parameter_specs(group, target)
    if params is None:
        result.params_readable = False
        result.reasons.append("the callee's parameter list uses a construct the binder does not read")
        return result
    source = caller.source
    args = argument_specs(group, call, source)
    receiver_param = next((p for p in params if p.kind == "receiver"), None)
    declared = [p for p in params if p.kind != "receiver"]
    receiver_node = call_parts(call, source)[1] if call_parts is not None else None
    # the receiver: an explicit self/cls/Go receiver/Rust self/C# `this` parameter, or the language's implicit this
    if receiver_param is not None:
        if receiver_node is not None:
            result.receiver = (receiver_param, receiver_node, "receiver")
        elif group in {"python", "rust"} and args and not _is_constructor(group, call, target):
            # unbound call through the type: `Class.method(obj, x)`, `Type::method(obj, x)`
            first = args[0]
            if first.spread is None and first.label is None:
                result.receiver = (receiver_param, first.node, "explicit_receiver")
                args = args[1:]
        elif group == "csharp" and args:
            # an extension method called as a static method: `Ext.Method(obj, x)`
            first = args[0]
            if first.label is None:
                result.receiver = (receiver_param, first.node, "explicit_receiver")
                args = args[1:]
    elif (receiver_node is not None and group in _IMPLICIT_THIS and not _is_constructor(group, call, target)
          and not _is_type_reference(receiver_node, target, source)):
        result.receiver = (None, receiver_node, "implicit_this")

    if group == "swift":
        _bind_swift(result, declared, args)
    else:
        _bind_general(group, result, declared, args)
    return result


_STATIC_WORDS = re.compile(r"\b(static|class\s+func)\b")


def _is_type_reference(receiver: Node, target, source: bytes) -> bool:
    """``Util.clean(x)``, ``Self::f()``, ``static::f()``: the qualifier names a type, so no object becomes ``this``."""
    text = _text(source, receiver).strip()
    if text in {"Self", "static"}:
        return True
    name = getattr(target, "name", "").replace("::", ".")
    owner = name.rsplit(".", 2)[-2] if "." in name else ""
    last = text.replace("::", ".").rsplit(".", 1)[-1]
    if owner and last == owner:
        return True
    node = getattr(target, "node", None)
    if node is None:
        return False
    body = node.child_by_field_name("body")
    header = getattr(target, "source", b"")[node.start_byte:(body.start_byte if body is not None else node.end_byte)]
    return bool(_STATIC_WORDS.search(header.decode("utf-8", errors="replace")))


def _is_constructor(group: str, call: Node, target) -> bool:
    if call.type in _CONSTRUCTOR_TYPES:
        return True
    name = getattr(target, "name", "")
    last = name.replace("::", ".").rsplit(".", 1)[-1].split("/", 1)[0]
    owner = name.replace("::", ".").rsplit(".", 2)[-2] if "." in name.replace("::", ".") else ""
    return last in {"__init__", "constructor", "init", "<init>", "__construct", "initialize"} or (owner and last == owner)


def _bind_general(group: str, result: CallBinding, declared: list[Param], args: list[Arg]) -> None:
    bound: dict[int, ArgBinding] = {}
    by_label = {p.label or p.name: p for p in declared if p.kind not in {"variadic", "keyword_variadic", "block"}}
    keyword_rest = next((p for p in declared if p.kind == "keyword_variadic"), None)
    block_param = next((p for p in declared if p.kind == "block"), None)
    variadic = next((p for p in declared if p.kind == "variadic"), None)
    positional_slots = [p for p in declared if p.kind in {"positional", "positional_only"}]
    spread_from: int | None = None  # position where a spread made the rest unknowable
    keyword_spread = False
    position = 0
    variadic_elements: list[ArgBinding] = []
    trailing = [a for a in args if a.trailing_lambda]
    if group == "go" and len(args) == 1 and len(positional_slots) + (1 if variadic else 0) > 1 and _is_multi_value_call(group, args[0]):
        for param in declared:
            bound[param.index] = ArgBinding(param, args[0], "multi_value", "unknown",
                                            "a multi-value call result feeds several parameters")
        result.bindings = [bound[p.index] for p in declared]
        return
    for arg in args:
        if arg.trailing_lambda:
            continue
        if arg.block:
            if block_param is not None:
                bound[block_param.index] = ArgBinding(block_param, arg, "block", "exact")
            else:
                result.leftover.append((arg, "a block passed to a method that declares no block parameter (reached only by yield)"))
            continue
        if arg.label is not None and group in _KEYWORD_GROUPS | {"swift"}:
            param = by_label.get(arg.label)
            if group == "ruby" and param is not None and param.kind != "keyword_only":
                param = None  # a `key: v` pair only binds a keyword parameter; otherwise it is a trailing hash
            if param is None or param.kind == "positional_only":
                if keyword_rest is not None:
                    bound.setdefault(keyword_rest.index, ArgBinding(keyword_rest, arg, "keyword_rest", "exact", element=True))
                elif group == "ruby":
                    target = positional_slots[position] if position < len(positional_slots) else variadic
                    if target is not None:
                        bound.setdefault(target.index, ArgBinding(target, arg, "trailing_hash", "exact", element=True))
                        if target is not variadic:
                            position += 1
                    else:
                        result.leftover.append((arg, f"no parameter named {arg.label!r}"))
                else:
                    result.leftover.append((arg, f"no parameter named {arg.label!r}"))
                continue
            if param.index in bound:
                result.leftover.append((arg, f"parameter {param.name!r} is already bound"))
                continue
            bound[param.index] = ArgBinding(param, arg, "keyword", "exact")
            if group in {"csharp", "kotlin"} and position < len(positional_slots) and positional_slots[position] is param:
                position += 1  # a named argument in its own position lets positional ones follow it
            continue
        if arg.spread == "keyword":
            keyword_spread = True
            continue
        if arg.spread in {"template", "placeholder", "hash"}:
            result.leftover.append((arg, {"template": "a tagged template passes its strings and values separately",
                                          "placeholder": "a first-class callable placeholder passes no value",
                                          "hash": "a hash argument whose keys are not plain symbols"}[arg.spread]))
            spread_from = position if spread_from is None else spread_from
            continue
        if arg.spread == "positional":
            if spread_from is None and position >= len(positional_slots) and variadic is not None and (
                    group != "go" or not variadic_elements):
                # the remaining elements land in the variadic parameter (Go `xs...`, Kotlin `*arr`, Python `*rest`)
                rule = "spread_into_variadic"
                status = "exact" if group in {"go", "kotlin", "javascript", "php", "python", "ruby", "java", "csharp"} else "unknown"
                item = ArgBinding(variadic, arg, rule, status, "" if status == "exact" else "a spread into a variadic parameter")
                bound.setdefault(variadic.index, item)
                variadic_elements.append(item)
                continue
            spread_from = position if spread_from is None else spread_from
            result.leftover.append((arg, "a spread argument: which parameter receives each element is not static"))
            continue
        if spread_from is not None:
            result.leftover.append((arg, "follows a spread argument, so its position is not static"))
            continue
        if position < len(positional_slots):
            param = positional_slots[position]
            if param.index in bound:
                result.leftover.append((arg, f"parameter {param.name!r} is already bound by name"))
            else:
                bound[param.index] = ArgBinding(param, arg, "positional", "exact")
            position += 1
            continue
        if variadic is not None:
            item = ArgBinding(variadic, arg, "variadic", "exact", element=True)
            variadic_elements.append(item)
            bound.setdefault(variadic.index, item)
            continue
        result.leftover.append((arg, "more arguments than declared parameters"))
    for arg in trailing:
        last = declared[-1] if declared else None
        if last is not None and last.index not in bound:
            bound[last.index] = ArgBinding(last, arg, "trailing_lambda", "exact")
        else:
            result.leftover.append((arg, "a trailing lambda with no free last parameter"))
    bindings: list[ArgBinding] = []
    for param in declared:
        if param.index in bound:
            item = bound[param.index]
            if item.param.kind == "variadic" and len(variadic_elements) > 1:
                # several values share the parameter: each is one element of it, a spread included
                bindings.extend(ArgBinding(element.param, element.arg, element.rule, element.status, element.reason,
                                           element=True) for element in variadic_elements)
            else:
                bindings.append(item)
            continue
        if spread_from is not None and param.kind in {"positional", "positional_only", "variadic"} and (
            param.kind == "variadic" or positional_slots.index(param) >= spread_from
        ):
            bindings.append(ArgBinding(param, None, "spread", "unknown",
                                       "a spread argument may supply this parameter; the element is not static"))
        elif keyword_spread and param.kind in {"positional", "keyword_only", "keyword_variadic"}:
            bindings.append(ArgBinding(param, None, "keyword_spread", "unknown",
                                       "a keyword spread may supply this parameter; its keys are not static"))
        elif param.kind in {"variadic", "keyword_variadic", "block"}:
            bindings.append(ArgBinding(param, None, "empty", "default", "no argument reaches this parameter"))
        elif param.has_default:
            bindings.append(ArgBinding(param, None, "default", "default", "the call leaves this parameter at its default"))
        elif param.kind == "keyword_only" and group == "ruby" and keyword_spread:
            bindings.append(ArgBinding(param, None, "keyword_spread", "unknown", "a keyword spread may supply it"))
        else:
            bindings.append(ArgBinding(param, None, "missing", "unknown",
                                       "no argument binds this parameter: the arity does not match the callee"))
    result.bindings = bindings


def _bind_swift(result: CallBinding, declared: list[Param], args: list[Arg]) -> None:
    """Swift arguments bind in declaration order; each label must match the parameter's external label."""
    bindings: list[ArgBinding] = []
    trailing = [a for a in args if a.trailing_lambda]
    pending = [a for a in args if not a.trailing_lambda]
    # trailing closures fill the last parameters, defaulted or not (`f(x) { }`, `g { } onError: { }`)
    closure_slots = {id(param) for param in declared[len(declared) - len(trailing):]} if trailing else set()
    position = 0
    for param in declared:
        if id(param) in closure_slots and trailing and position >= len(pending):
            bindings.append(ArgBinding(param, trailing.pop(0), "trailing_lambda", "exact"))
            continue
        if param.kind == "variadic":
            elements = []
            while position < len(pending) and (not elements or pending[position].label is None):
                if not elements and (pending[position].label or "_") != (param.label or "_"):
                    break
                elements.append(pending[position])
                position += 1
            if elements:
                bindings.extend(ArgBinding(param, element, "variadic", "exact", element=True) for element in elements)
            else:
                bindings.append(ArgBinding(param, None, "empty", "default", "no argument reaches this parameter"))
            continue
        if position < len(pending):
            arg = pending[position]
            if (arg.label or "_") == (param.label or "_"):
                bindings.append(ArgBinding(param, arg, "label" if arg.label else "positional", "exact"))
                position += 1
                continue
        if param.has_default:
            bindings.append(ArgBinding(param, None, "default", "default", "the call leaves this parameter at its default"))
        elif trailing and param is declared[-1]:
            bindings.append(ArgBinding(param, trailing.pop(0), "trailing_lambda", "exact"))
        else:
            bindings.append(ArgBinding(param, None, "label_mismatch", "unknown",
                                       "the argument labels at the call do not match this parameter"))
    for arg in pending[position:]:
        result.leftover.append((arg, "more arguments than declared parameters, or a label that matches none"))
    for arg in trailing:
        result.leftover.append((arg, "a trailing closure with no free last parameter"))
    result.bindings = bindings


def exact_parameter_map(group: str, caller, call: Node, target, call_parts=None,
                        this_names: frozenset[str] | set[str] = frozenset()) -> dict[str, Node]:
    """Parameter name -> argument node for the bindings that are exact, and nothing else.

    This is what guard facts use to carry a check across a call: a parameter fed by a spread, a keyword splat, a
    variadic element or an arity mismatch inherits nothing, so an uncertain binding can only leave a finding open.
    """
    try:
        result = bind_call(group, caller, call, target, call_parts)
    except Exception:  # noqa: BLE001 - an unreadable call binds nothing
        return {}
    if not result.params_readable:
        return {}
    found: dict[str, Node] = {}
    for item in result.bindings:
        if item.status == "exact" and item.arg is not None and not item.element:
            found[item.param.name] = item.arg.node
    if result.receiver is not None:
        param, node, _rule = result.receiver
        if node is not None:
            for name in ({param.name} if param is not None else set(this_names)):
                found.setdefault(name, node)
    return found
