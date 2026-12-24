"""
Module: memory.py

Description:
    In-memory catalog repository seeded from `app/data/seed_catalog.json`.
    Used for local development without Supabase and for automated tests.
    State lives in process memory and resets on restart.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.schemas.catalog import (
    Currency,
    Look,
    LookCreate,
    Product,
    ProductCreate,
    StoreSettings,
)

SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "seed_catalog.json"


def load_seed(path: Path = SEED_PATH) -> dict[str, Any]:
    """Read the seed catalog JSON.

    Args:
        path: Location of the seed file.

    Returns:
        The parsed seed document.
    """
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


class InMemoryCatalogRepository:
    """`CatalogRepository` backed by dictionaries guarded by an asyncio lock.

    Returned models are deep copies, so callers can never mutate stored state.

    Args:
        seed: Seed document with `settings`, `currencies` and `looks` keys.
    """

    def __init__(self, seed: dict[str, Any]) -> None:
        self._lock = asyncio.Lock()
        self._settings = StoreSettings.model_validate(seed["settings"])
        self._currencies = {
            item["code"]: Currency.model_validate(item) for item in seed["currencies"]
        }
        self._looks: dict[UUID, Look] = {}
        self._products: dict[UUID, Product] = {}
        for raw_look in seed["looks"]:
            look = Look.model_validate({**raw_look, "products": []})
            self._looks[look.id] = look
            for raw_product in raw_look.get("products", []):
                product = Product.model_validate({**raw_product, "look_id": str(look.id)})
                self._products[product.id] = product

    def _with_products(self, look: Look) -> Look:
        products = sorted(
            (p for p in self._products.values() if p.look_id == look.id),
            key=lambda p: (p.sort_order, str(p.id)),
        )
        return look.model_copy(update={"products": products}, deep=True)

    async def list_looks(self) -> list[Look]:
        """Return all looks ordered by position."""
        looks = sorted(self._looks.values(), key=lambda item: (item.sort_order, str(item.id)))
        return [self._with_products(look) for look in looks]

    async def get_look(self, look_id: UUID) -> Look | None:
        """Return one look or None."""
        look = self._looks.get(look_id)
        return self._with_products(look) if look else None

    async def create_look(self, data: LookCreate, sort_order: int) -> Look:
        """Insert a look."""
        async with self._lock:
            look = Look.model_validate(
                {**data.model_dump(), "id": uuid4(), "sort_order": sort_order, "products": []}
            )
            self._looks[look.id] = look
            return self._with_products(look)

    async def update_look(self, look_id: UUID, changes: dict[str, Any]) -> Look | None:
        """Apply changes to a look."""
        async with self._lock:
            current = self._looks.get(look_id)
            if current is None:
                return None
            self._looks[look_id] = current.model_copy(update=changes)
            return self._with_products(self._looks[look_id])

    async def delete_look(self, look_id: UUID) -> bool:
        """Delete a look and cascade to its products."""
        async with self._lock:
            if self._looks.pop(look_id, None) is None:
                return False
            for product_id in [p.id for p in self._products.values() if p.look_id == look_id]:
                del self._products[product_id]
            return True

    async def reorder_looks(self, ordered_ids: list[UUID]) -> None:
        """Set positions from the given order."""
        async with self._lock:
            for index, look_id in enumerate(ordered_ids, start=1):
                self._looks[look_id] = self._looks[look_id].model_copy(update={"sort_order": index})

    async def get_product(self, product_id: UUID) -> Product | None:
        """Return one product or None."""
        product = self._products.get(product_id)
        return product.model_copy(deep=True) if product else None

    async def create_product(self, look_id: UUID, data: ProductCreate, sort_order: int) -> Product:
        """Insert a product into a look."""
        async with self._lock:
            product = Product.model_validate(
                {**data.model_dump(), "id": uuid4(), "look_id": look_id, "sort_order": sort_order}
            )
            self._products[product.id] = product
            return product.model_copy(deep=True)

    async def update_product(self, product_id: UUID, changes: dict[str, Any]) -> Product | None:
        """Apply changes to a product."""
        async with self._lock:
            current = self._products.get(product_id)
            if current is None:
                return None
            self._products[product_id] = current.model_copy(update=changes)
            return self._products[product_id].model_copy(deep=True)

    async def delete_product(self, product_id: UUID) -> bool:
        """Delete a product."""
        async with self._lock:
            return self._products.pop(product_id, None) is not None

    async def list_currencies(self) -> list[Currency]:
        """Return all currencies ordered by position."""
        items = sorted(self._currencies.values(), key=lambda c: (c.sort_order, c.code))
        return [item.model_copy() for item in items]

    async def update_currency(self, code: str, changes: dict[str, Any]) -> Currency | None:
        """Apply changes to a currency."""
        async with self._lock:
            current = self._currencies.get(code)
            if current is None:
                return None
            self._currencies[code] = current.model_copy(update=changes)
            return self._currencies[code].model_copy()

    async def get_settings(self) -> StoreSettings:
        """Return store settings."""
        return self._settings.model_copy()

    async def update_settings(self, changes: dict[str, Any]) -> StoreSettings:
        """Apply changes to store settings."""
        async with self._lock:
            self._settings = self._settings.model_copy(update=changes)
            return self._settings.model_copy()

    async def aclose(self) -> None:
        """Nothing to release."""
