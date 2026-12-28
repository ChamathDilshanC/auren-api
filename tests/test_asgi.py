"""
Module: test_asgi.py

Description:
    Regression test for the Vercel entry point: `[tool.vercel] entrypoint` in
    `pyproject.toml` must resolve to a module-level FastAPI application, otherwise
    Vercel fails the build with FASTAPI_ENTRYPOINT_NOT_FOUND.

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import importlib
import tomllib
from pathlib import Path

import pytest
from fastapi import FastAPI

from app.core.config import get_settings

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_vercel_entrypoint_resolves_to_a_fastapi_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entrypoint = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["vercel"][
        "entrypoint"
    ]
    module_name, _, attribute = entrypoint.partition(":")
    assert module_name and attribute, f"entrypoint must be 'module:attribute', got {entrypoint!r}"

    # Importing the module builds the app from the environment: pin a safe one.
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATA_BACKEND", "memory")
    monkeypatch.setenv("LOCAL_UPLOAD_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        module = importlib.import_module(module_name)
        assert isinstance(getattr(module, attribute), FastAPI)
    finally:
        get_settings.cache_clear()
