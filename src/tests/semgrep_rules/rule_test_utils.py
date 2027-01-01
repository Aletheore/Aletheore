"""Helpers for standalone Semgrep rule tests that use shared taint models."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path


SRC = Path(__file__).resolve().parents[2]
TAINT_MODELS = SRC / "aletheore" / "static_analysis" / "taint_models.yaml"
TAINT_COMPILER_PATH = SRC / "aletheore" / "static_analysis" / "taint_models.py"


def _load_compiler():
    """Load the production compiler without importing Aletheore's full package."""
    if importlib.util.find_spec("yaml") is None:
        # The isolated Semgrep job installs ruamel.yaml, not Aletheore's
        # PyYAML dependency. Provide the small compatibility surface the
        # production compiler uses so both environments run the same logic.
        from io import StringIO
        from ruamel.yaml import YAML

        class _YamlCompat:
            @staticmethod
            def safe_load(value):
                return YAML(typ="safe").load(value)

            @staticmethod
            def safe_dump(value, *, sort_keys=False, allow_unicode=True):
                parser = YAML(typ="safe")
                parser.default_flow_style = False
                parser.allow_unicode = allow_unicode
                parser.sort_base_mapping_type_on_output = sort_keys
                output = StringIO()
                parser.dump(value, output)
                return output.getvalue()

        sys.modules["yaml"] = _YamlCompat

    spec = importlib.util.spec_from_file_location("aletheore_semgrep_test_taint_models", TAINT_COMPILER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load shared taint compiler: {TAINT_COMPILER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.materialize_semgrep_rules


_MATERIALIZE = _load_compiler()


def materialize_rule(rule_path: Path, output_parent: Path) -> Path:
    """Compile one rule with the exact shared models used by production scans."""
    output_parent = Path(output_parent)
    source = output_parent / "rule-source"
    source.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(rule_path, source / rule_path.name)
    compiled = _MATERIALIZE(source, TAINT_MODELS, output_parent / "compiled-rules")
    return compiled / rule_path.name
