"""
Module: base.py

Description:
    The persistence contract every catalog backend implements. Services depend on
    this protocol only, so the in-memory and Supabase backends are swappable.
    Repositories persist already-validated data; business rules live in services.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

from typing import Any, Protocol
from uuid import UUID

from app.schemas.catalog import (
    Currency,
    Look,
    LookCreate,
    Product,
    ProductCreate,
    StoreSettings,
)


class CatalogRepository(Protocol):
    """Storage operations for looks, products, currencies and settings.

    All list methods return items ordered by `sort_order` (then a stable key);
    looks always include their products. `changes` dictionaries contain only
    validated column values.
    """

    async def list_looks(self) -> list[Look]:
        """Return every look (published or not) with its products."""

    async def get_look(self, look_id: UUID) -> Look | None:
        """Return one look with its products, or None."""

    async def create_look(self, data: LookCreate, sort_order: int) -> Look:
        """Insert a look at the given position and return it."""

    async def update_look(self, look_id: UUID, changes: dict[str, Any]) -> Look | None:
        """Apply column changes to a look; None if it does not exist."""

    async def delete_look(self, look_id: UUID) -> bool:
        """Delete a look (products cascade); False if it did not exist."""

    async def reorder_looks(self, ordered_ids: list[UUID]) -> None:
        """Atomically set `sort_order` to the 1-based index of each id."""

    async def get_product(self, product_id: UUID) -> Product | None:
        """Return one product, or None."""

    async def create_product(self, look_id: UUID, data: ProductCreate, sort_order: int) -> Product:
        """Insert a product into a look and return it."""

    async def update_product(self, product_id: UUID, changes: dict[str, Any]) -> Product | None:
        """Apply column changes to a product; None if it does not exist."""

    async def delete_product(self, product_id: UUID) -> bool:
        """Delete a product; False if it did not exist."""

    async def list_currencies(self) -> list[Currency]:
        """Return every currency, active or not."""

    async def update_currency(self, code: str, changes: dict[str, Any]) -> Currency | None:
        """Apply column changes to a currency; None if it does not exist."""

    async def get_settings(self) -> StoreSettings:
        """Return the singleton store settings."""

    async def update_settings(self, changes: dict[str, Any]) -> StoreSettings:
        """Apply column changes to the store settings and return them."""

    async def aclose(self) -> None:
        """Release network resources."""
