"""Read local Backstage catalog entity metadata without resolving remote locations."""
from __future__ import annotations

from pathlib import Path

from aletheore.scanner.graph import _iter_source_files, _rel

MAX_CATALOG_FILES = 2_000   # the byte and entity caps below still bound the work; a 250-service monorepo has 250+ catalog files
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 10_000_000
MAX_ENTITIES = 10_000
_KINDS = {"component", "api", "system", "domain", "resource"}


def normalize_entity_ref(value: str, default_kind: str = "component") -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 512:
        return None
    kind, rest = default_kind, raw
    if ":" in raw:
        kind, rest = raw.split(":", 1)
    if "/" in rest:
        namespace, name = rest.split("/", 1)
    else:
        namespace, name = "default", rest
    if not kind or not namespace or not name or any(ch.isspace() for ch in (kind + namespace + name)):
        return None
    return f"{kind.casefold()}:{namespace.casefold()}/{name.casefold()}"


def extract_service_catalog(repo_path: Path, ignored_paths: list[str] | None = None) -> dict:
    entities, candidate_files, unreadable, oversized = [], [], 0, 0
    total_bytes, files_truncated = 0, False
    for path in _iter_source_files(repo_path, ignored_paths):
        if len(entities) >= MAX_ENTITIES:
            files_truncated = True
            break
        if path.name.casefold() not in {"catalog-info.yaml", "catalog-info.yml"}:
            continue
        rel = _rel(repo_path, path)
        if rel is None:
            continue
        if len(candidate_files) >= MAX_CATALOG_FILES:
            files_truncated = True
            break
        candidate_files.append(rel)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                oversized += 1
                continue
            total_bytes += path.stat().st_size
            if total_bytes > MAX_TOTAL_BYTES:
                total_bytes -= path.stat().st_size
                files_truncated = True
                candidate_files.pop()
                break
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            unreadable += 1
            continue
        try:
            import yaml

            documents = list(yaml.safe_load_all(text))
        except Exception:  # noqa: BLE001 - malformed catalog files are recorded, not fatal to scan
            unreadable += 1
            continue
        for entity in documents:
            if len(entities) >= MAX_ENTITIES:
                files_truncated = True
                break
            if not isinstance(entity, dict):
                continue
            kind = entity.get("kind")
            metadata = entity.get("metadata") or {}
            spec = entity.get("spec") or {}
            if not isinstance(kind, str) or kind.casefold() not in _KINDS or not isinstance(metadata, dict) or not isinstance(spec, dict):
                continue
            name = metadata.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            raw_namespace = metadata.get("namespace")
            namespace = raw_namespace.strip() if isinstance(raw_namespace, str) and raw_namespace.strip() else "default"
            ref = normalize_entity_ref(f"{kind}:{namespace}/{name}")
            if ref is None:
                continue
            entity_row = {
                "ref": ref, "kind": kind, "name": name[:200], "namespace": namespace[:200],
                "file": rel,
            }
            for key in ("type", "lifecycle", "owner", "system", "domain"):
                value = spec.get(key)
                if isinstance(value, str) and value.strip():
                    entity_row[key] = value[:512]
            for source_key, output_key in (("dependsOn", "depends_on"), ("providesApis", "provides_apis"),
                                           ("consumesApis", "consumes_apis")):
                values = spec.get(source_key) or []
                if not isinstance(values, list):
                    continue
                normalized_values = sorted({normalized for item in values if isinstance(item, str)
                                            if (normalized := normalize_entity_ref(item, "api" if output_key != "depends_on" else "component")) is not None})
                if normalized_values:
                    entity_row[output_key] = normalized_values
            entities.append(entity_row)
    return {
        "checked": True,
        "entities": entities,
        "coverage": {
            "catalog_files_seen": len(candidate_files), "entities_found": len(entities),
            "truncated": files_truncated,
            "oversized_files_skipped": oversized, "unreadable_files": unreadable,
            "remote_locations_resolved": False,
        },
    }
