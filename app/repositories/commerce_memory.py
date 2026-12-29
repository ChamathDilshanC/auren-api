"""
Module: commerce_memory.py

Description:
    In-memory `CommerceRepository` for tests and local development without
    Supabase. It follows the SQL functions step by step: FIFO by received time,
    all-or-nothing orders, idempotent retries, and restocking on cancellation.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import asyncio
import datetime as dt
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from app.core.errors import ConflictError, NotFoundError
from app.repositories.base import CatalogRepository
from app.schemas.commerce import (
    Drop,
    DropFields,
    MovementKind,
    NewOrder,
    NewOrderItem,
    OrderDetail,
    OrderEvent,
    OrderItem,
    OrderPage,
    OrderStatus,
    OrderStatusChange,
    OrderSummary,
    SalesRecord,
    StockLevel,
    StockLot,
    StockMovement,
    StockReceipt,
    StockWriteOff,
)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass(slots=True)
class _Lot:
    product_id: UUID
    data: StockLot


@dataclass(slots=True)
class _Taken:
    """Units of one order line taken from one lot, so a cancellation can return them."""

    lot: _Lot
    quantity: int


@dataclass(slots=True)
class _StoredOrder:
    detail: OrderDetail
    taken: list[_Taken] = field(default_factory=list)


class InMemoryCommerceRepository:
    """`CommerceRepository` backed by lists guarded by an asyncio lock.

    Args:
        catalog: The catalog repository whose products the stock belongs to.
    """

    def __init__(self, catalog: CatalogRepository) -> None:
        self._catalog = catalog
        self._lock = asyncio.Lock()
        self._drops: dict[UUID, Drop] = {}
        self._lots: list[_Lot] = []
        self._movements: list[StockMovement] = []
        self._orders: dict[UUID, _StoredOrder] = {}

    # ------------------------------------------------------------------ drops

    async def list_drops(self) -> list[Drop]:
        """Return every drop, latest start first."""
        return sorted(self._drops.values(), key=lambda d: d.starts_at, reverse=True)

    async def create_drop(self, data: DropFields) -> Drop:
        """Insert a drop."""
        drop = Drop(id=uuid4(), **data.model_dump(include=set(DropFields.model_fields)))
        self._drops[drop.id] = drop
        return drop

    async def update_drop(self, drop_id: UUID, data: DropFields) -> Drop | None:
        """Replace a drop's fields."""
        if drop_id not in self._drops:
            return None
        drop = Drop(id=drop_id, **data.model_dump(include=set(DropFields.model_fields)))
        self._drops[drop_id] = drop
        return drop

    async def delete_drop(self, drop_id: UUID) -> bool:
        """Delete a drop and release its products."""
        if self._drops.pop(drop_id, None) is None:
            return False
        await self.assign_drop(drop_id, [])
        return True

    async def assign_drop(self, drop_id: UUID, product_ids: list[UUID]) -> None:
        """Set the drop's products."""
        for look in await self._catalog.list_looks():
            for product in look.products:
                if product.id in product_ids:
                    await self._catalog.update_product(product.id, {"drop_id": drop_id})
                elif product.drop_id == drop_id:
                    await self._catalog.update_product(product.id, {"drop_id": None})

    # ------------------------------------------------------------------ stock

    def _open_lots(self, product_id: UUID, size: str | None = None) -> list[_Lot]:
        lots = [
            lot
            for lot in self._lots
            if lot.product_id == product_id
            and lot.data.quantity_remaining > 0
            and (size is None or lot.data.size == size)
        ]
        # Stable: lots received at the same moment stay in insertion order.
        return sorted(lots, key=lambda lot: lot.data.received_at)

    def _record(self, lot: _Lot, kind: MovementKind, quantity: int, note: str) -> None:
        self._movements.append(
            StockMovement(
                id=len(self._movements) + 1,
                product_id=lot.product_id,
                size=lot.data.size,
                kind=kind,
                quantity=quantity,
                unit_cost_usd=lot.data.unit_cost_usd,
                note=note,
                created_at=_now(),
            )
        )

    def _on_hand(self, product_id: UUID, size: str) -> int:
        return sum(lot.data.quantity_remaining for lot in self._open_lots(product_id, size))

    def _require(self, product_id: UUID, size: str, quantity: int) -> None:
        available = self._on_hand(product_id, size)
        if available < quantity:
            raise ConflictError(
                "Not enough stock",
                details={
                    "reason": "insufficient_stock",
                    "product_id": str(product_id),
                    "size": size,
                    "available": available,
                },
            )

    def _consume(
        self, product_id: UUID, size: str, quantity: int, kind: MovementKind, note: str
    ) -> list[_Taken]:
        taken: list[_Taken] = []
        for lot in self._open_lots(product_id, size):
            if quantity == 0:
                break
            units = min(quantity, lot.data.quantity_remaining)
            lot.data.quantity_remaining -= units
            self._record(lot, kind, -units, note)
            taken.append(_Taken(lot, units))
            quantity -= units
        return taken

    async def stock_levels(self) -> list[StockLevel]:
        """Return units on hand per product and size."""
        levels: dict[tuple[UUID, str], StockLevel] = {}
        for lot in self._lots:
            if lot.data.quantity_remaining == 0:
                continue
            level = levels.setdefault(
                (lot.product_id, lot.data.size),
                StockLevel(product_id=lot.product_id, size=lot.data.size, on_hand=0, value_usd=0),
            )
            level.on_hand += lot.data.quantity_remaining
            level.value_usd += lot.data.quantity_remaining * lot.data.unit_cost_usd
        return list(levels.values())

    async def list_lots(self, product_id: UUID) -> list[StockLot]:
        """Return a product's open lots in FIFO order."""
        return [lot.data.model_copy() for lot in self._open_lots(product_id)]

    async def list_movements(self, product_id: UUID, limit: int) -> list[StockMovement]:
        """Return a product's latest ledger entries."""
        found = [item for item in self._movements if item.product_id == product_id]
        return found[::-1][:limit]

    async def movements_since(self, since: dt.datetime) -> list[StockMovement]:
        """Return every ledger entry from `since` on."""
        return [item for item in self._movements if item.created_at >= since]

    async def receive_stock(
        self, product_id: UUID, receipt: StockReceipt, received_at: dt.datetime
    ) -> None:
        """Add a lot per line."""
        async with self._lock:
            if await self._catalog.update_product(product_id, {"track_stock": True}) is None:
                raise NotFoundError("Product not found")
            for line in receipt.lines:
                lot = _Lot(
                    product_id,
                    StockLot(
                        id=uuid4(),
                        size=line.size,
                        quantity_received=line.quantity,
                        quantity_remaining=line.quantity,
                        unit_cost_usd=receipt.unit_cost_usd,
                        received_at=received_at,
                        note=receipt.note,
                    ),
                )
                self._lots.append(lot)
                self._record(lot, "receipt", line.quantity, receipt.note)

    async def write_off_stock(self, product_id: UUID, body: StockWriteOff) -> None:
        """Remove units first in, first out."""
        async with self._lock:
            if await self._catalog.get_product(product_id) is None:
                raise NotFoundError("Product not found")
            self._require(product_id, body.size, body.quantity)
            self._consume(product_id, body.size, body.quantity, "write_off", body.note)

    # ----------------------------------------------------------------- orders

    async def order_id_for_key(self, key: UUID) -> UUID | None:
        """Return the order already placed with an idempotency key."""
        for order_id, stored in self._orders.items():
            if stored.detail.idempotency_key == key:
                return order_id
        return None

    async def place_order(self, order: NewOrder, items: list[NewOrderItem]) -> UUID:
        """Save an order and take its stock."""
        async with self._lock:
            existing = await self.order_id_for_key(order.idempotency_key)
            if existing is not None:
                return existing
            tracked: set[int] = set()
            for item in items:
                product = await self._catalog.get_product(item.product_id)
                if product is None:
                    raise ConflictError(
                        "A product is no longer available",
                        details={"reason": "product_unavailable"},
                    )
                if product.track_stock:
                    # Lines are unique per product and size, so each check stands alone.
                    self._require(item.product_id, item.size, item.quantity)
                    tracked.add(item.line_no)

            now = _now()
            stored = _StoredOrder(
                OrderDetail(
                    **order.model_dump(),
                    id=uuid4(),
                    status="new",
                    created_at=now,
                    updated_at=now,
                    items=[],
                    events=[
                        OrderEvent(id=1, status="new", note="", actor="storefront", created_at=now)
                    ],
                )
            )
            for item in items:
                cost: float | None = None
                if item.line_no in tracked:
                    taken = self._consume(item.product_id, item.size, item.quantity, "sale", "")
                    stored.taken.extend(taken)
                    cost = sum(part.quantity * part.lot.data.unit_cost_usd for part in taken)
                stored.detail.items.append(
                    OrderItem(id=uuid4(), cost_usd=cost, **item.model_dump())
                )
            self._orders[stored.detail.id] = stored
            return stored.detail.id

    async def get_order(self, order_id: UUID) -> OrderDetail | None:
        """Return an order with its lines and history."""
        stored = self._orders.get(order_id)
        return stored.detail.model_copy(deep=True) if stored else None

    async def list_orders(
        self, *, status: OrderStatus | None, search: str, limit: int, offset: int
    ) -> OrderPage:
        """Return one page of orders, newest first."""
        needle = search.lower()
        found = [
            stored.detail
            for stored in reversed(self._orders.values())
            if (status is None or stored.detail.status == status)
            and any(
                needle in value.lower()
                for value in (
                    stored.detail.number,
                    stored.detail.customer_name,
                    stored.detail.email,
                    stored.detail.phone,
                )
            )
        ]
        return OrderPage(
            items=[
                OrderSummary.model_validate(item.model_dump())
                for item in found[offset : offset + limit]
            ],
            total=len(found),
        )

    async def transition_order(self, order_id: UUID, change: OrderStatusChange, actor: str) -> None:
        """Change an order's status."""
        async with self._lock:
            stored = self._orders.get(order_id)
            if stored is None or stored.detail.status != change.from_status:
                raise ConflictError(
                    "This order has changed since you opened it",
                    details={"reason": "order_changed"},
                )
            stored.detail.status = change.to_status
            stored.detail.updated_at = _now()
            stored.detail.events.append(
                OrderEvent(
                    id=len(stored.detail.events) + 1,
                    status=change.to_status,
                    note=change.note,
                    actor=actor,
                    created_at=stored.detail.updated_at,
                )
            )
            if change.to_status == "cancelled":
                for part in stored.taken:
                    part.lot.data.quantity_remaining += part.quantity
                    self._record(part.lot, "return", part.quantity, "Order cancelled")

    async def sales_since(self, since: dt.datetime) -> list[SalesRecord]:
        """Return the figures of every order placed from `since` on."""
        return [
            SalesRecord.model_validate(stored.detail.model_dump())
            for stored in self._orders.values()
            if stored.detail.created_at >= since
        ]

    async def aclose(self) -> None:
        """Nothing to release."""
