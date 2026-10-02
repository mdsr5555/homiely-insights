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
- **Settings**: rename products, edit lead time / safety / target days and notes, merge
  one product into another; list SKUs not yet in a product, users, and recent syncs.
- `ENABLED_MARKETPLACES` setting (default `UK`): only these are synced and shown. FR is off
  for now; its code is kept.
- New `sync_listings` job (daily at 05:00 and on worker start): the full listings report,
  so every SKU exists with its title and listing status (active/inactive).
- Catalog Items API (2022-04-01) finds each SKU's parent ASIN. Parent ASINs are never shown
  or counted as SKUs.
- Products are created automatically, one per parent ASIN (or per lone child). Products made
  by hand during testing are kept and linked to their parent ASIN.
- Migration `0002`: new columns on `skus` and `products`.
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
