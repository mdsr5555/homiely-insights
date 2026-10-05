# Changelog

## v0.2.0 (unreleased)

Web app basics, plus sales and forecasting (brought forward from v0.4).

- Login with email and password (session cookie, 30 days). Every page needs a login.
- Top bar: your **logo** (or "Homiely") links to the Overview; tabs **Stock**, **Products**
  and **Settings**, with the current tab highlighted.
- **Overview**: a placeholder for future charts ("Charts coming soon").
- **Stock** tab: one card per SKU ticked "Show in Stock". Each card shows Amazon stock
  (available, reserved, inbound, unfulfillable; "In transit" and "In production" are N/A for
  now), the units expected to sell in the next 60 days, and units sold in the last 7 days,
  30 days, 3 months, 6 months and 1 year. No totals across SKUs.
- **Products** tab: every child SKU listed on Amazon UK (active and inactive, inactive
  marked), one row each with image, SKU, title, ASIN and UK available stock. The
  "Show in Stock" tick box saves straight away. Search by SKU or title, and a "Show only
  ticked" filter.
- **SKU page**: image, ASIN, FNSKU, listing status, parent ASIN, current stock, SKUs sharing
  its barcode or ASIN, recent stock updates, and a **Forecast** section: pick a period
  (7 days to 1 year) to see expected units, the daily sales rate, a plain-English
  explanation, and whether current Amazon stock lasts (with a run-out date if not).
- **Settings**: logo upload (PNG, JPG, WebP; max 2 MB; preview and remove), users, and recent
  syncs. The logo is stored in a Docker volume, not in git.
- **Sales**: `sync_sales` (daily at 06:00, last 3 days) and a one-off `backfill_sales`
  (last 365 days in 30-day chunks). Units, orders and revenue per SKU per UK day; cancelled
  orders left out; no buyer personal data stored.
- **Forecast**: daily sales rate from the last 180 days, recent weeks weighted more,
  out-of-stock days left out, "low confidence" under 30 days of history. Defaults (lead
  time 60, safety 14, target 90, history 180 days) are in code.
- **Images**: the MAIN product image from the Catalog Items API, refreshed daily.
- `ENABLED_MARKETPLACES` setting (default `UK`): only these are synced and shown. FR is off
  for now; its code is kept.
- `sync_listings` job (daily at 05:00 and on worker start): the full listings report, so
  every SKU exists with its title and listing status. Parent ASINs never appear anywhere.
- SKUs that share a barcode (FNSKU) share one stock pool, counted once.
- Migrations `0002`-`0004`. The `products` and `forecast_settings` tables are kept but unused.
- Caddy serves the app over HTTPS at `APP_DOMAIN`, with security headers.
- `scripts/backup.sh`: nightly database backup, kept 14 days.

## v0.1.0 (2026-10-02)

Foundation and inventory sync.

- Project skeleton: FastAPI app (health check only), Docker Compose with `db`, `web` and `worker`.
- Settings read from `.env` (see `.env.example`).
- Alembic migration creating every table in the plan.
- Worker runs `sync_inventory` for Amazon UK and FR every 2 hours (and once at startup):
  adds any new SKUs, saves a stock snapshot, and thins snapshots older than 7 days to one per day.
- Each run is recorded in `sync_runs`.
- `scripts/create_user.py` creates a login or resets its password.
- Stock rules in `app/services/stock.py`: SKUs sharing an FNSKU are counted once per
  marketplace; SKUs are grouped into variants by ASIN (`- Fr` SKUs are French listings);
  marketplaces with no stock are hidden.
- Fixed: `alembic upgrade head` failing with "No module named 'app'".
