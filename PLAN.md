# Homiely Insights — Project Plan

This file is the brief for building **homiely-insights**. Read it fully before writing code. If something here is unclear or seems wrong, ask before deviating from it.

## 1. What this is

A private, internal web app for **Homiely** (Shopping Centre Limited, UK), an Amazon FBA seller of home and kitchen products. It replaces manual Seller Central checking with one simple screen showing stock, sales and when to reorder.

- **Users:** the owner, plus possibly a few staff later. Non-technical, so the UI must be simple, clear and work well on a phone.
- **Marketplaces:** Amazon **UK** and **France** only (for now).
- **Products:** around 10 live products, most with several variations (SKUs).
- **Phase 1 focus:** inventory management. Sales analytics, profit and AI reports come later (see section 12).

## 2. Business rules to know

- Stock comes from suppliers in China. **Average lead time is ~60 days** from shipping to arriving at Amazon. For now this is a fixed default in code (60 days, one value for all SKUs); it may become editable again later.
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
| Auth | Session cookie login, passwords hashed with argon2, three roles (section 6) |
| Email | SMTP with Python's built-in `smtplib` (settings in `.env`) |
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
    auth.py            # login, sessions, roles check, forgot / set password
    templating.py      # Jinja2 setup, flash messages, shared template helpers
    routes/            # overview, stock, products, skus, orders, suppliers,
                       # coming_soon (shipments), settings, users, notifications, logo
    services/
      forecast.py      # all forecasting / reorder maths, incl. seasonality (pure functions, unit-tested)
      sales.py         # sales totals and forecast inputs read from the database
      orders.py        # PO numbers, order line / split checks, stages and permissions, production units, attachments
      shipments.py     # shipment numbers, what's left to ship, receiving, Transit and Storage
      asana.py         # the "Source: …" task for a new order (create, complete)
      agreement.py     # the Supplier Agreement (EXW / FOB): checklist, data, PDF (templates/supplier_agreement.html) and Word
      stock.py         # stock levels and the shared-barcode rule
      skus.py          # which SKUs are shown
      accounts.py      # roles and permissions, invites, set-password links, reset requests
      email.py         # sending email over SMTP
      ratelimit.py     # login / forgot-password rate limits
      logo.py          # the uploaded logo
      amazon.py        # SP-API client wrapper
    templates/         # Jinja2 templates (email/ holds the email templates; _icons.html the Lucide icons)
    static/            # picker.js (the searchable SKU picker with pictures)
  worker/
    main.py            # APScheduler entry point
    jobs.py            # sync_listings, sync_inventory, sync_sales, backfill_sales
  migrations/          # Alembic
  scripts/
    create_user.py     # create/reset a login
    set_role.py        # change a user's role
    check_sku_image.py # explain where a SKU's picture comes from (read-only)
    lib.sh             # shared helpers for the server scripts (environments, retention)
    backup.sh          # back up an environment: pg_dump + uploads, off-site with rclone
    restore.sh         # restore a backup into an environment (production needs a flag)
    refresh_from_prod.sh  # production's latest backup into dev / staging, then sanitize
    deploy.sh          # deploy a ref: backup, checkout, build, migrate, health, rollback
    sanitize_copy.py   # mail-block every account, unlink Asana tasks (never in prod)
    backup_alert.py    # email the super admins about a failed backup
  docs/
    GUIDE.md           # plain-English guide and runbook for the owner
  tests/
  deploy/edge/         # the edge proxy: Caddy for every environment (/opt/homiely-edge)
  .github/             # CI (tests, migrations, security) and Dependabot
  Caddyfile            # the old built-in Caddy's settings (until the edge proxy; then deleted)
  docker-compose.yml   # one file for every environment (project name, volumes from .env)
  docker-compose.dev.yml  # dev: memory limits, a small Postgres
  Dockerfile
  .env.example         # every production variable, with blank values (.env.dev.example: dev)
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
- **Stock status:** `LEAD_TIME_DAYS` (default 60) and `TARGET_COVER_DAYS` (default 90), see section 8. Optional: the defaults are right unless the supply chain changes.
- **Email:** `SMTP_HOST`, `SMTP_PORT` (587 = STARTTLS, 465 = SSL), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (e.g. `Homiely <no-reply@homiely.com>`), and `APP_BASE_URL` (e.g. `https://inventory.homiely.com`, used to build links in emails). If `SMTP_HOST` or `SMTP_FROM` is blank, nothing is emailed: invite and reset links are shown on screen to the person who created them, so nothing is blocked.
- **Asana** (optional): `ASANA_PAT` (a personal access token), `ASANA_WORKSPACE_GID`, `ASANA_PROJECT_GID`. Blank = no Asana tasks (orders still work, with a warning and Retry Asana).
- `UPLOAD_DIR` (optional, default `/data/uploads`): where uploaded files (the logo, order attachments under `orders/<order id>/`) are stored. In Docker this is the `uploads` volume, so they survive rebuilds and are **never in git**.
- SP-API region: **Europe** (`https://sellingpartnerapi-eu.amazon.com`). One refresh token covers UK and FR.
- Marketplace IDs: **UK `A1F83G8C2ARO7P`** (GBP), **FR `A13V1IB3VIYZZH`** (EUR).
- Never log or print credentials. Never hard-code them.

## 6. Data model

**Legacy inventory identity:** existing workflows continue to use Amazon/internal `skus`.
The marketplace-independent catalogue in section 14 adds families and sellable variants;
its identity rules supersede the former no-grouping policy without changing legacy stock maths.

**products**: id, name, slug, sku_prefix, source_asin, merged_into_id, lead_time_days, safety_days, target_cover_days, active, notes
- **Unused since v0.2.** The table and columns are kept in the database (not dropped) in case grouping comes back later. Nothing reads or writes them, and `skus.product_id` is no longer set.

**skus**: id, product_id (unused), seller_sku (unique), asin, fnsku, title, variant_label (e.g. "10m Roll – Twin Pack"), ean, pack_qty (default 1), active, listing_status, parent_asin, is_parent, catalog_checked_at, show_in_overview, image_url, gtin, gtin_type, archived, fulfillment_channel, colour, size
- `colour` / `size`: from the Catalog Items API attributes (`color`, `size`; UK values preferred), refreshed by the daily listings sync, pre-filling the order lines (for the Supplier Agreement); `material` the same way (`material`, `material_type`, `fabric_type`).
- `listing_status`: `active` / `inactive` from the listings report (`NULL` = not in the report, e.g. a SKU only seen in FBA inventory).
- `fulfillment_channel`: `FBA` / `FBM` from the listings report's `fulfillment-channel` column (`AMAZON_*` = FBA, `DEFAULT` = FBM; FBA wins if marketplaces differ), refreshed by the daily listings sync. Shown as a small tag on Products rows.
- `parent_asin`: the child's variation parent, from the Catalog Items API.
- **Parent ASINs never appear anywhere.** Their rows (from the listings report) have `is_parent = true` and are excluded from every list, count and stock total, and can't be ticked.
- **Which SKUs the app shows:** child SKUs in the listings report of an enabled marketplace (`listing_status` not `NULL`, `is_parent` false), active and inactive.
- `show_in_overview` (default false): ticked on the Products tab ("Show in Stock"); only ticked SKUs appear on the **Stock** tab. (The column keeps its original name.)
- `gtin` / `gtin_type`: the product barcode from the Catalog Items API (UK identifiers): the GTIN if Amazon has one, otherwise the EAN, otherwise the UPC; `gtin_type` says which (shown as the label on the SKU page). Refreshed by the daily listings sync.
- `image_url`: the MAIN product image for the main marketplace (UK), about 200–500px wide, from the Catalog Items API. Refreshed by the daily listings sync. Pages fall back to a placeholder when it's missing or fails to load.

**Shared barcodes** (worked out from `skus`):
- **Stock pool** = (FNSKU, marketplace). Amazon holds stock against the FNSKU (barcode), and several seller SKUs can share one FNSKU (e.g. `BPB-2P-O` and `BPB-2P-O - Fr` both have FNSKU `B0FPGGGX47`). Amazon then reports the *same* stock under each of those SKUs. SKUs with different FNSKUs (e.g. `BPB-2P-R - Fr` with `X002OJ4FTP`) are separate stock. A SKU with no FNSKU is its own pool.

**forecast_settings**: lead_time_days, safety_days, target_cover_days, history_days, updated_at (single row, `id = 1`)
- **Unused since v0.2**, like `products`: kept in the database, not dropped. The forecast defaults now live in code (`services/forecast.py`): **lead time 60, safety stock 14, target cover 90, history window 180 days**, the same for every SKU. There is no Settings section for them.

**skus.archived** (default false): archived on the Products tab. Archived SKUs are hidden from Products (unless "Show archived" is on) and never appear on the Stock tab, even if ticked; unarchiving brings them back with their tick intact.

**Logo**: not in the database. The uploaded file is stored in the `uploads` Docker volume (`UPLOAD_DIR`), as `logo.png`, `logo.jpg` or `logo.webp`.

**inventory_snapshots**: id, sku_id, marketplace (UK/FR), captured_at, fulfillable, fc_processing, fc_transshipment, pending_customer_orders, inbound_working, inbound_shipped, inbound_receiving, unfulfillable
- Keep every snapshot for 7 days. After that, keep one per SKU per marketplace per day (the last of the day).
- The API returns every SKU for both UK and FR, so many snapshots are all zeros. They are stored as-is and hidden when displayed (see section 8).

**daily_sales**: sku_id, channel, marketplace, date, units, orders, revenue, currency. Unique on (sku_id, channel, marketplace, date).
- `channel`: where the sale happened: `amazon`, `ebay` or `tiktok` (existing rows are `amazon`). Only Amazon is synced so far; eBay and TikTok Shop will add their own rows later. **Totals, the forecast and the stock status use all channels combined**; the "Units sold" table shows each channel separately.
- `date` is the UK (Europe/London) day of the purchase. A day with no row means no sales.
- `revenue` is the sum of `item-price` as Amazon reports it: the **VAT-inclusive** order item price for UK orders, without shipping (pending orders may have no price yet, counted as 0). Used by the Overview's "Sales (£)" chart.

**storage_movements**: a ledger for the storage unit, never edited, only appended.
- id, sku_id, created_at, created_by, type, quantity, note
- types: `count` (sets the absolute quantity), `adjust` (+/-), `sent_to_amazon` (-, with destination UK/FR), `received` (+, from a China shipment)
- Current storage quantity = latest `count` + sum of all other movements after it. Shown as **Storage** on the Stock tab and counted in the pipeline.
- `order_id` (since migration 0012): for a DDP order, the order whose completion added the units.
- `shipment_id` (since migration 0010): for `received` movements, the shipment that delivered the units. Receiving a **Private UK** shipment adds one `received` movement per SKU (the units that actually arrived).

**suppliers**: id, type (`goods` = goods supplier, `forwarder` = freight forwarder), name (required), company, address, city, country, contact_person, email, phone (phone or WeChat), website (website or Alibaba link, must start with http(s)://), notes, active, created_at; default_currency and default_production_days are left over and unused since v0.3 (orders start in USD; the expected ready date is typed on the order)
- One master list. Every role can view, add and edit suppliers; super admins and admins can deactivate them; only super admins can **delete** one, and only if no order (as its supplier) or shipment (as its forwarder) uses it, otherwise the app says to deactivate it instead. Deactivated suppliers can't be chosen for new orders.

**tags** (migration 0021): id, name (unique, up to 100 characters, matched ignoring case and extra spaces), colour (one of `TAG_COLOURS`: slate, red, orange, amber, green, emerald, teal, sky, blue, indigo, violet, pink; default emerald), created_at. **tag_links**: tag_id (cascade on delete), entity_type, entity_id (primary key: all three; index on entity_type + entity_id); no foreign key to the tagged thing, so anything can be tagged: `TAGGABLE` lists the types (`supplier` now, for goods suppliers and freight forwarders; SKUs, orders… later); deleting a supplier removes its links. `Supplier.tags` is a read-only relationship; tags are set with `services/tags.py` (`set_tags`, `find_or_create`, `create_tag`, `update_tag`, `delete_tag`, `usage`). Everyone who can edit suppliers creates and edits tags (`edit_tags`: name and colour) and tags things; only super admins delete one (`delete_tags`), which takes it off everything and keeps the things. Changes are logged in each tagged thing's `activities` (`supplier_id` for suppliers): "Tags: A, B → A, C", "Tag X: renamed X → Y, colour Emerald → Amber", "Tag removed: X (the tag was deleted)". Migration 0021 copied **supplier_tags** / **supplier_tag_links** (0018, goods suppliers only) across with the same ids; those tables are left unused until a later release drops them (expand, then contract).

**Supplier Agreement data** (migration 0023): suppliers.registration_number (USCC, 18 characters expected: a warning, not a block), representative_name, representative_title; purchase_orders.forwarder_id (a Freight forwarder supplier; EXW with free delivery only), port_of_loading (FOB only), lead_time_days (pre-filled on the form from expected ready − order date), domestic_delivery_days ("2-3"), balance_terms (`before_shipment` / `against_bl` / `on_delivery`), sample_cost (None = N/A; part of `fees_total`, so of the order total, deposit and balance); purchase_order_lines.product_name, material, colour, size (pre-filled from the SKU; skus.material comes from the catalog's material attribute). **agreement_terms**: version (unique), clauses (JSON: pricing, shipping_exw, shipping_fob, quality, defects, disputes, amendments, governing_law, carton_rules; one bullet per line), created_by, created_at; the newest is used, version 0 = the defaults in `services/agreement.py`.

**amazon_returns** (migration 0022): id, marketplace (UK / FR), channel (`fba` / `fbm`), return_date (local day), sku_id (our SKU: same seller SKU, else one with the same ASIN; null if neither), seller_sku, asin, quantity, reason (FBA code or FBM text; `returns.reason_label` makes it plain English), disposition (FBA only: SELLABLE, DEFECTIVE, CUSTOMER_DAMAGED…), status, comment (the customer's words), synced_at. No buyer data: no name, address or order number (the parsers ignore those columns).

**purchase_orders**: id, po_number (unique, `PO-YYYY-NNN`), year, seq (unique per year), supplier_id, order_date, currency, status, assignee_id, target_date, asana_task_gid, asana_task_url, asana_error, asana_pending (JSON list of comments not yet sent), incoterm (`EXW` / `FOB` / `DDP`), free_delivery_to_forwarder (EXW only), customisation, ddp_dispatch_date, ddp_eta, deposit_type (`percent` / `amount`), deposit_value, deposit_paid_date, balance_paid_date, labelling_fee, platform_fee (both default 0), platform_fee_type (`amount` / `percent` of the goods total), ready_at (when marked Ready for shipment), is_test, test_reason (super admin "Override for testing"), expected_ready_date, notes, packaging_notes, label_notes, created_by, created_at, updated_at
- **PO numbers** are given automatically as soon as a new order is saved: the current year and the next number in that year (`PO-2026-001`, `PO-2026-002`, …; a new year starts again at 001). They never change.
- **Statuses**: `finding_supplier` → `in_production` → `ready_for_shipment` ("Ready for shipment") → `completed`, plus `cancelled`. Migration 0013 renamed `shipped` to `ready_for_shipment` (orders and their activity entries); migration 0011 turned Draft into Finding supplier; migration 0010 moved Confirmed / Ready / Partly shipped → In production and Closed → Completed.
  - Statuses **only** change through these actions, each confirmed in the browser and logged in the activity log (who, when). Nothing changes a status automatically.
  - **New order** (any user) → Finding supplier.
  - **Move to production**, then **Submit order** (any user, any order) → In production.
  - **Mark ready for shipment** (any user; In production) → Ready for shipment. Shipments can then be created.
  - **Mark as completed** (any user; Ready for shipment) → Completed, only when every SKU's ordered units are accounted for (`services/completion.py`): on shipment legs (EXW / FOB) or delivery destinations (DDP), every one of them received. Otherwise the button is disabled and the order page lists what's missing with links to fix it ("BPB-2P-R: 100 units not on any shipment · Create shipment", "SH-2026-003 → Amazon UK not yet received"); Change status to Completed follows the same rule (or the testing override).
  - **Complete with shortfall** (super admins and admins; Ready for shipment): for a genuine short delivery, with a reason (10+ characters). The units never put on a shipment / destination and those on ones not received are recorded per SKU (`shortfall` JSON, `shortfall_reason`, migration 0016), shown on the order page and in the activity log and the Asana comment, and the order completes. Shipments of completed orders don't count as Transit, so those units drop out of Production and Transit.
  - **Cancel** (admins and super admins; Finding supplier or In production, no shipments) → Cancelled.
  - **Change status** (admins and super admins), confirmed in a window showing the current and new status and logged; all the order's data is kept. Admins only forwards (or to Cancelled); super admins any way, backwards too (e.g. Completed → Ready for shipment → In production → Finding supplier) or reopening a cancelled order.
  - **Forward moves are checked like the normal actions** (each stage passed on the way): In production needs what the production form needs (supplier, order date, currency, incoterm, a unit price on every line; for DDP its delivery destinations with FBA IDs), so from Finding supplier it opens that form and says what's missing; Ready for shipment also needs a DDP order's dispatch date and ETA (it opens that window); Cancelled needs no live shipments. Backwards moves aren't checked.
  - **Override for testing** (super admins only): tick it and write a justification (10+ characters) to move without the checks. The order becomes a **test order** (`is_test`, the reason in `test_reason` and the activity log; a TEST badge on the order and the list). Test orders are left out of every stock figure: Production, Transit, Storage (units received on their shipments or DDP destinations), open orders and shipments on SKU pages, and so the pipeline, stock status, forecasts' cover and the Overview. Every page copes with their missing details; the agreement needs a supplier, order date and currency.
  - **Delete order** (super admins only, any status): a window lists what goes (the order, its shipments, attachments and Asana task) and needs the PO number typed in. The Asana task is deleted through the API (if that fails, the order is still deleted and the warning gives the task's link). Its shipments are deleted, and any units its received Private UK shipments (or a DDP completion) added to storage are taken back out with reversing ledger entries, so stock stays right.
  - An order can't have fewer units of a SKU than are already on its shipments; one with shipments can't be cancelled (cancel the shipments first).
  - In production / Ready for shipment orders with units on shipments show "120 / 300 on shipments".
  - **After Submit** the commercial terms are agreed: unit prices, fees, currency, supplier, incoterm, deposit and payment dates can only be changed by admins and super admins (read-only for inventory managers, who also can't add or remove SKUs then; the server keeps the saved values whatever is posted).
- **Stage 1 (Finding supplier)** needs only the lines (SKU and units, no prices), the **assignee** (an active user who can log in) and optionally a target unit price, target date and notes. Supplier, order date, currency and unit prices are empty until Stage 2.
- **Stage 2 (Move to production)** needs a supplier (active goods supplier), order date, currency (USD unless changed), an **incoterm** and a unit price on every line; it also takes free delivery to our forwarder (EXW only), customisation (logo, inserts, packaging), fees, payments, packing details, DDP delivery destinations, the planned split, notes, packaging notes, label notes and attachments.
- **Packaging and label notes** are pre-filled on the Move to production form (`services/labels.py`): the standard export carton text, and "Please stick the correct barcode on every individual unit:" followed by one line per SKU (SKU · short title · colour / size · barcode). The barcode is the **FNSKU** when it differs from the ASIN, otherwise the GTIN / EAN (labelled with its type), or "barcode: ask us". The label notes follow the lines in the browser until the user edits the box.
- **Fees** (Payments, rarely used): a **labelling fee** (an amount) and a **platform fee** (e.g. Alibaba), in the order currency, default 0. The platform fee is a fixed amount or a % of the goods total (a toggle next to it; % up to 100), with the amount it comes to shown beside it. Order total = goods total + labelling fee + platform fee amount; the deposit (%) and balance are worked out on the full total, and a deposit amount can't exceed it. Shown on the form (with a breakdown), the order page and the agreement, each fee only when above 0. Changes are logged.
- **DDP delivery destinations** (`ddp_destinations`, `services/ddp.py`): a DDP order lists at least one; each has a destination type, a full address with a postcode (UK, or a 5-digit French one for Amazon FR; Private UK pre-filled from the company profile), for Amazon a required **FBA shipment ID** (and the fulfilment centre from the lookup), and units per SKU (at least one; together not more than the order has of each SKU). The form pre-fills one per destination in the planned split and follows the split until a row is edited. Anyone who can work orders edits them, also after Submit; received ones can't change, and an order with a received destination can't stop being DDP. Shown on the order page (with **Mark received** per destination once ready for shipment) and in the agreement; dropped if the incoterm changes from DDP.
- **Incoterms:** EXW (we collect from the supplier and arrange freight), FOB (the supplier delivers to the China port and we arrange freight) and DDP (the supplier delivers to our destination with duties paid). EXW and FOB orders use shipments as normal. **DDP** orders have no shipments: Create shipment is hidden and the server refuses them; Mark ready for shipment asks for the dispatch date and ETA; their units then count as **Transit** until received, the same way as shipment legs: all the order's units, less those on delivery destinations already received or that Amazon already counts as inbound (the destination's FBA ID is checked with each inventory sync). **Mark received** on a destination records the units that arrived (shortfall noted); for Private UK they go into storage through the ledger (`received` movements with `order_id`). The order page suggests **Mark as completed** when every destination is received. Completing (or moving back from Completed) doesn't change storage.
- **Asana:** when an order is created, the app makes a task in the project `ASANA_PROJECT_GID`, assigned to the Asana user with the assignee's email (unassigned, with a note, if there's none): name "Source: PO-2026-004 – BPB-2P-R × 200" (every SKU when there are several), description with the SKUs, units, targets, notes and a link to the order, and the target date as its due date. The task URL is stored and shown as **Open in Asana**. **One task for the whole order** (`services/asana.py`): it's ticked off and moved to the project's Done section (`ASANA_DONE_SECTION`, else a section named "Done" or "Completed", ignoring case) only when `asana.task_done(order)`: status Completed and every unit accounted for (`completion_problems` empty) or a recorded shortfall; never at an earlier step, for a cancelled order or a test override to Completed (re-opened if a super admin moves the order back; other statuses move to the section named like the status), and the app comments on it at each stage: submitted (supplier, incoterm, lines with units and prices, fees, total, expected ready date, link), ready for shipment (DDP: dispatch and ETA), each shipment created or changed (number, mode, vessel, dispatch date, and per destination the address, FBA ID, units per SKU, cartons, tracking and ETA), each shipment destination or DDP delivery received (units and shortfall), cancelled or deleted shipments, status changes, and completed (a summary). Each update also rewrites the task description with an up-to-date **Shipments** (DDP: **Deliveries**) section, and moves the task to the project section whose name matches the order's status (case and spaces ignored), if the project has one. Asana never blocks an order: if it isn't configured or a call fails, the problem is stored in `asana_error` and logged, comments that didn't go are kept in `asana_pending`, and the order page shows a warning with **Retry Asana** (makes the task if missing, sends what's waiting, brings the task up to date). Migration 0014 re-opens the tasks the old Submit ticked off, for orders in production or ready for shipment (`scripts/reopen_asana_tasks.py` does it again by hand).
- **Payment dates:** the deposit paid date can't be before the order date; the balance paid date can't be before the order date or the deposit paid date. Checked in the browser and on the server.
- Deposit: a % of the order total or a fixed amount (not more than 100% / the total). Balance = order total − deposit (worked out, not stored).
- `expected_ready_date` is typed on the order (optional; "to be confirmed" on the agreement).

**purchase_order_lines**: id, order_id, position, sku_id, units (> 0), unit_price (empty until Stage 2), units_per_carton, carton_length_cm, carton_width_cm, carton_height_cm, carton_weight_kg, split_amazon_uk, split_amazon_fr, split_private_uk, target_unit_price (USD, from the New order form), shipped_units (kept in step with the order's non-cancelled shipments)
- Order lines can only use active, non-archived listed SKUs (lines already on an order stay valid).
- The **planned split** (Amazon UK / Amazon FR / Private UK) is optional and can't add up to more than the line's units; the rest is shown as unallocated.
- Remaining = units − shipped.

**form_submissions** (migration 0015): token (primary key), purpose, user_id, result, created_at. One-time form tokens already used (`services/idempotency.py`): every form that creates or changes something (new order, Move to production, edits, attachments, DDP receiving, shipments and receiving, adding and editing suppliers, user invites) carries a hidden `form_token`, new each time the page is drawn. The first successful submission records it with where it went; a repeat (double click, resent request) gets that result back (with "That form was sent twice; it was only saved once.") instead of making a second record. A submission that fails a check is rolled back with its token, so the corrected form can be sent again. In the browser, buttons are disabled with a spinner after the first click. `scripts/find_duplicate_orders.py` lists orders that look like double-clicked duplicates (same creator, same lines, within 10 minutes); it changes nothing.

**Dates** are DD/MM/YYYY everywhere: shown that way on every page, in the agreement and in Asana comments, and typed that way in every date field (a text box with the DD/MM/YYYY placeholder and no hint lines under it; `services/dates.py` also accepts YYYY-MM-DD), with clear messages for anything else. Every date box has a calendar button at its right edge that opens flatpickr (self-hosted under `app/static/vendor/flatpickr/`, MIT; d/m/Y, weeks from Monday, the same calendar on phones, typing still allowed). **Live checks** (base.html `homielyCheck`): page scripts flag broken rules with `setCustomValidity` as you type or pick (dates below, DDP and leg units over the limit); a short red message shows under the field and the form's save button is disabled until it's fixed; the server checks everything again. Rules: payment dates not before the order date (balance not before the deposit); the expected ready date not before the order date nor the day the order was created; a shipment's dispatch date not before the day the order was marked Ready for shipment; each leg's ETA not before the dispatch date.

**activities** (migration 0013, replacing `purchase_order_history` and `shipment_history`, whose rows were copied in): id, order_id (cascade), shipment_id (set to NULL if the shipment is deleted), kind (`created`, `status`, `change`, `asana`, `shipment`, `attachment`, `storage`), message (readable, e.g. "Currency: USD → CNY"), from_status, to_status (status changes), user_id, user_name (kept if the user is deleted; "Automatic" for the system), created_at.
- The activity log of an order and its shipments: creation, status changes, every changed field as old → new (`services/activity.py` compares labelled snapshots before and after a save; an added or removed line is one entry), Asana task created / completed / deleted or failed, shipments created, changed, received, cancelled or deleted, leg status changes, attachments added or removed, DDP storage in / out. Shown as a timeline, newest first, the latest 8 with **Show all**. A shipment's entries show on both the shipment and its order.

**purchase_order_attachments**: id, order_id, filename (as uploaded), stored_name (random), content_type, size_bytes, uploaded_by, created_at
- PDF, JPG or PNG only (checked by the file's real contents), up to 10 MB each. The files live in the `uploads` volume under `orders/<order id>/`, never in git or the database. Every role can open and add them; only admins and super admins can remove them.

**shipments** (replaced in migration 0010; destinations moved into legs in 0013): id, shipment_number (unique, `SH-YYYY-NNN`, by dispatch year, or the current year without a dispatch date), year, seq, order_id (one purchase order per shipment; never a DDP order), forwarder_id (a Freight forwarder supplier), forwarder_ref (e.g. J10080025), transport_mode (`sea` / `air` / `rail` / `truck`), vessel, voyage, dispatch_date (not before the day the order was marked Ready for shipment, `ready_at`), eta (kept as the earliest leg's ETA, for sorting; there's no shipment-wide ETA field), notes, status, created_by, created_at, updated_at
- **Status** is worked out from the legs: the earliest leg status (`booked` → `in_transit` → `delivered` → `received`), or `cancelled` (only while no leg is received). Lists show "2 of 3 received" while some legs are received.
- Totals (units, cartons, weight, CBM, received) are the sums of its legs.

**shipment_legs** (migration 0013; every older shipment became one leg): id, shipment_id (cascade), position, destination (`amazon_uk` / `amazon_fr` / `private_uk`), address (full, with postcode; required for Private UK, pre-filled from the company profile), fc_code (Amazon fulfilment centre, e.g. BHX4), fba_shipment_id (Amazon legs only and **required** for them since v0.3: starts with FBA, e.g. FBA15K2X9QZ1; older legs without one show "FBA ID missing" and can't be saved again until it's added), amazon_status, amazon_checked_at, courier (`dpd`, `ups`, `dhl`, `fedex`, `royal_mail`, `evri`, `other`), eta (required for each leg since 0015; never before dispatch; new legs start at dispatch + 60 days), status, received_at
- **Statuses:** `booked` → `in_transit` → `delivered` → `received`. Received only comes from **Mark received** on that leg; a received leg can't change.
- `amazon_status`: Amazon's own status for the leg's FBA shipment (Fulfillment Inbound API, `getShipments`), refreshed after each inventory sync, which also fills `fc_code`. The FBA lookup on the form asks the same API: it gives the FC code (not the address), and the app fills in the address last used for that FC, if any.
- The new-shipment form starts with one leg per destination in the order's planned split, contents from what's left of the plan.

**ddp_destinations** (migration 0014; existing DDP orders got one per destination in their split, or with an address): id, order_id (cascade), position, destination, address, fc_code, fba_shipment_id (Amazon, required), amazon_status, amazon_checked_at, received_at. **ddp_destination_lines**: id, destination_id (cascade), position, sku_id, units (> 0), received_units.

**shipment_carton_groups** (migration 0013): id, leg_id (cascade), position, cartons (> 0), length_cm, width_cm, height_cm, weight_kg (**per carton**). A leg can have several carton sizes; CBM = L × W × H × cartons ÷ 1,000,000. Totals per leg and per shipment. Pre-filled from the order lines' packing details (lines with the same carton size and weight share a group).

**shipment_lines**: id, shipment_id, leg_id, position, sku_id, units (> 0), received_units (set when the leg is received)
- Across all legs (and all the order's other non-cancelled shipments), a SKU can't ship more than the order has.

**shipment_tracking**: id, leg_id (shipment_id kept, now optional), position, number. One row per courier tracking number (pasted one per line or separated by spaces; letters, digits and dashes).

**users**: id, name, email (unique, stored lower-case), password_hash (`NULL` until an invited user sets one), role, is_active, mail_blocked (migration 0019: set on every account in a dev / staging copy of production; email for it only ever goes to `MAIL_REDIRECT_TO`), session_version, created_at
- **Roles** (`ROLES`; migration 0020 added `read_only`): `super_admin` (everything), `admin` (everything except creating, changing or disabling super admins, or making anyone super admin), `inventory_manager` (runs the whole process on any order: create, Move to production and Submit, Mark ready for shipment, create and edit shipments, mark legs received, Mark as completed, edit orders and attach files; add and edit suppliers. Can't change an order's commercial terms once it's submitted, cancel or delete orders or shipments, change status, remove attachments, deactivate or delete suppliers, tick "Show in Stock", archive/unarchive or open Settings). Admins can't move a status backwards or delete anything; super admins alone can move a status backwards, delete orders, shipments and suppliers, and edit the company profile. The permission table is `PERMISSIONS` in `services/accounts.py`. Controls are hidden for roles that can't use them **and** refused by the server. `read_only` (migration 0020) views Overview, Stock, Shipments, Orders, Returns, Products, Suppliers and Tags (and SKU, order and shipment pages): it's only in the view permissions (`products`, `view_suppliers`, `tags`), action controls are hidden, and `auth.current_user` refuses any request but GET / HEAD from it (403) whatever the route; read-only accounts can't be an order's assignee. Super admins change anyone's role (other super admins too); nobody changes their own, and there's always an active super admin. Accounts that existed before roles became super admins.
- **Status** (worked out): `invited` (no password yet), `active`, `disabled` (`is_active` false).
- Safety rules: nobody can change their own role, disable or delete themselves, and there is always at least one active super admin (which also means the last super admin can't be deleted). Admins can't rename, change, disable or delete super admins.
- **Delete** permanently removes the user, their set-password links and their notifications (after a confirmation: "Delete [name]? This can't be undone."). Use Disable to keep the account but block logins.
- `session_version` goes up when a password is set or an account is disabled, which logs out every existing session of that user.
- Command line: `scripts/create_user.py` (first account, or recovery; super admin by default) and `scripts/set_role.py` (change a role).

**user_tokens**: id, user_id, purpose (`invite` / `reset`), token_hash, created_at, expires_at, used_at
- Single-use set-password links. Only a SHA-256 **hash** of the token is stored; the token itself only appears in the link. Invites expire after **72 hours**, resets after **24 hours**. Issuing a new link, using one, or disabling the account ends any other open link of that user.

**notifications**: id, recipient_id, kind (`password_reset_request`), subject_user_id, created_at, read_at, resolved_at
- One row per recipient (each super admin), for the bell's unread count. Opening the notifications page marks them read; approving the reset marks the request resolved for everyone.

**Password reset flow:** "Forgot password" on the login page → the user enters their email → **always the same neutral message**, whether or not the email exists (emails to super admins are sent after the reply, so the timing doesn't give it away either) → for a real, active account, every super admin gets a notification (the bell) and an email → a super admin presses **Reset** → the user is emailed a single-use set-password link (24 hours) → after setting the password they get a confirmation email.

**Invite flow:** Settings → Users → name, email, role → **Invite** → the person is emailed a single-use set-password link (72 hours). Each user's gear menu offers rename, change role, resend invite (the old link stops working), disable/enable and delete.

**Rate limits** (in memory, per web process): failed logins, 10 per IP address and 5 per email per 15 minutes; forgot-password requests, 5 per IP address and 3 per email per hour (beyond the per-email limit the same neutral message is shown but nothing happens).

**sync_runs**: id, job, started_at, finished_at, status, rows, error. Shown on the settings page so the user can see the last successful sync.

## 7. Data sync (worker)

All jobs work only on the marketplaces in `ENABLED_MARKETPLACES` (UK for now). The worker runs one job at a time.

**sync_listings**: daily at 05:00 UK time, plus once when the worker starts
- Report `GET_MERCHANT_LISTINGS_ALL_DATA` per enabled marketplace, so **every SKU exists in `skus`**, even one that has never had FBA stock.
- Store each SKU's title, ASIN, listing status (`active` if active in any enabled marketplace, otherwise `inactive`) and fulfilment channel (`FBA` / `FBM`, see `skus.fulfillment_channel`).
- **The listings report is the only source that can change a SKU's ASIN.** The inventory and orders syncs only fill the ASIN in when a SKU has none, so they can never move a SKU onto another product's ASIN (and picture).
- Then refresh the catalog for all ASINs (below).

**sync_inventory**: every 2 hours, plus once when the worker starts
- SP-API FBA Inventory `getInventorySummaries`, `details=true`, granularity `Marketplace`, per enabled marketplace. Handle `nextToken` pagination.
- Upsert unknown SKUs into `skus`, then write a snapshot row.
- Then refresh the catalog for ASINs not yet checked.
- **Returns** (`sync_returns`, daily at 06:30 where syncs are scheduled; `backfill_returns [months]` by hand, default 12, 30-day chunks a minute apart): for each of `RETURNS_MARKETPLACES` (default UK,FR, independent of `ENABLED_MARKETPLACES`) the reports `GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA` and `GET_FLAT_FILE_RETURNS_DATA_BY_RETURN_DATE` for the last 45 days (`services/returns.py` parses them: tab or comma separated, dates as local days). Each run replaces that marketplace's and channel's rows in the period. An FBM report that ends FATAL (no FBM listings) is skipped; other failures fail the job after the rest is stored.
- Then the **Amazon shipments check** (`sync_fba_shipments`, also after every inventory sync): Fulfillment Inbound **2024-03-20** `listInboundPlans` (ACTIVE and SHIPPED, newest first, back 90 days) → `getInboundPlan` (its shipments) → `getShipment` (name, status, destination FC, `shipmentConfirmationId` = the FBA shipment ID, `trackingDetails`), plus **v0** `getShipmentItemsByShipmentId` for units shipped / received; if 2024-03-20 fails, **v0** `getShipments` by status (no tracking then). Cached in `amazon_inbound_shipments` (fba_id, marketplace, name, fc_code, status, tracking_kind, has_tracking, units_shipped, units_received, plan_id, source, updated_at, checked_at; migration 0017), replaced per marketplace; a marketplace that fails keeps its last list. Errors never fail the inventory sync.
- Then the **FBA inbound check**: for shipment legs to Amazon UK / FR that are Booked, In transit or Delivered and have an FBA shipment ID (and DDP Amazon delivery destinations not yet received), ask the Fulfillment Inbound API (v0 `getShipments`, up to 50 IDs per call; needs the **Amazon Fulfillment** role) for Amazon's status and store it. It's shown on the shipment page (Amazon legs never count as Transit either way). Errors (e.g. a missing role) are logged and never fail the inventory sync. Also runnable by hand: `python -m worker.jobs sync_inbound`.

**Catalog refresh** (runs at the end of both jobs)
- Catalog Items API **2022-04-01** `searchCatalogItems`, `includedData=relationships,summaries,images,identifiers,attributes`, up to 20 ASINs per call, first enabled marketplace.
- Record each child's `parent_asin` and flag parent ASINs (`is_parent`), so parents never appear. No products are created.
- Store the GTIN (else EAN, else UPC) in `skus.gtin` / `gtin_type`, and the colour and size (`includedData` also has `attributes`) in `skus.colour` / `size`.
- Store the MAIN image of the **SKU's own (child) ASIN** for that marketplace in `skus.image_url`: the largest one 200–500px wide; if none, the smallest wider one; otherwise the largest available. Never the parent's image, never another marketplace's. If the catalog has no UK MAIN image for the ASIN, the stored picture is **cleared** (the app shows a placeholder), so an old or wrong picture never lingers.
- To see where a SKU's picture comes from: `python -m scripts.check_sku_image SELLER-SKU` (read-only). It shows the ASIN, FNSKU, parent, other SKUs sharing them, the stored picture and Amazon's live UK images for the ASIN, and says whether the app or Amazon's catalog is at fault.

**sync_sales**: every 3 hours (00:00, 03:00 … 21:00 UK time; daily at 06:00 before v0.5.0), covering the last 3 days (orders update after the fact). eBay (when EBAY_SYNC_ENABLED): sales at 06:15, 14:15 and 22:15, listings once a day
- Report `GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL` per enabled marketplace (UK), from midnight UK time 3 days ago until now.
- Leave out cancelled orders, cancelled order lines, lines with zero quantity, and orders from other sales channels (e.g. "Non-Amazon" multi-channel orders). Total units, distinct orders and revenue per SKU per UK day.
- **Replace** the **Amazon** rows of `daily_sales` for the days covered (other channels' rows are left alone) (delete, then insert), so a cancellation after the fact removes the sale. Unknown SKUs are added to `skus`.
- If Amazon says there's no data for the period (report `CANCELLED`), that's treated as no sales, not an error.

**backfill_sales**: manual command, `python -m worker.jobs backfill_sales [years]` (default and maximum **5 years**; about 1–2 hours for 5 years)
- Same report and rules, going back up to 5 years in 30-day chunks, **newest first**, with a 60-second pause between reports to stay inside Amazon's report rate limit.
- It stops early when Amazon refuses older dates (a "bad request" or a report that ends `FATAL`), or after **6 months in a row with no orders** (the history has run out). Other errors stop it with a failure in `sync_runs`.
- At the end it logs and prints **"Sales history now starts on <date>"**: how far back the data actually reached. The same date is shown in Settings → Amazon sync.
- Safe to run again: each chunk replaces its days. Run it while the worker is otherwise quiet (not around 06:00).

All jobs: retry with backoff on throttling (HTTP 429), log to `sync_runs`, and never crash the worker on a single failure.

Data handling rule: **store no buyer personal information** (names, addresses, emails). Only SKU-level quantities and amounts. The orders report contains some buyer details (e.g. ship city and postcode); it is processed in memory only, those columns are never read, and the report is never saved or logged.

## 8. Forecast and reorder logic (`services/forecast.py`)

Pure, unit-tested functions, worked out **per SKU** (no product-level figures); the database reads are in `services/sales.py`. Defaults, the same for every SKU and kept in code (no Settings section): **lead time 60 days, safety stock 14, target cover 90, history window 180 days**. Sales and forecasts use the main marketplace (the first in `ENABLED_MARKETPLACES`: UK).

**Daily sales rate (velocity)** per SKU, **all sales channels combined**: a weighted average over the **last 180 days** (the history window), not fixed 7/30/90-day averages.
```
Use complete days only: yesterday back to 180 days ago (today isn't over yet).
Split them into weeks, newest first (week 0 = the 7 days up to yesterday).
weekly_rate[w] = units sold in week w / in-stock days in week w
weight[w]      = 0.5 ^ (w / 4)        (half-life of 4 weeks: a week 4 weeks ago
                                        counts half as much as last week, 8 weeks ago a quarter)
velocity       = Σ weight[w] × weekly_rate[w]  /  Σ weight[w]   (over weeks that count)
```
- **Recent weeks count more**, so a SKU that's speeding up or slowing down is picked up quickly, while the older history still steadies the number.
- **Out-of-stock days are left out** once inventory history exists: a day counts as out of stock when the SKU's last snapshot of that UK day had fulfillable = 0. Days before inventory history began are never excluded. A week with no in-stock days doesn't count at all.
- **History starts** at the later of: the first day of sales data we hold (up to 5 years ago after `backfill_sales`) and the SKU's first sale. Days before that aren't counted as zero sales, so a new SKU isn't penalised for the months before it launched. A SKU that has never sold has a rate of 0.
- **Confidence (High / Medium / Low)**, shown as a badge next to every forecast. Four checks, 0–2 points each:
  | Check | 2 points | 1 point |
  |---|---|---|
  | Days of sales history counted | 90+ | 30+ |
  | Units sold in those days | 100+ | 20+ |
  | Steadiness: standard deviation ÷ average of weekly rates (weeks with 4+ in-stock days; needs 2+ weeks) | ≤ 0.5 | ≤ 1.0 |
  | Share of the window out of stock | ≤ 10% | ≤ 30% |

  Fewer than 30 days counted is always **Low**. Otherwise 7–8 points is **High**, 4–6 **Medium**, 0–3 **Low**.
- The same plain-English explanation of the forecast and confidence appears as an asterisk footnote on the Stock tab and in the SKU page's Forecast section.
- The 4-week half-life is a constant in code. It can become a setting later if needed.

**Forecast for N days** (per SKU) = **base rate × seasonal factor × N**, rounded to the nearest whole unit (halves round up). The base rate is the velocity above. The Stock tab shows N = 90 ("Forecast (90 days)"); the SKU page offers 7 days, 30 days, 3 months (90), 6 months (180) and 1 year (365).

**Seasonal factor** (`seasonal_factor()`, unit-tested): how much busier or quieter the next N days usually are than the 180 days before them.
```
for each past year k = 1 … 5 (52 weeks back each time, so weekdays line up):
  window      = the same N upcoming days, k years ago
  base period = the 180 days before that window
  factor[k]   = (units in window ÷ N) ÷ (units in base period ÷ 180)
  (a year only counts when sales history covers its whole base period
   and the base period sold at least 20 units)
seasonal factor = Σ weight[k] × factor[k] ÷ Σ weight[k],  weight[k] = 0.5 ^ (k − 1)
                  (last year counts fully, the year before half, and so on)
then capped to 0.5 – 2.5
```
- **No usable year** (under a year of history, or too few units): factor **1.0**, no seasonal adjustment.
- **Confidence** also looks at seasons: **High** drops to **Medium** when no past year could be compared (e.g. under a year of history) or when the factor had to be capped (an unusually extreme season).
- The SKU page's Forecast section shows the base rate, the same period last year (units), last year's daily average, the seasonal factor and the final forecast.
- Days left and the stock status still use the base rate (not seasonally adjusted) for now.

**Does stock cover the period?** (SKU page)
- Uses the SKU's current `amazon_stock` (below) and the **pool velocity**: the sum of the velocities of every SKU sharing its FNSKU, because they all sell from the same stock. That keeps the shared-barcode rule: the stock is counted once, against everything that sells from it.
- days of stock = amazon_stock / pool velocity. If that's at least N, the stock covers the period. If not, estimated run-out date = today + whole days of stock.
- Nothing selling (velocity 0): the stock always covers.

**Counting Amazon stock: shared barcodes** (`services/stock.py`, unit-tested)
- Use the latest snapshot of each SKU per **enabled** marketplace. Snapshots of disabled marketplaces and of parent ASINs are ignored everywhere.
- **Count each (FNSKU, marketplace) pool once.** Never add up SKUs that share an FNSKU, because they report the same units. If they disagree, use the newest snapshot (ties: lowest SKU id).
- Add up pools with different FNSKUs.
- Each SKU shows its own pool's stock. Any **total across several SKUs** is the sum of their *distinct* pools, so a shared FNSKU is counted once. (The Stock tab shows no totals: totals across different products aren't meaningful.)
- Display buckets: available = fulfillable; reserved = fc_processing + fc_transshipment + pending_customer_orders; inbound = inbound_working + inbound_shipped + inbound_receiving; unfulfillable.
- **Hide a marketplace row** if it has no available, reserved, inbound or unfulfillable stock there. Exception: on the Stock tab the main marketplace is always shown (zeros matter for a SKU you're watching).
- All later SKU-level maths in this section (velocity, cover, reorder) must apply the same rule: work per stock pool, never double-count a shared FNSKU.

**Amazon stock (per marketplace)**
```
amazon_stock = fulfillable + fc_processing + fc_transshipment + inbound_working + inbound_shipped + inbound_receiving
```
(Pending customer orders are already sold, so they are excluded.)

**Stock status: Option A, days of cover** (`stock_status()` in `services/forecast.py`, unit-tested). Two settings, with defaults in `app/config.py` (overridable in `.env`): **lead time `LEAD_TIME_DAYS` = 60** and **target cover `TARGET_COVER_DAYS` = 90**.
```
pipeline        = Amazon available + reserved + inbound + storage + transit + production
  inbound    = Amazon's own figure (inbound working + shipped + receiving) from the latest
               inventory snapshot, exactly as reported; no app action ever changes it
  storage    = the storage ledger quantity (Private UK receipts add to it)
  transit    = units on shipment legs to Private UK not yet received (shipments not
               cancelled), plus the Private UK delivery destinations of Ready for shipment
               DDP orders not yet received. Amazon UK / FR legs and destinations never
               count: once the FBA shipment exists Amazon reports them in Inbound
  production = units on In production and Ready for shipment orders not yet allocated to a
               shipment leg (DDP orders: while in production all units; once ready, units not
               on a delivery destination). Orders still finding a supplier count nowhere
  (test orders, and shipments of completed orders, count in none of these)
days left       = pipeline ÷ daily sales rate (the forecast's velocity above)
status          = 🔴 red     if days left < lead time (60)
                  🟠 orange  if days left < target cover (90)
                  🟢 green   otherwise
run-out date    = today + days left (whole days)
order-by date   = run-out date − lead time (60)
suggested order = daily rate × (lead time + target cover) − pipeline, at least 0, rounded up
```
- **No sales** in the history window (rate 0): green, shown as "no recent sales", no dates, suggested order 0.
- **Low-confidence** forecasts keep their colour but show a small "check manually" note.
- **Shared barcodes:** SKUs sharing an FNSKU share one pile of stock, so days left uses the **combined** sales rate of every SKU on that FNSKU against the SKU's (shared) pipeline.
- Shown as a coloured dot (with the label Order now / Order soon / OK) on each Stock card (just the dot), on the SKU page (with days left, run-out, order-by and suggested order) and in the Overview's Action needed list (with the same details).

- An Amazon-bound shipment **without** an FBA shipment ID stays in Transit (the app can't tell when Amazon starts counting it), with a small warning on the Stock card and the shipment to add one.
- Transit counts every destination (Amazon UK, Amazon FR, Private UK), as the pipeline is everything we have or have coming.

**Later (with Storage):** a Storage page (counts, adjustments, send to Amazon); "top up from storage" when Amazon cover in a marketplace is under 21 days and storage > 0.

These calculations remain per source SKU and physical pool. Section 14 defines the Master Product Stock presentation: source figures are combined without counting a shared FNSKU pool twice.

## 9. Screens

**Form controls:** every single-line input, select, the SKU picker and buttons share one height (40px), set once in `base.html`, so controls side by side line up (e.g. SKU + units on New order; SKU + units + unit price on Move to production). **Prices** show their currency symbol inside the field ( ¥, £; the deposit shows % or the symbol); new orders and the production form default to **USD**.

**Phones first.** Every page must fit a 360px-wide phone screen with **no horizontal scrolling**, only vertical. Cards and stat boxes wrap onto new rows; long titles and names are cut short (truncated) or wrap; tables are avoided where they'd be too wide (lists are used instead). As a last safety net the page never scrolls sideways.

**Top bar:**
- Left: the **logo** (uploaded in Settings; the text "Homiely" if none), linking to the Overview. 32px tall on phones, 40px on desktop.
- Tabs: **Stock · Products · Shipments · Orders** (the old `/production` address redirects to Orders). The active tab is clearly highlighted (coloured underline and background); SKU pages count as Products. On a phone the tabs sit on their own row underneath, sharing the full width; below 340px wide they fold into a compact menu, so the page never scrolls sideways.
- Right: a **notification bell** with an unread count (password reset requests, for super admins), and an **account menu** showing the user's initials (plus name and role on wide screens). The menu shows name, role and email, then **Settings** and **Suppliers** (admins and super admins only), then **Log out**. It works without JavaScript.
- **Icons:** one consistent inline SVG set, [Lucide](https://lucide.dev) (`templates/_icons.html`): the settings gear, factory (Suppliers), log-out, search and so on.

**SKU row layout** (used on Products and Stock): the product's Amazon image in a square on the left (a placeholder if there's none or it fails to load), the **seller SKU in bold** (links to the SKU page), the Amazon title underneath in smaller grey text cut to one line, then small details. Inactive listings are marked "Inactive" and faded.

1. **Login**, with a **Forgot your password?** link. **Forgot password** asks for an email and always shows the same neutral message. **Set password** (from an invite or reset link) asks for the new password twice (at least 10 characters).
2. **Overview** (`/`, every role): based on the SKUs ticked "Show in Stock" and not archived.
   - **Health summary**: counts of red · orange · green.
   - **Action needed**, two panels of the same width and a fixed 420px height, side by side (stacked on phones, same height). Each has a fixed header and a list that scrolls inside it (slim scrollbar, `.action-panel` / `.thin-scroll` in base.html); rows share the padding and a 32px picture (SKU thumbnail) or icon (truck):
     - **Stock**: red then orange SKUs, most urgent (fewest days left) first. Each row: a 32px thumbnail, SKU, status dot, days left and "Suggested order: 76 units" (the run-out and order-by dates are on the SKU page); clicking opens the SKU page.
     - **Amazon shipments** (`services/amazon_inbound.py`): Amazon's FBA inbound shipments for the enabled marketplaces that need attention, from the cache (`amazon_inbound_shipments`, refreshed after every inventory sync; pages never call Amazon). Each row: FBA shipment ID (linking to Seller Central: the Send to Amazon workflow for 2024-03-20 plans, else the shipping queue), shipment name, destination FC, status, the issue(s) in plain English, units shipped vs received, and our shipment number (or DDP PO) when a leg has that FBA ID. Issues: red (severity 1) **missing tracking** (not shipped yet, shipped or in transit with no carrier tracking IDs for small parcel, no PRO / BOL for freight), **not marked as shipped** (Working / Ready to ship) and **receiving discrepancy** (closed with received ≠ shipped, or more received than shipped); orange (2) **overdue** (past our leg's ETA, Amazon not receiving yet) and **receiving stalled** (still receiving 21+ days after the ETA, or after Amazon's last update); grey (3) for information only. A dot before the FBA ID shows the row's colour; every issue has its own pill below the ID ("Missing tracking IDs", "Not shipped", "Discrepancy", "Overdue", "Stalled"; `Issue.label`; the full text as its title), most serious first, wrapping at 360px. The rest of the row (status → FC · units · our ETA · linked shipment · name) is one truncated line. Sorted by severity, then age. Closed shipments are only checked for 60 days. With nothing to show: "All Amazon shipments look good ✓".
   - **Sales trend**: a Chart.js chart: **bars** for daily points (7 days to 3 months) and a **straight line** (no smoothing) for weekly points (6 months, 1 year, weeks counted back from today). The y-axis always starts at 0; x-axis dates ("5 Oct") skip automatically so they never overlap; the tooltip shows the date (or "Week from …") and the value in units or £. The chart sits in a fixed-height box (240px on phones, 300px from 640px wide, set in plain CSS so it's right on first load) with `responsive: true, maintainAspectRatio: false`; the previous chart is destroyed before each redraw. Three controls above it update it without reloading the page (htmx; without JavaScript the page reloads): **Show** (Units sold / Sales (£), the VAT-inclusive revenue, with a small grey note saying so), **Period** (7 days · 30 days · 3 months · 6 months · 1 year) and **Product**. Product is a custom picker: each option shows a thumbnail, the SKU and the title as a grey sub-line; a search box at the top filters the list; "All products" comes first, then the SKUs ticked "Show in Stock" and not archived, by SKU. It works with the keyboard (arrow keys, Enter, Escape), closes on an outside click or tap, and falls back to a plain dropdown without JavaScript. Defaults: Sales (£), 30 days, All products. The period total is shown next to the title (e.g. "412 units" or "£5,230").
   - **Top movers**: biggest rises and drops in units sold, last 30 days vs the previous 30 days, with % change and a 32px thumbnail ("new" when nothing sold before). SKUs with fewer than 5 units in both periods are ignored. Up to 5 each.
   - **Best sellers**: top 5 SKUs by units sold in the last 30 days, each with a 32px thumbnail.
   - If nothing is ticked: a friendly message (linking to Products for admins).
3. **Stock** (`/stock`): independent Master Products with "Show in Stock = Yes", except archived products, one card per Master Product (section 14); legacy SKU observations remain in the unmapped review in the SKU row layout. **No totals** across SKUs. At the top, one compact toolbar row (36px high, side by side on phones too): a rounded **search box** with a magnifier icon (SKU or title, filters as you type) and a **sort** pill: **Low stock first** (fewest days left; SKUs with no recent sales last) or **Best selling first** (most units sold in the last 30 days). Each card shows:
   - **Status**: just the coloured **dot** next to the SKU (hover or long-press for the label). Days left, dates and the suggested order are on the SKU page and the Overview.
   - **Stock** in small boxes (3 per row on a phone, 4 on wider screens) with short labels and the full name as a tooltip, in this order: **Avail** (Available), **Resv** (Reserved), **Inbound**, **Unfulf.** (Unfulfillable), **Storage** (the storage ledger), **Transit** (units on shipments not yet received, see section 8; clicking it lists those shipments) and **Production** (units on In production orders not yet on a shipment; clicking it lists those orders). A small warning appears under the boxes when an Amazon-bound shipment of the SKU has no FBA shipment ID. Every label fits on one line, uncut, at 360px wide.
   - **Forecast (90 days)**: units expected to sell in the next 90 days (seasonally adjusted), with a **High / Medium / Low confidence** badge (section 8).
   - **Units sold**: a small table, rows **Amazon** · **eBay** · **TikTok Shop**, columns **7d · 30d · 3m · 6m · 1y** (today included). Amazon shows the real figures; channels with no sales yet (eBay, TikTok Shop) show 0 in grey. Fits 360px with no sideways scrolling. The SKU page shows the same table.
   - A note when the SKU shares a barcode (and so its stock) with another SKU.
   - At the bottom of the page, a short grey footnote marked with an asterisk, explaining in plain English how the forecast, confidence and status are worked out.
   - If nothing is ticked: a friendly message (linking to the Products tab for admins).
4. **Products** (`/catalogue`, one unified page; the Amazon listings view retains the following original functionality; old `/products` URLs redirect, super admins and admins only: the tab is hidden from inventory managers and the server refuses its pages and actions; they still open SKU pages from Stock cards, orders and shipments): every child SKU listed on Amazon UK (active and inactive), one row per SKU, no grouping. Each row: SKU row layout with a small **FBA / FBM** tag, ASIN and current UK available stock. By default only **FBA** SKUs are listed (SKUs whose channel isn't known yet count as FBA); a **Show FBM** tick box next to the other filters includes FBM SKUs too. For admins and super admins, the right of each row has:
   - a **"Show in Stock"** tick box that saves immediately (htmx, no save button; if saving fails, the box flips back and says so);
   - a small **archive icon** (tooltip "Archive"). It opens a confirmation window: "Archive [SKU]? It will be hidden from Products and Stock. You can restore it from Show archived." Confirming removes the row straight away.

   At the top: a search box (SKU or title, filters as you type), **"Show only ticked"**, and **"Show archived"**, which lists only archived SKUs, each with a small **restore icon** (tooltip "Restore", no confirmation needed). There is no bulk selection. Click an Amazon SKU → SKU detail (back to the unified Products Amazon listing view, or Stock for inventory managers).
5. **SKU detail**: image, key numbers (ASIN, FNSKU, **GTIN** / EAN / UPC (labelled by type), listing status, parent ASIN), an "Archived" badge if archived, a **Stock status** box (status dot and label, days left, runs out, order by, suggested order, the pipeline it's based on, and "check manually" when relevant), current stock, an **Open orders** section (POs with this SKU that are finding a supplier, in production or ready for shipment: PO number, status, units and expected ready date, linking to the order), SKUs sharing its barcode or ASIN, and the **Units sold** table (same as the Stock tab). There is no stock-history table. At the bottom, a **Forecast** section: a dropdown (7 days, 30 days, 3 months, 6 months, 1 year) and a **See forecast** button (htmx; without JavaScript the page reloads with the result). It shows:
   - the expected units for that period, with the confidence badge;
   - the **base rate**, the **same period last year** (units), **last year's daily average**, the **seasonal factor** and the final forecast;
   - a plain-English explanation (base rate × factor × days, and why the factor is what it is);
   - whether current Amazon stock covers the period, with an estimated run-out date if not (section 8).

   Below the result is the same forecast and confidence explanation as the Stock tab. Later: a sales chart, a stock timeline and storage movements.
6. **Notifications** (the bell): the user's notifications, newest first; new ones are highlighted, and opening the page marks them read. A password reset request shows who asked, with a **Reset** button for super admins (emails the user a 24-hour single-use link).
7. **Storage** (later): every SKU with its current storage quantity and "last counted" date. Inline edit to enter a new count. A **Send to Amazon** button per SKU (units + marketplace) that records a `sent_to_amazon` movement.
8. **Shipments** (`/shipments`, between Products and Orders; every role views, creates, edits and receives; admins and super admins cancel; super admins delete, typing the shipment number):
   - **List**: shipments on the way first (soonest ETA first), then the rest. Each card: shipment number, status (or "2 of 3 received"), a badge per destination, PO number, SKU thumbnails, units, per-leg cartons, tracking and status, and an ETA countdown ("arrives in 12 days"; overdue in red). Filters: destination (any leg) and status. Search: shipment number, PO number, SKU, tracking number or FBA shipment ID. A Transit box on a Stock card opens this list filtered to that SKU and "on the way".
   - **New shipment**: from the Shipments tab (step 1: choose a Ready for shipment order, not DDP, that still has units to ship) or with **Create shipment** on an order page (order already chosen). Shared fields: the shipment number (automatic), the order and its supplier (read-only), the freight forwarder (Suppliers of type Freight forwarder) and their reference, transport mode (Sea / Air / Rail / Truck), vessel and voyage, dispatch date and ETA (dispatch + 60 days unless changed; not before dispatch), and notes.
     - **Destinations (legs)**, one card each, **+ Add destination** for more (up to 10): destination; delivery address with postcode (Private UK pre-filled from the company profile and required; Amazon typed, or filled by **Look up** from the FBA shipment ID); FBA shipment ID (Amazon only, required); **contents** per SKU: the first legs from the planned split (capped by what's left), and a leg added with **+ Add destination** starts with what the legs above it haven't taken, following them live until edited (0 where nothing is left); a leg with no units can't be saved; **carton sizes** (required, at least one per leg with units: [cartons ≥ 1, L × W × H cm and kg per carton, all above 0], **+ Add carton size**) with cartons / weight / CBM totals per leg and for the shipment; courier (DPD, UPS, DHL, FedEx, Royal Mail, Evri, Other) and tracking numbers (pasted); **ETA** (required, DD/MM/YYYY, not before dispatch; new legs start at dispatch + 60 days). No shipment-wide ETA: the list shows each leg's and the earliest–latest range.
     - The browser shows what's left per SKU across all legs; the server refuses more than the order has left.
   - **Shipment page**: shared details and totals, then a card per leg: address, FBA ID with Amazon's status and when it was checked (amber warning without an ID), courier and tracking links (Other: plain text), cartons, contents (received units and any shortfall in red once received), ETA countdown, a status change (Booked / In transit / Delivered) and **Mark received**, which asks for the units that arrived per SKU (pre-filled with the units shipped), highlights any shortfall as you type, and records them; for Private UK the units are added to storage. Then Cancel (admins), Delete (super admins) and the activity log.
9. **Orders** (`/orders`, every role views and runs orders through every stage; see the roles in section 6 for what only admins and super admins can do): purchase orders to goods suppliers, in four stages.
   - **List**: newest first; search by PO number or SKU; filter by status (exactly Finding supplier, In production, Ready for shipment, Completed, Cancelled) and supplier (and, from a Stock card's Production box, by SKU and "in production or ready for shipment"). Each card: PO number, status badge, supplier (or "Finding supplier" and the assignee), order or target date, SKU thumbnails, total units, order value (once priced) and expected ready date. Fits a phone.
   - **Stage 1, + New order** (short form): lines (SKU picker with thumbnails · units · optional target unit price in USD), who finds the supplier (active users, required), optional target date, notes. The target prices are stored per line (`purchase_order_lines.target_unit_price`; migration 0015 copied the old order-level one onto each line) and shown on the order page, in the Asana task and under the agreed price on the production form. Saving gives the PO number, sets Finding supplier and makes the Asana task (section 6). Admins can change these (including the assignee) with **Edit** while the order is still finding a supplier.
   - **Stage 2, Move to production** (anyone, on a Finding supplier order): the full form, pre-filled with the existing lines: supplier (a searchable picker of active goods suppliers: search name or company, a tag filter at its top right, each option with name, company, city / country and tag chips; it asks `GET /orders/supplier-options?q=&tag=`, which returns the first 50 matches and the total, and works with arrow keys, Enter and Escape; new suppliers are added from the Suppliers menu only), order date (default today), currency (USD unless changed), expected ready date (typed), lines (SKU, units, unit price, optional packing details; add or remove SKUs), planned split (Amazon UK / Amazon FR / Private UK, unallocated remainder shown live and checked by the server), payments (labelling and platform fees with a breakdown, deposit % or amount and its paid date, balance and its paid date, with the date rules), DDP delivery destinations (rows from the split, **+ Add destination**, FBA ID with **Look up**), notes, packaging and label notes (pre-filled, section 6) and attachments (PDF / JPG / PNG, up to 10 MB each). No status field. **Submit order** (confirmed) checks supplier, order date, currency and a unit price on every line, moves the order to In production and updates the Asana task. A mistake keeps everything typed and saves nothing. The same form (**Edit**, **Save order**) changes In production or Ready for shipment orders; for inventory managers the supplier, currency, incoterm, prices, fees and payments are read-only there (delivery destinations stay editable).
   - **Stages 3 and 4**: **Mark ready for shipment** on an In production order (DDP: in a window asking for the dispatch date and ETA); **Create shipment** then appears on the Ready for shipment order (not for DDP); **Mark as completed** on a Ready for shipment order (with a hint once every leg of every shipment is received). **Cancel order** (admins) on Finding supplier and In production orders. Each is confirmed and logged.
   - **Order page**: all details, assignee and targets (while finding a supplier), **Open in Asana** (or a warning with **Retry Asana**), lines with thumbnails, cartons and split, columns by stage (Finding supplier: units and target price; In production: also unit price and line total; Ready for shipment and later: also shipped and remaining), fees breakdown (when there are fees), payment status (paid / not paid), DDP delivery destinations (status, FBA ID with Amazon's status, "FBA ID missing", **Mark received**), its shipments, notes, label notes, attachments (everyone opens and adds; admins remove) and the activity log, and **Download agreement** once In production or later.
   - **Supplier Agreement**: see 9a.
   - The server refuses anything a role can't do: inventory managers can't cancel, delete or change the status of orders, change commercial terms after Submit, or remove attachments; admins can't move a status backwards or delete.
9a. **Supplier Agreement** (`services/agreement.py`; EXW and FOB orders in production or later; DDP: "DDP agreement template coming soon"): `checklist()` (supplier registration number, address and representative; company profile; every line's product name, colour, size and material, unit price and carton details; deposit; lead time; FOB port; warnings for a non-18-character USCC and missing barcodes) blocks generation; `build()` makes one data model from the order (parties, products with sets × pack = pieces, prices with fees and sample cost, the payment sentence, manufacturing and delivery, cartons and per-SKU barcode lines via `labels.barcode_for`, the terms with only the incoterm's shipping clause, signatories) and checks line totals + fees = order total and deposit + balance = total. Outputs from that model: `html()` → `templates/supplier_agreement.html` → WeasyPrint PDF (A4, running logo header, footer "PO · Supplier Agreement · Page X of Y" with counter(pages), contents with page numbers, no split rows or orphaned headings) and `docx()` (python-docx: same content, PAGE / NUMPAGES footer fields, rows that don't split). The order page panel shows the checklist with Fix links, **Preview** (`GET /orders/{id}/agreement/preview`) and **Generate** (`POST /orders/{id}/agreement`, work_orders): both files stored as attachments "Supplier Agreement PO-… YYYY-MM-DD HHMM.pdf / .docx" (`store_file`; Word allowed only for generated files) and logged. Standard clauses in **Settings → Agreement terms** (`agreement_terms` permission: super admins; versions).
10. **Returns** (`/returns`, a tab after Shipments, every role): summary cards per marketplace (UK, FR: units returned in the last 7 / 30 / 90 days and the return rate = units returned ÷ units sold in the same period from `daily_sales`; none where sales aren't synced), the most returned SKUs (thumbnail, units, rate, most common reason), reasons and dispositions as CSS bars, and the returns newest first (up to 200) filtered by marketplace, period (7 days to 1 year), SKU / ASIN text and reason. SKU pages have a **Returns** section (90-day rate and the latest 10). Mobile first, no horizontal scroll.
10a. **Tags** (`/tags`, in the account menu for every role): every tag with its colour chip and usage per type (goods suppliers, freight forwarders, linking to the filtered Suppliers list); add (name, colour), edit (rename, recolour) for `edit_tags`; delete for super admins with the usage count in the confirmation.
10b. **Menus** (`static/menus.js`, every page): one menu open at a time. `<details data-menu>` (account menu, gear menus, filter dropdowns) and registered popovers (`homielyMenus.register`: the pickers, tag suggestions, date calendars) close the others when opened, and all close on an outside click or Escape.
11. **Suppliers** (`/suppliers`, in the account menu for every role): one list of goods suppliers and freight forwarders with a type filter, search (name, company, contact, city, country) "Include deactivated", a **Tags** filter (any of the ticked tags), **Sort** (Name A–Z / Recently added) and tag chips on goods suppliers; **Manage tags** at the bottom (rename; super admins delete, with the usage count in the confirmation). **Add supplier** opens a form: type, name (required), company, address, city, country, contact person, email, phone / WeChat, website / Alibaba link, notes and (goods suppliers) tags: chips with a type-to-search box that suggests existing tags or offers **+ Create tag**; the form shows the supplier's activity log. Everyone can add and edit; admins and super admins deactivate and reactivate; super admins can delete a supplier no order or shipment uses (the server enforces all of this).
12. **Settings** (in the account menu; admins and super admins only):
    - **Company profile** (super admins only): legal company name, trading name, company number, VAT number, registered address, city, postcode, country, email, phone, website, authorised signatory name and job title (table `company_profile`, one row). Used as the buyer on Supplier Agreements.
    - **Logo**: upload a PNG, JPG/JPEG or WebP (max 2 MB, checked by the file's real contents, not just its name), with a preview before uploading and a "Remove logo" option.
    - **Users**:
      - **Invite** (name, email, role).
      - A list with one row per user: the **name** in black and the **role** in small grey text underneath (plus a small "Invited" / "Disabled" tag when relevant). No email on the row.
      - A small **gear icon** on the right of each row opens a menu: the user's email at the top, then **Rename**, **Change role** (a window showing the current role, then the role options; saves on confirm), **Resend invite** (invited users), **Disable** / **Enable**, and **Delete** (asks "Delete [name]? This can't be undone."). On your own row only Rename is offered.
      - Admins don't see the super admin role, and super admin rows have no gear for them.
      - If email isn't set up, the invite link is shown on screen with a **Copy** button.
    - **Amazon sync** status, as a list that fits a phone, with the date sales history starts on.

    There is no forecast or products section: forecast defaults are in code (section 8).

Wherever this section mentions FR, it only applies while FR is in `ENABLED_MARKETPLACES`.

## 10. Deployment

**Server:** Hostinger VPS (KVM 1, Ubuntu 24.04, 3.8 GB RAM + 4 GB swap), Docker installed, UFW firewall + Fail2ban enabled. The server uses a **read-only GitHub deploy key**.

**Environments** (docs/GUIDE.md, section 9), each a checkout with its own `.env`, Compose project, database and uploads volumes (external: `docker compose down -v` can't delete them):

| | Folder | `COMPOSE_PROJECT_NAME` | `APP_ENV` | Runs | Address |
|---|---|---|---|---|---|
| Production | `/opt/homiely-insights` | `homiely-insights` | `prod` | a release tag from `main` | `inventory.homiely.com` |
| Dev | `/opt/homiely-dev` | `homiely-dev` | `dev` | the `dev` branch | `dev.inventory.homiely.com` (+ HTTP basic auth) |
| Staging (later) | `/opt/homiely-staging` | `homiely-staging` | `staging` | a release candidate | e.g. `staging.inventory.homiely.com` |

Compose services per environment: `db` (Postgres 16, `127.0.0.1:${DB_PORT}`), `web` (uvicorn, `127.0.0.1:${WEB_PORT}`; on the shared `homiely-edge` network as `${COMPOSE_PROJECT_NAME}-web`; `/opt/backups/${APP_ENV}` mounted read-only at `/backups`), `worker`. Dev adds `docker-compose.dev.yml` (`COMPOSE_FILE` in its `.env`): hard memory caps without swap (db 256 MB, web 384 MB, worker 320 MB), `oom_score_adj` 500, a small Postgres (shared_buffers 32 MB, 20 connections).

**`APP_ENV`** (required): outside `prod`, an orange banner on every page; email only to `MAIL_REDIRECT_TO` (or not at all: links on screen); Asana off unless `ASANA_ENABLED=true` (a sandbox project); the Amazon timetable off unless `SYNC_ENABLED=true` (`python -m worker.main --once` for a one-off sync). Accounts with `mail_blocked` never get email directly in any environment.

**Edge proxy** (`deploy/edge`, copied to `/opt/homiely-edge`, Compose project `homiely-edge`): Caddy on ports 80/443 and the external network `homiely-edge`, with automatic HTTPS; `Caddyfile` imports `sites/*.caddy` (prod, dev; `staging.caddy.example`). Dev's basic auth is in `auth/dev.caddy` on the server only; without it Caddy won't start. Certificates in the external volume `homiely-edge_caddy_data`.

**Deploys** (`scripts/deploy.sh <env> [ref] [--rehearse] [--allow-destructive REV]`): checks `.env` (`APP_ENV` matches), a clean checkout and, for production, a release tag on `origin/main` whose exact commit has a completed CI run with `tests`, `migrations` and `security` all successful (`scripts/ci_status.py`, GitHub Actions API, standard-library Python; token in `/etc/homiely/github-token`, mode 600, a fine-grained token with only "Actions: Read-only" on this repository); production is backed up first (abort on failure); checkout (detached) → `docker compose build --pull` → `alembic upgrade head` → `up -d` → `/health`; any failure in production checks the previous ref out again, starts it and prints the restore command. `--rehearse` (dev / staging): checkout and build, then `refresh_from_prod.sh --fresh` (whose restore runs this ref's migrations on production's data). Logs: `/var/log/homiely-deploy-<env>.log`.

**Backups** (`scripts/backup.sh <env>`, nightly for production at 02:30 UK from root's crontab): `/opt/backups/<env>/<YYYY-MM-DD_HHMMSS>/` with `db.dump` (`pg_dump -Fc`, checked with `pg_restore --list`), `uploads.tar.gz` and `SHA256SUMS`; `last_success.json` / `last_attempt.json` for Settings → Backups (super admins); off-site with `rclone copy` to `BACKUP_REMOTE` (production: Google Drive, `drive.file` scope, folder "Homiely Insights Backups/prod"). Retention, local and off-site: the newest backup of each of the last 14 days and 8 ISO weeks. Failures email the super admins (`scripts.backup_alert`; `ALERT_EMAILS` if the database can't be asked). `scripts/restore.sh <env> <backup>` (type YES; production needs `--i-understand-prod` and takes a safety backup first) drops and recreates the database, `pg_restore`s, replaces the uploads, runs `alembic upgrade head`. `scripts/refresh_from_prod.sh dev|staging` restores production's newest backup and runs `scripts.sanitize_copy` (every account mail-blocked; orders unlinked from Asana tasks).

**Migrations** (`app/migration_guard.py`, wired into `migrations/env.py`): an upgrade that drops a table or column (`op.drop_table`, `op.drop_column`, or `DROP TABLE` / `DROP COLUMN` in SQL) is refused and rolled back unless its revision is allowed (`-x allow_destructive=REV` or `ALLOW_DESTRUCTIVE_MIGRATION=REV`); 0010 and 0013-0015 predate the guard. Every migration has a working downgrade (0013-0015 got theirs in v0.4.0); expand-then-contract rules in docs/GUIDE.md, section 8.

**CI** (`.github/workflows/ci.yml`, on pushes to `dev` and `main` and pull requests to `main`): `tests` (pytest), `migrations` (upgrade head, downgrade base, upgrade head on an empty Postgres 16), `security` (pip-audit, Bandit high severity, Gitleaks over the history, Trivy HIGH/CRITICAL fixable in the built image). Dependabot (pip, Docker, Actions) targets `dev` weekly. Branch protection rules on `main` are saved but not enforced on a free private repository; the deploy-time CI check is what guarantees production only runs checked code.

## 11. Version control

- Private GitHub repo `homiely-insights`.
- `main` = stable releases, deployed to production by tag. `dev` = work in progress, deployed to the dev environment.
- Small, clear commits. `dev` → `main` by pull request once CI is green and the release has been rehearsed on dev with production's data.
- Tag each release (`v0.1.0`, `v0.2.0`, …) and update `CHANGELOG.md`.
- Never commit `.env`, credentials, database dumps or downloaded Amazon reports.

## 12. Milestones

**v0.1: Foundation and inventory sync**
- Repo skeleton, Docker Compose, config, Alembic migrations for all tables.
- Worker with `sync_inventory` for UK + FR.
- `scripts/create_user.py`.
- Done when: running locally, the worker fills `skus` and `inventory_snapshots` with real data.

**v0.2: Web app basics**
- Login; logo + tabs (Stock · Products · Shipments · Production) with Settings as a gear icon; Overview, Shipments and Production placeholders; Stock tab (ticked SKUs: stock, 60-day forecast, sales); Products tab (every listed SKU, images, search, "Show in Stock" tick boxes); SKU pages with a forecast section.
- Users and roles (super admin, admin, inventory manager), invites and password resets by email (single-use links), notifications bell, rate-limited login; archiving SKUs; forecast confidence; every page fits a 360px phone.
- `ENABLED_MARKETPLACES` (UK only for now).
- `sync_listings` (every SKU, with listing status) and catalog parents and images (parents never shown). No product grouping.
- Brought forward from v0.4: `sync_sales`, `backfill_sales`, the weighted sales rate, N-day forecasts, stock cover and run-out dates.
- Settings: logo, users, sync status.
- Caddy + HTTPS deployment on the VPS.
- Done when: the user logs in at `https://inventory.homiely.com` on phone and desktop, maps products and enables Show in Stock on the master Products page, then sees live stock, sales and forecast on the Stock tab.

**v0.3: Suppliers, orders, storage and shipments**
- (Done on `dev`: Suppliers master list; Orders tab in four stages (Finding supplier with an Asana task for the assignee, Move to production, Mark ready for shipment, Mark as completed) with PO numbers, lines, splits, incoterms (DDP orders without shipments), payments, attachments, history, super admin status changes and deletes, and a purchase agreement PDF using the company profile; Shipments tab (create from an order, contents limited to what is left, cartons, transport, tracking links, FBA shipment IDs checked with Amazon, Mark received into storage); Storage, Transit and Production on the Stock tab and in the pipeline; open orders and shipments on SKU pages; FBA / FBM tags and the Show FBM filter; Lucide icons; the compact Stock toolbar; seasonal forecasts and the 5-year sales backfill.)
- Still to do: a Storage page (counts, adjustments, send to Amazon); the ledger already receives Private UK shipments.
- Done when: stock totals include storage and on-the-way units.

**v0.4: Reorder logic**
- (Done early: sales sync, the weighted sales rate, forecasts, cover and run-out dates in v0.2; stock status (red / orange / green), order-by dates, suggested order quantities and the Overview health, action list, sales trend chart, top movers and best sellers after v0.2.0.)
- Still to do: storage and shipments counted in the pipeline, top-up-from-storage suggestions, a per-SKU sales chart.
- Done when: every SKU shows a status and a suggested order quantity, and the forecast tests pass.

**Later (not now):**
- Revenue / growth comparisons (week, month, 3 months; per SKU and marketplace).
- Product images (replacing the placeholders).
- Landed costs read from the Google Drive "Live Products" sheets (Cost tab) and profit per SKU.
- Weekly email report with recommendations generated by the Claude API.
- Amazon Ads API data.
- Optional MCP connector so the owner can ask Claude questions about the data.

## 13. Working rules for Claude Code

- Work on the `dev` branch. Build one milestone at a time and stop for review at the end of each.
- Keep it simple: no extra frameworks or services beyond section 3 without asking.
- Explain any command the user needs to run in plain English. The user is not a developer.
- Every page must fit a 360px-wide phone with no horizontal scrolling (section 9).
- Write tests for `services/forecast.py` and the storage ledger maths.
- Ask before deleting files, changing the database schema of a released version, or doing anything on the server.


## 14. Master Product Catalogue (authoritative architecture)

### Business model and implementation status

One Homiely Master SKU is one independent sellable product with one immutable internal
product ID. Product Groups are optional organisational labels, not families, parent products,
variants or stock pools. Products do not share attributes through a group. Categories,
subcategories, variant hierarchies and separate identifier interfaces are not required.
This simplified architecture supersedes the first catalogue implementation and earlier
statements that Stock is primarily a list of ticked Amazon seller SKUs.

Implemented on dev: simple product CRUD/archive, optional groups, GTIN validation, master
stock visibility, Amazon-derived display status, direct Amazon/eBay links, manual reconciliation, Amazon stock association,
master-only purchase-order/inbound shipment selection, compatible identity snapshots, and a scoped Amazon/eBay customer-identity resolver.
Verification covers migrations, old integrations, permissions and responsive forms. No
external marketplace writes, automatic uncertain mappings or cross-channel stock publishing.

### Navigation, forms and roles

One Products navigation destination opens /catalogue. Master Products are the default;
There is no Amazon Listings tab. Marketplace linking/settings retain imported observations.
Master Products has All Products/FBA/FBM filtering using confirmed Amazon connections; a
product with both types appears in both filters. Legacy /products and view=amazon URLs
remain compatible but are not separate navigation entries.
The original Amazon listing functionality and SKU URLs, imports, FBA/FBM filters, ASIN/FNSKU data and
API authentication remain. SKU details retain the original Amazon SKU where it differs.

Add/Edit Product fields: name, unique uppercase Master SKU, GTIN/barcode, optional Product
Group, optional colour, weight/unit, dimensions/unit, image URL and Show in Stock. Listing status is not manually editable. Archive is a separate non-destructive action; use Restore Product in its settings to restore it. Historical lifecycle values remain preserved; listing display status comes from Amazon. Barcode is optional; supplied
barcodes retain leading zeros and require GTIN-8/12/13/14 check digits. Changing/removing
an existing barcode requires an audit reason, shown only when the barcode changes. Internal
IDs and retained legacy family/packaging metadata are not exposed as product-form sections.

Products list: compact name/image, Master SKU, GTIN, Amazon/eBay connection status and one
gear per row. Optional groups remain filterable. Search covers names, Master SKUs, barcodes
and marketplace SKUs. Filter by group, Amazon-derived status, fulfilment and connection; sort/page using existing
Jinja/forms/menu components. The gear exposes Edit Product, Manage Marketplace Links,
Stock Visibility and Archive, with the Show in Stock toggle inside. Product details use the
same gear with consistent icon size, hover/focus tooltip, keyboard focus and confirmations.
Details contain Product Information, Marketplace Connections and Stock Visibility;
shipment/history details remain collapsed. No duplicate navigation or product hierarchies.

Amazon/eBay linking selectors use server-side escaped search across SKU, ASIN/Item ID,
title and observed/source GTIN, with 50 results per page. Search is debounced and stale
requests cancelled. A scrollable listbox supports keyboard arrows/Enter/Escape, Load more,
loading/empty/error states and native-select fallback. Options show meaningful actual
identifiers, FBA/FBM and marketplace; UNKNOWN regions and the configured-amazon internal
account label are omitted. Actual account/variation data remain visible where relevant.
The first 100 unlinked observations supply the no-JavaScript fallback; larger sets use
search or existing reconciliation. These are local read APIs, not new Amazon requests.

### Database and compatibility contracts

- product_variants (historical table/model name): now one independent Homiely product,
  immutable ID, unique master_sku, name, barcode and unique nullable barcode_canonical,
  optional group_id, colour, weight/dimensions/units, image URLs, show_in_stock, status,
  timestamps and version for stale-edit protection. Canonical GTIN padding prevents UPC/EAN
  representations of the same identifier being assigned to different products.
- product_groups: immutable ID, name, case-normalised unique name; optional product FK.
- marketplace_listings: existing scoped links/observations, nullable product ID, provider,
  region, seller account, original marketplace SKU, ASIN/eBay Item ID, variation, title,
  optional price/currency/status/fulfilment, last sync and mapping state. Amazon identity is
  (provider,region,account,seller SKU); eBay/future identity includes Item/listing ID and
  variation identifier or variation SKU. ASIN/Item ID alone never identifies a physical pool.
- product_mapping_history: retained before/after product/link events, actor/name, time and
  override reason. Reassignment remains visible from both former and current products.
- skus.master_variant_id: confirmed legacy marketplace bridge. skus.catalogue_only identifies
  one local operational SKU per product (partial unique index), with a reserved opaque
  internal seller_sku. It is not a marketplace listing and is never displayed as a business
  SKU. This reuses existing numeric SKU contracts for orders, receipts and movements.
- purchase_order_lines.master_variant_id and shipment_lines.master_variant_id: nullable
  product identity snapshots; old sku_id and original records remain. New lines capture the
  product and edits preserve prior snapshots, including historical nulls. New master-only
  products therefore work without an Amazon listing, while old lines stay editable.
- daily_sales.master_variant_id: nullable identity on new Amazon customer-order aggregates;
  the original marketplace SKU FK/date/channel/count/revenue remains. Refreshes preserve
  existing captured identities. This is customer-sales ingestion, not an inbound freight PO.

master_products families and product_identifiers are deprecated compatibility data. Their
rows, descriptions, categories, pack/material/size/packaging attributes and history are
retained. New normal UI does not create families. GTIN lives on the product; identifier rows
are mirrored for rollback compatibility. Family edit URLs redirect/retire. The old read-only
/api/variants URL remains compatible but new clients use /api/products. No table is dropped
in the upgrade; a later physical cleanup would require a separate reviewed migration.

### Marketplace linking and reconciliation

A product may have zero, one or many Amazon and eBay links simultaneously. Link Amazon
selects actual existing synced Amazon listings, including their API-provided ASIN and
region/account. Link eBay selects an imported listing or captures actual SKU, numeric Item
ID, variation, site/region and seller account. Link/unlink occurs from product details,
without editing original marketplace SKUs. Confirmations, removals and conflict overrides
are idempotent and audited. Removing a link never deletes its listing, stock or sales.

Matching priority: confirmed mappings; exact validated GTIN; matching ASINs among confirmed
listings in the same account and region; exact SKU; Amazon FBA- prefix removal; optional
name/attribute suggestions. ASIN equality never proves interchangeability by itself. Every new mapping is explicitly
confirmed, including apparent exact/prefix matches. Prefix matching never rewrites Amazon
SKUs. Existing confirmed mappings survive sync. A shared legacy SKU cannot map to different
products by region, and known shared Amazon FNSKU pools cannot acquire conflicting master
identities. GTIN/source-ASIN mismatches, inconsistent target ASINs in the same account/region,
ASINs linked to different products and attribute differences require review and an audited
override reason. Hard SKU/pool conflicts remain blocked even with a reason. Historical pool conflicts are flagged for review and quantities counted once.

Existing Amazon report/API retrieval is unchanged. The local catalogue mirror follows the
committed original sync; failures do not undo that sync. Old merged rows keep region UNKNOWN
and local account configured-amazon until actual regional observations arrive; these labels
are not fabricated seller-account IDs and are hidden from normal selector labels. Existing manual CSV import stays transactional,
scoped, repeatable and cannot silently replace confirmed mappings. eBay has no live API;
manual linking/CSV are implemented, credentialled sync remains future work.

### Stock and operational workflows

Normal /stock shows only non-archived master products with Show in Stock enabled. Product
visibility never stops Amazon sync or deletes inventory history. The original Amazon
checkbox updates the same master visibility after mapping; legacy watch flags remain intact.
Unmapped legacy inventory is visibly counted and available at /stock?view=unmapped for
review, including unticked listings/stock-only observations. Mapping screens remain available
to authorised administrators; Inventory Managers retain their existing Stock view access.

Quantities still come from latest_stock and StockLevels derived from Amazon API snapshots.
Shared (FNSKU or seller SKU, region) pools are deduplicated before master grouping, while
regions and Amazon FBA vs private-storage quantities remain distinct. FBM/eBay listing
quantities are not invented stock observations. Available/reserved/inbound/unfulfillable
values are unchanged. Storage, transit and production reuse existing ledger/order helpers
and are shown once per product. Existing per-SKU sales and forecasts are summed for linked
product references; the existing status/pipeline calculation runs on the deduplicated pool.
Production/transit links filter the complete product across its historical SKU references.

New order choices use one stable local product SKU per master, with unmapped legacy SKUs
flagged for review and historical choices retained. Supplier purchase orders and inbound
shipments remain separate from Amazon customer orders. Carton and commercial validation
is unchanged. Display/agreements/activity use the Master SKU; original marketplace SKU
fields remain stored. Known linked Amazon unit barcodes are reused only when unambiguous;
conflicting destination barcodes require explicit confirmation rather than guessing.

### HTTP contracts, migrations and acceptance

GET /catalogue (q/group/status/marketplace/sort/page); /new; /{id}; /{id}/edit;
/{id}/link?provider=amazon|ebay; /reconcile; /listings/new. Read-only JSON:
/catalogue/api/products (products, 25/page), compatible /api/variants (variants, 25/page),
and /api/listings (50/page). POST /new, /{id}/edit, /{id}/archive, /{id}/visibility,
/{id}/link, /listings/new, /listings/import and /listings/{id}/{connect|disconnect|reject}.
Use existing authentication, form tokens, service validation, transactions and audit history.

Migration 0031 adds groups, relaxes the deprecated family FK to nullable, adds product
barcode/visibility fields, local operational SKUs and PO/customer-sales product snapshots.
Existing family names become optional groups; all original metadata/GTINs remain. Existing
watched/unwatched mapped products initialise visibility from legacy watch flags. Existing
historic lines/sales are not rewritten. Downgrade preserves products/SKUs/orders and supplies
a compatibility family for new independent products before restoring the old NOT NULL FK.
It removes new schema columns, not original product or operational records. Group/visibility settings are retained in the reserved _catalogue_rollback_0031 legacy
attributes key during rollback and restored on re-upgrade without replacing other keys.
A subsequent upgrade reuses retained local SKU identities; it must not create duplicate operational rows.

Acceptance tests: independent products/no family requirement, optional/shared group labels,
GTIN integrity and preserved hidden metadata, exact/FBA-prefix suggestions, manual Amazon/
eBay links and conflicts, scoped variation mappings, persistent mappings across refresh,
physical-pool deduplication, unchanged report values, visibility without data loss, unmapped
exceptions, permission enforcement, master-only PO/shipment creation, captured customer-sales
identity, migration upgrade/downgrade preservation, desktop/mobile forms and legacy regression.
CI also checks PostgreSQL up/down/up, Docker build and security for the exact dev commit.

Manual rollout: standard dev deploy applies 0031. Review and confirm mappings; enable Show
in Stock on intended products. No prefix match or old family automatically confirms a link. Unmapped customer-only Amazon
SKUs also create local review observations after the committed sales import; they do not
claim a live listing status or auto-confirm a mapping. The scoped resolver returns a product
only for unambiguous confirmed account/region/SKU/variation identities; ambiguous eBay
Item-only inputs return no product for review.
Use the existing Amazon sync to populate real regional listing observations when needed.
No additional credentials/configuration are required for manual eBay linking.

Future only: eBay API/customer-order ingestion (currently only Amazon customer-sales
aggregates exist), binary image uploads, warehouse/location/reservation expansion and
explicitly authorised external stock publishing. Product Group rename/delete UI and removal
of deprecated physical family/identifier data are separate future changes, not prerequisites.


### Current Stock reconciliation and guidance refinements

All manually maintained product names, SKUs, GTINs, groups, visibility and confirmed links
are preserved. These refinements require no migration and do not regenerate products.
Internal lifecycle status remains stored for compatibility and archive/restore; public
Amazon display status is derived from confirmed Amazon observations: any Active -> Active,
all explicitly Inactive -> Inactive, mixed/unavailable -> Not Available, no Amazon links ->
Not Listed. Stock availability never supplies listing status. Form POSTs preserve existing
internal lifecycle status; archiving/restoring is a separate audited administrator action.

Stock and Review Links use the same read-only inventory identity resolver. For each actual
latest inventory SKU/marketplace it checks exact original Amazon seller SKU, the configured
seller account and region (legacy UNKNOWN only if that region has no observation), then
legacy bridge compatibility if no listing observations exist. Explicit unlinked or foreign
regional/account observations cannot be silently superseded by a stale bridge. A verified
unique FNSKU pool within a region can resolve inventory aliases without creating links.
Neither SKU prefixes, product names nor ASIN equality establish inventory ownership.
Ambiguous pools stay unresolved. Available/reserved/inbound/unfulfillable and existing
pool deduplication and forecasting functions are unchanged; identities are resolved before
presentation. The warning counts distinct unresolved SKUs with actual snapshots, not
listing-only or customer-sales-only SKUs. Raw inventory is retained and refresh cannot
rewrite confirmed mappings or manually maintained product metadata.

Review Links defaults to unmapped marketplace observations, includes corresponding actual
unresolved inventory records even without observations, and permits explicit local listing
identity review followed by the existing audited link/create workflow. No products or
mappings are automatically created. An empty, unfiltered review says "All marketplace
listings are linked." Newly imported unlinked listings continue to appear there.

Stock cards keep name/SKU, real quantities and existing forecasting information, without
Master Product/group labels or a separate Product Details action. Product-authorised roles
click Master SKU directly to /catalogue/{id}; inventory managers retain read-only SKU URLs
under existing permissions. Forecast explanations move to /help (Help & Guide), available
to all signed-in roles in the profile menu; the shared explanation remains available on
SKU pages. Stock has a small help link rather than a repeated explanatory footer.

Verification: before/after deployment, `docker compose exec web python -m
scripts.check_product_mapping` prints read-only product/link counts, actual unmapped count
and a deterministic saved-data fingerprint without exposing product names or credentials.
The local workspace has no configured live database; tests cover saved-data preservation
and the 44-alias missing-bridge scenario, while the deployed count must be checked on dev.
Future guidance content and live eBay integration remain planned.


Unmapped inventory warnings and inventory exceptions require nonzero available, reserved,
inbound or unfulfillable quantities in at least one enabled marketplace. Empty historical
snapshots (including Stickered.MSKU aliases absent from listings reports) remain stored and
accessible on SKU detail pages, but do not require inventory allocation. Live unlinked
marketplace listings still appear in Review Links even with zero stock. Name prefixes and
ASIN equality never automatically hide positive stock or confirm mappings. The read-only
mapping diagnostic uses the same nonempty-inventory criterion.


## 15. UI improvements and separate eBay reporting

Implementation and configuration are documented in [docs/EBAY.md](docs/EBAY.md).
Migration 0032 adds independent eBay account/listing/variation/mapping/order/line/sync tables.
OAuth, encrypted credentials, manual mapping, backfill, incremental reconciliation and Stock
reporting are implemented. Local tests use mock APIs; live developer setup and seller
authorisation remain required. Part A reuses existing form workflows and calculations.

Corrections: planning omits specification inputs entirely; production retains required final
snapshots. Payment amount/unit controls reuse shipment styling, with a persisted labelling
fee mode and valid zero deposits. Required stars belong on field/group labels, not radios or
uploads. Stock again shows all five existing periods simultaneously, with separate channel
states. Administrator eBay setup now stores encrypted developer credentials (migration 0033)
and continues to official seller OAuth. The encryption key stays server-managed; no live
TikTok integration or physical inventory deduction is introduced.

### eBay connection correction: new Production keysets

Implemented on dev: server-first developer configuration, explicit EBAY_RUNAME/callback
separation, startup validation, single-request REST Fulfillment seller verification without
GetUser, keyset-bound OAuth state and explicit same-seller reconnect preserving history.
Migration 0034 permits nullable identity and stores keyset fingerprints. No invented seller
ID or identity-only API request. Auth/quota failures stop immediately. Bounded A-F CLI probes
exercise application OAuth, seller credentials/access, one-item listings, small filtered
order pages/historical window and ephemeral sales parsing. Existing listing API and sales
model remain intact. Live acceptance needs server credentials; production is not deployed
and requires explicit approval. Setup/test/release/rollback instructions: docs/EBAY.md.

### Existing eBay Production keyset: REST diagnostic follow-up

Reuse the existing keyset (no replacement required). REST-only connectivity probes now
cover Inventory/Offers and Fulfillment, with selectable A-F checks to avoid repeated calls.
Seller consent includes inventory read-only; old refresh tokens retain original scopes.
OAuth code exchange and callback verification use one attempt. Existing legacy listing
imports, mappings, sales and Amazon/TikTok behavior are preserved. No additional migration;
0034 remains required. Live API tests await secure server credentials; no production .env,
services, main branch or marketplace listings are changed. Instructions: docs/EBAY.md.


## eBay identity and sync follow-up (10 October 2026)

One store per marketplace for links (14 October 2026, audit F5): eBay links are the eBay
variations' mappings only (ebay_product_mappings); the product page reads and writes them
(app/services/ebay_links.py), and migration 0045 moved the product pages' older catalogue eBay
links into them without loss (conflicts and items not yet synced are listed and kept). Amazon
links are the Amazon listings' links (marketplace_listings). Order lines are matched to listing
variations by SKU, eBay variation ID, then the line's variationAspects (kept by the privacy
whitelist); a placeholder's link moves to the variation an order reveals. Products has three
tabs: Master products, eBay products (opens on Unlinked), Amazon products (Amazon only, opens on
Unmapped, search as you type, no CSV import).

Implemented on dev: SKU-independent variation identity, archived migration 0035 consolidation, conflict review, two sync actions, automatic resumable history, unique jobs, worker recovery, quota pause, account labels and Products Review Links tab. Server duplicate counts and live post-upgrade mapping review remain pending. See docs/EBAY_SYNC_REVIEW.md.


### eBay active listing view correction

Implemented: active-only default, distinct listing/variation counts, historical
filter and sales-stub classification. Preserve all sales and mappings. Current
server token owner verified as homiely; historical records explain larger stored
counts. No new migration. Dev deployment followed by one successful Sync Listings
remains a server review step.


Dev-only unmapped eBay reset: preview/archive/remove unmapped variations and queue a fresh listing snapshot while retaining confirmed mappings and sales. Active summary excludes historical records. See docs/EBAY_SYNC_REVIEW.md for backup and reset commands. No new migration.

## 16. Reports and Amazon Profit & Loss (10 October 2026)

Main menu order: Overview (logo) · Stock · Products · Orders · Shipments · Returns · Reports.
Reports (super admins and admins; server-enforced, "reports" permission) is a dropdown: Amazon
reports, eBay reports and TikTok Shop reports (the last two are "Coming soon"). Amazon reports
has eight tabs with their own URLs (/reports/amazon/<tab>); only Profit & Loss is built.

Data (Amazon-specific tables, migration 0036, per the channel-separation plan):
amazon_financial_events (one row per money line from listFinancialEvents, read one UTC day at a
time; category from services/amazon_finance.py; amount as posted and in GBP with the ECB rate),
amazon_settlements and amazon_settlement_lines (settlement reports, for reconciliation),
amazon_fx_rates (EUR → GBP), amazon_fee_estimates (Product Fees API). Core: product_costs (landed
unit cost in GBP per master product from an effective date) and company_profile VAT settings.
Jobs: sync_finances (daily, last 7 days), backfill_finances (manual, up to 24 months),
sync_settlements (daily, last 90 days), sync_fee_estimates (daily).

Calculation (services/pnl.py, one function for every view and export): revenue = sales +
shipping + gift wrap + promotions; Amazon fees net of reimbursements; refunds; ads (base value,
VAT excluded); COGS = units × cost valid on the posting day; net = revenue + fees + refunds + ads
− COGS. VAT exclusion divides revenue and refunds by 1 + the marketplace rate. Taxes are
pass-through (reconciliation only). Account-level costs: one Unallocated row or shared by revenue.
Orders after the last posted sale day are estimated (orders report + fee estimates) and flagged.
SKUs without a cost are flagged, never counted as zero silently. Reconciliation compares each
settlement payout with the money lines in its window and currency plus reserve movements.

Settled on 11 October 2026 (section 18): COGS counts units shipped and returns never reduce it;
Amazon fees are shown including VAT, optionally excluding it; manual storage costs per month.
Events Amazon posts without a date (service fees) take the day they were read for.

## 17. HR Management (10 October 2026)

A separate module, like a marketplace channel: package `app/hr/` (models, crypto, files,
audit, employees, payroll, letters, routes, schema), templates under `templates/hr/`, and its
own PostgreSQL schema `hr` (migration 0037; an attached database in SQLite tests). The core
knows it only through its router, its permissions and its letter templates on the Templates
page. Account menu → **HR Management**, super admins only for now.

**Permissions** (services/accounts.py): `hr_view`, `hr_edit`, `hr_reveal`, `hr_payroll`,
`hr_letters`, `hr_delete`, all `{super_admin}` today. An "HR manager" role later = add the role
to these sets (e.g. all but `hr_delete`); every page and action already checks its own one.

**Data protection.** Sensitive fields (date of birth, NI number, bank account name, sort code,
account number, right-to-work document reference) are `EncryptedText` columns (Fernet with
HR_ENCRYPTION_KEY; HR_ENCRYPTION_OLD_KEYS for rotation): only ciphertext in the database and its
dumps. HR files (documents, issued letters) are encrypted on disk in HR_UPLOAD_DIR (default
`<UPLOAD_DIR>/hr`). The screen masks them (NI QQ ** ** ** C, **-**-56, ****5678, **/**/1990);
Reveal is a logged POST. `hr.access_log` records every view, list, change (field names, never
sensitive values), reveal, download, payroll and letter action. Backups: the main dump keeps the
`hr` tables' structure but none of their data (--exclude-table-data, since 11 October 2026, so a
restore has the HR tables at the backup's version) and the uploads archive excludes `hr/`; HR
data is written only as `hr.dump.enc` (data only) and
`hr-files.tar.gz.enc` (openssl AES-256-CBC, PBKDF2 600,000 iterations, passphrase from
HR_BACKUP_PASSPHRASE_FILE). No passphrase: HR is left out and the super admins are alerted.
Restore checks the HR tables first (`python -m app.hr.schema --before-upgrade`: a backup from
before HR leaves them to migration 0037), then decrypts and loads the HR data (`--no-hr` to skip)
before upgrading; dev refreshes always use `--no-hr`, and
sanitize_copy removes any HR rows. **Retention**: leavers are archived. Hard delete (hr_delete):
archived only, typing the full name, and not before the day after 5 April of the third year
after the tax year of the last payslip (`employees.deletable_from`), shown on the page.

**Phase 1 (built).** Employees (personal, employment, pay, right to work; list with search and
active/leaver/department filters; add, edit, archive; documents; reminders: probation within 30
days, right to work expiring or follow-up due within 60 days, contract end within 60 days;
activity log). Payroll: pay runs (monthly or weekly) pre-filled from the last payslip or pay
details; earnings, deductions and employer-cost lines; tax and NI entered by hand from Basic PAYE
Tools or the provider; totals, net = gross − deductions, optional cross-check against the
software's net; YTD for the UK tax year; approve and lock; adjustment payslips; PDF; email with
optional AES-256 password (pypdf), dev redirect as usual, send recorded; summary with CSV/Excel.
Letters: four templates (employment, salary, reference, leaver) versioned in `hr.letter_templates`
and edited on the Templates page; generated from an employee with options, addressee and purpose;
preview; PDF and DOCX on letterhead with the signatory; reference HR-LTR-YYYY-NNNN; issued letters
logged and kept (encrypted).

**Phase 2 (designed, not built).**
- *Leave and absence.* Tables `hr.leave_years` (employee, leave year start, entitlement in hours
  and days, carry-over in/out, adjustments), `hr.leave_requests` (type: holiday, unpaid,
  compassionate, parental; dates, half days, hours, status requested/approved/declined/cancelled,
  approver, comments) and `hr.absences` (sickness and other: dates, reason, fit note document,
  SSP qualifying days, return-to-work notes). Entitlement: UK statutory 5.6 weeks pro-rata:
  5.6 × contracted days per week (capped at 28 days), or 12.07% of hours worked for irregular-
  hours and part-year workers (leave year from 1 April 2024 rules), with a company leave year
  setting and bank holidays included or extra. Carry-over: up to a set number of days (and the
  statutory cases: sickness, family leave). Balances = entitlement + carried − taken − booked.
  Approvals by the line manager (Employee.line_manager) or HR, with email notices. Team
  calendar: a month view of approved leave and absences, filterable by department, with
  conflicts flagged. Sickness feeds the payslip as SSP suggestions (still entered by hand) and
  Bradford-factor style reporting.
- *Employee self-service.* A new role `employee` (no core permissions; `hr_self` only),
  linked through Employee.user_id. Pages under `/me`: their own payslips (PDF, logged), their
  letters, their leave balance and requests, and requests for a letter (which HR approves and
  issues). Every query is scoped to `employee.user_id == current user`, with tests that one
  employee can never read another's records. Sensitive fields stay masked for them too, with
  their own reveal.

## 18. Decisions of 11 October 2026

**Profit & Loss.** Returns never reduce COGS (returned units aren't resold): COGS = units
shipped × cost; a return shows only as its refund. Amazon fees are shown including VAT by
default, with Filters.fee_vat = "excl" dividing fees (not reimbursements) by 1 + the UK VAT
rate. Storage = Amazon's storage and aged-inventory fees plus `storage_costs` (one GBP amount per
month, entered on the P&L page, spread evenly over the month's days, account-level, counted in
the all-marketplaces view only; permission storage_costs.edit). These close the open points of
section 16.

**Freight.** Volumetric weight for every method is L × W × H ÷ divisor; DIVISOR_SEA defaults to
6000. Supplier.volumetric_divisors (JSON, forwarders) overrides per method; the server picks the
destination's forwarder (or the shipment's) when a destination is new or its method changes.

**HR.** Employee.pension ("none" / "scheme"), "none" by default: pension fields, lines, YTD rows
and summary columns appear only with "scheme"; PENSION_RELIEF stays for later. Payslips are
emailed unprotected (the password step and pypdf encryption are gone; pypdf stays for tests).
HR files stay in HR_UPLOAD_DIR (`<UPLOAD_DIR>/hr`).

**eBay.** Reporting only: units sold, with history from the APIs. eBay sales never feed
DailySales, so forecasts, days left and reorder suggestions ignore them, and they reduce no
stock (a separate storage module will come later). The production keyset is exempt from
Marketplace Account Deletion notifications ("I do not persist eBay data"), so no endpoint is
built (0041's table is dropped by 0042) and buyer data is never kept: app/services/ebay_privacy.py
strips every order to a whitelist (order/line references, SKU, item, quantity, line price and
currency, dates, status, refund amounts) in Client.orders and again in import_order;
tests/test_ebay_privacy.py checks the database (what backups hold) and the logs for planted buyer
details, and pins the eBay tables' columns; scripts/ebay_privacy_check scans and cleans stored
data. Dev shares the production keyset (eBay allows one), with its own RuName, token key and
tokens; dev never syncs on a schedule, only by the Sync buttons (app/services/manual_sync.py:
one at a time, each kind at most every MANUAL_SYNC_MIN_MINUTES, API calls counted; 14 October
2026).

**First production release.** Release soon, with the usual checks: the full test suite and the
three GitHub checks green on dev, a rehearsal on dev with live data (`deploy.sh dev dev
--rehearse`), then the pull request into main, tag and production deploy (GUIDE section 8).

**Working together.** Each person or tool has its own GitHub account and branch; changes merge
into dev one at a time through pull requests; nobody edits dev directly at the same time.

**Not started.** The module restructure (splitting channels into modules) is undecided: revisit
after eBay is live in production.
