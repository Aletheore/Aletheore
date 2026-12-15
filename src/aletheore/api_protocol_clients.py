"""Static links from generated protocol client calls to contract operations."""
from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_MAX_BYTES = 2 * 1024 * 1024
_MAX_FILES = 50_000
_MAX_LINKS = 50_000
_RECEIVER = re.compile(r"\b([A-Za-z_$][\w$]*)\s*(?:\.|->)\s*([A-Za-z_$][\w$]*)\s*(?:Async)?\s*\(")
_CLIENT_MARKER = re.compile(r"grpc|protobuf|tonic|proto\.[A-Za-z_]*Client|\b(?:stub|client|blockingStub|futureStub|asyncStub)\b", re.I)


def _canonical(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def map_grpc_clients(repo: Path, endpoints: dict, ignored_paths=None) -> dict:
    contracts = [endpoint for endpoint in endpoints.get("endpoints", [])
                 if endpoint.get("protocol") == "rpc" and endpoint.get("framework") == "protobuf"]
    by_method: dict[str, list[dict]] = {}
    for endpoint in contracts:
        rpc = (endpoint.get("operationId") or endpoint.get("handler") or "").rsplit(".", 1)[-1]
        if rpc:
            by_method.setdefault(_canonical(rpc), []).append(endpoint)

    calls, links, skipped = [], [], []
    candidates_seen, truncated = 0, False
    for path in _iter_source_files(repo, ignored_paths):
        if path.suffix.casefold() == ".proto":
            continue
        if candidates_seen >= _MAX_FILES or len(links) >= _MAX_LINKS:
            truncated = True
            break
        candidates_seen += 1
        rel = path.relative_to(repo).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                skipped.append({"file": rel, "reason": "file too large"})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({"file": rel, "reason": "unreadable"})
            continue
        text = source.decode("utf-8", "replace")
        if not _CLIENT_MARKER.search(text):
            continue
        for match in _RECEIVER.finditer(text):
            key = _canonical(match.group(2))
            # C# generated clients commonly append Async; retain exact RPC name
            # matching after removing only that generated suffix.
            if key.endswith("async"):
                key = key[:-5]
            targets = by_method.get(key, [])
            if not targets:
                continue
            if len(links) >= _MAX_LINKS:
                truncated = True
                break
            line = text.count("\n", 0, match.start()) + 1
            call = {"file": rel, "line": line, "column": match.start(2) - text.rfind("\n", 0, match.start(2)),
                    "receiver": match.group(1), "method": match.group(2), "rpc": targets[0].get("operationId"),
                    "source": "generated-client-call-candidate", "confidence": "inferred",
                    "evidence_type": "static", "note": "generated RPC method name suggests this contract operation; receiver binding, service identity and runtime invocation are not verified"}
            calls.append(call)
            for endpoint in targets:
                links.append({"call_file": rel, "call_line": line, "call_column": call["column"],
                              "receiver": match.group(1), "call_method": match.group(2),
                              "contract_file": endpoint["file"], "contract_line": endpoint["line"],
                              "service": endpoint.get("service"), "rpc": endpoint.get("operationId"),
                              "evidence_type": "contract-candidate", "source": call["source"],
                              "confidence": "inferred", "ambiguous": len(targets) > 1,
                              "note": call["note"]})
    calls.sort(key=lambda row: (row["file"], row["line"], row["column"], row["method"]))
    links.sort(key=lambda row: (row["call_file"], row["call_line"], row["contract_file"], row["contract_line"]))
    return {"checked": True, "grpc_calls": calls, "grpc_matches": links,
            "coverage": {"contract_operations": len(contracts), "source_files_seen": candidates_seen,
                         "truncated": truncated,
                         "skipped_files": skipped,
                         "limitations": "Generated method-name matches are static candidates; dynamic dispatch, receiver binding and runtime service identity are not established."}}
