"""
Module: test_seed_sql.py

Description:
    The seed SQL generator escapes literals and covers every seed row.

Author: ChamathDilshanC
Created: 2026-12-24
Last Modified: 2026-12-28
"""

import pytest

from app.repositories.memory import load_seed
from scripts.generate_seed_sql import render, sql_literal


def test_sql_literal_escaping() -> None:
    assert sql_literal("Fit & care's") == "'Fit & care''s'"
    assert sql_literal(["#000000", "#ffffff"]) == "array['#000000', '#ffffff']::text[]"
    assert sql_literal(True) == "true"
    assert sql_literal(None) == "null"
    assert sql_literal(2.6) == "2.6"
    with pytest.raises(TypeError):
        sql_literal({"a": 1})


def test_render_contains_every_row() -> None:
    sql = render(load_seed())
    assert sql.count("insert into public.looks") == 5
    assert sql.count("insert into public.products") == 12
    assert sql.count("insert into public.currencies") == 5
    assert sql.count("insert into public.store_settings") == 1
    assert sql.strip().endswith("commit;")


def test_currencies_are_inserted_before_settings() -> None:
    # store_settings.default_currency references currencies(code).
    sql = render(load_seed())
    assert sql.index("insert into public.currencies") < sql.index(
        "insert into public.store_settings"
    )
    assert "'LKR'" in sql
