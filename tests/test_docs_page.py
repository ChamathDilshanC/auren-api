"""
Module: test_docs_page.py

Description:
    The public documentation page at `/`: served as HTML in every environment,
    locked down by a CSP whose hashes match the page's own inline blocks, kept
    out of the OpenAPI document, and free of private configuration or admin routes.
    Also covers the API-wide anti-framing headers and the production CORS rule.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import __version__
from app.core.config import Settings
from app.main import create_app
from app.web.docs_page import DOCS_TEMPLATE, build_docs_page, csp_hash

INLINE_BLOCK = re.compile(r"<(script|style)>(.*?)</\1>", re.DOTALL)

# Strings that would reveal private configuration or the admin surface.
FORBIDDEN_FRAGMENTS = (
    "service_role",
    "sb_secret",
    "sb_publishable",
    "SUPABASE_",
    "supabase.co",
    "eyJ",  # the start of any JWT
    "/v1/admin/",
    "look-images",
    "localhost",
    "127.0.0.1",
    ".vercel.app",
)


def production_settings(**overrides: object) -> Settings:
    """Production settings with placeholder Supabase values (never contacted)."""
    values: dict[str, object] = {
        "app_env": "production",
        "data_backend": "supabase",
        "supabase_url": "https://example.invalid",
        "supabase_service_role_key": SecretStr("placeholder"),
        "cors_origins": "https://shop.example.com,https://admin.example.com",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]  # pydantic-settings accepts these keys


def test_root_serves_the_documentation(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<h1 id="overview">AUREN API</h1>' in response.text
    assert f"v{__version__}" in response.text
    assert "{{VERSION}}" not in response.text
    assert response.headers["cache-control"] == "public, max-age=300"


def test_head_on_root_is_allowed(client: TestClient) -> None:
    response = client.head("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_csp_hashes_match_the_inline_blocks(client: TestClient) -> None:
    response = client.get("/")
    policy = response.headers["content-security-policy"]
    blocks = INLINE_BLOCK.findall(response.text)
    assert {kind for kind, _ in blocks} == {"script", "style"}
    for _, source in blocks:
        assert csp_hash(source) in policy
    assert "'unsafe-inline'" not in policy
    assert "'unsafe-eval'" not in policy
    assert "default-src 'none'" in policy
    assert "connect-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_page_has_no_inline_handlers_or_style_attributes() -> None:
    # A hash-based CSP blocks both, so they would silently break the page.
    html = DOCS_TEMPLATE.read_text(encoding="utf-8")
    assert not re.search(r"\son[a-z]+\s*=", html)
    assert not re.search(r"\sstyle\s*=", html)
    assert "javascript:" not in html


def test_page_exposes_no_private_details(client: TestClient) -> None:
    text = client.get("/").text
    for fragment in FORBIDDEN_FRAGMENTS:
        assert fragment not in text, f"docs page must not mention {fragment!r}"


def test_page_without_inline_blocks_forbids_scripts_and_styles() -> None:
    page = build_docs_page("<!DOCTYPE html><p>{{VERSION}}</p>", "9.9.9")
    assert page.html == "<!DOCTYPE html><p>9.9.9</p>"
    assert "script-src 'none'" in page.content_security_policy
    assert "style-src 'none'" in page.content_security_policy


def test_root_is_not_in_the_openapi_document(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/" not in paths
    assert "/v1/catalog" in paths


def test_documentation_is_served_in_production() -> None:
    with TestClient(create_app(production_settings())) as production:
        assert production.get("/").status_code == 200
        # Interactive Swagger UI and the schema stay disabled in production.
        assert production.get("/docs").status_code == 404
        assert production.get("/openapi.json").status_code == 404


def test_json_responses_refuse_framing(client: TestClient) -> None:
    response = client.get("/health")
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"


@pytest.mark.parametrize(
    "origins", ["*", "http://shop.example.com", "https://shop.example.com,http://localhost:3001"]
)
def test_production_rejects_wildcard_or_plain_http_cors(origins: str) -> None:
    with pytest.raises(ValueError, match="https:// CORS_ORIGINS"):
        production_settings(cors_origins=origins)


def test_cors_origins_drop_trailing_slashes() -> None:
    settings = production_settings(cors_origins=" https://shop.example.com/ ,https://a.example.com")
    assert settings.cors_origin_list == ["https://shop.example.com", "https://a.example.com"]


def test_production_cors_allows_only_listed_origins() -> None:
    with TestClient(create_app(production_settings())) as production:
        allowed = production.options(
            "/v1/catalog",
            headers={
                "Origin": "https://admin.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "https://admin.example.com"

        denied = production.options(
            "/v1/catalog",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        assert denied.status_code == 400
        assert "access-control-allow-origin" not in denied.headers
