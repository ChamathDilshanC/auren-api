"""
Module: commerce.py

Description:
    Order placement (public) and the admin endpoints for orders, stock, drops
    and their statistics. Handlers stay thin and delegate to services.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import (
    AdminDep,
    DropServiceDep,
    OrderServiceDep,
    StockServiceDep,
    no_store,
    require_admin,
)
from app.schemas.commerce import (
    DropSave,
    DropWithProducts,
    OrderConfirmation,
    OrderCreate,
    OrderPage,
    OrderStatus,
    OrderStatusChange,
    OrderView,
    ProductStockDetail,
    SalesStats,
    StockActivityDay,
    StockOverview,
    StockReceipt,
    StockWriteOff,
)

public_router = APIRouter(tags=["orders"], dependencies=[Depends(no_store)])
router = APIRouter(
    prefix="/v1/admin", tags=["admin"], dependencies=[Depends(require_admin), Depends(no_store)]
)

Days = Annotated[int, Query(ge=7, le=365, description="Calendar days, today included")]
UtcOffset = Annotated[
    int, Query(ge=-720, le=840, description="Minutes ahead of UTC, e.g. 330 for Colombo")
]


@public_router.post(
    "/v1/orders", response_model=OrderConfirmation, status_code=status.HTTP_201_CREATED
)
async def place_order(body: OrderCreate, service: OrderServiceDep) -> OrderConfirmation:
    """Place an order in payment test mode. Repeating a request returns the same order."""
    return await service.place(body)


@router.get("/orders", response_model=OrderPage)
async def list_orders(
    service: OrderServiceDep,
    order_status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    search: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    """List orders, newest first."""
    return await service.list_orders(status=order_status, search=search, limit=limit, offset=offset)


@router.get("/orders/stats", response_model=SalesStats)
async def sales_stats(
    service: OrderServiceDep, days: Days = 30, utc_offset_minutes: UtcOffset = 0
) -> SalesStats:
    """Return sales per day, best sellers and orders by status."""
    return await service.stats(days, utc_offset_minutes)


@router.get("/orders/{order_id}", response_model=OrderView)
async def get_order(order_id: UUID, service: OrderServiceDep) -> OrderView:
    """Return one order with its lines and history."""
    return await service.get(order_id)


@router.post("/orders/{order_id}/status", response_model=OrderView)
async def change_order_status(
    order_id: UUID, body: OrderStatusChange, service: OrderServiceDep, admin: AdminDep
) -> OrderView:
    """Move an order to its next status, or cancel it and restock its units."""
    return await service.change_status(order_id, body, admin.email or admin.user_id)


@router.get("/stock", response_model=StockOverview)
async def stock_overview(service: StockServiceDep) -> StockOverview:
    """Return units on hand for every product."""
    return await service.overview()


@router.get("/stock/activity", response_model=list[StockActivityDay])
async def stock_activity(
    service: StockServiceDep, days: Days = 30, utc_offset_minutes: UtcOffset = 0
) -> list[StockActivityDay]:
    """Return units in and out per day."""
    return await service.activity(days, utc_offset_minutes)


@router.get("/stock/{product_id}", response_model=ProductStockDetail)
async def product_stock(product_id: UUID, service: StockServiceDep) -> ProductStockDetail:
    """Return one product's FIFO queue and latest movements."""
    return await service.detail(product_id)


@router.post(
    "/stock/{product_id}/receipts",
    response_model=ProductStockDetail,
    status_code=status.HTTP_201_CREATED,
)
async def receive_stock(
    product_id: UUID, body: StockReceipt, service: StockServiceDep
) -> ProductStockDetail:
    """Record a delivery of one product in one or more sizes."""
    return await service.receive(product_id, body)


@router.post(
    "/stock/{product_id}/write-offs",
    response_model=ProductStockDetail,
    status_code=status.HTTP_201_CREATED,
)
async def write_off_stock(
    product_id: UUID, body: StockWriteOff, service: StockServiceDep
) -> ProductStockDetail:
    """Remove lost or damaged units."""
    return await service.write_off(product_id, body)


@router.get("/drops", response_model=list[DropWithProducts])
async def list_drops(service: DropServiceDep) -> list[DropWithProducts]:
    """List drops with their products, latest start first."""
    return await service.list_drops()


@router.post("/drops", response_model=DropWithProducts, status_code=status.HTTP_201_CREATED)
async def create_drop(body: DropSave, service: DropServiceDep) -> DropWithProducts:
    """Create a drop."""
    return await service.create(body)


@router.put("/drops/{drop_id}", response_model=DropWithProducts)
async def replace_drop(drop_id: UUID, body: DropSave, service: DropServiceDep) -> DropWithProducts:
    """Replace a drop and its product list."""
    return await service.replace(drop_id, body)


@router.delete("/drops/{drop_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_drop(drop_id: UUID, service: DropServiceDep) -> Response:
    """Delete a drop; its products go on sale as ordinary products."""
    await service.delete(drop_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
