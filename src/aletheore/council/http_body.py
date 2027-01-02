"""Bounded reads for HTTP request bodies handled by Council services."""

from __future__ import annotations

from fastapi import HTTPException, Request


async def read_request_body_limited(request: Request, limit: int, detail: str) -> bytes:
    """Read at most ``limit`` request bytes, rejecting oversize streams as they arrive.

    A Content-Length check is only an early rejection. The streaming count is
    authoritative so chunked requests and incorrect length headers stay bounded.
    """
    if limit < 0:
        raise ValueError("request body limit must be non-negative")
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit():
        normalized = declared.lstrip("0") or "0"
        maximum = str(limit)
        if len(normalized) > len(maximum) or (
            len(normalized) == len(maximum) and normalized > maximum
        ):
            raise HTTPException(status_code=413, detail=detail)

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=detail)
        chunks.append(chunk)
    return b"".join(chunks)
