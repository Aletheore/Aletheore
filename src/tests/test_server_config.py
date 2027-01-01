import json

import pytest

from aletheore.council.server_config import load_settings


@pytest.mark.parametrize("bad_value", [123, True, None, {"a": 1}])
def test_load_settings_rejects_non_list_trusted_proxies(tmp_path, bad_value):
    cfg = tmp_path / "server.json"
    cfg.write_text(json.dumps({"trusted_proxies": bad_value}), encoding="utf-8")
    with pytest.raises(ValueError, match="trusted_proxies must be a list"):
        load_settings(cfg)
