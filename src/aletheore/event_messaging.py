"""Static, evidence-preserving producer/consumer links for common message brokers.

Only literal broker destinations are linked. These are source-code candidates,
not proof that a message is delivered or that broker bindings route it.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from tree_sitter import Parser

from aletheore.http_client_calls import _LANGUAGES, _literal, _symbol, _text, _walk_nodes
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_MAX_BYTES = 2 * 1024 * 1024
_MAX_SITES = 50_000
_MAX_LINKS = 20_000
_CALL_TYPES = {"call", "call_expression", "invocation_expression", "scoped_call_expression", "member_call_expression", "method_invocation", "new_expression"}
_BROKER_MARKERS = {
    "kafka": (b"kafka",), "rabbitmq": (b"rabbitmq", b"pika", b"amqp", b"amqplib"),
    "redis": (b"redis",), "nats": (b"nats",), "bullmq": (b"bullmq",), "jms": (b"jmslistener",),
}
_BROKER_METHODS = {
    "kafka": {"producer": {"send", "sendmessage", "writemessages", "produce", "produceasync"}, "consumer": {"subscribe", "subscribetopics", "readmessage", "receivemessage", "consume"}},
    "rabbitmq": {"producer": {"basic_publish", "basicpublish", "publish", "publishwithcontext", "send_to_queue", "sendtoqueue"}, "consumer": {"basic_consume", "basicconsume", "consume"}},
    "redis": {"producer": {"publish"}, "consumer": {"subscribe", "psubscribe"}},
    "nats": {"producer": {"publish", "publish_async", "request"}, "consumer": {"subscribe", "queue_subscribe", "queuesubscribe", "chansubscribe"}},
    "bullmq": {"producer": {"queue"}, "consumer": {"worker"}},
}
_JAVA_ANNOTATION = re.compile(r"@(?:org\.springframework\.kafka\.annotation\.)?KafkaListener\s*\(([^)]*)\)", re.S)
# Spring listeners that name the queue in an attribute: annotation -> (broker, attribute).
_SPRING_LISTENERS = {"RabbitListener": ("rabbitmq", "queues"), "JmsListener": ("jms", "destination")}
_SPRING_LISTENER = re.compile(r"@(?:org\.springframework\.(?:amqp\.rabbit|jms)\.annotation\.)?(RabbitListener|JmsListener)\s*\((.*)\)", re.S)
_ANNOTATION_STRING = re.compile(r'"([^"\\]*)"')
_KOTLIN_RAW_STRING = re.compile(r'"{3}((?:(?!"{3}).)*)"{3}', re.S)


_JS_FUNCTIONS = {"function_declaration", "function_expression", "generator_function_declaration", "generator_function", "arrow_function", "method_definition"}
_JS_VAR_SCOPES = _JS_FUNCTIONS | {"program", "class_static_block"}
_JS_SCOPES = _JS_VAR_SCOPES | {"statement_block", "switch_body", "catch_clause", "for_statement", "for_in_statement", "class", "class_declaration", "abstract_class_declaration"}


_BULLMQ_WRAPPERS = {"parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression", "type_assertion"}


def _bullmq_unwrap(node):
    while node is not None and node.type in _BULLMQ_WRAPPERS:
        children = [child for child in node.named_children if child.type != "comment"]
        if node.type in {"as_expression", "satisfies_expression"}:
            children = children[:1]
        elif node.type == "type_assertion":
            children = children[-1:]
        if len(children) != 1:
            return None
        node = children[0]
    return node


def _js_scope_is_strict(node, source):
    """Return whether a single JS/TS scope node makes its code strict."""
    if node.type in {"class", "class_declaration", "abstract_class_declaration"}:
        return True
    if node.type == "program" and any(child.type in {"import_statement", "export_statement"} for child in node.named_children):
        return True
    if node.type == "program" or (node.type == "statement_block" and node.parent is not None and node.parent.type in _JS_FUNCTIONS):
        for stmt in node.named_children:
            if stmt.type in {"comment", "hash_bang_line"}:
                continue
            if stmt.type != "expression_statement":
                break
            exprs = [child for child in stmt.named_children if child.type != "comment"]
            if len(exprs) != 1 or exprs[0].type != "string":
                break
            if _text(exprs[0], source) in {'"use strict"', "'use strict'"}:
                return True
    return False


def _js_is_strict(node, source, cache):
    """Return whether a JS/TS node is inside strict-mode or module code."""
    cur = node.parent
    while cur is not None:
        if cur.id not in cache:
            cache[cur.id] = _js_scope_is_strict(cur, source)
        if cache[cur.id]:
            return True
        cur = cur.parent
    return False


def _bullmq_constructor_key(node, source):
    node = _bullmq_unwrap(node)
    if node is None:
        return None
    if node.type in {"identifier", "type_identifier", "shorthand_property_identifier_pattern"}:
        return (_text(node, source),)
    if node.type in {"member_expression", "subscript_expression"}:
        obj = _bullmq_unwrap(node.child_by_field_name("object"))
        prop = node.child_by_field_name("property" if node.type == "member_expression" else "index")
        name = _text(prop, source) if node.type == "member_expression" else _literal(_bullmq_unwrap(prop), source)
        if obj is not None and obj.type == "identifier" and name in {"Queue", "Worker"}:
            return (_text(obj, source), name)
    return None


def _bullmq_pattern_keys(pattern, source):
    stack = [pattern]
    while stack:
        pattern = stack.pop()
        if pattern is None:
            continue
        if (key := _bullmq_constructor_key(pattern, source)) is not None:
            yield key
        elif pattern.type == "pair_pattern":
            stack.append(pattern.child_by_field_name("value"))
        elif pattern.type in {"assignment_pattern", "object_assignment_pattern"}:
            stack.append(pattern.child_by_field_name("left"))
        elif pattern.type in {"required_parameter", "optional_parameter"}:
            stack.append(pattern.child_by_field_name("pattern"))
        elif pattern.type in {"formal_parameters", "object_pattern", "array_pattern", "rest_pattern"}:
            stack.extend(reversed(pattern.named_children))


def _bullmq_binding(node, key, bindings):
    """Return the nearest owner of a name; member writes share that owner."""
    while node is not None:
        local = bindings.get(node.id, {})
        if (key[0],) in local:
            return local
        node = node.parent
    return {}


def _bullmq_local_bindings(root, source, module=False):
    """Index direct bindings and all their writes, without execution-path analysis.

    Values are initializer/import nodes, or None for an unknown write. An empty
    set declares an uninitialized local; only identical literal writes resolve.
    Queue/Worker member writes are checked only on verified namespace imports.
    """
    bindings = defaultdict(dict)
    assignments = []
    lexical = set()
    block_functions = []

    def scope(node, function_only=False):
        parent = node.parent
        kinds = _JS_VAR_SCOPES if function_only else _JS_SCOPES
        while parent is not None and parent.type not in kinds:
            parent = parent.parent
        # Body var declarations are invisible to parameter initializers.
        if function_only and parent is not None and parent.type in _JS_FUNCTIONS:
            return parent.child_by_field_name("body")
        return parent

    def bind(owner, pattern, values=(None,), assignment=False):
        if owner is None:
            return
        for key in _bullmq_pattern_keys(pattern, source):
            local = (_bullmq_binding(owner, key, bindings) or bindings[root.id]) if assignment else bindings[owner.id]
            local.setdefault(key, set()).update(values)

    for node in _walk_nodes(root):
        # Only a module can have import.meta.
        module = module or node.type == "meta_property" and _text(node, source).startswith("import")
        name = node.child_by_field_name("name")
        if node.type == "variable_declarator":
            is_var = node.parent.type == "variable_declaration"
            owner = scope(node, function_only=is_var)
            value = node.child_by_field_name("value")
            values = (value,) if value is not None else ()
            unwrapped = _bullmq_unwrap(value)
            # Destructuring a string does not bind that string to every name.
            if name is not None and name.type != "identifier" and value is not None and (unwrapped is None or unwrapped.type != "call_expression"):
                values = (None,)
            if is_var:
                bind(owner, name, ())
                # A redeclared parameter retains its unknown origin in the body.
                if owner is not None and owner.parent is not None and owner.parent.type in _JS_FUNCTIONS:
                    for key in _bullmq_pattern_keys(name, source):
                        bindings[owner.id][key].update(bindings.get(owner.parent.id, {}).get(key, ()))
                # Hoist the declaration, but resolve its initializer as a write.
                if values:
                    assignments.append((node, name, values[0]))
            else:
                bind(owner, name, values)
                if owner is not None:
                    lexical.update((owner.id, key) for key in _bullmq_pattern_keys(name, source))
        elif node.type in _JS_FUNCTIONS:
            bind(node, node.child_by_field_name("parameters"))
            bind(node, node.child_by_field_name("parameter"))
            owner = scope(node) if node.type.endswith("declaration") else node
            bind(owner, name)
            if node.type == "function_declaration" and name is not None and not any(child.type == "async" for child in node.children):
                var_owner = scope(node, function_only=True)
                if owner is not None and var_owner is not None and owner.id != var_owner.id:
                    block_functions.append((node, owner, var_owner, name))
        elif node.type in {"class", "class_declaration", "abstract_class_declaration"}:
            is_decl = node.type != "class"
            owner = scope(node) if is_decl else node
            bind(owner, name)
            if is_decl and owner is not None:
                lexical.update((owner.id, key) for key in _bullmq_pattern_keys(name, source))
        elif node.type == "catch_clause":
            bind(node, node.child_by_field_name("parameter"))
        elif node.type == "for_in_statement":
            kind = node.child_by_field_name("kind")
            if kind is None:
                assignments.append((node, node.child_by_field_name("left"), None))
            else:
                bind(scope(node, function_only=True) if kind.type == "var" else node, node.child_by_field_name("left"))
        elif node.type in {"assignment_expression", "augmented_assignment_expression", "update_expression"}:
            target = node.child_by_field_name("argument" if node.type == "update_expression" else "left")
            value = node.child_by_field_name("right") if node.type == "assignment_expression" and _bullmq_constructor_key(target, source) is not None else None
            assignments.append((node, target, value))
        elif node.type == "import_statement" and not any(child.type == "type" for child in node.children):
            clause = next((child for child in node.named_children if child.type in {"import_clause", "import_require_clause"}), None)
            if clause is not None:
                for part in clause.named_children:
                    if part.type == "identifier":
                        bind(root, part, (node,))
                    elif part.type == "namespace_import":
                        for child in part.named_children:
                            bind(root, child, (node,))
                    elif part.type == "named_imports":
                        for spec in part.named_children:
                            if spec.type != "import_specifier" or any(child.type == "type" for child in spec.children):
                                continue
                            alias = spec.child_by_field_name("alias")
                            bind(root, alias if alias is not None else spec.child_by_field_name("name"), (node,))
    strict = {}
    # Annex B.3.2: a plain function in a block of sloppy-mode code also writes the variable of that name around it, unless a var there would clash with a let, const, class or parameter pattern.
    for node, block, var_owner, name in [] if module else block_functions:
        key = _bullmq_constructor_key(name, source)
        if key is None or (var_owner.id, key) in lexical:
            continue
        blocked = False
        cur = block.parent
        while cur is not None and cur.id != var_owner.id:
            if cur.type in {"internal_module", "module"}:
                blocked = True
                break
            if key in bindings.get(cur.id, {}):
                param = cur.child_by_field_name("parameter") if cur.type == "catch_clause" else None
                if param is None or param.type != "identifier":
                    blocked = True
                    break
            cur = cur.parent
        if not blocked and not _js_is_strict(node, source, strict):
            bind(var_owner, name)
    # Declarations must be indexed before writes so shadowed locals stay local.
    for node, target, value in assignments:
        bind(node, target, (value,), assignment=True)
    return bindings


def _bullmq_constructors(root, source, bindings):
    """Index direct imports by their initializer identity, never just their name."""
    constructors = defaultdict(dict)

    def bind(local, exported, origin):
        if local is None or local.type not in {"identifier", "shorthand_property_identifier_pattern"}:
            return
        name = _text(local, source)
        if exported == "*":
            for operation in ("Queue", "Worker"):
                constructors[(name, operation)][origin.id] = operation
        elif exported in {"Queue", "Worker"}:
            constructors[(name,)][origin.id] = exported

    for node in _walk_nodes(root):
        if node.type == "import_statement":
            clause = next((child for child in node.named_children if child.type in {"import_clause", "import_require_clause"}), None)
            if clause is None:
                continue
            module = clause if clause.type == "import_require_clause" else node
            if _literal(module.child_by_field_name("source"), source) != "bullmq" or any(child.type == "type" for child in node.children):
                continue
            if clause.type == "import_require_clause":
                bind(next((child for child in clause.named_children if child.type == "identifier"), None), "*", node)
            for part in clause.named_children:
                if part.type == "namespace_import":
                    bind(next((child for child in part.named_children if child.type == "identifier"), None), "*", node)
                elif part.type == "named_imports":
                    for spec in part.named_children:
                        if spec.type != "import_specifier" or any(child.type == "type" for child in spec.children):
                            continue
                        name = spec.child_by_field_name("name")
                        alias = spec.child_by_field_name("alias")
                        bind(alias if alias is not None else name, _text(name, source), node)
        elif node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            unwrapped = _bullmq_unwrap(value)
            required = _bullmq_unwrap(unwrapped.child_by_field_name("object")) if unwrapped is not None and unwrapped.type == "member_expression" else unwrapped
            exported = _text(unwrapped.child_by_field_name("property"), source) if unwrapped is not None and unwrapped.type == "member_expression" else "*"
            if required is None or required.type != "call_expression" or _text(required.child_by_field_name("function"), source) != "require":
                continue
            if _bullmq_binding(node, ("require",), bindings):
                continue
            args = required.child_by_field_name("arguments")
            args = [arg for arg in args.named_children if arg.type != "comment"] if args is not None else []
            if len(args) != 1 or _literal(args[0], source) != "bullmq":
                continue
            target = node.child_by_field_name("name")
            if target is None:
                continue
            if target.type == "identifier":
                bind(target, exported, value)
            elif target.type == "object_pattern" and exported == "*":
                for part in target.named_children:
                    if part.type == "shorthand_property_identifier_pattern":
                        bind(part, _text(part, source), value)
                    elif part.type == "pair_pattern":
                        key = part.child_by_field_name("key")
                        exported = _literal(key, source) if key is not None and key.type == "string" else _text(key, source)
                        bind(part.child_by_field_name("value"), exported, value)
    return constructors


def _call_parts(node, source):
    name = node.child_by_field_name("name")
    function = node.child_by_field_name("constructor" if node.type == "new_expression" else "function")
    obj = node.child_by_field_name("object")
    args = node.child_by_field_name("arguments")
    if name is not None:
        method = _text(name, source)
        receiver = _text(obj, source)
    elif node.child_by_field_name("method") is not None:
        method = _text(node.child_by_field_name("method"), source)
        receiver = _text(node.child_by_field_name("receiver"), source)
    elif function is not None:
        function_text = _text(function, source)
        method = function_text.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        receiver = function_text.rsplit(".", 1)[0] if "." in function_text else ""
    else:
        nav = next((child for child in node.named_children if child.type in {"navigation_expression", "member_expression"}), None)
        if nav is None:
            return "", "", []
        text = _text(nav, source)
        method = text.rsplit(".", 1)[-1]
        receiver = text.rsplit(".", 1)[0] if "." in text else ""
        if args is None:
            wrapper = next((child for child in node.named_children if child.type in {"value_arguments", "call_suffix"}), None)
            if wrapper:
                args = next((child for child in wrapper.named_children if child.type in {"value_arguments", "argument_list"}), wrapper)
    return method, receiver, list(args.named_children) if args is not None else []


_IDENTIFIER_TYPES = {"identifier", "variable_name", "constant", "name", "simple_identifier", "type_identifier"}
_ASSIGNED_NAME_FIELDS = ("name", "left", "pattern")
_ASSIGNED_VALUE_FIELDS = ("value", "right")


def _string_constants(root, source):
    """Identifiers assigned exactly one distinct string literal in this file (`QUEUE = "hello"`, `const topic = "x"`)."""
    seen: dict[str, set] = {}
    for node in _walk_nodes(root):
        name = next((n for f in _ASSIGNED_NAME_FIELDS if (n := node.child_by_field_name(f)) is not None), None)
        value = next((v for f in _ASSIGNED_VALUE_FIELDS if (v := node.child_by_field_name(f)) is not None), None)
        if name is None or value is None or name.type not in _IDENTIFIER_TYPES:
            continue
        if value.type == "expression_list" and len(value.named_children) == 1:   # Go: `const queue = "hello"`
            value = value.named_children[0]
        literal = _literal(value, source)
        seen.setdefault(_text(name, source), set()).add(literal)
    return {key: next(iter(values)) for key, values in seen.items() if len(values) == 1 and None not in values}


def _literal_topic(node, source, constants: dict[str, str]):
    while node is not None and node.type in {"value_argument", "argument", "array_element_initializer", "parenthesized_expression"} and len(node.named_children) == 1:
        node = node.named_children[0]
    value = _literal(node, source)
    if value is None and node is not None and node.type in _IDENTIFIER_TYPES:
        value = constants.get(_text(node, source))
    if value is None:
        return None
    value = value.strip()
    return value if value and len(value) <= 512 and not any(ord(c) < 32 for c in value) else None


def _receiver_role(broker, method, receiver):
    if broker == "bullmq":
        return next((role for role, names in _BROKER_METHODS[broker].items() if method.lower() in names), None)
    lowered = receiver.lower()
    if broker == "kafka" and method.lower() in {"kafkaconsumer", "newconsumer", "consumer"}:
        return "consumer"
    # `.expect("basic_consume")` on a consumer-named receiver, `.name("consumer-1")` and `setConsumerTag(..)` are not
    # broker operations: the receiver word only picks the role of a method that is one.
    if method.lower() not in {name for names in _BROKER_METHODS[broker].values() for name in names}:
        return None
    if any(token in lowered for token in ("producer", "template", "writer")):
        return "producer"
    if any(token in lowered for token in ("consumer", "reader", "subscriber")):
        return "consumer"
    candidates = [role for role, names in _BROKER_METHODS[broker].items() if method.lower() in names]
    return candidates[0] if len(candidates) == 1 else None


def _is_context_argument(node, source):
    text = _text(node, source)
    return text in {"ctx", "context"} or text.startswith(("context.Background(", "context.TODO(", "ctx.")) or text.endswith(("Ctx", "Context"))


def _destinations(broker, role, method, args, receiver, source, constants: dict[str, str], *, bullmq_bindings=None, bullmq_destinations=None):
    if broker == "bullmq":
        args = [arg for arg in args if arg.type != "comment"]
        first = _bullmq_unwrap(args[0]) if args else None
        if first is None:
            return []
        values = {first}
        cache_key = None
        if first.type == "identifier":
            key = (_text(first, source),)
            local = _bullmq_binding(first, key, bullmq_bindings or {})
            if not local:
                return []
            # The nearest scope's dictionary identifies this lexical binding.
            cache_key = (id(local), key)
            bullmq_destinations = {} if bullmq_destinations is None else bullmq_destinations
            if cache_key in bullmq_destinations:
                return bullmq_destinations[cache_key]
            values = local.get(key, set())
        literals = {None if unwrapped is None or any(child.type == "template_substitution" for child in unwrapped.named_children)
                    else _literal(unwrapped, source) for unwrapped in (_bullmq_unwrap(value) for value in values)}
        destination = next(iter(literals)) if len(literals) == 1 else None
        # BullMQ uses the exact name in its Redis keys, including whitespace.
        destinations = [destination] if destination and len(destination) <= 512 and not any(ord(c) < 32 for c in destination) else []
        if cache_key is not None:
            bullmq_destinations[cache_key] = destinations
        return destinations
    if len(args) > 1 and _is_context_argument(args[0], source):
        args = args[1:]   # Go passes a context.Context first: `js.Publish(ctx, "subject", data)`
    if not args:
        return []
    first = args[0]
    while first.type in {"value_argument", "argument", "parenthesized_expression"} and len(first.named_children) == 1:
        first = first.named_children[0]
    # Go's kafka-go API sends Message{Topic: "..."}; only accept a single literal Topic field.
    if broker == "kafka" and method.lower() == "writemessages":
        fields = re.findall(rb"\bTopic\s*:\s*(['\"])([^'\"]+)\1", b" ".join(arg.text for arg in args))
        return [value.decode("utf-8", "replace") for _, value in fields]
    if broker == "redis" and method.lower() in {"rediscommand", "redisasynccommand"}:
        for arg in args:
            command = _literal_topic(arg, source, constants)
            match = re.match(r"(?:PUBLISH|SUBSCRIBE|PSUBSCRIBE)\s+([^\s]+)", command or "", re.I)
            if match:
                return [match.group(1)]
    if broker == "kafka" and first.type in {"object", "array", "map_literal"}:
        text = _text(first, source)
        matches = re.findall(r"(?:topics?|topic)\s*[:=]\s*(['\"])([^'\"]+)\1", text, re.I)
        if matches:
            return [value for _, value in matches]
    if broker == "kafka":
        for arg in args:
            if arg.type != "keyword_argument":
                continue
            name = arg.child_by_field_name("name")
            value = arg.child_by_field_name("value")
            if name is None or value is None or _text(name, source).casefold() not in {"topic", "topics"}:
                continue
            if value.type in {"array", "array_creation_expression", "list", "list_literal", "tuple_expression"}:
                values = [item for node in _walk_nodes(value) if (item := _literal_topic(node, source, constants))]
            else:
                values = [_literal_topic(value, source, constants)]
            return [item for item in values if item]
        if role == "consumer" and method.casefold() in {"kafkaconsumer", "newconsumer", "consumer"}:
            if first.type in {"array", "array_creation_expression", "list", "list_literal", "tuple_expression"}:
                return [value for node in _walk_nodes(first) if (value := _literal_topic(node, source, constants))]
            return [_literal_topic(first, source, constants)]
    if broker == "kafka" and role == "consumer" and method.lower() in {"subscribe", "subscribetopics"}:
        arg_text = b" ".join(arg.text for arg in args)
        topic_arg = re.search(rb"\btopics?\s*=\s*(\[[^\]]*\]|\([^)]*\)|['\"][^'\"]+['\"])", arg_text)
        if topic_arg:
            quoted = re.findall(rb"(['\"])([^'\"]+)\1", topic_arg.group(1))
            return [value.decode("utf-8", "replace") for _, value in quoted]
        if first.type in {"array", "list", "list_literal", "tuple_expression"}:
            return [value for item in _walk_nodes(first) if (value := _literal_topic(item, source, constants))]
    if broker == "redis" and role == "consumer" and method.lower() in {"subscribe", "psubscribe"}:
        if first.type in {"array", "array_creation_expression", "list", "list_literal"}:
            return [value for item in _walk_nodes(first) if (value := _literal_topic(item, source, constants))]
    if broker == "rabbitmq" and method.lower() in {"basic_publish", "basicpublish"}:
        # First positional arg is exchange, second is routing key in common clients.
        named = re.search(rb"routing_key\s*=\s*(['\"])([^'\"]+)\1", b" ".join(arg.text for arg in args))
        if named:
            return [named.group(2).decode("utf-8", "replace")]
        if len(args) > 1 and args[1].type not in {"keyword_argument", "pair"}:
            return [_literal_topic(args[1], source, constants)]
        return []
    if broker == "rabbitmq" and method.lower() in {"basic_consume", "basicconsume"}:
        named = re.search(rb"queue\s*=\s*(['\"])([^'\"]+)\1", b" ".join(arg.text for arg in args))
        if named:
            return [named.group(2).decode("utf-8", "replace")]
        return [_literal_topic(args[0], source, constants)]
    if broker == "rabbitmq" and method.lower() in {"publish", "publishwithcontext"}:
        return [_literal_topic(args[1], source, constants)] if len(args) > 1 else []
    if broker == "rabbitmq" and method.lower() == "queue_declare":
        return [_literal_topic(args[0], source, constants)]
    return [_literal_topic(args[0], source, constants)]


def _raw_string_end(text: str, start: int) -> int:
    """Where the triple-quoted string opening at `start` ends. It has no escapes and may hold quotes and comment marks."""
    end = text.find('"""', start + 3)
    return len(text) if end < 0 else end + 3


def _split_top_level(text: str) -> list[str]:
    """`text` cut at the commas outside strings and brackets: `a = "x", b = {"y", "z"}` is two parts."""
    parts, depth, start, quote, index = [], 0, 0, False, 0
    while index < len(text):
        char = text[index]
        if quote:
            index += 2 if char == "\\" else 1
            quote = quote and not (char == '"')
            continue
        if text.startswith('"""', index):
            index = _raw_string_end(text, index)
            continue
        if char == '"':
            quote = True
        elif char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index])
            start = index + 1
        index += 1
    parts.append(text[start:])
    return parts


def _strip_comments(text: str) -> str:
    """`text` with the `/* */` and `//` comments outside strings turned into spaces."""
    out, index, quote = [], 0, False
    while index < len(text):
        char, pair = text[index], text[index:index + 2]
        if quote:
            out.append(text[index:index + 2] if char == "\\" else char)
            index += 2 if char == "\\" else 1
            quote = char != '"'
        elif text.startswith('"""', index):
            end = _raw_string_end(text, index)
            out.append(text[index:end])
            index = end
        elif pair == "/*":
            end = text.find("*/", index + 2)
            index = len(text) if end < 0 else end + 2
            out.append(" ")
        elif pair == "//":
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
            out.append(" ")
        else:
            quote = char == '"'
            out.append(char)
            index += 1
    return "".join(out)


def _is_placeholder(name: str, language: str) -> bool:
    """`${...}` and `#{...}` are resolved by Spring at run time; in Kotlin `$name` and `${...}` are string templates.
    A `$` in a Java name is an ordinary character."""
    if "#{" in name or "${" in name:
        return True
    return language == "kotlin" and re.search(r"\$[^\W\d]", name) is not None


def _spring_listener_destinations(arguments: str, attribute: str, language: str = "java") -> list[str]:
    """The literal names in `attribute = "a"` or `attribute = {"a", "b"}` (Kotlin: `["a", "b"]`). An element that is
    not one whole string (`"a." + SUFFIX`, a constant) or that holds a placeholder is not a name."""
    names = []
    for part in _split_top_level(_strip_comments(arguments)):
        # split once and strip: a `\s*(.*?)\s*` pattern backtracks quadratically over a long run of spaces
        name, equals, value = part.partition("=")
        if not equals or name.strip() != attribute:
            continue
        value = value.strip()
        if value.startswith("{") and value.endswith("}") or value.startswith("[") and value.endswith("]"):
            elements = _split_top_level(value[1:-1])
        else:
            elements = [value]
        for element in elements:
            literal = _ANNOTATION_STRING.fullmatch(element.strip())
            if literal is None and language == "kotlin":
                literal = _KOTLIN_RAW_STRING.fullmatch(element.strip())
            if literal and literal.group(1) and not _is_placeholder(literal.group(1), language):
                names.append(literal.group(1))
    return names


def _link(producers, consumers):
    grouped = defaultdict(lambda: {"producers": [], "consumers": []})
    for row in producers:
        grouped[(row["broker"], row["destination_type"], row["destination"])]["producers"].append(row)
    for row in consumers:
        grouped[(row["broker"], row["destination_type"], row["destination"])]["consumers"].append(row)
    links = []
    for (broker, destination_type, destination), pair in sorted(grouped.items()):
        if pair["producers"] and pair["consumers"]:
            confidence = "matched" if all(row.get("confidence") == "matched"
                                           for row in pair["producers"] + pair["consumers"]) else "inferred"
            links.append({"broker": broker, "destination_type": destination_type, "destination": destination,
                          "producers": pair["producers"], "consumers": pair["consumers"],
                          "evidence_type": "static", "source": "tree-sitter", "confidence": confidence,
                          "note": "literal destination match; runtime delivery and broker routing are not verified"})
    return links


def _contract_links(contracts, producers, consumers):
    protocol_brokers = {
        "kafka": "kafka", "amqp": "rabbitmq", "amqps": "rabbitmq",
        "amqp0-9-1": "rabbitmq", "amqp1": "rabbitmq",
        "redis": "redis", "rediss": "redis", "nats": "nats",
        "nats-ws": "nats", "nats+tls": "nats",
    }
    sites_by_key = {}
    for role, rows in (("send", producers), ("receive", consumers)):
        for row in rows:
            sites_by_key.setdefault((row["broker"], role, row["destination"]), []).append(row)
    links = []
    seen = set()
    for contract in contracts:
        for protocol in contract.get("protocols") or []:
            broker = protocol_brokers.get(protocol.casefold())
            if broker is None:
                continue
            for site in sites_by_key.get((broker, contract["action"], contract["channel"]), []):
                key = (contract["file"], contract["line"], site["file"], site["line"], contract["action"])
                if key in seen:
                    continue
                seen.add(key)
                links.append({"contract_file": contract["file"], "contract_line": contract["line"],
                              "operation_id": contract.get("operation_id"), "channel": contract["channel"],
                              "action": contract["action"], "protocol": protocol, "broker": broker,
                              "code_file": site["file"], "code_line": site["line"], "symbol": site.get("symbol"),
                              "evidence_type": "contract-code-candidate", "confidence": "matched",
                              "note": "exact channel and destination match; runtime delivery is not verified"})
    return sorted(links, key=lambda row: (row["contract_file"], row["contract_line"], row["code_file"], row["code_line"]))


def extract_event_messaging(repo: Path, ignored_paths=None) -> dict:
    from aletheore.asyncapi_contracts import extract_asyncapi_contracts

    asyncapi = extract_asyncapi_contracts(repo, ignored_paths)
    producers, consumers, skipped, unresolved = [], [], [], []
    checked_files = 0
    broker_names = set()
    omitted_sites = 0
    for path in _iter_source_files(repo, ignored_paths):
        entry = _LANGUAGES.get(path.suffix)
        if entry is None:
            continue
        language, grammar = entry
        try:
            if path.stat().st_size > _MAX_BYTES:
                skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "file too large"})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "unreadable"})
            continue
        brokers = [name for name, markers in _BROKER_MARKERS.items() if any(marker in source.lower() for marker in markers)]
        # a listener annotation is read on its own: its name must not make the file a RabbitMQ one for call sites
        rabbit_listener = language in {"java", "kotlin"} and b"rabbitlistener" in source.lower()
        if not brokers and not rabbit_listener:
            continue
        tree = None
        bullmq_constructors = {}
        bullmq_bindings = {}
        bullmq_destinations = {}
        if "bullmq" in brokers:
            if language in {"javascript", "typescript"}:
                tree = Parser(grammar).parse(source)
                bullmq_bindings = _bullmq_local_bindings(tree.root_node, source, module=path.suffix.lower() in {".mjs", ".mts"})
                bullmq_constructors = _bullmq_constructors(tree.root_node, source, bullmq_bindings)
            if not bullmq_constructors:
                brokers.remove("bullmq")
        if not brokers and not rabbit_listener:
            continue
        broker_names.update(brokers)
        if rabbit_listener:
            broker_names.add("rabbitmq")
        checked_files += 1
        call_brokers = [broker for broker in brokers if broker not in {"bullmq", "jms"}]
        if len(call_brokers) > 1:
            skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "multiple broker libraries; destination calls are ambiguous"})
            # a listener annotation names its own broker, so a Java or Kotlin file is still read for those
            if not bullmq_constructors and language not in {"java", "kotlin"}:
                continue
            call_brokers = []
        tree = tree if tree is not None else Parser(grammar).parse(source)
        constants = _string_constants(tree.root_node, source)
        if tree.root_node.has_error:
            skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "parse errors; partial results"})
        rel = path.relative_to(repo).as_posix()
        for node in _walk_nodes(tree.root_node):
            if node.type not in _CALL_TYPES:
                continue
            if node.type == "new_expression":
                if not bullmq_constructors:
                    continue
                key = _bullmq_constructor_key(node.child_by_field_name("constructor"), source)
                candidates = bullmq_constructors.get(key)
                if not candidates:
                    continue
                local = _bullmq_binding(node, key, bullmq_bindings)
                values = local.get((key[0],), set())
                methods = {candidates.get(origin.id) if origin is not None else None for origin in values}
                method = next(iter(methods)) if len(methods) == 1 else None
                if method is None or (len(key) == 2 and key in local):
                    continue
                _, receiver, args = _call_parts(node, source)
                site_brokers = ["bullmq"]
            else:
                method, receiver, args = _call_parts(node, source)
                site_brokers = call_brokers
            if not method:
                continue
            for broker in site_brokers:
                role = _receiver_role(broker, method, receiver)
                if broker == "redis" and method.lower() in {"rediscommand", "redisasynccommand"}:
                    commands = [_literal_topic(arg, source, constants) or "" for arg in args]
                    role = ("producer" if any(value.upper().startswith("PUBLISH ") for value in commands)
                            else "consumer" if any(value.upper().startswith(("SUBSCRIBE ", "PSUBSCRIBE ")) for value in commands)
                            else None)
                if role is None:
                    continue
                destinations = _destinations(broker, role, method, args, receiver, source,
                                             constants,
                                             bullmq_bindings=bullmq_bindings, bullmq_destinations=bullmq_destinations)
                if not destinations:
                    unresolved.append({"broker": broker, "file": rel, "line": node.start_point.row + 1,
                                       "operation": method, "reason": "destination is dynamic or unsupported"})
                for destination in destinations:
                    if not destination:
                        continue
                    if len(producers) + len(consumers) >= _MAX_SITES:
                        omitted_sites += 1
                        continue
                    symbol = _symbol(node, source)
                    parent = node.parent
                    while symbol is None and parent is not None:
                        if parent.type in {"function_definition", "function_declaration", "method_definition", "method_declaration", "function_item", "method"}:
                            name = parent.child_by_field_name("name")
                            symbol = _text(name, source) if name else None
                        parent = parent.parent
                    row = {"broker": broker, "destination": destination, "file": rel,
                           "destination_type": ("routing_key" if broker == "rabbitmq" and method.lower() in {"basic_publish", "publish"}
                                                else "queue" if broker == "rabbitmq" and method.lower() in {"send_to_queue", "sendtoqueue", "basic_consume", "consume"}
                                                else "destination" if broker == "rabbitmq"
                                                else {"kafka": "topic", "redis": "channel", "nats": "subject", "bullmq": "queue"}[broker]),
                           "line": node.start_point.row + 1, "symbol": symbol,
                           "operation": method, "evidence_type": "static", "source": "tree-sitter",
                           "confidence": ("inferred" if broker == "kafka" and method.lower() in {"send", "sendmessage", "produce", "produceasync", "subscribe", "subscribetopics"}
                                          and not any(token in receiver.lower() for token in ("producer", "consumer", "template", "writer", "kafka", "subscriber"))
                                          else "matched")}
                    (producers if role == "producer" else consumers).append(row)
        if rabbit_listener or language in {"java", "kotlin"} and ("rabbitmq" in brokers or "jms" in brokers):
            for node in _walk_nodes(tree.root_node):
                if node.type != "annotation":
                    continue
                match = _SPRING_LISTENER.fullmatch(_text(node, source))
                if not match:
                    continue
                broker, attribute = _SPRING_LISTENERS[match.group(1)]
                for destination in _spring_listener_destinations(match.group(2), attribute, language):
                    if len(producers) + len(consumers) >= _MAX_SITES:
                        omitted_sites += 1
                        continue
                    consumers.append({"broker": broker, "destination": destination, "file": rel,
                                      "line": node.start_point.row + 1, "symbol": None,
                                      "destination_type": "queue", "operation": match.group(1),
                                      "evidence_type": "static", "source": "tree-sitter", "confidence": "matched"})
        if language in {"java", "kotlin"} and "kafka" in brokers:
            for node in _walk_nodes(tree.root_node):
                if node.type != "annotation":
                    continue
                annotation = _text(node, source)
                match = _JAVA_ANNOTATION.fullmatch(annotation)
                if not match:
                    continue
                for _, destination in re.findall(r"(?:topics?|topic)\s*=\s*[\[{]?\s*(['\"])([^'\"]+)\1", match.group(1)):
                    if len(producers) + len(consumers) >= _MAX_SITES:
                        omitted_sites += 1
                        continue
                    consumers.append({"broker": "kafka", "destination": destination, "file": rel,
                                      "line": node.start_point.row + 1, "symbol": None,
                                      "destination_type": "topic", "operation": "KafkaListener",
                                      "evidence_type": "static", "source": "tree-sitter", "confidence": "matched"})
    def unique(rows):
        by_location = {}
        for row in rows:
            key = (row["broker"], row["destination"], row["file"], row["line"], row["operation"])
            by_location.setdefault(key, row)
        return sorted(by_location.values(), key=lambda row: (row["broker"], row["destination"], row["file"], row["line"]))

    producers, consumers = unique(producers), unique(consumers)
    unresolved = list({(row["broker"], row["file"], row["line"], row["operation"]): row for row in unresolved}.values())
    links = _link(producers, consumers)
    contract_links = _contract_links(asyncapi["operations"], producers, consumers)
    return {"checked": True, "brokers": sorted(broker_names),
            "producers": producers, "consumers": consumers, "links": links[:_MAX_LINKS],
            "asyncapi_contracts": asyncapi["operations"], "contract_links": contract_links[:_MAX_LINKS],
            "asyncapi_coverage": {**asyncapi["coverage"], "contract_links_found": len(contract_links),
                                  "contract_links_truncated": len(contract_links) > _MAX_LINKS},
            "coverage": {"files_with_broker_markers": checked_files, "files_skipped": skipped,
                         "producer_sites": len(producers), "consumer_sites": len(consumers),
                         "unresolved_sites": unresolved[:_MAX_LINKS], "unresolved_site_count": len(unresolved),
                         "unresolved_sites_truncated": len(unresolved) > _MAX_LINKS,
                         "links_total": len(links), "links_truncated": len(links) > _MAX_LINKS,
                         "truncated_sites": omitted_sites}}
