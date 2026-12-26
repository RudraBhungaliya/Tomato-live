"""One error shape everywhere: {"error": {"code", "message", "details", "request_id"}}."""

import asyncpg
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from app.logs import current_request_id, describe, get_logger

log = get_logger()


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None, headers=None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.details, self.headers = details, headers


def not_found(what: str) -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found")


def forbidden(message: str = "You do not have access to this resource") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def conflict(code: str, message: str, details=None) -> AppError:
    return AppError(409, code, message, details)


def error_body(code: str, message: str, details=None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": current_request_id(),
        }
    }


HTTP_CODES = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


def _is_outage(exc: Exception) -> bool:
    if isinstance(exc, (RedisError, PoolTimeout, OSError, asyncpg.PostgresConnectionError)):
        return True
    if isinstance(exc, DBAPIError):
        # Class 08 connection, 53 resources, 57 operator intervention, 55P03 lock timeout.
        state = getattr(exc.orig, "sqlstate", None) or ""
        return exc.connection_invalidated or state[:2] in ("08", "53", "57") or state == "55P03"
    return False


def _is_unstorable_text(exc: Exception) -> bool:
    """Postgres cannot store a null character, in text (22021) or in JSON (22P05)."""
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) in (
        "22021",
        "22P05",
    )


def response_for(exc: Exception) -> JSONResponse:
    if isinstance(exc, AppError):
        return JSONResponse(
            error_body(exc.code, exc.message, jsonable_encoder(exc.details)),
            exc.status,
            headers=exc.headers,
        )
    if isinstance(exc, RequestValidationError):
        details = [
            {"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()
        ]
        return JSONResponse(
            error_body("VALIDATION_ERROR", "Request validation failed", {"fields": details}), 422
        )
    if isinstance(exc, HTTPException):
        code = HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(error_body(code, str(exc.detail)), exc.status_code, headers=exc.headers)
    if _is_unstorable_text(exc):
        return JSONResponse(
            error_body("VALIDATION_ERROR", "Text contains a character that cannot be stored"), 422
        )
    if _is_outage(exc):
        log.error("dependency_unavailable", error=describe(exc))
        return JSONResponse(
            error_body("SERVICE_UNAVAILABLE", "A dependency is unavailable, retry shortly"),
            503,
            headers={"Retry-After": "2"},
        )
    log.error("unhandled_error", exc_info=exc)
    return JSONResponse(error_body("INTERNAL_ERROR", "Something went wrong"), 500)


def install_handlers(app: FastAPI) -> None:
    async def handle(_: Request, exc: Exception) -> JSONResponse:
        return response_for(exc)

    for kind in (AppError, RequestValidationError, HTTPException):
        app.add_exception_handler(kind, handle)
    # Anything else is handled by RequestContextMiddleware, so it keeps its request id.
