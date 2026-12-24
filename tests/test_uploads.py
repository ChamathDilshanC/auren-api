"""
Module: test_uploads.py

Description:
    Image upload validation (magic-byte sniffing, size limit) and both storage
    adapters (local directory and Supabase Storage via a mock transport).

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import UpstreamError
from app.storage.images import SupabaseImageStorage, sniff_image_type

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def test_sniff_detects_supported_types() -> None:
    assert sniff_image_type(PNG) == "image/png"
    assert sniff_image_type(WEBP) == "image/webp"
    assert sniff_image_type(JPEG) == "image/jpeg"
    assert sniff_image_type(b"GIF89a....") is None
    assert sniff_image_type(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None


def test_upload_png_to_local_storage(
    client: TestClient, admin_headers: dict[str, str], settings: Settings
) -> None:
    response = client.post(
        "/v1/admin/uploads",
        files={"file": ("../../evil.png", PNG, "text/plain")},
        headers=admin_headers,
    )
    assert response.status_code == 201
    body = response.json()
    assert body["content_type"] == "image/png"
    assert body["url"].startswith("http://testserver/uploads/looks/")
    # The client filename is ignored, so path traversal is impossible.
    stored = settings.local_upload_dir / body["path"]
    assert stored.read_bytes() == PNG
    assert Path(body["path"]).parent == Path("looks")
    served = client.get(f"/uploads/{body['path']}")
    assert served.status_code == 200


def test_upload_rejects_non_images(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.post(
        "/v1/admin/uploads",
        files={"file": ("look.png", b"<html>not an image</html>", "image/png")},
        headers=admin_headers,
    )
    assert response.status_code == 415


def test_upload_rejects_large_files(client: TestClient, admin_headers: dict[str, str]) -> None:
    too_big = PNG + b"\x00" * (65 * 1024)
    response = client.post(
        "/v1/admin/uploads",
        files={"file": ("big.png", too_big, "image/png")},
        headers=admin_headers,
    )
    assert response.status_code == 413


def test_upload_requires_admin(client: TestClient) -> None:
    response = client.post("/v1/admin/uploads", files={"file": ("a.png", PNG, "image/png")})
    assert response.status_code == 401


def test_supabase_storage_uploads_to_public_bucket() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Key": "look-images/x"})

    storage = SupabaseImageStorage(
        base_url="https://project.supabase.co",
        service_key="sb_secret_test",
        bucket="look-images",
        timeout=5,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(storage.save(data=WEBP, content_type="image/webp"))
    request = seen[0]
    assert request.url.path.startswith("/storage/v1/object/look-images/looks/")
    assert request.headers["apikey"] == "sb_secret_test"
    assert "authorization" not in request.headers  # opaque secret keys are not bearer JWTs
    assert request.headers["content-type"] == "image/webp"
    assert result.url.startswith(
        "https://project.supabase.co/storage/v1/object/public/look-images/looks/"
    )
    assert result.url.endswith(".webp")


def test_supabase_storage_maps_failures() -> None:
    storage = SupabaseImageStorage(
        base_url="https://project.supabase.co",
        service_key="eyJ.legacy.jwt",
        bucket="look-images",
        timeout=5,
        transport=httpx.MockTransport(lambda _request: httpx.Response(400, json={"error": "x"})),
    )
    with pytest.raises(UpstreamError):
        asyncio.run(storage.save(data=PNG, content_type="image/png"))
