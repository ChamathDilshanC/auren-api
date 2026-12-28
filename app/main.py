"""
Module: main.py

Description:
    Application factory. Run with
    `uv run uvicorn app.main:create_app --factory --reload --port 8000`.
    Configures CORS, request logging, security headers, error handlers,
    storefront cache refresh after admin changes, routers (documentation
    page, public catalog, orders, admin) and, for local development, the `/uploads`
    static mount.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.routes import admin, commerce, docs, public
from app.container import AppContainer, build_container
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.storage.images import LocalImageStorage

logger = logging.getLogger("auren.http")

# Admin requests that change what the public catalog shows. Uploads only store an
# image; the look that uses it changes through a PATCH, which does refresh.
_CATALOG_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_ADMIN_PREFIX = "/v1/admin/"
_NON_CATALOG_WRITES = frozenset({"/v1/admin/uploads"})


def changes_catalog(method: str, path: str, status_code: int) -> bool:
    """Whether a finished request changed data the storefront shows.

    Args:
        method: The HTTP method.
        path: The request path.
        status_code: The response status.

    Returns:
        True for a successful admin write other than an image upload.
    """
    return (
        method in _CATALOG_WRITE_METHODS
        and path.startswith(_ADMIN_PREFIX)
        and path not in _NON_CATALOG_WRITES
        and 200 <= status_code < 300
    )


async def _refresh_storefront(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    storefront = request.app.state.container.storefront
    if storefront is not None and changes_catalog(
        request.method, request.url.path, response.status_code
    ):
        # Awaited before responding: serverless platforms may stop work that runs after
        # the response, and the call is bounded by its own short timeout.
        await storefront.revalidate()
    return response


async def _log_and_harden(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.perf_counter()
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Nothing the API serves is meant to be framed (clickjacking defence for every
    # response; the docs page sets its own, stricter policy).
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    logger.info(
        "request",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return response


def create_app(
    settings: Settings | None = None, *, container: AppContainer | None = None
) -> FastAPI:
    """Create a configured FastAPI application.

    Args:
        settings: Settings to use; read from the environment when omitted.
        container: Pre-built dependencies (tests); built from settings when omitted.

    Returns:
        The application.
    """
    settings = settings or (container.settings if container else get_settings())
    configure_logging(settings.log_level)
    container = container or build_container(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info("startup", extra={"env": settings.app_env, "backend": settings.data_backend})
        yield
        await container.aclose()

    app = FastAPI(
        title="AUREN API",
        version=__version__,
        summary="Catalog and admin API for the AUREN lookbook store.",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # bearer tokens, not cookies, authenticate admin calls
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=600,
    )
    app.middleware("http")(_refresh_storefront)
    app.middleware("http")(_log_and_harden)
    register_error_handlers(app)

    app.include_router(docs.router)
    app.include_router(public.router)
    app.include_router(commerce.public_router)
    app.include_router(admin.router)
    app.include_router(commerce.router)

    if isinstance(container.storage, LocalImageStorage):
        container.storage.directory.mkdir(parents=True, exist_ok=True)
        app.mount("/uploads", StaticFiles(directory=container.storage.directory), name="uploads")
    return app
