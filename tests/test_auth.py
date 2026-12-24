"""
Module: test_auth.py

Description:
    Admin authentication and authorisation: missing/invalid/expired tokens,
    wrong audience, non-admin users, algorithm-confusion attempts and
    asymmetric (ES256) verification through a JWKS key source.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.container import build_container
from app.core.config import Settings
from app.core.errors import AuthenticationError, AuthorizationError, ServiceUnavailableError
from app.core.security import TokenVerifier, admin_from_claims
from app.main import create_app
from tests.conftest import TokenFactory


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_missing_token_is_401(client: TestClient) -> None:
    response = client.get("/v1/admin/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    assert response.headers["www-authenticate"] == "Bearer"


def test_malformed_token_is_401(client: TestClient) -> None:
    assert client.get("/v1/admin/me", headers=_auth("not-a-jwt")).status_code == 401


def test_expired_token_is_401(client: TestClient, token: TokenFactory) -> None:
    response = client.get("/v1/admin/me", headers=_auth(token(expires_in=-120)))
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Token has expired"


def test_wrong_secret_is_401(client: TestClient, token: TokenFactory) -> None:
    forged = token(secret="another-secret-that-is-also-long-enough!!")
    assert client.get("/v1/admin/me", headers=_auth(forged)).status_code == 401


def test_wrong_audience_is_401(client: TestClient, token: TokenFactory) -> None:
    assert client.get("/v1/admin/me", headers=_auth(token(audience="anon"))).status_code == 401


def test_unsigned_token_is_401(client: TestClient) -> None:
    unsigned = jwt.encode(
        {"sub": "x", "aud": "authenticated", "exp": int(time.time()) + 60}, "", algorithm="none"
    )
    assert client.get("/v1/admin/me", headers=_auth(unsigned)).status_code == 401


def test_non_admin_is_403(client: TestClient, token: TokenFactory) -> None:
    response = client.get("/v1/admin/looks", headers=_auth(token(role=None)))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_role_outside_app_metadata_is_not_trusted(client: TestClient, token: TokenFactory) -> None:
    # user_metadata is user-editable in Supabase, so a role there must not count.
    spoofed = token(role=None, extra={"user_metadata": {"role": "admin"}, "role": "admin"})
    assert client.get("/v1/admin/me", headers=_auth(spoofed)).status_code == 403


def test_admin_me(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.get("/v1/admin/me", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert response.json()["email"] == "admin@example.com"
    assert response.headers["cache-control"] == "no-store"


def test_unconfigured_auth_is_503(settings: Settings, token: TokenFactory) -> None:
    unconfigured = settings.model_copy(update={"supabase_jwt_secret": None, "supabase_url": None})
    with TestClient(create_app(unconfigured)) as test_client:
        response = test_client.get("/v1/admin/me", headers=_auth(token()))
    assert response.status_code == 503


class _StaticKeySource:
    def __init__(self, key: Any) -> None:
        self.key = key

    def get_signing_key_from_jwt(self, token: str) -> "_StaticKeySource":
        return self


def _es256_token(private_key: ec.EllipticCurvePrivateKey, role: str = "admin") -> str:
    now = int(time.time())
    claims = {
        "sub": "user-1",
        "aud": "authenticated",
        "exp": now + 300,
        "iat": now,
        "app_metadata": {"role": role},
    }
    return jwt.encode(claims, private_key, algorithm="ES256", headers={"kid": "k1"})


def test_es256_token_verified_through_jwks(settings: Settings) -> None:
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwks_settings = settings.model_copy(
        update={"supabase_jwt_secret": None, "supabase_url": "https://project.supabase.co"}
    )
    container = build_container(
        jwks_settings, key_source_factory=lambda _url: _StaticKeySource(private_key.public_key())
    )
    with TestClient(create_app(container=container)) as test_client:
        ok = test_client.get("/v1/admin/me", headers=_auth(_es256_token(private_key)))
        user = test_client.get("/v1/admin/me", headers=_auth(_es256_token(private_key, "user")))
    assert ok.status_code == 200
    assert user.status_code == 403


def test_hs256_rejected_when_only_jwks_configured(token: TokenFactory) -> None:
    verifier = TokenVerifier(
        audience="authenticated",
        jwks_url="https://project.supabase.co/auth/v1/.well-known/jwks.json",
        key_source_factory=lambda _url: _StaticKeySource("unused"),
    )
    with pytest.raises(AuthenticationError):
        verifier.verify(token())


def test_verifier_without_methods_is_unavailable(token: TokenFactory) -> None:
    with pytest.raises(ServiceUnavailableError):
        TokenVerifier(audience="authenticated").verify(token())


def test_admin_from_claims_requires_role() -> None:
    with pytest.raises(AuthorizationError):
        admin_from_claims({"sub": "x", "app_metadata": "admin"})
