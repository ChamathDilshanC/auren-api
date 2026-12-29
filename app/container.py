"""
Module: container.py

Description:
    Composition root: builds the repositories, image storage, token verifier,
    the catalog, order, stock and drop services (with the live exchange-rate
    source) and the storefront cache notifier for the configured backend. Tests
    build containers with injected transports and key sources instead of patching
    globals.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.core.security import SigningKeySource, TokenVerifier
from app.repositories.base import CatalogRepository
from app.repositories.commerce_base import CommerceRepository
from app.repositories.commerce_memory import InMemoryCommerceRepository
from app.repositories.commerce_supabase import SupabaseCommerceRepository
from app.repositories.memory import InMemoryCatalogRepository, load_seed
from app.repositories.supabase import SupabaseCatalogRepository
from app.services.catalog_service import CatalogService
from app.services.drop_service import DropService
from app.services.fx_rates import ExchangeRateSource, LiveExchangeRates
from app.services.order_service import OrderService
from app.services.stock_service import StockService
from app.services.storefront_cache import StorefrontCache, StorefrontRevalidator
from app.storage.images import ImageStorage, LocalImageStorage, SupabaseImageStorage


@dataclass(slots=True)
class AppContainer:
    """Long-lived application dependencies."""

    settings: Settings
    repository: CatalogRepository
    commerce: CommerceRepository
    storage: ImageStorage
    verifier: TokenVerifier
    catalog: CatalogService
    orders: OrderService
    stock: StockService
    drops: DropService
    rates: ExchangeRateSource | None = None
    storefront: StorefrontCache | None = None

    async def aclose(self) -> None:
        """Close network clients owned by the container."""
        await self.repository.aclose()
        await self.commerce.aclose()
        await self.storage.aclose()
        if self.rates is not None:
            await self.rates.aclose()
        if self.storefront is not None:
            await self.storefront.aclose()


def build_container(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    key_source_factory: Callable[[str], SigningKeySource] | None = None,
    fx_transport: httpx.AsyncBaseTransport | None = None,
    storefront_transport: httpx.AsyncBaseTransport | None = None,
) -> AppContainer:
    """Wire dependencies for the configured data backend.

    Args:
        settings: Validated settings.
        transport: Optional httpx transport for Supabase calls (tests).
        key_source_factory: Optional JWKS key-source factory (tests).
        fx_transport: Optional httpx transport for the live-rate sources (tests).
        storefront_transport: Optional httpx transport for storefront revalidation (tests).

    Returns:
        A ready container.
    """
    repository: CatalogRepository
    commerce: CommerceRepository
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
        commerce = SupabaseCommerceRepository(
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
        commerce = InMemoryCommerceRepository(repository)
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
    rates = (
        LiveExchangeRates(
            ttl_seconds=settings.fx_rates_ttl_seconds,
            timeout_seconds=settings.fx_rates_timeout_seconds,
            transport=fx_transport,
        )
        if settings.fx_rates_enabled
        else None
    )
    storefront = (
        StorefrontRevalidator(
            url=settings.storefront_revalidate_url,
            secret=settings.storefront_revalidate_secret.get_secret_value(),
            timeout_seconds=settings.storefront_revalidate_timeout_seconds,
            transport=storefront_transport,
        )
        if settings.storefront_revalidate_url and settings.storefront_revalidate_secret
        else None
    )
    catalog = CatalogService(repository, commerce, rates=rates)
    return AppContainer(
        settings=settings,
        repository=repository,
        commerce=commerce,
        storage=storage,
        verifier=verifier,
        catalog=catalog,
        orders=OrderService(catalog, commerce),
        stock=StockService(repository, commerce),
        drops=DropService(repository, commerce),
        rates=rates,
        storefront=storefront,
    )
