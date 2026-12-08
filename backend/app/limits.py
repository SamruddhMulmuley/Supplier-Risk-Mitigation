"""Request body size guard (pure ASGI, so it sees the body before FastAPI parses it).

A declared Content-Length over the limit is refused at once with 413. A body sent without
Content-Length (chunked) is counted as it arrives and refused as soon as it passes the limit,
so a client cannot make the server buffer an unbounded body."""
from __future__ import annotations

import json

from fastapi import HTTPException

from . import config


class BodyTooLarge(HTTPException):
    """An HTTPException, so FastAPI passes it through body parsing as a 413 (any other
    error raised while reading the body becomes a generic 400)."""
    def __init__(self, limit: int):
        super().__init__(413, f"request body too large: the limit is {_mb(limit)}")


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB"


class BodySizeLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        limit = config.max_request_bytes()
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                return await _reply(send, 400, "invalid Content-Length")
            if too_big:
                return await _reply(send, 413, f"request body too large: the limit is {_mb(limit)}")
        seen = 0
        started = False

        async def counting_receive():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise BodyTooLarge(limit)
            return msg

        async def tracking_send(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except BodyTooLarge:  # raised outside FastAPI's handling (e.g. a non-FastAPI route)
            if not started:
                await _reply(send, 413, f"request body too large: the limit is {_mb(limit)}")


async def _reply(send, status: int, detail: str):
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
