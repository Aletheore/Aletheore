"""Compile named framework taint models into Semgrep's per-rule YAML format."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import yaml

_SOURCE_REFERENCE = "taint_source_models"
_SANITIZER_REFERENCE = "taint_sanitizer_models"


def materialize_semgrep_rules(
    rules_dir: Path,
    models_path: Path,
    output_parent: Path | None = None,
    *,
    combined_config: bool = False,
) -> Path:
    """Expand shared rule metadata into a deterministic, Semgrep-ready directory.

    Semgrep does not share taint sources or sanitizers across independent rule
    files. The registry keeps those patterns in one model file and this step
    expands references before invoking Semgrep. Unreferenced rules are copied
    unchanged, preserving existing rule behavior.
    """
    rules_dir = Path(rules_dir)
    models_path = Path(models_path)
    output_parent = Path(output_parent or tempfile.gettempdir())
    models_document = yaml.safe_load(models_path.read_text(encoding="utf-8")) or {}
    models = models_document.get("models")
    if not isinstance(models, dict):
        raise ValueError(f"taint model registry has no models mapping: {models_path}")

    def model_fragments(reference: str, field: str) -> list:
        model = models.get(reference)
        if not isinstance(model, dict):
            raise ValueError(f"unknown taint model {reference!r} in {models_path}")
        fragments = model.get(field, [])
        if not isinstance(fragments, list):
            raise ValueError(f"taint model {reference!r} field {field!r} must be a list")
        return fragments

    source_files = sorted(rules_dir.glob("*.yaml"))
    digest = hashlib.sha256()
    digest.update(Path(__file__).read_bytes())
    digest.update(models_path.read_bytes())
    documents: list[tuple[Path, dict]] = []
    for source_path in source_files:
        source_bytes = source_path.read_bytes()
        digest.update(source_path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(source_bytes)
        document = yaml.safe_load(source_bytes) or {}
        rules = document.get("rules", [])
        if not isinstance(rules, list):
            raise ValueError(f"Semgrep rules must be a list: {source_path}")
        for rule in rules:
            metadata = rule.get("metadata") or {}
            if not isinstance(metadata, dict):
                continue
            for reference_key, field in (
                (_SOURCE_REFERENCE, "pattern-sources"),
                (_SANITIZER_REFERENCE, "pattern-sanitizers"),
            ):
                references = metadata.pop(reference_key, [])
                if not isinstance(references, list) or not all(isinstance(item, str) for item in references):
                    raise ValueError(f"{reference_key} must be a list of model names in {source_path}")
                inherited = [fragment for reference in references for fragment in model_fragments(reference, field)]
                if inherited:
                    rule[field] = inherited + list(rule.get(field, []))
        documents.append((source_path, document))

    output = output_parent / f"aletheore-semgrep-rules-{digest.hexdigest()}"
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    compiled_rules: list[dict] = []
    for source_path, document in documents:
        compiled_rules.extend(document.get("rules", []))
        destination = output / source_path.name
        content = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        if destination.exists() and destination.read_text(encoding="utf-8") == content:
            continue
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output, prefix=f".{destination.name}.", suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        os.replace(temporary, destination)

    if combined_config:
        # Loading hundreds of small config files is measurably slower than
        # loading the same rules from one config. Keep the per-file documents
        # above for fixture inspection, and give repository scans a single
        # deterministic config so all rules still run in one Semgrep process.
        combined = output.with_suffix(".yaml")
        combined_content = yaml.safe_dump({"rules": compiled_rules}, sort_keys=False, allow_unicode=True)
        if not combined.exists() or combined.read_text(encoding="utf-8") != combined_content:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=output_parent,
                prefix=f".{combined.name}.", suffix=".tmp", delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(combined_content)
            os.replace(temporary, combined)
    return output
