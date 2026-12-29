"""
Module: drop_service.py

Description:
    Timed releases: which products a drop contains and when they can be bought.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

from collections import defaultdict
from uuid import UUID

from app.core.errors import NotFoundError, ValidationAppError
from app.repositories.base import CatalogRepository
from app.repositories.commerce_base import CommerceRepository
from app.schemas.commerce import Drop, DropSave, DropWithProducts


class DropService:
    """Drop use cases.

    Args:
        catalog: The products a drop may contain.
        commerce: Drop storage.
    """

    def __init__(self, catalog: CatalogRepository, commerce: CommerceRepository) -> None:
        self._catalog = catalog
        self._commerce = commerce

    async def list_drops(self) -> list[DropWithProducts]:
        """Return every drop with its products, latest start first."""
        members: defaultdict[UUID, list[UUID]] = defaultdict(list)
        for look in await self._catalog.list_looks():
            for product in look.products:
                if product.drop_id is not None:
                    members[product.drop_id].append(product.id)
        return [
            DropWithProducts(**drop.model_dump(), product_ids=members[drop.id])
            for drop in await self._commerce.list_drops()
        ]

    async def create(self, body: DropSave) -> DropWithProducts:
        """Create a drop. Products that were in another drop move to this one.

        Raises:
            ValidationAppError: If a product does not exist.
        """
        await self._require_products(body.product_ids)
        return await self._assign(await self._commerce.create_drop(body), body.product_ids)

    async def replace(self, drop_id: UUID, body: DropSave) -> DropWithProducts:
        """Replace a drop's fields and products.

        Raises:
            NotFoundError: If the drop does not exist.
            ValidationAppError: If a product does not exist.
        """
        await self._require_products(body.product_ids)
        drop = await self._commerce.update_drop(drop_id, body)
        if drop is None:
            raise NotFoundError("Drop not found")
        return await self._assign(drop, body.product_ids)

    async def delete(self, drop_id: UUID) -> None:
        """Delete a drop. Its products become ordinary products, on sale at once.

        Raises:
            NotFoundError: If the drop does not exist.
        """
        if not await self._commerce.delete_drop(drop_id):
            raise NotFoundError("Drop not found")

    async def _assign(self, drop: Drop, product_ids: list[UUID]) -> DropWithProducts:
        await self._commerce.assign_drop(drop.id, product_ids)
        return DropWithProducts(**drop.model_dump(), product_ids=product_ids)

    async def _require_products(self, product_ids: list[UUID]) -> None:
        known = {p.id for look in await self._catalog.list_looks() for p in look.products}
        if len(set(product_ids)) != len(product_ids) or not known.issuperset(product_ids):
            raise ValidationAppError("product_ids must name existing products once each")
