"""
Module: fx_rates.py

Description:
    Live USD-based exchange rates for the public catalog. Rates come from the
    free, keyless fawazahmed0 currency API (published daily, served from
    jsDelivr with a Cloudflare Pages mirror as fallback). Successful results are
    cached in process; when every source fails, the last good rates keep being
    served (or, with none, the catalog falls back to the stored rates) and the
    failure is cached briefly so a dead upstream never slows every request.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import asyncio
import logging
import math
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger("auren.fx")

# Fixed, trusted sources (not configurable, so a setting can never point the API at
# an arbitrary host). Order matters: the first healthy source wins.
FX_SOURCES: tuple[str, ...] = (
    "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.min.json",
    "https://latest.currency-api.pages.dev/v1/currencies/usd.min.json",
)
FX_PROVIDER = "fawazahmed0/exchange-api"

# A failed refresh is retried only after this many seconds.
FAILURE_RETRY_SECONDS = 300.0
# Mirrors the `Currency.rate` bounds and the numeric(14,6) column.
MAX_RATE = 1_000_000.0
RATE_DECIMALS = 6

_CODE = re.compile(r"^[a-z]{3}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True, slots=True)
class LiveRates:
    """One snapshot of live exchange rates.

    Attributes:
        as_of: The provider's publication date (YYYY-MM-DD).
        rates: Units of each currency per 1 USD, keyed by upper-case ISO code.
    """

    as_of: str
    rates: dict[str, float]


class ExchangeRateSource(Protocol):
    """Anything that can supply the latest live rates (or none)."""

    async def latest(self) -> LiveRates | None:
        """Return the latest rates, or None when no live rates are available."""
        ...

    async def aclose(self) -> None:
        """Release network resources."""
        ...


def parse_rates(payload: Any) -> LiveRates:
    """Validate a provider response and extract usable fiat-style rates.

    Only three-letter codes with finite rates in `(0, MAX_RATE]` are kept, so a
    malformed or hostile entry can never reach a shopper's price.

    Args:
        payload: The decoded JSON body, shaped `{"date": "...", "usd": {"lkr": 333.0}}`.

    Returns:
        The parsed snapshot.

    Raises:
        ValueError: If the body is not in the expected shape or holds no usable rate.
    """
    if not isinstance(payload, dict):
        raise ValueError("rates payload is not an object")
    as_of = payload.get("date")
    table = payload.get("usd")
    if not isinstance(as_of, str) or not _DATE.match(as_of):
        raise ValueError("rates payload has no valid date")
    if not isinstance(table, dict):
        raise ValueError("rates payload has no usd table")
    rates: dict[str, float] = {}
    for code, value in table.items():
        if not isinstance(code, str) or not _CODE.match(code):
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        rate = round(float(value), RATE_DECIMALS)
        if math.isfinite(rate) and 0 < rate <= MAX_RATE:
            rates[code.upper()] = rate
    if not rates:
        raise ValueError("rates payload holds no usable rate")
    return LiveRates(as_of=as_of, rates=rates)


class LiveExchangeRates:
    """Cached client for the live rate sources.

    Args:
        ttl_seconds: How long a successful snapshot is reused before refreshing.
        timeout_seconds: Timeout for each source request.
        sources: Source URLs tried in order (defaults to `FX_SOURCES`).
        transport: Optional httpx transport (tests).
        clock: Monotonic clock in seconds (tests).
    """

    def __init__(
        self,
        *,
        ttl_seconds: float,
        timeout_seconds: float,
        sources: Sequence[str] = FX_SOURCES,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._sources = tuple(sources)
        self._clock = clock
        self._lock = asyncio.Lock()
        self._snapshot: LiveRates | None = None
        self._next_refresh = -math.inf
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds,
            transport=transport,
            headers={"Accept": "application/json", "User-Agent": "auren-api"},
        )

    async def latest(self) -> LiveRates | None:
        """Return the cached snapshot, refreshing it when it is due.

        Returns:
            The newest snapshot obtained so far, or None if no source has ever
            answered successfully.
        """
        if self._clock() < self._next_refresh:
            return self._snapshot
        async with self._lock:
            # Another request may have refreshed while this one waited for the lock.
            if self._clock() < self._next_refresh:
                return self._snapshot
            fetched = await self._fetch()
            if fetched is None:
                self._next_refresh = self._clock() + FAILURE_RETRY_SECONDS
            else:
                self._snapshot = fetched
                self._next_refresh = self._clock() + self._ttl
            return self._snapshot

    async def _fetch(self) -> LiveRates | None:
        for url in self._sources:
            try:
                response = await self._client.get(url)
                response.raise_for_status()
                return parse_rates(response.json())
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning(
                    "fx source failed",
                    extra={"source": urlsplit(url).hostname, "error": type(exc).__name__},
                )
        return None

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
