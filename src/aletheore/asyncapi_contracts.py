"""Extract local AsyncAPI channel operations as event-contract evidence.

This reads checked-in JSON/YAML only. It never resolves remote references or
infers that a contract operation is implemented or used at runtime.
"""
from __future__ import annotations

import re
from pathlib import Path

from aletheore.contract_routes import parse_contract_document
from aletheore.scanner.detect import _iter_source_files

_FILE = re.compile(r"(?:^|[-_.])async[-_]?api(?:[-_.][\w.-]+)?\.(?:json|ya?ml)$", re.I)
_MAX_FILES = 100
_MAX_CANDIDATES = 2_000
_MAX_BYTES = 4_000_000
_MAX_TOTAL_BYTES = 32_000_000
_MAX_OPERATIONS = 50_000
_SUPPORTED_SUFFIXES = {".json", ".yaml", ".yml"}


def _pointer(document: dict, ref: object) -> dict | None:
    if not isinstance(ref, str) or not ref.startswith("#/") or len(ref) > 1024:
        return None
    current = document
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current if isinstance(current, dict) else None


def _message_names(document: dict, values) -> tuple[list[str], int]:
    if isinstance(values, dict):
        values = values.get("oneOf", [values])
    if not isinstance(values, list):
        return [], 0
    names, unresolved = set(), 0
    for message in values:
        if not isinstance(message, dict):
            continue
        ref = message.get("$ref")
        target = _pointer(document, ref) if ref else message
        if target is None:
            unresolved += 1
            continue
        name = target.get("name") or target.get("title")
        if isinstance(name, str) and name.strip():
            names.add(name.strip()[:256])
    return sorted(names), unresolved


def _resolve_object(document: dict, value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    ref = value.get("$ref")
    if not ref:
        return value
    target = _pointer(document, ref)
    if target is None:
        return None
    return {**target, **{key: item for key, item in value.items() if key != "$ref"}}


def _protocols(document: dict, *levels) -> list[str]:
    values = set()
    servers = document.get("servers")
    if isinstance(servers, dict):
        for server in servers.values():
            if isinstance(server, dict) and isinstance(server.get("protocol"), str):
                values.add(server["protocol"].casefold())
    for level in levels:
        if not isinstance(level, dict):
            continue
        bindings = level.get("bindings")
        if isinstance(bindings, dict):
            values.update(str(key).casefold() for key in bindings)
        refs = level.get("servers")
        if isinstance(refs, list) and isinstance(servers, dict):
            for ref in refs:
                if isinstance(ref, str) and isinstance(servers.get(ref), dict):
                    protocol = servers[ref].get("protocol")
                    if isinstance(protocol, str):
                        values.add(protocol.casefold())
    return sorted(values)


def _line_for(text: str, value: str) -> int:
    index = text.find(value)
    return text.count("\n", 0, index) + 1 if index >= 0 else 1


def extract_asyncapi_contracts(repo: Path, ignored_paths=None) -> dict:
    operations, unreadable, unresolved = [], [], 0
    specs_seen, candidates_seen, total_bytes, truncated = 0, 0, 0, False
    for path in _iter_source_files(repo, ignored_paths):
        if path.suffix.casefold() not in _SUPPORTED_SUFFIXES:
            continue
        if candidates_seen >= _MAX_CANDIDATES:
            truncated = True
            break
        candidates_seen += 1
        rel = path.relative_to(repo).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                if _FILE.search(path.name):
                    unreadable.append({"file": rel, "reason": "file too large"})
                continue
            total_bytes += path.stat().st_size
            if total_bytes > _MAX_TOTAL_BYTES:
                total_bytes -= path.stat().st_size
                truncated = True
                break
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            if _FILE.search(path.name):
                unreadable.append({"file": rel, "reason": "unreadable"})
            continue
        if not _FILE.search(path.name) and not re.search(r"(?m)^\s*asyncapi\s*:", text[:262_144]) and not re.search(r'"asyncapi"\s*:', text[:262_144]):
            continue
        specs_seen += 1
        if specs_seen > _MAX_FILES:
            specs_seen -= 1
            truncated = True
            break
        document = parse_contract_document(text, rel)
        if not isinstance(document, dict) or not isinstance(document.get("asyncapi"), str):
            unreadable.append({"file": rel, "reason": "invalid or unsupported AsyncAPI document"})
            continue

        def add(operation, channel, action, *levels):
            nonlocal unresolved, truncated
            if not isinstance(operation, dict) or not isinstance(channel, dict):
                unresolved += 1
                return
            address = channel.get("address") or channel.get("name")
            if not isinstance(address, str) or not address:
                unresolved += 1
                return
            if len(operations) >= _MAX_OPERATIONS:
                truncated = True
                return
            op_id = operation.get("operationId")
            messages, unresolved_messages = _message_names(document, operation.get("message", operation.get("messages")))
            unresolved += unresolved_messages
            row = {"file": rel, "line": _line_for(text, str(op_id or address)), "channel": address[:1024],
                   "action": action, "messages": messages,
                   "evidence_type": "contract", "source": "asyncapi", "confidence": "matched"}
            if isinstance(op_id, str) and op_id:
                row["operation_id"] = op_id[:512]
            protocols = _protocols(document, channel, *levels)
            if protocols:
                row["protocols"] = protocols
            operations.append(row)

        channels = document.get("channels")
        channels = channels if isinstance(channels, dict) else {}
        version = document.get("asyncapi", "")
        if version.startswith("2."):
            for channel_name, channel in channels.items():
                if not isinstance(channel, dict):
                    unresolved += 1
                    continue
                if "$ref" in channel:
                    resolved = _pointer(document, channel["$ref"])
                    if resolved is None:
                        unresolved += 1
                        continue
                    channel = {**resolved, **{k: v for k, v in channel.items() if k != "$ref"}}
                channel = {**channel, "address": channel_name}
                for action in ("publish", "subscribe"):
                    if action in channel:
                        operation = _resolve_object(document, channel[action])
                        if operation is None:
                            unresolved += 1
                            continue
                        add(operation, channel, "send" if action == "publish" else "receive", operation)
        elif version.startswith("3."):
            definitions = document.get("operations")
            if not isinstance(definitions, dict):
                definitions = {}
            for operation in definitions.values():
                operation = _resolve_object(document, operation)
                if not isinstance(operation, dict):
                    unresolved += 1
                    continue
                action = operation.get("action")
                if action not in {"send", "receive"}:
                    unresolved += 1
                    continue
                channel = operation.get("channel")
                if isinstance(channel, dict) and "$ref" in channel:
                    channel = _pointer(document, channel["$ref"])
                add(operation, channel, action, operation)
        else:
            unreadable.append({"file": rel, "reason": "unsupported AsyncAPI version"})
    return {"operations": operations,
            "coverage": {"candidate_files_seen": candidates_seen, "specifications_seen": specs_seen,
                         "operations_found": len(operations),
                         "unresolved_operations": unresolved, "unreadable_files": unreadable,
                         "truncated": truncated, "external_references_resolved": False}}
