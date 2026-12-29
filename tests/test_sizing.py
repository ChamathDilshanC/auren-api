"""
Module: test_sizing.py

Description:
    Category sizes on products and the footwear conversion chart.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ValidationAppError
from app.services.sizing import check_sizes

BOOT = "7f9fffb2-485c-4d0d-b900-85b95a701684"


def test_chart_agrees_with_published_conversions(client: TestClient) -> None:
    response = client.get("/v1/size-guide")
    chart = {row["eu"]: row for row in response.json()["footwear"]}
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert list(chart) == [str(size) for size in range(36, 48)]
    assert chart["42"] == {"eu": "42", "uk": 8, "us_men": 9, "us_women": 10.5, "foot_cm": 26.5}
    assert chart["39"]["foot_cm"] == 24.5


def test_catalog_carries_the_guide_and_categories(client: TestClient) -> None:
    catalog = client.get("/v1/catalog").json()
    boot = next(p for look in catalog["looks"] for p in look["products"] if p["id"] == BOOT)
    assert boot["category"] == "footwear"
    assert boot["sizes"] == ["40", "41", "42", "43", "44", "45"]
    assert {c["key"] for c in catalog["size_guide"]["categories"]} == {
        "outerwear",
        "tops",
        "dresses",
        "bottoms",
        "footwear",
        "accessories",
    }


def test_sizes_are_ordered_and_deduplicated() -> None:
    assert check_sizes("tops", ["XL", "S", "M", "S"]) == ["S", "M", "XL"]
    assert check_sizes("footwear", ["44", "36"]) == ["36", "44"]
    assert check_sizes("accessories", ["One size"]) == ["One size"]


@pytest.mark.parametrize(
    ("category", "sizes"),
    [("footwear", ["M"]), ("tops", ["42"]), ("accessories", ["One size", "M"])],
)
def test_sizes_of_another_category_are_refused(category: str, sizes: list[str]) -> None:
    with pytest.raises(ValidationAppError):
        check_sizes(category, sizes)  # type: ignore[arg-type]  # parametrised literals


def test_changing_the_category_requires_matching_sizes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    url = f"/v1/admin/products/{BOOT}"
    refused = client.patch(url, json={"category": "tops"}, headers=admin_headers)
    assert refused.status_code == 422
    changed = client.patch(url, json={"category": "tops", "sizes": ["M"]}, headers=admin_headers)
    assert changed.json()["sizes"] == ["M"]
    # An unrelated edit does not re-check sizes.
    renamed = client.patch(url, json={"title": "Strap Shirt"}, headers=admin_headers)
    assert renamed.status_code == 200
