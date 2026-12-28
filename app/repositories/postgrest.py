"""
Module: postgrest.py

Description:
    Shared plumbing of the Supabase repositories: authenticated requests with a
    bounded timeout, paging past PostgREST's row limit, and the mapping from
    PostgREST and database errors to application errors.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import json
import logging
from typing import Any

import httpx

from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    UpstreamError,
    ValidationAppError,
)

logger = logging.getLogger("auren.supabase")

RETURN_ROWS = "return=representation"

# Postgres error codes that mean "your input is invalid" rather than "we broke".
_INVALID_INPUT_CODES = frozenset({"23502", "23503", "23514", "22P02", "22003", "22023"})

# Supabase returns at most this many rows per request unless configured otherwise.
PAGE_SIZE = 1000

# Messages raised by the SQL functions of 20261228133802_stock_orders_drops.sql.
_FUNCTION_ERRORS: dict[str, tuple[type[AppError], str]] = {
    "insufficient_stock": (ConflictError, "Not enough stock"),
    "product_unavailable": (ConflictError, "A product is no longer available"),
    "order_changed": (ConflictError, "This order has changed since you opened it"),
    "product_not_found": (NotFoundError, "Product not found"),
}


def _function_error(body: dict[str, Any]) -> AppError | None:
    """Translate an error raised on purpose by one of our SQL functions."""
    reason = body.get("message")
    if not isinstance(reason, str) or reason not in _FUNCTION_ERRORS:
        return None
    error, message = _FUNCTION_ERRORS[reason]
    details: dict[str, Any] = {"reason": reason}
    try:
        extra = json.loads(body.get("details") or "{}")
    except (TypeError, ValueError):
        extra = {}
    return error(message, details={**extra, **details} if isinstance(extra, dict) else details)


def service_headers(service_key: str) -> dict[str, str]:
    """Build the authentication headers for Supabase service calls.

    Supabase accepts the key in `apikey`. Legacy service-role keys are JWTs and are
    also sent as a bearer token; the newer opaque `sb_secret_…` keys must not be.

    Args:
        service_key: The service-role (secret) key.

    Returns:
        Headers to attach to every request.
    """
    headers = {"apikey": service_key}
    if service_key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {service_key}"
    return headers


class PostgrestRepository:
    """Base of the Supabase repositories.

    Args:
        base_url: Supabase project URL, e.g. `https://xyz.supabase.co`.
        service_key: Service-role key (server-side only).
        timeout: Per-request timeout in seconds.
        transport: Optional httpx transport (tests inject a mock).
    """

    def __init__(
        self,
        *,
        base_url: str,
        service_key: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=f"{base_url}/rest/v1",
            headers={**service_headers(service_key), "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: Any = None,
        prefer: str | None = None,
    ) -> Any:
        response = await self._send(method, path, params=params, body=body, prefer=prefer)
        return response.json() if response.content else None

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: Any = None,
        prefer: str | None = None,
    ) -> httpx.Response:
        headers = {"Prefer": prefer} if prefer else None
        try:
            response = await self._client.request(
                method, path, params=params, json=body, headers=headers
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "supabase_request_failed", extra={"path": path, "error_type": type(exc).__name__}
            )
            raise UpstreamError("Database request failed") from exc
        if response.status_code >= 400:
            raise self._map_error(response, path)
        return response

    @staticmethod
    def _map_error(response: httpx.Response, path: str) -> AppError:
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        raised = _function_error(body)
        if raised is not None:
            return raised
        pg_code = body.get("code") if isinstance(body.get("code"), str) else None
        if pg_code == "23505" or response.status_code == 409:
            return ConflictError("A record with the same unique value already exists")
        if pg_code in _INVALID_INPUT_CODES:
            return ValidationAppError("The database rejected the submitted values")
        # Body is deliberately not logged: it can echo submitted data.
        logger.warning(
            "supabase_error",
            extra={"path": path, "status": response.status_code, "pg_code": pg_code},
        )
        return UpstreamError("Database request failed")

    @staticmethod
    def _rows(payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, list):
            raise UpstreamError("Unexpected database response")
        return [row for row in payload if isinstance(row, dict)]

    async def _all_rows(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        """Read every row of a query, page by page. `params` must include a total order."""
        rows: list[dict[str, Any]] = []
        while True:
            page = self._rows(
                await self._request(
                    "GET",
                    path,
                    params={**params, "limit": str(PAGE_SIZE), "offset": str(len(rows))},
                )
            )
            rows.extend(page)
            if len(page) < PAGE_SIZE:
                return rows

    async def aclose(self) -> None:
        """Close the HTTP connection pool."""
        await self._client.aclose()
