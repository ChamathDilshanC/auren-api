"""
Module: container.py

Description:
    Composition root: builds the repository, image storage, token verifier and
    catalog service for the configured backend. Tests build containers with
    injected transports and key sources instead of patching globals.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.core.security import SigningKeySource, TokenVerifier
from app.repositories.base import CatalogRepository
from app.repositories.memory import InMemoryCatalogRepository, load_seed
from app.repositories.supabase import SupabaseCatalogRepository
from app.services.catalog_service import CatalogService
from app.storage.images import ImageStorage, LocalImageStorage, SupabaseImageStorage


@dataclass(slots=True)
class AppContainer:
    """Long-lived application dependencies."""

    settings: Settings
    repository: CatalogRepository
    storage: ImageStorage
    verifier: TokenVerifier
    catalog: CatalogService

    async def aclose(self) -> None:
        """Close network clients owned by the container."""
        await self.repository.aclose()
        await self.storage.aclose()


def build_container(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    key_source_factory: Callable[[str], SigningKeySource] | None = None,
) -> AppContainer:
    """Wire dependencies for the configured data backend.

    Args:
        settings: Validated settings.
        transport: Optional httpx transport for Supabase calls (tests).
        key_source_factory: Optional JWKS key-source factory (tests).

    Returns:
        A ready container.
    """
    repository: CatalogRepository
    storage: ImageStorage
    service_key = (
        settings.supabase_service_role_key.get_secret_value()
        if settings.supabase_service_role_key
        else None
    )
    if settings.data_backend == "supabase" and settings.supabase_url and service_key:
        repository = SupabaseCatalogRepository(
            base_url=settings.supabase_url,
            service_key=service_key,
            timeout=settings.http_timeout_seconds,
            transport=transport,
        )
        storage = SupabaseImageStorage(
            base_url=settings.supabase_url,
            service_key=service_key,
            bucket=settings.storage_bucket,
            timeout=settings.http_timeout_seconds,
            transport=transport,
        )
    else:
        repository = InMemoryCatalogRepository(load_seed())
        storage = LocalImageStorage(settings.local_upload_dir, settings.public_base_url)

    verifier = TokenVerifier(
        audience=settings.jwt_audience,
        jwt_secret=(
            settings.supabase_jwt_secret.get_secret_value()
            if settings.supabase_jwt_secret
            else None
        ),
        jwks_url=settings.jwks_url,
        key_source_factory=key_source_factory,
    )
    return AppContainer(
        settings=settings,
        repository=repository,
        storage=storage,
        verifier=verifier,
        catalog=CatalogService(repository),
    )
