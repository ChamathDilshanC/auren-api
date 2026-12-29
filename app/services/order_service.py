"""
Module: order_service.py

Description:
    Placing and handling orders. An order is priced from the catalog, never from
    the request, and is refused with a machine-readable reason when something
    changed since the shopper loaded the page. Payments run in test mode: the
    method is stored, card details are never accepted.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
import re
import secrets
from collections import Counter, defaultdict
from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.repositories.commerce_base import CommerceRepository
from app.schemas.catalog import CENT, Catalog, CatalogDrop, CatalogProduct, StoreSettings
from app.schemas.commerce import (
    NewOrder,
    NewOrderItem,
    OrderConfirmation,
    OrderCreate,
    OrderDetail,
    OrderPage,
    OrderStatus,
    OrderStatusChange,
    OrderView,
    SalesDay,
    SalesStats,
    TopProduct,
)
from app.services.catalog_service import CatalogService
from app.services.day_window import DayWindow
from app.services.stock_service import utc_now

# No 0/O or 1/I, so a number survives being read aloud.
_NUMBER_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_STATUSES: tuple[OrderStatus, ...] = ("new", "packed", "shipped", "delivered", "cancelled")
_TOP_PRODUCTS = 5
_SEARCH_LENGTH = 60


def new_order_number() -> str:
    """Return a random order number such as `AUR-7KQ2-9F3D`.

    Random rather than counted, so a number does not tell how much the store sells.
    """
    blocks = ("".join(secrets.choice(_NUMBER_ALPHABET) for _ in range(4)) for _ in range(2))
    return f"AUR-{'-'.join(blocks)}"


def next_statuses(order: OrderDetail) -> list[OrderStatus]:
    """Return the statuses an order may move to, the usual next step first."""
    # A pickup is handed over in the store, so it is never shipped.
    after_packing: OrderStatus = "shipped" if order.fulfilment == "delivery" else "delivered"
    steps: dict[OrderStatus, list[OrderStatus]] = {
        "new": ["packed", "cancelled"],
        "packed": [after_packing, "cancelled"],
        "shipped": ["delivered", "cancelled"],
        "delivered": [],
        "cancelled": [],
    }
    return steps[order.status]


def _refuse(message: str, reason: str, **details: object) -> ConflictError:
    return ConflictError(message, details={"reason": reason, **details})


def _delivery_fee(subtotal: Decimal, settings: StoreSettings, *, pickup: bool) -> Decimal:
    if pickup or subtotal >= Decimal(str(settings.free_shipping_threshold_usd)):
        return Decimal(0)
    return Decimal(str(settings.shipping_fee_usd))


class OrderService:
    """Order use cases.

    Args:
        catalog: Supplies the prices, sizes, drops and currencies shoppers see.
        commerce: Order storage.
        clock: Returns the current time.
    """

    def __init__(
        self,
        catalog: CatalogService,
        commerce: CommerceRepository,
        *,
        clock: Callable[[], dt.datetime] = utc_now,
    ) -> None:
        self._catalog = catalog
        self._commerce = commerce
        self._clock = clock

    async def place(self, body: OrderCreate) -> OrderConfirmation:
        """Place an order, or return the one already placed with the same key.

        Raises:
            ValidationAppError: If lines repeat, or the currency is not offered.
            ConflictError: With `details.reason` set to `product_unavailable`,
                `drop_not_started`, `drop_ended`, `drop_limit`, `price_changed` or
                `insufficient_stock`.
        """
        existing = await self._commerce.order_id_for_key(body.idempotency_key)
        if existing is not None:
            return await self._confirmation(existing)

        catalog = await self._catalog.public_catalog()
        items = self._price_lines(body, catalog)
        subtotal = sum(
            (Decimal(str(item.unit_price_usd)) * item.quantity for item in items), Decimal(0)
        )
        delivery = _delivery_fee(
            subtotal, catalog.settings, pickup=body.fulfilment == "pickup"
        ).quantize(CENT)
        total = subtotal + delivery
        if total != Decimal(str(body.expected_total_usd)).quantize(CENT):
            raise _refuse("Prices have changed", "price_changed", total_usd=float(total))
        currency = next((c for c in catalog.currencies if c.code == body.currency), None)
        if currency is None:
            raise ValidationAppError(f"{body.currency} is not an active currency")

        address = body.address
        order = NewOrder(
            number=new_order_number(),
            idempotency_key=body.idempotency_key,
            fulfilment=body.fulfilment,
            payment_method=body.payment_method,
            customer_name=body.customer_name,
            email=body.email,
            phone=body.phone,
            address_line1=address.line1 if address else None,
            address_line2=(address.line2 or None) if address else None,
            city=address.city if address else None,
            postal_code=address.postal_code if address else None,
            country=address.country if address else None,
            currency_code=currency.code,
            currency_rate=round(currency.rate, 6),
            units=sum(item.quantity for item in items),
            subtotal_usd=float(subtotal),
            delivery_usd=float(delivery),
            total_usd=float(total),
        )
        return await self._confirmation(await self._commerce.place_order(order, items))

    async def _confirmation(self, order_id: UUID) -> OrderConfirmation:
        order = await self._get(order_id)
        return OrderConfirmation.model_validate(order.model_dump())

    def _price_lines(self, body: OrderCreate, catalog: Catalog) -> list[NewOrderItem]:
        products = {product.id: product for look in catalog.looks for product in look.products}
        drops = {drop.id: drop for drop in catalog.drops}
        if len({(line.product_id, line.size) for line in body.lines}) != len(body.lines):
            raise ValidationAppError("Each product and size may appear only once")

        units: Counter[UUID] = Counter()
        for line in body.lines:
            units[line.product_id] += line.quantity
        items: list[NewOrderItem] = []
        for number, line in enumerate(body.lines, start=1):
            product = products.get(line.product_id)
            if product is None or line.size not in product.sizes:
                raise _refuse(
                    "A product is no longer available",
                    "product_unavailable",
                    product_id=str(line.product_id),
                    size=line.size,
                )
            self._check_drop(product, drops, units[product.id])
            items.append(
                NewOrderItem(
                    line_no=number,
                    product_id=product.id,
                    code=product.code,
                    title=product.title,
                    colour_name=product.colour_name,
                    size=line.size,
                    quantity=line.quantity,
                    unit_price_usd=product.price_usd,
                )
            )
        return items

    def _check_drop(
        self, product: CatalogProduct, drops: dict[UUID, CatalogDrop], units: int
    ) -> None:
        if product.drop_id is None:
            return
        product_id = str(product.id)
        drop = drops.get(product.drop_id)
        if drop is None:
            raise _refuse(
                "A product is no longer available", "product_unavailable", product_id=product_id
            )
        now = self._clock()
        if now < drop.starts_at:
            raise _refuse(f"{drop.name} has not started", "drop_not_started", product_id=product_id)
        if drop.ends_at is not None and now >= drop.ends_at:
            raise _refuse(f"{drop.name} has ended", "drop_ended", product_id=product_id)
        if drop.max_per_order is not None and units > drop.max_per_order:
            raise _refuse(
                f"{product.title} is limited to {drop.max_per_order} per order",
                "drop_limit",
                product_id=product_id,
                max_per_order=drop.max_per_order,
            )

    # ------------------------------------------------------------------ admin

    async def list_orders(
        self, *, status: OrderStatus | None, search: str, limit: int, offset: int
    ) -> OrderPage:
        """Return a page of orders whose number, name, email or phone contains `search`."""
        # Only what those fields can contain: this also removes PostgREST's
        # quotes, wildcards and separators.
        needle = re.sub(r"[^\w@.+\- ]", "", search).strip()[:_SEARCH_LENGTH]
        return await self._commerce.list_orders(
            status=status, search=needle, limit=limit, offset=offset
        )

    async def _get(self, order_id: UUID) -> OrderDetail:
        order = await self._commerce.get_order(order_id)
        if order is None:
            raise NotFoundError("Order not found")
        return order

    async def get(self, order_id: UUID) -> OrderView:
        """Return an order with its lines, history and possible next statuses.

        Raises:
            NotFoundError: If the order does not exist.
        """
        order = await self._get(order_id)
        return OrderView(**order.model_dump(), next_statuses=next_statuses(order))

    async def change_status(self, order_id: UUID, body: OrderStatusChange, actor: str) -> OrderView:
        """Move an order to its next status. Cancelling puts its units back in stock.

        Raises:
            NotFoundError: If the order does not exist.
            ConflictError: If someone else changed it first (`order_changed`).
            ValidationAppError: If the status cannot follow the current one.
        """
        order = await self._get(order_id)
        if order.status != body.from_status:
            raise _refuse("This order has changed since you opened it", "order_changed")
        if body.to_status not in next_statuses(order):
            raise ValidationAppError(
                f"A {order.status} {order.fulfilment} order cannot become {body.to_status}"
            )
        await self._commerce.transition_order(order_id, body, actor)
        return await self.get(order_id)

    async def stats(self, days: int, utc_offset_minutes: int) -> SalesStats:
        """Aggregate the orders of the last days for the charts."""
        window = DayWindow(days, utc_offset_minutes, self._clock())
        by_day = {
            date: SalesDay(date=date, orders=0, units=0, revenue_usd=0) for date in window.dates
        }
        status_counts: dict[OrderStatus, int] = dict.fromkeys(_STATUSES, 0)
        sellers: defaultdict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0])
        costed_revenue = profit = 0.0
        for order in await self._commerce.sales_since(window.start):
            status_counts[order.status] += 1
            day = by_day.get(window.date_of(order.created_at))
            if order.status == "cancelled" or day is None:
                continue
            day.orders += 1
            day.units += order.units
            day.revenue_usd = round(day.revenue_usd + order.total_usd, 2)
            for item in order.items:
                revenue = item.quantity * item.unit_price_usd
                seller = sellers[item.code, item.title]
                seller[0] += item.quantity
                seller[1] += revenue
                if item.cost_usd is not None:
                    costed_revenue += revenue
                    profit += revenue - item.cost_usd
        orders = sum(day.orders for day in by_day.values())
        revenue_total = round(sum(day.revenue_usd for day in by_day.values()), 2)
        best = sorted(sellers.items(), key=lambda entry: (-entry[1][1], entry[0]))
        return SalesStats(
            days=list(by_day.values()),
            orders=orders,
            units=sum(day.units for day in by_day.values()),
            revenue_usd=revenue_total,
            average_order_usd=round(revenue_total / orders, 2) if orders else 0,
            costed_revenue_usd=round(costed_revenue, 2),
            gross_profit_usd=round(profit, 2),
            status_counts=status_counts,
            top_products=[
                TopProduct(code=code, title=title, units=int(sold), revenue_usd=round(revenue, 2))
                for (code, title), (sold, revenue) in best[:_TOP_PRODUCTS]
            ],
        )
