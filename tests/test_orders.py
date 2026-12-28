"""
Module: test_orders.py

Description:
    Placing orders (pricing, refusals, retries, stock), the admin order workflow
    and the sales statistics, over the in-memory backend.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

TRENCH = "211dc144-6cc7-47e0-b598-1481ba6473f3"  # $1,240
BOOT = "7f9fffb2-485c-4d0d-b900-85b95a701684"  # $560
RUNNER = "90a0ff31-3b5a-4dda-9f9d-80ad98cc454b"  # $290, below free delivery


def order(**changes: Any) -> dict[str, Any]:
    """A valid order for one trench coat, with overrides."""
    return {
        "idempotency_key": str(uuid4()),
        "fulfilment": "delivery",
        "payment_method": "cod",
        "customer_name": "Test Shopper",
        "email": "shopper@example.com",
        "phone": "+94771234567",
        "address": {
            "line1": "1 Test Street",
            "city": "Colombo",
            "postal_code": "00100",
            "country": "Sri Lanka",
        },
        "currency": "LKR",
        "expected_total_usd": 1240,
        "lines": [{"product_id": TRENCH, "size": "M", "quantity": 1}],
        **changes,
    }


def receive(
    client: TestClient, headers: dict[str, str], product: str, size: str, quantity: int, cost: float
) -> None:
    body = {"lines": [{"size": size, "quantity": quantity}], "unit_cost_usd": cost}
    response = client.post(f"/v1/admin/stock/{product}/receipts", json=body, headers=headers)
    assert response.status_code == 201


def reason(response: Any) -> str:
    assert response.status_code == 409, response.text
    found: str = response.json()["error"]["details"]["reason"]
    return found


def newest(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    listed = client.get("/v1/admin/orders", headers=headers).json()["items"][0]
    detail: dict[str, Any] = client.get(f"/v1/admin/orders/{listed['id']}", headers=headers).json()
    return detail


def test_an_order_is_priced_from_the_catalog(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    lines = [
        {"product_id": RUNNER, "size": "42", "quantity": 1},
    ]
    response = client.post("/v1/orders", json=order(lines=lines, expected_total_usd=315))
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["subtotal_usd"], body["delivery_usd"], body["total_usd"]) == (290, 25, 315)
    assert set(body) == {
        "number",
        "status",
        "created_at",
        "subtotal_usd",
        "delivery_usd",
        "total_usd",
    }
    saved = newest(client, admin_headers)
    assert saved["number"] == body["number"]
    assert saved["currency_code"] == "LKR"
    assert saved["items"][0]["title"] == "Track Runner"
    assert saved["items"][0]["cost_usd"] is None  # stock is not tracked


def test_pickup_has_no_delivery_fee(client: TestClient) -> None:
    body = order(
        fulfilment="pickup",
        payment_method="pickup",
        address=None,
        lines=[{"product_id": RUNNER, "size": "42", "quantity": 1}],
        expected_total_usd=290,
    )
    assert client.post("/v1/orders", json=body).json()["delivery_usd"] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"card_number": "4242424242424242"},
        {"address": None},
        {"payment_method": "pickup"},
        {"email": "not-an-email"},
        {"phone": "077 123 4567"},
        {"currency": "XYZ"},
        {"lines": []},
        {"lines": [{"product_id": TRENCH, "size": "M", "quantity": 11}]},
        {"lines": [{"product_id": TRENCH, "size": "M", "quantity": 1}] * 2},
        {"lines": [{"product_id": TRENCH, "size": "M", "quantity": 1, "price_usd": 1}]},
    ],
)
def test_invalid_orders_are_refused(client: TestClient, changes: dict[str, Any]) -> None:
    refused = client.post("/v1/orders", json=order(**changes))
    assert refused.status_code == 422


def test_a_total_the_shopper_did_not_see_is_refused(client: TestClient) -> None:
    response = client.post("/v1/orders", json=order(expected_total_usd=1000))
    assert reason(response) == "price_changed"
    assert response.json()["error"]["details"]["total_usd"] == 1240


def test_unpublished_products_and_unknown_sizes_are_unavailable(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    lines = [{"product_id": TRENCH, "size": "42", "quantity": 1}]
    assert reason(client.post("/v1/orders", json=order(lines=lines))) == "product_unavailable"
    client.patch(
        f"/v1/admin/products/{TRENCH}", json={"is_published": False}, headers=admin_headers
    )
    assert reason(client.post("/v1/orders", json=order())) == "product_unavailable"


def test_a_retry_returns_the_same_order_and_takes_stock_once(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    receive(client, admin_headers, TRENCH, "M", 1, 400)
    body = order()
    first = client.post("/v1/orders", json=body)
    # The unit is gone and the price differs now, but this order already went through.
    again = client.post("/v1/orders", json={**body, "expected_total_usd": 1})
    assert again.json() == first.json()
    assert client.get("/v1/admin/orders", headers=admin_headers).json()["total"] == 1
    assert reason(client.post("/v1/orders", json=order())) == "insufficient_stock"


def test_stock_is_consumed_first_in_first_out_and_returned_on_cancel(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    receive(client, admin_headers, TRENCH, "M", 1, 400)
    receive(client, admin_headers, TRENCH, "M", 5, 500)
    lines = [{"product_id": TRENCH, "size": "M", "quantity": 2}]
    client.post("/v1/orders", json=order(lines=lines, expected_total_usd=2480))
    saved = newest(client, admin_headers)
    assert saved["items"][0]["cost_usd"] == 900

    stock_url = f"/v1/admin/stock/{TRENCH}"
    lots = client.get(stock_url, headers=admin_headers).json()["lots"]
    assert [lot["quantity_remaining"] for lot in lots] == [4]

    change = {"from_status": "new", "to_status": "cancelled", "note": "Changed mind"}
    cancelled = client.post(
        f"/v1/admin/orders/{saved['id']}/status", json=change, headers=admin_headers
    ).json()
    assert cancelled["next_statuses"] == []
    assert [event["status"] for event in cancelled["events"]] == ["new", "cancelled"]
    assert cancelled["events"][1]["actor"] == "admin@example.com"
    lots = client.get(stock_url, headers=admin_headers).json()["lots"]
    assert [lot["quantity_remaining"] for lot in lots] == [1, 5]


def test_statuses_follow_the_fulfilment(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.post("/v1/orders", json=order())
    saved = newest(client, admin_headers)
    url = f"/v1/admin/orders/{saved['id']}/status"

    def move(start: str, end: str) -> Any:
        body = {"from_status": start, "to_status": end}
        return client.post(url, json=body, headers=admin_headers)

    assert move("new", "delivered").status_code == 422
    assert move("new", "packed").json()["next_statuses"] == ["shipped", "cancelled"]
    assert reason(move("new", "packed")) == "order_changed"
    assert move("packed", "shipped").status_code == 200
    assert move("shipped", "delivered").json()["next_statuses"] == []
    assert move("delivered", "cancelled").status_code == 422


def test_orders_can_be_filtered_and_searched(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    client.post("/v1/orders", json=order())
    client.post("/v1/orders", json=order(customer_name="Someone Else", email="else@example.com"))

    def total(**params: str) -> int:
        found: int = client.get("/v1/admin/orders", params=params, headers=admin_headers).json()[
            "total"
        ]
        return found

    assert total() == 2
    assert total(search="someone") == 1
    assert total(search='"*)') == 2  # only filter syntax: nothing left to search for
    assert total(status="packed") == 0
    page = client.get("/v1/admin/orders?limit=1&offset=1", headers=admin_headers).json()
    assert (len(page["items"]), page["total"]) == (1, 2)


def test_statistics_leave_out_cancelled_orders(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    receive(client, admin_headers, TRENCH, "M", 5, 400)
    boots = [{"product_id": BOOT, "size": "42", "quantity": 1}]
    client.post("/v1/orders", json=order())
    client.post("/v1/orders", json=order(lines=boots, expected_total_usd=560))
    client.post("/v1/orders", json=order())
    cancel = {"from_status": "new", "to_status": "cancelled"}
    client.post(
        f"/v1/admin/orders/{newest(client, admin_headers)['id']}/status",
        json=cancel,
        headers=admin_headers,
    )
    stats = client.get("/v1/admin/orders/stats?days=7", headers=admin_headers).json()
    assert len(stats["days"]) == 7
    assert stats["days"][-1] == {
        "date": dt.datetime.now(dt.UTC).date().isoformat(),
        "orders": 2,
        "units": 2,
        "revenue_usd": 1800,
    }
    assert (stats["orders"], stats["revenue_usd"], stats["average_order_usd"]) == (2, 1800, 900)
    # Only the coat's cost is known.
    assert (stats["costed_revenue_usd"], stats["gross_profit_usd"]) == (1240, 840)
    assert stats["status_counts"]["new"] == 2
    assert stats["status_counts"]["cancelled"] == 1
    assert [row["title"] for row in stats["top_products"]] == ["Tech Trench", "Strap Boot"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/admin/orders"),
        ("GET", "/v1/admin/orders/stats"),
        ("GET", f"/v1/admin/orders/{uuid4()}"),
        ("POST", f"/v1/admin/orders/{uuid4()}/status"),
        ("GET", "/v1/admin/stock"),
        ("GET", "/v1/admin/stock/activity"),
        ("POST", f"/v1/admin/stock/{TRENCH}/receipts"),
        ("POST", f"/v1/admin/stock/{TRENCH}/write-offs"),
        ("GET", "/v1/admin/drops"),
        ("POST", "/v1/admin/drops"),
        ("DELETE", f"/v1/admin/drops/{uuid4()}"),
    ],
)
def test_admin_routes_require_an_admin(
    client: TestClient, token: Any, method: str, path: str
) -> None:
    assert client.request(method, path).status_code == 401
    shopper = {"Authorization": f"Bearer {token(role=None)}"}
    assert client.request(method, path, headers=shopper).status_code == 403
