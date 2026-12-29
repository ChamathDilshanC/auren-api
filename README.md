# auren-api

[![Latest release](https://img.shields.io/github/v/release/ChamathDilshanC/auren-api?label=release&color=0d0d0d)](https://github.com/ChamathDilshanC/auren-api/releases/latest)

FastAPI service for the AUREN lookbook store: the **public catalog and order endpoint** used
by the storefront and the **admin API** used by the admin panel. It is the only component that
writes to Supabase and the only holder of the service-role key.

Part of the [AUREN platform](https://github.com/ChamathDilshanC/auren) (mounted at
`services/api`). Architecture, API contract and schema docs live in the parent repo:
`docs/ARCHITECTURE.md`, `docs/API_SPEC.md`, `docs/DATABASE_SCHEMA.md`.

## Capabilities

| Capability | Status |
|---|---|
| `GET /health`, `GET /v1/catalog` (published content only, no CDN copy: `max-age=0, must-revalidate`) | Implemented · Verified (pytest) |
| On-demand storefront refresh after every successful admin change (`STOREFRONT_REVALIDATE_*`) | Implemented · Verified (pytest + local end-to-end) |
| Product categories with their own sizes, and a footwear conversion chart (`GET /v1/size-guide`) | Implemented · Verified (pytest) |
| Orders (`POST /v1/orders`): priced from the catalog, idempotent, payment in test mode | Implemented · Verified (pytest + local end-to-end) |
| First-in, first-out stock with receipts, write-offs and a movement ledger | Implemented · Verified (pytest + pgTAP + local end-to-end) |
| Timed drops with a start, an optional end and a limit per order | Implemented · Verified (pytest + local end-to-end) |
| Order handling (status flow, cancel and restock) and sales and stock statistics | Implemented · Verified (pytest + local end-to-end) |
| Public documentation page at `/` (hash-based CSP, public contract only) | Implemented · Verified (pytest + browser) |
| Admin CRUD for looks and products, reorder, currencies, settings | Implemented · Verified (pytest) |
| Default display currency (`settings.default_currency`, seeded as LKR) that must stay active | Implemented · Verified (pytest) |
| Live daily exchange rates in the public catalog, stored rates as fallback | Implemented · Verified (pytest + live source smoke test) |
| Supabase JWT verification (HS256 secret or JWKS/ES256) + `app_metadata.role = admin` | Implemented · Verified (pytest) |
| Image uploads (PNG/WebP/JPEG by magic bytes, size limit) to Supabase Storage or local dir | Implemented · Verified (pytest) |
| In-memory backend (seeded) and Supabase PostgREST backend | Implemented · Verified (pytest + mock transport) |

## Stack

Python ≥ 3.12 · FastAPI · Pydantic v2 + pydantic-settings · httpx · PyJWT[crypto] ·
python-multipart · uvicorn — managed with **uv** (`uv.lock` committed). Dev: ruff, mypy, pytest.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) ≥ 0.5 (installs Python 3.13 from `.python-version` if needed)
- Optional: a Supabase project, or the parent repo's local stack (`supabase start`)

## Setup and run

```bash
uv sync
cp .env.example .env          # defaults: DATA_BACKEND=memory, no Supabase needed
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

- Documentation page: <http://localhost:8000/> (served in every environment)
- OpenAPI UI: <http://localhost:8000/docs> (disabled when `APP_ENV=production`)
- Catalog: <http://localhost:8000/v1/catalog>

### Against Supabase

From the parent repo root: `supabase start` (AUREN uses ports 554xx), then
`supabase status -o env` to read the URL and keys. In `.env`:

```dotenv
DATA_BACKEND=supabase
SUPABASE_URL=http://127.0.0.1:55421
SUPABASE_SERVICE_ROLE_KEY=<service_role / secret key>
# SUPABASE_JWT_SECRET=<only if your project still signs with the legacy HS256 secret>
```

Admin access requires a Supabase user whose `app_metadata.role` is `admin` — create one
with the parent repo's `scripts/create-admin-user.mjs`.

## Configuration

All variables are documented in [`.env.example`](.env.example). Settings are validated at
startup (`app/core/config.py`): the Supabase backend requires URL + service key, and
`APP_ENV=production` refuses the in-memory backend and any `CORS_ORIGINS` entry that is not
an explicit `https://` origin (no `*`). Set `CORS_ORIGINS` to the storefront and admin
domains only.

## Exchange rates

Prices are stored in USD. Each currency row stores a USD rate, which the admin edits. When
`FX_RATES_ENABLED=true` (the default) and the store setting `live_exchange_rates` is on,
`GET /v1/catalog` replaces those stored rates with **live daily rates**
(`app/services/fx_rates.py`):

- **Source:** the free, keyless [fawazahmed0 exchange-api](https://github.com/fawazahmed0/exchange-api)
  (`@fawazahmed0/currency-api` on jsDelivr, with its Cloudflare Pages mirror as fallback).
  It covers LKR, unlike ECB-based APIs such as Frankfurter, and publishes once a day, so
  rates are daily, not tick-by-tick. The source URLs are fixed in code, not configurable.
- **Caching:** a good snapshot is reused for `FX_RATES_TTL_SECONDS` (default 1 h). A failed
  refresh is retried after 5 minutes. Meanwhile the last good snapshot keeps being served,
  or the stored rates if there is none. Each source request times out after
  `FX_RATES_TIMEOUT_SECONDS` (default 2.5 s).
- **Validation:** only three-letter codes with finite rates in `(0, 1 000 000]` are used,
  rounded to six decimals like the `numeric(14,6)` column. USD always stays `1`, and a
  currency the feed does not publish keeps its stored rate.
- **Visibility:** the catalog's `exchange_rates` object reports `source` (`live` or
  `stored`) and `as_of` (the feed's date). Admin endpoints always return the stored rates.

## Storefront refresh

The storefront keeps the catalog in its own cache. So that admin changes show on the next
page load instead of after a refresh window, the API calls the storefront after every
successful admin write (`app/services/storefront_cache.py`, middleware in `app/main.py`):

- **When:** a 2xx `POST`, `PUT`, `PATCH` or `DELETE` under `/v1/admin/`, except
  `/v1/admin/uploads` (an upload only stores an image). Reads, failed writes and
  unauthenticated calls never trigger it.
- **How:** `POST STOREFRONT_REVALIDATE_URL` with `Authorization: Bearer
  STOREFRONT_REVALIDATE_SECRET`. The secret must match the storefront's `REVALIDATE_SECRET`
  and be at least 32 characters; production requires an `https://` URL. Set both variables
  or neither (blank means off).
- **Failure:** the call is awaited, bounded by `STOREFRONT_REVALIDATE_TIMEOUT_SECONDS`
  (default 3 s), and never fails the admin change. A failure is logged without the secret,
  and the storefront's time-based refresh still applies.
- **No CDN copy:** `GET /v1/catalog` sends `Cache-Control: public, max-age=0,
  must-revalidate`, so the refreshed storefront reads the current catalog rather than a
  copy cached at the edge from before the change.

Verified on 2026-12-28 against the local stack and a production build of the storefront:
a `PATCH /v1/admin/looks/{id}` (66 ms including the refresh call) showed on the very next
storefront request, and so did changing it back.

`settings.default_currency` is the currency a first-time shopper sees. It must name an
active currency, and the default currency cannot be deactivated. If a direct database edit
deactivates it anyway, the catalog reports `USD`.

## Sizes

Each product has a `category`, and each category has its own sizes (`app/services/sizing.py`,
the only place they are defined):

| Category | Sizes |
|---|---|
| `outerwear`, `tops`, `dresses`, `bottoms` | XS, S, M, L, XL, XXL |
| `footwear` | EU 36 to 47 |
| `accessories` | "One size" on its own, or XS to XXL |

Creating a product, or changing its category or sizes, checks the sizes against the category
(422 with the allowed sizes) and stores them in chart order. The footwear chart (EU, UK, US
men, US women and foot length in cm) is **computed** from the definitions of the size
systems. It never changes, so an external size API would only add latency and a way to fail.
Brands vary, so treat the chart as a guide. The admin and the
storefront both read it, from `GET /v1/size-guide` or the catalog's `size_guide`.

## Orders, stock and drops

- **Placing an order** (`app/services/order_service.py`): the API prices the order from the
  catalog and compares the result with `expected_total_usd`, the total the shopper saw. The
  same `idempotency_key` always returns the same order, so a retry cannot order twice.
  Unknown fields are refused, so card details can never be submitted. Payment is in **test
  mode**: only the chosen method is stored.
- **Refusals** are 409 `conflict` errors with a machine-readable `error.details.reason`:

  | Reason | Meaning | Extra details |
  |---|---|---|
  | `insufficient_stock` | Fewer units left than ordered | `product_id`, `size`, `available` |
  | `product_unavailable` | Unpublished, deleted, or the size is no longer offered | `product_id` (when known) |
  | `price_changed` | The total differs from `expected_total_usd` | `total_usd` |
  | `drop_not_started`, `drop_ended` | Outside the drop's window | `product_id` |
  | `drop_limit` | More units than the drop allows per order | `product_id`, `max_per_order` |
  | `order_changed` | (Admin) someone else changed the order first | none |

- **Stock is first in, first out.** Every delivery is a lot with a cost. An order takes units
  from the oldest lot first, in one database transaction that locks the product, so parallel
  orders cannot oversell. Cancelling returns units to the lots they came from.
- **Stock is opt-in per product.** A product is always available until its first delivery is
  recorded. From then on it can sell out. The public catalog shows at most 10 units per size.
- **Order status:** `new` → `packed` → `shipped` → `delivered`. Pickups go from `packed` to
  `delivered`. An order can be cancelled until it is delivered.
- **Drops** release products at a time. Before the start and after the end, their products
  are visible but cannot be bought. Deleting a drop puts its products on sale at once.
- **If stock cannot be read,** the catalog is still served, with `stock: null` and no drops.
  Products in a drop then cannot be bought, and orders still check the real stock.

The rules that must be atomic live in Postgres functions (`place_order`, `receive_stock`,
`write_off_stock`, `transition_order`) in the parent repository's migrations. **Apply those
migrations before deploying this version.**

**Known limit:** `POST /v1/orders` is public and has no rate limit of its own. Add one at the
edge (for example a Vercel Firewall rule) before taking real orders.

## Documentation page

`GET /` serves a static reference page, `app/web/docs.html`, rendered by
`app/web/docs_page.py`. It covers only the public contract (`/health`, `/v1/catalog`,
`/v1/size-guide`, `/v1/orders`, models, errors, caching) and says that `/v1/admin` exists without listing its routes. It
must never contain keys, project URLs, bucket names or other configuration:
`tests/test_docs_page.py` fails on such strings.

The page is served with a Content-Security-Policy built from the SHA-256 hashes of its one
inline `<style>` and one inline `<script>`, so:

- keep exactly those two blocks and no inline `on…=` handlers or `style=` attributes (the
  test suite checks this);
- the hashes are recomputed at startup, so edits need no manual CSP change;
- the page cannot be framed (`frame-ancestors 'none'`, `X-Frame-Options: DENY`). To preview
  it at narrow widths, load its HTML into an iframe's `srcdoc` rather than its URL.

Every other response also carries `X-Frame-Options: DENY` and
`Content-Security-Policy: frame-ancestors 'none'`, alongside `nosniff` and
`Referrer-Policy: no-referrer`.

## Deploying on Vercel

Vercel's Python runtime imports a module-level ASGI object, so it cannot call the
`create_app` factory itself. `app/asgi.py` builds the app once (`app = create_app()`), and
`pyproject.toml` points Vercel at it:

```toml
[tool.vercel]
entrypoint = "app.asgi:app"
```

`tests/test_asgi.py` fails if that setting stops resolving to a FastAPI app. Set the same
variables as `.env.example` in the Vercel project, with `APP_ENV=production`,
`DATA_BACKEND=supabase` and the secret key stored as a secret value. Vercel rejects request
bodies over 4.5 MB, so keep `MAX_UPLOAD_BYTES` at or below `4194304` there.

## Quality gates

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy            # strict
uv run pytest
```

CI (`.github/workflows/ci.yml`) runs the same four steps on every PR and push to `main`.

## Seed data

`app/data/seed_catalog.json` is the single source of truth for the five reference looks,
twelve products (with their categories and sizes), five currencies (LKR, the default, plus USD, EUR, GBP and JPY) and default
settings. It seeds the memory backend directly and generates the database seed, which inserts
currencies before settings because `store_settings.default_currency` references them:

```bash
uv run python -m scripts.generate_seed_sql > ../../supabase/seed.sql   # from services/api in the parent checkout
```

## Project structure

```text
app/
├── main.py                 app factory, middleware, routers
├── asgi.py                 module-level app for Vercel (`[tool.vercel] entrypoint`)
├── container.py            dependency wiring per backend
├── api/deps.py             container access, require_admin
├── api/routes/             docs.py (page at /) · public.py (health, catalog, size guide) ·
│                           admin.py (catalog) · commerce.py (orders, stock, drops)
├── core/                   config · errors (envelope) · logging · security (JWT)
├── schemas/                catalog.py · commerce.py (Pydantic models)
├── services/               catalog_service · order_service · stock_service · drop_service ·
│                           sizing (sizes per category) · day_window (chart days) ·
│                           fx_rates (live rates) · storefront_cache (refresh call)
├── repositories/           base, commerce_base (Protocols) · memory, commerce_memory ·
│                           supabase, commerce_supabase (PostgREST, sharing postgrest.py)
├── storage/images.py       upload validation + local / Supabase storage
├── web/                    docs.html (documentation page) · docs_page.py (render + CSP)
└── data/seed_catalog.json  seed source of truth
scripts/generate_seed_sql.py
tests/                      pytest suite
```

## Error format

```json
{ "error": { "code": "validation_error", "message": "Update is invalid", "details": [] } }
```

Codes: `bad_request` 400 · `validation_error` 422 · `unauthenticated` 401 · `forbidden` 403 ·
`not_found` 404 · `method_not_allowed` 405 · `conflict` 409 · `payload_too_large` 413 ·
`unsupported_media_type` 415 ·
`upstream_error` 502 · `service_unavailable` 503 · `internal_error` 500.

## Contributing

Follow the parent repository's [CONTRIBUTING.md](https://github.com/ChamathDilshanC/auren/blob/main/CONTRIBUTING.md)
and [AGENTS.md](AGENTS.md). Maintainer: [@ChamathDilshanC](https://github.com/ChamathDilshanC).

## License

No license has been chosen yet.
