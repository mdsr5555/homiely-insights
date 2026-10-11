# Homiely Insights: audit of dev and plan for separate marketplaces

Written 10 October 2026 for the owner. No code was changed for this document. Plain English
first; the technical detail for a developer follows each section.

**Where things stand.** Production runs **v0.4.1**. Dev is **40 commits ahead**: about 19 are
reviewed work from earlier sessions (tags, roles, Returns, menus, Asana, test progress,
Supplier Agreement), and **21 commits made on 8–10 October** that hadn't been reviewed:
calculated ready dates and new attachments, shipment freight costs and Freight Forwarder
Agreements, the Master Product Catalogue, and the eBay integration. Releasing dev would take
production from database version **0019** to **0035** (16 database changes, 0020–0023 from the
reviewed work and 0024–0035 from the new commits).

## Contents

- [The short version](#the-short-version)
- [Part 1: health check of dev](#part-1-health-check-of-dev)
- [Part 2: how it works today](#part-2-how-it-works-today)
- [Part 3: target architecture: each marketplace a separate module](#part-3-target-architecture-each-marketplace-a-separate-module)
- [Part 4: eBay rate-limit fix plan](#part-4-ebay-rate-limit-fix-plan)
- [Part 5: migration and release plan](#part-5-migration-and-release-plan)
- [Questions to answer before implementation](#questions-to-answer-before-implementation)

---

## The short version

1. **The tests and security scans have not been run for this audit.** This PC has no Python
   and Docker can't start here, so nothing could be run locally. GitHub runs the same checks
   on every push to dev; the exact commands to run them on the server are in Part 1. Until
   they're green, treat dev as unverified.
2. **The new code is careful and well tested** (566 tests in total, about 3,000 lines of new
   tests). I found **no hard-coded secrets**, eBay tokens are encrypted, and the database
   changes are almost all additions. A rehearsal on a copy of production's data is **likely to
   pass**: production has no eBay or catalogue data yet, so the heavier data steps have
   nothing to work on.
3. **Things to fix before releasing** (Part 1, findings F1–F6): the Returns access change
   contradicts your earlier decision and is only half applied; eBay sales don't count in
   forecasts or reorder suggestions although PLAN.md says all channels do; eBay orders don't
   reduce Storage; eBay listings can be mapped in two different places; one database change
   (0035) runs live app code, which makes it fragile in future; and eBay's required "account
   deletion" notification isn't handled here.
4. **Why eBay keeps hitting its limit.** Our own eBay usage is small: about 3–10 calls a day to
   the API that has the 5,000-a-day limit (the "Trading" API), and a few dozen to the order API,
   which allows 100,000. The limit is counted **per developer keyset, across everyone using it**.
   The setup reuses an **existing** keyset, so the most likely cause is other software (or dev,
   production and diagnostics all) sharing that keyset's allowance. This can't be confirmed
   without eBay's usage report, so the first fix is to **measure** (Part 4).
5. **The target design** (Part 3) keeps the core (products, suppliers, orders, shipments,
   storage, forecasts, users) separate from each marketplace. Amazon, eBay and later TikTok Shop
   become self-contained modules with their own database area, jobs, rate limiter and settings,
   switched on or off with one setting, and removable without breaking the rest.
6. **The plan** (Part 5): first release a **fixed, reviewed dev with eBay switched off in
   production** (v0.5.0), then fix and switch on eBay, then restructure in small
   expand-then-contract releases, each rehearsed on live data.

---

## Part 1: health check of dev

### 1.1 Tests and CI checks: not run

| Check | Result | Why |
|---|---|---|
| Full test suite | **Not run** | No Python on this PC; Docker Desktop can't start (Windows Subsystem for Linux isn't installed). |
| Migrations on an empty database (up, down, up) | **Not run** | Same. |
| pip-audit, Bandit, Gitleaks, Trivy | **Not run** | Same. |

GitHub Actions runs all of these on every push to dev (tests, migrations, security), plus a
new eBay PostgreSQL test added in these commits. Check the latest run at
<https://github.com/mdsr5555/homiely-insights/actions>. To run them on the server, in dev:

```
cd /opt/homiely-dev
/opt/homiely-dev/scripts/deploy.sh dev
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
docker compose run --rm --no-deps web sh -c "pip install -q pip-audit bandit && pip-audit -r requirements.txt; bandit -r app worker scripts -q --severity-level high --confidence-level medium"
docker run --rm -v /opt/homiely-dev:/repo zricethezav/gitleaks:latest detect --source /repo --redact -v
```

What I checked by reading instead: `cryptography>=50,<51` exists on PyPI (50.0.2), so the new
dependency installs; the CI file gained a PostgreSQL eBay test; no `__pycache__` files are in git.

### 1.2 What the 21 commits do

| Area | Commits | What it does |
|---|---|---|
| **Order forms and dates** | 3dc7f6c, 7e06427, 39efcc9, c358645 | Expected ready date calculated from the deposit date + lead time; new attachments box; optional cartons in the agreement; three shipping wordings; labelling fee as amount or %; stricter form validation; production lines need name, colour, size and material. |
| **Shipment freight and documents** | dac497b, 7e06427, d34a1bc, 641adb7 | Freight costs per shipment and destination (method, weights, pickup fees), carton-level tracking numbers, a **Freight Forwarder Agreement** (PDF and Word), signed agreements and general shipment attachments (PDF, Word, Excel, images), a required forwarder on new shipments, a separate Amazon Reference ID. |
| **Returns access** | 641adb7 | Inventory managers lose the Returns tab (see 1.4). |
| **Master Product Catalogue** | d9800e3, 33b7f10, a0c14e8, d687d56, 4c5a775 | Master products (your own SKU list, independent of marketplaces), optional product groups, barcodes; marketplace listings mapped to master products with suggestions and an audit trail; Stock shows one card per master product; orders and shipments can use master products. |
| **eBay** | 39efcc9, 62a6f78, c358645, 81f4cd7, 3b95866, 162e2be, e96db77, 15da84d, 6895c15, ecf86ee, dd64668 | Seller OAuth connection, encrypted credentials, listings import, two years of order history, net units sold after cancellations and refunds, mapping eBay listings and variations to master products, eBay rows in Stock's Units sold table, a durable job queue, diagnostics and dev-only reset scripts. Docs: `docs/EBAY.md`, `docs/EBAY_SYNC_REVIEW.md`. |

### 1.3 Findings

Ranked: **High** = fix before production, **Medium** = fix soon, **Low** = tidy-up.

| # | Severity | Finding | Suggested fix |
|---|---|---|---|
| F1 | High | **Returns access** contradicts the earlier decision (all roles) and is half applied: inventory managers can't open `/returns` but still see each SKU page's Returns section and an "All its returns" link that leads to "not allowed". | Your choice (question Q1); then make the SKU page match. |
| F2 | High | **eBay sales don't reach forecasts, days-left or reorder suggestions.** They're shown in Stock's Units sold table only; `daily_sales` (which forecasts read) gets no eBay rows. PLAN.md (section 6) says totals, forecast and stock status "use all channels combined". If eBay is a real share of sales, reorder suggestions are too low. | Decide (Q3). The target design feeds normalised channel sales into the core. |
| F3 | High | **eBay orders don't reduce Storage.** No eBay code writes a storage movement. If eBay orders ship from your storage unit, Storage and days-left are overstated. | Decide (Q4); record eBay dispatches as storage movements per master SKU. |
| F4 | High | **eBay account deletion notifications** (required by eBay for production keysets) aren't implemented; `docs/EBAY.md` says to use "existing external handling". Going live without it risks the keyset being disabled. | Confirm what handles it today (Q6), or add the endpoint. |
| F5 | Medium | **Two mapping systems for eBay.** Manual links in `marketplace_listings` (provider `ebay`) and synced links in `ebay_product_mappings`. The docs say legacy links "remain intact" and aren't replaced, so the same eBay item can be mapped twice, possibly to different products. | One mapping table per channel (Part 3); migrate and retire the other. |
| F6 | Medium | **Migration 0035 imports live app code** (`app.services.ebay_identity.consolidate`). If that module changes later, rebuilding the database from scratch (CI, a new server) runs new code against an old schema. | Copy the function into the migration (frozen) before release. |
| F7 | Medium | **Stand-in SKUs in the `skus` table.** Master-only products get rows like `~homiely:12:3f…` (`catalogue_only = true`) so orders and shipments keep working. Every Amazon query must filter them out; one forgotten filter shows them in Amazon screens or syncs. Tests cover the main pages only. | Fine short-term; in the target design orders and shipments point at master products directly. |
| F8 | Medium | **Rate-limit visibility.** Usage isn't measured, dev and production can share the same keyset, and a quota error pauses scheduled syncs until someone retries by hand (good), with no reset time shown. | Part 4. |
| F9 | Low | Migration 0025 adds a new agreement-terms version that **replaces any custom shipping clauses** a super admin saved (other clauses are kept). | Mention in the release notes; re-apply custom wording after. |
| F10 | Low | Migration 0024 deliberately gives orders whose old ready date was on or before the order date a lead time of 0 or −1 (tested). Their dates don't change, but their next edit asks for a lead time. | Fine; mention in the release notes. |
| F11 | Low | **Code style.** Much of the new code packs several statements per line with semicolons (e.g. `app/services/ebay.py`, `catalogue.py`, migrations 0030–0035), unlike the rest of the codebase. It works but is harder to review and change safely. | Reformat (no behaviour change) when those files are next touched. |
| F12 | Low | **Downgrades.** 0034's downgrade fails if an eBay connection has no seller ID; 0035's refuses once consolidation archives exist. Both are intentional, but rolling back after eBay data exists means **restoring the pre-deploy backup**, not a downgrade. | Already the documented rule; keep pre-deploy backups. |
| F13 | Low | **Test gaps:** no test that eBay jobs never sync on a schedule in dev, none counting API calls per sync, none for Returns on the SKU page per role. Otherwise coverage is good (17 new test files). | Add with the fixes. |

**Security** (no high-severity issue found by reading):

- **Secrets:** none hard-coded. eBay credentials come from `.env` or an encrypted settings row, and tokens are encrypted with a separate key per environment (`EBAY_TOKEN_KEY`).
- **OAuth:** the state is random, bound to the session, single-use and expires. Callback codes are stripped from logs. eBay error messages are redacted before logging.
- **Backups:** they contain the encrypted tokens, but the key lives only in `.env`. Restoring onto a new server needs that `.env` (already noted in `docs/EBAY.md`; add it to your password manager).
- **Bandit:** it will report medium items (XML parsing of eBay responses, which is guarded against DTDs). CI fails only on high, so these won't block.

**Conflicts with PLAN.md:**

- **Channels in forecasts:** section 6 says all channels count in forecasts and stock status; they don't (F2).
- **Stock table wording:** section 9 says channels without sales show "0"; the code now shows "Not configured yet" or "Not synced yet". The code is better, so update the plan.
- **Section 14 vs earlier sections:** section 14 (Master Product Catalogue) supersedes parts of sections 6 and 9, but those earlier parts weren't rewritten, so the plan contradicts itself in places.

### 1.4 Returns access: which to keep?

Earlier decision (v0.4 batch): **every role** can view Returns. Commit 641adb7 changed it to
**super admins, admins and read-only** (inventory managers excluded) and hid the tab from
them, but left their SKU pages showing returns. See question Q1.

### 1.5 Database changes 0024–0035: production safety

| # | What it does | Rewrites data? | Locks / time | Downgrade |
|---|---|---|---|---|
| 0024 | Lead time = ready date − order date where missing | Small UPDATE on orders | Seconds | No-op (declared) |
| 0025 | New agreement-terms version with the three shipping clauses | Inserts one row (only if terms were saved) | Instant | No-op (declared) |
| 0026 | Freight columns on shipments and legs, Amazon Reference ID, `other` destination | No | Brief; new foreign key on `shipment_legs` (small table) | Yes |
| 0027 | Pickup fees, chargeable basis, carton numbers on tracking | No | Brief | Yes |
| 0028 | Signed freight agreement table | No | Instant | Yes |
| 0029 | General shipment attachments; copies 0028's rows; **keeps** the old table | Copy | Instant | Yes (keeps newest per shipment) |
| 0030 | Master product tables; `master_variant_id` on skus and shipment lines; every Amazon SKU copied into `marketplace_listings` as unmapped | Insert from `skus` (hundreds of rows) | Seconds; index builds lock writes briefly | Yes (drops catalogue) |
| 0031 | Product groups, barcodes, Show in Stock; `master_variant_id` on order lines and **daily_sales**; stand-in SKUs | Python loop per master product (none in production) | Seconds: new nullable column and index on `daily_sales` (largest table); the foreign key is checked over all rows | Yes |
| 0032 | Seven eBay tables | No | Instant | Yes (drops eBay data) |
| 0033 | Encrypted eBay configuration; labelling fee type | No | Instant (constant default) | Yes |
| 0034 | eBay seller ID optional; connected accounts must reconnect | Small UPDATE (no rows in production) | Instant | Fails if identity-free accounts exist |
| 0035 | eBay identity consolidation, archives, one pending job per kind | **Consolidation** (no eBay rows in production); takes an EXCLUSIVE lock on four eBay tables | Instant in production | Refuses if archives exist |

**Dropped or renamed columns:** none in upgrades (the migration guard would have refused). Old
tables (`supplier_tags`, `shipment_signed_agreements`) are kept for a later contract step.

**Will a rehearsal on a live-data copy pass?** Likely yes. Production has no eBay accounts,
no master products and only a few hundred SKUs, so the heavy steps (0030 copy, 0031 loop,
0035 consolidation) do very little. The two things that could fail are environmental: the
`.env` must contain a valid `EBAY_TOKEN_KEY` if any eBay variable is set (start-up checks it),
and migration 0035 imports app code that must match (it does today). Run it to be sure:

```
/opt/homiely-dev/scripts/deploy.sh dev dev --rehearse
```

---

## Part 2: how it works today

### 2.1 Master Product Catalogue

**In plain English.** A **master product** is your own record of a thing you sell, e.g.
"10" Oval Bread Basket, beige, 2-pack", with its own **master SKU**, barcode, colour, size,
material, pack quantity and dimensions. It doesn't depend on any marketplace. Each Amazon or
eBay **listing** is a separate record, and you **map** a listing to a master product
(confirmed by a person, with a reason, audited). Many listings can point at one master
product. Stock shows one card per master product.

```
                 product_groups (optional, e.g. "Bread baskets")
                          │
   master_products ──< product_variants (MASTER SKU: name, colour, size, barcode, pack, show_in_stock)
   (legacy family)        │        │
                          │        └──< product_identifiers (GTIN, …)
         ┌────────────────┼──────────────────────────────────────────────┐
         │                │                                              │
 marketplace_listings     skus.master_variant_id               ebay_product_mappings
 (provider amazon/ebay,   (Amazon SKUs, plus stand-in          (eBay variation → master
  region, account,         "~homiely:…" rows for master-        product; synced eBay
  listing key, status,     only products)                       identities)
  mapping_status)                │
         │                purchase_order_lines.master_variant_id
         │                shipment_lines.master_variant_id
  product_mapping_history daily_sales.master_variant_id (added, not yet filled by syncs)
```

**How master SKUs are created.** By hand on **Products → Master Products** (Add), or by
importing a list (`import_listings`). They start as `draft`; status can be active, inactive or
archived. Migration 0030 copied every existing Amazon SKU into `marketplace_listings` as
**unmapped**, so nothing is mapped automatically.

**How listings are mapped.**

- **Amazon:** `marketplace_listings` rows (`provider = amazon`), refreshed from the listings sync (`mirror_amazon`). An admin confirms the mapping. Suggestions come from GTIN first, then ASIN, then SKU, and there's a review screen.
- **eBay:** two routes (F5). Synced eBay variations are mapped in `ebay_product_mappings` on Products → eBay Products. Manual eBay links can also exist in `marketplace_listings`.

**What uses master SKUs and what still uses marketplace SKUs:**

| Feature | Uses | Notes |
|---|---|---|
| Stock tab | **Master products** | One card per master product. Amazon stock and sales come from the mapped Amazon SKUs, combined without double-counting a shared FNSKU pool. eBay sales are added as their own row. |
| Amazon sales (`daily_sales`) | Amazon SKU | `master_variant_id` exists but the sync doesn't fill it; Stock sums the SKUs mapped to the master. |
| eBay sales | eBay variation → master | Calculated live from `ebay_order_lines`; not stored per day. |
| Forecasts, days left, reorder suggestion | **Amazon SKU only** | Per source SKU, summed for the master card; eBay isn't included (F2). |
| Purchase orders and shipments | Amazon SKU **or** master product | Master-only products use a stand-in SKU row (F7). |
| Storage ledger | SKU (Amazon or stand-in) | eBay orders don't touch it (F3). |
| Returns | Amazon SKU | Amazon returns only; matched by seller SKU or ASIN. |

### 2.2 eBay integration

**In plain English.** You connect an eBay seller account once (eBay sign-in). After that the
worker can import your **active listings** once a day and your **orders** every two hours,
going back up to two years the first time. eBay isn't used to change anything: everything is
read-only. In production it does nothing on a schedule unless `EBAY_SYNC_ENABLED=true`.

**APIs and endpoints:**

| Purpose | API | Endpoint / call | How often |
|---|---|---|---|
| Sign-in and tokens | OAuth | `POST /identity/v1/oauth2/token` (authorisation code, refresh) | Once at connection; a refresh about every 2 hours while syncing |
| Verify the connection | Sell **Fulfillment** (REST) | `GET /sell/fulfillment/v1/order?limit=1` | Once per connection |
| Listings and variations | **Trading** (XML) | `GetMyeBaySelling` (ActiveList, 200 per page, `DetailLevel=ReturnAll`) | Daily (scheduled) or on demand |
| Orders | Sell **Fulfillment** (REST) | `GET /sell/fulfillment/v1/order` by creation date and by last-modified date, 200 per page, 30-day windows | Every 2 hours (scheduled) or on demand |
| Diagnostics only | Sell **Inventory** (REST) | `GET /sell/inventory/v1/inventory_item`, `/offer` (limit 1) | Only when the diagnostics script runs |

**Auth flow:**

1. An admin clicks **Connect eBay account**.
2. The app redirects to eBay sign-in with a random state tied to the session, using the RuName.
3. eBay redirects back to `/ebay/callback`.
4. The app swaps the code for tokens and makes one Fulfillment call to prove access.
5. The tokens are stored **encrypted** (Fernet, `EBAY_TOKEN_KEY`).
6. Access tokens are refreshed 5 minutes before they expire; a failed refresh marks the account "reconnect required".

**Jobs:**

- `ebay_queue` runs every 30 seconds, but only does anything when a job is queued.
- `ebay_schedule` runs every 2 hours and queues a sales job each time, and a listings job if the last one is over a day old. It does this only if `EBAY_SYNC_ENABLED=true`.
- There is one eBay job at a time (a database lock), and at most one pending job per account and kind.

**Calls per sync, for example 400 active listings and 30 orders a day:**

| Job | Calls |
|---|---|
| Listings refresh | ⌈400 ÷ 200⌉ = **2 Trading calls** |
| Sales sync (normal) | 1 creation window + 1 modified window = **2 Fulfillment calls** (+1 per extra 200 orders) |
| First history import | 24 monthly windows + modified windows ≈ **30 Fulfillment calls** |
| Token refresh | about **12 OAuth calls a day** while syncing every 2 hours |
| **A normal day** | **about 2–5 Trading calls**, about 24 Fulfillment calls, about 12 OAuth calls |

**eBay's documented limits** (per application keyset, all users combined; they reset daily):

| API | Default daily limit | Our typical daily use |
|---|---|---|
| Trading (GetMyeBaySelling) | **5,000 calls/day** per application; higher after an Application Growth Check ([eBay community, staff answer](https://community.ebay.com/forum/talk-to-your-fellow-developers-57970/topic/issue-with-trading-api-calls-and-rate-limit-error-165467/); [api-call-limits](https://developer.ebay.com/develop/get-started/api-call-limits)) | 2–5 |
| Sell Fulfillment (getOrders) | **100,000 calls/day** (2,500,000 for "eBay compatible" applications); page size up to 200 ([Fulfillment overview](https://developer.ebay.com/api-docs/sell/fulfillment/overview.html)) | about 24 |
| Error when exceeded | Trading **error 518** "Call usage limit has been reached"; REST **HTTP 429** | |
| Usage report | Analytics API `getRateLimits` shows each API's limit and use ([getRateLimits](https://developer.ebay.com/api-docs/developer/analytics/resources/rate_limit/methods/getRateLimits)) | not used yet |

(eBay's own limits page blocked automated reading; the 5,000/day Trading figure is from eBay
staff answers in their community forum. Confirm it in your developer account.)

**Why the limit keeps running out.** Checked against each usual cause:

| Possible cause | Found? |
|---|---|
| Per-item calls in a loop | **No.** Listings and orders are fetched 200 per page; each item is processed locally. |
| Full re-fetch every time | **Partly.** Listings are fully re-read daily (2 calls, harmless). Orders are incremental (only new or changed since last time). |
| Retries without backoff | **No.** Network/5xx errors retry 4 times with exponential backoff; 429 and 518 stop immediately without retrying. |
| Overlapping jobs | **No** within one environment (database lock, one pending job per kind). |
| Dev and production both syncing | **Possible.** Each environment has its own worker. If both are connected with the **same keyset**, they share one daily allowance. Dev's copy of production loses its tokens on refresh, but dev can be connected separately. |
| Shared keyset | **Most likely.** The setup reuses your **existing** production keyset, and the limit is per keyset across every app and tool using it. If another tool (a listing or repricing tool, an older integration) uses that keyset, it consumes the 5,000 Trading calls. Earlier versions also called `GetUser` at every connection attempt and diagnostics, which hit 518 repeatedly. |

Conclusion: our own steady use is far below every limit. Measure first with `getRateLimits`
(Part 4), then give each environment its own keyset if it's shared.

### 2.3 How eBay orders affect stock

**They don't.** eBay orders are used only to count units sold. Nothing reduces Storage, and
eBay sales don't count in days-left or reorder suggestions. If you fulfil eBay orders from
your storage unit (FBM), Storage stays too high until someone records a manual count. See Q3
and Q4.

---

## Part 3: target architecture: each marketplace a separate module

### 3.1 The idea in plain English

The app has two layers:

- **The core** is what's true whatever you sell on: master products, suppliers, purchase orders, shipments, storage, forecasting, users and roles, tags, the activity log.
- **Channels** are Amazon, eBay and later TikTok Shop. Each one fetches its own listings, sales, stock and returns, and **translates** them into the same few simple facts for the core: "this master SKU sold 5 units for £60 on eBay on 9 October", or "Amazon holds 120 of this master SKU".

The core never reads a channel's own tables, and channels never touch each other. Switching a
channel off (one setting) hides its pages and stops its jobs; the rest of the app keeps
working. Removing it entirely is a documented procedure.

```
              ┌────────────────────────── CORE (public schema) ──────────────────────────┐
              │ master products · suppliers · purchase orders · shipments · storage      │
              │ forecasting · users/roles · tags · activity · backups                    │
              │                                                                           │
              │  channel_facts:  channel_daily_sales (master SKU, channel, day, units, £) │
              │                  channel_stock       (master SKU, channel, location, qty)│
              │                  channel_returns     (master SKU, channel, day, units)   │
              │                  channel_registry    (code, enabled, display name)       │
              └───────────────▲───────────────▲───────────────▲───────────────────────────┘
                              │ adapter API   │               │   (only normalised facts go up;
                              │               │               │    master SKU lookups come down)
             ┌────────────────┴──┐  ┌─────────┴─────────┐  ┌──┴──────────────────┐
             │ app/channels/     │  │ app/channels/     │  │ app/channels/       │
             │   amazon          │  │   ebay            │  │   tiktok (later)    │
             │ schema: amazon.*  │  │ schema: ebay.*    │  │ schema: tiktok.*    │
             │ listings, stock,  │  │ accounts, tokens, │  │ …                   │
             │ orders, returns,  │  │ listings, orders, │  │                     │
             │ inbound, mapping  │  │ mapping, usage    │  │                     │
             │ own jobs, limiter │  │ own jobs, limiter │  │ own jobs, limiter   │
             │ own settings/pages│  │ own settings/pages│  │ own settings/pages  │
             └───────────────────┘  └───────────────────┘  └─────────────────────┘
```

### 3.2 Technical design

**Package layout:**

```
app/core/            models and services that are channel-agnostic (today's orders, shipments, storage, forecast…)
app/channels/
  base.py            ChannelAdapter protocol, registry, facts API
  amazon/            __init__.py (registers), models.py (schema amazon), client.py, sync.py,
                     mapping.py, routes.py, templates/, jobs.py, settings.py, migrations/
  ebay/              same shape
  tiktok/            later
```

**The adapter contract** (`app/channels/base.py`, the only thing the core imports):

```python
class ChannelAdapter(Protocol):
    code: str                                   # "amazon", "ebay"
    display_name: str
    def settings_ok(self) -> bool               # credentials present and valid
    def jobs(self) -> list[JobSpec]             # scheduler entries (name, trigger, budget)
    def routers(self) -> list[APIRouter]        # its own pages, mounted only if enabled
    def unmapped_listings(self, db) -> list[ListingRef]           # for the review screen
    def suggest(self, db, listing: ListingRef) -> list[Suggestion]  # by SKU/GTIN/title
    def map_listing(self, db, listing: ListingRef, master_sku_id: int, user, reason) -> None
    # Facts are pushed by the channel's own jobs through core.facts.* (write-only API):
    #   facts.record_daily_sales(channel, master_sku_id, day, units, revenue, currency)
    #   facts.record_stock(channel, master_sku_id, location, available, reserved, inbound)
    #   facts.record_returns(channel, master_sku_id, day, units, reason_counts)
    #   facts.record_dispatch(channel, master_sku_id, units, from_storage=True)  # Storage ledger
```

**Rules**, checked by a test that scans imports:

- The core never imports `app.channels.<x>.*` except through `base.registry`.
- No channel imports another channel.
- Channels write to the core only through `core.facts`, never to core tables directly.

**Databases.** One PostgreSQL database with a **schema per channel**: `amazon.*`, `ebay.*`,
later `tiktok.*`. The core stays in `public`. Moving today's tables is a fast metadata change
(`ALTER TABLE … SET SCHEMA`).

**Migrations.** Each channel gets its own Alembic version table, using a separate branch with
`version_table_schema`. A channel can then be upgraded, downgraded or removed without
touching the core's history.

**Mapping.** Each channel keeps its own mapping table in its schema (e.g.
`ebay.listing_map(variation_id → master_sku_id, status, confirmed_by, reason)`). This replaces
today's shared `marketplace_listings` plus `ebay_product_mappings` (F5).

**Settings.** `ENABLED_CHANNELS=amazon,ebay` turns channels on. Each channel reads only its
own variables (`AMAZON_*`, `EBAY_*`). A disabled channel registers no jobs, routes or menu
items, and its facts are hidden from Stock (history kept).

**Rate limiting.** Each channel has a limiter object (token bucket per API plus a daily
budget) that every outbound call goes through. Calls are counted in
`<channel>.api_usage(day, api, calls, errors_429, errors_quota)`. A usage page shows today
against the budget. Jobs stop when they reach 80% of the budget, and resume after the reset.

**Unmapped review screen.** One page (Products → Unmapped listings) lists every enabled
channel's unmapped listings through `adapter.unmapped_listings`. Suggestions come in this
order: exact barcode (GTIN), then exact SKU, then normalised title similarity (trigram). Each
mapping needs a confirmation and is logged.

**What the core uses:**

- **Forecasts and stock status:** `channel_daily_sales` summed over enabled channels, per master SKU (your choice per channel, Q3).
- **Pipeline:** `channel_stock` plus Storage, Transit and Production.
- **Returns pages:** `channel_returns`.
- **Purchase orders, shipments and storage:** they point at **master SKUs**, retiring the `~homiely:` stand-in SKUs (F7).

### 3.3 Uninstalling a channel

1. **Disable it:** set `ENABLED_CHANNELS` without it and deploy. Its jobs, pages and menu items disappear, and the facts it reported are hidden in Stock (but kept).
2. **Revoke access:** disconnect the account in the channel's settings first, and revoke the app in the marketplace's own account settings.
3. **Archive:** take a backup. Then `pg_dump --schema=<channel>` to a file kept with the backups.
4. **Choose what happens to its history in the core:**
   - **Keep** (default): the channel's past sales stay in `channel_daily_sales`, so old forecasts stay explainable.
   - **Purge**: `DELETE FROM channel_daily_sales/stock/returns WHERE channel = '<x>'`, done by a script with confirmation.
5. **Drop it:** run the channel's own downgrade to base, which drops its schema. This is done with `--allow-destructive` and only after a rehearsal.
6. **Clean up:** remove its variables from `.env`, and remove its package in a later release.

---

## Part 4: eBay rate-limit fix plan

Ranked by impact for the effort:

| # | Change | Impact | Effort |
|---|---|---|---|
| 1 | **Measure first.** Call Analytics `getRateLimits` once an hour (1 call, its own allowance); store and show each API's limit, use and reset time on an eBay usage page. Count our own calls per API per day. | Shows whether we or another user of the keyset consume the quota. | S |
| 2 | **One keyset per environment.** Separate eBay keysets (or at least separate App IDs) for production and dev; dev uses the **sandbox** unless testing a real connection. Confirm no other software uses production's keyset. | Removes the most likely cause. | S (eBay account work) |
| 3 | **No scheduled eBay sync on dev.** Already the default (`EBAY_SYNC_ENABLED=false`); make dev **refuse** to schedule even if set, and require `--once` for manual tests, as for Amazon. Tokens are cleared when dev is refreshed from production (already done). | Stops accidental double use. | S |
| 4 | **Per-API daily budget with backoff.** A limiter in front of every call: e.g. Trading 500/day budget for us, Fulfillment 10,000/day; at 80% pause scheduled jobs; on 429 or 518 wait until the reset time from `getRateLimits` instead of "retry by hand". | Never hits the hard limit; recovers by itself. | M |
| 5 | **Incremental listings.** Only refresh listings changed since the last run (`GetSellerList` with `EndTimeFrom`/`ModTime` filters, or the Inventory API for listings managed there); keep the full daily snapshot weekly. | Listing calls fall by about 80% at scale; small today. | M |
| 6 | **Lighter listing payloads.** Use `DetailLevel=ReturnSummary` or `OutputSelector` to fetch only the fields we store. | Faster, smaller responses; same call count. | S |
| 7 | **Reports instead of pages, where they exist.** For large histories, eBay's Feed API (`sell/feed`) order and inventory reports replace many paged calls with one file download. | Large saving only above about 10,000 orders or listings. | M |
| 8 | **Application Growth Check.** Apply only if measurement shows our own use approaching 5,000 Trading calls a day. It's free, but approval isn't guaranteed. Today our use is about 0.1% of the limit, so it isn't needed. | Raises the ceiling. | S (paperwork) |

---

## Part 5: migration and release plan

Each release below follows the same steps:

1. A branch on dev, with tests and the GitHub checks green.
2. A **rehearsal** on a live-data copy: `deploy.sh dev <ref> --rehearse`.
3. A pull request to main and a release tag.
4. The production deploy (which backs up first, checks CI and rolls back on failure).

The rollback is the previous tag, plus the pre-deploy backup if a database change must be
undone. Effort: S = a day or less, M = 2–4 days, L = 1–2 weeks of developer time, plus your
testing.

| Release | Contents | Effort | Risk | Rollback |
|---|---|---|---|---|
| **R0** (no code) | Run the CI checks and the test suite on dev (Part 1.1); answer the questions below. | S | None | — |
| **R1 = v0.5.0** "reviewed dev" | Fix F1 (Returns, as you choose), F6 (freeze 0035's code), F13 test gaps; correct PLAN.md (F2 wording, section 9 vs 14); add `ENABLED_CHANNELS` **just as an on/off switch** and release with **eBay off** in production; release notes for F9/F10. Rehearse 0020–0035 on live data. | M | **Medium** (16 database changes, large UI changes) | Previous tag v0.4.1 plus restore the pre-deploy backup (downgrade isn't enough once 0035 runs). |
| **R2 = v0.5.1** "eBay safe to switch on" | Part 4 items 1–4 (usage page, per-environment keyset, dev guard, budget and backoff); F4 (account deletion: exempt, no buyer data kept; done 11 October 2026); then switch eBay on in production for **reporting only**. | M | Low–Medium | Switch eBay off; no database change needed. |
| **R3 = v0.6.0** "expand: channel facts" | Add `channel_registry`, `channel_daily_sales`, `channel_stock`, `channel_returns`, `core.facts` API and the adapter base. Amazon and eBay **also** write facts (double writes); nothing reads them yet; a nightly check compares old and new figures. | L | Low (additive) | Previous tag; the new tables are ignored. |
| **R4 = v0.6.1** "move code" | Move Amazon code into `app/channels/amazon`, eBay into `app/channels/ebay`, register through the adapter; same tables, same behaviour; the import-rules test. | L | Medium (large moves, no data change) | Previous tag. |
| **R5 = v0.7.0** "switch reads" | Stock, forecasts, returns and the Overview read `channel_*` facts per master SKU; eBay sales count in forecasts if you choose (Q3); eBay dispatches reduce Storage if you choose (Q4); purchase orders and shipments use master SKUs directly. | L | **Medium–High** (forecast numbers change) | Feature flag back to old reads for one release. |
| **R6 = v0.7.1** "schemas" | `ALTER TABLE … SET SCHEMA amazon / ebay`; per-channel Alembic branches; one mapping table per channel (migrate `marketplace_listings` and `ebay_product_mappings`, F5). | M | Medium | Downgrades move tables back (metadata only). |
| **R7 = v0.8.0** "contract" | After one full release cycle: drop the retired tables (`supplier_tags`, `supplier_tag_links`, `shipment_signed_agreements`, the stand-in `~homiely:` SKUs, the old mapping tables) with `--allow-destructive`, each rehearsed. | S | Low | Restore the pre-deploy backup. |
| **R8** (later) | TikTok Shop as a new module using the same contract. | L | Low for the rest of the app | Disable the channel. |

**Release first:** R1, the current dev reviewed and fixed, with eBay switched **off** in
production. It brings everything already built (tags, roles, Returns, agreements, freight,
catalogue) without exposing the unfinished eBay pieces.

**Waits:** switching eBay on (R2) and anything that changes forecast figures (R5).

---

## Questions to answer before implementation

**Q1. Returns access.** Keep the new rule (super admins, admins, read-only; inventory
managers excluded) or the earlier one (all roles)? I'll make the SKU page match either way.

**Q2. What to release first.** Is R1 right: current dev, reviewed and fixed, with eBay
switched off in production until R2?

**Q3. eBay in forecasts.** Should eBay sales count in days-left and reorder suggestions? If
yes, from R5 (and should each channel be switchable in or out of forecasts)?

**Q4. eBay fulfilment.** Are eBay orders shipped from your own storage unit (so Storage
should go down with each eBay sale), from Amazon FBA (Multi-Channel Fulfilment), or a mix?

**Q5. The eBay keyset.** Is the production keyset used by any other tool or service? Can you
create a separate keyset (or use the sandbox) for dev?

**Q6. eBay account deletion notifications.** What currently receives eBay's notifications
for this keyset (another tool, an exemption)? If nothing, it has to be built before eBay goes
live in production.

**Q7. Who made the 21 commits?** They're under your name without a co-author line. Should
future work continue in that tool, here, or both? If both, I'd suggest one at a time, to avoid
the two overwriting each other's half-finished work (as happened on 8 October).

**Q8. Scope of the restructure.** Go ahead with the full plan (R3–R7, about 6–8 weeks of
work), or stop after R2 and revisit when TikTok Shop is close?
