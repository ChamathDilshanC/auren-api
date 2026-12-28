"""
Module: commerce_supabase.py

Description:
    `CommerceRepository` over PostgREST. Everything that changes stock goes
    through a SQL function (`receive_stock`, `write_off_stock`, `place_order`,
    `transition_order`), because it must happen in one transaction.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from uuid import UUID

from app.core.errors import UpstreamError
from app.repositories.postgrest import RETURN_ROWS, PostgrestRepository
from app.schemas.commerce import (
    Drop,
    DropFields,
    NewOrder,
    NewOrderItem,
    OrderDetail,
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

_ORDER_DETAIL = "*,items:order_items(*),events:order_events(*)"
_SALES_FIELDS = (
    "created_at,status,units,total_usd,"
    "items:order_items(code,title,quantity,unit_price_usd,cost_usd)"
)


def _id_list(ids: list[UUID]) -> str:
    return f"({','.join(str(item) for item in ids)})"


class SupabaseCommerceRepository(PostgrestRepository):
    """`CommerceRepository` implementation over PostgREST."""

    async def list_drops(self) -> list[Drop]:
        """Return every drop, latest start first."""
        rows = await self._all_rows("/drops", {"select": "*", "order": "starts_at.desc,id.asc"})
        return [Drop.model_validate(row) for row in rows]

    async def create_drop(self, data: DropFields) -> Drop:
        """Insert a drop."""
        body = data.model_dump(mode="json", include=set(DropFields.model_fields))
        rows = self._rows(await self._request("POST", "/drops", body=body, prefer=RETURN_ROWS))
        return Drop.model_validate(rows[0])

    async def update_drop(self, drop_id: UUID, data: DropFields) -> Drop | None:
        """Replace a drop's fields."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/drops",
                params={"id": f"eq.{drop_id}"},
                body=data.model_dump(mode="json", include=set(DropFields.model_fields)),
                prefer=RETURN_ROWS,
            )
        )
        return Drop.model_validate(rows[0]) if rows else None

    async def delete_drop(self, drop_id: UUID) -> bool:
        """Delete a drop; the database clears `drop_id` on its products."""
        rows = self._rows(
            await self._request(
                "DELETE", "/drops", params={"id": f"eq.{drop_id}"}, prefer=RETURN_ROWS
            )
        )
        return bool(rows)

    async def assign_drop(self, drop_id: UUID, product_ids: list[UUID]) -> None:
        """Set the drop's products.

        Two requests, in the safe order: products join before others are released,
        so a failure in between can only leave too many products in the drop.
        """
        if product_ids:
            await self._request(
                "PATCH",
                "/products",
                params={"id": f"in.{_id_list(product_ids)}"},
                body={"drop_id": str(drop_id)},
            )
        released = {"drop_id": f"eq.{drop_id}"}
        if product_ids:
            released["id"] = f"not.in.{_id_list(product_ids)}"
        await self._request("PATCH", "/products", params=released, body={"drop_id": None})

    async def stock_levels(self) -> list[StockLevel]:
        """Return units on hand per product and size."""
        rows = await self._all_rows(
            "/stock_levels", {"select": "*", "order": "product_id.asc,size.asc"}
        )
        return [StockLevel.model_validate(row) for row in rows]

    async def list_lots(self, product_id: UUID) -> list[StockLot]:
        """Return a product's open lots in FIFO order."""
        rows = await self._all_rows(
            "/stock_lots",
            {
                "select": "*",
                "product_id": f"eq.{product_id}",
                "quantity_remaining": "gt.0",
                "order": "received_at.asc,seq.asc",
            },
        )
        return [StockLot.model_validate(row) for row in rows]

    async def list_movements(self, product_id: UUID, limit: int) -> list[StockMovement]:
        """Return a product's latest ledger entries."""
        payload = await self._request(
            "GET",
            "/stock_movements",
            params={
                "select": "*",
                "product_id": f"eq.{product_id}",
                "order": "id.desc",
                "limit": str(limit),
            },
        )
        return [StockMovement.model_validate(row) for row in self._rows(payload)]

    async def movements_since(self, since: dt.datetime) -> list[StockMovement]:
        """Return every ledger entry from `since` on."""
        rows = await self._all_rows(
            "/stock_movements",
            {"select": "*", "created_at": f"gte.{since.isoformat()}", "order": "id.asc"},
        )
        return [StockMovement.model_validate(row) for row in rows]

    async def receive_stock(
        self, product_id: UUID, receipt: StockReceipt, received_at: dt.datetime
    ) -> None:
        """Add a lot per line."""
        await self._request(
            "POST",
            "/rpc/receive_stock",
            body={
                "p_product_id": str(product_id),
                "p_lines": [line.model_dump(mode="json") for line in receipt.lines],
                "p_unit_cost_usd": receipt.unit_cost_usd,
                "p_received_at": received_at.isoformat(),
                "p_note": receipt.note,
            },
        )

    async def write_off_stock(self, product_id: UUID, body: StockWriteOff) -> None:
        """Remove units first in, first out."""
        await self._request(
            "POST",
            "/rpc/write_off_stock",
            body={
                "p_product_id": str(product_id),
                "p_size": body.size,
                "p_quantity": body.quantity,
                "p_note": body.note,
            },
        )

    async def order_id_for_key(self, key: UUID) -> UUID | None:
        """Return the order already placed with an idempotency key."""
        rows = self._rows(
            await self._request(
                "GET", "/orders", params={"select": "id", "idempotency_key": f"eq.{key}"}
            )
        )
        return UUID(rows[0]["id"]) if rows else None

    async def place_order(self, order: NewOrder, items: list[NewOrderItem]) -> UUID:
        """Save an order and take its stock."""
        order_id = await self._request(
            "POST",
            "/rpc/place_order",
            body={
                "p_order": order.model_dump(mode="json"),
                "p_items": [item.model_dump(mode="json") for item in items],
            },
        )
        if not isinstance(order_id, str):
            raise UpstreamError("Unexpected database response")
        return UUID(order_id)

    async def get_order(self, order_id: UUID) -> OrderDetail | None:
        """Return an order with its lines and history."""
        rows = self._rows(
            await self._request(
                "GET",
                "/orders",
                params={
                    "select": _ORDER_DETAIL,
                    "id": f"eq.{order_id}",
                    "items.order": "line_no.asc",
                    "events.order": "id.asc",
                },
            )
        )
        return OrderDetail.model_validate(rows[0]) if rows else None

    async def list_orders(
        self, *, status: OrderStatus | None, search: str, limit: int, offset: int
    ) -> OrderPage:
        """Return one page of orders and the exact number that match."""
        params = {
            "select": "*",
            "order": "created_at.desc,id.asc",
            "limit": str(limit),
            "offset": str(offset),
        }
        if status is not None:
            params["status"] = f"eq.{status}"
        if search:
            # The service has removed quotes and wildcards, so the quoted value is inert.
            pattern = f'"*{search}*"'
            columns = ("number", "customer_name", "email", "phone")
            params["or"] = f"({','.join(f'{column}.ilike.{pattern}' for column in columns)})"
        response = await self._send("GET", "/orders", params=params, prefer="count=exact")
        total = response.headers.get("content-range", "").rpartition("/")[2]
        if not total.isdigit():
            raise UpstreamError("Unexpected database response")
        rows = self._rows(response.json())
        return OrderPage(items=[OrderSummary.model_validate(row) for row in rows], total=int(total))

    async def transition_order(self, order_id: UUID, change: OrderStatusChange, actor: str) -> None:
        """Change an order's status."""
        await self._request(
            "POST",
            "/rpc/transition_order",
            body={
                "p_order_id": str(order_id),
                "p_from": change.from_status,
                "p_to": change.to_status,
                "p_note": change.note,
                "p_actor": actor,
            },
        )

    async def sales_since(self, since: dt.datetime) -> list[SalesRecord]:
        """Return the figures of every order placed from `since` on."""
        rows = await self._all_rows(
            "/orders",
            {
                "select": _SALES_FIELDS,
                "created_at": f"gte.{since.isoformat()}",
                "order": "created_at.asc,id.asc",
            },
        )
        return [SalesRecord.model_validate(row) for row in rows]
