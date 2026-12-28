"""
Module: stock_service.py

Description:
    Stock use cases: what is on hand, receiving deliveries, writing units off
    and the daily activity behind the stock charts. Units always leave first in,
    first out; the repository does that atomically.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from collections import defaultdict
from collections.abc import Callable
from uuid import UUID

from app.core.errors import NotFoundError, ValidationAppError
from app.repositories.base import CatalogRepository
from app.repositories.commerce_base import CommerceRepository
from app.schemas.catalog import Look, Product
from app.schemas.commerce import (
    MovementKind,
    ProductStock,
    ProductStockDetail,
    SizeStock,
    StockActivityDay,
    StockLevel,
    StockOverview,
    StockReceipt,
    StockWriteOff,
)
from app.services.day_window import DayWindow

LOW_STOCK_THRESHOLD = 3
"""A size with this many units or fewer is shown as low."""

MOVEMENTS_SHOWN = 50

# Clocks differ a little between the admin's computer and the server.
_CLOCK_TOLERANCE = dt.timedelta(minutes=5)


def utc_now() -> dt.datetime:
    """Return the current time (replaceable in tests)."""
    return dt.datetime.now(dt.UTC)


def _row(look: Look, product: Product, levels: list[StockLevel]) -> ProductStock:
    on_hand = {level.size: level.on_hand for level in levels}
    # A size that is no longer offered can still have units on the shelf.
    leftover = sorted(set(on_hand) - set(product.sizes))
    return ProductStock(
        product_id=product.id,
        look_id=look.id,
        look_name=f"{look.collab_primary} × {look.collab_partner}",  # noqa: RUF001  # brand mark
        code=product.code,
        title=product.title,
        category=product.category,
        is_published=product.is_published and look.is_published,
        track_stock=product.track_stock,
        sizes=[
            SizeStock(size=size, on_hand=on_hand.get(size, 0))
            for size in [*product.sizes, *leftover]
        ],
        on_hand=sum(on_hand.values()),
        value_usd=round(sum(level.value_usd for level in levels), 2),
    )


class StockService:
    """Stock use cases.

    Args:
        catalog: The products stock belongs to.
        commerce: Stock storage.
        clock: Returns the current time.
    """

    def __init__(
        self,
        catalog: CatalogRepository,
        commerce: CommerceRepository,
        *,
        clock: Callable[[], dt.datetime] = utc_now,
    ) -> None:
        self._catalog = catalog
        self._commerce = commerce
        self._clock = clock

    async def overview(self) -> StockOverview:
        """Return every product's stock, in lookbook order."""
        levels: defaultdict[UUID, list[StockLevel]] = defaultdict(list)
        for level in await self._commerce.stock_levels():
            levels[level.product_id].append(level)
        return StockOverview(
            low_stock_threshold=LOW_STOCK_THRESHOLD,
            products=[
                _row(look, product, levels[product.id])
                for look in await self._catalog.list_looks()
                for product in look.products
            ],
        )

    async def detail(self, product_id: UUID) -> ProductStockDetail:
        """Return one product's FIFO queue and latest movements.

        Raises:
            NotFoundError: If the product does not exist.
        """
        for row in (await self.overview()).products:
            if row.product_id == product_id:
                return ProductStockDetail(
                    product=row,
                    lots=await self._commerce.list_lots(product_id),
                    movements=await self._commerce.list_movements(product_id, MOVEMENTS_SHOWN),
                )
        raise NotFoundError("Product not found")

    async def receive(self, product_id: UUID, body: StockReceipt) -> ProductStockDetail:
        """Record a delivery. From then on the product is limited by its stock.

        Raises:
            NotFoundError: If the product does not exist.
            ValidationAppError: If a size is not offered, or the delivery is dated
                in the future (its units could be sold before they arrive).
        """
        product = await self._catalog.get_product(product_id)
        if product is None:
            raise NotFoundError("Product not found")
        unknown = [line.size for line in body.lines if line.size not in product.sizes]
        if unknown:
            raise ValidationAppError(f"{', '.join(unknown)} is not a size of this product")
        now = self._clock()
        received_at = body.received_at or now
        if received_at > now + _CLOCK_TOLERANCE:
            raise ValidationAppError("received_at cannot be in the future")
        await self._commerce.receive_stock(product_id, body, received_at)
        return await self.detail(product_id)

    async def write_off(self, product_id: UUID, body: StockWriteOff) -> ProductStockDetail:
        """Remove lost or damaged units.

        Raises:
            NotFoundError: If the product does not exist.
            ConflictError: If there are fewer units than that.
        """
        await self._commerce.write_off_stock(product_id, body)
        return await self.detail(product_id)

    async def activity(self, days: int, utc_offset_minutes: int) -> list[StockActivityDay]:
        """Return units in and out per day, oldest first."""
        window = DayWindow(days, utc_offset_minutes, self._clock())
        moved: defaultdict[tuple[dt.date, MovementKind], int] = defaultdict(int)
        for movement in await self._commerce.movements_since(window.start):
            moved[window.date_of(movement.created_at), movement.kind] += abs(movement.quantity)
        return [
            StockActivityDay(
                date=date,
                received=moved[date, "receipt"],
                sold=moved[date, "sale"],
                returned=moved[date, "return"],
                written_off=moved[date, "write_off"],
            )
            for date in window.dates
        ]
