"""
Module: docs.py

Description:
    Serves the public API documentation page at the site root (`GET`/`HEAD /`).
    The page documents only the public contract; it is excluded from the OpenAPI
    document and served with a hash-based Content-Security-Policy.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.web.docs_page import docs_page

# The page changes only on deploy; a short browser cache keeps edits visible quickly.
DOCS_CACHE_CONTROL = "public, max-age=300"

router = APIRouter(include_in_schema=False)


@router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def api_documentation() -> HTMLResponse:
    """Return the human-readable API reference."""
    page = docs_page()
    return HTMLResponse(
        page.html,
        headers={
            "Content-Security-Policy": page.content_security_policy,
            "X-Frame-Options": "DENY",
            "Cache-Control": DOCS_CACHE_CONTROL,
            "Cross-Origin-Opener-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=(), browsing-topics=()",
        },
    )
