"""
Module: admin.py

Description:
    Admin endpoints for managing looks, products, currencies, store settings and
    image uploads. Every route requires a verified Supabase token with the admin
    role (router-level dependency). Handlers stay thin and delegate to services.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Response, UploadFile, status

from app.api.deps import AdminDep, CatalogServiceDep, SettingsDep, StorageDep, require_admin
from app.core.errors import UnsupportedMediaError
from app.schemas.catalog import (
    AdminMe,
    Currency,
    CurrencyUpdate,
    Look,
    LookCreate,
    LookUpdate,
    Product,
    ProductCreate,
    ProductUpdate,
    ReorderRequest,
    StoreSettings,
    StoreSettingsUpdate,
    UploadResult,
)
from app.storage.images import read_limited, sniff_image_type

router = APIRouter(prefix="/v1/admin", tags=["admin"], dependencies=[Depends(require_admin)])

# Admin responses must never be cached by browsers or shared caches.
NO_STORE = "no-store"


@router.get("/me", response_model=AdminMe)
async def me(admin: AdminDep, response: Response) -> AdminMe:
    """Return the authenticated admin."""
    response.headers["Cache-Control"] = NO_STORE
    return AdminMe(user_id=admin.user_id, email=admin.email, role=admin.role)


@router.get("/looks", response_model=list[Look])
async def list_looks(service: CatalogServiceDep, response: Response) -> list[Look]:
    """List every look (published or not) with products."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.list_looks()


@router.post("/looks", response_model=Look, status_code=status.HTTP_201_CREATED)
async def create_look(body: LookCreate, service: CatalogServiceDep) -> Look:
    """Create a look at the end of the lookbook."""
    return await service.create_look(body)


@router.post("/looks/reorder", response_model=list[Look])
async def reorder_looks(body: ReorderRequest, service: CatalogServiceDep) -> list[Look]:
    """Reorder all looks."""
    return await service.reorder_looks(body)


@router.get("/looks/{look_id}", response_model=Look)
async def get_look(look_id: UUID, service: CatalogServiceDep, response: Response) -> Look:
    """Return one look with all products."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.get_look(look_id)


@router.patch("/looks/{look_id}", response_model=Look)
async def update_look(look_id: UUID, body: LookUpdate, service: CatalogServiceDep) -> Look:
    """Partially update a look."""
    return await service.update_look(look_id, body)


@router.delete("/looks/{look_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_look(look_id: UUID, service: CatalogServiceDep) -> Response:
    """Delete a look and its products."""
    await service.delete_look(look_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/looks/{look_id}/products", response_model=Product, status_code=status.HTTP_201_CREATED
)
async def create_product(look_id: UUID, body: ProductCreate, service: CatalogServiceDep) -> Product:
    """Add a product to a look."""
    return await service.create_product(look_id, body)


@router.patch("/products/{product_id}", response_model=Product)
async def update_product(
    product_id: UUID, body: ProductUpdate, service: CatalogServiceDep
) -> Product:
    """Partially update a product (including hotspot position)."""
    return await service.update_product(product_id, body)


@router.delete("/products/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(product_id: UUID, service: CatalogServiceDep) -> Response:
    """Delete a product."""
    await service.delete_product(product_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/currencies", response_model=list[Currency])
async def list_currencies(service: CatalogServiceDep, response: Response) -> list[Currency]:
    """List all currencies, including inactive ones."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.list_currencies()


@router.put("/currencies/{code}", response_model=Currency)
async def update_currency(code: str, body: CurrencyUpdate, service: CatalogServiceDep) -> Currency:
    """Update a currency (idempotent)."""
    return await service.update_currency(code, body)


@router.get("/settings", response_model=StoreSettings)
async def get_settings(service: CatalogServiceDep, response: Response) -> StoreSettings:
    """Return store settings."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.get_settings()


@router.patch("/settings", response_model=StoreSettings)
async def update_settings(body: StoreSettingsUpdate, service: CatalogServiceDep) -> StoreSettings:
    """Partially update store settings."""
    return await service.update_settings(body)


@router.post("/uploads", response_model=UploadResult, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: UploadFile, storage: StorageDep, settings: SettingsDep
) -> UploadResult:
    """Upload a look image (PNG, WebP or JPEG; size-limited) and return its public URL."""
    data = await read_limited(file, settings.max_upload_bytes)
    content_type = sniff_image_type(data)
    if content_type is None:
        raise UnsupportedMediaError("Only PNG, WebP or JPEG images are accepted")
    return await storage.save(data=data, content_type=content_type)
