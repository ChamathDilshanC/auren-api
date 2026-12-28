"""
Module: docs_page.py

Description:
    Builds the public API documentation page from the static `docs.html` template:
    fills in the running version and derives a strict Content-Security-Policy whose
    script and style sources are the SHA-256 hashes of the page's own inline blocks,
    so no `'unsafe-inline'` is needed and nothing else can run on the page.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import base64
import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app import __version__

DOCS_TEMPLATE = Path(__file__).with_name("docs.html")
VERSION_PLACEHOLDER = "{{VERSION}}"

# The template writes its inline blocks as bare `<style>` / `<script>` tags; the hash
# must cover exactly the characters between the tags, as the browser computes it.
_INLINE_BLOCK = re.compile(r"<(script|style)>(.*?)</\1>", re.DOTALL)


@dataclass(frozen=True, slots=True)
class DocsPage:
    """A rendered documentation page and the policy it must be served with.

    Attributes:
        html: The complete HTML document.
        content_security_policy: Value for the `Content-Security-Policy` header.
    """

    html: str
    content_security_policy: str


def csp_hash(source: str) -> str:
    """Return the CSP hash source (`'sha256-…'`) for an inline block's text.

    Args:
        source: The exact text between an inline element's opening and closing tags.

    Returns:
        A quoted hash source usable in `script-src` or `style-src`.
    """
    digest = hashlib.sha256(source.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


def _source_list(sources: list[str]) -> str:
    """Join hash sources, or forbid the resource type when the page has none."""
    return " ".join(sources) or "'none'"


def build_docs_page(template: str, version: str) -> DocsPage:
    """Render the documentation template and compute its Content-Security-Policy.

    Args:
        template: The raw HTML template.
        version: The API version shown on the page.

    Returns:
        The rendered page with a policy that allows only its own inline script and
        style, same-origin requests (the live status and "Send request" buttons), and
        `data:` images (the favicon).
    """
    html = template.replace(VERSION_PLACEHOLDER, version)
    hashes: dict[str, list[str]] = {"script": [], "style": []}
    for match in _INLINE_BLOCK.finditer(html):
        hashes[match.group(1)].append(csp_hash(match.group(2)))

    directives = [
        "default-src 'none'",
        f"script-src {_source_list(hashes['script'])}",
        f"style-src {_source_list(hashes['style'])}",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
    return DocsPage(html=html, content_security_policy="; ".join(directives))


@cache
def docs_page() -> DocsPage:
    """Return the documentation page for the running version, rendered once per process.

    Raises:
        OSError: If the bundled template cannot be read (a packaging error).
    """
    return build_docs_page(DOCS_TEMPLATE.read_text(encoding="utf-8"), __version__)
