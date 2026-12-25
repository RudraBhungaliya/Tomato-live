"""Pure ASGI middleware, so streaming responses are never buffered."""

import re
import time
from uuid import uuid4

from opentelemetry.trace import SpanKind

from app.errors import AppError, response_for
from app.logs import bind_request, get_logger
from app.metrics import HTTP_LATENCY
from app.tracing import extract, tracer

log = get_logger("http")
REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{1,128}$")
QUIET_PATHS = {"/health/live", "/health/ready", "/metrics"}


class RequestContextMiddleware:
    """Request id, trace span, access log, latency metric and last-resort error handling."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        request_id = headers.get("x-request-id", "")
        if not REQUEST_ID.match(request_id):
            request_id = uuid4().hex
        bind_request(request_id)

        started = time.perf_counter()
        status = 0
        streaming = False

        async def send_with_id(message):
            nonlocal status, streaming
            if message["type"] == "http.response.start":
                status = message["status"]
                raw = [*message.get("headers", []), (b"x-request-id", request_id.encode())]
                streaming = (b"content-type", b"text/event-stream; charset=utf-8") in raw
                message = {**message, "headers": raw}
            await send(message)

        method, path = scope["method"], scope["path"]
        with tracer.start_as_current_span(
            f"{method} {path}", context=extract(headers), kind=SpanKind.SERVER
        ) as span:
            try:
                await self.app(scope, receive, send_with_id)
            except Exception as exc:
                if status:  # the response already started; all we can do is drop it
                    log.error("response_aborted", exc_info=exc)
                    raise
                await response_for(exc)(scope, receive, send_with_id)
            finally:
                # Templates, not raw paths: ids would explode metric cardinality.
                route = getattr(scope.get("route"), "path", "unmatched")
                elapsed = time.perf_counter() - started
                span.update_name(f"{method} {route}")
                span.set_attribute("http.response.status_code", status)
                if not streaming:
                    HTTP_LATENCY.labels(method, route, status).observe(elapsed)
                if path not in QUIET_PATHS:
                    log.info(
                        "request",
                        method=method,
                        path=path,
                        status=status,
                        duration_ms=round(elapsed * 1000, 1),
                    )


class BodyLimitMiddleware:
    """Reads the body up to the limit (chunked uploads included), then replays it."""

    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length", b"0")
        if length.isdigit() and int(length) > self.max_bytes:
            return await self._reject(scope, receive, send)
        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if len(body) > self.max_bytes:
                return await self._reject(scope, receive, send)
            if not message.get("more_body"):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    async def _reject(self, scope, receive, send):
        exc = AppError(413, "PAYLOAD_TOO_LARGE", f"Body exceeds {self.max_bytes} bytes")
        await response_for(exc)(scope, receive, send)
