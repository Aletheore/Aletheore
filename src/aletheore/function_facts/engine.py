"""The shared extraction walk: one pass over a file's syntax tree, driven by a LanguageSpec.

The walk is iterative (a deeply nested file cannot overflow the Python stack) and visits nodes in source order.
Functions nested inside a function get their own entry, and their calls are not counted for the outer one."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from tree_sitter import Node, Parser

from .conditions import ACCESS_NODES, CASE_NODES, CONDITION_NODES, accesses_of, condition_of, condition_sha
from .context import call_context, call_mode, is_async
from .cut import cut_text, digest, one_line, shown
from .members import body_of, member_name, member_nodes, runs_on_load
from .dynamic import is_dynamic
from .errors import DISCARDED, error_nodes, errors_of, raised
from .forms import COMMENTS, Forms
from .implicit import implicit_returns
from .model import MODULE, Call, Condition, ErrorFact, FieldAccess, FileFacts, FunctionFacts, Guard, Raise, Ret, Setting
from .names import name_by_place
from .passed_in import DYNAMIC, held_by
from .redact import redact_args, redact_made, redact_text
from .settings import SETTING_NODES, collect_settings, credential_made, sets_something
from .statements import facts_of, statement_nodes
from .spec import LanguageSpec
from .work import allow, spend

# Bump when what the extractors record changes: stored facts are keyed by file content, so without this an upgraded
# scanner would keep serving the old facts for every file that did not change.
EXTRACTOR_VERSION = "16"

# What a card shows by default; the store keeps four times as many so that a long function (a 700-line `main`) can still
# surface the call or branch a question asks about: the card picks the lines that match the question when it must cut.
SHOW_CALLS = 40
SHOW_GUARDS = 30
SHOW_RETURNS = 10
SHOW_RAISES = 10
SHOW_FIELDS = 30
MAX_CALLS = SHOW_CALLS * 4
MAX_GUARDS = SHOW_GUARDS * 4
MAX_RETURNS = SHOW_RETURNS * 4
MAX_RAISES = SHOW_RAISES * 4
MAX_FIELDS = SHOW_FIELDS * 4
MAX_SETTINGS = 160
MAX_CONDITIONS = 120
MAX_ACCESSES = 120
MAX_ERRORS = 120
TEXT_CAP = 160
CONDITION_CAP = 160

# Node types that only wrap a list of statements: a guard's exit statement may sit inside one.
_STMT_LISTS = frozenset({"statement_list", "statements", "control_structure_body", "then", "body_statement", "block", "compound_statement", "statement_block", "declaration_list"})
_BODY_TYPES = _STMT_LISTS
_CATCH_PREFIX = {"except_clause": "except", "except_group_clause": "except", "rescue": "rescue"}
_ARG_WRAPPERS = frozenset({"argument", "value_argument"})
_STRINGS = frozenset({"string", "string_literal", "template_string", "interpreted_string_literal", "raw_string_literal", "encapsed_string", "line_string_literal"})

_MESSAGE_KW = re.compile(r"\b(?:detail|message|msg|reason|error)\s*=\s*([^,)]+)")
_NAME_TAIL = re.compile(r"[A-Za-z_$][\w$]*$")
_PARSERS: dict[int, Parser] = {}


def _parser(language) -> Parser:
    key = id(language)
    if key not in _PARSERS:
        _PARSERS[key] = Parser(language)
    return _PARSERS[key]


def text_of(node: Node | None, src: bytes, cap: int = TEXT_CAP) -> str:
    if node is None:
        return ""
    raw = " ".join(src[node.start_byte:node.end_byte].decode("utf-8", errors="replace").split())
    return raw if len(raw) <= cap else raw[: cap - 1] + "…"


def status_of(spec: LanguageSpec, text: str) -> str | None:
    m = spec.status_literals.search(text)
    if m is not None:
        found = next((g for g in m.groups() if g), None)
        if found:
            return found
    for pattern, code in spec.status_helpers:
        if pattern.search(text):
            return code
    return None


@dataclass
class _Collector:
    node: Node
    qual: str
    forms: Forms
    class_scope: bool = False
    dynamic: bool = False
    shared: dict = field(default_factory=dict)           # what `call_context` works out once for each file
    calls: list[tuple[tuple[int, int], Call]] = field(default_factory=list)
    guards: list[Guard] = field(default_factory=list)
    returns: list[Ret] = field(default_factory=list)
    raises: list[Raise] = field(default_factory=list)
    fields: list[FieldAccess] = field(default_factory=list)
    settings: list[Setting] = field(default_factory=list)
    more_settings: int = 0
    conditions: list[Condition] = field(default_factory=list)
    accesses: list[FieldAccess] = field(default_factory=list)
    errors: list[ErrorFact] = field(default_factory=list)
    taken: set[int] = field(default_factory=set)         # ids of nodes already counted as deleted
    written: set[int] = field(default_factory=set)       # ids of nodes already counted as field writes
    seen_fields: set[tuple[str, str]] = field(default_factory=set)


def _call_parts(node: Node, spec: LanguageSpec, src: bytes) -> tuple[str, tuple[int, int], Node | None] | None:
    if spec.call_parts is not None:
        return spec.call_parts(node, src)
    callee = node.child_by_field_name("function") or node.child_by_field_name("constructor")
    if callee is None:
        return None
    return text_of(callee, src, 120), callee.end_point, node.child_by_field_name("arguments")


def _first_string(args: Node | None, src: bytes) -> str | None:
    if args is None:
        return None
    for child in args.named_children:
        if child.type in _ARG_WRAPPERS and child.named_children:
            child = child.named_children[0]
        if child.type in _STRINGS:
            return text_of(child, src, 120).strip("\"'`")
        if child.type == "keyword_argument":
            continue
        break
    return None


def _kind(node: Node, spec: LanguageSpec, src: bytes) -> str | None:
    """"return", "raise" or "jump" (continue, break) for a statement that leaves, else None."""
    if spec.stmt_kind is not None:
        k = spec.stmt_kind(node, src)
        if k:
            return k
    t = node.type
    if t in spec.return_nodes:
        return "return"
    if t in spec.raise_nodes:
        return "raise"
    if t in spec.exit_nodes:
        return "jump"
    return None


def _matches(node: Node, pattern, spec: LanguageSpec, src: bytes) -> bool:
    return pattern is not None and node.type in spec.response_types and bool(pattern.match(text_of(node, src, 400)))


def _is_exit(node: Node, spec: LanguageSpec, src: bytes) -> bool:
    return _kind(node, spec, src) is not None or _matches(node, spec.response_stmt, spec, src) or _matches(node, spec.exit_call, spec, src)


def _exit_in(block: Node | None, spec: LanguageSpec, src: bytes) -> Node | None:
    """The statement that leaves: the block itself when it is one statement, else its first exiting direct child
    (looking inside plain statement lists, never into nested branches)."""
    if block is None:
        return None
    if _is_exit(block, spec, src):
        return block
    for child in block.named_children:
        if _is_exit(child, spec, src):
            return child
        if child.type == "expression_statement" and child.named_children and _is_exit(child.named_children[0], spec, src):
            return child.named_children[0]
        if child.type in _STMT_LISTS:
            found = _exit_in(child, spec, src)
            if found is not None:
                return found
    return None


def _raise_parts(node: Node, spec: LanguageSpec, src: bytes, forms: Forms) -> Raise:
    expr = next((c for c in node.named_children if not c.type.endswith("_keyword")), None)
    if node.type == "call":                                        # Ruby: the first child is the word `raise`
        expr = node.child_by_field_name("arguments")
    args_after: Node | None = None
    if expr is not None and expr.type == "argument_list":          # Ruby: raise Foo, "message"
        args_after, expr = expr, (expr.named_children[0] if expr.named_children else None)
    exc, message = "", None
    if expr is not None:
        parts = _call_parts(expr, spec, src) if expr.type in spec.call_nodes else None
        if parts is not None:
            exc, message = parts[0][:80], _first_string(parts[2], src)
            if message is None and parts[2] is not None:
                kw = _MESSAGE_KW.search(text_of(parts[2], src, 400))
                if kw:
                    message = kw.group(1).strip().strip("\"'`")[:120]       # a constant's name until constants.py folds it
        else:
            exc = text_of(expr, src, 80)
    if args_after is not None and len(args_after.named_children) > 1:
        message = _first_string_node(args_after.named_children[1], src) or message
    exc = exc.removeprefix("new ").strip()
    if node.type == "call":
        said = _first_string_node(expr, src) if expr is not None else None
        exc, message = ("RuntimeError", said) if said is not None else (exc.removesuffix(".new"), message)
    return Raise(node.start_point[0] + 1, exc, message, status_of(spec, text_of(node, src, 400)), forms.sha(node))


def _first_string_node(node: Node, src: bytes) -> str | None:
    return text_of(node, src, 120).strip("\"'`") if node.type in _STRINGS else None


def _local_name(node: Node, spec: LanguageSpec, src: bytes) -> str:
    return spec.function_name(node, src).replace("::", ".") or name_by_place(node, spec, src)


_DECORATORS = frozenset({"decorator", "attribute_item"})


def _decorator_nodes(node: Node, spec: LanguageSpec) -> list[Node]:
    if spec.decorator_nodes is not None:
        return spec.decorator_nodes(node)
    found = [c for c in node.children if c.type in _DECORATORS]
    prev = node.prev_sibling
    while prev is not None and (prev.type in _DECORATORS or prev.type in COMMENTS):
        if prev.type in _DECORATORS:
            found.insert(0, prev)
        prev = prev.prev_sibling
    return found


def _signature(node: Node, spec: LanguageSpec, src: bytes, decorators: list[Node], forms: Forms) -> tuple[str, str]:
    """(the whole signature, a hash of it without its formatting)."""
    body = body_of(node)
    end = body.start_byte if body is not None else node.end_byte
    raw, spans, at = b"", [], node.start_byte
    for d in sorted((d for d in decorators if node.start_byte <= d.start_byte and d.end_byte <= end), key=lambda d: d.start_byte):
        raw += src[at:d.start_byte] + b" "
        spans.append((at, d.start_byte))
        at = d.end_byte
    raw += src[at:end]
    return one_line(raw).rstrip(": "), forms.sha(*spans, (at, end))


def _receiver(node: Node) -> Node | None:
    for name in ("object", "value", "operand", "expression", "argument", "target"):
        r = node.child_by_field_name(name)
        if r is not None:
            return r
    return node.children[0] if node.children else None


def _field_target(node: Node, spec: LanguageSpec, src: bytes) -> str | None:
    """`self.x` / `this.x` (any depth of the receiver chain) as text, or None when the receiver is not self."""
    if spec.field_target is not None:
        return spec.field_target(node, src)
    if node.type not in spec.field_nodes:
        return None
    obj = _receiver(node)
    if obj is None:
        return None
    if text_of(obj, src, 40) in spec.self_names:
        return text_of(node, src, 80)
    return text_of(node, src, 80) if _field_target(obj, spec, src) is not None else None


def _is_callee(node: Node, spec: LanguageSpec) -> bool:
    parent = node.parent
    if parent is None or parent.type not in spec.call_nodes:
        return False
    fn = parent.child_by_field_name("function")
    if fn is not None:
        return fn == node
    if parent.child_by_field_name("name") is not None or parent.child_by_field_name("method") is not None:
        return False          # the callee is object + name, so the object is a receiver, not the callee
    return bool(parent.named_children) and parent.named_children[0] == node


def _inner_of_longer_field(node: Node, spec: LanguageSpec) -> bool:
    """`self.a` inside `self.a.b` (a field read, not a method call): only the longest chain is recorded."""
    parent = node.parent
    return parent is not None and parent.type in spec.field_nodes and _receiver(parent) == node and not _is_callee(parent, spec)


def parse(path: str, source: bytes, spec: LanguageSpec) -> Node:
    return _parser(spec.language_for(path)).parse(source).root_node


def extract_file(path: str, source: bytes, spec: LanguageSpec, root: Node | None = None) -> FileFacts:
    """Facts for every function in the file. Pass `root` (from `parse`) to share one parse with other extractors."""
    if root is None:
        root = parse(path, source, spec)
    allow(len(source))
    shared: dict = {}
    forms = Forms(root, source, spec)
    module = _Collector(root, MODULE, forms, class_scope=True, shared=shared) if spec.name != "c" else None      # C runs nothing at file level
    done: list[_Collector] = []
    members = member_nodes(spec.name)
    visited = _visited(spec)
    # (node, class names, collector, depth)
    stack: list[tuple[Node, tuple[str, ...], _Collector | None, int]] = [(root, (), module, 0)]
    while stack:
        node, classes, coll, depth = stack.pop()
        kind = node.type
        if depth > 200:
            spend(depth // 4)             # the parser finds a node's parent by walking down from the root
        child_classes, child_coll = classes, coll

        local = _local_name(node, spec, source) if kind in spec.function_nodes else member_name(node, source) if kind in members else None
        if local is not None:
            qual = f"{coll.qual}.{local}" if coll is not None and not coll.class_scope else ".".join((*classes, local))
            if local.endswith(">") and kind in spec.function_nodes:
                seen = shared[("named", qual)] = shared.get(("named", qual), 0) + 1
                qual = f"{qual}#{seen}" if seen > 1 else qual
            child_coll = _Collector(node, qual, forms, shared=shared)
            done.append(child_coll)
            child_classes = ()
        elif kind in spec.class_nodes:
            name = spec.class_name(node, source) if spec.class_name is not None else text_of(node.child_by_field_name("name"), source, 80)
            child_classes = (*classes, name or "<anonymous>")
            if coll is module:
                child_coll = None         # a class declares; only what `runs_on_load` names runs with the file
            if spec.class_scopes:
                child_coll = _Collector(node, ".".join((*child_classes, "<class body>")), forms, class_scope=True, shared=shared)
                done.append(child_coll)
        elif kind == "decorator":
            continue
        elif coll is None and module is not None and runs_on_load(node, spec.name):
            child_coll = module
            _visit(node, spec, source, module)
        elif coll is not None and (visited is None or kind in visited):
            _visit(node, spec, source, coll)

        # named nodes only: the token `return` shares its name with the `return` statement
        for child in reversed(node.named_children):
            stack.append((child, child_classes, child_coll, depth + 1))

    if module is not None:
        done.append(module)
    functions = tuple(f for f in (_build(path, c, spec, source) for c in done) if f is not None)
    return FileFacts(path, spec.name, functions, bool(root.has_error))


_RELEVANT: dict[int, frozenset[str]] = {}


def _relevant(spec: LanguageSpec) -> frozenset[str] | None:
    """Node types `_visit` can act on; None when a hook can classify any node (then nothing is skipped)."""
    key = id(spec)
    if key not in _RELEVANT:
        if spec.stmt_kind is not None or spec.field_target is not None:
            _RELEVANT[key] = None  # type: ignore[assignment]
        else:
            types = set(spec.call_nodes) | set(spec.return_nodes) | set(spec.raise_nodes) | set(spec.assign_nodes) | set(spec.branch_nodes)
            types |= set(spec.catch_nodes) | set(spec.exit_nodes) | set(spec.guard_nodes) | set(spec.field_nodes) | set(spec.case_nodes)
            if spec.response_stmt is not None or spec.exit_call is not None:
                types |= set(spec.response_types)
            _RELEVANT[key] = frozenset(types)
    return _RELEVANT[key]


def _visited(spec: LanguageSpec) -> frozenset[str] | None:
    """Every node type `_visit` records something for; None when any type may be one."""
    relevant = _relevant(spec)
    return relevant | SETTING_NODES | CONDITION_NODES | ACCESS_NODES | error_nodes(spec) | statement_nodes(spec.name) if relevant is not None else None


def _visit(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    kind = node.type
    if kind in SETTING_NODES:
        if len(coll.settings) < MAX_SETTINGS:
            coll.settings += collect_settings(node, spec, src, coll.node, _call_parts, coll.forms)
        elif sets_something(node):
            coll.more_settings += 1        # counted, not read: a translation file has thousands
    guards = len(coll.guards)
    relevant = _relevant(spec)
    if relevant is None or kind in relevant:
        _record(node, spec, src, coll)
    if kind in CONDITION_NODES:
        condition = condition_of(node, spec, src, _leaves(node, spec, src, len(coll.guards) > guards), coll.forms)
        if condition is not None:
            coll.conditions.append(condition)
    if kind in error_nodes(spec):
        coll.errors += errors_of(node, spec, src, _kind, lambda n, sp, s: _raise_parts(n, sp, s, coll.forms))
    if kind in statement_nodes(spec.name):
        _statement(node, spec, src, coll)
    if kind in ACCESS_NODES:
        for access in accesses_of(node, src, coll.taken, coll.forms):
            if (access.sha, access.mode) not in coll.seen_fields:
                coll.seen_fields.add((access.sha, access.mode))
                coll.accesses.append(access)


def _statement(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    for fact in facts_of(node, spec, src):
        line, sha = fact.node.start_point[0] + 1, coll.forms.sha(*fact.code)
        coll.dynamic = coll.dynamic or fact.dynamic
        if fact.kind == "guard":
            coll.guards.append(Guard(line, cap_condition(fact.text), cut_text(fact.detail, TEXT_CAP), line, sha))
        elif fact.kind == "raise":
            coll.raises.append(Raise(line, fact.text, cut_text(fact.detail, 120) or None, None, sha))
        elif fact.kind == "yield":
            coll.returns.append(Ret(line, cut_text(fact.text, TEXT_CAP), None, sha))
        else:
            context, when = call_context(fact.node, spec, src, coll.node, coll.shared, coll.forms)
            tail = _NAME_TAIL.search(fact.text)
            coll.calls.append((fact.at, Call(fact.at[0] + 1, cut_text(fact.text, 120), cut_text(fact.detail, 120), col=fact.at[1] - (len(tail.group()) if tail else 0), when=when, sha=sha,
                                             context=context)))


def _leaves(node: Node, spec: LanguageSpec, src: bytes, guarded: bool) -> bool:
    """Whether the branch `node` tests for leaves the function or the loop."""
    if node.type in spec.branch_nodes:
        return guarded
    if node.type == "let_declaration":
        return True                                      # Rust: the `else` of a `let` has to
    found = _exit_in(node, spec, src) if node.type in CASE_NODES else None
    return found is not None and _kind(found, spec, src) != "jump"


def _record(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    kind = node.type
    line = node.start_point[0] + 1

    hook = spec.guard_nodes.get(kind)
    if hook is not None:
        g = hook(node, src)
        if g is not None:
            coll.guards.append(replace(g, sha=coll.forms.sha(node)))

    if kind in spec.response_types:
        text = None
        parent = node.parent
        inside_return = parent is not None and (_kind(parent, spec, src) == "return" or (parent.type == "argument_list" and parent.parent is not None and _kind(parent.parent, spec, src) == "return"))
        if (spec.response_stmt is not None or spec.exit_call is not None) and not inside_return:
            text = text_of(node, src, 400).rstrip("; ")
        if text is not None and spec.response_stmt is not None and spec.response_stmt.match(text):
            coll.returns.append(_ret(node, text, spec, coll.forms))
        elif text is not None and spec.exit_call is not None and spec.exit_call.match(text):
            coll.raises.append(Raise(line, text[:80], None, status_of(spec, text), coll.forms.sha(node)))

    sk = _kind(node, spec, src)
    if sk == "return":
        text = text_of(node, src, 400)
        body = text[len("return"):].strip() if text.startswith("return") else text
        coll.returns.append(replace(_ret(node, body, spec, coll.forms), status=status_of(spec, text)))
        return
    if sk == "raise":
        fact = _raise_parts(node, spec, src, coll.forms)
        coll.raises.append(fact)
        error = raised(node, fact, spec)
        if error is not None:
            coll.errors.append(error)
        return
    if kind in spec.call_nodes:
        coll.dynamic = coll.dynamic or is_dynamic(node, spec, src)
        parts = _call_parts(node, spec, src)
        if parts is not None:
            callee_text, end, args = parts
            made = credential_made(node, spec, src)

            def hide(callee: str, text: str) -> tuple[str, str]:
                return redact_made(made, callee, redact_args(callee_text, text)) if made else (callee, redact_args(callee_text, text))

            args_text = shown(args, spec, src, 120, lambda t: hide("", t)[1]) if args is not None else ""
            callee_shown = callee_text
            if made:
                callee_shown, args_text = hide(callee_text, args_text)
            sha = digest(redact_text("(".join(hide(*_call_form(node, args, spec, coll.forms)))))
            if args_text.startswith("(") and args_text.endswith(")"):
                args_text = args_text[1:-1]
            tail = _NAME_TAIL.search(callee_text.rstrip("!"))
            col = end[1] - len(tail.group()) if tail else end[1]
            context, when = call_context(node, spec, src, coll.node, coll.shared, coll.forms)
            held = held_by(node, callee_text, spec, src, coll.shared)
            coll.dynamic = coll.dynamic or held == DYNAMIC
            coll.calls.append(((end[0], end[1]), Call(end[0] + 1, callee_shown, args_text, col=col, when=when, sha=sha, context=context, mode=call_mode(node, spec, src),
                                                      made_by=held if held != DYNAMIC else "")))
    elif kind in spec.assign_nodes:
        left = spec.assign_left(node) if spec.assign_left is not None else node.child_by_field_name("left")
        target = _field_target(left, spec, src) if left is not None else None
        sha = coll.forms.sha(left) if target is not None else ""
        if target is not None and (sha, "write") not in coll.seen_fields:
            coll.seen_fields.add((sha, "write"))
            coll.fields.append(FieldAccess(line, target, "write", sha))
            coll.written.add(left.id)
    elif kind in spec.branch_nodes:
        _guard_from_branch(node, spec, src, coll)
    elif kind in spec.catch_nodes:
        _guard_from_catch(node, spec, src, coll)
    elif kind in spec.case_nodes:
        _guard_from_case(node, spec, src, coll)
    elif (kind in spec.field_nodes or spec.field_target is not None) and node.id not in coll.written and not _is_callee(node, spec):
        target = _field_target(node, spec, src)
        sha = coll.forms.sha(node) if target is not None and not _inner_of_longer_field(node, spec) else ""
        if sha and (sha, "read") not in coll.seen_fields:
            coll.seen_fields.add((sha, "read"))
            coll.fields.append(FieldAccess(line, target, "read", sha))


def _call_form(node: Node, args: Node | None, spec: LanguageSpec, forms: Forms) -> tuple[str, str]:
    """(callee, arguments) without formatting. In `a.b(1).c(2)` the first call is recorded on its own, so for the second it is `()`."""
    head = node
    while head.children and (head is node or head.type not in spec.call_nodes):
        head = head.children[0]
    reached = head is not node and head.type in spec.call_nodes
    start = head.end_byte if reached else node.start_byte
    if args is None:
        callee = node.child_by_field_name("method") or node.child_by_field_name("function") or (node.named_children[0] if node.named_children else node)
        return "()" * reached + forms.text((start, max(start, callee.end_byte))), ""
    bracketed = bool(args.children) and args.children[0].type == "(" and args.children[-1].type == ")"
    given = (args.start_byte + 1, args.end_byte - 1) if bracketed else (args.start_byte, args.end_byte)
    return "()" * reached + forms.text((start, max(start, args.start_byte))), forms.text(given)


def _ret(node: Node, text: str, spec: LanguageSpec, forms: Forms) -> Ret:
    return Ret(node.start_point[0] + 1, cut_text(text, TEXT_CAP), status_of(spec, text), forms.sha(node))


def cap_condition(text: str) -> str:
    return cut_text(text, CONDITION_CAP)


def _guard_from_branch(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    if spec.branch_parts is not None:
        parts = spec.branch_parts(node, src)
    else:
        parts = (node.child_by_field_name("condition"), node.child_by_field_name("consequence") or node.child_by_field_name("body"))
    if parts is None or parts[0] is None:
        return
    cond, action = parts[0], _exit_in(parts[1], spec, src)
    if action is None:
        return
    if isinstance(cond, str):
        text = cond
    else:
        text = text_of(cond, src, 400)
        if cond.type in ("parenthesized_expression", "condition_clause") and text.startswith("(") and text.endswith(")"):
            text = text[1:-1].strip()
    does = _action(action)
    sha = coll.forms.sha(condition_sha(node, src, coll.forms) or text, *does)
    coll.guards.append(Guard(node.start_point[0] + 1, cap_condition(text), _action_text(does, src), action.start_point[0] + 1, sha))


def _action(action: Node) -> list[Node]:
    """The exit statement, preceded by up to two statements in front of it in the same block: `on_text(c); log(c); return 1;`
    says what the branch does, where the `return` alone does not."""
    parent = action.parent
    if parent is None or parent.type not in _STMT_LISTS:
        return [action]
    return [*[c for c in parent.named_children if c.end_byte <= action.start_byte and c.type not in COMMENTS and c.type != "empty_statement"][-2:], action]


def _action_text(does: list[Node], src: bytes) -> str:
    if len(does) == 1:
        return text_of(does[0], src)
    joined = redact_text(" ".join([*(text_of(c, src, 90) for c in does[:-1]), text_of(does[-1], src)]))
    return joined if len(joined) <= 200 else joined[:199] + "…"


_CASE_NOISE = ("label", "comment")


def _guard_from_case(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    """One guard per `case X:` / `default:` clause: the condition is the label, the action is what the clause does."""
    kids = node.named_children
    label = node.child_by_field_name("value")
    if label is None:
        label = next((k for k in kids if k.type.endswith("label") and not k.type.startswith("default")), None)
    if label is None and kids and not text_of(node, src, 12).startswith("default") and not any(k.type.startswith("default") for k in kids):
        label = kids[0]          # C#: `case 1:` has the value as its first child and no label node
    is_default = "default" in node.type or any(k.type.startswith("default") for k in kids if k.type.endswith("label")) or text_of(node, src, 12).startswith("default")
    body = [k for k in kids if k != label and not any(k.type.endswith(n) for n in _CASE_NOISE) and not k.type.startswith("default")]
    if label is not None and label.type.endswith("label"):
        label_text = text_of(label, src, 80).removeprefix("case").strip().rstrip(":").strip()
    else:
        label_text = text_of(label, src, 80) if label is not None else ""
    if label_text == "default" or label_text.startswith("default "):
        label_text, is_default = "", True
    statements: list[Node] = []
    for k in body:
        statements += [c for c in k.named_children if c.type not in COMMENTS and c.type != "empty_statement"] if k.type in _STMT_LISTS else [k] if k.type != "empty_statement" else []
    if not statements and not is_default:
        return                                   # a label that falls through to the next one carries no action
    cond = "default" if is_default and not label_text else f"case {label_text}"
    action = " ".join(text_of(c, src, 90) for c in statements[:3])
    action = action if len(action) <= 200 else action[:199] + "…"
    coll.guards.append(Guard(node.start_point[0] + 1, cap_condition(cond), action or "falls through", (statements[0] if statements else node).start_point[0] + 1,
                             coll.forms.sha(condition_sha(node, src, coll.forms), *statements[:3])))


def _guard_from_catch(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    body = node.child_by_field_name("body") or next((c for c in reversed(node.named_children) if c.type in _BODY_TYPES), None)
    if body is None:
        return
    action = _exit_in(body, spec, src)
    if action is None:
        stmts = body.named_children[0].named_children if body.named_children and body.named_children[0].type in _STMT_LISTS else body.named_children
        action = next((c for c in stmts if c.type != "comment"), None)
    if action is None:
        return
    prefix = _CATCH_PREFIX.get(node.type, "catch")
    if node.child_by_field_name("type") is not None and node.child_by_field_name("name") is not None:     # PHP
        caught = f"{text_of(node.child_by_field_name('type'), src, 80)} {text_of(node.child_by_field_name('name'), src, 40)}"
    else:
        caught = " ".join(text_of(c, src, 120) for c in node.named_children if c.type not in _BODY_TYPES and c.type != "comment" and c != body)
    if caught.startswith("(") and caught.endswith(")"):
        caught = caught[1:-1].strip()
    cond = f"{prefix} ({caught})" if prefix == "catch" and caught else prefix if not caught else f"{prefix} {caught}"
    coll.guards.append(Guard(node.start_point[0] + 1, cap_condition(cond), text_of(action, src), action.start_point[0] + 1,
                             coll.forms.sha((node.start_byte, body.start_byte), action)))


def _tail_return(node: Node, spec: LanguageSpec, src: bytes, forms: Forms) -> Ret | None:
    body = node.child_by_field_name("body")
    if body is None:
        return None
    named = [c for c in body.named_children if c.type not in ("comment", "empty_statement")]
    if not named:
        return None
    last = named[-1]
    if last.type in ("let_declaration", "expression_statement", "return_expression") or last.type in spec.return_nodes:
        return None
    text = text_of(last, src, 400)
    return _ret(last, text, spec, forms)


def _build(path: str, c: _Collector, spec: LanguageSpec, src: bytes) -> FunctionFacts | None:
    node = c.node
    calls = [call for _, call in sorted(c.calls, key=lambda t: t[0])]
    if c.class_scope and not calls and not c.settings and not (c.qual == MODULE and (c.errors or c.guards or c.raises or c.conditions or c.accesses)):
        return None
    returns = list(c.returns)
    if spec.tail_returns and not c.class_scope:
        tail = _tail_return(node, spec, src, c.forms)
        if tail is not None:
            returns.append(tail)
    elif not c.class_scope:
        known = {r.line for r in returns}                         # `render json: ...` at the end of a Ruby action is one already
        returns += [_ret(n, text_of(n, src, 400), spec, c.forms) for n in implicit_returns(node, spec.name) if n.start_point[0] + 1 not in known]
        returns.sort(key=lambda r: r.line)
    errors = [e for e in c.errors if e.how != DISCARDED]
    maybe = [e for e in c.errors if e.how == DISCARDED]           # settled once the calls are resolved
    flags: list[str] = []
    omitted = tuple(
        (kind, len(items) - cap + (c.more_settings if kind == "settings" else 0))
        for kind, items, cap in (("calls", calls, MAX_CALLS), ("guards", c.guards, MAX_GUARDS), ("returns", returns, MAX_RETURNS),
                                 ("raises", c.raises, MAX_RAISES), ("fields", c.fields, MAX_FIELDS), ("settings", c.settings, MAX_SETTINGS),
                                 ("conditions", c.conditions, MAX_CONDITIONS), ("accesses", c.accesses, MAX_ACCESSES), ("errors", errors, MAX_ERRORS))
        if len(items) + (c.more_settings if kind == "settings" else 0) > cap
    )
    if omitted:
        flags.append("truncated")
    if node.has_error:
        flags.append("partial_parse")
    if c.dynamic:
        flags.append("dynamic")
    decorators = [] if c.class_scope else _decorator_nodes(node, spec)
    signature, signature_sha = ("", "") if c.qual == MODULE else _signature(node, spec, src, decorators, c.forms)
    return FunctionFacts(
        file=path,
        qualified_name=c.qual,
        start_line=node.start_point[0] + 1,
        end_line=max(node.start_point[0] + 1, node.end_point[0] + (node.end_point[1] > 0)),
        signature=cut_text(signature, 200),
        decorators=() if c.class_scope else spec.decorators(node, src),
        docstring=None if c.class_scope else spec.docstring(node, src),
        calls=tuple(calls[:MAX_CALLS]),
        guards=tuple(c.guards[:MAX_GUARDS]),
        returns=tuple(returns[:MAX_RETURNS]),
        raises=tuple(c.raises[:MAX_RAISES]),
        fields=tuple(c.fields[:MAX_FIELDS]),
        flags=tuple(flags),
        omitted=omitted,
        settings=tuple(sorted(c.settings, key=lambda s: s.line)[:MAX_SETTINGS]),
        conditions=tuple(c.conditions[:MAX_CONDITIONS]),
        accesses=tuple(c.accesses[:MAX_ACCESSES]),
        errors=tuple(sorted((*errors[:MAX_ERRORS], *maybe[:MAX_CALLS]), key=lambda e: e.line)),
        is_async=is_async(signature, spec.name),
        signature_sha=signature_sha,
        decorators_sha=c.forms.sha(*decorators) if decorators else "",
    )
