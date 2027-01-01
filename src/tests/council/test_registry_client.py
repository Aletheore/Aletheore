from __future__ import annotations

import pytest

from aletheore.council.identity import Keystore
from aletheore.council.registry_client import RegistryClient


class _FakeResp:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self.headers = {}
        self._payload = payload

    def json(self):
        return self._payload


class _FakeHttp:
    def __init__(self, resp: _FakeResp):
        self._resp = resp

    def request(self, method: str, path: str, headers=None):
        return self._resp


def test_call_handles_non_dict_json_error_payload(tmp_path):
    ident = Keystore(tmp_path / "k").load_or_create("host")
    for payload in (["err"], "boom", None, 123):
        client = RegistryClient(_FakeHttp(_FakeResp(502, payload)), ident, ident.public().sign_vk, clock=lambda: 100.0)
        with pytest.raises(ConnectionError, match="the registry answered 502"):
            client.claim()


def test_call_surfaces_dict_error_detail(tmp_path):
    ident = Keystore(tmp_path / "k").load_or_create("host")
    client = RegistryClient(_FakeHttp(_FakeResp(429, {"detail": "rate limited"})), ident, ident.public().sign_vk, clock=lambda: 100.0)
    with pytest.raises(ConnectionError, match="rate limited"):
        client.claim()


def test_call_ignores_nonfinite_registry_time_header(tmp_path):
    ident = Keystore(tmp_path / "k").load_or_create("host")
    for bad in ("nan", "inf", "-inf"):
        resp = _FakeResp(401, {"detail": "clock skew"})
        resp.headers = {"x-registry-time": bad}
        client = RegistryClient(_FakeHttp(resp), ident, ident.public().sign_vk, clock=lambda: 100.0)
        with pytest.raises(ConnectionError):
            client.claim()
        assert client.offset == 0.0
