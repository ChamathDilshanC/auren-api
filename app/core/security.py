"""
Module: security.py

Description:
    Verification of Supabase Auth access tokens and the admin role check.
    Supports both Supabase signing modes: the legacy shared HS256 secret and
    asymmetric signing keys published at the project's JWKS endpoint.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-24
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import jwt
from jwt import PyJWKClient

from app.core.errors import AuthenticationError, AuthorizationError, ServiceUnavailableError

ADMIN_ROLE = "admin"
ASYMMETRIC_ALGORITHMS = frozenset({"ES256", "RS256", "EdDSA"})
# Clock skew tolerated between Supabase Auth and this server.
LEEWAY_SECONDS = 30


class SigningKeySource(Protocol):
    """Anything that can resolve the public key for a JWT (PyJWKClient-compatible)."""

    def get_signing_key_from_jwt(self, token: str) -> Any:
        """Return an object exposing `.key` for the token's `kid`."""


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    """The verified identity behind an admin request."""

    user_id: str
    email: str | None
    role: str


class TokenVerifier:
    """Verify Supabase access tokens and extract their claims.

    The algorithm is read from the token header but the *key type* is chosen by
    this class: HS256 tokens are only ever checked against the shared secret and
    asymmetric tokens only against JWKS keys, which prevents algorithm-confusion
    attacks (for example an HS256 token signed with a public key).

    Args:
        audience: Expected `aud` claim (Supabase uses "authenticated").
        jwt_secret: Legacy HS256 secret, if the project still uses one.
        jwks_url: JWKS endpoint for asymmetric signing keys.
        key_source_factory: Builds the JWKS key source; injectable for tests.
    """

    def __init__(
        self,
        *,
        audience: str,
        jwt_secret: str | None = None,
        jwks_url: str | None = None,
        key_source_factory: Callable[[str], SigningKeySource] | None = None,
    ) -> None:
        self._audience = audience
        self._secret = jwt_secret
        self._key_source: SigningKeySource | None = None
        if jwks_url:
            factory = key_source_factory or (
                lambda url: PyJWKClient(url, cache_keys=True, lifespan=600, timeout=10)
            )
            self._key_source = factory(jwks_url)

    @property
    def is_configured(self) -> bool:
        """Whether at least one verification method is available."""
        return self._secret is not None or self._key_source is not None

    def verify(self, token: str) -> dict[str, Any]:
        """Validate a token's signature, expiry and audience.

        This call may perform blocking network I/O (JWKS fetch on a cache miss);
        call it from a worker thread inside async code.

        Args:
            token: The raw bearer token.

        Returns:
            The verified claims.

        Raises:
            ServiceUnavailableError: If no verification method is configured.
            AuthenticationError: If the token is malformed, unsigned, expired,
                for another audience, or signed with an unexpected algorithm.
        """
        if not self.is_configured:
            raise ServiceUnavailableError("Admin authentication is not configured")
        try:
            algorithm = jwt.get_unverified_header(token).get("alg")
            key: Any
            if algorithm == "HS256" and self._secret is not None:
                key = self._secret
            elif algorithm in ASYMMETRIC_ALGORITHMS and self._key_source is not None:
                key = self._key_source.get_signing_key_from_jwt(token).key
            else:
                raise AuthenticationError("Token signing algorithm is not accepted")
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=[str(algorithm)],
                audience=self._audience,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "sub", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("Token has expired") from exc
        except jwt.PyJWKClientError as exc:
            raise AuthenticationError("Token signing key could not be resolved") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthenticationError("Token is invalid") from exc
        return claims


def admin_from_claims(claims: dict[str, Any]) -> AdminPrincipal:
    """Build an admin principal from verified claims, enforcing the admin role.

    The role lives in `app_metadata`, which only the Supabase service role can
    write, so users cannot grant it to themselves.

    Args:
        claims: Claims returned by `TokenVerifier.verify`.

    Returns:
        The admin principal.

    Raises:
        AuthorizationError: If the user is not an admin.
    """
    app_metadata = claims.get("app_metadata")
    role = app_metadata.get("role") if isinstance(app_metadata, dict) else None
    if role != ADMIN_ROLE:
        raise AuthorizationError("Admin role required")
    email = claims.get("email")
    return AdminPrincipal(
        user_id=str(claims["sub"]),
        email=email if isinstance(email, str) else None,
        role=ADMIN_ROLE,
    )
