"""
Module: errors.py

Description:
    Typed application errors and the FastAPI handlers that render every failure
    in one JSON envelope: {"error": {"code": ..., "message": ..., "details": ...}}.
    Unexpected exceptions are logged server-side and never leak internals.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("auren.errors")


class AppError(Exception):
    """Base class for expected, client-presentable failures.

    Args:
        message: Human-readable explanation safe to show to API clients.
        details: Optional structured context (for example field errors).
    """

    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class ValidationAppError(AppError):
    """Input that passes schema parsing but violates a business rule."""

    status_code = 422
    code = "validation_error"


class AuthenticationError(AppError):
    """Missing, malformed, expired or otherwise unverifiable credentials."""

    status_code = 401
    code = "unauthenticated"


class AuthorizationError(AppError):
    """Valid credentials without the permission the operation requires."""

    status_code = 403
    code = "forbidden"


class NotFoundError(AppError):
    """The addressed resource does not exist."""

    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    """The request conflicts with existing state (for example a duplicate slug)."""

    status_code = 409
    code = "conflict"


class PayloadTooLargeError(AppError):
    """An upload exceeds the configured size limit."""

    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaError(AppError):
    """An upload is not one of the accepted image formats."""

    status_code = 415
    code = "unsupported_media_type"


class UpstreamError(AppError):
    """Supabase (PostgREST, Storage or Auth) failed or returned an unexpected answer."""

    status_code = 502
    code = "upstream_error"


class ServiceUnavailableError(AppError):
    """A required capability is not configured on this deployment."""

    status_code = 503
    code = "service_unavailable"


def _envelope(status_code: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = jsonable_encoder(details)
    headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
    return JSONResponse(status_code=status_code, content={"error": body}, headers=headers)


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):  # registered only for AppError
        raise exc
    return _envelope(exc.status_code, exc.code, exc.message, exc.details)


async def _handle_validation(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # registered only for this type
        raise exc
    details = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return _envelope(422, "validation_error", "Request validation failed", details)


async def _handle_http(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered only for this type
        raise exc
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    return _envelope(exc.status_code, code, str(exc.detail))


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # Log type and route only; the exception text may contain upstream payloads.
    logger.exception(
        "unhandled_error",
        extra={"path": request.url.path, "error_type": type(exc).__name__},
    )
    return _envelope(500, "internal_error", "An unexpected error occurred")


def register_error_handlers(app: FastAPI) -> None:
    """Attach the envelope-producing exception handlers to an application.

    Args:
        app: The FastAPI application to configure.
    """
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(Exception, _handle_unexpected)
