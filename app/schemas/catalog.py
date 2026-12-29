"""
Module: catalog.py

Description:
    Catalog domain models (looks, products, currencies, store settings) and the
    request bodies of the admin API. JSON uses snake_case to mirror the database
    columns one-to-one. Request bodies forbid unknown fields; response models
    ignore extra columns (for example `created_at`).

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

TagSide = Literal["left", "right"]
Category = Literal["outerwear", "tops", "dresses", "bottoms", "footwear", "accessories"]
CENT = Decimal("0.01")

Fraction = Annotated[float, Field(ge=0, le=1)]
"""A position or bound expressed as a fraction (0 to 1) of the look image."""


def _round_money(value: float) -> float:
    # Prices are numeric(10,2) in Postgres; round half-up at the boundary. The value
    # goes through str() so 10.555 is treated as written, not as its binary
    # approximation (10.55499...) that round() would truncate to 10.55.
    return float(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP))


Money = Annotated[float, Field(ge=0, le=1_000_000), AfterValidator(_round_money)]
HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
SizeLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)]
Slug = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", min_length=2, max_length=64)
]
Season = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}\d{2}$")]
ImageUrl = Annotated[str, StringConstraints(pattern=r"^https?://\S+$", max_length=2048)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]

_REQUEST_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _check_box(x0: float, y0: float, x1: float, y1: float) -> None:
    if not (x0 < x1 and y0 < y1):
        raise ValueError("subject box must satisfy box_x0 < box_x1 and box_y0 < box_y1")


class ProductFields(BaseModel):
    """Editable attributes of a garment shown as a hotspot on a look."""

    code: ShortText = Field(description='Collection code shown before the title, e.g. "AK 07"')
    title: ShortText = Field(description='Garment title, e.g. "Tech Trench"')
    price_usd: Money
    hotspot_x: Fraction
    hotspot_y: Fraction
    tag_side: TagSide = "left"
    colour_name: ShortText
    swatches: list[HexColor] = Field(default_factory=list, max_length=8)
    crop_zoom: float = Field(default=2.6, ge=1, le=6, description="Crop magnification (z)")
    description: LongText = ""
    composition: LongText = ""
    fit_care: LongText = ""
    category: Category = Field(default="tops", description="Decides which sizes are allowed")
    sizes: list[SizeLabel] = Field(
        default_factory=lambda: ["S", "M", "L", "XL"], min_length=1, max_length=16
    )
    track_stock: bool = Field(
        default=False, description="False: always available. True: limited by received stock"
    )
    is_published: bool = True


class Product(ProductFields):
    """A stored product. `drop_id` is set through the drop, not on the product."""

    id: UUID
    look_id: UUID
    sort_order: int
    drop_id: UUID | None = Field(default=None, description="The drop that releases this product")


class ProductCreate(ProductFields):
    """Body of `POST /v1/admin/looks/{look_id}/products`."""

    model_config = _REQUEST_CONFIG


class ProductUpdate(BaseModel):
    """Body of `PATCH /v1/admin/products/{product_id}`; omitted fields are unchanged."""

    model_config = _REQUEST_CONFIG

    code: ShortText | None = None
    title: ShortText | None = None
    price_usd: Money | None = None
    hotspot_x: Fraction | None = None
    hotspot_y: Fraction | None = None
    tag_side: TagSide | None = None
    colour_name: ShortText | None = None
    swatches: list[HexColor] | None = Field(default=None, max_length=8)
    crop_zoom: float | None = Field(default=None, ge=1, le=6)
    description: LongText | None = None
    composition: LongText | None = None
    fit_care: LongText | None = None
    category: Category | None = None
    sizes: list[SizeLabel] | None = Field(default=None, min_length=1, max_length=16)
    track_stock: bool | None = None
    is_published: bool | None = None
    sort_order: int | None = Field(default=None, ge=0)


class LookFields(BaseModel):
    """Editable attributes of a look (one lookbook slide)."""

    slug: Slug
    collab_primary: ShortText = Field(description='First collaboration name, e.g. "Asker"')
    collab_partner: ShortText = Field(description='Partner name, e.g. "KODA"')
    season: Season
    image_url: ImageUrl
    image_width: int = Field(default=1744, ge=1, le=20_000)
    image_height: int = Field(default=2336, ge=1, le=20_000)
    box_x0: Fraction
    box_y0: Fraction
    box_x1: Fraction
    box_y1: Fraction
    size_range: ShortText = "S-M-L-XL"
    is_published: bool = True

    @model_validator(mode="after")
    def _validate_box(self) -> Self:
        _check_box(self.box_x0, self.box_y0, self.box_x1, self.box_y1)
        return self


class Look(LookFields):
    """A stored look with its products ordered by `sort_order`."""

    id: UUID
    sort_order: int
    products: list[Product] = Field(default_factory=list)


class LookCreate(LookFields):
    """Body of `POST /v1/admin/looks`."""

    model_config = _REQUEST_CONFIG


class LookUpdate(BaseModel):
    """Body of `PATCH /v1/admin/looks/{look_id}`; omitted fields are unchanged.

    The subject-box ordering rule is re-checked by the service after merging the
    patch with the stored look, because a patch may change only one bound.
    """

    model_config = _REQUEST_CONFIG

    slug: Slug | None = None
    collab_primary: ShortText | None = None
    collab_partner: ShortText | None = None
    season: Season | None = None
    image_url: ImageUrl | None = None
    image_width: int | None = Field(default=None, ge=1, le=20_000)
    image_height: int | None = Field(default=None, ge=1, le=20_000)
    box_x0: Fraction | None = None
    box_y0: Fraction | None = None
    box_x1: Fraction | None = None
    box_y1: Fraction | None = None
    size_range: ShortText | None = None
    is_published: bool | None = None


class ReorderRequest(BaseModel):
    """Body of `POST /v1/admin/looks/reorder`: every look id in the desired order."""

    model_config = _REQUEST_CONFIG

    ids: list[UUID] = Field(min_length=1)


class Currency(BaseModel):
    """A display currency. `rate` converts USD to this currency (USD * rate)."""

    code: CurrencyCode
    symbol: Annotated[str, StringConstraints(min_length=1, max_length=4)]
    rate: float = Field(gt=0, le=1_000_000)
    decimals: int = Field(ge=0, le=4)
    sort_order: int = 0
    is_active: bool = True


class CurrencyUpdate(BaseModel):
    """Body of `PUT /v1/admin/currencies/{code}`; omitted fields are unchanged."""

    model_config = _REQUEST_CONFIG

    symbol: Annotated[str, StringConstraints(min_length=1, max_length=4)] | None = None
    rate: float | None = Field(default=None, gt=0, le=1_000_000)
    decimals: int | None = Field(default=None, ge=0, le=4)
    sort_order: int | None = None
    is_active: bool | None = None


class StoreSettings(BaseModel):
    """Store-wide settings shown on the storefront.

    `default_currency` is the currency a first-time shopper sees; it always names
    an active currency. `live_exchange_rates` lets the storefront use the daily
    live rates instead of the stored ones. Both default for rows written before
    the columns existed.
    """

    store_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
    ]
    free_shipping_threshold_usd: Money
    shipping_fee_usd: Money
    shipping_note: LongText = ""
    default_currency: CurrencyCode = "USD"
    live_exchange_rates: bool = True


class StoreSettingsUpdate(BaseModel):
    """Body of `PATCH /v1/admin/settings`; omitted fields are unchanged."""

    model_config = _REQUEST_CONFIG

    store_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None
    ) = None
    free_shipping_threshold_usd: Money | None = None
    shipping_fee_usd: Money | None = None
    shipping_note: LongText | None = None
    default_currency: CurrencyCode | None = None
    live_exchange_rates: bool | None = None


class ExchangeRates(BaseModel):
    """Where the catalog's currency rates came from.

    `live` means the daily live rates replaced the stored rate of every active
    currency the provider publishes (any other currency keeps its stored rate);
    `stored` means only the stored rates were used.
    """

    source: Literal["live", "stored"]
    as_of: str | None = Field(default=None, description="Live rates' publication date")


class CategorySizes(BaseModel):
    """The sizes a product category may use, smallest first."""

    key: Category
    label: str
    sizes: list[str]


class FootwearSize(BaseModel):
    """One EU footwear size in the other systems (approximate; brands vary)."""

    eu: str
    uk: float
    us_men: float
    us_women: float
    foot_cm: float = Field(description="Foot length that fits, in centimetres")


class SizeGuide(BaseModel):
    """Sizes per category and the footwear conversion chart."""

    categories: list[CategorySizes]
    footwear: list[FootwearSize]


class CatalogDrop(BaseModel):
    """A timed release as shoppers see it."""

    id: UUID
    name: str
    note: str
    starts_at: datetime
    ends_at: datetime | None
    max_per_order: int | None


class CatalogProduct(Product):
    """A product with what can be bought right now.

    `stock` maps every offered size to the units available, capped so the exact
    inventory is not published; null means the product is not limited by stock.
    """

    stock: dict[str, int] | None = None


class CatalogLook(LookFields):
    """A published look with its published products."""

    id: UUID
    sort_order: int
    products: list[CatalogProduct]


class Catalog(BaseModel):
    """Public storefront catalog: published content only.

    A product whose `drop_id` is not in `drops` cannot be bought.
    """

    settings: StoreSettings
    currencies: list[Currency]
    looks: list[CatalogLook]
    drops: list[CatalogDrop] = Field(default_factory=list)
    size_guide: SizeGuide
    exchange_rates: ExchangeRates = Field(default_factory=lambda: ExchangeRates(source="stored"))


class UploadResult(BaseModel):
    """Result of a successful image upload."""

    url: str
    path: str
    content_type: str
    size: int


class AdminMe(BaseModel):
    """The authenticated admin."""

    user_id: str
    email: str | None
    role: str


class Health(BaseModel):
    """Liveness information."""

    status: Literal["ok"]
    version: str
    backend: str
