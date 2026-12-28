"""
Module: storefront_cache.py

Description:
    Tells the storefront to drop its cached catalog after an admin change, so
    the next visit shows the change instead of a stale page. The storefront
    exposes `POST /api/revalidate`, protected by a shared secret sent as a
    bearer token. A failed call never fails the admin change: the storefront's
    time-based refresh still applies, and the failure is logged without the
    secret.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import logging
from typing import Protocol

import httpx

logger = logging.getLogger("auren.storefront")


class StorefrontCache(Protocol):
    """Anything that can ask the storefront to refresh its catalog."""

    async def revalidate(self) -> bool:
        """Request a refresh; return whether the storefront accepted it."""
        ...

    async def aclose(self) -> None:
        """Release network resources."""
        ...


class StorefrontRevalidator:
    """Calls the storefront's revalidation endpoint.

    Args:
        url: The endpoint, for example `https://shop.example/api/revalidate`.
        secret: The shared secret the storefront checks.
        timeout_seconds: Upper bound for the call, so a slow storefront cannot hold
            up an admin save for long.
        transport: Optional httpx transport (tests).
    """

    def __init__(
        self,
        *,
        url: str,
        secret: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._headers = {"Authorization": f"Bearer {secret}"}
        self._client = httpx.AsyncClient(timeout=timeout_seconds, transport=transport)

    async def revalidate(self) -> bool:
        """Ask the storefront to refresh its catalog.

        Returns:
            True when the storefront answered with a 2xx status; False on any
            network error, timeout or error status (logged, never raised).
        """
        try:
            response = await self._client.post(self._url, headers=self._headers)
        except httpx.HTTPError as exc:
            logger.warning("storefront revalidation failed", extra={"error": type(exc).__name__})
            return False
        if not response.is_success:
            logger.warning(
                "storefront revalidation rejected", extra={"status": response.status_code}
            )
            return False
        return True

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
