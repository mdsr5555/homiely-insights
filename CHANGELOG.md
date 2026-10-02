# Changelog

## v0.2.0 (unreleased)

Web app basics.

- Login with email and password (session cookie, 30 days). Every page needs a login.
- **Overview**: one card per product with UK and FR stock (available, reserved, inbound,
  unfulfillable), the last stock update time, and a banner for SKUs not linked to a product.
- **Product page**: totals, then each variant (grouped by ASIN) with UK and FR stock side by
  side and its seller SKUs. Shared barcodes are counted once; empty marketplaces are hidden.
- **SKU page**: ASIN, FNSKU, current stock, which SKUs share its barcode or variant, and
  recent stock updates.
- **Settings**: create and edit products, link SKUs to products by variant (with prefix
  suggestions and "accept all"), list users, and show recent syncs.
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
