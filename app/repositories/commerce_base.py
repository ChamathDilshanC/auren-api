"""
Module: commerce_base.py

Description:
    The persistence contract for stock, orders and drops. Each method that
    changes stock is atomic in every backend. Repositories persist validated
    data; prices, windows and allowed transitions are decided in services.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from typing import Protocol
from uuid import UUID

from app.schemas.commerce import (
    Drop,
    DropFields,
    NewOrder,
    NewOrderItem,
    OrderDetail,
    OrderPage,
    OrderStatus,
    OrderStatusChange,
    SalesRecord,
    StockLevel,
    StockLot,
    StockMovement,
    StockReceipt,
    StockWriteOff,
)


class CommerceRepository(Protocol):
    """Storage operations for stock, orders and drops."""

    async def list_drops(self) -> list[Drop]:
        """Return every drop, latest start first."""

    async def create_drop(self, data: DropFields) -> Drop:
        """Insert a drop and return it."""

    async def update_drop(self, drop_id: UUID, data: DropFields) -> Drop | None:
        """Replace a drop's fields; None if it does not exist."""

    async def delete_drop(self, drop_id: UUID) -> bool:
        """Delete a drop and release its products; False if it did not exist."""

    async def assign_drop(self, drop_id: UUID, product_ids: list[UUID]) -> None:
        """Make exactly these products belong to the drop."""

    async def stock_levels(self) -> list[StockLevel]:
        """Return units on hand per product and size; sizes at zero are left out."""

    async def list_lots(self, product_id: UUID) -> list[StockLot]:
        """Return a product's lots that still hold units, in FIFO order."""

    async def list_movements(self, product_id: UUID, limit: int) -> list[StockMovement]:
        """Return a product's latest ledger entries, newest first."""

    async def movements_since(self, since: dt.datetime) -> list[StockMovement]:
        """Return every ledger entry from `since` on."""

    async def receive_stock(
        self, product_id: UUID, receipt: StockReceipt, received_at: dt.datetime
    ) -> None:
        """Add a lot per line and limit the product by stock from now on.

        Raises:
            NotFoundError: If the product does not exist.
        """

    async def write_off_stock(self, product_id: UUID, body: StockWriteOff) -> None:
        """Remove units first in, first out.

        Raises:
            NotFoundError: If the product does not exist.
            ConflictError: If there are fewer units (`reason: insufficient_stock`).
        """

    async def order_id_for_key(self, key: UUID) -> UUID | None:
        """Return the order already placed with an idempotency key, if any."""

    async def place_order(self, order: NewOrder, items: list[NewOrderItem]) -> UUID:
        """Save an order and take its stock first in, first out, or do neither.

        Returns:
            The order's id; the earlier order's id if the key was used before.

        Raises:
            ConflictError: `insufficient_stock` or `product_unavailable`.
        """

    async def get_order(self, order_id: UUID) -> OrderDetail | None:
        """Return an order with its lines and history, or None."""

    async def list_orders(
        self, *, status: OrderStatus | None, search: str, limit: int, offset: int
    ) -> OrderPage:
        """Return one page of orders, newest first, and how many match."""

    async def transition_order(self, order_id: UUID, change: OrderStatusChange, actor: str) -> None:
        """Change an order's status; cancelling returns its units to their lots.

        Raises:
            ConflictError: If the status is no longer `from_status`.
        """

    async def sales_since(self, since: dt.datetime) -> list[SalesRecord]:
        """Return the figures of every order placed from `since` on (no personal data)."""

    async def aclose(self) -> None:
        """Release network resources."""
