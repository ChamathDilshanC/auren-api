# AGENTS.md — auren-api

Module-level instructions for the AUREN API. The **canonical policy** is the parent
repository's [`AGENTS.md`](https://github.com/ChamathDilshanC/auren/blob/main/AGENTS.md)
(mounted at `../../AGENTS.md` when this repo is used as the `services/api` submodule).
Everything below adds to it; on conflict, stop and report.

## Non-negotiables (summary of the parent policy)

- Dedicated branch per task (`feat/…`, `fix/…`, …) from an up-to-date `main`; never
  commit to `main`; never force-push, rewrite history or delete branches.
- Push → PR (full template) → CI green → `gh pr merge <n> --merge --delete-branch=false`.
- Stage explicit paths only. Author `ChamathDilshanC`; **no `Co-authored-by` or
  generated-by trailers**.
- Docs (this README, `.env.example`, the parent's `docs/API_SPEC.md`) ship in the same PR
  as the code they describe. After merging, bump the submodule pointer in the parent.

## Module purpose

FastAPI service exposing the public storefront catalog and the admin API. It is the
**only writer** to Supabase and the only holder of the service-role key (parent ADR-0002).

## Layout and boundaries

| Path | Responsibility |
|---|---|
| `app/main.py` | App factory (`create_app`), middleware, routers |
| `app/container.py` | Composition root (backend selection) |
| `app/api/routes/` | Thin HTTP handlers; auth via `require_admin` |
| `app/services/` | Business rules (publication, ordering, merge-then-validate) |
| `app/repositories/` | `CatalogRepository` protocol + memory and PostgREST backends |
| `app/storage/images.py` | Upload validation (magic bytes, size) and storage adapters |
| `app/web/` | Public documentation page at `/` (static HTML + hash-based CSP); public contract only, never secrets or admin routes |
| `app/core/` | Settings, errors (envelope), logging, JWT verification |
| `app/data/seed_catalog.json` | **Seed source of truth** (regenerate `supabase/seed.sql` from it) |
| `tests/` | pytest suite (memory backend, mock transports) |

Rules: routes never talk to repositories directly; repositories never contain business
rules; no SQL strings (PostgREST filters only); new tables/columns require a parent
migration first.

## Commands

```bash
uv sync                                                      # install (locked)
uv run uvicorn app.main:create_app --factory --reload --port 8000
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run python -m scripts.generate_seed_sql > ../../supabase/seed.sql   # from services/api
```

## Conventions

- Python ≥ 3.12, `mypy --strict`, ruff (line length 100), Google-style docstrings, file
  header docstrings per the parent §10.
- Request models forbid unknown fields; errors raise `AppError` subclasses.
- Never log tokens, headers, bodies or keys. Use `logging.getLogger("auren.<area>")`.
- Security-relevant changes (auth, uploads, CORS) need tests for the failure paths.
