from __future__ import annotations

from aletheore.trace_evidence.query import _stale, _stored_endpoints


def test_stored_endpoints_and_stale_handle_partial_endpoint_rows():
    stored = {"endpoints": [{"method": "GET", "path": "/health"}, {"file": "app.py"}]}
    grouped = _stored_endpoints(stored)
    assert ("GET", "/health", "") in grouped
    assert ("", "/", "app.py") in grouped
    stale = _stale(stored, [])
    assert stale == [
        {"method": "GET", "path": "/health", "file": None},
        {"method": None, "path": None, "file": "app.py"},
    ]
