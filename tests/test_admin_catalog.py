"""
Module: test_admin_catalog.py

Description:
    Admin CRUD for looks and products, reordering, currencies and settings
    (including the default currency), with validation and conflict failure paths.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

import asyncio
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from app.repositories.commerce_memory import InMemoryCommerceRepository
from app.repositories.memory import InMemoryCatalogRepository, load_seed
from app.services.catalog_service import CatalogService

NEW_LOOK: dict[str, Any] = {
    "slug": "halo-strand",
    "collab_primary": "Halo",
    "collab_partner": "STRAND",
    "season": "SS27",
    "image_url": "https://example.com/look.webp",
    "box_x0": 0.3,
    "box_y0": 0.1,
    "box_x1": 0.7,
    "box_y1": 0.9,
}

NEW_PRODUCT: dict[str, Any] = {
    "code": "HS 01",
    "title": "Shell Vest",
    "price_usd": 399.999,
    "hotspot_x": 0.5,
    "hotspot_y": 0.4,
    "tag_side": "right",
    "colour_name": "Ash",
    "swatches": ["#aaaaaa"],
}


def test_create_look_appends_at_end(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.post("/v1/admin/looks", json=NEW_LOOK, headers=admin_headers)
    assert response.status_code == 201
    created = response.json()
    assert created["sort_order"] == 6
    assert created["products"] == []
    assert created["size_range"] == "S-M-L-XL"


def test_duplicate_slug_is_409(client: TestClient, admin_headers: dict[str, str]) -> None:
    duplicate = {**NEW_LOOK, "slug": "asker-koda"}
    response = client.post("/v1/admin/looks", json=duplicate, headers=admin_headers)
    assert response.status_code == 409


def test_inverted_box_is_422(client: TestClient, admin_headers: dict[str, str]) -> None:
    bad = {**NEW_LOOK, "box_x0": 0.8}
    assert client.post("/v1/admin/looks", json=bad, headers=admin_headers).status_code == 422


def test_unknown_field_is_422(client: TestClient, admin_headers: dict[str, str]) -> None:
    bad = {**NEW_LOOK, "admin": True}
    assert client.post("/v1/admin/looks", json=bad, headers=admin_headers).status_code == 422


def test_patch_revalidates_merged_box(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    # x0 = 0.75 is a valid fraction on its own but exceeds the stored x1 (0.727).
    response = client.patch(
        f"/v1/admin/looks/{look['id']}", json={"box_x0": 0.75}, headers=admin_headers
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_patch_updates_look(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    response = client.patch(
        f"/v1/admin/looks/{look['id']}",
        json={"season": "SS28", "box_y1": 0.83},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["season"] == "SS28"
    assert response.json()["box_y1"] == 0.83
    assert len(response.json()["products"]) == 2


def test_patch_slug_conflict_is_409(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    response = client.patch(
        f"/v1/admin/looks/{look['id']}", json={"slug": "nord-hale"}, headers=admin_headers
    )
    assert response.status_code == 409


def test_missing_look_is_404(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.get(f"/v1/admin/looks/{uuid4()}", headers=admin_headers)
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Look not found"}}


def test_delete_look_cascades(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    product_id = look["products"][0]["id"]
    assert client.delete(f"/v1/admin/looks/{look['id']}", headers=admin_headers).status_code == 204
    assert (
        client.patch(
            f"/v1/admin/products/{product_id}", json={"title": "x"}, headers=admin_headers
        ).status_code
        == 404
    )
    assert client.delete(f"/v1/admin/looks/{look['id']}", headers=admin_headers).status_code == 404


def test_reorder_looks(client: TestClient, admin_headers: dict[str, str]) -> None:
    ids = [look["id"] for look in client.get("/v1/admin/looks", headers=admin_headers).json()]
    reversed_ids = list(reversed(ids))
    response = client.post(
        "/v1/admin/looks/reorder", json={"ids": reversed_ids}, headers=admin_headers
    )
    assert response.status_code == 200
    assert [look["id"] for look in response.json()] == reversed_ids
    assert client.get("/v1/catalog").json()["looks"][0]["slug"] == "nord-hale"


def test_reorder_rejects_partial_or_duplicate(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    ids = [look["id"] for look in client.get("/v1/admin/looks", headers=admin_headers).json()]
    partial = client.post("/v1/admin/looks/reorder", json={"ids": ids[:2]}, headers=admin_headers)
    duplicate = client.post(
        "/v1/admin/looks/reorder", json={"ids": [*ids[:-1], ids[0]]}, headers=admin_headers
    )
    assert partial.status_code == 422
    assert duplicate.status_code == 422


def test_product_lifecycle(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[1]
    created = client.post(
        f"/v1/admin/looks/{look['id']}/products", json=NEW_PRODUCT, headers=admin_headers
    )
    assert created.status_code == 201
    product = created.json()
    assert product["sort_order"] == 4
    assert product["price_usd"] == 400.0
    assert product["sizes"] == ["S", "M", "L", "XL"]

    moved = client.patch(
        f"/v1/admin/products/{product['id']}",
        json={"hotspot_x": 0.1234, "hotspot_y": 0.5678},
        headers=admin_headers,
    )
    assert moved.status_code == 200
    assert (moved.json()["hotspot_x"], moved.json()["hotspot_y"]) == (0.1234, 0.5678)

    deleted = client.delete(f"/v1/admin/products/{product['id']}", headers=admin_headers)
    assert deleted.status_code == 204


def test_product_validation(client: TestClient, admin_headers: dict[str, str]) -> None:
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    url = f"/v1/admin/looks/{look['id']}/products"
    assert (
        client.post(url, json={**NEW_PRODUCT, "hotspot_x": 1.2}, headers=admin_headers).status_code
        == 422
    )
    assert (
        client.post(
            url, json={**NEW_PRODUCT, "swatches": ["red"]}, headers=admin_headers
        ).status_code
        == 422
    )
    assert (
        client.post(url, json={**NEW_PRODUCT, "price_usd": -1}, headers=admin_headers).status_code
        == 422
    )
    assert (
        client.post(url, json={**NEW_PRODUCT, "sizes": []}, headers=admin_headers).status_code
        == 422
    )
    missing = client.post(
        f"/v1/admin/looks/{uuid4()}/products", json=NEW_PRODUCT, headers=admin_headers
    )
    assert missing.status_code == 404


def test_currency_update(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.put("/v1/admin/currencies/eur", json={"rate": 0.95}, headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["rate"] == 0.95
    assert (
        client.put("/v1/admin/currencies/XYZ", json={"rate": 2}, headers=admin_headers).status_code
        == 404
    )


def test_base_currency_is_protected(client: TestClient, admin_headers: dict[str, str]) -> None:
    rate = client.put("/v1/admin/currencies/USD", json={"rate": 1.1}, headers=admin_headers)
    inactive = client.put(
        "/v1/admin/currencies/USD", json={"is_active": False}, headers=admin_headers
    )
    symbol = client.put("/v1/admin/currencies/USD", json={"symbol": "US$"}, headers=admin_headers)
    assert rate.status_code == 422
    assert inactive.status_code == 422
    assert symbol.status_code == 200


def test_settings_update(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.patch(
        "/v1/admin/settings",
        json={"store_name": "AUREN Studio", "free_shipping_threshold_usd": 750},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert client.get("/v1/catalog").json()["settings"]["store_name"] == "AUREN Studio"
    assert (
        client.get("/v1/admin/settings", headers=admin_headers).json()[
            "free_shipping_threshold_usd"
        ]
        == 750
    )
    blank = client.patch("/v1/admin/settings", json={"store_name": "  "}, headers=admin_headers)
    assert blank.status_code == 422


def test_settings_reject_explicit_nulls(client: TestClient, admin_headers: dict[str, str]) -> None:
    for field in ("store_name", "default_currency", "live_exchange_rates"):
        response = client.patch("/v1/admin/settings", json={field: None}, headers=admin_headers)
        assert response.status_code == 422, field
    assert client.get("/v1/catalog").json()["settings"]["store_name"] == "AUREN"


def test_default_currency_must_be_active(client: TestClient, admin_headers: dict[str, str]) -> None:
    def set_default(code: str) -> int:
        response = client.patch(
            "/v1/admin/settings", json={"default_currency": code}, headers=admin_headers
        )
        return int(response.status_code)

    assert set_default("XYZ") == 422
    assert set_default("eur") == 422  # codes are upper-case ISO 4217
    client.put("/v1/admin/currencies/JPY", json={"is_active": False}, headers=admin_headers)
    assert set_default("JPY") == 422
    assert set_default("EUR") == 200
    assert client.get("/v1/catalog").json()["settings"]["default_currency"] == "EUR"


def test_default_currency_cannot_be_deactivated(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    blocked = client.put(
        "/v1/admin/currencies/LKR", json={"is_active": False}, headers=admin_headers
    )
    assert blocked.status_code == 422
    assert "default currency" in blocked.json()["error"]["message"]

    client.patch("/v1/admin/settings", json={"default_currency": "USD"}, headers=admin_headers)
    allowed = client.put(
        "/v1/admin/currencies/LKR", json={"is_active": False}, headers=admin_headers
    )
    assert allowed.status_code == 200


def test_catalog_falls_back_to_usd_when_the_default_is_inactive() -> None:
    # Only possible through a direct database edit; the catalog must stay usable.
    repository = InMemoryCatalogRepository(load_seed())
    service = CatalogService(repository, InMemoryCommerceRepository(repository))

    async def run() -> str:
        await repository.update_currency("LKR", {"is_active": False})
        return (await service.public_catalog()).settings.default_currency

    assert asyncio.run(run()) == "USD"


def test_prices_round_half_up(client: TestClient, admin_headers: dict[str, str]) -> None:
    # Regression: round() turned 10.555 into 10.55 (binary float + banker's rounding).
    look = client.get("/v1/admin/looks", headers=admin_headers).json()[0]
    url = f"/v1/admin/looks/{look['id']}/products"
    for submitted, stored in ((10.555, 10.56), (0.125, 0.13), (1240, 1240.0)):
        body = client.post(url, json={**NEW_PRODUCT, "price_usd": submitted}, headers=admin_headers)
        assert body.json()["price_usd"] == stored
