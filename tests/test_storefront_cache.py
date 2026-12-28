"""
Module: test_storefront_cache.py

Description:
    On-demand storefront refresh: which admin requests trigger it, the request
    the storefront receives (bearer secret, POST), that a failing storefront
    never fails the admin change, and the settings that switch it on. Every
    storefront call goes to a mock transport; nothing reaches the network.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.container import build_container
from app.core.config import Settings
from app.main import changes_catalog, create_app

REVALIDATE_URL = "https://shop.example/api/revalidate"
SECRET = "s" * 40

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def calls() -> list[httpx.Request]:
    """Requests the fake storefront received."""
    return []


@pytest.fixture
def storefront_ok(calls: list[httpx.Request]) -> Handler:
    """A storefront that accepts every refresh."""

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"revalidated": True})

    return handle


def app_with(settings: Settings, handler: Handler) -> TestClient:
    """A test client whose storefront calls go to `handler`."""
    wired = settings.model_copy(
        update={
            "storefront_revalidate_url": REVALIDATE_URL,
            "storefront_revalidate_secret": SecretStr(SECRET),
        }
    )
    container = build_container(wired, storefront_transport=httpx.MockTransport(handler))
    return TestClient(create_app(wired, container=container))


@pytest.fixture
def wired_client(settings: Settings, storefront_ok: Handler) -> Iterator[TestClient]:
    """A client with storefront refresh switched on."""
    with app_with(settings, storefront_ok) as client:
        yield client


def first_look_id(client: TestClient, headers: dict[str, str]) -> str:
    looks = client.get("/v1/admin/looks", headers=headers).json()
    return str(looks[0]["id"])


def test_admin_change_refreshes_the_storefront(
    wired_client: TestClient, admin_headers: dict[str, str], calls: list[httpx.Request]
) -> None:
    look_id = first_look_id(wired_client, admin_headers)
    response = wired_client.patch(
        f"/v1/admin/looks/{look_id}", json={"is_published": False}, headers=admin_headers
    )
    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0].method == "POST"
    assert str(calls[0].url) == REVALIDATE_URL
    assert calls[0].headers["authorization"] == f"Bearer {SECRET}"


def test_reads_failures_and_uploads_do_not_refresh(
    wired_client: TestClient, admin_headers: dict[str, str], calls: list[httpx.Request]
) -> None:
    wired_client.get("/v1/admin/looks", headers=admin_headers)
    wired_client.get("/v1/catalog")
    invalid = wired_client.patch(
        f"/v1/admin/looks/{first_look_id(wired_client, admin_headers)}",
        json={"season": "nope"},
        headers=admin_headers,
    )
    unauthenticated = wired_client.patch("/v1/admin/settings", json={"store_name": "X"})
    upload = wired_client.post(
        "/v1/admin/uploads",
        files={"file": ("x.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
        headers=admin_headers,
    )
    assert invalid.status_code == 422
    assert unauthenticated.status_code == 401
    assert upload.status_code == 201
    assert calls == []


@pytest.mark.parametrize(
    "failure",
    [
        lambda request: httpx.Response(401),
        lambda request: (_ for _ in ()).throw(httpx.ConnectTimeout("slow", request=request)),
    ],
    ids=["rejected", "timeout"],
)
def test_storefront_failure_never_fails_the_change(
    settings: Settings,
    admin_headers: dict[str, str],
    failure: Handler,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with app_with(settings, failure) as client:
        response = client.patch(
            "/v1/admin/settings", json={"store_name": "AUREN Edit"}, headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json()["store_name"] == "AUREN Edit"
    # The `auren` loggers write key=value lines to stdout (app/core/logging.py).
    logs = capsys.readouterr().out
    assert "storefront revalidation" in logs
    assert SECRET not in logs


def test_refresh_is_off_without_settings(client: TestClient, admin_headers: dict[str, str]) -> None:
    assert client.app.state.container.storefront is None  # type: ignore[attr-defined]
    response = client.patch(
        "/v1/admin/settings", json={"store_name": "AUREN"}, headers=admin_headers
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "status", "expected"),
    [
        ("POST", "/v1/admin/looks", 201, True),
        ("POST", "/v1/admin/looks/reorder", 200, True),
        ("PUT", "/v1/admin/currencies/EUR", 200, True),
        ("DELETE", "/v1/admin/products/x", 204, True),
        ("PATCH", "/v1/admin/settings", 422, False),
        ("GET", "/v1/admin/looks", 200, False),
        ("POST", "/v1/admin/uploads", 201, False),
        ("POST", "/v1/catalog", 200, False),
    ],
)
def test_changes_catalog(method: str, path: str, status: int, expected: bool) -> None:
    assert changes_catalog(method, path, status) is expected


def settings_with(tmp_path: Path, **values: object) -> Settings:
    return Settings(
        app_env="test",
        data_backend="memory",
        local_upload_dir=tmp_path,
        _env_file=None,
        **values,  # type: ignore[arg-type]
    )


def test_blank_values_mean_off(tmp_path: Path) -> None:
    settings = settings_with(
        tmp_path, storefront_revalidate_url="  ", storefront_revalidate_secret=""
    )
    assert settings.storefront_revalidate_url is None
    assert settings.storefront_revalidate_secret is None


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"storefront_revalidate_url": REVALIDATE_URL}, "or neither"),
        ({"storefront_revalidate_secret": SECRET}, "or neither"),
        (
            {"storefront_revalidate_url": "ftp://x", "storefront_revalidate_secret": SECRET},
            "http(s) URL",
        ),
        (
            {"storefront_revalidate_url": REVALIDATE_URL, "storefront_revalidate_secret": "short"},
            "at least 32",
        ),
    ],
)
def test_invalid_settings_fail_fast(
    tmp_path: Path, values: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=re.escape(message)):
        settings_with(tmp_path, **values)


def test_production_requires_https(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="requires an https"):
        Settings(
            app_env="production",
            data_backend="supabase",
            supabase_url="https://project.supabase.co",
            supabase_service_role_key=SecretStr("service-role"),
            cors_origins="https://shop.example",
            storefront_revalidate_url="http://shop.example/api/revalidate",
            storefront_revalidate_secret=SecretStr(SECRET),
            _env_file=None,
        )
