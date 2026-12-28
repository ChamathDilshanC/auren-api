"""
Module: config.py

Description:
    Typed application settings loaded from environment variables (and an optional
    `.env` file). Invalid combinations fail fast at startup so a misconfigured
    deployment never serves traffic.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "test", "production"]
DataBackend = Literal["memory", "supabase"]

DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# A guessable secret would let anyone flush the storefront cache on demand.
MIN_REVALIDATE_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """Runtime configuration for the AUREN API.

    Every field maps to an upper-case environment variable of the same name
    (for example `data_backend` ← `DATA_BACKEND`). See `.env.example`.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: AppEnv = "development"
    data_backend: DataBackend = "memory"

    supabase_url: str | None = None
    supabase_service_role_key: SecretStr | None = None
    # Optional: only projects still on the legacy shared HS256 secret need this.
    # Projects using asymmetric signing keys are verified through JWKS instead.
    supabase_jwt_secret: SecretStr | None = None
    jwt_audience: str = "authenticated"

    storage_bucket: str = "look-images"
    local_upload_dir: Path = Path("var/uploads")
    public_base_url: str = "http://localhost:8000"
    max_upload_bytes: int = Field(default=DEFAULT_MAX_UPLOAD_BYTES, gt=0)

    cors_origins: str = "http://localhost:3000,http://localhost:3001"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # Live exchange rates for the public catalog (app/services/fx_rates.py). The
    # stored rates are the fallback whenever this is off or the source is down.
    fx_rates_enabled: bool = True
    fx_rates_ttl_seconds: int = Field(default=3600, ge=60, le=86_400)
    fx_rates_timeout_seconds: float = Field(default=2.5, gt=0, le=10)

    # On-demand storefront refresh (app/services/storefront_cache.py): after each
    # successful admin change the API asks the storefront to drop its cached catalog.
    # Set both or neither; the secret must match the storefront's REVALIDATE_SECRET.
    storefront_revalidate_url: str | None = None
    storefront_revalidate_secret: SecretStr | None = None
    storefront_revalidate_timeout_seconds: float = Field(default=3.0, gt=0, le=10)

    @field_validator("storefront_revalidate_url", "storefront_revalidate_secret", mode="before")
    @classmethod
    def _blank_as_unset(cls, value: object) -> object:
        # An empty variable (as in .env.example) means "off", not an invalid value.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("supabase_url", "public_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @model_validator(mode="after")
    def _check_consistency(self) -> "Settings":
        if self.data_backend == "supabase" and (
            not self.supabase_url or self.supabase_service_role_key is None
        ):
            raise ValueError(
                "DATA_BACKEND=supabase requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY"
            )
        if self.app_env == "production" and self.data_backend == "memory":
            raise ValueError("APP_ENV=production must not use the in-memory data backend")
        if self.app_env == "production" and any(
            origin == "*" or not origin.startswith("https://") for origin in self.cors_origin_list
        ):
            # Browsers may call the API only from the store's own HTTPS sites.
            raise ValueError("APP_ENV=production allows only explicit https:// CORS_ORIGINS")
        self._check_storefront_revalidation()
        return self

    def _check_storefront_revalidation(self) -> None:
        url = self.storefront_revalidate_url
        secret = self.storefront_revalidate_secret
        if (url is None) != (secret is None):
            raise ValueError(
                "Set both STOREFRONT_REVALIDATE_URL and STOREFRONT_REVALIDATE_SECRET, or neither"
            )
        if url is None or secret is None:
            return
        if not url.startswith(("https://", "http://")):
            raise ValueError("STOREFRONT_REVALIDATE_URL must be an http(s) URL")
        if self.app_env == "production" and not url.startswith("https://"):
            # The secret travels in a header, so production sends it over TLS only.
            raise ValueError("APP_ENV=production requires an https:// STOREFRONT_REVALIDATE_URL")
        if len(secret.get_secret_value()) < MIN_REVALIDATE_SECRET_LENGTH:
            raise ValueError(
                "STOREFRONT_REVALIDATE_SECRET must be at least "
                f"{MIN_REVALIDATE_SECRET_LENGTH} characters"
            )

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS allowlist parsed from the comma-separated `CORS_ORIGINS` value.

        A trailing slash is dropped because a browser's `Origin` header never has one.
        """
        return [
            origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def jwks_url(self) -> str | None:
        """Supabase Auth JWKS endpoint, available whenever `SUPABASE_URL` is set."""
        return f"{self.supabase_url}/auth/v1/.well-known/jwks.json" if self.supabase_url else None

    @property
    def is_production(self) -> bool:
        """Whether the service runs with production hardening (no interactive docs)."""
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, read once from the environment."""
    return Settings()
