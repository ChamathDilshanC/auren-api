"""
Module: images.py

Description:
    Storage for operator-uploaded look images, plus upload validation.
    The image type is detected from the file's magic bytes — the client-supplied
    content type and filename are never trusted. Objects get random names so
    uploads cannot overwrite each other or traverse paths.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import asyncio
from pathlib import Path
from typing import Protocol
from uuid import uuid4

import httpx
from fastapi import UploadFile

from app.core.errors import PayloadTooLargeError, UpstreamError
from app.repositories.postgrest import service_headers
from app.schemas.catalog import UploadResult

EXTENSIONS = {"image/png": "png", "image/webp": "webp", "image/jpeg": "jpg"}
READ_CHUNK_BYTES = 1024 * 1024
CACHE_CONTROL_SECONDS = 31_536_000  # one year; object names are unique and immutable


def sniff_image_type(data: bytes) -> str | None:
    """Detect PNG, WebP or JPEG from leading bytes.

    Args:
        data: File contents (at least the first 12 bytes).

    Returns:
        The MIME type, or None if the format is not accepted.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


async def read_limited(upload: UploadFile, limit: int) -> bytes:
    """Read an upload into memory, refusing anything larger than `limit`.

    Args:
        upload: The incoming multipart file.
        limit: Maximum accepted size in bytes.

    Returns:
        The file contents.

    Raises:
        PayloadTooLargeError: If the file exceeds the limit.
    """
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(READ_CHUNK_BYTES):
        total += len(chunk)
        if total > limit:
            raise PayloadTooLargeError(f"Image exceeds the {limit // (1024 * 1024)} MB limit")
        chunks.append(chunk)
    return b"".join(chunks)


class ImageStorage(Protocol):
    """Persist validated image bytes and return their public URL."""

    async def save(self, *, data: bytes, content_type: str) -> UploadResult:
        """Store the image under a new unique name."""

    async def aclose(self) -> None:
        """Release resources."""


def _object_name(content_type: str) -> str:
    return f"looks/{uuid4().hex}.{EXTENSIONS[content_type]}"


class LocalImageStorage:
    """Development storage writing files under a local directory served at `/uploads`.

    Args:
        directory: Target directory (created on demand).
        public_base_url: Base URL of this API, used to build file URLs.
    """

    def __init__(self, directory: Path, public_base_url: str) -> None:
        self.directory = directory
        self._public_base_url = public_base_url

    async def save(self, *, data: bytes, content_type: str) -> UploadResult:
        """Write the file and return its `/uploads/...` URL."""
        name = _object_name(content_type)
        target = self.directory / name
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)
        return UploadResult(
            url=f"{self._public_base_url}/uploads/{name}",
            path=name,
            content_type=content_type,
            size=len(data),
        )

    async def aclose(self) -> None:
        """Nothing to release."""


class SupabaseImageStorage:
    """Supabase Storage adapter writing to a public bucket with the service-role key.

    Args:
        base_url: Supabase project URL.
        service_key: Service-role key (server-side only).
        bucket: Public bucket name, e.g. `look-images`.
        timeout: Per-request timeout in seconds.
        transport: Optional httpx transport (tests inject a mock).
    """

    def __init__(
        self,
        *,
        base_url: str,
        service_key: str,
        bucket: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._bucket = bucket
        self._client = httpx.AsyncClient(
            base_url=f"{base_url}/storage/v1",
            headers=service_headers(service_key),
            timeout=timeout,
            transport=transport,
        )

    async def save(self, *, data: bytes, content_type: str) -> UploadResult:
        """Upload the object and return its public URL.

        Raises:
            UpstreamError: If Supabase Storage rejects the upload.
        """
        name = _object_name(content_type)
        try:
            response = await self._client.post(
                f"/object/{self._bucket}/{name}",
                content=data,
                headers={
                    "Content-Type": content_type,
                    "x-upsert": "false",
                    "cache-control": f"max-age={CACHE_CONTROL_SECONDS}",
                },
            )
        except httpx.HTTPError as exc:
            raise UpstreamError("Image storage request failed") from exc
        if response.status_code >= 400:
            raise UpstreamError("Image storage rejected the upload")
        return UploadResult(
            url=f"{self._base_url}/storage/v1/object/public/{self._bucket}/{name}",
            path=name,
            content_type=content_type,
            size=len(data),
        )

    async def aclose(self) -> None:
        """Close the HTTP connection pool."""
        await self._client.aclose()
