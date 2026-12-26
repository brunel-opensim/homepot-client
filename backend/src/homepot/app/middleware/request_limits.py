"""ASGI request-body size limits for basic resource-exhaustion protection."""

import json
from typing import Any, Dict, Optional

from starlette.types import ASGIApp, Receive, Scope, Send


class _RequestTooLarge(Exception):
    """Internal signal raised while streaming an oversized request body."""


class RequestSizeLimitMiddleware:
    """Reject HTTP requests whose body exceeds the configured byte budget.

    The middleware checks an explicit ``Content-Length`` before the request
    reaches the application and also caps chunked/no-length bodies while they
    are read. Requests above the limit receive HTTP 413 and a JSON detail.
    """

    def __init__(
        self,
        app: ASGIApp,
        default_max_bytes: int = 1024 * 1024,
        suffix_limits: Optional[Dict[str, int]] = None,
    ) -> None:
        """Configure the middleware with a default and suffix-specific limits."""
        self.app = app
        self.default_max_bytes = max(1, int(default_max_bytes))
        self.suffix_limits = {
            suffix: max(1, int(limit))
            for suffix, limit in (suffix_limits or {}).items()
        }

    def _limit_for_path(self, path: str) -> int:
        for suffix, limit in self.suffix_limits.items():
            if path.endswith(suffix):
                return limit
        return self.default_max_bytes

    @staticmethod
    async def _drain_body(receive: Receive, budget: int) -> None:
        """Consume a bounded request body before returning 413.

        Reverse proxies such as Apache expect the request body to be forwarded
        before reading a response; rejecting without consuming a moderate
        oversized body makes Apache report a 500 proxy error instead of 413.
        Only moderately oversized bodies are drained; the edge proxy should
        enforce the hard outer cap for very large payloads.
        """
        remaining = max(0, int(budget))
        while remaining > 0:
            message = await receive()
            if message["type"] != "http.request":
                break
            body = message.get("body", b"")
            if isinstance(body, (bytes, bytearray)):
                remaining -= len(body)
            if not message.get("more_body", False):
                break

    @staticmethod
    async def _send_413(
        scope: Scope, receive: Receive, send: Send, limit: int, response_started: bool
    ) -> None:
        if response_started:
            return
        body = json.dumps(
            {"detail": f"Request body too large (max {limit} bytes)"}
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Enforce the path-appropriate request-body limit."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        limit = self._limit_for_path(path)

        for header_name, header_value in scope.get("headers", []):
            if header_name.lower() != b"content-length":
                continue
            try:
                declared = int(header_value.decode("latin1"))
            except (TypeError, ValueError):
                break
            if declared > limit:
                if declared <= limit * 2:
                    await self._drain_body(receive, declared)
                await self._send_413(scope, receive, send, limit, False)
                return
            break

        received = 0
        response_started = False

        async def limited_receive() -> Any:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                if isinstance(body, (bytes, bytearray)):
                    received += len(body)
                    if received > limit:
                        raise _RequestTooLarge()
            return message

        async def tracked_send(message: Any) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestTooLarge:
            await self._send_413(scope, receive, send, limit, response_started)
