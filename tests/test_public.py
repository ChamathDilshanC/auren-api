"""
Module: test_public.py

Description:
    Health endpoint and public catalog behaviour: seed counts, ordering,
    publication filtering and caching headers.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-29
"""

from fastapi.testclient import TestClient


def test_health_reports_backend(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "1.0.0", "backend": "memory"}
    assert response.headers["x-content-type-options"] == "nosniff"


def test_catalog_returns_seed_in_order(client: TestClient) -> None:
    body = client.get("/v1/catalog").json()
    slugs = [look["slug"] for look in body["looks"]]
    assert slugs == ["asker-koda", "vesper-rune", "morrow-tekton", "lumen-aiso", "nord-hale"]
    assert sum(len(look["products"]) for look in body["looks"]) == 12
    assert [c["code"] for c in body["currencies"]] == ["LKR", "USD", "EUR", "GBP", "JPY"]
    assert body["settings"]["store_name"] == "AUREN"
    assert body["settings"]["default_currency"] == "LKR"


def test_catalog_first_look_matches_specification(client: TestClient) -> None:
    look = client.get("/v1/catalog").json()["looks"][0]
    assert (look["box_x0"], look["box_y0"], look["box_x1"], look["box_y1"]) == (
        0.298,
        0.196,
        0.727,
        0.822,
    )
    trench, boot = look["products"]
    assert (trench["code"], trench["title"], trench["price_usd"]) == ("AK 07", "Tech Trench", 1240)
    assert (trench["hotspot_x"], trench["hotspot_y"], trench["tag_side"]) == (0.44, 0.38, "left")
    assert boot["crop_zoom"] == 3.4
    assert trench["price_usd"] + boot["price_usd"] == 1800


def test_catalog_has_cache_header(client: TestClient) -> None:
    response = client.get("/v1/catalog")
    assert response.headers["cache-control"] == "public, max-age=0, must-revalidate"


def test_unpublished_content_is_hidden(client: TestClient, admin_headers: dict[str, str]) -> None:
    looks = client.get("/v1/admin/looks", headers=admin_headers).json()
    first, second = looks[0], looks[1]
    client.patch(
        f"/v1/admin/looks/{first['id']}", json={"is_published": False}, headers=admin_headers
    )
    client.patch(
        f"/v1/admin/products/{second['products'][0]['id']}",
        json={"is_published": False},
        headers=admin_headers,
    )

    catalog = client.get("/v1/catalog").json()
    assert first["slug"] not in [look["slug"] for look in catalog["looks"]]
    vesper = next(look for look in catalog["looks"] if look["slug"] == "vesper-rune")
    assert len(vesper["products"]) == 2


def test_inactive_currency_is_hidden(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.put("/v1/admin/currencies/JPY", json={"is_active": False}, headers=admin_headers)
    codes = [c["code"] for c in client.get("/v1/catalog").json()["currencies"]]
    assert "JPY" not in codes


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    response = client.get("/v1/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
