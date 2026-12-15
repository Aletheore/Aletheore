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
_CALL_TYPES = {"call", "call_expression", "invocation_expression", "scoped_call_expression", "member_call_expression", "method_invocation"}
_BROKER_MARKERS = {
    "kafka": (b"kafka",), "rabbitmq": (b"rabbitmq", b"pika", b"amqp", b"amqplib"),
    "redis": (b"redis",), "nats": (b"nats",),
}
_BROKER_METHODS = {
    "kafka": {"producer": {"send", "sendmessage", "writemessages", "produce", "produceasync"}, "consumer": {"subscribe", "subscribetopics", "readmessage", "receivemessage", "consume"}},
    "rabbitmq": {"producer": {"basic_publish", "publish", "send_to_queue", "sendtoqueue"}, "consumer": {"basic_consume", "consume"}},
    "redis": {"producer": {"publish"}, "consumer": {"subscribe", "psubscribe"}},
    "nats": {"producer": {"publish", "publish_async"}, "consumer": {"subscribe", "queue_subscribe"}},
}
_JAVA_ANNOTATION = re.compile(r"@(?:org\.springframework\.kafka\.annotation\.)?KafkaListener\s*\(([^)]*)\)", re.S)


def _call_parts(node, source):
    name = node.child_by_field_name("name")
    function = node.child_by_field_name("function")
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


def _literal_topic(node, source):
    while node is not None and node.type in {"value_argument", "argument", "array_element_initializer", "parenthesized_expression"} and len(node.named_children) == 1:
        node = node.named_children[0]
    value = _literal(node, source)
    if value is None:
        return None
    value = value.strip()
    return value if value and len(value) <= 512 and not any(ord(c) < 32 for c in value) else None


def _receiver_role(broker, method, receiver):
    lowered = receiver.lower()
    if any(token in lowered for token in ("producer", "template", "writer")):
        return "producer"
    if any(token in lowered for token in ("consumer", "reader", "subscriber")):
        return "consumer"
    candidates = [role for role, names in _BROKER_METHODS[broker].items() if method.lower() in names]
    return candidates[0] if len(candidates) == 1 else None


def _destinations(broker, role, method, args, receiver, source):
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
            command = _literal_topic(arg, source)
            match = re.match(r"(?:PUBLISH|SUBSCRIBE|PSUBSCRIBE)\s+([^\s]+)", command or "", re.I)
            if match:
                return [match.group(1)]
    if broker == "kafka" and first.type in {"object", "array", "map_literal"}:
        text = _text(first, source)
        matches = re.findall(r"(?:topics?|topic)\s*[:=]\s*(['\"])([^'\"]+)\1", text, re.I)
        if matches:
            return [value for _, value in matches]
    if broker == "kafka" and role == "consumer" and method.lower() in {"subscribe", "subscribetopics"}:
        arg_text = b" ".join(arg.text for arg in args)
        if re.search(rb"topics?\s*=", arg_text):
            quoted = re.findall(rb"(['\"])([^'\"]+)\1", arg_text)
            return [value.decode("utf-8", "replace") for _, value in quoted]
        if first.type in {"array", "list", "list_literal", "tuple_expression"}:
            return [value for item in _walk_nodes(first) if (value := _literal_topic(item, source))]
    if broker == "redis" and role == "consumer" and method.lower() in {"subscribe", "psubscribe"}:
        if first.type in {"array", "array_creation_expression", "list", "list_literal"}:
            return [value for item in _walk_nodes(first) if (value := _literal_topic(item, source))]
    if broker == "rabbitmq" and method.lower() == "basic_publish":
        # First positional arg is exchange, second is routing key in common clients.
        named = re.search(rb"routing_key\s*=\s*(['\"])([^'\"]+)\1", b" ".join(arg.text for arg in args))
        if named:
            return [named.group(2).decode("utf-8", "replace")]
        if len(args) > 1 and args[1].type not in {"keyword_argument", "pair"}:
            return [_literal_topic(args[1], source)]
        return []
    if broker == "rabbitmq" and method.lower() == "basic_consume":
        named = re.search(rb"queue\s*=\s*(['\"])([^'\"]+)\1", b" ".join(arg.text for arg in args))
        if named:
            return [named.group(2).decode("utf-8", "replace")]
        return [_literal_topic(args[0], source)]
    if broker == "rabbitmq" and method.lower() == "publish":
        return [_literal_topic(args[1], source)] if len(args) > 1 else []
    if broker == "rabbitmq" and method.lower() == "queue_declare":
        return [_literal_topic(args[0], source)]
    return [_literal_topic(args[0], source)]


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


def extract_event_messaging(repo: Path, ignored_paths=None) -> dict:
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
        if not brokers:
            continue
        broker_names.update(brokers)
        checked_files += 1
        if len(brokers) > 1:
            skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "multiple broker libraries; destination calls are ambiguous"})
            continue
        tree = Parser(grammar).parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": path.relative_to(repo).as_posix(), "reason": "parse errors; partial results"})
        rel = path.relative_to(repo).as_posix()
        for node in _walk_nodes(tree.root_node):
            if node.type not in _CALL_TYPES:
                continue
            method, receiver, args = _call_parts(node, source)
            if not method:
                continue
            for broker in brokers:
                role = _receiver_role(broker, method, receiver)
                if broker == "redis" and method.lower() in {"rediscommand", "redisasynccommand"}:
                    commands = [_literal_topic(arg, source) or "" for arg in args]
                    role = ("producer" if any(value.upper().startswith("PUBLISH ") for value in commands)
                            else "consumer" if any(value.upper().startswith(("SUBSCRIBE ", "PSUBSCRIBE ")) for value in commands)
                            else None)
                if role is None:
                    continue
                destinations = _destinations(broker, role, method, args, receiver, source)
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
                                                else {"kafka": "topic", "redis": "channel", "nats": "subject"}[broker]),
                           "line": node.start_point.row + 1, "symbol": symbol,
                           "operation": method, "evidence_type": "static", "source": "tree-sitter",
                           "confidence": ("inferred" if broker == "kafka" and method.lower() in {"send", "sendmessage", "produce", "produceasync", "subscribe", "subscribetopics"}
                                          and not any(token in receiver.lower() for token in ("producer", "consumer", "template", "writer", "kafka", "subscriber"))
                                          else "matched")}
                    (producers if role == "producer" else consumers).append(row)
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
    return {"checked": True, "brokers": sorted(broker_names),
            "producers": producers, "consumers": consumers, "links": links[:_MAX_LINKS],
            "coverage": {"files_with_broker_markers": checked_files, "files_skipped": skipped,
                         "producer_sites": len(producers), "consumer_sites": len(consumers),
                         "unresolved_sites": unresolved[:_MAX_LINKS], "unresolved_site_count": len(unresolved),
                         "unresolved_sites_truncated": len(unresolved) > _MAX_LINKS,
                         "links_total": len(links), "links_truncated": len(links) > _MAX_LINKS,
                         "truncated_sites": omitted_sites}}
