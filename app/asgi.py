"""
Module: asgi.py

Description:
    Module-level ASGI application for hosts that import an `app` object instead of
    calling the factory. Vercel's Python runtime loads it through
    `[tool.vercel] entrypoint` in `pyproject.toml`. Settings come from the
    environment, exactly as with `uvicorn app.main:create_app --factory`.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

from app.main import create_app

app = create_app()
