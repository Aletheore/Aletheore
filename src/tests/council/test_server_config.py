"""Tests for Council server configuration validation."""

import json

import pytest

from aletheore.council.server_config import load_settings


def test_load_settings_rejects_non_object_config_json(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        load_settings(cfg)


def test_load_settings_rejects_bool_for_int_settings(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"port": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="whole number"):
        load_settings(cfg)
