"""Extract local AsyncAPI channel operations as event-contract evidence.

This reads checked-in JSON/YAML only. Repository-local references are resolved
within bounded size and file limits; remote references are never fetched. It
does not infer that a contract operation is implemented or used at runtime.
"""
from __future__ import annotations

import re
import posixpath
from pathlib import Path
from urllib.parse import unquote, urlsplit

from aletheore.contract_routes import parse_contract_document
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_FILE = re.compile(r"(?:^|[-_.])async[-_]?api(?:[-_.][\w.-]+)?\.(?:json|ya?ml)$", re.I)
_MAX_FILES = 100
_MAX_CANDIDATES = 2_000
_MAX_BYTES = 4_000_000
_MAX_TOTAL_BYTES = 32_000_000
_MAX_OPERATIONS = 50_000
_SUPPORTED_SUFFIXES = {".json", ".yaml", ".yml"}
_MAX_REFERENCE_FILES = 100
_MAX_REFERENCE_BYTES = 32_000_000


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


class _LocalReferenceResolver:
    """Resolve only repository-local JSON/YAML documents and JSON pointers."""

    def __init__(self, repo: Path, paths):
        self.repo = repo.resolve()
        self.paths = {path.relative_to(repo).as_posix(): path for path in paths}
        self.documents: dict[str, dict] = {}
        self.reference_files_seen = 0
        self.reference_bytes = 0
        self.unresolved_references = 0

    def add_document(self, rel: str, document: dict) -> None:
        self.documents[rel] = document

    def resolve(self, current_rel: str, ref: object):
        if not isinstance(ref, str) or len(ref) > 2048:
            self.unresolved_references += 1
            return None
        try:
            parts = urlsplit(ref)
        except ValueError:
            self.unresolved_references += 1
            return None
        if parts.scheme or parts.netloc or parts.query or parts.path.startswith("/"):
            self.unresolved_references += 1
            return None
        ref_path = unquote(parts.path)
        base = posixpath.dirname(current_rel)
        target_rel = posixpath.normpath(posixpath.join(base, ref_path)) if ref_path else current_rel
        if target_rel in {".", ".."} or target_rel.startswith("../"):
            self.unresolved_references += 1
            return None
        target_rel = Path(target_rel).as_posix()
        target = self.paths.get(target_rel)
        if target is None or target.suffix.casefold() not in _SUPPORTED_SUFFIXES:
            self.unresolved_references += 1
            return None
        try:
            resolved_path = target.resolve(strict=True)
            if not resolved_path.is_relative_to(self.repo):
                self.unresolved_references += 1
                return None
        except (OSError, RuntimeError, ValueError):
            self.unresolved_references += 1
            return None
        document = self.documents.get(target_rel)
        if document is None:
            if self.reference_files_seen >= _MAX_REFERENCE_FILES:
                self.unresolved_references += 1
                return None
            try:
                size = resolved_path.stat().st_size
                if size > _MAX_BYTES or self.reference_bytes + size > _MAX_REFERENCE_BYTES:
                    self.unresolved_references += 1
                    return None
                raw = read_bytes_or_none(resolved_path)
                if raw is None:
                    raise OSError("referenced file could not be read")
                text = raw.decode("utf-8")
            except (OSError, UnicodeError):
                self.unresolved_references += 1
                return None
            parsed = parse_contract_document(text, target_rel)
            if not isinstance(parsed, dict):
                self.unresolved_references += 1
                return None
            document = parsed
            self.documents[target_rel] = document
            self.reference_files_seen += 1
            self.reference_bytes += size
        fragment = unquote(parts.fragment)
        value = document if not fragment else _pointer(document, f"#{fragment}")
        if not isinstance(value, dict):
            self.unresolved_references += 1
            return None
        return value, target_rel


def _message_names(resolver: _LocalReferenceResolver, current_rel: str, values) -> tuple[list[str], int]:
    if isinstance(values, dict):
        if "$ref" in values:
            resolved = _resolve_object(resolver, current_rel, values)
            if resolved is None:
                return [], 1
            values, current_rel = resolved
        values = values.get("oneOf", [values])
    if not isinstance(values, list):
        return [], 0
    names, unresolved = set(), 0
    for message in values:
        if not isinstance(message, dict):
            continue
        resolved = _resolve_object(resolver, current_rel, message)
        if resolved is None:
            unresolved += 1
            continue
        target, _target_rel = resolved
        name = target.get("name") or target.get("title")
        if isinstance(name, str) and name.strip():
            names.add(name.strip()[:256])
    return sorted(names), unresolved


def _resolve_object(resolver: _LocalReferenceResolver, current_rel: str, value: object):
    if not isinstance(value, dict):
        return None
    merged = dict(value)
    seen = set()
    scope = current_rel
    for _ in range(16):
        if "$ref" not in merged:
            return merged, scope
        ref = merged["$ref"]
        if not isinstance(ref, str):
            resolver.unresolved_references += 1
            return None
        marker = (scope, ref)
        if marker in seen:
            resolver.unresolved_references += 1
            return None
        seen.add(marker)
        resolved = resolver.resolve(scope, ref)
        if resolved is None:
            return None
        target, target_rel = resolved
        merged = {**target, **{key: item for key, item in merged.items() if key != "$ref"}}
        scope = target_rel
    resolver.unresolved_references += 1
    return None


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
    source_paths = list(_iter_source_files(repo, ignored_paths))
    resolver = _LocalReferenceResolver(repo, source_paths)
    for path in source_paths:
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
        resolver.add_document(rel, document)

        def add(operation, channel, action, operation_rel, channel_rel, *levels):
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
            messages, unresolved_messages = _message_names(resolver, operation_rel, operation.get("message", operation.get("messages")))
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
                resolved_channel = _resolve_object(resolver, rel, channel)
                if resolved_channel is None:
                    if "$ref" in channel:
                        unresolved += 1
                        continue
                    channel, channel_rel = channel, rel
                else:
                    channel, channel_rel = resolved_channel
                channel = {**channel, "address": channel_name}
                for action in ("publish", "subscribe"):
                    if action in channel:
                        resolved_operation = _resolve_object(resolver, channel_rel, channel[action])
                        if resolved_operation is None:
                            unresolved += 1
                            continue
                        operation, operation_rel = resolved_operation
                        add(operation, channel, "send" if action == "publish" else "receive",
                            operation_rel, channel_rel, operation)
        elif version.startswith("3."):
            definitions = document.get("operations")
            if not isinstance(definitions, dict):
                definitions = {}
            for operation in definitions.values():
                resolved_operation = _resolve_object(resolver, rel, operation)
                if resolved_operation is None:
                    unresolved += 1
                    continue
                operation, operation_rel = resolved_operation
                action = operation.get("action")
                if action not in {"send", "receive"}:
                    unresolved += 1
                    continue
                channel = operation.get("channel")
                if isinstance(channel, dict):
                    resolved_channel = _resolve_object(resolver, operation_rel, channel)
                    if resolved_channel is None:
                        unresolved += 1
                        continue
                    channel, channel_rel = resolved_channel
                else:
                    channel_rel = operation_rel
                add(operation, channel, action, operation_rel, channel_rel, operation)
        else:
            unreadable.append({"file": rel, "reason": "unsupported AsyncAPI version"})
    return {"operations": operations,
            "coverage": {"candidate_files_seen": candidates_seen, "specifications_seen": specs_seen,
                         "operations_found": len(operations),
                         "unresolved_operations": unresolved, "unreadable_files": unreadable,
                         "truncated": truncated, "local_reference_files_seen": resolver.reference_files_seen,
                         "local_reference_bytes_read": resolver.reference_bytes,
                         "unresolved_references": resolver.unresolved_references,
                         "remote_references_resolved": False}}
