"""
Module: supabase.py

Description:
    Catalog repository backed by Supabase Postgres through PostgREST, using the
    service-role key. Queries are expressed as PostgREST filters (no SQL strings),
    so values are always sent as parameters. Reordering uses the
    `reorder_looks` RPC so it runs in one database transaction.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from typing import Any
from uuid import UUID

from app.core.errors import UpstreamError
from app.repositories.postgrest import RETURN_ROWS, PostgrestRepository
from app.schemas.catalog import (
    Currency,
    Look,
    LookCreate,
    Product,
    ProductCreate,
    StoreSettings,
)

LOOK_SELECT = "*,products(*)"
ORDER_PARAMS = {"order": "sort_order.asc,id.asc", "products.order": "sort_order.asc,id.asc"}


class SupabaseCatalogRepository(PostgrestRepository):
    """`CatalogRepository` implementation over PostgREST."""

    async def list_looks(self) -> list[Look]:
        """Return all looks with products, ordered."""
        payload = await self._request(
            "GET", "/looks", params={"select": LOOK_SELECT, **ORDER_PARAMS}
        )
        return [Look.model_validate(row) for row in self._rows(payload)]

    async def get_look(self, look_id: UUID) -> Look | None:
        """Return one look with products."""
        payload = await self._request(
            "GET",
            "/looks",
            params={"select": LOOK_SELECT, "id": f"eq.{look_id}", **ORDER_PARAMS},
        )
        rows = self._rows(payload)
        return Look.model_validate(rows[0]) if rows else None

    async def create_look(self, data: LookCreate, sort_order: int) -> Look:
        """Insert a look."""
        body = {**data.model_dump(mode="json"), "sort_order": sort_order}
        rows = self._rows(await self._request("POST", "/looks", body=body, prefer=RETURN_ROWS))
        return Look.model_validate({**rows[0], "products": []})

    async def update_look(self, look_id: UUID, changes: dict[str, Any]) -> Look | None:
        """Patch a look, then re-read it with products."""
        rows = self._rows(
            await self._request(
                "PATCH", "/looks", params={"id": f"eq.{look_id}"}, body=changes, prefer=RETURN_ROWS
            )
        )
        return await self.get_look(look_id) if rows else None

    async def delete_look(self, look_id: UUID) -> bool:
        """Delete a look; products cascade in the database."""
        rows = self._rows(
            await self._request(
                "DELETE", "/looks", params={"id": f"eq.{look_id}"}, prefer=RETURN_ROWS
            )
        )
        return bool(rows)

    async def reorder_looks(self, ordered_ids: list[UUID]) -> None:
        """Reorder looks atomically through the `reorder_looks` RPC."""
        await self._request(
            "POST", "/rpc/reorder_looks", body={"look_ids": [str(i) for i in ordered_ids]}
        )

    async def get_product(self, product_id: UUID) -> Product | None:
        """Return one product."""
        rows = self._rows(
            await self._request(
                "GET", "/products", params={"id": f"eq.{product_id}", "select": "*"}
            )
        )
        return Product.model_validate(rows[0]) if rows else None

    async def create_product(self, look_id: UUID, data: ProductCreate, sort_order: int) -> Product:
        """Insert a product."""
        body = {**data.model_dump(mode="json"), "look_id": str(look_id), "sort_order": sort_order}
        rows = self._rows(await self._request("POST", "/products", body=body, prefer=RETURN_ROWS))
        return Product.model_validate(rows[0])

    async def update_product(self, product_id: UUID, changes: dict[str, Any]) -> Product | None:
        """Patch a product."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/products",
                params={"id": f"eq.{product_id}"},
                body=changes,
                prefer=RETURN_ROWS,
            )
        )
        return Product.model_validate(rows[0]) if rows else None

    async def delete_product(self, product_id: UUID) -> bool:
        """Delete a product."""
        rows = self._rows(
            await self._request(
                "DELETE", "/products", params={"id": f"eq.{product_id}"}, prefer=RETURN_ROWS
            )
        )
        return bool(rows)

    async def list_currencies(self) -> list[Currency]:
        """Return all currencies."""
        payload = await self._request(
            "GET", "/currencies", params={"select": "*", "order": "sort_order.asc,code.asc"}
        )
        return [Currency.model_validate(row) for row in self._rows(payload)]

    async def update_currency(self, code: str, changes: dict[str, Any]) -> Currency | None:
        """Patch a currency."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/currencies",
                params={"code": f"eq.{code}"},
                body=changes,
                prefer=RETURN_ROWS,
            )
        )
        return Currency.model_validate(rows[0]) if rows else None

    async def get_settings(self) -> StoreSettings:
        """Return the singleton settings row."""
        rows = self._rows(
            await self._request("GET", "/store_settings", params={"id": "eq.true", "select": "*"})
        )
        if not rows:
            raise UpstreamError("Store settings row is missing; run the seed")
        return StoreSettings.model_validate(rows[0])

    async def update_settings(self, changes: dict[str, Any]) -> StoreSettings:
        """Patch the singleton settings row."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/store_settings",
                params={"id": "eq.true"},
                body=changes,
                prefer=RETURN_ROWS,
            )
        )
        if not rows:
            raise UpstreamError("Store settings row is missing; run the seed")
        return StoreSettings.model_validate(rows[0])
