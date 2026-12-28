"""
Module: conftest.py

Description:
    Shared fixtures: an in-memory app per test, HS256 token factories for admin
    and non-admin users, and a temporary upload directory.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app

JWT_SECRET = "test-secret-with-at-least-thirty-two-characters!"
TokenFactory = Callable[..., str]


def make_token(
    *,
    role: str | None = "admin",
    secret: str = JWT_SECRET,
    audience: str = "authenticated",
    expires_in: int = 3600,
    extra: dict[str, Any] | None = None,
) -> str:
    """Sign an HS256 token shaped like a Supabase access token."""
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": "8b2f5a2e-0000-4000-8000-000000000001",
        "email": "admin@example.com",
        "aud": audience,
        "iat": now,
        "exp": now + expires_in,
        "app_metadata": {"role": role} if role else {},
        **(extra or {}),
    }
    return jwt.encode(claims, secret, algorithm="HS256")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings for an isolated in-memory app with HS256 verification."""
    return Settings(
        app_env="test",
        data_backend="memory",
        supabase_jwt_secret=SecretStr(JWT_SECRET),
        local_upload_dir=tmp_path / "uploads",
        public_base_url="http://testserver",
        max_upload_bytes=64 * 1024,
        fx_rates_enabled=False,  # tests never call the live-rate sources
        _env_file=None,  # ignore any local .env
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """A test client over a fresh in-memory app."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def token() -> TokenFactory:
    """Factory for signed tokens (admin by default)."""
    return make_token


@pytest.fixture
def admin_headers() -> dict[str, str]:
    """Authorization headers for an admin user."""
    return {"Authorization": f"Bearer {make_token()}"}
