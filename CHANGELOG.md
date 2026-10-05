# Changelog

## v0.2.0 (unreleased)

Web app basics.

- Login with email and password (session cookie, 30 days). Every page needs a login.
- Top bar: "Homiely" goes to the Overview; tabs **Products** and **Settings**, with the
  current tab highlighted.
- **Products** tab: every child SKU listed on Amazon UK (active and inactive, inactive
  marked), one row each: image placeholder, SKU, Amazon title, ASIN and UK available stock.
  A "Show in overview" tick box saves straight away. Search by SKU or title, and a
  "Show only ticked" filter.
- **Overview**: one card per ticked SKU with its stock, plus a total in which SKUs that share
  a barcode (FNSKU) are counted once. A friendly message when nothing is ticked.
- **SKU page**: ASIN, FNSKU, listing status, parent ASIN, current stock, SKUs sharing its
  barcode or ASIN, and recent stock updates.
- **Settings**: global forecast settings (lead time, safety stock, target cover, sales
  history window in days or months), users, and recent syncs.
- `ENABLED_MARKETPLACES` setting (default `UK`): only these are synced and shown. FR is off
  for now; its code is kept.
- New `sync_listings` job (daily at 05:00 and on worker start): the full listings report,
  so every SKU exists with its title and listing status (active/inactive).
- Catalog Items API (2022-04-01) finds parent ASINs. Parents never appear anywhere.
- Migrations `0002` (listing status, parent ASIN) and `0003` (`skus.show_in_overview`,
  `forecast_settings` table). The `products` table is kept but unused for now.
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
