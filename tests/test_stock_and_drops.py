"""
Module: test_stock_and_drops.py

Description:
    Stock levels in the catalog and the admin, write-offs, daily activity, and
    the ordering window and limits of drops.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import UpstreamError
from app.main import create_app
from app.services.day_window import DayWindow
from tests.test_orders import TRENCH, order, reason, receive


def published(client: TestClient, product_id: str) -> dict[str, Any]:
    catalog = client.get("/v1/catalog").json()
    product: dict[str, Any] = next(
        p for look in catalog["looks"] for p in look["products"] if p["id"] == product_id
    )
    return product


def test_products_are_unlimited_until_stock_is_received(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    assert published(client, TRENCH)["stock"] is None
    receive(client, admin_headers, TRENCH, "M", 2, 400)
    receive(client, admin_headers, TRENCH, "L", 500, 400)
    # Every offered size is listed, and large numbers are not published.
    assert published(client, TRENCH)["stock"] == {"S": 0, "M": 2, "L": 10, "XL": 0}


def test_stock_overview_and_write_off(client: TestClient, admin_headers: dict[str, str]) -> None:
    receive(client, admin_headers, TRENCH, "M", 5, 400)
    url = f"/v1/admin/stock/{TRENCH}/write-offs"
    body = {"size": "M", "quantity": 2, "note": "Damaged in transit"}
    detail = client.post(url, json=body, headers=admin_headers).json()
    assert detail["product"]["on_hand"] == 3
    assert detail["product"]["value_usd"] == 1200
    assert [(m["kind"], m["quantity"]) for m in detail["movements"]] == [
        ("write_off", -2),
        ("receipt", 5),
    ]
    too_many = client.post(url, json={**body, "quantity": 9}, headers=admin_headers)
    assert reason(too_many) == "insufficient_stock"
    assert client.post(url, json={**body, "note": ""}, headers=admin_headers).status_code == 422
    rows = client.get("/v1/admin/stock", headers=admin_headers).json()["products"]
    assert len(rows) == 12
    assert rows[0]["look_name"] == "Asker × KODA"  # noqa: RUF001  # brand mark


@pytest.mark.parametrize(
    "changes",
    [
        {"lines": [{"size": "42", "quantity": 1}]},
        {"lines": [{"size": "M", "quantity": 0}]},
        {"lines": [{"size": "M", "quantity": 1}, {"size": "M", "quantity": 2}]},
        {"received_at": "2999-01-01T00:00:00Z"},
        {"received_at": "2026-12-01T00:00:00"},
    ],
)
def test_invalid_receipts_are_refused(
    client: TestClient, admin_headers: dict[str, str], changes: dict[str, Any]
) -> None:
    body = {"lines": [{"size": "M", "quantity": 1}], **changes}
    response = client.post(f"/v1/admin/stock/{TRENCH}/receipts", json=body, headers=admin_headers)
    assert response.status_code == 422


def test_unknown_products_have_no_stock(client: TestClient, admin_headers: dict[str, str]) -> None:
    url = f"/v1/admin/stock/{uuid4()}"
    body = {"lines": [{"size": "M", "quantity": 1}]}
    assert client.get(url, headers=admin_headers).status_code == 404
    assert client.post(f"{url}/receipts", json=body, headers=admin_headers).status_code == 404


def test_activity_counts_units_per_day(client: TestClient, admin_headers: dict[str, str]) -> None:
    receive(client, admin_headers, TRENCH, "M", 5, 400)
    client.post("/v1/orders", json=order())
    days = client.get("/v1/admin/stock/activity?days=7", headers=admin_headers).json()
    assert len(days) == 7
    assert (days[-1]["received"], days[-1]["sold"], days[-1]["returned"]) == (5, 1, 0)


def test_days_follow_the_viewers_time_zone() -> None:
    now = dt.datetime(2026, 12, 28, 20, 0, tzinfo=dt.UTC)  # already the 29th in Colombo
    window = DayWindow(7, 330, now)
    assert window.dates[-1] == dt.date(2026, 12, 29)
    assert window.start == dt.datetime(2026, 12, 22, 18, 30, tzinfo=dt.UTC)
    assert window.date_of(now) == dt.date(2026, 12, 29)


def test_the_catalog_survives_a_stock_outage(settings: Settings) -> None:
    app = create_app(settings)

    async def broken() -> Any:
        raise UpstreamError("Database request failed")

    app.state.container.commerce.stock_levels = broken
    with TestClient(app) as client:
        response = client.get("/v1/catalog")
    assert response.status_code == 200
    assert len(response.json()["looks"]) == 5


# ---------------------------------------------------------------------- drops


def drop(starts_in: float, ends_in: float | None = None, **changes: Any) -> dict[str, Any]:
    """A drop of the trench coat; times are hours from now."""
    now = dt.datetime.now(dt.UTC)
    return {
        "name": "Winter Drop",
        "starts_at": (now + dt.timedelta(hours=starts_in)).isoformat(),
        "ends_at": (now + dt.timedelta(hours=ends_in)).isoformat() if ends_in else None,
        "product_ids": [TRENCH],
        **changes,
    }


@pytest.mark.parametrize(
    ("window", "expected"),
    [((1, None), "drop_not_started"), ((-2, -1), "drop_ended"), ((-1, 1), None)],
)
def test_drop_products_sell_only_inside_the_window(
    client: TestClient,
    admin_headers: dict[str, str],
    window: tuple[float, float | None],
    expected: str | None,
) -> None:
    saved = client.post("/v1/admin/drops", json=drop(*window), headers=admin_headers)
    assert saved.status_code == 201
    catalog = client.get("/v1/catalog").json()
    assert [d["name"] for d in catalog["drops"]] == ["Winter Drop"]
    assert published(client, TRENCH)["drop_id"] == saved.json()["id"]
    response = client.post("/v1/orders", json=order())
    if expected is None:
        assert response.status_code == 201
    else:
        assert reason(response) == expected


def test_the_limit_counts_every_size_of_a_product(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    client.post("/v1/admin/drops", json=drop(-1, max_per_order=1), headers=admin_headers)
    lines = [{"product_id": TRENCH, "size": size, "quantity": 1} for size in ("M", "L")]
    refused = client.post("/v1/orders", json=order(lines=lines, expected_total_usd=2480))
    assert reason(refused) == "drop_limit"
    assert client.post("/v1/orders", json=order()).status_code == 201


def test_products_leave_a_drop_when_it_is_replaced_or_deleted(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    saved = client.post("/v1/admin/drops", json=drop(1), headers=admin_headers).json()
    url = f"/v1/admin/drops/{saved['id']}"
    emptied = client.put(url, json=drop(1, product_ids=[]), headers=admin_headers)
    assert emptied.json()["product_ids"] == []
    assert client.get("/v1/catalog").json()["drops"] == []
    client.put(url, json=drop(1), headers=admin_headers)
    listed = client.get("/v1/admin/drops", headers=admin_headers).json()
    assert listed[0]["product_ids"] == [TRENCH]
    assert client.delete(url, headers=admin_headers).status_code == 204
    assert client.delete(url, headers=admin_headers).status_code == 404
    assert published(client, TRENCH)["drop_id"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"product_ids": [str(uuid4())]},
        {"product_ids": [TRENCH, TRENCH]},
        {"ends_at": "2020-01-01T00:00:00Z"},
        {"name": " "},
        {"max_per_order": 0},
    ],
)
def test_invalid_drops_are_refused(
    client: TestClient, admin_headers: dict[str, str], changes: dict[str, Any]
) -> None:
    body = drop(1, **changes)
    assert client.post("/v1/admin/drops", json=body, headers=admin_headers).status_code == 422


def test_a_product_cannot_join_a_drop_through_its_own_form(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    body = {"drop_id": str(uuid4())}
    response = client.patch(f"/v1/admin/products/{TRENCH}", json=body, headers=admin_headers)
    assert response.status_code == 422
