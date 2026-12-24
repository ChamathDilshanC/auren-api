"""
Module: supabase.py

Description:
    Catalog repository backed by Supabase Postgres through PostgREST, using the
    service-role key. Queries are expressed as PostgREST filters (no SQL strings),
    so values are always sent as parameters. Reordering uses the
    `reorder_looks` RPC so it runs in one database transaction.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import logging
from typing import Any
from uuid import UUID

import httpx

from app.core.errors import AppError, ConflictError, UpstreamError, ValidationAppError
from app.schemas.catalog import (
    Currency,
    Look,
    LookCreate,
    Product,
    ProductCreate,
    StoreSettings,
)

logger = logging.getLogger("auren.supabase")

LOOK_SELECT = "*,products(*)"
ORDER_PARAMS = {"order": "sort_order.asc,id.asc", "products.order": "sort_order.asc,id.asc"}
RETURN_ROWS = "return=representation"

# Postgres error codes that mean "your input is invalid" rather than "we broke".
_INVALID_INPUT_CODES = frozenset({"23502", "23503", "23514", "22P02", "22003", "22023"})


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


class SupabaseCatalogRepository:
    """`CatalogRepository` implementation over PostgREST.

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
        json: Any = None,
        prefer: str | None = None,
    ) -> Any:
        headers = {"Prefer": prefer} if prefer else None
        try:
            response = await self._client.request(
                method, path, params=params, json=json, headers=headers
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "supabase_request_failed", extra={"path": path, "error_type": type(exc).__name__}
            )
            raise UpstreamError("Database request failed") from exc
        if response.status_code >= 400:
            raise self._map_error(response, path)
        return response.json() if response.content else None

    @staticmethod
    def _map_error(response: httpx.Response, path: str) -> AppError:
        pg_code: str | None = None
        try:
            body = response.json()
            if isinstance(body, dict) and isinstance(body.get("code"), str):
                pg_code = body["code"]
        except ValueError:
            pg_code = None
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

    async def list_looks(self) -> list[Look]:
        """Return all looks with products, ordered."""
        payload = await self._request(
            "GET", "/looks", params={"select": LOOK_SELECT, **ORDER_PARAMS}
        )
        return [Look.model_validate(row) for row in self._rows(payload)]

    async def get_look(self, look_id: UUID) -> Look | None:
        """Return one look with products."""
        payload = await self._request(
            "GET",
            "/looks",
            params={"select": LOOK_SELECT, "id": f"eq.{look_id}", **ORDER_PARAMS},
        )
        rows = self._rows(payload)
        return Look.model_validate(rows[0]) if rows else None

    async def create_look(self, data: LookCreate, sort_order: int) -> Look:
        """Insert a look."""
        body = {**data.model_dump(mode="json"), "sort_order": sort_order}
        rows = self._rows(await self._request("POST", "/looks", json=body, prefer=RETURN_ROWS))
        return Look.model_validate({**rows[0], "products": []})

    async def update_look(self, look_id: UUID, changes: dict[str, Any]) -> Look | None:
        """Patch a look, then re-read it with products."""
        rows = self._rows(
            await self._request(
                "PATCH", "/looks", params={"id": f"eq.{look_id}"}, json=changes, prefer=RETURN_ROWS
            )
        )
        return await self.get_look(look_id) if rows else None

    async def delete_look(self, look_id: UUID) -> bool:
        """Delete a look; products cascade in the database."""
        rows = self._rows(
            await self._request(
                "DELETE", "/looks", params={"id": f"eq.{look_id}"}, prefer=RETURN_ROWS
            )
        )
        return bool(rows)

    async def reorder_looks(self, ordered_ids: list[UUID]) -> None:
        """Reorder looks atomically through the `reorder_looks` RPC."""
        await self._request(
            "POST", "/rpc/reorder_looks", json={"look_ids": [str(i) for i in ordered_ids]}
        )

    async def get_product(self, product_id: UUID) -> Product | None:
        """Return one product."""
        rows = self._rows(
            await self._request(
                "GET", "/products", params={"id": f"eq.{product_id}", "select": "*"}
            )
        )
        return Product.model_validate(rows[0]) if rows else None

    async def create_product(self, look_id: UUID, data: ProductCreate, sort_order: int) -> Product:
        """Insert a product."""
        body = {**data.model_dump(mode="json"), "look_id": str(look_id), "sort_order": sort_order}
        rows = self._rows(await self._request("POST", "/products", json=body, prefer=RETURN_ROWS))
        return Product.model_validate(rows[0])

    async def update_product(self, product_id: UUID, changes: dict[str, Any]) -> Product | None:
        """Patch a product."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/products",
                params={"id": f"eq.{product_id}"},
                json=changes,
                prefer=RETURN_ROWS,
            )
        )
        return Product.model_validate(rows[0]) if rows else None

    async def delete_product(self, product_id: UUID) -> bool:
        """Delete a product."""
        rows = self._rows(
            await self._request(
                "DELETE", "/products", params={"id": f"eq.{product_id}"}, prefer=RETURN_ROWS
            )
        )
        return bool(rows)

    async def list_currencies(self) -> list[Currency]:
        """Return all currencies."""
        payload = await self._request(
            "GET", "/currencies", params={"select": "*", "order": "sort_order.asc,code.asc"}
        )
        return [Currency.model_validate(row) for row in self._rows(payload)]

    async def update_currency(self, code: str, changes: dict[str, Any]) -> Currency | None:
        """Patch a currency."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/currencies",
                params={"code": f"eq.{code}"},
                json=changes,
                prefer=RETURN_ROWS,
            )
        )
        return Currency.model_validate(rows[0]) if rows else None

    async def get_settings(self) -> StoreSettings:
        """Return the singleton settings row."""
        rows = self._rows(
            await self._request("GET", "/store_settings", params={"id": "eq.true", "select": "*"})
        )
        if not rows:
            raise UpstreamError("Store settings row is missing; run the seed")
        return StoreSettings.model_validate(rows[0])

    async def update_settings(self, changes: dict[str, Any]) -> StoreSettings:
        """Patch the singleton settings row."""
        rows = self._rows(
            await self._request(
                "PATCH",
                "/store_settings",
                params={"id": "eq.true"},
                json=changes,
                prefer=RETURN_ROWS,
            )
        )
        if not rows:
            raise UpstreamError("Store settings row is missing; run the seed")
        return StoreSettings.model_validate(rows[0])

    async def aclose(self) -> None:
        """Close the HTTP connection pool."""
        await self._client.aclose()
