import pytest
from fastapi import HTTPException
from starlette.requests import Request

from aletheore.council.http_body import read_request_body_limited


def _request_with_chunks(chunks):
    remaining = iter(chunks)
    calls = 0

    async def receive():
        nonlocal calls
        calls += 1
        try:
            body, more_body = next(remaining)
        except StopIteration:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": body, "more_body": more_body}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
    }
    return Request(scope, receive), lambda: calls


@pytest.mark.asyncio
async def test_request_body_reader_accepts_exact_limit_across_chunks():
    request, _calls = _request_with_chunks([(b"123", True), (b"45", False)])

    assert await read_request_body_limited(request, 5, "too large") == b"12345"


@pytest.mark.asyncio
async def test_request_body_reader_stops_at_first_chunk_over_limit():
    request, calls = _request_with_chunks(
        [(b"1234", True), (b"5678", True), (b"never read", False)]
    )

    with pytest.raises(HTTPException) as exc:
        await read_request_body_limited(request, 5, "too large")

    assert exc.value.status_code == 413
    assert exc.value.detail == "too large"
    assert calls() == 2
