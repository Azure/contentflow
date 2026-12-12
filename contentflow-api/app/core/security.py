"""ASGI middleware and exception handlers that harden the API host."""

import logging
import re
import uuid
from typing import Iterable

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("contentflow.api.core.security")

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")

# Upload routes stream request bodies to Blob Storage and enforce UPLOAD_MAX_FILE_BYTES / UPLOAD_MAX_FILES
# themselves (app/services/content_uploads.py), so the general body-size limit does not apply to them.
UPLOAD_ROUTE_PATTERNS = (
    re.compile(r"^/api/content/uploads/?$"),
    re.compile(r"^/api/vaults/[^/]+/content/?$"),
)


class PayloadTooLargeError(HTTPException):
    def __init__(self):
        super().__init__(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Request body too large")


class BodySizeLimitMiddleware:
    """Rejects requests whose body exceeds ``max_bytes`` (declared or streamed).

    ``POST`` requests to a path matching one of ``exempt_post_paths`` are passed through unchanged;
    those routes must enforce their own limits.
    """

    def __init__(self, app, max_bytes: int, exempt_post_paths: Iterable[re.Pattern] = ()):
        self.app = app
        self.max_bytes = max_bytes
        self.exempt_post_paths = tuple(exempt_post_paths)

    def _is_exempt(self, scope) -> bool:
        return scope.get("method") == "POST" and any(p.match(scope.get("path", "")) for p in self.exempt_post_paths)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.max_bytes <= 0 or self._is_exempt(scope):
            return await self.app(scope, receive, send)

        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > self.max_bytes:
                    response = JSONResponse({"detail": "Request body too large"}, status_code=413)
                    return await response(scope, receive, send)

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLargeError()
            return message

        await self.app(scope, limited_receive, send)


class SecurityHeadersMiddleware:
    """Adds a correlation id and security headers to every HTTP response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        correlation_id = uuid.uuid4().hex
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        is_docs = scope.get("path", "").startswith(DOCS_PATHS)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                existing = {name.lower() for name, _ in headers}

                def add(name: str, value: str):
                    if name.encode() not in existing:
                        headers.append((name.encode(), value.encode()))

                add("x-correlation-id", correlation_id)
                add("x-content-type-options", "nosniff")
                add("x-frame-options", "DENY")
                add("referrer-policy", "no-referrer")
                add("strict-transport-security", "max-age=31536000; includeSubDomains")
                add("cache-control", "no-store")
                if not is_docs:
                    add("content-security-policy", "default-src 'none'; frame-ancestors 'none'")
            await send(message)

        await self.app(scope, receive, send_with_headers)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        # Return field locations and messages only; never echo submitted values.
        errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        correlation_id = getattr(request.state, "correlation_id", uuid.uuid4().hex)
        logger.error(f"Unhandled error [{correlation_id}] {request.method} {request.url.path}: {type(exc).__name__}",
                     exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "correlation_id": correlation_id},
            headers={"x-correlation-id": correlation_id},
        )
