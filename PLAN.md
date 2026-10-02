# Homiely Insights — Project Plan

This file is the brief for building **homiely-insights**. Read it fully before writing code. If something here is unclear or seems wrong, ask before deviating from it.

## 1. What this is

A private, internal web app for **Homiely** (Shopping Centre Limited, UK), an Amazon FBA seller of home and kitchen products. It replaces manual Seller Central checking with one simple screen showing stock, sales and when to reorder.

- **Users:** the owner, plus possibly a few staff later. Non-technical, so the UI must be simple, clear and work well on a phone.
- **Marketplaces:** Amazon **UK** and **France** only (for now).
- **Products:** around 10 live products, most with several variations (SKUs).
- **Phase 1 focus:** inventory management. Sales analytics, profit and AI reports come later (see section 12).

## 2. Business rules to know

- Stock comes from suppliers in China. **Average lead time is ~60 days** from shipping to arriving at Amazon. This must be editable per product.
- Stock lives in three places:
  1. **Amazon UK FBA**: read from the API
  2. **Amazon FR FBA**: read from the API
  3. **Own storage unit** (Coventry): counted and entered **manually**
- Storage-unit stock can be sent to Amazon within days, so it acts as quick backup. Low Amazon stock with storage available means **"top up from storage"**, not "order from China".
- Each shipment from China can be split between UK FBA, FR FBA and the storage unit.
- SKU codes follow a structured pattern per product, e.g. garden edging `GE-[LENGTH]-[COLOR]-[NAILS]-[PACK]` → `GE-10M-BK-N40-S1`, `GE-10M-BK-N40-S2`. The prefix identifies the product.

## 3. Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| Web framework | FastAPI |
| Pages | Server-rendered Jinja2 templates + htmx for small interactions. No SPA, no Node build step. |
| Styling | Tailwind (CDN or pre-built CSS file). Clean, minimal, mobile-first. |
| Charts | Chart.js |
| Database | PostgreSQL 16 |
| ORM / migrations | SQLAlchemy 2.x + Alembic |
| Amazon API | `python-amazon-sp-api` |
| Scheduler | APScheduler, in a separate worker container |
| Auth | Session cookie login, passwords hashed with argon2 |
| Reverse proxy / HTTPS | Caddy (automatic Let's Encrypt certificates) |
| Packaging | Docker + Docker Compose |
| Tests | pytest |

## 4. Repository layout

```
homiely-insights/
  app/
    main.py            # FastAPI app, routes registered here
    config.py          # settings from environment variables (pydantic-settings)
    db.py              # engine, session
    models.py          # SQLAlchemy models
    auth.py            # login, sessions, password hashing
    routes/            # overview, products, skus, storage, shipments, settings
    services/
      forecast.py      # all forecasting / reorder maths (pure functions, unit-tested)
      amazon.py        # SP-API client wrapper
    templates/         # Jinja2 templates
    static/            # css, js
  worker/
    main.py            # APScheduler entry point
    jobs.py            # sync_inventory, sync_sales, backfill_sales
  migrations/          # Alembic
  scripts/
    create_user.py     # create/reset a login
    backup.sh          # nightly pg_dump
  tests/
  Caddyfile
  docker-compose.yml
  Dockerfile
  .env.example         # every variable, with blank values
  .gitignore           # MUST include .env
  CHANGELOG.md
  README.md
  PLAN.md
```

## 5. Configuration and secrets

All config comes from environment variables in `.env`. **`.env` must never be committed.** `.env.example` lists every variable with empty values.

```
POSTGRES_PASSWORD=
DATABASE_URL=postgresql+psycopg://homiely:${POSTGRES_PASSWORD}@db:5432/insights
SP_CLIENT_ID=
SP_CLIENT_SECRET=
SP_REFRESH_TOKEN=
SESSION_SECRET=
APP_DOMAIN=inventory.homiely.com
TIMEZONE=Europe/London
ENABLED_MARKETPLACES=UK
```

- **`ENABLED_MARKETPLACES`** (comma-separated, default `UK`): the only marketplaces that are synced, shown and used in calculations. **FR is switched off for now.** All FR code stays in place, so setting `UK,FR` turns it back on with no code changes.
- SP-API region: **Europe** (`https://sellingpartnerapi-eu.amazon.com`). One refresh token covers UK and FR.
- Marketplace IDs: **UK `A1F83G8C2ARO7P`** (GBP), **FR `A13V1IB3VIYZZH`** (EUR).
- Never log or print credentials. Never hard-code them.

## 6. Data model

**products**: id, name, slug, sku_prefix (unused since v0.2), source_asin (unique), merged_into_id, lead_time_days (default 60), safety_days (default 14), target_cover_days (default 90), active, notes
- **Created automatically, never by hand.** Each parent ASIN becomes a product, named from the parent's catalog title. A child ASIN with no parent becomes its own product. `source_asin` is that parent (or lone child) ASIN.
- The user can only rename a product, edit its lead time / safety / target days and notes, and **merge** it into another product. A merged product is kept but hidden (`merged_into_id` points to the product it was merged into), so later syncs keep sending its SKUs to the right place. Old links to it redirect.
- Renames are kept: syncs never overwrite a product's name.

**skus**: id, product_id (set automatically), seller_sku (unique), asin, fnsku, title, variant_label (e.g. "10m Roll – Twin Pack"), ean, pack_qty (default 1), active, listing_status, parent_asin, is_parent, catalog_checked_at
- `listing_status`: `active` / `inactive` from the listings report (`NULL` = not in the report, e.g. a SKU only seen in FBA inventory).
- `parent_asin`: the child's variation parent, from the Catalog Items API.
- **Parent ASINs are never SKUs or variants.** Their rows (from the listings report) have `is_parent = true` and are excluded from every list, count and stock total. They never get a product.

**Shared barcodes and variants** (no extra tables; worked out from `skus`):
- **Stock pool** = (FNSKU, marketplace). Amazon holds stock against the FNSKU (barcode), and several seller SKUs can share one FNSKU (e.g. `BPB-2P-O` and `BPB-2P-O - Fr` both have FNSKU `B0FPGGGX47`). Amazon then reports the *same* stock under each of those SKUs. SKUs with different FNSKUs (e.g. `BPB-2P-R - Fr` with `X002OJ4FTP`) are separate stock. A SKU with no FNSKU is its own pool.
- **Variant** = SKUs with the same ASIN (if the ASIN is missing: same seller SKU once a trailing ` - Fr` is removed). Seller SKUs ending in ` - Fr` are French listings of the same variant.

**inventory_snapshots**: id, sku_id, marketplace (UK/FR), captured_at, fulfillable, fc_processing, fc_transshipment, pending_customer_orders, inbound_working, inbound_shipped, inbound_receiving, unfulfillable
- Keep every snapshot for 7 days. After that, keep one per SKU per marketplace per day (the last of the day).
- The API returns every SKU for both UK and FR, so many snapshots are all zeros. They are stored as-is and hidden when displayed (see section 8).

**daily_sales**: sku_id, marketplace, date, units, orders, revenue, currency. Unique on (sku_id, marketplace, date).

**storage_movements**: a ledger for the storage unit, never edited, only appended.
- id, sku_id, created_at, created_by, type, quantity, note
- types: `count` (sets the absolute quantity), `adjust` (+/-), `sent_to_amazon` (-, with destination UK/FR), `received` (+, from a China shipment)
- Current storage quantity = latest `count` + sum of all other movements after it.

**shipments**: id, reference, supplier, ship_date, eta (default ship_date + product lead time), status (`planned`, `in_transit`, `arrived`, `cancelled`), notes, created_at

**shipment_lines**: id, shipment_id, sku_id, destination (`UK_FBA`, `FR_FBA`, `STORAGE`), units

**users**: id, email, password_hash, is_active, created_at

**sync_runs**: id, job, started_at, finished_at, status, rows, error. Shown on the settings page so the user can see the last successful sync.

## 7. Data sync (worker)

All jobs work only on the marketplaces in `ENABLED_MARKETPLACES` (UK for now). The worker runs one job at a time.

**sync_listings**: daily at 05:00 UK time, plus once when the worker starts
- Report `GET_MERCHANT_LISTINGS_ALL_DATA` per enabled marketplace, so **every SKU exists in `skus`**, even one that has never had FBA stock.
- Store each SKU's title, ASIN and listing status (`active` if active in any enabled marketplace, otherwise `inactive`).
- Then refresh the catalog for all ASINs (below).

**sync_inventory**: every 2 hours, plus once when the worker starts
- SP-API FBA Inventory `getInventorySummaries`, `details=true`, granularity `Marketplace`, per enabled marketplace. Handle `nextToken` pagination.
- Upsert unknown SKUs into `skus`, then write a snapshot row.
- Then refresh the catalog for ASINs not yet checked.

**Catalog refresh** (runs at the end of both jobs)
- Catalog Items API **2022-04-01** `searchCatalogItems`, `includedData=relationships,summaries`, up to 20 ASINs per call, first enabled marketplace.
- Record each child's `parent_asin`; flag parent ASINs (`is_parent`); look up parents too, for their titles.
- Create any missing products and link every SKU to its product (section 6).

**sync_sales**: daily at 06:00 UK time, covering the last 3 days (orders update after the fact)
- Report `GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL` per marketplace.
- Exclude cancelled orders. Aggregate to units / orders / revenue per SKU per day. Upsert into `daily_sales`.

**backfill_sales**: manual command, run once
- Same report, last 365 days in 30-day chunks, respecting rate limits.

All jobs: retry with backoff on throttling (HTTP 429), log to `sync_runs`, and never crash the worker on a single failure.

Data handling rule: **store no buyer personal information** (names, addresses, emails). Only SKU-level quantities and amounts.

## 8. Forecast and reorder logic (`services/forecast.py`)

Pure, unit-tested functions. Default formulas below, all thresholds from product settings.

**Daily sales rate (velocity)** per SKU:
```
velocity = 0.5 × avg_7d + 0.3 × avg_30d + 0.2 × avg_90d
```
- Once inventory history exists, exclude days the SKU was out of stock (fulfillable = 0) from the averages, so stockouts don't make demand look lower.
- For SKUs with less than 30 days of history, use whatever is available and flag it as "new / low confidence".

**Counting Amazon stock: shared barcodes** (`services/stock.py`, unit-tested)
- Use the latest snapshot of each SKU per **enabled** marketplace. Snapshots of disabled marketplaces and of parent ASINs are ignored everywhere.
- **Count each (FNSKU, marketplace) pool once.** Never add up SKUs that share an FNSKU, because they report the same units. If they disagree, use the newest snapshot (ties: lowest SKU id).
- Add up pools with different FNSKUs.
- Variant stock = sum of the variant's distinct pools, shown per marketplace (UK and FR side by side), with the seller SKUs attached to it listed.
- Product stock = sum of the distinct pools of all its SKUs (de-duplicated across the whole product, not by adding variant totals).
- Display buckets: available = fulfillable; reserved = fc_processing + fc_transshipment + pending_customer_orders; inbound = inbound_working + inbound_shipped + inbound_receiving; unfulfillable.
- **Hide a marketplace row** for a variant if it has no available, reserved, inbound or unfulfillable stock there.
- All later SKU-level maths in this section (velocity, cover, reorder) must apply the same rule: work per stock pool, never double-count a shared FNSKU.

**Amazon stock (per marketplace)**
```
amazon_stock = fulfillable + fc_processing + fc_transshipment + inbound_working + inbound_shipped + inbound_receiving
```
(Pending customer orders are already sold, so they are excluded.)

**Pipeline (per SKU, all locations)**
```
pipeline = amazon_UK + amazon_FR + storage + in-transit shipment units (status planned/in_transit)
```

**Outputs per SKU**
- days of cover (Amazon only, per marketplace) = amazon_stock / velocity_for_that_marketplace
- days of cover (total) = pipeline / total_velocity
- predicted run-out date
- **Status**
  - 🔴 **Order now**: total cover < lead_time + safety_days
  - 🟠 **Order soon**: total cover < lead_time + safety_days + 14
  - 🟢 **Healthy**: otherwise
- **Top up from storage**: Amazon cover in a marketplace < 21 days AND storage > 0. Suggest how many units to send.
- **Suggested China order quantity**
  ```
  max(0, total_velocity × (lead_time + safety_days + target_cover_days) − pipeline)
  ```
  Round up to a whole number.

Product-level figures are the sum of their SKUs' distinct stock pools (shared FNSKUs counted once). Product status = worst status among its SKUs.

## 9. Screens

Every page has a simple top nav: **Overview · Storage · Shipments · Settings**. Large touch targets, readable on a phone. Numbers right-aligned. Status shown as coloured badges.

1. **Login**
2. **Overview**: one row per product: name, status badge, total stock (UK / FR / storage / on the way), units sold last 30 days, days of cover. Click → product page. SKUs not yet in a product (waiting for catalog data) shown in a banner.
3. **Product page**: table of its SKUs with: variant, UK stock, FR stock, storage, on the way, sold 7d / 30d / 90d, daily rate, days left, run-out date, status, suggested order qty. Click → SKU page.
4. **SKU detail**: key numbers at the top, a sales chart (daily units, last 90 days, UK and FR), a stock timeline (today → run-out, with incoming shipments marked), and recent storage movements.
5. **Storage**: every SKU with its current storage quantity and "last counted" date. Inline edit to enter a new count. A **Send to Amazon** button per SKU (units + UK/FR) that records a `sent_to_amazon` movement.
6. **Shipments**: list (in transit first) and a form: reference, supplier, ship date, ETA (pre-filled), and lines of SKU + units + destination. "Mark arrived" button. Arrival of STORAGE lines creates `received` movements automatically. FBA lines don't change storage; Amazon's own numbers take over once received.
7. **Settings**: products (rename, lead time, safety and target days, notes, merge into another product; no manual create), SKUs not yet in a product (waiting for catalog data), users, last sync status.

Wherever this section mentions FR, it only applies while FR is in `ENABLED_MARKETPLACES`.

## 10. Deployment

**Server:** Hostinger VPS (KVM 1, Ubuntu 24.04), Docker installed, UFW firewall + Fail2ban enabled. The app lives in `/opt/homiely-insights`.

Docker Compose services: `db`, `web`, `worker`, `caddy`.
- `db`: Postgres 16, port bound to `127.0.0.1` only, named volume `pgdata`.
- `web`: FastAPI via uvicorn, only reachable through Caddy.
- `caddy`: serves `https://${APP_DOMAIN}`, ports 80/443 (open them in UFW).

**Note:** a temporary `docker-compose.yml`, `.env` and test scripts already exist in `/opt/homiely-insights` on the server, with Postgres running. When deploying, move them aside, clone the repo into that folder, and **reuse the existing `.env` values** (especially `POSTGRES_PASSWORD`). Keep the Compose project name `homiely-insights` so the existing database volume is kept.

**DNS:** an A record `inventory` → VPS IP, added in Hostinger DNS.

**Deploy / update:**
```
cd /opt/homiely-insights
git pull
docker compose up -d --build
docker compose exec web alembic upgrade head
```
The server uses a **read-only GitHub deploy key**.

**Backups:** `scripts/backup.sh` runs nightly from cron: `pg_dump` → `/opt/backups`, keeping 14 days.

## 11. Version control

- Private GitHub repo `homiely-insights`.
- `main` = stable, deployed to the server. `dev` = work in progress.
- Small, clear commits. Merge `dev` → `main` only when a milestone works locally.
- Tag each release (`v0.1.0`, `v0.2.0`, …) and update `CHANGELOG.md`.
- Never commit `.env`, credentials, database dumps or downloaded Amazon reports.

## 12. Milestones

**v0.1: Foundation and inventory sync**
- Repo skeleton, Docker Compose, config, Alembic migrations for all tables.
- Worker with `sync_inventory` for UK + FR.
- `scripts/create_user.py`.
- Done when: running locally, the worker fills `skus` and `inventory_snapshots` with real data.

**v0.2: Web app basics**
- Login, Overview, Product, SKU pages showing current stock.
- `ENABLED_MARKETPLACES` (UK only for now).
- `sync_listings` (every SKU, with listing status) and catalog parents; products created automatically from parent ASINs.
- Settings: rename / edit / merge products.
- Caddy + HTTPS deployment on the VPS.
- Done when: the user logs in at `https://inventory.homiely.com` on phone and desktop and sees live stock per product and SKU.

**v0.3: Storage and shipments**
- Storage page (counts, adjustments, send to Amazon).
- Shipments page (create, list, mark arrived).
- Done when: stock totals include storage and on-the-way units.

**v0.4: Sales and forecasting**
- `sync_sales` + one-off `backfill_sales`.
- 7/30/90-day sales, velocity, days of cover, run-out dates, statuses, top-up and reorder suggestions, SKU sales chart.
- Done when: every SKU shows a status and a suggested order quantity, and the forecast tests pass.

**Later (not now):**
- Revenue / growth comparisons (week, month, 3 months; per SKU, product, marketplace).
- Landed costs read from the Google Drive "Live Products" sheets (Cost tab) and profit per SKU.
- Weekly email report with recommendations generated by the Claude API.
- Amazon Ads API data.
- Optional MCP connector so the owner can ask Claude questions about the data.

## 13. Working rules for Claude Code

- Work on the `dev` branch. Build one milestone at a time and stop for review at the end of each.
- Keep it simple: no extra frameworks or services beyond section 3 without asking.
- Explain any command the user needs to run in plain English. The user is not a developer.
- Write tests for `services/forecast.py` and the storage ledger maths.
- Ask before deleting files, changing the database schema of a released version, or doing anything on the server.
