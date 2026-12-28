"""
Module: deps.py

Description:
    FastAPI dependencies: access to the application container and the
    `require_admin` guard that verifies the bearer token and the admin role.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.container import AppContainer
from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.core.security import AdminPrincipal, admin_from_claims
from app.services.catalog_service import CatalogService
from app.services.drop_service import DropService
from app.services.order_service import OrderService
from app.services.stock_service import StockService
from app.storage.images import ImageStorage

bearer_scheme = HTTPBearer(
    auto_error=False, description="Supabase access token of a user whose app_metadata.role is admin"
)


def get_container(request: Request) -> AppContainer:
    """Return the container attached to the running application.

    Raises:
        RuntimeError: If the app was created without a container (programming error).
    """
    container = getattr(request.app.state, "container", None)
    if not isinstance(container, AppContainer):
        raise RuntimeError("Application container is not configured")
    return container


ContainerDep = Annotated[AppContainer, Depends(get_container)]


def get_catalog_service(container: ContainerDep) -> CatalogService:
    """Provide the catalog service."""
    return container.catalog


def get_order_service(container: ContainerDep) -> OrderService:
    """Provide the order service."""
    return container.orders


def get_stock_service(container: ContainerDep) -> StockService:
    """Provide the stock service."""
    return container.stock


def get_drop_service(container: ContainerDep) -> DropService:
    """Provide the drop service."""
    return container.drops


def no_store(response: Response) -> None:
    """Forbid browsers and shared caches from storing the response."""
    response.headers["Cache-Control"] = "no-store"


def get_storage(container: ContainerDep) -> ImageStorage:
    """Provide the image storage."""
    return container.storage


def get_settings_dep(container: ContainerDep) -> Settings:
    """Provide application settings."""
    return container.settings


async def require_admin(
    container: ContainerDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AdminPrincipal:
    """Authenticate the request and require the admin role.

    Returns:
        The verified admin.

    Raises:
        AuthenticationError: If the bearer token is missing or invalid (401).
        AuthorizationError: If the user is not an admin (403).
        ServiceUnavailableError: If token verification is not configured (503).
    """
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Missing bearer token")
    # JWKS lookups may block on network I/O on a cache miss.
    claims = await run_in_threadpool(container.verifier.verify, credentials.credentials)
    return admin_from_claims(claims)


CatalogServiceDep = Annotated[CatalogService, Depends(get_catalog_service)]
OrderServiceDep = Annotated[OrderService, Depends(get_order_service)]
StockServiceDep = Annotated[StockService, Depends(get_stock_service)]
DropServiceDep = Annotated[DropService, Depends(get_drop_service)]
StorageDep = Annotated[ImageStorage, Depends(get_storage)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
AdminDep = Annotated[AdminPrincipal, Depends(require_admin)]
