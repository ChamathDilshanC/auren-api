"""
Module: test_commerce_repository.py

Description:
    The Supabase commerce repository against a mock transport: function calls,
    search quoting, paging past the row limit, the exact order count, and the
    translation of errors raised by the SQL functions.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.core.errors import AppError, ConflictError, NotFoundError, UpstreamError
from app.repositories import postgrest
from app.repositories.commerce_supabase import SupabaseCommerceRepository
from app.schemas.commerce import NewOrder, OrderStatusChange, StockWriteOff

PRODUCT = UUID("211dc144-6cc7-47e0-b598-1481ba6473f3")
NOW = dt.datetime(2026, 12, 28, tzinfo=dt.UTC)


def _run(
    reply: Callable[[httpx.Request], httpx.Response],
    use: Callable[[SupabaseCommerceRepository], Any],
) -> tuple[Any, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return reply(request)

    repository = SupabaseCommerceRepository(
        base_url="https://project.supabase.co",
        service_key="sb_secret_test",
        timeout=5,
        transport=httpx.MockTransport(handler),
    )
    return asyncio.run(use(repository)), requests


def test_place_order_calls_the_function() -> None:
    order = NewOrder(
        number="AUR-AAAA-BBBB",
        idempotency_key=uuid4(),
        fulfilment="pickup",
        payment_method="pickup",
        customer_name="Test Shopper",
        email="shopper@example.com",
        phone="0771234567",
        currency_code="USD",
        currency_rate=1,
        units=1,
        subtotal_usd=10,
        delivery_usd=0,
        total_usd=10,
    )
    saved = uuid4()
    result, requests = _run(
        lambda _: httpx.Response(200, json=str(saved)), lambda r: r.place_order(order, [])
    )
    assert result == saved
    assert requests[0].url.path == "/rest/v1/rpc/place_order"
    body = json.loads(requests[0].content)
    assert body["p_order"]["number"] == "AUR-AAAA-BBBB"
    assert body["p_items"] == []


@pytest.mark.parametrize(
    ("message", "status", "expected"),
    [
        ("insufficient_stock", 409, ConflictError),
        ("order_changed", 409, ConflictError),
        ("product_not_found", 404, NotFoundError),
    ],
)
def test_function_errors_keep_their_reason(
    message: str, status: int, expected: type[AppError]
) -> None:
    details = json.dumps({"size": "M", "available": 1}) if status == 409 else None
    reply = httpx.Response(
        status, json={"code": f"PT{status}", "message": message, "details": details}
    )
    write_off = StockWriteOff(size="M", quantity=2, note="Damaged")
    with pytest.raises(expected) as caught:
        _run(lambda _: reply, lambda r: r.write_off_stock(PRODUCT, write_off))
    assert caught.value.details["reason"] == message
    if details:
        assert caught.value.details["available"] == 1


def test_orders_are_counted_and_searched_with_a_quoted_pattern() -> None:
    page, requests = _run(
        lambda _: httpx.Response(200, json=[], headers={"Content-Range": "*/41"}),
        lambda r: r.list_orders(status="new", search="a.b@example.com", limit=20, offset=40),
    )
    params = requests[0].url.params
    assert page.total == 41
    assert requests[0].headers["prefer"] == "count=exact"
    assert params["status"] == "eq.new"
    assert params["offset"] == "40"
    assert 'email.ilike."*a.b@example.com*"' in params["or"]


def test_a_missing_count_is_an_upstream_error() -> None:
    with pytest.raises(UpstreamError):
        _run(
            lambda _: httpx.Response(200, json=[]),
            lambda r: r.list_orders(status=None, search="", limit=20, offset=0),
        )


def test_long_results_are_read_page_by_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(postgrest, "PAGE_SIZE", 2)
    rows = [{"product_id": str(PRODUCT), "size": s, "on_hand": 1, "value_usd": 1} for s in "ABCDE"]

    def reply(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json=rows[offset : offset + 2])

    levels, requests = _run(reply, lambda r: r.stock_levels())
    assert [level.size for level in levels] == list("ABCDE")
    assert len(requests) == 3


def test_a_drop_gains_products_before_it_releases_others() -> None:
    drop_id = uuid4()
    _, requests = _run(lambda _: httpx.Response(204), lambda r: r.assign_drop(drop_id, [PRODUCT]))
    assert json.loads(requests[0].content) == {"drop_id": str(drop_id)}
    assert requests[0].url.params["id"] == f"in.({PRODUCT})"
    assert json.loads(requests[1].content) == {"drop_id": None}
    assert requests[1].url.params["id"] == f"not.in.({PRODUCT})"
    assert requests[1].url.params["drop_id"] == f"eq.{drop_id}"


def test_transition_sends_the_expected_status() -> None:
    change = OrderStatusChange(from_status="new", to_status="packed")
    _, requests = _run(
        lambda _: httpx.Response(204),
        lambda r: r.transition_order(PRODUCT, change, "admin@example.com"),
    )
    body = json.loads(requests[0].content)
    assert (body["p_from"], body["p_to"], body["p_actor"]) == ("new", "packed", "admin@example.com")


def test_sales_are_read_without_personal_data() -> None:
    _, requests = _run(lambda _: httpx.Response(200, json=[]), lambda r: r.sales_since(NOW))
    select = requests[0].url.params["select"]
    assert "email" not in select
    assert "*" not in select
