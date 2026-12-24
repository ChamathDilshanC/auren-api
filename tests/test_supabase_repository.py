"""
Module: test_supabase_repository.py

Description:
    The PostgREST repository against a mock transport: request shapes
    (filters, embedding, Prefer headers, auth headers), RPC reordering and the
    mapping of Postgres error codes to application errors.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import ConflictError, UpstreamError, ValidationAppError
from app.repositories.memory import load_seed
from app.repositories.supabase import SupabaseCatalogRepository

Handler = Callable[[httpx.Request], httpx.Response]
SEED = load_seed()
LOOK_ROW: dict[str, Any] = {**SEED["looks"][0]}
LOOK_ID = UUID(LOOK_ROW["id"])


def _repo(handler: Handler, key: str = "eyJlegacy.service.role") -> SupabaseCatalogRepository:
    return SupabaseCatalogRepository(
        base_url="https://project.supabase.co",
        service_key=key,
        timeout=5,
        transport=httpx.MockTransport(handler),
    )


def _product_rows() -> list[dict[str, Any]]:
    return [{**p, "look_id": LOOK_ROW["id"]} for p in LOOK_ROW["products"]]


def test_list_looks_embeds_and_orders_products() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{**LOOK_ROW, "products": _product_rows()}])

    looks = asyncio.run(_repo(handler).list_looks())
    params = requests[0].url.params
    assert requests[0].url.path == "/rest/v1/looks"
    assert params["select"] == "*,products(*)"
    assert params["products.order"] == "sort_order.asc,id.asc"
    assert requests[0].headers["apikey"] == "eyJlegacy.service.role"
    assert requests[0].headers["authorization"] == "Bearer eyJlegacy.service.role"
    assert looks[0].slug == "asker-koda"
    assert len(looks[0].products) == 2


def test_update_look_uses_filter_and_representation() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PATCH":
            return httpx.Response(200, json=[LOOK_ROW])
        return httpx.Response(200, json=[{**LOOK_ROW, "products": _product_rows()}])

    look = asyncio.run(_repo(handler).update_look(LOOK_ID, {"season": "SS28"}))
    patch = requests[0]
    assert patch.method == "PATCH"
    assert patch.url.params["id"] == f"eq.{LOOK_ID}"
    assert patch.headers["prefer"] == "return=representation"
    assert json.loads(patch.content) == {"season": "SS28"}
    assert look is not None


def test_update_missing_look_returns_none() -> None:
    assert (
        asyncio.run(_repo(lambda _r: httpx.Response(200, json=[])).update_look(LOOK_ID, {})) is None
    )


def test_reorder_calls_rpc() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    asyncio.run(_repo(handler).reorder_looks([LOOK_ID]))
    assert requests[0].url.path == "/rest/v1/rpc/reorder_looks"
    assert json.loads(requests[0].content) == {"look_ids": [str(LOOK_ID)]}


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (409, {"code": "23505", "message": "duplicate key"}, ConflictError),
        (400, {"code": "23514", "message": "check violation"}, ValidationAppError),
        (500, {"code": "XX000", "message": "boom"}, UpstreamError),
        (503, "not json", UpstreamError),
    ],
)
def test_error_mapping(status: int, body: Any, error: type[Exception]) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    with pytest.raises(error):
        asyncio.run(_repo(handler).list_currencies())


def test_network_failure_is_upstream_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(UpstreamError):
        asyncio.run(_repo(handler).get_settings())


def test_missing_settings_row_is_upstream_error() -> None:
    with pytest.raises(UpstreamError):
        asyncio.run(_repo(lambda _r: httpx.Response(200, json=[])).get_settings())


def test_opaque_secret_key_is_not_sent_as_bearer() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    asyncio.run(_repo(handler, key="sb_secret_abc").list_currencies())
    assert "authorization" not in requests[0].headers


def test_settings_validation_for_supabase_backend() -> None:
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        Settings(data_backend="supabase", _env_file=None)
    with pytest.raises(ValueError, match="production"):
        Settings(app_env="production", data_backend="memory", _env_file=None)
