"""
Module: test_fx_rates.py

Description:
    Live exchange rates: payload validation, caching, source fallback, failure
    back-off, and how the public catalog uses (or falls back from) them.
    Every upstream call goes to a mock transport; nothing reaches the network.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.container import build_container
from app.core.config import Settings
from app.main import create_app
from app.services.fx_rates import (
    FAILURE_RETRY_SECONDS,
    FX_SOURCES,
    LiveExchangeRates,
    LiveRates,
    parse_rates,
)

PAYLOAD: dict[str, Any] = {
    "date": "2026-12-27",
    "usd": {
        "lkr": 332.95395632,
        "eur": 0.93236428,
        "gbp": 0.78137763,
        "jpy": 161.91669312,
        "usd": 1,
        "1inch": 3.2,
    },
}
TTL = 3600.0
PRIMARY_HOST = httpx.URL(FX_SOURCES[0]).host
FALLBACK_HOST = httpx.URL(FX_SOURCES[1]).host


class FakeClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class Upstream:
    """Mock rate sources: records requests; each host can be made to fail."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.payload = payload or PAYLOAD
        self.failing: set[str] = set()
        self.hosts: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.hosts.append(request.url.host)
        if request.url.host in self.failing:
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, json=self.payload)


def _latest(rates: LiveExchangeRates, calls: int = 1) -> list[LiveRates | None]:
    async def run() -> list[LiveRates | None]:
        return [await rates.latest() for _ in range(calls)]

    return asyncio.run(run())


def _provider(upstream: Upstream, clock: FakeClock) -> LiveExchangeRates:
    return LiveExchangeRates(
        ttl_seconds=TTL,
        timeout_seconds=1,
        transport=httpx.MockTransport(upstream),
        clock=clock,
    )


def test_parse_rates_keeps_valid_three_letter_codes() -> None:
    parsed = parse_rates(PAYLOAD)
    assert parsed.as_of == "2026-12-27"
    assert parsed.rates["LKR"] == 332.953956  # rounded to the column's 6 decimals
    assert parsed.rates["USD"] == 1
    assert "1INCH" not in parsed.rates


def test_parse_rates_drops_unusable_values() -> None:
    parsed = parse_rates(
        {
            "date": "2026-12-27",
            "usd": {
                "lkr": 333.0,
                "bad": -1,
                "inf": float("inf"),
                "nan": float("nan"),
                "big": 2_000_000,
                "yes": True,
                "str": "12",
            },
        }
    )
    assert parsed.rates == {"LKR": 333.0}


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"usd": {"lkr": 333}},
        {"date": "yesterday", "usd": {"lkr": 333}},
        {"date": "2026-12-27", "usd": []},
        {"date": "2026-12-27", "usd": {"lkr": 0}},
    ],
)
def test_parse_rates_rejects_malformed_payloads(payload: Any) -> None:
    with pytest.raises(ValueError):
        parse_rates(payload)


def test_snapshot_is_cached_until_the_ttl_expires() -> None:
    upstream, clock = Upstream(), FakeClock()
    rates = _provider(upstream, clock)
    first, second = _latest(rates, calls=2)
    assert first is not None and first == second
    assert upstream.hosts == [PRIMARY_HOST]

    clock.now += TTL + 1
    _latest(rates)
    assert upstream.hosts == [PRIMARY_HOST, PRIMARY_HOST]


def test_fallback_source_is_used_when_the_primary_fails() -> None:
    upstream, clock = Upstream(), FakeClock()
    upstream.failing.add(PRIMARY_HOST)
    (snapshot,) = _latest(_provider(upstream, clock))
    assert snapshot is not None and snapshot.rates["LKR"] == 332.953956
    assert upstream.hosts == [PRIMARY_HOST, FALLBACK_HOST]


def test_failure_backs_off_and_keeps_the_last_good_snapshot() -> None:
    upstream, clock = Upstream(), FakeClock()
    rates = _provider(upstream, clock)
    (good,) = _latest(rates)

    clock.now += TTL + 1
    upstream.failing.update({PRIMARY_HOST, FALLBACK_HOST})
    (stale,) = _latest(rates)
    assert stale == good  # the last good rates beat the stored ones
    attempts = len(upstream.hosts)

    clock.now += FAILURE_RETRY_SECONDS - 1
    _latest(rates)
    assert len(upstream.hosts) == attempts  # no retry inside the back-off window

    clock.now += 2
    _latest(rates)
    assert len(upstream.hosts) == attempts + 2


def test_no_snapshot_when_no_source_ever_answers() -> None:
    upstream, clock = Upstream(), FakeClock()
    upstream.failing.update({PRIMARY_HOST, FALLBACK_HOST})
    assert _latest(_provider(upstream, clock)) == [None]


def test_invalid_json_counts_as_a_failure() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance</html>")

    rates = LiveExchangeRates(
        ttl_seconds=TTL, timeout_seconds=1, transport=httpx.MockTransport(handler)
    )
    assert _latest(rates) == [None]


@pytest.fixture
def upstream() -> Upstream:
    """Mock rate sources shared by the live-rate app and the test."""
    return Upstream()


@pytest.fixture
def live_client(settings: Settings, upstream: Upstream) -> Iterator[TestClient]:
    """A test client whose catalog uses live rates from the mock sources."""
    live_settings = settings.model_copy(update={"fx_rates_enabled": True})
    container = build_container(live_settings, fx_transport=httpx.MockTransport(upstream))
    with TestClient(create_app(live_settings, container=container)) as test_client:
        yield test_client


def _rates(body: dict[str, Any]) -> dict[str, float]:
    return {currency["code"]: currency["rate"] for currency in body["currencies"]}


def test_catalog_uses_live_rates(live_client: TestClient) -> None:
    body = live_client.get("/v1/catalog").json()
    assert body["exchange_rates"] == {"source": "live", "as_of": "2026-12-27"}
    assert _rates(body) == {
        "LKR": 332.953956,
        "USD": 1,
        "EUR": 0.932364,
        "GBP": 0.781378,
        "JPY": 161.916693,
    }
    assert body["settings"]["default_currency"] == "LKR"


def test_currency_missing_from_the_feed_keeps_its_stored_rate(
    live_client: TestClient, upstream: Upstream
) -> None:
    upstream.payload = {"date": "2026-12-27", "usd": {"lkr": 330}}
    body = live_client.get("/v1/catalog").json()
    assert _rates(body)["LKR"] == 330
    assert _rates(body)["JPY"] == 151


def test_catalog_falls_back_to_stored_rates_when_sources_fail(
    live_client: TestClient, upstream: Upstream
) -> None:
    upstream.failing.update({PRIMARY_HOST, FALLBACK_HOST})
    body = live_client.get("/v1/catalog").json()
    assert body["exchange_rates"] == {"source": "stored", "as_of": None}
    assert _rates(body)["LKR"] == 333


def test_admin_can_turn_live_rates_off(
    live_client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = live_client.patch(
        "/v1/admin/settings", json={"live_exchange_rates": False}, headers=admin_headers
    )
    assert response.status_code == 200
    body = live_client.get("/v1/catalog").json()
    assert body["exchange_rates"]["source"] == "stored"
    assert _rates(body)["LKR"] == 333


def test_admin_currency_list_shows_stored_rates(
    live_client: TestClient, admin_headers: dict[str, str]
) -> None:
    currencies = live_client.get("/v1/admin/currencies", headers=admin_headers).json()
    assert {c["code"]: c["rate"] for c in currencies}["LKR"] == 333


def test_disabled_live_rates_make_no_upstream_calls(client: TestClient, settings: Settings) -> None:
    body = client.get("/v1/catalog").json()
    assert body["exchange_rates"] == {"source": "stored", "as_of": None}
    assert build_container(settings).rates is None
