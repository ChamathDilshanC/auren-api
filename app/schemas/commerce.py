"""
Module: commerce.py

Description:
    Stock, order and drop models: stored records, the request bodies of the
    order endpoint and the admin API, and the aggregates behind the admin
    charts. JSON uses snake_case like the catalog. Amounts are USD.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.catalog import Category, CurrencyCode, Money, SizeLabel

_REQUEST_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)

MAX_LINE_QUANTITY = 10
"""Most units of one product and size in an order, and the cap on published stock."""

OrderStatus = Literal["new", "packed", "shipped", "delivered", "cancelled"]
Fulfilment = Literal["delivery", "pickup"]
PaymentMethod = Literal["card", "cod", "pickup"]
MovementKind = Literal["receipt", "sale", "return", "write_off"]

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
DropNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Quantity = Annotated[int, Field(ge=1, le=100_000)]


def _text(minimum: int, maximum: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=minimum, max_length=maximum)


# ---------------------------------------------------------------------- drops


class DropFields(BaseModel):
    """What an admin sets on a drop."""

    name: Annotated[str, _text(1, 60)]
    note: DropNote = ""
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None
    max_per_order: int | None = Field(
        default=None, ge=1, le=MAX_LINE_QUANTITY, description="Units of each product per order"
    )

    @model_validator(mode="after")
    def _window_ordered(self) -> Self:
        if self.ends_at is not None and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class DropSave(DropFields):
    """Body of `POST /v1/admin/drops` and `PUT /v1/admin/drops/{drop_id}`.

    `product_ids` is the complete list: products left out leave the drop.
    """

    model_config = _REQUEST_CONFIG

    product_ids: list[UUID] = Field(default_factory=list, max_length=200)


class Drop(DropFields):
    """A stored drop."""

    id: UUID


class DropWithProducts(Drop):
    """A drop and the ids of the products it releases."""

    product_ids: list[UUID]


# ---------------------------------------------------------------------- stock


class StockLine(BaseModel):
    """Units received in one size."""

    model_config = _REQUEST_CONFIG

    size: SizeLabel
    quantity: Quantity


class StockReceipt(BaseModel):
    """Body of `POST /v1/admin/stock/{product_id}/receipts`: one delivery."""

    model_config = _REQUEST_CONFIG

    lines: list[StockLine] = Field(min_length=1, max_length=16)
    unit_cost_usd: Money = 0
    received_at: AwareDatetime | None = Field(
        default=None, description="Orders the FIFO queue; now when omitted"
    )
    note: Note = ""

    @field_validator("lines")
    @classmethod
    def _one_line_per_size(cls, lines: list[StockLine]) -> list[StockLine]:
        if len({line.size for line in lines}) != len(lines):
            raise ValueError("each size may appear only once")
        return lines


class StockWriteOff(BaseModel):
    """Body of `POST /v1/admin/stock/{product_id}/write-offs`: lost or damaged units."""

    model_config = _REQUEST_CONFIG

    size: SizeLabel
    quantity: Quantity
    note: Annotated[str, _text(1, 200)] = Field(description="Why the units are gone")


class StockLevel(BaseModel):
    """Units on hand of one product and size, with what they cost."""

    product_id: UUID
    size: str
    on_hand: int
    value_usd: float


class StockLot(BaseModel):
    """A received lot. Lots are listed in the order they are consumed."""

    id: UUID
    size: str
    quantity_received: int
    quantity_remaining: int
    unit_cost_usd: float
    received_at: dt.datetime
    note: str


class StockMovement(BaseModel):
    """One entry of the stock ledger; `quantity` is negative when units leave."""

    id: int
    product_id: UUID | None = None
    size: str
    kind: MovementKind
    quantity: int
    unit_cost_usd: float
    note: str
    created_at: dt.datetime


class SizeStock(BaseModel):
    """Units on hand in one size."""

    size: str
    on_hand: int


class ProductStock(BaseModel):
    """A product's row on the stock page."""

    product_id: UUID
    look_id: UUID
    look_name: str
    code: str
    title: str
    category: Category
    is_published: bool
    track_stock: bool
    sizes: list[SizeStock]
    on_hand: int
    value_usd: float


class StockOverview(BaseModel):
    """Every product's stock. A size at or under the threshold counts as low."""

    low_stock_threshold: int
    products: list[ProductStock]


class ProductStockDetail(BaseModel):
    """One product's FIFO queue and latest movements."""

    product: ProductStock
    lots: list[StockLot]
    movements: list[StockMovement]


class StockActivityDay(BaseModel):
    """Units in and out on one day (all positive)."""

    date: dt.date
    received: int
    sold: int
    returned: int
    written_off: int


# --------------------------------------------------------------------- orders


class OrderLineRequest(BaseModel):
    """A product, size and quantity the shopper wants."""

    model_config = _REQUEST_CONFIG

    product_id: UUID
    size: SizeLabel
    quantity: int = Field(ge=1, le=MAX_LINE_QUANTITY)


class OrderAddress(BaseModel):
    """Where a delivery goes."""

    model_config = _REQUEST_CONFIG

    line1: Annotated[str, _text(3, 100)]
    line2: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    city: Annotated[str, _text(2, 60)]
    postal_code: Annotated[str, _text(2, 12)]
    country: Annotated[str, _text(2, 60)]


class OrderCreate(BaseModel):
    """Body of `POST /v1/orders`.

    Unknown fields are refused, so card details can never be submitted by mistake.
    Prices are not accepted: `expected_total_usd` only lets the API refuse an order
    whose total is not the one the shopper saw.
    """

    model_config = _REQUEST_CONFIG

    idempotency_key: UUID
    fulfilment: Fulfilment
    payment_method: PaymentMethod
    customer_name: Annotated[str, _text(2, 60)]
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$"
        ),
    ]
    phone: Annotated[str, StringConstraints(pattern=r"^\+?[0-9]{7,15}$")]
    address: OrderAddress | None = None
    currency: CurrencyCode
    expected_total_usd: Money
    lines: list[OrderLineRequest] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.fulfilment == "delivery" and self.address is None:
            raise ValueError("a delivery needs an address")
        if self.fulfilment == "pickup" and self.address is not None:
            raise ValueError("a pickup has no address")
        unpaired = {"cod": "delivery", "pickup": "pickup"}.get(self.payment_method)
        if unpaired is not None and unpaired != self.fulfilment:
            raise ValueError(f"{self.payment_method} is not available for {self.fulfilment}")
        return self


class NewOrderItem(BaseModel):
    """A priced order line, ready to store."""

    line_no: int
    product_id: UUID
    code: str
    title: str
    colour_name: str
    size: str
    quantity: int
    unit_price_usd: float


class NewOrder(BaseModel):
    """A validated, priced order, ready to store."""

    number: str
    idempotency_key: UUID
    fulfilment: Fulfilment
    payment_method: PaymentMethod
    customer_name: str
    email: str
    phone: str
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    postal_code: str | None = None
    country: str | None = None
    currency_code: str
    currency_rate: float
    units: int
    subtotal_usd: float
    delivery_usd: float
    total_usd: float


class OrderConfirmation(BaseModel):
    """Response of `POST /v1/orders`. Holds no personal data, so a replayed key leaks none."""

    number: str
    status: OrderStatus
    created_at: dt.datetime
    subtotal_usd: float
    delivery_usd: float
    total_usd: float


class OrderSummary(NewOrder):
    """An order as listed in the admin."""

    model_config = ConfigDict(extra="ignore")

    id: UUID
    status: OrderStatus
    created_at: dt.datetime
    updated_at: dt.datetime


class OrderItem(BaseModel):
    """A stored order line. `cost_usd` is its FIFO cost, or null if stock was not tracked."""

    id: UUID
    product_id: UUID | None
    line_no: int
    code: str
    title: str
    colour_name: str
    size: str
    quantity: int
    unit_price_usd: float
    cost_usd: float | None


class OrderEvent(BaseModel):
    """A step in an order's history."""

    id: int
    status: OrderStatus
    note: str
    actor: str
    created_at: dt.datetime


class OrderDetail(OrderSummary):
    """An order with its lines and history."""

    items: list[OrderItem]
    events: list[OrderEvent]


class OrderView(OrderDetail):
    """An order as the admin sees it, with the statuses it may move to."""

    next_statuses: list[OrderStatus]


class SoldItem(BaseModel):
    """The figures of one order line."""

    code: str
    title: str
    quantity: int
    unit_price_usd: float
    cost_usd: float | None


class SalesRecord(BaseModel):
    """The figures of one order, without the customer."""

    created_at: dt.datetime
    status: OrderStatus
    units: int
    total_usd: float
    items: list[SoldItem]


class OrderPage(BaseModel):
    """One page of orders, newest first."""

    items: list[OrderSummary]
    total: int


class OrderStatusChange(BaseModel):
    """Body of `POST /v1/admin/orders/{order_id}/status`.

    `from_status` is the status the admin was looking at, so two people cannot
    unknowingly act on the same order.
    """

    model_config = _REQUEST_CONFIG

    from_status: OrderStatus
    to_status: OrderStatus
    note: DropNote = ""


# --------------------------------------------------------------------- charts


class SalesDay(BaseModel):
    """Sales on one day, without cancelled orders."""

    date: dt.date
    orders: int
    units: int
    revenue_usd: float


class TopProduct(BaseModel):
    """A best seller."""

    code: str
    title: str
    units: int
    revenue_usd: float


class SalesStats(BaseModel):
    """Aggregates behind the dashboard and orders charts.

    Cancelled orders count only in `status_counts`. `gross_profit_usd` covers the
    lines whose cost is known; `costed_revenue_usd` is the revenue of those lines.
    """

    days: list[SalesDay]
    orders: int
    units: int
    revenue_usd: float
    average_order_usd: float
    costed_revenue_usd: float
    gross_profit_usd: float
    status_counts: dict[OrderStatus, int]
    top_products: list[TopProduct]
