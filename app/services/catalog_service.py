"""
Module: catalog_service.py

Description:
    Business rules for the public catalog and every admin write: publication
    filtering, ordering, slug uniqueness, patch-then-validate merging, reorder
    integrity and base-currency protection.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError

from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.repositories.base import CatalogRepository
from app.schemas.catalog import (
    Catalog,
    Currency,
    CurrencyUpdate,
    Look,
    LookCreate,
    LookFields,
    LookUpdate,
    Product,
    ProductCreate,
    ProductFields,
    ProductUpdate,
    ReorderRequest,
    StoreSettings,
    StoreSettingsUpdate,
)

BASE_CURRENCY = "USD"


def _validate_merged(model: type[BaseModel], current: BaseModel, changes: dict[str, Any]) -> None:
    """Re-validate a stored object with a patch applied.

    Partial updates are validated field-by-field by their schema; cross-field
    rules (such as the subject box ordering) need the merged result.
    """
    merged = {**current.model_dump(include=set(model.model_fields)), **changes}
    try:
        model.model_validate(merged)
    except ValidationError as exc:
        raise ValidationAppError(
            "Update is invalid", details=exc.errors(include_url=False, include_context=False)
        ) from exc


def _next_position(orders: list[int]) -> int:
    return max(orders, default=0) + 1


class CatalogService:
    """Catalog use cases over a `CatalogRepository`.

    Args:
        repository: The persistence backend.
    """

    def __init__(self, repository: CatalogRepository) -> None:
        self._repo = repository

    async def public_catalog(self) -> Catalog:
        """Build the storefront catalog.

        Returns:
            Settings, active currencies and published looks containing only their
            published products, all in display order.
        """
        settings = await self._repo.get_settings()
        currencies = [c for c in await self._repo.list_currencies() if c.is_active]
        looks = [
            look.model_copy(update={"products": [p for p in look.products if p.is_published]})
            for look in await self._repo.list_looks()
            if look.is_published
        ]
        return Catalog(settings=settings, currencies=currencies, looks=looks)

    async def list_looks(self) -> list[Look]:
        """Return every look, including unpublished ones (admin view)."""
        return await self._repo.list_looks()

    async def get_look(self, look_id: UUID) -> Look:
        """Return one look.

        Raises:
            NotFoundError: If the look does not exist.
        """
        look = await self._repo.get_look(look_id)
        if look is None:
            raise NotFoundError("Look not found")
        return look

    async def _ensure_unique_slug(self, slug: str, *, ignore_id: UUID | None = None) -> None:
        for look in await self._repo.list_looks():
            if look.slug == slug and look.id != ignore_id:
                raise ConflictError(f'Slug "{slug}" is already used by another look')

    async def create_look(self, body: LookCreate) -> Look:
        """Create a look at the end of the lookbook.

        Raises:
            ConflictError: If the slug is taken.
        """
        await self._ensure_unique_slug(body.slug)
        looks = await self._repo.list_looks()
        return await self._repo.create_look(body, _next_position([lk.sort_order for lk in looks]))

    async def update_look(self, look_id: UUID, body: LookUpdate) -> Look:
        """Apply a partial update to a look.

        Raises:
            NotFoundError: If the look does not exist.
            ValidationAppError: If the merged look is invalid (e.g. inverted box).
            ConflictError: If the new slug is taken.
        """
        current = await self.get_look(look_id)
        changes = body.model_dump(mode="json", exclude_unset=True)
        if not changes:
            return current
        _validate_merged(LookFields, current, changes)
        if "slug" in changes and changes["slug"] != current.slug:
            await self._ensure_unique_slug(changes["slug"], ignore_id=look_id)
        updated = await self._repo.update_look(look_id, changes)
        if updated is None:
            raise NotFoundError("Look not found")
        return updated

    async def delete_look(self, look_id: UUID) -> None:
        """Delete a look and its products.

        Raises:
            NotFoundError: If the look does not exist.
        """
        if not await self._repo.delete_look(look_id):
            raise NotFoundError("Look not found")

    async def reorder_looks(self, body: ReorderRequest) -> list[Look]:
        """Set the lookbook order.

        Args:
            body: Every existing look id exactly once, in the desired order.

        Returns:
            All looks in their new order.

        Raises:
            ValidationAppError: If ids are missing, duplicated or unknown.
        """
        existing = {look.id for look in await self._repo.list_looks()}
        if len(body.ids) != len(set(body.ids)) or set(body.ids) != existing:
            raise ValidationAppError("ids must list every look exactly once")
        await self._repo.reorder_looks(body.ids)
        return await self._repo.list_looks()

    async def create_product(self, look_id: UUID, body: ProductCreate) -> Product:
        """Add a product to the end of a look.

        Raises:
            NotFoundError: If the look does not exist.
        """
        look = await self.get_look(look_id)
        position = _next_position([p.sort_order for p in look.products])
        return await self._repo.create_product(look_id, body, position)

    async def update_product(self, product_id: UUID, body: ProductUpdate) -> Product:
        """Apply a partial update to a product.

        Raises:
            NotFoundError: If the product does not exist.
            ValidationAppError: If the merged product is invalid.
        """
        current = await self._repo.get_product(product_id)
        if current is None:
            raise NotFoundError("Product not found")
        changes = body.model_dump(mode="json", exclude_unset=True)
        if not changes:
            return current
        _validate_merged(ProductFields, current, changes)
        updated = await self._repo.update_product(product_id, changes)
        if updated is None:
            raise NotFoundError("Product not found")
        return updated

    async def delete_product(self, product_id: UUID) -> None:
        """Delete a product.

        Raises:
            NotFoundError: If the product does not exist.
        """
        if not await self._repo.delete_product(product_id):
            raise NotFoundError("Product not found")

    async def list_currencies(self) -> list[Currency]:
        """Return every currency, including inactive ones."""
        return await self._repo.list_currencies()

    async def update_currency(self, code: str, body: CurrencyUpdate) -> Currency:
        """Update a currency's symbol, rate, decimals, position or active flag.

        USD is the base of every stored price, so its rate must stay 1 and it must
        stay active; otherwise every converted price would silently be wrong.

        Raises:
            NotFoundError: If the currency does not exist.
            ValidationAppError: If the update would break the base currency.
        """
        code = code.upper()
        changes = body.model_dump(mode="json", exclude_unset=True)
        if code == BASE_CURRENCY and (
            changes.get("rate", 1) != 1 or changes.get("is_active", True) is False
        ):
            raise ValidationAppError(
                "USD is the base currency: its rate must be 1 and it stays active"
            )
        if not changes:
            for currency in await self._repo.list_currencies():
                if currency.code == code:
                    return currency
            raise NotFoundError("Currency not found")
        updated = await self._repo.update_currency(code, changes)
        if updated is None:
            raise NotFoundError("Currency not found")
        return updated

    async def get_settings(self) -> StoreSettings:
        """Return store settings."""
        return await self._repo.get_settings()

    async def update_settings(self, body: StoreSettingsUpdate) -> StoreSettings:
        """Apply a partial update to the store settings."""
        changes = body.model_dump(mode="json", exclude_unset=True)
        if not changes:
            return await self._repo.get_settings()
        return await self._repo.update_settings(changes)
