"""
Module: public.py

Description:
    Unauthenticated endpoints: liveness and the storefront catalog.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from fastapi import APIRouter, Response

from app import __version__
from app.api.deps import CatalogServiceDep, SettingsDep
from app.schemas.catalog import Catalog, Health

# No CDN copy: the storefront keeps its own cache, refreshed on every admin change
# (app/services/storefront_cache.py), and must read the current catalog when it does.
# A shared cache here would hand it the version from before the change.
CATALOG_CACHE_CONTROL = "public, max-age=0, must-revalidate"

router = APIRouter()


@router.get("/health", response_model=Health, tags=["health"])
async def health(settings: SettingsDep) -> Health:
    """Report liveness, version and the active data backend."""
    return Health(status="ok", version=__version__, backend=settings.data_backend)


@router.get("/v1/catalog", response_model=Catalog, tags=["catalog"])
async def get_catalog(response: Response, service: CatalogServiceDep) -> Catalog:
    """Return the published storefront catalog (settings, currencies, looks)."""
    response.headers["Cache-Control"] = CATALOG_CACHE_CONTROL
    return await service.public_catalog()
