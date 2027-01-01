"""Where a call runs: every condition, loop, transaction, lock and cleanup around it, outermost first, and whether it is waited for.

A callback written straight into a call that runs it (`db.transaction(() => { ... })`, `xs.each { ... }`) keeps what is around that
call. A callback handed to anything else is taken to run at some other time, so nothing around it counts."""
from __future__ import annotations

import re

from tree_sitter import Node

from .conditions import CASE_NODES, LOOP_NODES, TERNARY_NODES, condition_sha, label_text, loop_text
from .cut import digest, one_line
from .errors import HANDLER_NODES, caught
from .forms import COMMENTS, Forms, loose
from .model import Context
from .redact import redact_text
from .spec import LanguageSpec

UNAWAITED = "unawaited"        # a call used as a statement. `resolve.py` makes it "detached" when the function called is async
_CAP = 90

_LITERALS = frozenset({
    "arrow_function", "function_expression", "func_literal", "anonymous_function", "anonymous_function_creation_expression", "lambda", "lambda_expression", "lambda_literal",
    "closure_expression", "anonymous_method_expression", "async_block", "do_block",
})
_ARGUMENTS = frozenset({
    "arguments", "argument_list", "value_arguments", "argument", "value_argument", "annotated_lambda", "call_suffix", "parenthesized_expression", "keyword_argument", "parameter_list",
    "parameter_declaration",
})
_BLOCKS = frozenset({"block", "statement_block", "compound_statement", "statement_list", "statements", "body_statement", "block_body", "function_body"})
_TRY = frozenset({"try_statement", "try_expression", "try_with_resources_statement", "do_statement", "begin", "body_statement"})
_CLEANUP = frozenset({"finally_clause", "finally_block", "ensure", "defer_statement"})
_AWAIT = frozenset({"await", "await_expression", "co_await_expression"})
_PASSES = frozenset({"parenthesized_expression", "try_expression"})
_COMPREHENSIONS = frozenset({"list_comprehension", "set_comprehension", "dictionary_comprehension", "generator_expression"})
_LOGICAL = frozenset({"binary_expression", "boolean_operator", "binary"})

_LAST_NAME = re.compile(r"([A-Za-z_]\w*)[?!]?(?:<[^<>]*>)?\s*(?:\([^()]*\))?\s*[({]?\s*$")
_IS_TRANSACTION = re.compile(r"(?i)(?:\w*transaction(?:s|al|async|sync|scope|_scope)?|atomic(?:ally)?|begin(?:_nested|tx|async)?)")
_IS_LOCK = re.compile(r"(?i:(?:\w*_)?(?:r|w|rw|read|write)?_?lock|(?:\w*_)?mutex|synchroni[sz]ed?|with_?(?:read|write)?_?lock(?:ed)?|runexclusive)|\w*[a-z0-9](?:Lock|Mutex)")
_IS_LOOP = re.compile(r"each\w*|forEach\w*|for_each\w*|find_each|find_in_batches|in_batches|times|map|flatMap|flat_map|mapNotNull|upto|downto|step|reverse_each")
_IS_SPAWN = re.compile(
    r"launch|spawn\w*|create_task|ensure_future|run_in_executor|submit|execute|Run|StartNew|Task|detached|Thread|thread|jthread|async|setTimeout|setInterval|setImmediate|"
    r"queueMicrotask|supplyAsync|runAsync|run_coroutine_threadsafe|QueueUserWorkItem|call_soon\w*|call_later")
_SPAWN_NEW = re.compile(r"(?:Thread|Ractor|Fiber)\.new\s*(?:\([^()]*\))?\s*$")

_MAY_SPAN = re.compile(rb"(?i)lock|mutex|begin|transaction|pqxx::|\backquire\b|\bacquire\b")
_RAII = {
    "cpp": ((re.compile(r"\b(?:lock_guard|unique_lock|scoped_lock|shared_lock)\b"), "lock"), (re.compile(r"^pqxx::(?:work|\w*transaction)\b"), "transaction")),
    "csharp": ((re.compile(r"^(?:await )?using\s.*(?:BeginTransaction|TransactionScope)"), "transaction"),),
    "rust": ((re.compile(r"^let (?:mut )?\w+ = .*\.lock\(\)(?:\.await|\.unwrap\(\)|\.expect\([^()]*\)|\?)*;?$"), "lock"),),
}
_LOCKS = re.compile(r"^(?:await )?(?P<on>[\w.>\-:$@&*]*?)(?:\.|->|::|^)(?:Lock|RLock|lock|acquire|pthread_mutex_lock|pthread_rwlock_\w*lock|mtx_lock|mutex_lock|spin_lock)\(")
_UNLOCKS = re.compile(r"\b(?:Unlock|RUnlock|unlock|release|pthread_mutex_unlock|pthread_rwlock_unlock|mtx_unlock|mutex_unlock|spin_unlock)\s*\(")
_BEGINS = re.compile(r"(?P<on>[\w.>\-:$@]*)\b(?:begin|Begin|Beginx|BeginTx|BeginTxx|[bB]eginTransaction(?:Async)?|begin_transaction|start_?[tT]ransaction)\s*\(|(?P<sql>[\w.>\-:$@]+)\([^()]*[\"'](?:BEGIN|START TRANSACTION)\b")
_COMMITS = re.compile(r"(?i)\bcommit\w*\s*\(|[\"']COMMIT\b")

_ASYNC = {
    "python": re.compile(r"^async\b"),
    "typescript": re.compile(r"^(?:(?:export|default|public|private|protected|static|override|readonly)\s+)*async\b|\)\s*:\s*Promise\b"),
    "kotlin": re.compile(r"^[^(]*\bsuspend\b[^(]*\bfun\b"),
    "csharp": re.compile(r"^[^(]*\b(?:async|(?:Value)?Task(?:<.*>)?)\s"),
    "rust": re.compile(r"^[^(]*\basync\b[^(]*\bfn\b"),
    "swift": re.compile(r"\)\s*(?:re)?async\b"),
}

# (kind, text, comes from an `if`, hash of the whole text without its formatting)
_Entry = tuple[str, str, bool, str]


def is_async(signature: str, language: str) -> bool:
    pattern = _ASYNC.get(language)
    if pattern is None:
        return False
    if language == "swift":                      # not the `async` of a parameter's type
        depth, last = 0, 0
        for i, ch in enumerate(signature):
            depth += (ch == "(") - (ch == ")")
            if depth == 0 and ch == ")":
                last = i
                break
        return bool(pattern.match(signature, last))
    return pattern.search(signature) is not None


def _entry(kind: str, text: str, sha: str = "", branch: bool = False) -> _Entry:
    shown = redact_text(text)
    sha = sha or (digest(redact_text(loose(text))) if text else "")
    return kind, shown if len(shown) <= _CAP else shown[: _CAP - 1] + "…", branch, sha


def _within(child: Node, node: Node | None) -> bool:
    return node is not None and node.start_byte <= child.start_byte and child.end_byte <= node.end_byte


def _classify(callee: str) -> str | None:
    m = _LAST_NAME.search(callee)
    if m is None:
        return None
    name = m.group(1)
    if name == "Run" and not re.search(r"\bTask(?:\.Factory)?\.Run\b", callee):
        return None                               # Go: `t.Run` runs a subtest and waits for it
    if _SPAWN_NEW.search(callee) or _IS_SPAWN.fullmatch(name):
        return "spawn"
    if _IS_TRANSACTION.fullmatch(name):
        return "transaction"
    if _IS_LOCK.fullmatch(name):
        return "lock"
    if name == "defer":
        return "cleanup"
    return "loop" if _IS_LOOP.fullmatch(name) and re.search(r"[.>]", callee) else None


def _runner(literal: Node, spec: LanguageSpec, src: bytes) -> tuple[Node, str, str] | None:
    """(call, kind, text) of the call a function literal is written into, when that call runs it."""
    child, cur = literal, literal.parent
    while cur is not None and cur.type in _ARGUMENTS:
        child, cur = cur, cur.parent
    if cur is None:
        return None
    if cur.type in spec.call_nodes and child.start_byte == cur.start_byte:
        return (cur, "", "") if cur.parent is not None and cur.parent.type in ("defer_statement", "expression_statement") else (cur, "spawn", "") if cur.parent is not None and cur.parent.type == "go_statement" else None
    if cur.type not in spec.call_nodes and cur.type not in ("function_declarator", "init_declarator", "declaration"):
        return None
    if cur.type not in spec.call_nodes:          # C++: `std::thread t([&] { ... });`
        while cur is not None and cur.type != "declaration":
            cur = cur.parent
        made = cur.child_by_field_name("type") if cur is not None else None
        kind = _classify(one_line(src[made.start_byte:made.end_byte])) if made is not None else None
        return (cur, kind, one_line(src[made.start_byte:made.end_byte])) if kind == "spawn" else None
    callee = one_line(src[cur.start_byte:child.start_byte]).rstrip(" ({").removeprefix("new ")
    kind = _classify(callee)
    if kind is None:
        return None
    if kind == "loop":
        callee = re.sub(r"\??\s*(?:\.|->)\s*\w+[?!]?(?:\([^()]*\))?$", "", callee)
    return cur, kind, "" if kind == "cleanup" else callee


def _targets(node: Node, src: bytes) -> list[_Entry]:
    """What `with`, `using`, `synchronized` and `lock` hold for their block."""
    if node.type == "synchronized_statement" or node.type == "lock_statement":
        held = node.named_children[0]
        return [_entry("lock", one_line(src[held.start_byte:held.end_byte]).strip("()"))]
    if node.type == "using_statement":
        head = one_line(src[node.start_byte:node.named_children[-1].start_byte])
        return [_entry("transaction", head[head.find("(") + 1:].rstrip().removesuffix(")").rstrip())] if re.search(r"BeginTransaction|TransactionScope", head) else []
    clause = next((c for c in node.named_children if c.type == "with_clause"), None)
    out: list[_Entry] = []
    for item in clause.named_children if clause is not None else ():
        while item.type in ("with_item", "as_pattern", "parenthesized_expression") and (inner := next((c for c in item.named_children if c.type not in COMMENTS), None)) is not None:
            item = inner
        text = one_line(src[item.start_byte:item.end_byte])
        kind = _classify(text)
        if kind in ("transaction", "lock"):
            out.append(_entry(kind, text))
    return out


def _spans(block: Node, language: str, src: bytes) -> list[tuple[int, int, _Entry]]:
    """The parts of a block that run under a lock or transaction taken by a statement in it."""
    kids = block.named_children
    texts = [re.sub(r"\s+(?=\.|->)", "", one_line(src[k.start_byte:min(k.end_byte, k.start_byte + 2_000)]))[:400] for k in kids]
    out = []
    for i, (kid, text) in enumerate(zip(kids, texts)):
        if kid.type in _BLOCKS:
            continue                              # what an inner block takes, it gives back
        raii = next((kind for pattern, kind in _RAII.get(language, ()) if pattern.search(text)), None)
        if raii is not None:
            out.append((kid.end_byte, block.end_byte, _entry(raii, text.rstrip(";"))))
            continue
        if kid.type.endswith(("_clause", "if_statement", "for_statement", "try_statement", "while_statement", "function_definition", "class_definition")):
            continue
        lock = _LOCKS.search(text)
        begin = _BEGINS.search(text) if lock is None and language != "cpp" else None
        if lock is None and begin is None:
            continue
        closes, kind = (_UNLOCKS, "lock") if lock is not None else (_COMMITS, "transaction")
        held = lock.group("on") if lock is not None else (begin.group("on") or begin.group("sql") or "")
        for later in kids[i + 1:]:
            whole = one_line(src[later.start_byte:later.end_byte])
            if closes.search(whole) is None:
                continue
            end = block.end_byte if later.type == "defer_statement" else later.start_byte if later.type == "expression_statement" else later.end_byte
            out.append((kid.end_byte, end, _entry(kind, held.rstrip(".->:"))))
            break
    return out


def _branch(cur: Node, child: Node, spec: LanguageSpec, src: bytes, forms: Forms) -> _Entry | None:
    if child == cur.child_by_field_name("initializer"):
        return None                               # Go: `if err := g(); err != nil`: `g` runs whatever the condition says
    if spec.branch_parts is not None:
        parts = spec.branch_parts(cur, src)
    else:
        parts = (cur.child_by_field_name("condition"), cur.child_by_field_name("consequence") or cur.child_by_field_name("body"))
    if parts is None or parts[0] is None:
        return None
    cond, body = parts
    if isinstance(cond, str):
        text = cond
    else:
        if _within(child, cond):
            return None
        text = one_line(src[cond.start_byte:cond.end_byte])
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    return _entry("if" if _within(child, body) else "else", text, condition_sha(cur, src, forms), True)


# the kinds of node `_own` has something to say about, besides a language's branches
_SPEAKS = frozenset().union(_BLOCKS, LOOP_NODES, CASE_NODES, TERNARY_NODES, _LOGICAL, _COMPREHENSIONS, _CLEANUP, HANDLER_NODES, _TRY, (
    "with_statement", "using_statement", "synchronized_statement", "lock_statement"))


def _own(cur: Node, child: Node, spec: LanguageSpec, src: bytes, shared: dict, forms: Forms) -> list[_Entry]:
    """What `cur` says about when its child runs."""
    kind = cur.type
    if kind in spec.branch_nodes:
        entry = _branch(cur, child, spec, src, forms)
        return [entry] if entry is not None else []
    if kind not in _SPEAKS:
        return []
    out: list[_Entry] = []
    if "may_span" not in shared:
        shared["may_span"] = _MAY_SPAN.search(src) is not None      # one look at the file saves reading every block's statements
    if kind in _BLOCKS and shared["may_span"]:
        spans = shared.get(cur.id)
        if spans is None:
            spans = shared[cur.id] = _spans(cur, spec.name, src)
        out += [entry for start, end, entry in spans if start <= child.start_byte and child.end_byte <= end]
    if kind in LOOP_NODES and not (kind == "do_statement" and spec.name == "swift"):       # Swift: `do { try ... } catch`
        body = cur.child_by_field_name("body") or next((c for c in reversed(cur.named_children) if c.type in _BLOCKS), None)
        if _within(child, body):
            return [_entry("loop", loop_text(cur, src), condition_sha(cur, src, forms))]
    if kind in CASE_NODES:
        label, end = label_text(cur, src)
        return [_entry("case", label, condition_sha(cur, src, forms))] if child.start_byte >= end else []
    if kind in TERNARY_NODES:
        kids = cur.named_children
        cond = cur.child_by_field_name("condition") or (kids[1] if len(kids) > 2 else None)
        if cond is None or child == cond:
            return []
        yes = kids[0] if cond == kids[1] else kids[1]
        return [_entry("if" if child == yes else "else", one_line(src[cond.start_byte:cond.end_byte]), forms.sha(cond))]
    if kind in _LOGICAL:
        kids = cur.named_children
        op = next((k.type for k in cur.children if not k.is_named and k.type in ("&&", "||", "and", "or", "??", "?:")), None)
        if op is None or len(kids) < 2 or child == kids[0]:
            return []
        return [_entry("if" if op in ("&&", "and") else "else", one_line(src[kids[0].start_byte:kids[0].end_byte]), forms.sha(kids[0]))]
    if kind in _COMPREHENSIONS and child == cur.named_children[0]:
        over = next((c for c in cur.named_children if c.type == "for_in_clause"), None)
        return [_entry("loop", one_line(src[over.start_byte:over.end_byte]).removeprefix("for "), forms.sha(over))] if over is not None else []
    if kind in ("with_statement", "using_statement", "synchronized_statement", "lock_statement") and child == cur.named_children[-1]:
        return out + _targets(cur, src)
    if kind in _CLEANUP:
        return out + [_entry("cleanup", "")]
    if kind in HANDLER_NODES:
        return out + [_entry("catch", caught(cur, child, src))] if child.type in _BLOCKS or child.type == "then" else out
    if kind in _TRY and child.type not in HANDLER_NODES and child.type not in _CLEANUP and child.type != "else" and (child.type in _BLOCKS or spec.name == "ruby"):
        if any(c.type in HANDLER_NODES or c.type in _CLEANUP for c in cur.named_children):
            return out + [_entry("try", "")]
    return out


def _is_literal(node: Node, spec: LanguageSpec) -> bool:
    return node.type in _LITERALS or (node.type == "block" and spec.name == "ruby")


def call_context(node: Node, spec: LanguageSpec, src: bytes, top: Node, shared: dict, forms: Forms) -> tuple[tuple[Context, ...], str]:
    """(everything around the call, the nearest `if` around it as cards show it). `shared` is one dict for each file."""
    memo: dict[int, tuple[_Entry, ...]] = shared.setdefault(("around", top.id), {})
    path: list[tuple[Node, list[_Entry]]] = []
    chain: tuple[_Entry, ...] = ()
    child, cur, limit = node, node.parent, top
    while cur is not None:
        known = memo.get(child.id)
        if known is not None:
            chain = known
            break
        own: list[_Entry] = []
        runner = _runner(cur, spec, src) if _is_literal(cur, spec) else None
        if runner is not None and runner[1]:
            own.append(_entry(runner[1], runner[2]))
        if cur == limit:
            if runner is None:
                path.append((child, own))
                break
            limit = None                          # the function is a callback that runs right there
        elif limit is None and cur.type in spec.function_nodes and runner is None:
            path.append((child, own))
            break
        if runner is None:
            own += _own(cur, child, spec, src, shared, forms)
        path.append((child, own))
        child, cur = cur, cur.parent
    for n, own in reversed(path):
        chain = (*chain, *own)
        memo[n.id] = chain
    when = next((f"if {t}" if k == "if" else f"else of if {t}" for k, t, branch, _ in reversed(chain) if branch), "")
    return tuple(Context(k, t, sha) for k, t, _, sha in chain), when


def call_mode(node: Node, spec: LanguageSpec, src: bytes) -> str:
    parent = node.parent
    while parent is not None and parent.type in _PASSES:
        parent = parent.parent
    if parent is None:
        return ""
    if parent.type in _AWAIT:
        return "awaited"
    if parent.type == "go_statement":
        return "spawned"
    if parent.type == "defer_statement":
        return "deferred"
    if parent.type == "member_access_expression" and spec.name == "csharp" and parent.parent is not None and one_line(src[parent.start_byte:parent.end_byte]).endswith(".ConfigureAwait"):
        return call_mode(parent.parent, spec, src)
    if parent.type in _ARGUMENTS and parent.type != "parameter_list":
        holder = parent
        while holder is not None and holder.type in _ARGUMENTS:
            holder = holder.parent
        if holder is not None and holder.type in spec.call_nodes and _classify(one_line(src[holder.start_byte:parent.start_byte])) == "spawn":
            return "spawned"
        return ""
    if spec.name in ("python", "typescript", "csharp"):
        if parent.type == "expression_statement" or (parent.type == "unary_expression" and parent.children[0].type == "void"):
            return UNAWAITED
        if parent.type == "assignment_expression" and (left := parent.child_by_field_name("left")) is not None and left.text == b"_":
            return UNAWAITED
    return ""
