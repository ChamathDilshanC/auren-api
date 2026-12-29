"""
Module: sizing.py

Description:
    Which sizes each product category may use, and the footwear conversion
    chart. This is the single source of truth: the admin and the storefront
    receive it from the API. The chart is computed from the definitions of the
    size systems rather than fetched, because it never changes: a remote lookup
    would only add latency and a way to fail.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

from collections.abc import Iterable

from app.core.errors import ValidationAppError
from app.schemas.catalog import Category, CategorySizes, FootwearSize, SizeGuide

ONE_SIZE = "One size"
_LETTERS = ("XS", "S", "M", "L", "XL", "XXL")
_EU_FOOTWEAR = tuple(str(size) for size in range(36, 48))

_CATEGORIES: tuple[tuple[Category, str, tuple[str, ...]], ...] = (
    ("outerwear", "Outerwear", _LETTERS),
    ("tops", "Tops", _LETTERS),
    ("dresses", "Dresses & jumpsuits", _LETTERS),
    ("bottoms", "Bottoms", _LETTERS),
    ("footwear", "Footwear", _EU_FOOTWEAR),
    ("accessories", "Accessories", (ONE_SIZE, *_LETTERS)),
)
_SIZES: dict[Category, tuple[str, ...]] = {key: sizes for key, _, sizes in _CATEGORIES}

# Size systems measure the last (the form a shoe is built on), not the foot:
# EU sizes count Paris points (2/3 cm) and UK sizes count barleycorns (1/3 inch)
# from 25 on. The last is about 1.5 cm longer than the foot it fits.
_PARIS_POINT_CM = 2 / 3
_CM_PER_INCH = 2.54
_UK_BARLEYCORN_OFFSET = 25
_LAST_ALLOWANCE_CM = 1.5
_US_MEN_FROM_UK = 1.0
_US_WOMEN_FROM_UK = 2.5


def _half(value: float) -> float:
    return round(value * 2) / 2


def _footwear_row(eu: str) -> FootwearSize:
    last_cm = int(eu) * _PARIS_POINT_CM
    uk = _half(3 * last_cm / _CM_PER_INCH - _UK_BARLEYCORN_OFFSET)
    return FootwearSize(
        eu=eu,
        uk=uk,
        us_men=uk + _US_MEN_FROM_UK,
        us_women=uk + _US_WOMEN_FROM_UK,
        foot_cm=round(last_cm - _LAST_ALLOWANCE_CM, 1),
    )


SIZE_GUIDE = SizeGuide(
    categories=[
        CategorySizes(key=key, label=label, sizes=list(sizes)) for key, label, sizes in _CATEGORIES
    ],
    footwear=[_footwear_row(eu) for eu in _EU_FOOTWEAR],
)


def check_sizes(category: Category, sizes: Iterable[str]) -> list[str]:
    """Check sizes against a category and put them in chart order.

    Args:
        category: The product's category.
        sizes: The chosen size labels.

    Returns:
        The distinct sizes, smallest first.

    Raises:
        ValidationAppError: If a size does not belong to the category, or
            "One size" is combined with others.
    """
    chosen = set(sizes)
    allowed = _SIZES[category]
    unknown = sorted(chosen - set(allowed))
    if unknown:
        raise ValidationAppError(
            f"{', '.join(unknown)} is not a {category} size", details={"allowed": list(allowed)}
        )
    if ONE_SIZE in chosen and len(chosen) > 1:
        raise ValidationAppError(f'"{ONE_SIZE}" cannot be combined with other sizes')
    return [size for size in allowed if size in chosen]
