# Homiely Insights: owner's guide

Use **Sync Listings** for listing updates and **Sync Sales** for automatic available history and incremental updates. SKU corrections retain mappings. Resolve flagged mapping conflicts with a reason. Set an administrator account label if needed. Review Links is the third Products tab; the manual listing action records a marketplace identity without creating a product or publishing to eBay. See [migration, audit and dev review](EBAY_SYNC_REVIEW.md).

## Order and shipment updates

The SKU pickers on **New order** and **Move to production** list master products from the
catalogue only (thumbnail, master SKU and name, with search). Amazon and eBay channel SKUs are
never offered; add or map a master product first. Lines already on an order keep their SKU and
stay editable, and archived master products aren't offered.

Anywhere a product has no image (Products, product pages, Stock, Orders, Shipments, pickers)
a grey box placeholder of the same size is shown instead, so lists stay aligned. Mark ready leads to Create shipment. The completion warning appears only after
trying to complete an order, and completion still requires allocated, received units.

Supplier Agreements have separate **Download PDF** and **Download Word (.docx)** buttons.
Both contain the same existing clauses and details. Downloads are generated in memory;
they no longer depend on writing new files to the uploads volume. Previous saved attachments
remain available. If PDF fails, Word can still be downloaded separately.

Initial order planning does not show Product name, colour, size or material inputs.
These are required when moving to Production or editing production specifications.
The catalogue fills these where available; you can edit them and complete missing details.
Move to production shows PO number, supplier, order date and currency in one desktop row.

The shipment form's cards, in order: **Basics** (shipment number, order, forwarder,
reference), **Transport** (mode as a Sea · Air · Rail · Truck switch, vessel, voyage, dispatch
date), **Destinations** (with **+ Add destination** right under the last one) and, last,
**Freight cost and payment** (pickup, fees with their unit inside the box, payment terms, then
the cost summary across all destinations, with a per-unit cost). Each destination card has its
type and a remove × at the top, then FBA shipment ID and FC code side by side, the warehouse
address, contents, carton groups, freight, and delivery and tracking.

New shipments default to Sea. Each destination has its own shipping method, using the same
Sea · Air · Rail · Truck switch: it follows the Transport mode (also when that changes) until
you change it on that destination. Historical destination forwarders remain preserved. An
Other destination needs its full address and does not add stock to the Coventry storage
ledger. Record carton counts, dimensions and gross kg per carton. As you type, each
destination shows:
- **Gross weight** = Σ cartons × kg per carton
- **Volume** (CBM) = Σ cartons × L × W × H cm ÷ 1,000,000
- **Volumetric weight** = Σ cartons × L × W × H ÷ the divisor for that destination's method:
  Sea 6000 (L × W × H ÷ 6000, like air), Air 6000, Rail 3000, Truck 3000 (Express/courier 5000).
  They're set in `.env` (`DIVISOR_SEA`, `DIVISOR_AIR`, `DIVISOR_EXPRESS`, `DIVISOR_RAIL`,
  `DIVISOR_TRUCK`), and a freight forwarder can have its own: Suppliers → the forwarder →
  **Volumetric divisors** (Sea, Air, Rail, Truck; blank = the usual one). A destination keeps the
  divisor it was saved with until its method changes, so older shipments don't change cost.
- **Calculated chargeable** = the higher of gross and volumetric.

The agreed chargeable weight follows the calculated one until you type your own; **Use
calculated weight** copies the calculated weight back in. The USD/kg rate gives the
destination's freight, rounded to cents. The server recalculates every weight and cost when
you save (divisors are always the server's), and a saved destination keeps its divisor unless
its method changes, so editing an older shipment doesn't change its cost by itself.

Pickup required is suggested from the linked order: EXW free delivery or FOB suggests **No**;
EXW without free delivery suggests **Yes**. Unclear terms leave the choice blank. You can
override the suggestion, and editing retains your selection. **Pickup fee** and **Pickup /
collection address** appear only when pickup is **Yes**, and both are required then; the
address starts as the supplier's address (editable). Switching to **No** hides and clears both,
and the fee leaves the totals and the agreement.
Pickup and platform fees each accept USD or a percentage; both percentages apply to **freight
only**, once per shipment. For example, USD 550 freight + 10% pickup (USD 55) + 3% platform
(USD 16.50) = USD 621.50. Existing shipments retain their original per-carton chargeable
calculation and freight-plus-pickup platform basis. Missing historical rates leave totals
pending. Received destination contents stay locked, but their agreed costs can be recorded.
Payment terms offer Before Shipment, Against Copy of Bill of Lading, On Delivery or Other;
Other requires custom wording.

Tracking is entered after saving, using **Add/edit carton tracking** on each destination.
Every carton shows Tracked or Tracking missing, with 50 cartons per page. Existing unassigned
tracking numbers remain visible. Remove assigned tracking before changing carton counts or
sizes; changing gross weight does not remove tracking. Creation has no tracking inputs.

The **Amazon Reference ID** is separate from the FBA Shipment ID. Entering an FBA ID or
clicking Lookup asks Amazon for the available reference using plan identifiers cached by
the normal Amazon sync. If Amazon does not return a reference, enter it manually or retry
after the next sync. The form asks before replacing an entered reference with an API value.

The **Freight Forwarder Agreement** (titled *Freight Forwarding Service Agreement*) follows
`docs/reference/freight-forwarder-agreement-example.docx`: the same sections and clauses in the
same order. It's filled from the shipment (number, mode, vessel, dispatch date, destinations
with addresses, FBA IDs and FC codes, goods, cartons, weights, CBM, charges and payment terms),
the forwarder's supplier record and the Company profile. It's between two parties: the
**Customer** (us, from the Company profile) and the **Freight Forwarder** chosen on the
shipment. The pickup / collection address appears under Collection of Goods when pickup is
required, and the pickup fee only then.
The shipment page shows a checklist; downloads stay hidden until everything required is filled
in (warnings, such as a missing registration number, don't block). Every figure comes from
one calculation and the totals are checked. One agreement covers one forwarder: a shipment
whose destinations use different forwarders is blocked. PDF and Word are separate downloads
with the Supplier Agreement's styling. The standard clauses are edited in **Templates →
Freight Forwarder Agreement**. Older shipments' saved per-shipment service terms aren't used any more.

The **Shipment Cost Summary** below all destination cards lists each destination's freight,
pickup and platform fees once, and the live grand total. Shipment details show costs and the
agreement below the destinations; the listing keeps destination ETAs without a duplicate ETA.

Freight forwarders are required for new shipments and cannot be cleared on an existing
shipment that already has one. Historical shipments without a forwarder remain viewable
and editable; assign one when available.

Use **Download PDF** or **Download Word** to generate the freight agreement. The single
**Attachments** section accepts multiple shipment documents: signed agreements, quotations,
invoices, packing lists, Bills of Lading and tracking documents. Choose files, optionally
select a document type, then **Upload Attachment**. PDF, DOC/DOCX, XLS/XLSX, JPG, PNG, GIF and
WebP are supported, up to 10 MB each and ten files per upload. File contents are checked;
macro-enabled Office files are not supported. Files stay in the private uploads volume.
Rows show filename, type, size, upload date and uploader, with view/download controls.
Shipment editors upload; only Admins and Super Admins delete, following existing attachment
permissions. Read-only users can view/download. Existing signed agreements are preserved.

Inventory Managers do not have the Returns tab or direct access to its endpoint. Admins,
Super Admins and read-only users retain access; other module permissions are unchanged.

Migration `0026` adds optional freight/reference fields and the Other shipment destination.
Migration `0027` adds nullable fee, weight-basis and per-carton tracking fields while preserving
historical fees, tracking, notes, terms and statuses.
Migration `0028` adds the private signed-agreement metadata table. Migration `0029` converts
it into multiple shipment attachments, preserving metadata and file paths. The previous
metadata table is retained for rollback compatibility; the upgrade drops no tables or columns. Keep the existing uploads
volume writable and included in backups. No new environment variables or dependencies are required. On the server, deploy and test
**dev only** using the existing backup/build/migration workflow:

```bash
/opt/homiely-dev/scripts/deploy.sh dev
/opt/homiely-dev/scripts/test.sh dev
cd /opt/homiely-dev
docker compose exec web python -m scripts.check_documents
docker compose exec web alembic current
```

The document diagnostic renders dummy PDF/Word files in memory using the container's actual
libraries and logo access. It prints library versions and safe success/failure details.
After deployment, download both Supplier Agreement formats and both freight draft formats
from real dev records. Verify a split shipment, the USD 621.50 example, an override, carton tracking, and manual
Amazon reference retention. The reported production Internal Server Error cannot be assigned
a confirmed cause from that message alone; production rendering still requires verification
in the production container after a separately approved release.

This guide explains what the app does, how it works, and how to look after it. It's written
for someone who isn't a developer. Every command is given in full, so you can copy and paste it.

**Contents**

1. [What the app does](#1-what-the-app-does)
2. [How it works](#2-how-it-works)
3. [The tabs, and how the numbers are worked out](#3-the-tabs-and-how-the-numbers-are-worked-out)
4. [Users and roles](#4-users-and-roles)
5. [Where things live](#5-where-things-live)
6. [Runbook: how to do common jobs](#6-runbook-how-to-do-common-jobs)
7. [Configuration (`.env`)](#7-configuration-env)
8. [Development workflow and releases](#8-development-workflow-and-releases)
9. [Environments: production and dev](#9-environments-production-and-dev)
10. [Backups and recovery](#10-backups-and-recovery)
11. [One-time setup: backups, dev and the edge proxy (v0.4.0)](#11-one-time-setup-backups-dev-and-the-edge-proxy-v040)

---

## 1. What the app does

Homiely Insights is a private website for **Homiely** (Shopping Centre Limited). It shows,
on one screen that also works on a phone:

- how much stock each product has at Amazon UK;
- how many units each product sold in the last week, month, 3 months, 6 months and year;
- how many units each product is likely to sell next, and whether the stock will last;
- which SKUs need ordering (red / orange / green), by when, and roughly how many;
- your purchase orders to suppliers, and the stock being made (Orders tab, Suppliers list).

It replaces checking Amazon Seller Central by hand. It reads data from Amazon automatically;
you never need to type stock or sales figures in.

**Who it's for:** you (the owner) and a few staff. Each person has their own login and a
**role** that controls what they can do (see [section 4](#4-users-and-roles)).

**Address:** https://insights.homiely.com

**Marketplaces:** Amazon UK for stock, forecasts and reorder suggestions; Amazon France for its
listings, sales (Units sold, return rates) and returns (see `ENABLED_MARKETPLACES` and
`SALES_MARKETPLACES` in [section 7](#7-configuration-env)).

---

## 2. How it works

### The parts (Docker services)

The app runs on your Hostinger VPS as three small programs ("services"), started together by
Docker. Think of them as three workers in one office:

| Service | What it does | In plain English |
|---|---|---|
| **db** | PostgreSQL database | The filing cabinet. Holds every SKU, stock count, daily sale, user and setting. |
| **web** | The website (FastAPI) | The front desk. Builds the pages you see and handles logins and buttons. |
| **worker** | Background jobs (APScheduler) | The clerk who phones Amazon on a timetable and files what it hears. |

The server runs **two copies** of these three, each with its own data: **production** (the
real app, `insights.homiely.com`) and **dev** (a test copy, `dev.insights.homiely.com`).
See section 9.

In front of both sits the **edge proxy** (**caddy**, in its own folder): the doorman. It
answers both addresses, keeps their padlock certificates up to date, and passes visitors to
the right copy. Only the edge proxy can be reached from the internet (ports 80 and 443). The
databases and websites only accept connections from inside the server.

### How data gets from Amazon to your screen

```
Amazon (SP-API)
   │  the worker asks Amazon on a timetable
   ▼
worker  ──writes──►  db (database)  ◄──reads──  web  ──►  edge proxy (caddy)  ──►  your browser
```

The worker runs these jobs by itself:

| Job | When | What it fetches |
|---|---|---|
| **sync_listings** | Every day at 05:00, and when the worker starts | Your full list of Amazon listings for **UK and France** (every SKU, active or not, with its title; each kept under its own marketplace). Then it asks Amazon's catalogue which ASINs are "parents" (so they're hidden) and fetches each product's main image and barcode (GTIN / EAN / UPC). |
| **sync_inventory** | Every 2 hours, and when the worker starts | Current FBA stock for every SKU: available, reserved, inbound, unfulfillable. |
| **sync_sales** | Every 3 hours (00:00, 03:00 … 21:00) | Orders from the last 3 days for **UK and France** (each under its own marketplace), totalled into units sold per SKU per day. It re-reads 3 days because orders change after the fact (for example, cancellations). The first sync of each day re-reads the last 29 days instead, so an order cancelled later on drops out too and the totals match Seller Central's Sales dashboard. |
| **backfill_sales** | Only when you run it by hand, normally once | The last 365 days of orders, so the sales figures and forecasts have a full year of history. |
| **sync_search_brand** | Every day at 05:30 | Brand Analytics' Search Query Performance and Search Catalog Performance reports, a week (Sunday to Saturday) at a time, for each stock marketplace (Reports → Amazon → Search & Brand). At most 4 missing weeks per account a run, newest first, until the last 13 weeks are in; a recent week that comes back empty is asked again. Needs the app's Brand Analytics role. |
| **sync_sales_traffic** | Every day at 05:50 | Amazon's Sales and Traffic report (Business Reports' figures) for **UK and France**: the day totals for 120 days, then by child ASIN the last 2 days and up to 6 older missing days, one report a day (Reports → Amazon → Sales & Traffic). When Amazon's report quota (a few at once, then about one a minute) runs out, it keeps what it saved and the next run carries on. |
| **sync_listing_health** | Every day at 06:20 | Each listing's status, Amazon's issues and its content from the Listings Items API, for **UK and France**: every active Amazon listing and anything sold in the last 90 days (Reports → Amazon → Listing Health). Needs the seller ID (from the Amazon Ads connection, or AMAZON_SELLER_ID). Kept 60 days. |
| **sync_rankings** | Every day at 06:50 | Each product's Best Sellers Rank (Catalog Items API) for **UK and France**: every active Amazon listing and anything sold in the last 90 days, 20 ASINs a request (Reports → Amazon → Ranking). Amazon gives only today's rank, so each day's is kept, for good. A second run the same day replaces that day's. |
| **sync_inventory_health** | Every day at 06:10 | Amazon's Manage Inventory Health report and its stranded inventory report, for each stock marketplace (Reports → Amazon → Inventory Health). Each day's report is kept 90 days. |
| **sync_lost_damaged** | Every day at 06:40 | Amazon's inventory ledger adjustments and reimbursements, for each stock marketplace (Reports → Amazon → Lost & Damaged): 18 months the first time, then the last 60 days. |
| **sync_returns** | Every day at 06:30 | Customer returns (FBA and FBM) for **UK and France** from the last 45 days, whatever marketplaces are switched on (`RETURNS_MARKETPLACES`). |
| **backfill_returns** | Only when you run it by hand, normally once | The last 12 months of returns (about an hour: Amazon allows about one report a minute). |
| **sync_finances** | Every day at 07:00 | Amazon's financial events (sales, fees, refunds, reimbursements, ads) for the last 7 days, for Profit & Loss. |
| **backfill_finances** | Only when you run it by hand, normally once | Up to 2 years of financial events (one day at a time, about 1–2 hours). |
| **sync_settlements** | Every day at 07:20 | Amazon's settlement reports (payouts) from the last 90 days, for reconciliation. |
| **sync_fee_estimates** | Every day at 07:40 | Product Fees API estimates for SKUs sold in the last 14 days, for orders not posted yet. |
| **sync_usd_rates** | Every day at 16:30, and when the worker starts, in every environment | The ECB's USD → GBP rates from the first shipment's date on (only the missing ones), for Products → Product cost's "≈ £" and landed costs in Profit & Loss. |

Each run is recorded and shown in **Connected accounts → Amazon** (account menu): each sync's
schedule, last run and last success, a **Sync now** button, and the history (success or failure,
who asked, how long, how many rows).

**Privacy:** the orders report from Amazon contains some buyer details (for example, the
delivery town). The app never reads or stores those. It keeps only SKU-level numbers:
units, number of orders and revenue per day.

---

## 3. The tabs, and how the numbers are worked out

The top bar has:
- your **logo** (click it for the Overview);
- the tabs **Stock · Products · Shipments · Orders** (inventory managers don't have Products);
- a **bell** for notifications;
- your **initials**: click for your name and role, **Settings** (admins only), **Suppliers**, **Tags** and **Log out**.

Menus, dropdowns, pickers and calendars: only **one is open at a time** (opening one closes the
others), and a click or tap anywhere else, or the **Escape** key, closes it.

On a phone the tabs sit on their own row, or fold into a small menu (≡) next to the bell when there are too many to fit: with all seven (Support included), they fold on phones and tablets and show in a row on large screens.

**Dates** are shown and typed as **DD/MM/YYYY** everywhere (25/12/2026; the empty box says so). Or press the small **calendar** button at the right of any date box to pick a day (weeks start on Monday; it works on phones too).

**Live checks**: while you fill in a form, any rule that's broken (a date before the order date, an ETA before dispatch, more units than the order has…) shows as a short red message under that field, and the save button stays off until it's fixed. The server checks everything again when you save.

**Saving forms**: a button greys out with a spinner after the first click, and the app ignores a form sent twice, so a double click never makes two orders, shipments, suppliers or invites.

Everything that needs action is colour-coded with a **status dot**:

| Dot | Label | Means |
|---|---|---|
| 🔴 | **Order now** | Less than 60 days of stock left: an order placed today would arrive just as stock runs out, or after. |
| 🟠 | **Order soon** | Less than 90 days of stock left. |
| 🟢 | **OK** | 90 days or more, or nothing has sold recently ("no recent sales"). |

How these are worked out is explained at the end of this section.

### Overview

A dashboard of how things stand, compact, the most important first. Everyone can see it; each
part only shows to the roles that can see what it's about. Stock covers the products ticked
**Show in Stock** (Products → Master products) and not archived, **FBA SKUs only**.

- **Sales** (the top row): **Amazon UK**, **Amazon France**, **eBay UK** and **All channels**:
  sales of the last 30 days to today (Amazon: ordered product sales as synced, including VAT, in £
  or €; eBay: UK order value after discounts, without cancelled or refunded items; All channels:
  units), units, ▲ / ▼ against the 30 days before, and a small line of each day.
- **At a glance** (the second row): **Stock (FBA)** with how many to order now, order soon and
  healthy; **Amazon shipments** needing attention; **Amazon UK listings** buyable % and problems
  (from Reports → Listing Health); and **Compliance**, how many checks are OK. Each opens its
  part.
- **Action needed**, three panels side by side (one above the other on a phone), the same fixed
  height, each list scrolling inside:
  - **Compliance**: each check ✓, or the number that fail and which (tap to fix): deposit paid
    date on orders in production (with a deposit); balance paid date on orders ready to ship
    and those completed in the last 90 days (balance before shipment); tracking number on
    shipments in transit; an ETA on booked and moving shipments; Amazon has tracking for its FBA
    shipments; a product cost on every product sold or listed; a barcode (GTIN) on active
    products; Amazon UK listings buyable and without errors; the last run of each Amazon sync
    worked (in the last 3 days); the company details complete. Failing checks come first.
  - **Stock (FBA)**: the red FBA SKUs, then the orange ones, the most urgent first, with the days
    left and the suggested order. FBM SKUs aren't here (it's Amazon's stock). Tap a row to open
    the SKU.
  - **Amazon shipments**: Amazon's FBA inbound shipments that need attention, the most serious
    first (then the oldest). Each row has the FBA shipment ID (a link to it in Seller Central),
    its name, destination fulfilment centre, Amazon's status, what's wrong in plain English,
    units shipped and received, and our shipment number if one of our shipments has that FBA
    ID. A coloured dot before the ID shows the most serious problem's colour, and **every**
    problem gets its own pill underneath (they wrap onto more lines on a phone; hover or
    long-press one for the full explanation). A shipment that isn't marked as shipped and has
    no tracking shows both **Not shipped** and **Missing tracking IDs**; once tracking is
    entered, only **Not shipped**.
    - Red: **Missing tracking IDs** (not shipped yet, shipped or in transit with no carrier
      tracking numbers for parcels, or no PRO / bill of lading number for freight), **Not shipped** (still Working in
      Seller Central) and **Discrepancy** (Amazon received a different number of units than were
      shipped once it's closed, or more than were shipped);
    - Orange: **Overdue** (past the ETA on our shipment and Amazon hasn't started receiving) and
      **Stalled** (still receiving three weeks after the ETA).

    The list is refreshed with every stock update (not on every page load); the time it was
    last checked is shown. When nothing needs attention it says "All Amazon shipments look
    good ✓". (It needs the SP-API app's **Amazon Fulfillment** role.)
- **Top movers**: **Amazon UK**, **Amazon France** and **eBay** side by side (stacked on
  phones): what rose and fell most in units, the last 30 days against the 30 before ("new" means
  it sold nothing before). Products selling fewer than 5 units in both periods are left out.
  eBay is by master product, net of refunds and cancellations; until the synced eBay sales
  history covers both periods it says so instead.
- **Best sellers**: the top 5 by units in the last 30 days: Amazon UK, Amazon France and eBay.

The Action needed, Top movers and Best sellers lists show a small picture of each SKU.

### Stock

One card for each Master Product with **Show in Stock = Yes**, excluding archived products.
Linked Amazon listings supply the actual inventory figures; regions and physical pools remain
distinct. **Review unmapped inventory** keeps unlinked Amazon observations accessible, including
archived listings with inventory, without adding them to the normal Master Product view.
At the top, one compact row:
- a **search box** with a magnifier (SKU or title);
- a **sort** pill: **Low stock first** (fewest days left) or **Best selling first** (most units sold in the last 30 days).

Each card shows:

- **Status**: a coloured dot next to the SKU (hover or press and hold for its label). Days
  left, dates and the suggested order are on the SKU page and in the Overview's Action needed list.
- **Stock**, in blocks: **Amazon UK** (the latest figures, updated every 2 hours); **Amazon
  France** (its own stock pool, the same four boxes, zeros included) only when the master product
  has an Amazon France link, so products not sold in France show no France boxes; then **Our
  stock**: storage, transit and production, which belong to the product, not a
  marketplace. Forecasts, the status dot and reorder suggestions use Amazon UK's figures only.
  France stock on a France listing that isn't linked yet shows under **unmapped inventory**:

  | Label | Means |
  |---|---|
  | **Avail** | Available: ready to sell at Amazon. |
  | **Resv** | Reserved: being picked for orders, moved between warehouses, or being processed. |
  | **Inbound** | Amazon's own figure for stock on its way into Amazon (working, shipped and being received), exactly as Amazon reports it. Nothing in the app ever adds to or takes from it: not creating or receiving shipments, not completing orders. |
  | **Unfulf.** | Unfulfillable: damaged or otherwise unsellable. Shown in red when above 0. |
  | **Storage** | Stock in the storage unit: Private UK shipments (and DDP deliveries) add to it when you mark them received. |
  | **Transit** | Units on their way to our storage unit: shipment destinations (and DDP delivery destinations) to **Private UK** not yet received. Shipments to Amazon UK / FR never count here: Amazon shows those units in its own Inbound. Tap it to see the shipments. |
  | **Production** | Units on In production and Ready for shipment orders not yet on a shipment destination (for DDP orders that are ready: not on a delivery destination; while a DDP order is in production, all its units). Orders still finding a supplier don't count. Tap it to see those orders. |

- **Forecast (90 days)**: units expected to sell in the next 90 days, allowing for the season,
  with a **High / Medium / Low confidence** badge (explained below).
- **Units sold**: a small table with a row per sales channel: **Amazon UK**, **Amazon France**
  (when the master product has an Amazon France link; otherwise **Not linked yet**), **eBay**
  and **TikTok Shop**. France's sales are never in the stock boxes, forecasts or reorder
  suggestions, which stay on Amazon UK (France's FBA stock is a separate pool)
  and all five columns 7D · 30D · 3M · 6M · 1Y visible together (today included).
  Unconnected channels show **Not configured yet**; connected eBay accounts awaiting their
  first sales import show **Not synced yet**. Incomplete or ambiguous eBay periods show a
  dash, not zero. Amazon calculations and forecasts retain their existing rules.
  The **eBay** row counts a product's sales from every eBay listing linked to it (by eBay
  mapping on Products → eBay, or by an eBay link on Products → Catalogue). It shows straight
  away, whatever other listings are unlinked. A small note under the cards says how many eBay
  listings aren't linked to a product and how many units the figures leave out because of them
  (last year), with a link to the list. eBay stays out of forecasts, days left, reorder
  suggestions and stock.
- **eBay listings you'll never link** (discontinued, eBay-only): on Products → eBay, filter
  **Unlinked (needs linking)**, then **Not tracked** on a row, or tick rows (or **Select all on
  this page**, or **All N matching these filters**) and **Mark Not tracked**. They leave the
  unlinked count and the note; their sales stay stored but aren't counted for any product.
  **Not tracked** (filter) → **Track again** brings them back. Linked listings are never
  changed by this.

There are deliberately no totals across SKUs, because adding up different products doesn't
mean anything useful. Hover over (or press and hold) any small label to see its full name.
The asterisk footnote at the bottom explains the forecast, confidence and status in plain
English.

Cards are **never greyed out** because the Amazon listing is inactive: the product may still sell
on eBay. In **Units sold** the Amazon row is called **Amazon UK** (here and on SKU pages), with a
small **Inactive** badge when the Amazon UK listing is inactive. Only archived products are hidden.

**Sort**: Low stock first (red, then orange, then green; fewest days left first), Best selling
first, Fewest days left, Most days left, Fastest growing and Biggest drop (units in the last 30
days vs the 30 before, Amazon UK and eBay together; a new seller counts as fastest growing), Most
inbound (Amazon inbound plus in transit), Name A–Z.

**Filters** (the Filters button; a number shows how many are on): status (red / orange / green),
sold on (Amazon UK / eBay / both: linked to an Amazon SKU / an eBay listing, or sold there in the
last 30 days), has inbound / in transit / in production, Amazon UK inactive, low-confidence
forecast. "N of M products match the filters" shows above the cards; Clear filters resets them.

### Products

**Search** filters as you type (after a short pause) without reloading the page: the search box
keeps its focus and the other filters and page size stay. The address follows, so a filtered list
can be bookmarked. This is the same on Master products, eBay products, Amazon products, Product
cost, the eBay link picker, Reports → Product costs and HR's employee list (Orders, Shipments,
Stock, Returns and Suppliers already did).

**Lists with pages** (Master / Amazon / eBay products, a destination's carton tracking, HR's access
log) share one pager: **Show 25 / 50 / 100** (25 at first; your choice is remembered for you),
page numbers with the current page highlighted, Previous and Next.

**One picture per product, everywhere** (Master products, Stock, Orders, Shipments, pickers,
Reports, Product cost): a picture a super admin uploaded, otherwise its linked Amazon listing's
picture, otherwise its linked eBay listing's picture (the eBay listings sync keeps each listing's
gallery picture), otherwise the grey placeholder. On a product's page, under the picture, it says
where it comes from. **Super admins** can **Upload picture** (JPG, PNG or WebP, up to 5 MB),
e.g. for an eBay-only product added by hand, and **Remove override** to go back to the Amazon /
eBay picture. Both are logged in the product's history. Uploaded pictures are kept in the uploads
volume, so they're in the backups.

The default Products view is the Master Product list, with optional group filters and a
settings gear for editing, marketplace links, Stock visibility and archive. Product readers
can view; administrators manage products. Inventory managers have no Products access.
They still open a SKU's page from its Stock card, an order or a shipment.

Amazon listings remain in marketplace settings/linking. Old Amazon Products URLs retain
the following legacy listing controls for compatibility; there is no separate listings tab.

Every SKU listed on Amazon UK, active or inactive (inactive ones are greyed out and marked).
One row per SKU: picture, SKU, Amazon title, an **FBA** (Amazon ships it) or **FBM** (you ship
it) tag from the listings report, ASIN and UK available stock.

- **Search** by SKU or title (the list updates as you type).
- **Show only ticked**: the original watched Amazon SKU filter (kept for compatibility).
- **Unlinked only**: listings awaiting a Master Product connection.
- **Show archived**: just the archived SKUs.
- **Show FBM**: by default only **FBA** SKUs are listed (the count says "FBA only"); tick this
  to include FBM ones too.
- **Listing settings gear**: contains marketplace links and the original archive/restore
  controls. For mapped listings, **Show in Stock** updates the Master Product visibility.
  For unlinked listings, **Show in Overview** controls the original watched-SKU setting;
  link to a Master Product before including it in the normal Stock view.
- **Archive icon** (box): asks "Archive [SKU]? It will be hidden from Products and Stock. You
  can restore it from Show archived." Archiving is for SKUs you no longer care about.
- **Restore icon** (circular arrow, in Show archived): brings it back straight away, with its
  tick kept.

Click a SKU to open its **SKU page**. It shows:
- the picture;
- its codes: ASIN, FNSKU, **GTIN** (or EAN / UPC, labelled with whichever Amazon has) and parent ASIN;
- the listing status;
- a **Stock status** box: days left, runs out, order by and suggested order;
- current stock and the Units sold table;
- **Open orders**: purchase orders with this SKU that aren't finished (PO number, status, units,
  expected ready date);
- **Shipments on the way**: its shipments not yet received, with the ETA countdown;
- a **Forecast** section.

In the Forecast section, pick 7 days, 30 days, 3 months, 6 months or 1 year and press
**See forecast** to see:

- the expected units;
- the **base rate** (units a day lately), the **same period last year** (units) and **last
  year's daily average**, the **seasonal factor**, and the final forecast;
- a short explanation of the sum (base rate × factor × days);
- whether the current Amazon stock will last, with an estimated run-out date if not.

### Orders

Purchase orders to your goods suppliers, in four stages:

**Finding supplier → In production → Ready for shipment → Completed** (or **Cancelled**)

A status only changes when someone presses one of the buttons below. Each asks you to confirm
and is recorded in the order's **activity log** (who and when). Everyone can see every order,
and everyone can run it through every stage; what each role can't do is listed under
[Users and roles](#4-users-and-roles).

**The list** shows the newest orders first. Search by PO number or SKU, and filter by status
or supplier. Each card shows the PO number, status, supplier (or who's finding one), SKU
pictures, units, the order value once it's priced, and the expected ready date. Tap a card to
open the order.

**1. New order** (anyone can start one): press **+ New order**.
- Add the **lines**: pick a SKU (with pictures and a search box), the units and, optionally, the
  **target unit price** for that SKU (in USD; the $ is in the box). **Add line** adds another.
- Choose **who finds the supplier** (required), and optionally a **target date** (DD/MM/YYYY)
  and **notes**.
- Each line's target price shows on the order page, in the Asana task, and under the agreed
  unit price on the production form, so you can compare.
- **Create order** saves once, however many times it's clicked: the button greys out with a
  spinner after the first click, and the app ignores a repeat of the same form.
- Save. The order gets its **PO number** straight away (`PO-2026-001`, `PO-2026-002`, … in
  order, starting again at 001 each year; it never changes) and its status is **Finding
  supplier**.
- The app makes an **Asana task** for that person: "Source: PO-2026-004 – BPB-2P-R × 200"
  (every SKU if there are several), with the SKUs, units, targets, notes and a link back to
  the order, due on the target date. The order page shows **Open in Asana**. If Asana isn't
  set up or doesn't answer, the order is still saved; a small warning appears with a **Retry
  Asana** button. (Setting up Asana: [section 7](#7-configuration-env).)
- Orders still finding a supplier are only plans: they don't count in any Stock box or the
  stock status. SKU pages list them as "Planned (finding supplier)".

**2. Move to production** (anyone, on any order): press **Move to production** on the order. The full form opens with the lines already filled in:
- the **supplier**: tap it, then type part of the name or company, or pick a tag at the top
  right to see only those suppliers (each shows its company, city / country and tags; only
  active goods suppliers are listed). New suppliers are added from the Suppliers menu.
- the **order date** (today), **currency** (USD unless you change it) and calculated **expected ready
  date**. This is the deposit paid date plus production lead time. Until the deposit is paid,
  it shows approximately the order date plus lead time, marked as estimated. Entering the deposit
  date updates the preview immediately; saving updates the order, SKU pages and Asana. Every price shows its currency symbol inside
  the box;
- the **lines**: SKU, units and **unit price** for each, plus optional carton details and the
  **planned split** between Amazon UK, Amazon FR and Private UK (it can't add up to more than
  the line's units; what's left shows as "unallocated"). You can add or remove SKUs. For the
  Supplier Agreement each line also has a short **product name** (e.g. "10" Oval Bread Basket",
  not the long Amazon title), **material**, **colour** and **size**; material, colour and size
  are filled in from Amazon's catalogue where it has them, and you can change them;
- **payments**: a **labelling fee** (an amount) and a **platform fee** (e.g. Alibaba: a fixed
  amount or, with the small toggle next to it, a **%** of the goods total; the amount it comes
  to shows underneath), both 0 unless the supplier or platform charges one (rarely used); the
  deposit as a % or an amount, and the
  date you paid it; the balance (order total minus deposit) and the date you paid it. The
  **order total** is the goods plus the fees, and the deposit and balance are worked out on
  that total (the form shows the breakdown). Payment dates can't be before the order date,
  and the balance can't be paid before the deposit. Also: a **sample cost** (blank means N/A;
  otherwise added to the order total like the fees) and when the **balance is due** (before
  shipment, against a copy of the B/L, or on delivery). **VAT** and **Miscellaneous charges**
  are fields like the fees (0 until filled in): each a **%** of the goods total or an amount in
  the order's currency (miscellaneous charges with a short description of what for). **One
  currency for the whole order**: every amount in Payments is in the currency chosen at the top,
  and each % choice offers % or that currency only. Both are in the order total,
  deposit and balance, on the order page, in the Supplier Agreement (their own lines, only when
  there) and the activity log. The Product cost includes the miscellaneous charges (split by
  units) but not VAT (reclaimable; its Breakdown shows it apart);
- **production lead time** in days from the deposit (enter the supplier's agreed number of days).
  The optional **domestic delivery time to forwarder** in business days (e.g. 2-3) appears only
  for EXW with free delivery Yes. Choosing No or another incoterm clears it;
- **delivery terms**: the **incoterm** (required):
  - **EXW**: we collect from the supplier and arrange freight. Also asks whether the supplier
    delivers free to our freight forwarder in China; if so, choose **our freight forwarder in
    China** from the forwarders in Suppliers (or leave it for later: the agreement then says
    "To be advised by the Buyer in writing");
  - **FOB**: the supplier delivers to the China port and we arrange freight: type the **port
    of loading** (e.g. Ningbo);
  - **DDP**: the supplier delivers to our destination with duties paid (see below). A
    **Delivery destinations** section appears, with a row for each destination in the planned
    split (they follow the split as you type it, until you change a row yourself; **+ Add
    destination** adds another). Each row has the destination (Amazon UK, Amazon FR or Private
    UK), the **units per SKU**, and:
    - Private UK: the delivery address, filled in from the company profile (you can change it);
    - Amazon UK / FR: the **FBA shipment ID** (required, starts with FBA) and the fulfilment
      centre address. **Look up** asks Amazon which fulfilment centre the FBA shipment goes to
      and fills in its address if we've delivered there before; otherwise type it.
    Every address needs its postcode (a 5-digit code postal for Amazon FR).
    **Carton details** (required, as on shipments: the order can't be saved without them):
    **+ Add carton type** for each carton type (SKU or Mixed SKUs, L × W × H cm, gross kg per
    carton, cartons, units per carton); together they must pack exactly the order's units per
    SKU. Each destination takes **cartons** of a type (no typed units; "4 of 6 left" under the
    box as you type; problems are listed when you save), so every unit is on a destination, and
    shows its units,
    cartons, gross weight, CBM and chargeable weight (higher of gross and L × W × H ÷ 6000 per
    carton). The Product cost for a DDP order is (goods + commission + the order's fees and
    miscellaneous charges, its share) ÷ units × 1.03, with no shipping (delivery is in the
    supplier's price) and the cartons and weights shown for reference (an older order saved
    without carton details says **Incomplete** until they're added);
- **customisation**: logo, flyer or insert, custom packaging and so on;
- **packaging notes**, filled in with the standard export carton text;
- **label notes**, filled in with "Please stick the correct barcode on every individual unit:"
  and a line per SKU: the SKU, a short title, colour / size and the barcode. The barcode is the
  **FNSKU** when it differs from the ASIN (an Amazon "X00…" label), otherwise the product's
  **GTIN / EAN** ("barcode: ask us" if we have neither). The list follows the lines as you add
  or remove SKUs, until you type in the box yourself;
- **notes** and **attachments** (PDF, JPG or PNG, up to 10 MB each).

Press **Submit order**. It needs a supplier, order date, currency, incoterm and a unit price on
every line; if anything is missing it says what and keeps everything you typed (files need choosing
again). The order becomes **In production**, and the Asana task gets a comment with the
supplier, incoterm, lines, total and ready date (it stays open: see **Asana** below).

**3. Mark ready for shipment** (on an In production order), when the goods are made. After
that, **Create shipment** appears on the order (see Shipments below).

**DDP orders** work differently, because the supplier delivers: there's never a Create shipment.
**Mark ready for shipment** asks for the dispatch date and the ETA; from then on the order's units
count as **Transit** on the Stock tab and the order page counts down to the ETA. Each delivery
destination has **Mark received** on the order page: enter the units that arrived (any
shortfall is noted). Private UK units then go into the **Storage** box; Amazon ones drop out
of Transit once received, or as soon as Amazon counts them as Inbound (it checks the FBA
shipment ID with every stock update). Once every unit is on a shipment destination (DDP: a
delivery destination), the order page suggests **Mark as completed**.

**4. Mark as completed** (on a Ready for shipment order). Once every SKU's ordered units are
planned: on shipment destinations (DDP: on delivery destinations). Receiving isn't needed: it
carries on on the shipments. If you try to complete it earlier, the order page lists what's
missing, each with a link to fix it, e.g. "BPB-2P-R: 100 units not on any shipment · Create
shipment". Change status to Completed follows the same rule. The Asana task completes at the
same moment.

**Complete with shortfall** (admins and super admins), for a genuine short delivery: press it,
write why (e.g. "supplier short-shipped 100 units"), and the order completes anyway. The units
never shipped or never received are recorded per SKU on the order page ("Completed with a
shortfall") and in the activity log, and they drop out of Production and Transit.

**Edit**: while an order is finding a supplier, that's the short form (including who it's
assigned to); after that, it's the full form. Once an order is submitted, its **unit prices,
fees, currency, supplier, incoterm, deposit and payment dates** are agreed: admins and super
admins can still change them, inventory managers see them read-only (and can't add or remove
SKUs, since a new SKU would need a price). Everything else (units, split, cartons, dates,
notes, DDP delivery destinations) anyone can change. A delivery destination that's been
received can't change.

**Attachments**: drag PDF, JPG or PNG files into the drop zone, or press **Choose files** (up to 10 MB each). Check the selected names and sizes, remove unwanted files with ×, then press **Upload**. A progress bar shows the transfer. Uploaded rows show file type, name, size, uploaded by/date, and a download icon. Admins and super admins also see the delete icon. Validation errors keep your selection for correction and retry.

**Cancel order** (admins and super admins) works on orders finding a supplier or in production
with no shipments.

**Status dropdown** (admins and super admins, at the top of the order): choose a new status
and it saves straight away, with a small **Saved** next to it. **Completed**, **Cancelled** and
any move back ask first in a small window (Cancel puts the dropdown back). The change is logged
and nothing on the order is lost. Admins can only move an order forwards (or to Cancelled).
Super admins can also move it backwards (for example Completed → Ready for shipment → In
production → Finding supplier) or reopen a cancelled order.

Moving **forwards** gets the same checks as the normal buttons, so no stage is skipped without
its details: Finding supplier → In production opens the **production form** (it says what's
missing); a DDP order going to Ready for shipment opens the **dispatch date / ETA** window; an
order lacking production details can't become Ready for shipment; Cancelled needs its
shipments cancelled first. When the details are already there (say the order was moved back
earlier), it just moves.

**Override for testing** (super admins only): press **Override for testing…** next to the
dropdown, choose the status, tick the box and write why
(at least 10 characters) to move the order without the checks. It becomes a **test order**: a
pink **TEST** badge on the order and in the list, the reason in the activity log, and it's left
out of Stock (Storage, Transit, Production), forecasts, the Overview and SKU pages, so missing
details can't upset any figures. A test order without a supplier, order date or currency has
no agreement.

**Super admins** can also **Delete** an order (the bin): a window lists everything that goes (the order, its shipments, its
  attachments and its Asana task) and you type the PO number to confirm. The Asana task is
  deleted too; if Asana can't do that, the order is still deleted and the message gives you
  the task's link to delete it yourself. Any units its received Private UK shipments (or DDP
  deliveries) added to storage are taken back out, so the Storage figures stay right.

**The order page** shows everything: who it's assigned to and the targets (stage 1), the
Asana link, the lines with pictures, cartons and split (while finding a supplier: units and
target price; from In production also unit price and line total; from Ready for shipment also
**Shipped** and **Remaining**),
the fees (if any) and whether the deposit and balance are paid, the DDP **delivery
destinations** (with Mark received), its **shipments**, notes, label notes, attachments and
the **activity log**.

**Asana**: each order has one task, from Finding supplier until it's completed. It stays open
and gets a comment at every step:
- submitted: supplier, incoterm, lines with units and prices, fees, total, ready date and a link;
- ready for shipment: a short note (DDP: dispatch date and ETA);
- each shipment created or changed: number, mode, vessel, dispatch date, and per destination the
  address, FBA ID, units per SKU, cartons, tracking numbers and ETA;
- each destination received: the units received and any shortfall;
- completed: a summary.

The task is **ticked off and moved to the project's Done section only when the order is
really finished**: Completed, with every shipment (DDP: delivery) received, or completed with
a recorded shortfall. Never at an earlier step: not on Submit, Ready for shipment or
receiving, not for a cancelled order, and not for an order forced to Completed with
"Override for testing". If a super admin moves the order back, the task is re-opened. The
Done section is the one named in `ASANA_DONE_SECTION`, or else one called **Done** or
**Completed** (any capitals).

The task's description keeps a **Shipments** section (DDP: **Deliveries**) up to date. If the
Asana project has sections named like the statuses (**Finding supplier**, **In production**,
**Ready for shipment**, **Cancelled**), the task moves to the matching section
each time the status changes (and to Done, as above, when it's finished); without them it simply stays where it is. If Asana doesn't
answer, nothing in the app stops: the order page shows a warning ("2 updates waiting to be
sent") and **Retry Asana** sends them.

**Activity log** (orders and shipments): everything that happened, newest first, with who and
when: creation, status changes, every changed field as old → new ("Currency: USD → CNY",
"BPB-2P-O units: 100 → 120"), the Asana task, shipments created, changed and received, and
files added or removed. The latest few show; **Show all** opens the rest. A shipment's entries
also appear on its order.

**Supplier Agreement** (EXW, FOB and DDP orders, In production or later; DDP has its own, below): a professional agreement
for the supplier to sign, made **entirely from the app's data**, so nothing is typed by hand
and no figure can be mistyped. On the order page, **Supplier Agreement** (top) jumps to its
panel:

1. **The checklist** shows everything the agreement needs, with a **Fix** link to where each
   one is filled in: the supplier's business registration number, address and authorised
   representative (on the supplier's form); the **company profile** (Settings); the product
   name, colour, size and material of every line; unit prices;
   the deposit; the production lead time; and for FOB the port
   of loading. **Generate** stays off until all are done. Warnings (a registration number
   that isn't a Chinese USCC's 18 characters, a SKU without a known barcode) are shown but
   don't block.
2. **Preview** opens the agreement as a page, to read through.
3. **Download PDF** makes the signing copy; **Download Word (.docx)** makes an editable copy
   independently. Both use the same order details and clauses. Each download is recorded in
   the activity log. Download again after changing the order; previous saved attachments stay.

What's in it, in the same order as the reference agreement: the title, agreement number (the
PO number), effective date (the order date) and contents; the **Parties** (the supplier from
its record, your company from the company profile, and for EXW with free delivery the freight
forwarder, or "To be advised by the Buyer in writing"); **Product details** (per line the SKU,
short name, colour, size, material and quantity; multi-packs as e.g. "150 sets × 2 = 300
pieces", from the SKU's pack quantity; then the customisation); **Pricing and payment** (unit
prices, line totals, any fees above 0, the sample cost or N/A, the order total, then the
payment terms written out, e.g. "50% deposit (USD 1,170.00) payable on signing this Agreement;
balance (USD 1,170.00) payable before shipment."); **Manufacturing and delivery** (lead time,
shipping terms for the incoterm, domestic delivery time, delivery address); **Packaging and
labelling** (your packaging notes, per SKU the units per carton, carton size, gross weight and
number of cartons, the carton rules, and a barcode instruction per SKU, e.g. "Affix the
BPB-2P-O barcode (GTIN 5065025105098) to each of the 600 units of …". It's always the
**product's GTIN** (the master product's, on Products; else the SKU's own), never an FNSKU:
the supplier prints the product's barcode on every unit, and FNSKU labels for FBA are yours.
The checklist warns "Barcodes (GTIN): no GTIN for …" only when a product has no GTIN at all);
**General terms and conditions** (only the shipping clause for this
incoterm); and **Signatures** (your authorised signatory and the supplier's representative,
with blank signature / stamp and date boxes). Every page has "PO-… · Supplier Agreement · Page
X of Y" at the bottom and your logo at the top. The app checks the totals add up (line totals
and fees make the order total; deposit and balance make the total) before making it, and
every amount shows the currency and two decimals.

**DDP orders** get the **Supplier Agreement (DDP)**: the Supplier manufactures the goods and
delivers them, duty paid, to the order's delivery destinations. It looks exactly like the EXW /
FOB agreement (same header, party cards, tables, footer and signing panels; "Delivered Duty Paid
(DDP), China to the UK and France" under the title) and is downloaded, previewed and stored the
same way. Its sections: Parties; Product details; Pricing & payment terms (DDP unit prices, fees,
sample cost, VAT and charges only when above 0, the all-inclusive DDP price, payment terms, price
guarantee); Manufacturing, shipping & delivery (lead time and expected ready date, shipping
method, the **packing list** and **cartons per destination** with each address, FBA shipment ID
and FC code, export and import customs with the **importer of record**, final delivery, tracking);
Packaging & labelling (packaging notes, barcode lines, label notes); Quality control & inspection;
Risk, liability & insurance; Dispute resolution; Term & termination; Signatures. Anything the
order doesn't have is left out, never shown as a [placeholder].

Its checklist adds to the EXW / FOB one: the carton details with every unit on a destination;
for each destination its address, ETA and (Amazon) FBA shipment ID; the **importer of record**
(and, when it's us, the **EORI number** in the Company profile); the transport mode and shipping
date. A missing vessel / flight ("To be advised") or FC code (left out) is only a warning.
They're all in the order form's **Delivery destinations**: a **Shipping** box (importer of
record: Supplier, Supplier's freight forwarder or Buyer (us, with our EORI number); transport
mode; shipping date; vessel / flight) and an **ETA** on each destination. The shipping date is
also the dispatch date the **Mark ready for shipment** dialog starts from (its ETA starts from
the latest destination ETA).

**To change the standard wording** (pricing and adjustments, the EXW and FOB shipping
clauses, quality control, defects, disputes, amendments, governing law, and the carton rules):
your initials → **Templates** → **Supplier Agreement** (super admins edit; admins view and
preview). One point per line. **Save as a new version**: new agreements use it, ones already made keep the
wording they had, and every agreement prints which version it used. Until anyone saves, the
standard wording (version 0) is used. The layout itself is `app/templates/agreement_document.html`
(PDF) and `app/services/agreement.py` (Word), changed by a developer.

**How orders feed the Stock tab**: units on **In production** and **Ready for shipment** orders that
aren't on a shipment yet appear in the **Production** box on the Stock card (tap it to see
those orders) and count towards days left and the stock status. Once units are on a shipment
they count as **Transit** instead.

Carton details are optional on orders and never block the agreement. Missing details say: "Carton quantity, dimensions and gross weight to be confirmed by the Supplier in writing before shipment." Shipments still require complete carton details. The maximum side of 60 cm and heavy-package labels above 15 kg remain.

Shipping wording covers EXW collection, EXW with free delivery to the nominated forwarder in China, and FOB at the named port. Shipping responsibilities repeats the same wording. Balance due controls the payment sentence (Before shipment by default, Against copy of B/L, or On delivery); Balance paid on is the actual date. Migration 0025 saves a new shipping terms version, retaining other clauses and historical versions.

### Suppliers (account menu; every role but HR can view)

Your initials (top right) → **Suppliers**. One list of **goods suppliers** (who make the
products) and **freight forwarders** (who ship them). Filter by type, search by name,
company, contact, city or country.

**Add supplier** asks for the type and name (required) and, optionally, company, address, city,
**country** (China, Pakistan or United Kingdom; more can be added in
`app/services/supplier_countries.py`), contact person, email, phone / WeChat, website / Alibaba
link and notes. The **For the Supplier Agreement** box follows the country:
- **China**: the USCC (business registration number; warns if it isn't 18 characters);
- **United Kingdom**: the Companies House registered name, the company registration number (CRN;
  warns if it isn't 8 characters like 12345678 or SC123456) and the VAT number (optional, GB…);
- **Pakistan**: the SECP company registration number (CUIN), the NTN and the STRN (optional);
- every country: the **authorised representative** who signs, and their **designation**.
Warnings never stop it saving; the Supplier Agreement uses the country's labels and needs its
required fields. Suppliers saved before the list whose country didn't match it are listed at
the top of the Suppliers page: edit each and choose its country (their details are kept). Goods
suppliers no longer have a default currency or production days: new orders start in USD and
you enter production lead time on the order; the expected ready date is calculated.

Read-only accounts can view the list; inventory managers, admins and super admins can add and edit suppliers.
Admins and super admins can **deactivate** one: it
stays on its old orders but can't be chosen for new ones (**Reactivate** brings it back).
Only super admins can **delete** a supplier, and only one that no order or shipment uses;
otherwise the app says to deactivate it instead.

**Tags** label goods suppliers and freight forwarders alike, usually with what they make or
handle ("Rugs", "Sea freight"). Something can have several. On the supplier form, type in the
Tags box: pick an existing tag or press **+ Create tag**. On the list, tags show under each
supplier in their colour; tap one, or use the **Tags** filter, to see suppliers with any of the
ticked tags (both types). **Sort** by name (A–Z) or most recently added. Tag changes are
recorded in the supplier's activity, shown at the bottom of its form.

### Connected accounts (account menu; super admins)

Every outside account the app works with, in one place, one tab each:

- **eBay:** the connection (store, marketplace, the permissions eBay granted), **Reconnect** and
  **Disconnect**, the account label, the developer set-up, the Sync buttons (listings, sales,
  fees, ads, returns), **Check API limits** and the history. Below, the **eBay syncs** table: every
  eBay call the app makes (sales, listings, fees, Promoted Listings, returns, API limits, Support's
  case checks), each with its last run, how long it took, the result (the error when it failed),
  the rows that came back and the last success. Support's customer messages and eBay
  notifications are listed as not switched on until the keyset switch.
- **Amazon:** **Seller Central** (set up on the server: stock, sales, listings, returns, money,
  inbound shipments, fee estimates), each sync with its schedule, last run, last success and
  **Sync now**, and their history; then **Amazon Ads**: Connect / Disconnect, the UK and France
  profiles, Sync now and its history.
- **Support AI:** the assistant's key and model, this month's spend against the cap, the eBay
  case checks (Check now stays in Support → eBay) and the eBay deletion endpoint.
- **Other:** what the server's settings say (never a secret: only whether it's set), the
  background jobs every copy runs, today's exchange rate, and **Backups**.

**Sync now**, in every copy: one sync at a time (Amazon or eBay, manual or scheduled), and the
same sync at most once every 10 minutes (`MANUAL_SYNC_MIN_MINUTES`), so a sync in between can't
push production past Amazon's or eBay's limits. Products → eBay products and Reports → Amazon →
Advertising only say whether the account is connected, with a link here.

### Tags (account menu; inventory managers, admins and super admins)

Your initials (top right) → **Tags**: every tag in one list, in its colour, with how many
goods suppliers and freight forwarders use it (tap a count to see them). Everyone who can edit
suppliers can **add** a tag (name and colour) and **edit** one (rename it or change its
colour, with the pencil); the change shows everywhere and is recorded in the activity of
everything using it. Only **super admins** can **delete** a tag: the confirmation says how many
items use it; it's taken off them (they stay). Tags are built so other things (SKUs, orders)
can be tagged later the same way.

### Reports (main menu; super admins and admins)

**Reports** is a dropdown: **Amazon reports**, **eBay reports** and **TikTok Shop reports**
(the last says "Coming soon"; eBay reports: below). Amazon reports has nine tabs, each with its own address
and its own permission (Access Management → Roles & permissions): Profit & Loss, Sales & Traffic, Inventory Health,
Lost & Damaged, Advertising, Search & Brand, Ranking, Returns & Quality and Listing Health. Every
tab uses the whole screen width.
Someone sees only the reports their role is given (admins: all; inventory managers: Inventory Health).

**Profit & Loss** works from the money Amazon actually posts (the Finances API), by the day it
was posted, for **one account at a time, in its own currency**: Amazon UK in £, Amazon France in
€. Only that marketplace's money is counted, never the other's. Anything posted in another
currency, and the product costs (kept in GBP), are converted at the European Central Bank rate
of that day.

- **Revenue** = product price + shipping charges + gift wrap − promotions.
- **Amazon fees** = referral, FBA, closing, digital services, refund admin, storage, aged
  inventory, inbound placement, low-inventory, removal/disposal, subscription and other fees,
  with **reimbursements** counted as income.
- **Refunds** = money returned to customers (the referral fee Amazon gives back is in fees).
- **Ads** = Sponsored Products charges, excluding VAT.
  Amazon posts them for the whole account, so until Amazon Ads is connected they're **shared
  over the SKUs by revenue** and marked **est.** (estimated); once connected, each SKU's own spend.
- **Storage** = Amazon's storage and aged-inventory fees **plus the storage costs you enter
  yourselves**: under the table, **Storage costs entered by hand** has a box per month (GBP).
  Each month's amount is spread over its days (half a month shows half) and sits in the Amazon
  UK account's **Account-level costs**.
  Admins and super admins can enter them; a blank or 0 removes a month.
- **COGS** = units sold × the product cost valid on the sale day. In order: a cost set on
  Reports → Product costs (or from the cost pop-up) always wins; else the **landed cost from
  Products → Product cost of stock that had arrived by the sale's day** (the marketplace's own
  Amazon destination first, then any); else the product's **Missing product costs** one (e.g.
  bundles); else the product's first landed cost (stock that arrived after the sale). We don't
  resell returned units, so a **return never reduces COGS**: the returned unit's cost stays in
  COGS and only the refund shows.
- **Net profit** = revenue − fees − refunds − ads − storage − COGS; also margin % (net profit ÷
  revenue), **ROI % = net profit ÷ (COGS + ad spend)** ("–" only when there's no cost at all) and
  profit per unit.

Filters are on one line above the figures (on a phone, two a row) and kept in the address, so a
view can be bookmarked:

| Filter | Choices | Default |
|---|---|---|
| **Account** | Amazon UK or Amazon France | Amazon UK |
| **Period** | last 7/30 days, this or last month, last 3/6/12 months, year to date, or custom DD/MM/YYYY | last 30 days |
| **SKUs** | all, or chosen from a searchable list with pictures | all |
| **Compare** | with the previous period: on or off; always the same number of days, immediately before | on |
**Every figure is excluding VAT** (there is no VAT switch since v0.9.3; "All figures excluding
VAT" is said next to the filters, an old bookmark's `vat=incl` is ignored, and the CSV / Excel
exports say so in their first line). Only the payouts reconciliation at the bottom is including
VAT, because Amazon's payout is. Every ⓘ says how its VAT is treated, and Revenue's ⓘ also gives
what buyers paid including VAT. How each kind of money is treated is below, in "VAT in Amazon
Profit & Loss".

**Account-level costs** (subscription, storage without SKU detail, the storage costs entered by
hand, other costs not tied to a SKU) are one line in the table and the totals.
They're never shared out across SKUs.

The page shows:
- ten compact KPI cards in one row on a wide screen (revenue, units, Amazon fees, refunds, ad
  spend, **TACoS**, COGS, net profit, margin, ROI), each with an ⓘ. The arrow under each is the
  change against the previous period of the same length (the line under the filters gives its
  dates): ▲ up, ▼ down, **green when it's better, red when it's worse** (for fees, refunds, ads,
  TACoS and COGS, down is better). Percentages change in points (pts). Every figure is for the
  period chosen only;
- **TACoS** (total advertising cost of sale) = ad spend ÷ total sales, both excluding VAT. Total
  sales are every order placed in the period, ads and organic, the same as Seller Central's Sales
  dashboard ("Ordered product sales"), dated like the ad sales. Revenue is what Amazon has posted so
  far, which lags the orders, so it isn't used here (only when the orders report doesn't have the
  period yet). Lower is better. It's also a column for each product and on the Advertising tab, next to ACoS
  (which counts only the sales Amazon gives to the ads, so TACoS is always the lower one);
- the table by master product: the page uses the whole screen width on this tab; the table and scrolls inside its own box, its header
  row and product column stay put, every heading has an ⓘ. **Live search** (SKU, name or
  product group), **sorting** by product group, name, revenue, units, profit or ROI both ways
  (click a heading, or the Sort list), 50 products a page, and slim summary boxes above it:
  products, units, revenue, net profit, margin, ROI, TACoS. Without a search they include the
  account-level costs, so they equal the cards (a note gives "products £X, account-level costs
  −£Y"); with a search, the matching products only (all pages). Account-level costs and the total
  are at the bottom. Product costs and the CSV / Excel exports are next to the table's search;
- **Unit cost**: click it for the product's last 5 landed costs (Products → Product cost),
  excluding VAT, newest first, each with a small tag for where that stock went. Amazon UK
  shows stock sent to **Private UK** or **Amazon UK**; Amazon France shows **Amazon FR** only. Super admins can choose one or type one: it's saved in Reports → Product
  costs from the period's first day (typed excluding VAT);
- a breakdown by type for the period (its dates in the heading): open a line for how its VAT is
  treated and its charge types. **Advertising** lists Sponsored Products, Sponsored Brands and
  Sponsored Display separately once Amazon Ads is connected (Brands and Display are account-level
  ads);
- the storage costs entered by hand;
- at the bottom, **Amazon payouts reconciliation**, by payout period, not the period chosen
  above: the payouts that overlap it, each for its own dates. A payout that doesn't match has an
  ⓘ (why: almost always timing) and **Where the difference is**: Amazon's payout and our money
  lines by kind (sales, refunds, fees, advertising, VAT, reserve) with the difference of each, and
  the orders paid in another period. Then **One payout**: choose any of the last 26 settlements of the
  account (dates, amount paid) or the **current period** (from the last settlement's end until
  now, "Not paid out yet"), shown in both VAT modes. When we hold no money lines for those dates
  (dev before its finances are synced, for example) it says so instead of showing only 0.00;
- CSV or Excel exports of what's on screen.

The revenue and net profit chart was removed in v0.9.2.

The figures for each filter combination are kept for 10 minutes, or until the data changes (new
money, a cost saved, a shipment arriving…), so moving around the page and back is instant; a
year of data builds in a couple of seconds.

Click a SKU for its own breakdown, trend and the costs used.

- A SKU without a product cost is flagged in red with **Add cost**, and a banner says COGS and
  profit leave it out (it's never counted as £0 silently).
- Orders Amazon hasn't posted fees for yet (the last day or two) are **estimated** from the order
  price and the Product Fees API, and marked **est.** until the real figures arrive.
- **Reconciliation** (including VAT, unlike the rest of the page: the payout is the money as it
  flows): for each settlement (Amazon's payout), the payout against every money
  line we hold for the same dates and currency (including VAT and taxes) plus reserve movements.
  **✓ Matched** means within 5p/5c; otherwise the difference is shown. A settlement belongs to the
  account its lines name (Amazon.co.uk, Amazon.fr; a euro settlement for Amazon.de is not France's),
  and the checks use the latest settlements that have orders in them. For a closer look, by
  sales, refunds, fees, advertising, VAT, reserve and payout, with the timing differences
  explained:
  - `docker compose exec web python -m scripts.pnl_reconcile` (the last two Amazon UK
    settlements);
  - `docker compose exec web python -m scripts.pnl_reconcile FR 3` (the last three for France).

**Product costs** (linked from Profit & Loss): the landed cost of one unit of each master product
in GBP, from a date, so past periods keep the cost valid then. Type costs into the table and save
them from one date (bulk edit), add notes, or export and import a CSV (`master_sku,
unit_cost_gbp, effective_from, notes`). The latest purchase-order unit price is shown as a
hint. Amazon SKUs use their master product's cost through the catalogue links; link unlinked
SKUs under Products → Amazon products.

The VAT settings (VAT-registered, UK and FR rates, both 20% by default) are in **Settings →
Company profile**.

#### VAT in Amazon Profit & Loss

Profit & Loss is always **excluding VAT**: for a VAT-registered business VAT is neither profit
nor cost (the VAT buyers pay is paid over to HMRC; the VAT Amazon and suppliers charge is
reclaimed). Where Amazon charges VAT, in short: 20% UK VAT on **every fee** (referral, FBA,
storage, subscription and the rest) for both accounts; on **Amazon UK ads** (Amazon Ads invoices
1.2 × the spend; France's are reverse-charged); **refunds** carry the VAT of the sale, which Amazon
takes back; **product costs (COGS)** leave out the import VAT, which is reclaimed. The table below
says how "including VAT" (the money as it flows, used only by the payouts reconciliation) differs.
Each line of the page's Breakdown repeats the rule for its kind of money.

| Money | Amazon UK (UK-established seller) | Amazon France |
|---|---|---|
| **Sales, shipping, gift wrap, promotions** | Amazon posts them **without VAT**, with the UK VAT as its own **Tax** line (its VAT Calculation Service [3][4]). **We** pay that VAT to HMRC in our VAT return: Amazon is only the deemed supplier for sellers established outside the UK [1][2]. Including VAT adds the Tax line back (what buyers paid); excluding VAT leaves it out. | Posted **without VAT**, with the French VAT as a Tax line, and the same VAT taken back as *MarketplaceFacilitator* VAT withheld: for a seller established outside the EU with stock in France, **Amazon is the deemed supplier** and pays it to the French tax office [4][5][6]. The two cancel, so revenue is the price without VAT in both modes. |
| **Refunds** | The same: posted without VAT, with the VAT refunded as its own line. | The same (the VAT refunded and the VAT Amazon gives back cancel). |
| **Amazon's fees** (referral, FBA, storage, the rest) | Posted **including** UK VAT [7]; we reclaim it in our return. Excluding: ÷ 1.20. Not VAT-registered: kept in, it's a cost. | Since August 2024 Amazon invoices a UK-established seller's fees for every marketplace from its UK branch (Amazon EU Sàrl, UK Branch) with UK VAT [8][9]: ÷ 1.20. |
| **Ads** (Sponsored Products) | Posted excluding VAT, with the VAT as its own line [4]: including VAT adds it back. | Reverse charge: no VAT on them, the same in both modes [9]. |
| **Reimbursements** | Compensation, outside the scope of VAT [10]: the same in both modes. | The same. |
| **VAT withheld, other taxes** | Never profit (paid over or reclaimed). | Never profit. |

How it's checked against Amazon's own payouts (read-only, on the server):
- `docker compose exec -T web python -m scripts.pnl_reconcile` (Amazon UK) and
  `docker compose exec -T web python -m scripts.pnl_reconcile FR 1` (France).
- For each settlement: Amazon's figures against ours, then the settlement **including VAT and
  excluding VAT** (the VAT as its own lines, so both add up to the same payout), then what the
  money says about VAT: whether orders carry a separate Tax line, the VAT withheld by Amazon, the
  referral fee as a % of the price (about 15%: fees posted without VAT; about 18%: with 20% VAT)
  and the VAT on ads.

Sources:
1. Value Added Tax Act 1994, section 5A (deemed supplier): https://www.legislation.gov.uk/ukpga/1994/23/section/5A
2. HMRC, VAT when selling through an online marketplace: https://www.gov.uk/guidance/charging-vat-when-using-an-online-marketplace-to-sell-goods-to-customers-in-the-uk
3. Amazon SP-API, VAT Calculation Service guide: https://developer-docs.amazon.com/sp-api/docs/vat-calculation-service-guide
4. Amazon SP-API, Finances API v0 model (ItemTaxWithheldList, TaxCollectionModel MarketplaceFacilitator, ProductAdsPaymentEvent baseValue / taxValue / transactionValue): https://developer-docs.amazon.com/sp-api/docs/finances-api-v0-model and https://raw.githubusercontent.com/amzn/selling-partner-api-models/main/models/finances-api-model/financesV0.json
5. French tax administration (BOFiP), deemed supplier for marketplaces: https://bofip.impots.gouv.fr/bofip/13160-PGP.html
6. Irish Revenue's explanation of the EU deemed-supplier rules (the same EU directive): https://www.revenue.ie
7. A2X, VAT on Amazon fees: https://www.a2xaccounting.com/resources/vat-guide
8. Seller Central Europe forum, Amazon's August 2024 notice on fees invoiced by its UK branch: https://sellercentral-europe.amazon.com/seller-forums (thread cd546ed0…)
9. A2X, Amazon marketplace facilitator tax: https://support.a2xaccounting.com/en/articles/4817188
10. Reimbursements outside the scope of VAT (compensation, no supply), as explained by Link My Books and Zmartly.

#### Amazon Ads (Amazon reports → Advertising)

The Advertising tab connects the **Amazon Ads API** (Europe) and shows, for Amazon UK or Amazon
France and a period:
- spend, ad sales, **total sales** (every order placed in the period, ads and organic, including
  VAT, as Seller Central's Sales dashboard), ACoS, **TACoS** (spend ÷ total sales, both excluding
  VAT, the same as Profit & Loss's TACoS), ROAS, **ad orders** (the orders Amazon gives to the ads),
  **total orders** (ads and organic), ad units, impressions, clicks, CTR and CPC (each with an ⓘ), as
  compact cards across the whole screen width; Account, Period (custom dates too), Apply and
  Reset on one line;
- tables by ad type (Sponsored Products, Brands, Display), Sponsored Products by SKU, and
  Sponsored Brands / Display by campaign, each with a **TACoS** column: an ad type's or campaign's
  spend ÷ the account's total sales (the ad types add up to the TACoS card), a SKU's spend ÷ that
  SKU's own total sales; and **Ad orders**, **Total orders** (the account's, or the SKU's own) and
  **Ad units** columns.

The figures are in the profile's currency, with sales within 7 days of a click as Amazon
attributes them. There is no VAT switch: the figures are as Amazon reports them, the same as
Seller Central, and each card's ⓘ (and the ⓘ by the heading) says which way:
- **Excluding VAT:** spend and CPC (Amazon invoices the VAT on ads separately).
- **Including VAT:** ad sales (the price the customer paid), as Seller Central reports them.
- **Total sales:** including VAT, like ad sales (its ⓘ gives it excluding VAT too).
- **TACoS:** spend ÷ total sales, both excluding VAT, the same as Profit & Loss.
- ACoS and ROAS mix the two exactly as Seller Central does, so they match it for the same dates.
  Orders, units, impressions, clicks, CTR and conversion are counts: no VAT.

Until it's connected the tab says **Not connected**, and Profit & Loss shares the account's ad
charges over the SKUs by revenue (marked *estimated*). Once connected, and loaded back to the
start of the period shown, Profit & Loss uses each SKU's own Sponsored Products spend. Sponsored
Brands and Display are account-level ads, excluding VAT there too (UK ads carry 20% VAT, which is
reclaimed; France's are reverse-charged).

- **Syncs:** production asks Amazon for the last 14 days every day at 09:20 (the first time,
  the last 90 days, asked for in parts of 31 days; on dev 35 days, and a dev copy loaded with
  fewer is filled back to 35 days once, so "last 30 days" is complete). Amazon makes each report in the
  background, sometimes over hours: the sync asks for them, waits about 3 minutes for quick ones,
  and the rest are collected automatically (every 15 minutes, in every copy) once ready; the card
  says how many are being made. A report made in the last 12 hours isn't asked for again; one not
  made within 6 hours fails and is asked for by the next sync. A period counts for Profit & Loss
  once all its Sponsored Products parts are in. Amazon restates recent days, so each day is replaced, never added twice.
  **Sync Amazon Ads now** (Connected accounts → Amazon) asks in between, in any copy; dev only
  syncs that way.
- **Who:** super admins connect, choose the profiles, sync and disconnect (permission
  `amazon_ads.manage`). Admins see the figures.
- **Security:** the authorisation (refresh token) is kept encrypted with `AMAZON_ADS_TOKEN_KEY`.
  It is never shown or logged. Disconnecting removes it and keeps the reports.

**Setting it up (once Amazon approves the Ads API application):**
1. In the Amazon developer console, open the Login with Amazon **security profile** linked to the
   Ads API application. Under *Web settings*, set *Allowed Return URLs* to
   `https://insights.homiely.com/amazon-ads/callback` and
   `https://dev.insights.homiely.com/amazon-ads/callback`. Copy its **Client ID** and
   **Client secret**.
2. On the server, make a token key for each environment (a different one for prod and dev):
   `docker compose run --rm --no-deps web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
3. Add these lines to that environment's `.env`, then deploy (or `docker compose up -d`):
   `AMAZON_ADS_CLIENT_ID=…`, `AMAZON_ADS_CLIENT_SECRET=…` and `AMAZON_ADS_TOKEN_KEY=…`.
4. As a super admin, open **Connected accounts → Amazon** (account menu) and click **Connect
   Amazon Ads**. Sign in with the Amazon account that runs the ads and allow access. You come back
   to Connected accounts.
5. Check the **Profile for Amazon UK** and **Profile for Amazon France** (each country's seller
   profile is chosen automatically when there's only one), then **Save profiles**.
6. Wait for the 09:20 sync (production), or click **Sync Amazon Ads now**. Each report takes
   Amazon a few minutes to prepare. The figures are on Reports → Amazon reports → Advertising.

**Checked against our own money** (the reconcile script on dev, 7 Dec 2026, settlements of
October and November 2026):
- the UK orders carried 422 separate Tax lines (£971.55), and the French ones 55 (€206.46): the
  product price Amazon posts has no VAT in it;
- France had 46 VAT-withheld lines (−€204.01 on sales): the deemed-supplier rule;
- with the fees counted as posted, our lines add up to Amazon's UK payout to the penny, with no
  separate VAT-on-fees line: the fees include their VAT. The referral fee is 20.5% of the French
  price without VAT, which fits 15% of the price with VAT, plus 20% VAT;
- in both modes the latest UK settlement adds up to its payout (£2,635.04).

**Inventory Health** answers the other half of stock control. The Stock tab says when to reorder
from the supplier; Inventory Health says whether the stock already at Amazon is costing money,
and what to do about it. It shows one account (Amazon UK or Amazon France) from Amazon's latest
daily **Manage Inventory Health** report (read at 06:10, or Sync now on Connected accounts →
Amazon), plus its **stranded inventory** report:
- **cards:** stock value at Amazon (units there and inbound × landed cost, excluding VAT, in £),
  units at Amazon, sell-through (units shipped in 90 days ÷ units there now), weeks of cover,
  **ageing 91–180 days** (these reach the aged-inventory surcharge within 90 days), **aged 181+
  days** (charged the surcharge every month), Amazon's estimate of the next surcharge and of next
  month's storage fee, **low stock** (under about 4 weeks of supply, the low-inventory-level fee),
  excess, stranded and unfulfillable units. Each has an ⓘ;
- **What to do now:** each SKU that needs something, most urgent first: aged stock being charged
  (cut the price, promote it or move it to the storage unit), low stock at Amazon (send from the
  storage unit when it has some, else see Stock for reordering), stock ageing towards 181 days that
  won't sell in time at the last 90 days' pace, stranded listings, unfulfillable units, then
  excess (don't send more). The most money at stake first in each;
- **Stock by age** (units and value), and **storage charged by month** (storage, aged surcharge
  and low-inventory fee from Profit & Loss's money, in £);
- a table by Amazon SKU with live search: value, available, inbound, reserved, the storage unit,
  ages, sales, sell-through, cover at Amazon and with the storage unit, Amazon's storage and
  surcharge estimates, excess, unfulfillable, Amazon's own recommendation, and what it needs.

SKUs sharing a barcode share one stock, which Amazon lists under each: it is counted once, against
the sales of every listing, and its needs are listed once. Amazon's IPI score and capacity limits
aren't in its API, so they aren't shown.

**Search & Brand** shows how shoppers find Homiely's products on Amazon search, for one account and
the last week, 4 weeks or 13 weeks (optionally one product), from **Amazon Brand Analytics** (it
needs Brand Registry and the app's Brand Analytics role):
- **cards** (arrows: change in points against the weeks before): search volume of the queries that
  showed your products, and your share of each step on them: **impression share** (are you seen),
  **click share** (are you chosen), **basket share** and **purchase share** (do you win); your click
  rate and conversion against the market's (in each ⓘ); queries with sales; your purchases; and Amazon
  Ads spend on search terms with no orders;
- **Opportunities** (shoppers buy, but you're seen on under 10% of what's shown), **Seen, not clicked**
  (your click share under 60% of your impression share: image, price, reviews, title), **Clicked, not
  bought** (purchase share under 60% of click share: the listing doesn't close), **Strongholds** (20%+
  of the purchases, with the ad spend on the same term);
- with Amazon Ads connected: **ad search terms with no orders** (negative keyword candidates) and **ad
  search terms to target exactly** (2+ orders, not yet an exact keyword), from the Sponsored Products
  search term report the Amazon Ads sync now loads too (never counted as more ad spend);
- **Top search queries** with live search: searches, the four shares (and their change), your
  purchases, click rate and conversion against the market's, the median price clicked (yours and the
  market's), and ad spend;
- **Search funnel by product**: each product's times shown, clicks, basket adds, purchases and sales
  from search, all queries together.

Amazon gives no organic rank position through its APIs; impression and click share are how visible
you are on each query. Brand Analytics' figures come by week (Sunday to Saturday), a few days after
the week ends.

**Ranking** shows each product's Amazon **Best Sellers Rank**, for one account, read every day at
06:50 (Sync now: "Amazon rankings (Best Sellers Rank)" in Connected accounts → Amazon). Every active
listing and anything sold in the last 90 days is read.

- **One row per product family** (the catalogue's master product, e.g. Bread proofing baskets; else
  Amazon's parent listing), showing its best-ranked variation, with units for all variations
  together. ▸ (or Open all) shows each variation's own rank; variations usually share the family's.
- The big number is the product's best **sub-category** rank (e.g. **#12** in Bread Proofing Baskets);
  under it, smaller, any other sub-category and the **main category** rank (e.g. #1,234 in Home &
  Kitchen). Category names link to Amazon's best-sellers list.
- **History**: the rank 10 and 20 days, 1, 3 and 6 months and a year ago, in the same sub-category
  (the nearest earlier day read, if that day wasn't), with ▲ / ▼ places since. Amazon gives only
  today's rank, so these columns fill in as days pass from the first read. **Best**: the best rank
  since reading began; a **30-day trend**: a small line of the rank over the last 30 days, higher up
  is better (green climbing, red falling).
- **Cards**: products ranked, in the top 10 and top 100 of their sub-category, climbing and falling
  (20% and 5+ places against 10 days ago), the biggest climber and faller.
- **Why it moved**: the last 10 days against the 10 before, from the app's own figures: out of stock
  (or ran out) at Amazon, Sponsored Products spend up or down 30%+, average price up or down 5%+,
  units sold up or down 25%+. These are grey (information: less ad spend isn't bad in itself),
  red only while the rank is falling and the change could be why (ad spend down, price up, units
  down), green only while it's climbing and the change could be why. Out of stock is always red.

The rank moves through the day with sales; the daily reading is a snapshot. Amazon doesn't give
organic search position (where a product appears for a keyword) through its APIs.

**Sales & Traffic** shows Amazon's own Sales and Traffic report (the figures in Seller Central's
Business Reports), for one account and the last 7, 30 or 90 days, against the same number of days
before (▲ / ▼). It's read every day at 05:50 (Sync now: "Amazon sales & traffic"): the account's
day totals for 120 days at once, and the figures by product one day a report (the last 2 days again
each run, as Amazon restates them, and 6 older days, so 120 days by product fill in over about three
weeks; the page says while they're still coming).

- **Cards**: sessions, page views, units ordered, sales (including VAT), conversion (units ÷
  sessions), Buy Box % (weighted by page views), sales per session and order items.
- **Chart**: sessions by day (bars) and conversion (line); hover a day for its figures.
- **Needs attention**: Buy Box under 90% (20+ page views); conversion or sessions down 30%+ (30+
  sessions); 50+ sessions at under half the account's conversion; sessions up 50%+ (watch the stock).
- **By product**: one row per family (as Ranking), ▸ for each variation, with search.

**Listing Health** checks every active Amazon listing (and anything sold in the last 90 days) with
Amazon's Listings API, daily at 06:20 (Sync now: "Amazon listing health"). It needs the seller ID,
taken from the Amazon Ads connection (or AMAZON_SELLER_ID in the server's environment file). Each
day's check is kept 60 days.

- **Cards**: listings checked, buyable, can't be bought, with errors, with warnings, Buy Box lost,
  the average content score and content gaps; the red figures open the matching listings below.
  A red line says when a listing that could be bought a week ago can't now.
- **Fix first**: can't be bought (or not on Amazon), Amazon errors, Buy Box lost, low conversion,
  warnings, then content gaps; within each, the best sellers first. Each says **why** and **what to
  do**: Amazon's own message with the step for it (title, image, price, compliance, approval…);
  for a listing that can't be bought without an error, out of stock at Amazon (and what's on the
  way), no price, or an inactive FBM offer; for content gaps, exactly what's missing (e.g. "Add 3
  images"). Seller Central ↗ opens the SKU in Manage All Inventory.
- **Content score** (0–100): title of 40–200 characters with no objection from Amazon (25), 5 bullet points (25), 7+ images
  (25), a description of 200+ characters (10), backend search terms of 100–249 bytes (15; Amazon
  ignores more than 249). 70+ is good.
- **Every listing**: status, errors and warnings, score, images, bullet points, price, and its
  sessions, conversion, Buy Box and units over 30 days (traffic is the ASIN's, from Sales &
  Traffic), **Amazon says** (its first message, in full on hover) and **What to do** (the most
  urgent step); filter chips and search; ▸ shows every step, all Amazon's messages and each
  content check.
- **Suggest with Claude** (in a listing's ▸): reads the listing from Amazon as it is now (title,
  bullet points, description, search terms, attributes, Amazon's messages) with its content checks
  and 30-day figures, and Claude suggests a better title (within Amazon's limit, e.g. 75 characters
  when Amazon asks), 5 bullet points, search terms (cut to 249 bytes), a description, images to add,
  what to do about each Amazon message and other steps for sales, plus facts the listing should
  state that Claude wasn't given (it doesn't invent them). Each has a Copy button. **Nothing is
  changed on Amazon.** The latest suggestion stays with the listing (✦ in What to do). It uses the
  server's ANTHROPIC_API_KEY (the same as Support's) and has its own hard monthly cap in code,
  `LISTING_AI_MONTHLY_BUDGET_USD` (10 dollars; the page shows how much is used), model
  `LISTING_AI_MODEL` (claude-opus-5-5); a suggestion costs about 3-6 cents. No key: the button
  says it's off.

**Lost & Damaged** shows units Amazon lost or damaged in its warehouses, what it paid back, and
what it still owes, for one account (Amazon UK or France) and a period (30 days to 18 months).
It reads two Amazon reports every day at 06:40 (`sync_lost_damaged`; the first run reads the 18
months Amazon keeps, later runs the last 60 days): the **inventory ledger's adjustments**
(GET_LEDGER_DETAIL_VIEW_DATA, with Amazon's reason codes: M misplaced, 5 unrecoverable, F found,
E/Q damaged at Amazon, 6 damaged on the way in; H customer damaged, K defective, U supplier
damaged and 7 expired aren't Amazon's fault) and the **reimbursements report**
(GET_FBA_REIMBURSEMENTS_DATA). No buyer data.
- **Cards**: lost by Amazon, found again, damaged by Amazon, reimbursed units and money, **still
  owed**, **claim now** and not Amazon's fault.
- **Owed by Amazon**: per SKU, oldest first, units found again cancel losses and units Amazon
  reimbursed for warehouse loss or damage pay them off; what's left is listed with its date,
  fulfilment centre, reference and the date to claim by (60 days after the loss). **Claim now**:
  over 30 days old (Amazon usually reimburses by itself before that), so open a case in Seller
  Central; **Waiting**: Amazon may still pay; **Too late**: the window has closed.
- **What happened** (units by reason), **Reimbursed, by reason**, **By SKU** and every
  **reimbursement** (case, units, money or replacement units). Each table downloads as CSV.

**Returns & Quality** judges each product by its returns (the Returns page lists them all), from
the synced returns and sales; nothing new is read from Amazon. Marketplace (UK, France or both)
and period (30 days to a year), compared with the same number of days before.
- **Cards**: return rate (▲/▼ against the period before), units returned, **product-related**
  share, came back sellable (FBA), damaged or defective, and products to check.
- **Why they came back**: each reason sorted by who it points at: **the product** (defective, not
  as described, poor quality, missing parts), **the customer** (no longer needed, ordered by
  mistake…) or **the delivery** (damaged in transit, late, never arrived). FBM reasons are the
  customer's words, matched by keywords.
- **Condition when returned**, and the last **12 months** (return rate and product-related rate).
- **By product**, products to check first: sold, returned, rate and the period before's,
  product-related returns, damaged or defective units, top reason and why to check it: a return
  rate of 10% or more (3+ returns), product complaints of 5% or more (2+ returns), or a rate that
  doubled. Export CSV.
- **What customers said**: their comments, product-related first, by SKU.

### Returns (admins and super admins)

Returns has two tabs: **Amazon returns** and **eBay returns** (coming soon).

Amazon customer returns for **UK and France** (FBA and FBM), synced every morning. No buyer
details are kept (no name, address, email or phone): only the Amazon order ID, what came back,
when, why, its condition, Amazon's status, the fulfilment centre, the licence plate number and the
customer's comment.

**Each return is under its own order's marketplace.** With the unified EU account, Amazon's UK
and France returns reports both list every return. The sync reads both and stores each return
once, under the marketplace its order was placed on, which the sales sync records from the
orders report's sales channel. Where the order isn't known, it uses the FBM report's currency,
or the only marketplace whose report listed it, or else UK.

Returns stored before this fix were under both marketplaces, so UK and France showed the same
figures. Fix them once (about an hour; it prints the rows per marketplace before and after, and
the copies removed):

```
docker compose exec worker python -m scripts.fix_returns
```

- **Summary cards** (Amazon UK, Amazon France), always both: units returned in the last 7, 30
  and 90 days, and the **return rate**: units returned ÷ units sold in the same period and
  marketplace (France's from its synced sales).
- **Marketplace filter**: Amazon UK (the default), Amazon France, or Amazon UK + France. Everything
  below the cards follows it.
- **Most returned SKUs** (with pictures): units returned, return rate and the most common
  reason, for the chosen period.
- **Reasons** and **Condition** (Amazon's disposition: sellable, defective, damaged…): simple
  bars. FBM returns don't report a condition.
- **The returns**, newest first, with filters: marketplace, period (7 days to 1 year), SKU or
  ASIN, and reason. Each shows the order ID, return date, SKU and picture, quantity, reason,
  condition, status, fulfilment centre, licence plate number, the customer's comment and the
  SKU's return rate in the chosen marketplace. Returns synced before these details were kept show
  "–" until the sync reads their period again.

Each **SKU page** has a **Returns** section: its return rate over the last 90 days and its
latest returns.

To load the last 12 months of returns once (about an hour), on the server:

```
docker compose exec worker python -m worker.jobs backfill_returns
```

### Shipments

**The New / Edit shipment form** looks like the order's Move to production form, with five
sections: **Basics** (order, forwarder, reference, the **Alibaba link** pre-filled from the
order's), **Transport**, **Carton distribution**, **Destinations**, and **Freight cost and
payment**.

**Carton distribution** is the packing list. Each row is one carton type: SKU, carton size L × W × H
cm, gross kg per carton, number of cartons and units per carton.
- **Mixed SKUs**: cartons holding several SKUs. Choose **Mixed SKUs** as the SKU, then list
  what one carton holds (SKU and units, **+ Add SKU**). The row is labelled like
  `C · Mixed (10× RUG-FF-WH-L + 10× RUG-FF-GR-L) · 40×40×60`. Each SKU's units count towards its
  total and towards every destination the cartons go to.
- **The summary**, under the rows: carton types, total cartons, gross weight, CBM, and per SKU its
  units packed "of" its **units in this shipment** (at first, what's left to ship on the order).
  It reads e.g. "150 of 150 ✓".

**Destinations**: each destination's details as before, and its **Contents**: cartons of a
carton type, with "15 of 37 left" under each (live, across every destination), and
**+ Add content** for another type. Each destination's units per SKU, gross weight, CBM,
volumetric and chargeable weight come from its contents. The chargeable weight is shown with
each destination and in the Freight cost and payment summary.

**Errors only on Save.** While you type, hints are neutral ("140 of 150", "15 of 37 left"). Save
checks everything:
- every field filled in;
- each SKU's units fully packed;
- no carton type allocated more than it has;
- every carton allocated.

It lists the problems at the top of the form, each a link to its field, and the list follows
your fixes. A field filled in wrongly (e.g. 0 cartons) says so when you leave it.

**Weights are in kg with 2 decimals** everywhere, and totals are sums of the rounded values. CBM
has 3 decimals.

Shipments saved before the packing list were converted on deploy (migration 0048), with every
total unchanged. That only works where it can be told without guessing: one SKU and one carton
size per destination, with the units dividing evenly. Any others are listed, and open on Edit
with a carton type per carton size and the units per carton left to fill in. To see the list
again:

```
docker compose exec web python -m scripts.shipment_packing
```

Goods from one purchase order on their way to **Amazon UK**, **Amazon FR** and / or our storage
unit (**Private UK**). One shipment (one forwarder booking) can go to **several destinations**;
each destination is a **leg** with its own contents, cartons, tracking and status. Everyone can
see, create, change and receive shipments; admins and super admins can cancel one, and only
super admins can delete one.

**The list** shows shipments on the way first, soonest ETA first, then the rest. Each card shows
the shipment number, status (or "2 of 3 received"), a badge per destination, PO number, SKU
pictures, units, and per destination its cartons, tracking and status, with an ETA countdown
("arrives in 12 days"; overdue ones in red). Filter by destination or status; search by
shipment number, PO number, SKU, tracking number or FBA shipment ID.

**New shipment**: press **New shipment** and choose the order, or press **Create shipment** on
an order page. Only **Ready for shipment** orders (press **Mark ready for shipment** on the
order first) with units left can be shipped, and never DDP orders (the supplier delivers).

Shared by the whole shipment:
- the **shipment number** (automatic: `SH-2026-001`, … in order, per year) and the order;
- the **freight forwarder** (add forwarders on the Suppliers page, type Freight forwarder) and
  their **reference** (e.g. J10080025);
- **transport**: Sea, Air, Rail or Truck, the vessel and voyage, and the **dispatch date**
  (DD/MM/YYYY; not before the day the order was marked ready for shipment). There's no
  shipment-wide ETA: each destination has its own;
- **notes**.

For each **destination** (the form starts with one per destination in the order's planned
split; **+ Add destination** adds another):
- **Destination**: Amazon UK, Amazon FR or Private UK.
- **FBA shipment ID** (Amazon UK / FR, **required**: from Seller Central, it starts with FBA,
  e.g. FBA15K2X9QZ1). The form won't save an Amazon destination without one.
- **Delivery address** with postcode. Private UK is filled in from the company profile and is
  required. For Amazon, type it, or press **Look up** next to the FBA shipment ID: Amazon tells
  the app the fulfilment centre code (e.g. BHX4), and if an earlier shipment (or DDP delivery)
  went to that centre its address is filled in. (Amazon's API gives the centre's code, not its
  full address, so the first time you type it yourself.)
- **Contents**: each SKU of the order, filled in with what's left to ship (and no more than
  what's left of the planned split for that destination). A destination you add starts with
  only what the destinations above it haven't taken (0 where nothing is left), and follows them
  as they change until you type its units yourself. Across all destinations a SKU can't ship
  more than is left on the order; the form shows what's left as you type, and won't save more.
  A destination with no units can't be saved: remove it or add units. Under each units box a
  grey hint says "of 500 total" on the first destination and "200 remaining" on later ones.
- **Cartons** (required): at least one carton size per destination: how many cartons, L × W × H
  (cm) and kg **per carton**, all above 0; **+ Add carton size** adds a row. Filled in from the
  order's packing details where there are some. Totals of cartons, weight and CBM show per
  destination and for the whole shipment. If one is missing, the message says which
  destination.
- **Courier** for the last mile (DPD, UPS, DHL, FedEx, Royal Mail, Evri or Other) and the
  **tracking numbers** (one per line, or separated by spaces); each becomes a link to the
  courier's tracking page (except Other).
- **ETA** (required, DD/MM/YYYY): dispatch + 60 days until you change it; never before dispatch.
  The shipments list shows each destination's ETA, and the earliest–latest range for the
  shipment.

With the FBA shipment ID the app asks Amazon about that destination after every stock update,
and once Amazon counts the units as Inbound it stops counting them as Transit. Amazon
destinations saved before the ID was required show **FBA ID missing**; add it on the next edit
(the shipment won't save without it).

**Statuses**: each destination goes **Booked → In transit → Delivered → Received**. The
shipment's own status follows its destinations: the earliest of them, with "1 of 2 received"
while some are received. Change it with the **status dropdown** next to the shipment number
(it sets every destination); a shipment with several destinations also has one on each
destination. A simple change forwards saves straight away, with a small **Saved**. These ask
first, in a small window (closing it puts the dropdown back):

- **Received**: the received-units form (below).
- **Cancelled** (admins and super admins): gives the units back to the order.
- **Any move back** (super admins only).

Everyone else can only move forwards, and a received destination can't be changed.
**Super admins** can choose any status, back from Received too (e.g. Received → In transit).
That **reverses the receipt**: units it added to storage (Private UK) are taken back out with
reversing entries (the ledger keeps both), the units count in **Transit** again and the
destination shows "Receipt reversed". If the order was already Completed (or was waiting to
be), its status isn't changed, but the order page notes that a receipt was reversed until the
destination is received again. Super admins can also cancel a shipment with a received
destination (its receipt is reversed first) and reopen a cancelled one while its units are
still free on the order. Every change is in the activity log: who, when, old → new, and
"reversed receipt" where it applies.

**Received** (the dropdown): enter the units that actually arrived for each SKU (filled in with
the units shipped); any shortfall is highlighted in red as you type and noted afterwards. For
**Private UK** the received units are added to the storage unit's stock (the **Storage** box).
When every unit of the order is on a shipment and every destination of every shipment is
received, the order page suggests **Mark as completed**.

**After creating a shipment** for an order in Ready for shipment: once all the order's units
are on shipments, a window asks "All units of PO-… are now on shipments. Mark the order as
Completed?" (**Mark completed** / **Not now**). If the order has no balance paid date yet, the
window asks for it (DD/MM/YYYY, same rules as the order form) and it's required to complete.
While units are left, there's no window, just a note ("120 units still to ship").

**When the freight is paid**: saving a **Freight paid on** date while a destination is Booked
asks "Freight is paid. Change status from Booked to In transit?": **Yes, in transit** moves
every Booked destination to In transit (logged); **Not now** leaves them.

**Delete** (super admins, the bin): type the shipment number to confirm. Its units go back to
the order as not shipped, and anything its received Private UK destinations added to storage is
taken back out.

**The Amazon shipments tab** (Shipments → Amazon shipments, read-only): every FBA inbound
shipment Amazon has for us, UK and France, synced twice a day (on dev with **Sync Amazon
shipments now**). It uses the screen's full width and fits a laptop screen without scrolling
sideways. For each shipment:
- the **FBA ID** in bold, the marketplace, destination fulfilment centre and Amazon's name. The
  marketplace is the destination warehouse's country (a plan filed under Amazon France can ship
  to a UK warehouse: it shows as UK);
- **Plan created**: when the shipment's plan was made. Amazon's API dates only the plan, so
  Seller Central's own "Created" on the shipment summary can be a few days later;
- **Route**: **China → UK** (stock from our suppliers through the forwarder) or **UK → UK**
  (stock sent from our own warehouse to Amazon UK), from the ship-from country Amazon has for the
  shipment (only the country and town are kept). When Amazon doesn't say, one of our shipments
  counts as from China ("from our shipment"). The **Route** filter shows one or the other;
- the **delivery window** with its first and last day one under the other;
- **Our shipment**: the shipment (or DDP order) whose Amazon destination has this FBA ID. When
  none has, a **likely** one is shown in amber with a **?**: our shipment number in Amazon's
  shipment name, or an Amazon UK / FR destination of ours with no FBA ID yet, the same SKUs and
  total units within 10%. Nothing is saved: to link it for good, open it and enter the FBA ID on
  its Amazon destination. UK → UK shipments usually have no shipment of ours.
- **Tracking and status**: the box tracking numbers (or freight PRO / bill of lading) Amazon has
  for the shipment. With **Amazon's partnered carrier** (e.g. UPS booked through Amazon) Amazon
  keeps the tracking and its API doesn't give it out: the row's "Amazon partnered · tracking numbers
  in Seller Central" opens the shipment's **Carrier updates** there (each box's tracking number and
  where it is), and it's never **Missing tracking IDs**. The **FBA ID** opens its shipment summary
  in Seller Central (on the Overview panel too). Amazon's own
  status (v0) is used when it's further along than the current API's. A shipment Amazon has
  received units of is never **Overdue**, and one marked as shipped only after its delivery window
  ended is expected 5 days after it was shipped. To see exactly what Amazon says about one
  shipment (read-only):
  `docker compose exec -T web python -m scripts.fba_shipment_check FBA15N0T4DFQ`.

### Templates (account menu; super admins edit, admins view)

Every template is a panel, closed until you open it, in two groups: **Agreements** (Supplier
Agreement, Supplier Agreement (DDP), Freight Forwarder Agreement) and **HR letters** (employment confirmation, salary
confirmation, reference, leaver confirmation). Each panel's header shows the template's name,
when and by whom it was last edited, and its version. Open it to see the text, **Save as a new
version** (super admins), **Preview (sample PDF)**, which shows a sample with the text in the
form whether saved or not, and the **Version history** (for agreements: who changed which
clauses and when, with the old and new wording).

Agreement clauses: one point per line; a line starting with "- " is a sub-point; freight
clauses can use {route}; DDP clauses {origin} (the supplier's country), {importer} (the import
clause: the importer-of-record clause for the order's choice, each of the three editable) and
{eori} (our EORI number). New agreements use the latest version; ones already made keep theirs
(the version is noted in the order's activity, not printed on the agreement). HR letters: one
paragraph per line, with placeholders such as {name}, {salary} (in the employee's pay
currency), {employed} ("employed", or "engaged" for a contractor) and {deductions} ("National
Insurance" in the UK, "other statutory deductions" elsewhere); the page lists them all.

### HR Management (account menu; HR and super admins; admins read-only)

Employees, payslips and employer letters, in their own module, for staff in **any country**.
Everything sensitive is protected: date of birth, national ID and tax ID, NI number, bank
details and right-to-work document references are **encrypted** in the database (and so in
every backup), HR files are encrypted on disk, and these values are **masked** on screen (NI
**QQ ** ** ** C**, IBAN ****6702) until someone allowed to clicks **Reveal**. Every view,
change, reveal and download is written to the **access log** (who, when, what; never the values
themselves); each employee page shows its own.

Who can do what: the **HR** role and super admins do everything here (only super admins delete
leavers). **Admins** can look but not change: sensitive values stay masked with no Reveal, and
they can't open documents, issued letters or payslip PDFs.

- **Employees**: search, filter active/leavers/department, add, edit (sensitive fields are
  blank on the form: blank keeps what's saved), upload documents (PDF/JPG/PNG, encrypted), and
  **Archive as leaver**. Each has a **country of employment**, a **pay currency** (GBP, PKR,
  EUR, USD…) and is an **employee or a contractor**. Everyone has a full local address, phone,
  emergency contact, national ID (e.g. CNIC) and tax ID (both optional), bank name, account
  holder, payment method (bank transfer, Wise, other) and, outside the UK, account number or
  IBAN and SWIFT/BIC. The **UK-only** details (tax code, NI number and category, student loan,
  sort code and account number, right-to-work check and follow-ups) appear only when the
  country is the United Kingdom; elsewhere they're hidden and not needed. **Pension**: everyone
  is **No pension** (we don't offer one yet); the pension scheme, percentages and tax relief
  (relief at source or net pay, kept for later) appear only when Pension is set to Workplace
  pension for that employee.
  **Home** shows reminders: probation ending within 30 days, right to work expiring or a
  follow-up check due within 60 days (UK employees only), contracts ending within 60 days.
- **Delete permanently** (leavers only, super admins): type the full name. Blocked while payroll
  records must be kept: 3 years after the end of the tax year of the last payslip (the tax
  year of the employee's country). The page shows the date it becomes possible.
- **Payroll**: choose the month (or week) and payment date; every active employee paid at that
  frequency gets a draft payslip, **in their own currency**, pre-filled from last time. UK
  employees have PAYE, NI and student loan lines (pension lines only with a pension): enter tax and NI **by hand from
  Basic PAYE Tools or your payroll provider**. Everyone else has generic lines (income tax,
  social security, advance repayment, other; pension only with a pension) from your local adviser; contractors
  are paid gross. The app adds up gross, deductions and net, keeps year-to-date totals for the
  **country's tax year** (UK 6 April, Pakistan 1 July; change a country's start under **Tax
  years by country** on the Payroll page), and can cross-check your software's net pay.
  **Approve and lock** locks every payslip; corrections are an **adjustment payslip**. Download
  the PDF, email it (a normal PDF attachment),
  and export the summary (CSV or Excel) for the accountant. The summary totals **each currency
  separately**; enter the run's exchange rates (1 GBP = how many PKR, say) under **GBP
  equivalent** to see the whole run's gross, net and cost in pounds.
- **Letters**: from an employee, **Generate letter** (employment or salary confirmation,
  reference, leaver confirmation), tick "Include salary", add an addressee and purpose, preview,
  then generate the PDF and Word on letterhead with a reference (HR-LTR-2026-0001). Salary is
  in the employee's currency, and there's no UK-only wording for staff abroad. The wording is
  in **Templates → HR letters**.

#### Setting up the HR encryption key (once per environment)

1. Generate a key on the server, in that environment's folder:
   `docker compose run --rm --no-deps web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
2. Put it in that environment's `.env` as `HR_ENCRYPTION_KEY=...` (dev and production get
   **different** keys), and save it in your password manager **straight away**: without it the
   HR data and its backups can't be read.
3. Create the backup passphrase file (a long random phrase), readable only by root:
   `openssl rand -base64 48 > .hr-backup-passphrase && chmod 600 .hr-backup-passphrase`
   (in `/opt/homiely-insights` or `/opt/homiely-dev`). Save this passphrase in the password
   manager too: it's needed to restore HR from a backup.
4. Restart: `docker compose up -d`. HR Management then works.

Never put either secret in git, an email or a chat. To rotate the key later: put the new key in
HR_ENCRYPTION_KEY and the old one in HR_ENCRYPTION_OLD_KEYS (old data stays readable).

#### Backups and restores of HR data

The nightly backup writes the business data as before (without HR), plus `hr.dump.enc` and
`hr-files.tar.gz.enc`, encrypted with the passphrase file **before** anything is copied to Google
Drive. If the passphrase file is missing, HR is left out and you're emailed.
`scripts/restore.sh` decrypts and restores them when the passphrase file is present
(`--no-hr` leaves HR out). A dev refresh from production never copies HR data. To check a
backup's HR part by hand:
`openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass file:.hr-backup-passphrase -in hr.dump.enc | docker compose exec -T db pg_restore --list | head`

### Expenses (Reports → Expenses; super admins only)

The business's running costs, for the owner and the accountant. Its own module (app/expenses,
tables `expense_*`, migration 0097), opened from the Reports menu. Every tab has its own view and
edit permission (Access Management → Roles & permissions → Expenses), all super admin only to
start; a role given `expenses.view` and one tab's view sees only that tab.

- **Overview**: subscriptions a month by department (yearly and quarterly ones as a monthly share),
  what renews in the next 30 days, purchases and contractor payments by month (last 6 months),
  loans outstanding, and a warning when a credit card's promotion ends within 60 days.
- **Subscriptions & memberships**: name, provider, what it's for, department, amount and currency,
  monthly / quarterly / yearly, started, renews on (the next renewal is worked out from any renewal
  date), cancelled on, the card it's paid with.
- **Purchases**: from Amazon, eBay or elsewhere: date, seller, what was bought, amount (including
  VAT) and the VAT, department, card, order number, and the receipt (PDF, JPG or PNG, up to 10 MB).
  Filter by dates; the total shows under the table.
- **Contractors**: people who work for us but aren't employees (Pakistan, India, England…): their
  work, department, rate, and each payment with its invoice. A payment can be removed; it stays in
  the history.
- **Loans**: money lent to the company by a person or a company: amount, received on, repay by,
  terms, the repayments (outstanding is worked out) and **internal notes**, never sent to the
  accountant.
- **Credit cards**: issuer, **the last 4 digits only**, business or personal card, holder, limit,
  promotion (e.g. 0%) with its rate and dates.
- **Export** (needs `expenses.export`): any of the tabs at once (all ticked to start), for chosen
  period: a quarter of the last 3 years (this quarter to today and the 11 before it, the last whole
  quarter to start; a new quarter appears and the oldest goes by itself) or custom dates for anything
  older; a number by each table says how many rows the dates give it. Columns: **Default
  columns** (a few per table; the page always opens on these) or **Every column** (internal notes
  stay unticked), and any box can be changed for that export, as CSV (a file per table; several come in a zip) or one PDF, with the receipts and
  invoices if wanted. The tables: Subscriptions (running at any time in the dates), Purchases
  (bought in the dates), Contractor payments (paid in the dates), Loans (still owed, or repaid
  since the start), Loan repayments (in the dates) and Credit cards. **Email to an accountant**
  (needs `expenses.email`; accountants are in HR Management → Accountants) sends the same files as
  attachments, up to 20 MB; **internal notes (Loans) and repayment notes are never emailed**, even
  if ticked. Dev and staging send only to MAIL_REDIRECT_TO. Every download and email is logged
  (Recent exports). The PDF, its name and the email are for the company's legal name and number
  (Settings → Company profile), e.g. Shopping Centre Limited, not the trading name. **Send from**:
  the company's Gmail (`EXPENSES_SMTP_*`, the default when set) or the app's usual address
  (`SMTP_FROM`); the log says which. Other app emails always use `SMTP_FROM`.

**Claude connector for Expenses** ("Homiely Expenses", `expenses.connector`, super admins): a
separate connector from Carrier claims, so either module can be removed alone. Address
`https://<site>/connectors/expenses/mcp`, with its own sign-in under `/connectors/expenses`
(authorize, token, register, revoke) and its metadata at
`/.well-known/oauth-authorization-server/connectors/expenses` and
`/.well-known/oauth-protected-resource/connectors/expenses/mcp`. Add it in Claude: Settings →
Connectors → Add custom connector, with that address; a super admin allows it on the page that
opens (`/expenses/connector/approve`), and **Settings → Claude connectors → Expenses** lists approvals with
Revoke. Tools: `expense_options`, `list_expenses`, `get_expense`, `add_expense`, `update_expense`
(only the fields given change), `add_contractor_payment`, `add_loan_repayment`, `monthly_totals`.
No delete, archive, export or email; no receipts or invoices. It can do only what the approving
super admin may (each tab's view and edit permission), and stops if they're disabled or lose
`expenses.connector`. Changes show in History as "Claude connector". Same limits as the Carrier
claims connector (60 calls a minute per connection). Tables `expense_oauth_*` (migration 0099),
token hashes only; dev copies drop production's approvals. Dev: `deploy/edge/sites/dev.caddy` lets
Claude past dev's browser password for these paths too (copy it to `/opt/homiely-edge/sites/` and
reload Caddy).

Departments are in **HR Management → Departments** (`hr.departments.edit`; Advertising, Sourcing &
product hunting, Graphic design, General & operations to start; add, rename, switch off): the same
list for Expenses and for employees' Department. Accountants are in **HR Management →
Accountants** (`hr.accountants.view` / `hr.accountants.edit`). Both are ordinary tables
(`departments`, `accountants`), not HR's confidential schema; changes are in HR's Access log.

Amounts stay in the currency they were paid in (GBP, EUR, USD, PKR, INR, CNY); totals are per
currency, never converted. Nothing is deleted: archive and restore instead. Every addition, change,
archive and removal is in the item's History (table `expense_log`). The app refuses a full card
number or an IBAN typed anywhere in Expenses; never type CVVs or bank details. Receipts and invoices
are kept in the uploads folder (`expenses/`), backed up with the rest. A dev copy of production never keeps Expenses
(scripts/sanitize_copy.py removes them and their files; departments and accountants stay).

### Support (main menu; inventory managers, admins and super admins)

Customer support for every sales channel, and the claims we make with carriers. Its own module
(app/support) with its own tables in a separate database schema, `support`: it only reads the rest
of the app, so it can be removed without touching anything else. The plan is
docs/support-agent-spec.md.

The **Support** menu has each channel's customer support, then **Carrier claims**; the page's
heading is the one chosen (e.g. "eBay customer support"):

- **eBay customer support** (the assistant suggests, people decide; a reply goes to a buyer only
  at the level the owner sets for its case type, see **Sending replies** below). A full-width inbox in three panes, like a chat app.
  **Left**: three tabs, one for each kind of conversation, each listing the **last 90 days**, with
  its count in a green circle: **Cases** (every eBay **item not received** inquiry and **case
  escalated to eBay**, from the eBay returns sync), **Customer messages** (your eBay messages
  with buyers and other members, one conversation each, the buyer's eBay name first; the count is
  those needing an answer) and **eBay notifications** (eBay's own messages; the count is those
  unread on eBay). Under the tabs: a **search** box (username, item, SKU, order, or a message's
  text; it filters the list as you type, in the page, no Enter needed), a **sort** (most urgent first, newest first, oldest first) and filters with their counts.
  Each row shows where it stands as a badge. Cases: **Action needed**, **Waiting for buyer**,
  **Done**. Customer messages: **Needs reply** (the buyer wrote last; **Urgent** in red when the
  assistant says it's a problem to sort soon), **No action needed** (a thank-you or an FYI: moves to
  Done by itself after 7 days without a new message, with an "Automatically" note), **Waiting for
  buyer** (we wrote last: no suggestion is asked for, but **Ask the assistant about a follow-up**
  asks once, about 1p, in the monthly budget) and **Done**. eBay notifications never need a reply:
  **Unread** or **Read**. **Middle**: the conversation, oldest first, under the item's title and SKU (the
  listing, order and tracking are in the Tracking box on the right).
  eBay's events (dispatched, opened, eBay's status now) are small grey lines in the middle; the
  team's decisions are yellow notes marked "only our team sees this". In a message conversation
  the buyer's messages are on the left in white and ours on the right in green; photos show in
  the message (tap one for full size), other attachments as links. eBay's notices show as eBay
  designed them, in a sandboxed frame (no scripts; links open in a new tab), with no reply box. At the
  bottom, the **suggested reply** (every conversation where the buyer wrote last gets one, a
  one-liner when nothing is needed; no blank lines, ending "Kind regards," then "Homiely"; it
  fits the order's eBay status, so a refunded or cancelled order gets an apology and a kind
  confirmation, never a promise to check or come back): **Copy suggested reply** (greyed out when there's no text) and
  **Open on eBay** / **Open eBay messages** (paste it there). **Right**: the assistant's suggestion (case type
  from app/support/playbook.md, a short summary, the next step; amber when a person must decide:
  low confidence, angry buyer, anything outside the playbook; its priority) and **Decide**, optional
  (each with an ⓘ): **Done**, **Suggestion is wrong** (with why: it's how the playbook improves). Then **Tracking**: the courier (told
  from the tracking number), tracking number, the day it was sent, the **tracking status** (e.g.
  Delivered, In transit: eBay's own tracking of the parcel with the courier, on an item not
  received inquiry or a case, read again at every check; a message conversation about the same
  order shows it too, otherwise "Not available"), the listing, the order (linked to eBay) and its
  **payment status**, and
  **Track on Evri / Royal Mail / Yodel** for the live scans, and our **carrier claim** for that
  parcel when there is one (same order or tracking number: its status and **See the claim**; else
  **Start a carrier claim**, a new claim filled in with the tracking number, carrier, order and
  SKU). A message conversation finds its order at each check: eBay's orders
  of the last 120 days are read in one go (a few pages) and the buyer's order of that listing is
  picked (or the buyer's only order); the username is only compared, never kept. Then its tracking.
  The assistant names the courier and tracking number in its reply instead of a placeholder, and
  says when we've already claimed with the carrier. Below them,
  **Checks** (the
  history) and **Set-up and privacy**. A case that changes on eBay comes back; one closed on eBay
  leaves. On a phone: the list, then one conversation on its own with ← to go back.
  **Messages** are read with eBay's Message API (nothing is archived or marked read; the only
  call that sends is Approve and send / Level 2, see Sending replies), through the connected seller's sign-in: it needs eBay's
  `commerce.message` permission, granted by reconnecting eBay (Connected accounts → eBay; it says
  when it's missing). Only the last 90 days are read; a conversation is read again only when its
  latest message changed. A new buyer message gets a suggestion (the messages go to Claude marked
  "buyer" or "us", never with anyone's name). Done holds until a new message arrives. Each run is
  in Connected accounts → eBay → eBay syncs (customer messages, eBay notifications).
  **Buyer data**: the messages and the buyer's eBay name are kept **90 days at most** (deleted
  nightly by support_purge) and deleted at once when eBay's account deletion notification names
  that buyer. Dev reads its own; a copy of production made for dev leaves them out.
  **Check now** reads eBay's open cases and your messages and asks for suggestions (within 15 seconds; at most once
  every 10 minutes). On production it also runs by itself when `SUPPORT_EBAY_SCHEDULED=true`,
  every 30 minutes from 07:00 to 21:00 (07:05, 07:35 … 20:35); dev only with the button. The schedule in
  force is written under the heading and in Connected accounts → Support AI.
  **Sending replies** (v0.9.3). Each case type has a level, set only by the owner (super admins)
  in **Settings → Support autonomy**; nothing raises one by itself:
  - **Level 0** (every type to start): suggest only; copy the reply into eBay.
  - **Level 1**: **Approve and send** under the reply sends it to the buyer on eBay (on the item not
    received inquiry, or in eBay Messages). Edit it first if you like; a changed reply asks for one
    line on why. Only super admins can send (Access Management can give `support.send` to others).
  - **Level 2**, for **Not received, tracking shows delivered** only: the check sends the reply by
    itself when eBay's tracking status (read in the last 2 hours) says delivered, the assistant is
    highly confident and flags nothing, the reply has no placeholders, the order isn't refunded or
    cancelled, the buyer mentions nothing risky (legal action, Trading Standards, a chargeback,
    the police…), it's the conversation's first automatic reply and fewer than 10 went that day.
    Anything else waits for a person.
  Always: never more than one reply to the same buyer in 2 hours; no refunds (there's no refund
  tool); **cases escalated to eBay** can't be answered by apps (eBay has no call for it), so they
  stay copy-and-paste on eBay's case page. Every reply sent (or that eBay refused) shows in the
  conversation (green, "Approved and sent" or "Sent by itself") with a team note, and is kept 90
  days at most. Sending happens only where `SUPPORT_ALLOW_WRITES=true` in the server's `.env`:
  production only. Dev and staging share production's eBay keyset, so they never send (the Approve
  and send button says why).
  **Cost**: only new or changed cases go to Claude, one call each (at most 15 a check), with the
  playbook cached. `ANTHROPIC_API_KEY` (server only), `SUPPORT_AI_MODEL` (claude-opus-5-5 by
  default), `SUPPORT_AI_EFFORT` (medium) and `SUPPORT_AI_MONTHLY_BUDGET_USD` (20) are in `.env`.
  The budget is enforced in code: a call that could take the month over it isn't made, and the
  cases wait for next month. The page shows this month's spend. Only references go to Claude
  (order, item, SKU, tracking, eBay's status), never the buyer.
- **Amazon, TikTok Shop, Website and Temu customer support**: coming later, on the same design.
- **Carrier claims**: one tab per carrier (**Evri**, **Royal Mail**, **Yodel**, **Other**), each with
  its open claims and how many have a follow-up due. Each claim keeps the tracking number (linked to
  the carrier's tracking page), the platform and order ID (linked to the order on eBay, Amazon or
  TikTok Shop; for the website or Temu, paste the order's link), the SKU, the reason (lost,
  damaged, late, wrong address), the carrier's claim number, the item value and the amounts claimed
  and paid, and the dates (sent, claimed, follow up, settled). **Open** shows claims not yet paid or
  rejected, follow-ups due first; **Follow up due** those whose follow-up date has come; **Paid or
  rejected** the settled ones. Search by tracking number, order ID, claim number or SKU.
  On a claim's page, **Update** changes the status and/or adds a note (a call, an email, the
  carrier's answer); every change is kept in its **History** with who and when. The first status
  after Not started fills in "Claimed on" with today; Paid or Rejected fills in "Settled on" and
  clears the follow-up. A new claim gets a follow-up 14 days after it's made. The list is full
  width; a due follow-up is red with **Due today** or **N days overdue** under it.
  **Chasing the carrier:** an open claim's page has a short follow-up email ready to copy (claim
  number, tracking, amount, and the date the carrier promised); send it yourself, then press **I've
  chased them**: noted in the history, next follow-up in 7 days. Nothing is sent from the app.
  **The carriers' emails, read automatically** (production, once the mailbox is set:
  SUPPORT_CLAIMS_MAIL_USER / SUPPORT_CLAIMS_MAIL_PASSWORD, a Gmail app password, and
  SUPPORT_CLAIMS_MAIL_SCHEDULED=true; or **Check carrier emails** on the list): read-only, every 2
  hours, only emails from Evri, Royal Mail and Yodel's own domains, and only those naming one of our
  open claims (claim number or tracking number). The assistant reads each (email addresses, phone
  numbers and postcodes taken out first) and the claim moves on: its status (submitted, waiting,
  more information asked for, approved), **From the carrier** (the date and one line) and **Answer
  due** (the date they promised; the follow-up becomes the day after; asked for more: due today).
  **Paid** or **rejected** is only suggested, with the amount: **Confirm** or **Ignore** on the
  claim's page. No email's content is kept, only that it was read. Each email is one AI call in
  Support's monthly budget. Only references are kept: never type a buyer's name, address, phone or
  email on a claim.

**Buyer data and eBay's account deletion notifications.** Support may keep eBay buyer messages
for 90 days at most (the owner's decision, 8 December 2026), so the app handles eBay's Marketplace
Account Deletion notifications:

- The endpoint is `<APP_BASE_URL>/api/support/ebay-deletion` (production:
  `https://insights.homiely.com/api/support/ebay-deletion`), shown on Support → eBay. It needs
  `EBAY_DELETION_TOKEN` in `.env`: the verification token typed in eBay's developer portal (32 to
  80 letters, digits, `_` or `-`). Without it the endpoint answers 503.
- When eBay saves the endpoint it sends a challenge; the app answers it. Each notification is
  checked with eBay's signature (eBay's public key, fetched once a day per key); one that isn't
  signed by eBay changes nothing. A signed one makes Support forget that buyer at once, in every
  table that holds buyer data (app/support/privacy.py).
- eBay sends a notification for every eBay account that's closed, ours or not. Only the counts per
  day are kept (Support → eBay shows the last 7 days), never who it was about.
- The **support_purge** job (nightly at 03:40 and at start-up, every environment) removes buyer
  data older than 90 days, and the daily counts after a year.

**The Claude connector for Carrier claims** (v0.9.3). Claude (claude.ai) can list, read, add and
update carrier claims in a chat, never delete them, through an MCP server in the app at
`https://insights.homiely.com/mcp` (dev: `https://dev.insights.homiely.com/mcp`):
- **Connect it**: in Claude, **Customize → Connectors → + → Add custom connector** (Pro or Max;
  Team or Enterprise: Organization settings → Connectors), name it "Homiely Carrier claims", paste
  the address, **Add**, then **Connect**. Claude opens the app's **Connect Claude to Carrier claims?**
  page (log in first if asked): a super admin presses **Allow**. That's all; there's no key to copy.
- **Its tools**: `list_claims` (by carrier, status, view or search), `get_claim` (details, links and
  history), `create_claim` (a second claim for the same tracking number and carrier is refused and
  the existing one returned), `add_claim_update` (a status and/or a note, with the date it happened),
  `edit_claim` (correct details; status goes through add_claim_update). No delete.
- **Safety**: every change is checked like the form and kept in the claim's history as "Claude
  connector" (a disabled user with no password that never logs in). Notes with an email address, a
  UK phone number or a UK postcode are refused, on the form too. Sign-in is OAuth 2.1 with PKCE;
  only Claude's own callback address may register (outside production also localhost, for the MCP
  Inspector); access tokens last an hour, refresh tokens 30 days and are replaced at each use; only
  their hashes are stored. Limits: 60 tool calls a minute per connection, 20 sign-in requests a
  minute per address, HTTPS only.
- **Revoke**: **Settings → Claude connectors → Carrier claims** lists each approval (who allowed it, when) with
  **Revoke**, which stops it at once. It also stops if the super admin who allowed it is disabled.
- **Dev**: dev's browser password doesn't cover `/mcp`, `/token`, `/register`, `/revoke` and the
  `/.well-known` addresses (Claude's servers can't type it; the connector's tokens protect them):
  see `deploy/edge/sites/dev.caddy`.

Who: inventory managers, admins and super admins see Support, add and update claims and review
suggestions (`support.view`, `support.claims`, `support.review`); read-only and HR users don't see it.
Only super admins allow or revoke the Claude connector (`support.connector`).

### Settings (account menu; super admins only)

Open it from your initials in the top right → **Settings**.

- **Company profile** (super admins only): your legal company name, trading name, company and
  VAT numbers, EORI number (DDP orders where we're the importer of record), registered address, contact details, and who signs agreements (name and job
  title). Used as the buyer on Supplier Agreements.
- **Logo**: upload a PNG, JPG or WebP (up to 2 MB). It replaces the word "Homiely" in the top
  bar and appears in emails. You can remove it again.
- **Backups**: the last backup, its size and the off-site copy.
- Users moved to **Access Management** (see [section 4](#4-users-and-roles)); old links to
  Settings → Users go there.
- **Amazon sync**: the date your sales history starts on, and the last 10 sync runs, with any
  error messages.

### How the numbers are worked out

**Stock** comes straight from Amazon's FBA inventory. The app keeps every reading for 7 days,
then one reading per day after that.

**Shared barcodes (FNSKU de-duplication).** Amazon stores stock against a barcode (the FNSKU).
Sometimes two of your SKUs use the same barcode, for example `BPB-2P-O` and `BPB-2P-O - Fr`.
Amazon then reports the *same* units under both SKUs. The app knows this, so:

- each SKU card shows that shared stock, with a note "shares stock with …";
- the stock is never added up twice anywhere;
- when checking whether stock will last, it counts the sales of *all* SKUs sharing that
  barcode against that one pile of stock.

SKUs with different barcodes are separate stock.

**Forecast.** The app works out an average number of units sold per day:

1. It looks at the last **180 days** of sales (not counting today, which isn't over yet).
2. It **leaves out days the SKU was out of stock**. A day counts as out of stock when the
   last stock reading that day showed 0 available. Otherwise stockouts would make demand look
   lower than it really is.
3. It splits those days into weeks and works out each week's daily rate.
4. It gives **recent weeks more weight**. Last week counts fully, a week from 4 weeks ago
   counts half as much, 8 weeks ago a quarter, and so on.
5. A new SKU's history starts at its first sale, so it isn't penalised for months before it
   existed.

That's the **base rate**. Then the app allows for the **season**:

6. It looks at **last year**: how fast the SKU sold in the same upcoming days (52 weeks ago, so
   weekdays line up), compared with the 180 days before them. Twice as fast gives a
   **seasonal factor** of 2; half as fast, 0.5.
7. It does the same for up to **5 past years** and averages them, with recent years counting
   more (each older year half as much).
8. The factor is kept between **0.5 and 2.5**, so one odd year can't swing the forecast wildly.
9. With **less than a year of history**, or very few sales (under 20 units in last year's
   180 days), the factor is **1**: no seasonal adjustment.

The **forecast for N days** = base rate × seasonal factor × N, rounded to a whole number.
For example, 4 a day × 1.5 × 30 days = 180 units.

The more sales history the app has, the better it sees seasons: see
[Load sales history (backfill)](#load-sales-history-backfill).

**Does stock last?** (SKU page) The app takes the Amazon stock (available + being processed +
inbound) and divides it by the daily rate. If that's at least the number of days you picked,
the stock covers it. If not, the run-out date is today plus that many days.

**Confidence (High / Medium / Low).** Four checks, each worth 0, 1 or 2 points:

| Check | 2 points | 1 point |
|---|---|---|
| Days of sales history used | 90 or more | 30 or more |
| Units sold in those days | 100 or more | 20 or more |
| How steady sales are from week to week | very steady | fairly steady |
| Share of days out of stock | 10% or less | 30% or less |

7–8 points is **High**, 4–6 **Medium**, 0–3 **Low**. Less than 30 days of history is always
**Low**. **High** also needs a seasonal factor from enough data: with under a year of
history (no seasons to compare yet), or when the factor had to be capped at 0.5 or 2.5, it
shows **Medium** instead.

**All marketplaces.** The forecast, days left, run-out date and suggested order use the sales of
every marketplace combined, per master product: **Amazon UK, Amazon France and eBay** (TikTok
Shop when it's added): every Amazon SKU of the product plus its linked eBay listings, as one
daily series. The SKU page's forecast has a **Breakdown by marketplace** (units in the last 30
and 180 days, and each marketplace's share). A SKU without a master product is forecast with the
SKUs sharing its barcode (Amazon only).

**Status, days left and suggested order.** For each master product:

1. **Pipeline** = everything we have or have coming: Amazon available + reserved + inbound (as
   Amazon reports them) in **every marketplace**, plus **storage** (the storage unit),
   **transit** (to the storage unit, not yet received) and **production** (on orders, not yet on
   a shipment or delivery destination).
2. **Days left** = pipeline ÷ the daily sales rate of all marketplaces (the base rate, without
   the seasonal factor).
3. **Colour** (Overview's Action needed and the Stock cards' dots alike): **Order now** (red) at
   **10 days or fewer**, **Order soon** (orange) over 10 and up to **60 days**, **Healthy**
   (green) over 60.
4. **Runs out** = today + days left. **Order by** = 60 days before that, so a new shipment
   arrives in time. A date in the past means you're already late.
5. **Suggested order** = enough for 60 + 90 = 150 days of sales, minus the pipeline, rounded
   up (never below 0). That covers the wait for the shipment plus 90 days after it lands.

SKUs that sold nothing in the last 180 days are green with "no recent sales". Shaky
forecasts (Low confidence) keep their colour but say "check manually".

The 10 and 60 can be changed with `ORDER_NOW_DAYS` and `ORDER_SOON_DAYS`, the 60 and 90 of the
order-by date and suggested order with `LEAD_TIME_DAYS` and `TARGET_COVER_DAYS`, in `.env` (see
[section 7](#7-configuration-env)). The 180-day history window is fixed.

---

## 4. Users and roles

### The five roles

Open your **initials** (top right) → **Access Management**. It has two tabs: **Users** (admins
and super admins) and **Roles & permissions** (everyone), a table of exactly what each role
may do. The app checks those same permissions on every page and button, so the table is
always right; a hidden button is also refused by the server if someone tries it anyway.

| Role | In short |
|---|---|
| **Read-only** | Sees Overview, Stock, Orders, Shipments and Suppliers (and SKU, order and shipment pages). Can't change anything anywhere; no Returns, Products, Reports, HR, Templates, Tags or Settings. The server refuses any change from a Read-only account. They can't be assigned orders. |
| **HR** | HR Management only, in full: employees, documents, revealing sensitive values, payroll and its approval, letters. No inventory, orders, reports or settings. They start on HR Management after logging in. |
| **Inventory manager** | Overview, Stock, Orders and Shipments: the whole order and shipment process (create, edit, Move to production and Submit, Mark ready, receive, complete), except changing prices or payments after submission, cancelling, deleting or moving a status backwards. Adds and edits suppliers and tags (no deleting). Sees the Amazon Inventory Health report; no other reports, and no Returns, Products, HR, Templates or Settings. |
| **Admin** | Everything an inventory manager does, plus Returns, Products, every Amazon report (and Product costs), changing prices and payments after submission, cancelling orders and shipments, Change status (forwards), deactivating suppliers, HR Management **read-only** (sensitive values stay masked, no Reveal, no documents or payslip PDFs), viewing Templates, and managing users who aren't super admins. No Settings. |
| **Super admin** | Everything: Settings, Company profile, Backups, deleting orders, shipments, suppliers, tags and leavers, moving statuses backwards, editing Templates, password resets, and managing super admins. |

The full list (the same as Access Management → Roles & permissions):

| Permission | Read-only | HR | Inventory manager | Admin | Super admin |
|---|---|---|---|---|---|
| **Overview** | | | | | |
| See the Overview dashboard | ✓ | – | ✓ | ✓ | ✓ |
| **Stock** | | | | | |
| See Stock, In production and each SKU's page and forecast | ✓ | – | ✓ | ✓ | ✓ |
| **Products** | | | | | |
| See Products: the catalogue, listings and eBay | – | – | – | ✓ | ✓ |
| Add and edit catalogue products and variants, archive and restore them | – | – | – | ✓ | ✓ |
| Link marketplace listings to products, import listings, connect eBay | – | – | – | ✓ | ✓ |
| Show SKUs on Overview, archive and unarchive SKUs | – | – | – | ✓ | ✓ |
| **Orders** | | | | | |
| See orders, their files and agreements | ✓ | – | ✓ | ✓ | ✓ |
| Create orders | – | – | ✓ | ✓ | ✓ |
| Edit orders, attach files, make agreements, retry Asana | – | – | ✓ | ✓ | ✓ |
| Move to production and submit, mark ready, complete, receive deliveries | – | – | ✓ | ✓ | ✓ |
| After submission: change prices, currency, supplier, incoterm, deposit and payment dates | – | – | – | ✓ | ✓ |
| Complete an order although units are missing, with a reason | – | – | – | ✓ | ✓ |
| Remove files attached to orders | – | – | – | ✓ | ✓ |
| Cancel orders | – | – | – | ✓ | ✓ |
| Change an order's status forwards by hand | – | – | – | ✓ | ✓ |
| Move an order's status backwards, or reopen a cancelled order | – | – | – | – | ✓ |
| Change status with "Override for testing" (makes a TEST order) | – | – | – | – | ✓ |
| Delete an order at any status, with its shipments | – | – | – | – | ✓ |
| **Shipments** | | | | | |
| See shipments, tracking, files and agreements | ✓ | – | ✓ | ✓ | ✓ |
| Create shipments | – | – | ✓ | ✓ | ✓ |
| Edit shipments, tracking and leg status, attach files, make agreements | – | – | ✓ | ✓ | ✓ |
| Receive shipment legs into stock | – | – | ✓ | ✓ | ✓ |
| Remove files attached to shipments | – | – | – | ✓ | ✓ |
| Cancel shipments | – | – | – | ✓ | ✓ |
| Delete shipments | – | – | – | – | ✓ |
| Change a shipment's (or destination's) status in any direction, back from Received too (its storage is reversed) | – | – | – | – | ✓ |
| **Returns** | | | | | |
| See Returns | – | – | – | ✓ | ✓ |
| **Reports** | | | | | |
| See Reports → Amazon reports → Profit & Loss and Product costs, and export them | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Sales & Traffic | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Inventory Health | – | – | ✓ | ✓ | ✓ |
| See Reports → Amazon reports → Lost & Damaged | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Advertising | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Search & Brand | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Ranking (Best Sellers Rank) | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Returns & Quality | – | – | – | ✓ | ✓ |
| See Reports → Amazon reports → Listing Health | – | – | – | ✓ | ✓ |
| Edit, import and bulk-update product costs | – | – | – | ✓ | ✓ |
| Enter the monthly storage costs counted in Profit & Loss | – | – | – | ✓ | ✓ |
| **Suppliers & Tags** | | | | | |
| See the Suppliers list | ✓ | – | ✓ | ✓ | ✓ |
| Add and edit suppliers | – | – | ✓ | ✓ | ✓ |
| Deactivate and reactivate suppliers | – | – | – | ✓ | ✓ |
| Delete a supplier no order or shipment uses | – | – | – | – | ✓ |
| See the Tags page | – | – | ✓ | ✓ | ✓ |
| Create and edit tags, and tag things | – | – | ✓ | ✓ | ✓ |
| Delete tags (taken off everything) | – | – | – | – | ✓ |
| **Templates** | | | | | |
| See and preview the agreement and HR letter templates | – | – | – | ✓ | ✓ |
| Edit the agreement clauses and HR letter templates | – | – | – | – | ✓ |
| **HR** | | | | | |
| See HR Management: employees (sensitive values masked), letters issued, access log | – | ✓ | – | ✓ | ✓ |
| Add, edit, archive and restore employees; upload and delete documents | – | ✓ | – | – | ✓ |
| Open employee documents and issued letters | – | ✓ | – | – | ✓ |
| Reveal masked values (ID numbers, bank details, date of birth); logged | – | ✓ | – | – | ✓ |
| Generate employer letters for an employee | – | ✓ | – | – | ✓ |
| See pay runs and payslips | – | ✓ | – | ✓ | ✓ |
| Create pay runs, edit payslips, adjustments, payslip PDFs and emails, exports | – | ✓ | – | – | ✓ |
| Approve and lock pay runs and adjustments | – | ✓ | – | – | ✓ |
| Permanently delete a leaver after the payroll retention period | – | – | – | – | ✓ |
| **Users & access** | | | | | |
| See Access Management → Roles & permissions | ✓ | ✓ | ✓ | ✓ | ✓ |
| Invite, rename, change the role of, disable and delete users (not super admins) | – | – | – | ✓ | ✓ |
| Make someone a super admin, and change super admins | – | – | – | – | ✓ |
| Act on password reset requests | – | – | – | – | ✓ |
| **Settings & backups** | | | | | |
| Open Settings: logo and Amazon sync status | – | – | – | – | ✓ |
| Edit the Company profile (the buyer on agreements, VAT for reports) | – | – | – | – | ✓ |
| See Connected accounts → Other → Backups | – | – | – | – | ✓ |

Safety rules: nobody can change their own role (so you can't demote yourself), disable or
delete themselves, and there is always at least one active super admin. Super admins can
change anyone else's role, other super admins' included; admins manage everyone except super
admins, and can't make anyone a super admin.

To change what a role may do, a developer edits the letters next to that permission in
`app/services/permissions.py` (one list for the whole app); the table, the menus and the
server checks all follow.

### Inviting someone

1. Click your **initials** (top right) → **Access Management** → **Users** → **+ Invite someone**.
2. Enter their name, email and role, then **Invite**.
3. They get an email with a link to choose a password. The link works **once** and expires
   after **72 hours**.

If email isn't set up (or the email fails), the link appears on your screen with a **Copy**
button. Send it to them yourself, for example by WhatsApp.

### Managing someone

Each user row shows their name and role. Click the small **gear** at the end of the row to
see their email and these options:

- **Rename**: changes their display name.
- **Change role**: shows their current role, then the options. Pick one and press **Save role**.
- **Resend invite** (only for people who haven't set a password yet): sends a new link. The
  old link stops working.
- **Disable**: they're logged out straight away and can't log in. **Enable** undoes this.
- **Delete**: asks "Delete [name]? This can't be undone." It permanently removes the account
  and any open links. If you might want them back, use Disable instead.

On your own row you can only **Rename** yourself.

### Forgotten passwords

1. On the login page, the person clicks **Forgot your password?** and enters their email.
2. They always see the same message, whether or not the email has an account. This stops
   strangers finding out who has accounts.
3. If the account is real, every **super admin** gets a notification (the **bell** shows a
   number) and an email.
4. A super admin opens the bell and presses **Reset**. The person is emailed a link to choose
   a new password. It works once and expires after **24 hours**. Without email set up, the
   link is shown on screen to pass on.
5. After they set the new password, they get a confirmation email, and any other logged-in
   sessions of theirs are logged out.

Too many failed logins (5 per email or 10 per connection in 15 minutes) or too many
forgot-password requests block further tries for a while.

If **you** (the only super admin) are locked out, use the command line instead (see
"Create or fix a user" in the runbook).

---

## 5. Where things live

### In the code (the GitHub repository `homiely-insights`)

```
homiely-insights/
  app/                 the website
    main.py              starts the website and lists all the pages
    config.py            reads the settings from .env
    models.py            the database tables
    auth.py              login, logout, forgot / set password, role checks
    routes/              one file per area: stock, products, skus, overview, orders,
                         shipments, suppliers, coming_soon (old /production link), settings, users,
                         notifications, logo
    services/            the "thinking" parts:
      amazon.py            talking to Amazon
      stock.py             stock figures and the shared-barcode rule
      sales.py             sales totals read from the database
      forecast.py          forecast, seasonality, confidence and stock status maths
      orders.py            PO numbers, order checks, production units, attachments
      shipments.py         shipment numbers, what's left to ship, receiving, Transit and Storage
      asana.py             the Asana task for each order: comments at every stage, sections
      ddp.py               DDP delivery destinations: checks, saving, receiving
      agreement.py         the Supplier Agreement (checklist, PDF and Word)
      ddp_agreement.py     the Supplier Agreement for DDP orders (its clauses: ddp_terms.py)
      trends.py            top movers and best sellers (Overview)
      accounts.py          roles, invites, password links, reset requests
      email.py             sending email
      ratelimit.py         login / reset limits
      logo.py              the uploaded logo
      skus.py              which SKUs are shown
    templates/           the page designs (HTML); templates/email/ = the emails;
                         _icons.html = the icons (Lucide); agreement_document.html = both agreements (PDF)
    static/picker.js     the SKU picker with pictures and search
  worker/
    main.py              the timetable (which job runs when)
    jobs.py              the jobs: sync_listings, sync_inventory, sync_sales, backfill_sales
  migrations/          step-by-step database changes (Alembic), numbered 0001, 0002, …
  scripts/
    create_user.py       create a login or reset a password from the command line
    set_role.py          change someone's role from the command line
    backup.sh            back up an environment (database + files), copy it off-site
    restore.sh           restore a backup into an environment
    refresh_from_prod.sh copy production's data into dev
    deploy.sh            deploy a version to an environment (with backup and rollback)
    sanitize_copy.py     makes a copy of production safe (no email to real people)
    backup_alert.py      emails the super admins when a backup fails
  tests/               automatic checks (run with pytest)
  docs/GUIDE.md        this guide
  docker-compose.yml   defines the three services (the same file for every environment)
  docker-compose.dev.yml  dev only: memory limits and a small database
  Dockerfile           how the web and worker programs are built
  deploy/edge/         the edge proxy (HTTPS for every environment), copied to /opt/homiely-edge
  .github/             the automatic checks on GitHub (CI) and Dependabot
  .env.example         list of every production setting, with no real values
  .env.dev.example     the same for dev
  PLAN.md              the full technical plan
  CHANGELOG.md         what changed in each version
  README.md            quick start and everyday commands
```

### On the server

| What | Production | Dev |
|---|---|---|
| The app (a copy of the repository) | `/opt/homiely-insights` | `/opt/homiely-dev` |
| Secret settings | `/opt/homiely-insights/.env` | `/opt/homiely-dev/.env` |
| Database files | Docker volume `homiely-insights_pgdata` | `homiely-dev_pgdata` |
| Uploaded logo and attachments | Docker volume `homiely-insights_uploads` | `homiely-dev_uploads` |
| Backups | `/opt/backups/prod/` (and Google Drive) | `/opt/backups/dev/` (only if you make one) |
| Logs of backups, restores, deploys | `/var/log/homiely-backup-prod.log`, `homiely-restore.log`, `homiely-deploy-prod.log` | `…-dev.log` |

| Shared | Where |
|---|---|
| The edge proxy (HTTPS for both) | `/opt/homiely-edge` (its `.env` has the domains; `auth/dev.caddy` dev's password) |
| HTTPS certificates | Docker volume `homiely-edge_caddy_data` |
| Old backups (before v0.4.0, database only) | `/opt/backups/insights_*.sql.gz` |

The data volumes are **external**: Docker Compose never creates or deletes them, so even
`docker compose down -v` can't wipe a database (it only removes the containers). Volumes
survive restarts, rebuilds and updates; only `docker volume rm` deletes one (**never do that**
to `homiely-insights_pgdata` or `homiely-insights_uploads`).

---

## 6. Runbook: how to do common jobs

**Before any of these**, connect to the server and go to the app folder:

```
ssh root@insights.homiely.com
cd /opt/homiely-insights
```

(Use your usual login if it isn't `root`. The exact SSH command is also shown in Hostinger
hPanel → VPS → your server → Overview.)

Commands starting `docker compose` work on the copy whose folder you're in: production in
`/opt/homiely-insights`, dev in `/opt/homiely-dev`.

### Deploy an update

Production runs a **release** (a version tag such as `v0.4.0`, made from `main`); dev runs the
`dev` branch. Always deploy with `scripts/deploy.sh`:

```
/opt/homiely-insights/scripts/deploy.sh prod v0.4.0     # production: a release tag
/opt/homiely-dev/scripts/deploy.sh dev                  # dev: the latest dev branch
```

For production it:

1. checks the folder's `.env` really is production's (`APP_ENV=prod`), that `v0.4.0` is a
   release on `main`, and **asks GitHub whether exactly that commit passed all three checks**
   (tests, migrations, security). If it hasn't, or they're still running, it refuses and
   changes nothing. (It uses the read-only token in `/etc/homiely/github-token`: section 11.)
2. **backs production up** (database and files, also to Google Drive); if that fails it stops
   and changes nothing;
3. switches to that version, builds it, and upgrades the database (`alembic upgrade head`)
   **before** the new version starts;
4. starts it and checks it answers (`/health`);
5. if any step fails, **puts the previous version back** and starts it, and prints the exact
   restore command for the backup from step 2, in case the database change needs undoing too.

Before a production deploy, **rehearse it on dev** (section 8): that runs the same database
upgrade on a fresh copy of production's data.

### Run database migrations on their own

```
docker compose exec web alembic upgrade head
```

To see which version the database is at: `docker compose exec web alembic current`.

### Run the tests

One command, for any environment (usually dev):

```
/opt/homiely-dev/scripts/test.sh dev
```

It rebuilds that environment's app from its current code (so the latest code is what's
tested), then runs every test with a live progress bar that moves as each test finishes:

```
██████████████████░░░░░░░░░░░░  57%  228/400  tests/test_orders.py   (0 failed)
```

The bar shows how far it's got, how many tests of how many, and the file being tested now.
A failing test is named straight away above the bar. At the end comes the usual summary;
the last line should say `N passed`. If anything says `failed`, don't release: send the
output to your developer. A whole run takes about 4 minutes.

You can pipe the output on, e.g. `/opt/homiely-dev/scripts/test.sh dev | tail -30` to keep just
the end: the bar still moves on your screen while the tests run. The build step at the start
shows Docker's own progress.

To run just some tests, add them after the environment, e.g.
`/opt/homiely-dev/scripts/test.sh dev tests/test_orders.py`. The tests use a throwaway
database and never send email or contact Amazon or Asana, so they're always safe, and the
running app isn't touched. GitHub also runs them on every push (section 8).

### Run a sync now (instead of waiting)

| What | Command |
|---|---|
| Listings (incl. FBA / FBM tags), parents and images (a few minutes) | `docker compose exec worker python -m worker.jobs sync_listings` |
| Stock (then checks FBA shipments with Amazon) | `docker compose exec worker python -m worker.jobs sync_inventory` |
| Just the FBA shipment check | `docker compose exec worker python -m worker.jobs sync_inbound` |
| Just the Amazon shipments panel (Overview) | `docker compose exec worker python -m worker.jobs sync_fba_shipments` |
| Recent sales (29 days on the first run of the day, else 3) | `docker compose exec worker python -m worker.jobs sync_sales` |
| Returns (UK and FR, last 45 days) | `docker compose exec worker python -m worker.jobs sync_returns` |
| Inventory health (Amazon's report, today) | `docker compose exec worker python -m worker.jobs sync_inventory_health` |
| Lost & damaged (ledger adjustments and reimbursements) | `docker compose exec worker python -m worker.jobs sync_lost_damaged` |
| Search (Brand Analytics, up to 4 missing weeks) | `docker compose exec worker python -m worker.jobs sync_search_brand` |
| Rankings (Best Sellers Rank, today's) | `docker compose exec worker python -m worker.jobs sync_rankings` |
| Sales & traffic (day totals and some days by product) | `docker compose exec worker python -m worker.jobs sync_sales_traffic` |
| Listing health (every listing, today's) | `docker compose exec worker python -m worker.jobs sync_listing_health` |
| **Once:** the last 12 months of returns (about an hour) | `docker compose exec worker python -m worker.jobs backfill_returns` |

Each one prints what it did, and the result also shows in Connected accounts → Amazon.

**In dev** the timetable is off (dev has the same Amazon keys, but only syncs when asked).
For one sync of everything (listings, stock, sales, returns), in `/opt/homiely-dev`:

```
docker compose run --rm worker python -m worker.main --once
```

### Load sales history (backfill)

Loads past sales, going back **up to 5 years** (more history = better seasonal forecasts).
Normally done once, after first setup, or if sales history ever needs rebuilding. It works
backwards a month at a time, newest first, and stops by itself when Amazon won't give older
data or after 6 months in a row with no orders. Amazon only allows about one report a minute,
so 5 years takes **1–2 hours** (less if your history is shorter). Don't start it just before a sales sync (on the hour every 3 hours) or around 06:00,
when the daily sales sync runs.

```
nohup docker compose exec -T worker python -m worker.jobs backfill_sales 5 > ~/backfill.log 2>&1 &
tail -f ~/backfill.log
```

The first line starts it in the background, so it keeps going even if you close the window
(the `5` is the number of years; `1` loads just a year). The second shows its progress; press
**Ctrl+C** to stop watching (the backfill carries on). Near the end it prints **"Sales history
now starts on <date>"**: that's how far back Amazon's data actually reached. The same date is
shown in Connected accounts → Amazon. It's safe to run again: it replaces the days it covers.

### Load Amazon money history (Profit & Loss backfill)

Loads up to 2 years of Amazon financial events for the Profit & Loss, once, after the first
deploy of Reports. It reads one day at a time (Amazon allows about one request every two
seconds), so 2 years takes **about 1–2 hours**. Safe to run again: each day replaces itself.

```
nohup docker compose exec -T worker python -m worker.jobs backfill_finances 24 > ~/finances.log 2>&1 &
tail -f ~/finances.log
docker compose exec worker python -m worker.jobs sync_settlements
docker compose exec worker python -m worker.jobs sync_fee_estimates
```

Then open Reports → Amazon reports → Profit & Loss, choose **Last 3 months**, and check the
**Amazon payouts reconciliation** section at the bottom: each settlement should say **✓ Matched**. A
difference usually means an event type we don't map yet (the worker log names it: "Financial
events of an unmapped kind skipped") or money posted right on a settlement's boundary.

### Sync Amazon France now (dev, or to load its history)

Production syncs Amazon France with the UK on the usual schedule. On dev (no schedule), or to load
France's sales history for return rates, run the listings (UK and France) and France's sales for
the last N days (default 90; a year: `--days 365`, about 12 minutes):

```
cd /opt/homiely-dev && docker compose run --rm -T --no-deps web python -m scripts.amazon_fr_sync --days 365
```

Then check which existing Amazon links belong to France (a report; add `--apply` to move the clear
ones; uncertain ones are only listed):

```
cd /opt/homiely-dev && docker compose run --rm -T --no-deps web python -m scripts.amazon_fr_links
```

### Check the logs

```
docker compose ps
docker compose logs --tail=100 worker
docker compose logs --tail=100 web
docker compose logs --tail=100 db
cd /opt/homiely-edge && docker compose logs --tail=100 caddy
```

`docker compose ps` lists the four services; each should say `running` or `Up`. Then pick the
log of the service you're interested in:
- **worker**: Amazon syncs;
- **web**: website errors, email problems;
- **caddy** (the edge proxy, in `/opt/homiely-edge`): HTTPS or certificate problems;
- **db**: the database.

Add `-f` (for example `docker compose logs -f worker`) to watch live; press Ctrl+C to stop
watching.

### Restart services

| What | Command |
|---|---|
| Restart the website | `docker compose restart web` |
| Restart the worker (it runs listings and stock syncs straight after starting) | `docker compose restart worker` |
| Restart everything | `docker compose restart` |
| After changing `.env` | `docker compose up -d` |

`restart` doesn't re-read `.env`; `up -d` does.

### Create or fix a user from the command line

Use these if nobody can log in, or for the very first account.

**Create a login, or reset a password:** it asks for the new password twice. A new account
is a super admin unless you add `--role admin` or `--role inventory_manager`.

```
docker compose exec web python -m scripts.create_user someone@example.com --name "Their Name"
```

**Change someone's role:** the roles are `super_admin`, `admin` and `inventory_manager`.

```
docker compose exec web python -m scripts.set_role someone@example.com admin
```

### Find duplicate orders

Lists orders that look like the same order made twice (same person, same lines, created within
10 minutes of each other), e.g. from a double click before forms were protected against it.
It only reports; review them in the app and cancel or delete any real duplicate yourself.
```
docker compose run --rm web python -m scripts.find_duplicate_orders
```
Add `--minutes 60` to look further apart.

### Take a backup now

```
/opt/homiely-insights/scripts/backup.sh prod
```

It prints where the backup went and whether the Google Drive copy worked. Section 10 has
everything about backups, including how to **restore** one.

### Refresh dev with production's data

Replaces everything in dev with the newest production backup (add `--fresh` to back
production up first). It asks you to type `YES`. Afterwards every account in dev is
**mail-blocked**, so dev can never email a real person, and orders forget their Asana tasks.

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --fresh
```

Log in to dev with your production email and password (as they were when the backup was taken).

**Connections stay live.** Amazon: dev's own keys are in its `.env`, untouched by the refresh.
eBay: production's eBay sign-ins in the copy are cleared (dev must never use production's), and
dev's **own** eBay connection is saved just before the copy and put back afterwards, on the same
seller ("Kept dev's eBay connection for …"), so dev stays connected. Only if dev had no eBay
connection before does it need connecting once (Products → eBay products). Dev's catalogue is
replaced too: save it first if it has changes of its own (or add `--discard-dev-catalogue`).

### When the Amazon sync fails

1. Look at **Connected accounts → Amazon**. The error message is shown under the failed run.
2. For more detail: `docker compose logs --tail=200 worker`
3. Common causes:

| What you see | What it means | What to do |
|---|---|---|
| A one-off failure, then the next run succeeds | Amazon was briefly unavailable or busy | Nothing. The app retries automatically when Amazon says "slow down". |
| `SP-API credentials missing` | `SP_CLIENT_ID`, `SP_CLIENT_SECRET` or `SP_REFRESH_TOKEN` is blank in `.env` | Fill them in, then `docker compose up -d`. |
| `invalid_client` or "client secret" in the error | The app's client secret has expired. Amazon makes you rotate it regularly. | See "Renew the Amazon keys" below, and update `SP_CLIENT_SECRET`. |
| `invalid_grant`, `Unauthorized` or `Access to requested resource is denied` | The refresh token is no longer valid (the app was re-authorised or revoked), or the app lacks a permission | See "Renew the Amazon keys" below, and update `SP_REFRESH_TOKEN`. |
| `Access ... denied` only for sales or listings | The app is missing a role in Amazon (for example "Inventory and Order Tracking" for sales, "Product Listing" for listings) | In the Amazon Developer Console, add the role to your app, then re-authorise it and update `SP_REFRESH_TOKEN`. |
| Report `ended with status FATAL` | Amazon couldn't build the report | Run the sync again later. |
| In the worker log: `Could not check FBA inbound shipments` (the stock sync itself still succeeds) | The app lacks the **Amazon Fulfillment** role, needed to read FBA shipment statuses | Add the role to your app in the Developer Console, re-authorise and update `SP_REFRESH_TOKEN`. Until then, Amazon-bound shipments stay in Transit until you mark them received. |

**Renew the Amazon keys:**

1. Log in to **Seller Central** → **Apps and Services** → **Develop Apps**.
2. Find your app:
   - **View** (or **LWA credentials**) shows the **Client identifier** (`SP_CLIENT_ID`) and
     **Client secret** (`SP_CLIENT_SECRET`). If the secret has expired, use **Rotate** /
     generate a new one.
   - **Authorize** (the arrow next to the app) gives a new **Refresh token**
     (`SP_REFRESH_TOKEN`).
3. On the server, put the new values in `.env`, then save with Ctrl+O, Enter, and exit
   with Ctrl+X:
   ```
   nano .env
   ```
4. Apply them and test:
   ```
   docker compose up -d
   docker compose exec worker python -m worker.jobs sync_inventory
   ```
5. Check Connected accounts → Amazon shows **Done**.

### eBay reports (Reports → eBay reports)

Three tabs: **Overview** (coming soon), **Monthly report** and **Settings**. Super admins and
admins see them (as the Amazon reports); only super admins change Settings; super admins and
admins type product costs, choose postage and save the report.

**Settings**
- **Postage rates**: carrier, service, parcel size (e.g. Large letter, Small parcel), a weight
  band (minimum kg, included, to maximum kg, excluded: e.g. Evri 0–1 kg, Royal Mail Tracked 48
  1–2 kg), maximum size L×W×H (cm), price (£) and whether the price includes VAT (it does by
  default). Add, Change and Deactivate. Settings lists any **overlapping** bands (two rates both
  covering e.g. 1.5 kg) or **gaps** (no rate for a weight), so they can be fixed.
- **eBay fee %**: 13% unless set; used only when eBay's actual fee for a sale isn't available.
- **Versions, not edits**: every change adds a new version from its **effective-from** date and
  keeps the old one (who and when: "Every version", "Fee % history"). Each sale uses the versions
  valid on its own date, so **past months never change** when a price changes (date the change
  from today, as the form suggests).

**Monthly report**
- **Month**: this month, last month (the default) and the 12 before. **VAT**: including
  (default) or excluding UK VAT (the Company profile's rate), the same for selling prices, eBay
  fees, ads and postage; a product cost is a cost and isn't changed.
- **Master products only**: eBay sales (UK site) linked to a master product, each order line
  once, net of cancellations and refunds. A note says how many unlinked sales (and units) are
  left out; link them on Products → eBay products.
- **The price the buyer paid**: after a multi-buy or promotion discount (e.g. 2 paint rollers
  listed at £13.49 sold at £13.22 each, a row of its own "£13.22 × 2 units"). The fee % is
  worked out on that price too.
- **One row per master SKU**, which opens (the arrow) into sub-rows: orders sharing the selling
  price, the units per order (parcel size) and the postage rate share one, e.g. "£13.57 × 4 units"
  with "4 orders · 1 per order" underneath (Evri £2.94), and "£13.57 × 6 units", "2 orders · 3 per
  order" (Tracked 48 £3.50). The SKU's row has the totals and the weighted average price. Each sub-row's
  **Breakdown** lists its orders (date, units, parcel weight, band, carrier, rate, per-unit share)
  and how its cost per item and profit are worked out.
- **Columns**: picture and SKU, product cost, eBay fee, ad cost per unit, postage, total cost per
  item, selling price, profit per item, profit %, units, revenue, total cost, net profit/loss,
  net %. Profit and net are green or red. A totals row at the bottom.
- **Product cost** (£ per item): a box to type it in. It's filled in from the costs already kept
  (the month's average), for each sale: the **Private UK landed cost** valid on its date
  (Products → Product cost, at the ECB rate on its shipment's date), else the cost in **Reports →
  Product costs** valid on its date, else the product's first known cost (when every cost is
  dated after the sale). Change it if you like.
  What you type is for this report only: it isn't saved as the product's cost.
- **Postage, worked out per order**: each eBay order is one parcel (its weight to 2 decimals; a
  rate's weight band and maximum size are always its latest, so bands set up today also sort
  earlier sales, while the price is the one valid on the sale's date). Its weight = units × each
  master product's **package weight** (Edit product → Package; the product's own weight when it
  has no package weight), for every item in the order (several SKUs: one parcel). An item
  without any weight (e.g. an unlinked eBay listing) counts as 0 kg, so a parcel with no known
  weight goes by the 0–1 kg band. The rate is
  the one whose band fits (min ≤ weight < max) and whose maximum size fits the products (when
  their sizes are known), with its price on the sale date (a rate set up after the sale: its
  first price). E.g. rugs of 0.50 kg: 1 rug → Evri (0–1 kg); 2 rugs (1.00 kg) or 3 (1.50 kg) →
  Royal Mail Tracked 48 (1–2 kg); 4 rugs (2.00 kg) → Evri medium parcel (2–5 kg). The parcel's
  postage is shared by the items' weight; a SKU's postage per unit is its share over the month ÷
  its units, and each price row uses its own orders' postage (the same for every order in it).
- **The Postage column** shows just the parcel's price as set in Settings (e.g. £3.50; point at it
  for the carrier and service, the Breakdown has the details). The figures divide it
  by the units in the order (cost / item, profit, total cost, net). An order holding other SKUs
  shows the full rate tagged "shared"; the SKU's share of it, by weight, is used. A SKU's own row
  shows only its total postage (e.g. £89.01), with no Change; the totals row shows the total
  postage. **Change** (super admins and admins) is on the sub-rows: it sets the rate for every
  order of that product at that price, this month (all its rows at that price), marked "manual",
  with **Back to automatic**. A rate set earlier for the whole product from a date also shows
  "manual" on the sub-rows it applies to; their Change window names it and has **Back to
  automatic for the whole product**. A change reloads the report at that product, keeping the
  product costs typed so far (they're kept for good only with **Save this report**). When no rate's band covers a parcel's weight
  the postage shows "—" (out of the totals) and the Breakdown says which weight isn't covered.
- **Reading the table**: numbers are right-aligned on one line per row; Cost / item and Price on
  a SKU's row are averages ("average" underneath). Profit / item, Profit %, Net and Net % are green
  above zero, red below and grey at zero.
- **Ad spend with no sales**: a grid at the bottom of the page, closed until opened: each
  promoted listing with no sales that month, its campaign, clicks, impressions and spend.
- **Breakdown → Postage**: each order's parcel weight and items, the rate and band chosen, its
  postage and this SKU's share (by weight; by units when an item's weight isn't known).
- **Live**: as you type a cost or choose postage, cost per item, profit, profit %, total cost,
  net, net % and the totals work themselves out at once. A SKU still missing a product cost or
  postage shows "–" and is **left out of the totals** (the note says how many).
- **Save this report** (under the table): keeps the month's product costs and postage, with who
  saved it and when. The report opens with them next time ("Saved by … on …"), and Export CSV /
  Excel use them. Save again after changing anything; the latest save is used.
- **Fits the screen**: the table scrolls inside a box as tall as the screen, so its sideways
  scrollbar is always at the bottom of the screen; the header row, the product column and the
  totals row stay in view.
- **eBay fee**: eBay's actual fee for the sale when it's known (the Finances API, below),
  otherwise the fee % × the price paid (the Breakdown says which).
- **Ad / unit** and **Ad spend**: the month's real advertising cost per SKU from eBay's
  Promoted Listings reports (below), in cost per item, profit, total cost and net. Until a month's
  reports have been read: the Promoted Listings fees on the sales from the Finances API, plus
  charges eBay doesn't tie to a sale, to the listing's product or shared by revenue.
- **Breakdown** (per SKU): exactly how each cost was worked out: the product cost's source
  (typed for this report, or the Product cost tab's shipments, $ amounts, ECB rates and dates),
  how many units had a discount, the fee source
  (actual vs %, with the % version), the postage rate and its version date, and the ad method
  and figures.
- **Export CSV** and **Export Excel**: the rows, the selling-price rows and the totals.

**Promoted Listings: real ad cost per product (Marketing API)**. eBay's Promoted Listings
reports are read per month (permission **sell.marketing**: eBay won't prepare a report with the
read-only one; the app only reads campaigns and asks for reports, and refuses any other change):
- **Campaigns**: name, General (cost per sale, with its ad rate) or Priority (cost per click,
  with its daily budget), status and dates.
- **Cost per sale**: eBay's per-sale report. Each fee goes to the exact item sold (eBay's
  transaction ID is the sale's order line), including a **halo** sale where the buyer clicked one
  listing and bought another item. If eBay can't give that report, the fees on the order lines
  from the Finances API are used instead (the report says so).
- **Cost per click**: per campaign and listing: fees, clicks, impressions, attributed sales.
  A listing's fee is split across its variations by their eBay units sold that month (else by
  revenue); with no sales at all it's kept as **ad spend with no sales** for that listing (in the
  totals, never lost). A listing in several campaigns: its fees from all of them add up.
- **Ad cost per unit** = the SKU's ad spend ÷ all its eBay units sold that month. The
  **Breakdown** lists each campaign that promoted it (name, type, ad rate or daily budget,
  listing and variation, clicks, impressions, attributed units and sales, the fee, the method:
  exact per sale / split by units across N variations / split by revenue, and the share), the
  total, the per-unit cost and **ROAS** (attributed sales ÷ ad fees).
- **At the top of the report**: eBay's total ad fees for the month (cost per sale and cost per
  click), how much went to master products, to unlinked listings and spend with no sales, and
  whether it **reconciles** (those add up to eBay's total), with when it was read.
- **VAT**: eBay's ad fees exclude VAT; "Including VAT" adds it (20%).
- **eBay's report days** run on Mountain Standard Time (UTC-7): a month is 1st 00:00 MST to the
  next 1st, e.g. 1 a.m. UK time on 1 October is still September.
- **When**: production reads with the scheduled eBay syncs; on dev, **Sync Ads** (Products → eBay
  products) or **Read ad data from eBay** on the report (super admins). A month read 72 hours or
  more after it ended is final and kept for good; until then it's **Provisional: eBay finalises
  ad data within 72 hours**, read again at most once a day. eBay allows 200 report calls an hour:
  a read stops before that and carries on next time; a report eBay is still preparing is
  collected on the next read.
- Only campaign settings, eBay's IDs and amounts are kept (no buyer details).

**eBay's actual fees (Finances API)**. A new eBay sync, **fees**, reads eBay's transactions: for
each sale, the final value fee and the Promoted Listings fee; and the advertising charges not tied
to a sale. It runs with the eBay sales sync (production; on dev with the **Sync Fees** button).
Only amounts, fee types and eBay's own order / line / transaction references are kept: never
anything about the buyer (the eBay privacy checks cover these tables too). It needs eBay's
**sell.finances** permission (eBay has no read-only version of it; the app only reads). Without
it Products → eBay products says "Missing permission: sell.finances", only fees (and, without
sell.marketing, ads) stop, sales and listings carry on, and the report uses the fee % until then.
The connection lists the **permissions granted** (asked of eBay one by one, since eBay's token
doesn't list them). To reconnect: Connected accounts → eBay → **Reconnect** (the same seller), sign
in to eBay again and accept the permissions on eBay's consent page. Only a refresh token eBay
refuses (expired or revoked) shows "Reconnect Required".

**eBay's call limits.** Listings (Trading API GetMyeBaySelling, which has a small daily allowance)
are read once per eBay day, which starts at midnight Pacific time (08:00 UK most of the year); a
reconnect doesn't read them again the same day. If eBay refuses the call for its limit (error 518),
no listings call is made until eBay's daily reset: Sync Listings is disabled and says when it
resumes, and the schedule picks it up after the reset. **Check API limits** asks eBay (Developer
Analytics API getRateLimits, read-only) for each call's limit, use, calls left and reset time. Dev
uses the same keyset, so dev's calls count against the same limits.

**eBay's digital signatures.** eBay requires UK and EU sellers' Finances API calls (fees) to be
signed. The first fees sync makes a signing key with eBay's Key Management API; it's kept encrypted
with the connection's tokens (a reconnect keeps it) and every fees request is signed with it. If
eBay refuses a signature, the fees run says "eBay refused the digital signature…" with eBay's error
number; sales, listings and ads carry on.

### When a product shows the wrong picture

Each SKU shows the main UK picture of its **own** ASIN, from Amazon's catalog, refreshed every
morning. To see where a SKU's picture comes from:

```
docker compose exec worker python -m scripts.check_sku_image BPB-4P-OO
```

It changes nothing. It shows:
- the SKU's ASIN, barcode (FNSKU) and parent;
- any other SKUs sharing them;
- the picture the app has stored;
- Amazon's live UK pictures for that ASIN, with the one the app uses marked.

It ends with a verdict:

- **"The stored picture isn't this ASIN's current MAIN image"** or **"…is the PARENT's"**:
  the next listings sync fixes it. To fix it now, run
  `docker compose exec worker python -m worker.jobs sync_listings`.
- **"The app shows this ASIN's own UK MAIN image, exactly as Amazon's catalog holds it"**,
  but the picture is of the wrong product: Amazon's catalog itself is wrong. Fix the main
  image in **Seller Central → Catalogue → Manage All Inventory → Edit → Images**. The app picks
  up the new picture the next morning.
- **A note that the titles differ**: check in Seller Central that the SKU is really listed on
  that ASIN. If it was listed on the wrong ASIN, fix the listing there.

### When email doesn't send

The invite or reset link appears on screen instead, so nothing is stuck.

1. Check the `SMTP_` settings in `.env` (see [section 7](#7-configuration-env)).
2. Look for the reason with `docker compose logs --tail=100 web`.
3. Common causes:
   - a wrong mailbox password;
   - `SMTP_FROM` not matching `SMTP_USER`;
   - the wrong port: use 465 for Hostinger.

After fixing `.env`, run `docker compose up -d`.

---

## 7. Configuration (`.env`)

Each environment has its own settings file: production's is `/opt/homiely-insights/.env`, dev's
`/opt/homiely-dev/.env`. **They hold secrets: never put them in git, email them, or paste them
into chats.** `.env.example` (production) and `.env.dev.example` (dev) in the repository list
every setting with no real values. After changing a `.env`, run `docker compose up -d` in its
folder.

| Setting | What it is |
|---|---|
| `COMPOSE_PROJECT_NAME` | Which copy this is, for Docker: `homiely-insights` in production (**keep it**: the data volumes are named after it), `homiely-dev` in dev. |
| `APP_ENV` | Required: `prod` in production, `dev` in dev (`staging` later). Only `prod` emails real people, runs the Amazon timetable and uses Asana by default; anything else shows an orange banner on every page. `scripts/deploy.sh` refuses a folder whose `APP_ENV` doesn't match. |
| `COMPOSE_FILE` | Dev only: `docker-compose.yml:docker-compose.dev.yml` (adds dev's memory limits). |
| `WEB_PORT`, `DB_PORT` | Optional, default `8000` and `5432` (production). Dev uses `8001` and `5433`. Only reachable on the server itself. |
| `MAIL_REDIRECT_TO` | Outside production: every email goes to this one address instead, with "(for someone@…)" in the subject. Blank: nothing is emailed and links are shown on screen. |
| `SYNC_ENABLED` | Optional. The Amazon timetable: on in production, off elsewhere unless set to `true`. |
| `ASANA_ENABLED` | Optional. Asana: on in production, off elsewhere unless set to `true` (and then only with a sandbox project's `ASANA_PROJECT_GID`, never production's). |
| `BACKUP_REMOTE` | Production: where backups are copied off-site, `gdrive:Homiely Insights Backups` (an rclone remote and folder, section 11). Blank: no off-site copy. |
| `ALERT_EMAILS` | Optional, comma-separated: who to email about a failed backup if the database can't be asked for the super admins. |
| `POSTGRES_PASSWORD` | Password for the database. Set once; **don't change it** on the live server (the existing database uses it). |
| `DATABASE_URL` | How the app finds the database. Leave as `postgresql+psycopg://homiely:${POSTGRES_PASSWORD}@db:5432/insights`. |
| `SP_CLIENT_ID` | Amazon SP-API app "Client identifier" (from Seller Central → Develop Apps). |
| `SP_CLIENT_SECRET` | Amazon SP-API app "Client secret". Expires periodically and must be rotated. |
| `SP_REFRESH_TOKEN` | Amazon refresh token from authorising your app on your seller account. Covers UK and FR. |
| `SESSION_SECRET` | Long random text that protects login cookies. Make one with `openssl rand -hex 32`. Changing it logs everyone out. Dev has its own (never production's). |
| `APP_DOMAIN` | The website's address without `https://`: `insights.homiely.com` (dev: `dev.insights.homiely.com`). The edge proxy's own `.env` (`/opt/homiely-edge/.env`) decides which addresses get certificates. |
| `TIMEZONE` | `Europe/London`. Decides what counts as "a day" for sales and when the timetable runs. |
| `ENABLED_MARKETPLACES` | The Amazon marketplace for forecasts, reorder suggestions and the Overview: `UK`. |
| `SALES_MARKETPLACES` | The Amazon marketplaces whose listings, sales and stock (FBA inventory) are synced, each kept apart: `UK,FR` (the default). France's stock shows in its own block on the Stock tab. |
| `SMTP_HOST` | Your mail server, e.g. `smtp.hostinger.com`. Leave blank to switch email off (links are then shown on screen). |
| `SMTP_PORT` | `465` for Hostinger (secure connection); `587` for most others. |
| `SMTP_USER` | The full mailbox address the app logs in as, e.g. `contact@homiely.com`. |
| `SMTP_PASSWORD` | That mailbox's password (not your Hostinger account password). |
| `SMTP_FROM` | What people see in "From", e.g. `Homiely <contact@homiely.com>`. The address must match `SMTP_USER`. |
| `EXPENSES_SMTP_HOST`, `EXPENSES_SMTP_PORT`, `EXPENSES_SMTP_USER`, `EXPENSES_SMTP_PASSWORD`, `EXPENSES_SMTP_FROM` | Optional: a second mailbox for Expenses → Export emails to accountants only, e.g. the company's Gmail: `smtp.gmail.com`, `465`, the Gmail address, a Google **app password** (Google account → Security → 2-Step Verification → App passwords; not the Gmail password), and `Shopping Centre Limited <that address>`. Set: it's the default under **Send from**. Blank: accountants' emails go from `SMTP_FROM`. |
| `APP_BASE_URL` | The full address used in email links: `https://insights.homiely.com`. |
| `ORDER_NOW_DAYS` | Optional, default `10`. Products with this many days of stock left or fewer are **Order now** (red). |
| `ORDER_SOON_DAYS` | Optional, default `60`. Products with more than `ORDER_NOW_DAYS` and up to this many days left are **Order soon** (orange); over it, **Healthy** (green). |
| `LEAD_TIME_DAYS` | Optional, default `60`. Days from ordering to stock arriving at Amazon: "order by" is this many days before the run-out date. |
| `TARGET_COVER_DAYS` | Optional, default `90`. A suggested order covers this many days after it arrives. |
| `STORAGE_AUTOMATION` | Optional, default `false`. Storage is disconnected until it's redesigned: receiving a shipment leg or DDP delivery (Private UK included), completing an order and reversing a receipt don't change Storage, which shows only what was entered by hand. `true` brings back the automatic entries. |
| `UPLOAD_DIR` | Optional; where the logo and order attachments are stored. Leave it out: the default (`/data/uploads`, the uploads volume) is right. |
| `ASANA_PAT` | Optional. An Asana **personal access token**, used to make the "Source: …" task for each new order. Leave the three Asana settings blank to switch Asana off. |
| `ASANA_WORKSPACE_GID` | The number of your Asana workspace (see "Set up Asana" below). |
| `ASANA_PROJECT_GID` | The number of the Asana project the tasks go into. |

Amazon settings that aren't in `.env` (they're fixed in the code): region Europe;
marketplace IDs UK `A1F83G8C2ARO7P` and FR `A13V1IB3VIYZZH`.

### Set up Asana

1. **Token**: in Asana, click your photo → **Settings** → **Apps** → **Developer apps** (or
   go to https://app.asana.com/0/my-apps) → **Create new token**. Name it "Homiely Insights"
   and copy it. Treat it like a password: anyone with it can act as you in Asana.
2. **Workspace number**: while logged in to Asana, open https://app.asana.com/api/1.0/workspaces
   in the browser. Copy the `gid` of your workspace.
3. **Project number**: open the project in Asana. Its address looks like
   `https://app.asana.com/0/1209876543210123/list`; the long number is the project number.
4. On the server, add the three lines to `.env` (`nano .env`, save with Ctrl+O, Enter, exit
   with Ctrl+X):
   ```
   ASANA_PAT=paste-the-token-here
   ASANA_WORKSPACE_GID=paste-the-workspace-number
   ASANA_PROJECT_GID=paste-the-project-number
   ```
5. Apply it: `docker compose up -d`.
6. Test it: create a new order. Its page should show **Open in Asana**. If it shows a warning
   instead, the message says what Asana didn't like; fix it and press **Retry Asana**.

Tasks are assigned to the Asana user with the same email as the person in the app. If there's
no such user, the task is made without an assignee and the order page says so.

Optional: **sections for the stages**. In the Asana project, add sections named exactly like the
order statuses: **Finding supplier**, **In production**, **Ready for shipment**, **Completed**
and **Cancelled** (capitals and spaces don't matter). Each task then moves to the matching
section whenever its order's status changes. Leave them out and tasks just stay put.

**Re-open old tasks** (once, after the 0014 update): orders submitted before this version had
their task ticked off on Submit. The database update re-opens the tasks of orders in
production or ready for shipment. If Asana wasn't reachable then, run:
```
docker compose run --rm web python -m scripts.reopen_asana_tasks
```

---

## 8. Development workflow and releases

### Who works where

Each person and each tool (Claude Code, Codex…) uses **its own GitHub account and its own
branch** (e.g. `feature/ebay-deletion`). Changes reach `dev` **one at a time through a pull
request** into `dev`, after its checks are green; nobody edits `dev` directly while someone
else is working on it. After a merge, everyone brings their branch up to date from `dev`
before carrying on.

### Branches and environments

- **`main`**: the released, stable versions. **Production** runs a release tag made from it.
- **`dev`**: work in progress. New changes go here first; the **dev environment** runs it.

A change goes: `dev` branch → automatic checks on GitHub → dev environment → **rehearsal** on
dev with a copy of production's data → **pull request** into `main` → release tag →
production.

### Automatic checks (GitHub Actions)

On every push to `dev` or `main` and every pull request into `main`, GitHub runs three checks (the
**Actions** tab on GitHub shows them; a pull request shows them at the bottom):

- **tests**: the whole test suite.
- **migrations**: every database change applied to an empty database, then every downgrade
  (all the way back), then up again. So every change can be undone.
- **security**: **pip-audit** (known vulnerabilities in the Python packages we use; any
  listed one fails it), **Bandit** (high-severity security problems in our code),
  **Gitleaks** (passwords or keys committed anywhere in the history) and **Trivy**
  (high and critical vulnerabilities in the Docker image that have a fix available).

A red cross means one failed: click it to see which step and why. Don't release until all
three are green. **Dependabot** opens a pull request into `dev` each week when a package, the
Docker base image or a GitHub Action has an update; the checks run on it, and it goes into
the next release like any other change.

### Versions and tags

Each release gets a version number like **v0.4.0**, recorded as a git **tag** and described in
**CHANGELOG.md**. While work is in progress, CHANGELOG.md has a section marked
"Unreleased"; at release time it gets the version and date.

- The middle number goes up for a new milestone (v0.3.0 → v0.4.0).
- The last number goes up for a small fix to a release (v0.4.0 → v0.4.1).

### The release flow

1. **dev**: the changes are on the `dev` branch and GitHub's checks are green. Try them in
   the dev environment: `/opt/homiely-dev/scripts/deploy.sh dev`.
2. **Rehearsal on dev with live data**: copies production's data into dev (a fresh backup)
   and runs this version's database changes on it, exactly as production will:
   ```
   /opt/homiely-dev/scripts/deploy.sh dev dev --rehearse
   ```
   It asks you to type `YES`. If it fails, stop: the release needs fixing first.
3. **Pull request to main**: the developer dates CHANGELOG.md on `dev`; then open
   <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press **Create pull
   request** (title e.g. "Release v0.4.0"), wait for the three checks to go green, and press
   **Merge pull request** (keep "Create a merge commit").
4. **Tag**: the developer tags that merge on `main` (`v0.4.0`, with the release notes from
   CHANGELOG.md), pushes the tag, and brings `dev` level with `main`.
5. **Wait for the checks on main**: merging starts the three checks once more, on the release
   commit itself (GitHub → **Actions**, a few minutes). The production deploy refuses until
   they're green.
6. **Production deploy**: `/opt/homiely-insights/scripts/deploy.sh prod v0.4.0` (runbook,
   "Deploy an update"). Afterwards Connected accounts → Other → Backups shows the backup it took first.
   A release that changes the database is refused until its "before" checks are in
   `/opt/backups/release-<tag>` (`prod-before.json` and `prod-tables-before.txt`, made in the last 3
   hours: the release runbook's step just before the deploy), because the data can only be compared
   with what it was before the upgrade. `--skip-before-checks` goes ahead without them.

If the production deploy fails, the script puts the previous version back by itself and
prints the restore command, in case the database change needs undoing too (section 10).

### Database changes: expand, then contract

`deploy.sh` may put the **previous** version's code back after the new version's database
change has already run, and a release is rehearsed on a copy of real data. So every database
change must leave a database that **both** the previous and the new version can use. The
rules:

1. **Expand** first: add new tables and columns; never remove or rename in the same release.
   A new column is nullable or has a default, so old code (which doesn't know it) can still
   add rows.
2. **Move over** in the code: the new version writes the new place (and, while needed, the
   old one too) and reads the new one; the migration copies existing data across.
3. **Contract** only in a **later** release, once no released version uses the old table or
   column: then a migration drops it. The database refuses an upgrade that drops a table or
   column unless it's named on purpose:
   `scripts/deploy.sh prod v0.5.0 --allow-destructive 0021` (0021 = that migration's number).
   Rehearse it on dev first.
4. **Renames** are add-new + copy + (later) drop-old, never a rename in one step. The same for
   changing a column's type or making it required: add, fill, then tighten in a later release.
5. **Every migration has a working downgrade** (GitHub's "migrations" check runs them all
   down and up again). A downgrade can't bring back data a change moved or removed, so on
   real data, restoring the backup from just before the deploy is the safer undo.
6. Keep migrations quick (seconds): big data fixes go in a script run after the deploy.

### Branch protection on main (set once, on GitHub)

On a free private repository GitHub lets you save these rules but **doesn't enforce them**
(enforcement needs a paid plan or a public repository). What actually protects production is
the deploy script: it only deploys a commit whose three checks passed. The rules are still
worth saving: they become real if the plan ever changes.

So `main` only changes through a pull request whose checks passed:

1. Open <https://github.com/mdsr5555/homiely-insights> → **Settings** (top bar) →
   **Branches** (left, under "Code and automation") → **Add classic branch protection rule**.
2. **Branch name pattern**: `main`.
3. Tick **Require a pull request before merging**. Untick **Require approvals** (with one
   person there's nobody else to approve).
4. Tick **Require status checks to pass before merging**, then **Require branches to be up to
   date before merging**. In the search box under it, add `tests`, `migrations` and `security`
   one by one (they're listed once the checks have run at least once).
5. Tick **Do not allow bypassing the above settings** (so it applies to you too).
6. Leave **Allow force pushes** and **Allow deletions** unticked.
7. Press **Create** at the bottom.
8. Then **Settings** → **Code security** (or "Advanced Security"): turn on **Dependabot
   alerts** and **Dependabot security updates**.

### Where things are written down

- **PLAN.md**: the full technical plan (data model, sync rules, forecast maths, screens).
- **CHANGELOG.md**: what changed in each version.
- **README.md**: quick start and everyday commands.
- **docs/GUIDE.md**: this guide.

---

## 9. Environments: production and dev

The server runs two separate copies of the app. Each has its own folder, settings, database,
uploaded files and passwords; nothing is shared except the edge proxy in front and the
server's memory.

| | Production | Dev |
|---|---|---|
| Address | <https://insights.homiely.com> | <https://dev.insights.homiely.com> (a browser password first, then the app's login) |
| Folder | `/opt/homiely-insights` | `/opt/homiely-dev` |
| Runs | a release tag from `main` | the `dev` branch (or a release being rehearsed) |
| Data | the real data | a copy of production's, refreshed when you choose |
| Email | to the real people | only to `MAIL_REDIRECT_TO`, or not at all (links on screen); every copied account is mail-blocked as well |
| Amazon and eBay | sync on the timetable | **never on a schedule** (whatever `SYNC_ENABLED` / `EBAY_SYNC_ENABLED` say): only the **Sync** buttons, one at a time, each at most once every 10 minutes |
| Keysets | the production Amazon and eBay keysets | the **same keysets** (eBay allows one production keyset), with dev's own eBay RuName, token key and seller connection |
| Asana | the real project | off (or a sandbox project); copied orders forget their tasks |
| Looks | normal | an orange **DEV** banner on every page, "[DEV]" in the tab title |
| Memory | no limit | capped (database 256 MB, website 384 MB, worker 320 MB, no swap), so dev can never starve production; if the server runs short, dev is stopped first |

**Dev shares production's keysets, so it syncs only by hand.** Connected accounts → Amazon has a
**Sync now** button for each Amazon sync; Connected accounts → eBay has **Sync Listings**, **Sync
Sales** and the rest. Production has the same buttons, for a sync in between its schedule. A sync can't start while another (manual or scheduled,
Amazon or eBay) is queued or running, and each kind runs at most once every 10 minutes
(`MANUAL_SYNC_MIN_MINUTES`), so a slip can't flood eBay's or Amazon's limits, which dev and
production share. Each sync shows its progress (the page refreshes while it runs), its result,
the rows and the **API calls** it used. Dev's eBay connection has its own OAuth tokens (in dev's
database, encrypted with dev's `EBAY_TOKEN_KEY`): connecting or disconnecting dev doesn't touch
production's connection, and the app never asks eBay to revoke a token.

**Data only ever goes from production to dev, never back.** Nothing made on dev (orders,
products, mappings, eBay or Amazon data) is copied into production. Before each release,
refresh dev from production and rehearse the release on it (`scripts/deploy.sh dev <tag>
--rehearse`). A refresh replaces dev's data, clears dev's eBay connection (reconnect it
afterwards) and refuses if dev has a catalogue that isn't saved in an export file.

**Dev's browser password** (the box that appears before the app's login): user name
`homiely` and the password chosen during setup. To change it, on the server:

```
cd /opt/homiely-edge
read -rsp "New dev password: " P; echo; HASH=$(docker run --rm caddy:2 caddy hash-password --plaintext "$P"); unset P
printf 'basic_auth {\n\thomiely %s\n}\n' "$HASH" > auth/dev.caddy
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```

**The edge proxy** (`/opt/homiely-edge`, a copy of `deploy/edge` from the repository): one
Caddy for both addresses, on a shared Docker network (`homiely-edge`) that each environment's
website joins as `homiely-insights-web` / `homiely-dev-web`. It gets and renews the HTTPS
certificates itself. If the repository's `deploy/edge` changes, copy it over again and
reload: `cp -r /opt/homiely-insights/deploy/edge/. /opt/homiely-edge/ && cd /opt/homiely-edge && docker compose up -d`.

**Adding a staging copy later** follows the same pattern: folder `/opt/homiely-staging`,
`COMPOSE_PROJECT_NAME=homiely-staging`, `APP_ENV=staging`, its own `.env`, volumes
(`docker volume create homiely-staging_pgdata` and `_uploads`), ports and a
`docker-compose.staging.yml` like dev's; a DNS record and `sites/staging.caddy` in the edge
proxy (there's an example). The scripts already accept `staging`
(`refresh_from_prod.sh staging`, `deploy.sh staging …`).

## 10. Backups and recovery

**What**: each backup is a folder named by its date and time, e.g.
`/opt/backups/prod/2026-10-07_023001/`, holding `db.dump` (the whole database, compressed),
`uploads.tar.gz` (the logo and order attachments) and `SHA256SUMS` (to spot a damaged copy).

**When**: every night at 02:30 UK time; before every production deploy; before restoring
anything into production.

**Where**: on the server in `/opt/backups/prod/`, and a copy in Google Drive, in the folder
**Homiely Insights Backups/prod/** (section 11 sets that up).

**How long**: the newest backup of each of the last **14 days** and of each of the last
**8 weeks** (about 20 backups), on the server and in Google Drive alike.

**Is it working?** **Connected accounts → Other → Backups** (super admins) shows the last backup's time and
size, whether its Google Drive copy worked, and the newest backups on the server; it turns
red if the last backup is more than a day old or the last attempt failed. If a backup or
its upload fails, every super admin is **emailed**. The log is
`/var/log/homiely-backup-prod.log` (`tail -50 /var/log/homiely-backup-prod.log`).

The nightly run is this line in root's crontab (`crontab -l` shows it). It runs every hour
at half past and only does something when it's 2am in the UK, so it stays at 02:30 through
the clock changes:

```
30 * * * * [ "$(TZ=Europe/London date +\%H)" = 02 ] && /opt/homiely-insights/scripts/backup.sh prod
```

### Restore a backup

A restore **replaces all the data** (database and files) of an environment with a backup's.
Anything changed since that backup is lost. To look at an old backup without touching
production, restore it into **dev** first:

```
ls /opt/backups/prod
/opt/homiely-dev/scripts/restore.sh dev /opt/backups/prod/2026-10-07_023001
```

Into **production** (it backs production up first, then asks you to type `YES`):

```
/opt/homiely-insights/scripts/restore.sh prod 2026-10-07_023001 --i-understand-prod
```

Afterwards the database is brought up to the running version and the app restarted. Older
backups from before v0.4.0 (`/opt/backups/insights_*.sql.gz`, database only) work too: give
the full path instead of a name.

### When the server's copies are gone: restore from Google Drive

```
rclone lsf "gdrive:Homiely Insights Backups/prod"
rclone copy "gdrive:Homiely Insights Backups/prod/2026-10-07_023001" /opt/backups/prod/2026-10-07_023001
/opt/homiely-insights/scripts/restore.sh prod 2026-10-07_023001 --i-understand-prod
```

On a **new server**: install Docker and rclone, set up rclone again (section 11, step 2),
clone the repository into `/opt/homiely-insights`, recreate `.env` (from your password
manager: keep a copy of it there), then `docker network create homiely-edge`,
`docker volume create homiely-insights_pgdata`, `docker volume create homiely-insights_uploads`,
`mkdir -p /opt/backups/prod`, copy the backup down as above, run the restore with
`--skip-safety-backup` added, and set up the edge proxy (section 11, step 5).

### Why `docker compose down -v` can't delete the data

The database and files live in Docker **volumes**. Ones that Docker Compose makes itself, it
also deletes with `docker compose down -v`. Since v0.4.0 they're declared **external**: made
once with `docker volume create` (production's are the very same volumes as before, just no
longer owned by Compose), so Compose only uses them and never deletes them. Only an explicit
`docker volume rm` can, and the backups cover even that.

## 11. One-time setup: backups, dev and the edge proxy (v0.4.0)

Done once, in this order. Run everything on the server as root. Part A works on the server as
it is now; part B after v0.4.0 is released.

### Part A: before the release

**1. DNS.** Where homiely.com's DNS is managed (e.g. Hostinger hPanel → **Domains** →
homiely.com → **DNS / Nameservers**), add a record: type **A**, name **`dev.insights`**,
pointing to the same IP address as `insights` (on the server: `dig +short insights.homiely.com`),
TTL default. If `insights` also has an **AAAA** record, add one for `dev.insights` with the
same value. (Until 8 December 2026 the addresses were inventory.homiely.com and
dev.inventory.homiely.com; their DNS records were removed, so old links to them no longer work.) Check after a few minutes: `dig +short dev.insights.homiely.com` shows the IP.

**2. Google Drive for the off-site copies (rclone).** On your PC, open PowerShell and connect
with a tunnel (it lets the Google sign-in page talk to rclone on the server):

```
ssh -L 53682:127.0.0.1:53682 root@insights.homiely.com
```

Then, in that SSH window:

```
curl -fsSLO https://downloads.rclone.org/rclone-current-linux-amd64.deb
dpkg -i rclone-current-linux-amd64.deb && rm rclone-current-linux-amd64.deb
rclone config
```

Answer the questions:

1. `n` (new remote), name: `gdrive`
2. Storage: type `drive` (Google Drive) and press Enter.
3. `client_id` and `client_secret`: press Enter (leave blank).
4. `scope`: choose **drive.file** ("Access to files created by rclone only": rclone can then
   only see its own backups, nothing else in your Drive).
5. `service_account_file`: Enter. "Edit advanced config?": `n`.
6. "Use web browser to automatically authenticate?": `y`. It prints a link starting
   `http://127.0.0.1:53682/auth?state=`. Copy it into the browser **on your PC**, sign in
   with the Google account that should hold the backups, and press **Allow**. The page says
   "Success!".
7. "Configure this as a Shared Drive?": `n`. Then `y` to keep the remote, and `q` to quit.

Check it: `rclone mkdir "gdrive:Homiely Insights Backups" && rclone lsd gdrive:` (shows the
folder; it's also in Google Drive in the browser).

**3. Production's new settings** (they don't change anything until v0.4.0 runs):

```
cd /opt/homiely-insights
cp .env .env.before-v0.4.0
printf '\n# v0.4.0: environments and backups\nCOMPOSE_PROJECT_NAME=homiely-insights\nAPP_ENV=prod\nBACKUP_REMOTE=gdrive:Homiely Insights Backups\n' >> .env
docker network create homiely-edge
mkdir -p /opt/backups/prod /opt/backups/dev
```

**4. The dev environment** (running on the server, not yet on the internet):

```
git clone /opt/homiely-insights /opt/homiely-dev
cd /opt/homiely-dev
git remote set-url origin "$(git -C /opt/homiely-insights remote get-url origin)"
git fetch origin && git checkout -q --detach origin/dev
cp .env.dev.example .env && chmod 600 .env
sed -i "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 24)/; s/^SESSION_SECRET=$/SESSION_SECRET=$(openssl rand -hex 32)/" .env
sed -i '/^SP_CLIENT_ID=$/d; /^SP_CLIENT_SECRET=$/d; /^SP_REFRESH_TOKEN=$/d' .env
grep -E '^SP_(CLIENT_ID|CLIENT_SECRET|REFRESH_TOKEN)=' /opt/homiely-insights/.env >> .env
docker volume create homiely-dev_pgdata && docker volume create homiely-dev_uploads
/opt/homiely-dev/scripts/deploy.sh dev
```

Optional, so dev can send email (all of it to you): copy production's mail settings and set
your address:

```
cd /opt/homiely-dev
sed -i '/^SMTP_/d' .env && grep -E '^SMTP_' /opt/homiely-insights/.env >> .env
sed -i 's/^MAIL_REDIRECT_TO=.*/MAIL_REDIRECT_TO=you@example.com/' .env
docker compose up -d
```

Then a first backup of production in the new format (also to Google Drive), and production's
data into dev:

```
/opt/homiely-dev/scripts/backup.sh prod
/opt/homiely-dev/scripts/refresh_from_prod.sh dev
curl -s http://127.0.0.1:8001/health
```

The last line should print `{"status":"ok"}`.

### Part B: after v0.4.0 is released

**5. Rehearse, then deploy production.** The rehearsal copies today's production data into
dev and runs v0.4.0's database change on it. Then production (backed up first). Its site stays
up meanwhile: the old built-in Caddy keeps serving it until step 6.

```
/opt/homiely-dev/scripts/deploy.sh dev v0.4.0 --rehearse
docker volume ls | grep homiely-insights_
/opt/homiely-dev/scripts/deploy.sh prod v0.4.0
```

The `docker volume ls` line must list `homiely-insights_pgdata` and `homiely-insights_uploads`
(production's data; v0.4.0 uses them as they are). If either is missing, stop and ask.

**6. The edge proxy.** Set it up, then swap it in for production's old Caddy (a few seconds
offline):

```
mkdir -p /opt/homiely-edge
cp -r /opt/homiely-insights/deploy/edge/. /opt/homiely-edge/
cd /opt/homiely-edge
cp .env.example .env
read -rsp "Choose dev's browser password: " P; echo; HASH=$(docker run --rm caddy:2 caddy hash-password --plaintext "$P"); unset P
printf 'basic_auth {\n\thomiely %s\n}\n' "$HASH" > auth/dev.caddy
docker volume create homiely-edge_caddy_data
docker run --rm -v homiely-insights_caddy_data:/from:ro -v homiely-edge_caddy_data:/to alpine cp -a /from/. /to/
docker compose pull
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile
docker stop homiely-insights-caddy-1 && docker compose up -d
```

(The `docker run … cp` line copies production's existing certificates across, so it doesn't
need new ones.) Check both addresses:

```
curl -sI https://insights.homiely.com/login | head -1
curl -sI https://dev.insights.homiely.com | head -1
```

The first should say `200`, the second `401` (dev asking for its password). Then open both in
the browser. If production doesn't load, put the old Caddy back
(`docker compose down && docker start homiely-insights-caddy-1`) and ask. When all is well,
remove the old one: `docker rm homiely-insights-caddy-1`.

**7. The nightly backup** (replaces the old 03:00 one):

```
( crontab -l 2>/dev/null | grep -v 'homiely-insights/scripts/backup.sh'; echo '30 * * * * [ "$(TZ=Europe/London date +\%H)" = 02 ] && /opt/homiely-insights/scripts/backup.sh prod' ) | crontab -
crontab -l
/opt/homiely-insights/scripts/backup.sh prod
```

Then check **Connected accounts → Other → Backups** shows that backup and "Uploaded to Google Drive".

**8. Dev back on the dev branch:** `/opt/homiely-dev/scripts/deploy.sh dev`

**9. GitHub**: branch protection on `main` (section 8).

### The GitHub token for the deploy check

A production deploy asks GitHub whether the commit passed CI. It needs a token that can
**only read the Actions results of this one repository**, kept in a file only root can read
(never in the repository or `.env`). It doesn't need the Python app: just the server's own
`python3` (Ubuntu has it).

**Make the token** (on GitHub, in the browser):

1. Your photo (top right) → **Settings** → **Developer settings** (bottom of the left list) →
   **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Token name**: `homiely server deploy check`. **Expiration**: **Custom**, a year ahead
   (GitHub emails you a week before it expires; then make a new one the same way).
3. **Resource owner**: `mdsr5555`. **Repository access**: **Only select repositories** →
   `homiely-insights`.
4. **Permissions** → **Repository permissions** → **Actions**: **Read-only**. Leave everything
   else as it is ("Metadata: Read-only" is added by itself; it's required).
5. **Generate token**, then copy it (it starts `github_pat_`; GitHub shows it only once).

**Put it on the server** (it asks for the token without showing it):

```
install -d -m 700 /etc/homiely
read -rsp "GitHub token: " T; echo; printf '%s\n' "$T" > /etc/homiely/github-token; unset T
chmod 600 /etc/homiely/github-token
python3 /opt/homiely-insights/scripts/ci_status.py "$(git -C /opt/homiely-insights remote get-url origin)" "$(git -C /opt/homiely-insights rev-parse origin/main)"
```

The last line should say `CI check: CI passed on …`. If the token has expired or is wrong,
deploys stop with "GitHub refused the token": make a new one and run the two middle lines
again. To revoke it: the same GitHub page → the token → **Delete**.

## Master Product Catalogue

### Product cost (landed unit cost)

**Products → Product cost** shows what one unit of each SKU costs once it's at each
destination, per shipment. It's worked out from the orders and shipments; nothing is typed in.

For one SKU at one destination of a shipment:

- **Inventory cost**: units × the SKU's unit price on the order.
- **Alibaba commission, manufacturer**: the order's platform fee when it's a %, on the
  inventory cost.
- **Manufacturer misc charges** (labelling fee, a fixed platform fee, sample cost), shared by
  units across the whole order.
- **Shipping, supplier → forwarder**: the shipment's pickup fee, shared by units.
- **Shipping, forwarder → destination**: the destination's chargeable weight (the higher of
  actual and volumetric, L×W×H ÷ 6000 for sea) × its rate per kg, or its agreed weight.
- **Alibaba commission, shipping**: the shipment's platform fee, plus the destination's
  **miscellaneous charges**.
- **Card processing fee**: a fixed 3% on the whole unit cost (not a setting), for suppliers
  outside the United Kingdom (paid by card on Alibaba). A UK supplier (country United Kingdom)
  has none: its Breakdown says "Card fee: not applicable (UK supplier)".
- **Any order currency**: every figure is worked out in the order's currency (USD, GBP or CNY);
  a shipment's freight (USD) is converted at the ECB rate on the shipment's date. The page always
  shows **USD on the left and GBP on the right** (rows, history and Breakdown): a small "paid in"
  tag marks the order's own currency, the other is at today's ECB rate.
- **VAT** (UK suppliers charge it; the order's VAT field) is kept apart: the cost shown excludes
  it; the Breakdown shows the VAT per unit and the cost including it. The eBay Monthly report and
  Amazon Profit & Loss always uses the cost excluding VAT; the eBay Monthly report uses the cost including VAT when "Including VAT" is chosen. Costs typed in
  the reports are excluding VAT, with the product's latest order's VAT added when VAT is included.
- **DDP orders** show from In production on, one row per SKU and delivery destination (or one
  per SKU, "Incomplete: missing delivery destinations", until they have one). To see where an
  order's rows are: `python -m scripts.product_cost_check PO-2026-NNN` (a newer order with the
  same SKU and destination puts the older one in that row's history).

The formulas:
- **Unit manufacturing cost** = (inventory + manufacturer commission + manufacturer misc) ÷ units.
- **Unit shipping cost** = (forwarder → destination + supplier → forwarder + shipping
  commission + misc charges) ÷ units.
- **Total** = (both) × (1 + card fee), rounded to the cent only at the end.

When a destination has several SKUs, its freight and misc charges are shared by each SKU's part
of its chargeable weight, worked out from the cartons; a mixed carton is split by the units
inside it.

The page:
- **One group per SKU code** (even when orders used different records or titles for it; the
  newest one's picture and title head it): its picture, SKU and title once, then a row per destination (Amazon UK,
  Amazon FR, Private UK). Each row shows the latest landed unit cost, its date, its PO and shipment,
  the change against the previous order for that destination (↑ / ↓ %), how many earlier entries
  there are, and **Breakdown**.
- **Open a destination** (the arrow) for its full history, newest first: date, PO, shipment, unit
  cost and Breakdown, e.g. to compare repeat orders.
- Search as you type, and filter by destination.
- **Breakdown** shows every input, laid out like the costing spreadsheet.
- Amounts, weights and rates per kg show 2 decimals. The sums are worked out in full and
  rounded only for display; the total unit cost is rounded to the cent only at the end.
- A row missing something says **Incomplete: missing rate/kg** (for example) instead of a
  wrong number.
- **GBP** is shown next to each cost as "≈ £4.86", at today's European Central Bank rate (the
  rate and its date are above the list, and in each Breakdown). It's for display only; nothing
  is saved. The server fetches the rate once a day (and when the worker starts); if it couldn't,
  the page shows USD only.

**Missing product costs** (below the list): every master product with no automatic cost (e.g. a
bundle). It lists active products, and inactive or draft ones still sold on Amazon in the last
year or linked to an Amazon or eBay listing (marked with their status); archived ones never.
Super admins type one **price** per unit. Every Missing product cost carries **20% VAT**.
**incl. VAT 20%** is ticked to start with: the price typed includes the VAT. Untick it to see
and type the price excluding VAT: the box changes at once (£5.00 becomes £4.17, since £4.17 +
20% = £5.00), and ticking it again puts the VAT back. Either way it's saved as the same cost, and
the reports show it including or excluding VAT as their switch says. Save keeps the row in place,
and reports pick the change up straight away. A product with no order takes its VAT rate from
here, so a cost typed including VAT on Profit & Loss or the eBay monthly report has it taken out.
The **newest typed cost wins**: a Missing product cost dated after a Reports → Product costs entry
is used from its date (a cost typed for one month on the eBay monthly report still wins for that
month). To remove old typed costs so the Missing product cost applies again (YES to confirm):
`docker compose exec web python -m scripts.clear_typed_costs BPB-15P-RO`.
To see where any product's cost comes from (automatic costs, Reports →
Product costs, Missing product costs, the eBay monthly choices and what an eBay sale uses):
`docker compose exec web python -m scripts.cost_explain BPB-15P-RO 2026-11` (the SKU, and
optionally the month).

**Who:**
- **Admins and inventory managers** see the tab read-only, like super admins. Inventory
  managers see only this tab of Products.
- **Super admins** also choose **Use landed costs in Profit & Loss** (on Reports → Product
  costs).
- **HR and read-only** users don't see it.

With **Use landed costs in Profit & Loss** on, Amazon UK's P&L uses each SKU's Amazon UK landed
cost and Amazon France's its Amazon FR one, each from its shipment's date. They're converted to
GBP at the ECB rate on the shipment's date (the last working day's for a weekend or holiday);
nothing is typed in. A cost without a rate for its date yet is left out rather than guessed. A
product cost entered by hand always wins.

**Miscellaneous charges** (shipments): each destination has a **Miscellaneous charges** switch
(off by default). When on, enter an amount in USD and what it's for (e.g. Amazon FR handling
fee). They count in the destination's and the shipment's freight totals, the summary, the
activity log, Asana and the Freight Forwarder Agreement (only when there are some).

**Freight Forwarder Agreement:**
- The Goods clause and the separate Delivery Addresses clause are gone; the packing list covers
  them, and the clauses renumber.
- **Cartons per destination** has a subsection per destination ("Destination 1: Amazon UK",
  …). Each shows its cartons table, then its delivery address (FBA shipment ID / FC code for
  Amazon) and its miscellaneous charges, if any.

**Products has three tabs:**

| Tab | What it shows |
|---|---|
| **Master products** | Your products, with **Add product** |
| **eBay products** | eBay listings and variations from the eBay sync. Opens on **Unlinked**, the ones still to link; the other filters, the active / inactive / all records filter and **Sync Listings** / **Sync Sales** are as before |
| **Amazon products** | Amazon listings only. Opens on **Unmapped**; the search filters as you type (no Apply button). The mapping actions and the closed **Amazon SKUs without a listing** panel are as before. The CSV import of marketplace listings is gone |

**One place for each marketplace's links.** Amazon links are the Amazon listings' links;
eBay links are the eBay variations' links. Every screen reads and writes the same ones: the eBay
products tab, the Amazon products tab, a product's page, Stock, Reports and the sales figures. A
link made on the eBay tab shows on the product's page, and one made on the product's page shows
on the eBay tab.

Before, a product's page kept its eBay links somewhere else (as catalogue listings), so the two
could disagree: BPB-4P-OO showed as linked on the eBay tab and as not linked on its own page.
Migration **0045** moves those older links into the eBay links on deploy and prints the counts
before and after. It lists, without guessing:
- **conflicts**: the eBay tab links that listing to another product, or it's marked Not tracked;
- **waiting**: the item isn't synced from eBay yet. These move after the next eBay listings sync.

Both kinds stay on their product's page (in amber) until you decide. To see the report again:
`docker compose exec web python -m scripts.ebay_links` (a dry run; `--apply` moves any still
waiting).

A **product's page** lists every linked listing, each with a link to the listing on the
marketplace and an **Unlink** button:
- Amazon: seller SKU, ASIN, FBA/FBM and marketplace.
- eBay: item ID, variation (e.g. Colour: Red, Pack: 4), title, and Active or Ended.

**Link eBay** there searches the synced eBay listings. For an item that isn't synced yet, enter
its item ID (and variation ID if it has several); the next listings sync fills in the rest.

Use **All Products / FBA / FBM** to filter
Master Products by verified Amazon connections. Products connected to both types appear
in both filters; products with no Amazon connection remain in All Products.
Unmapped listings are marked **Unlinked**; use **Unlinked only** to review them.
Old Amazon Products URLs redirect to this view with their filters preserved.
Each Master SKU is an independent product; Product Groups are optional labels only.

**Add Product** asks for name, unique Master SKU, optional barcode, group, colour,
weight/dimensions, image URL, Show in Stock. There is no manual product status control. Create a group in the
same form or select an existing one; selecting a group does not share or overwrite product
attributes. Supplied barcodes are validated and leading zeros preserved. Changing/removing
an existing barcode asks for an audit reason. Archive retains records; use Restore Product in the settings gear to restore.
Old family/category/packaging metadata is preserved but removed from the normal interface.

Open the row's **Product Settings** gear, then **Manage Marketplace Links**. Choose
**Link Amazon**, search by SKU, ASIN, product name or GTIN and select an existing listing.
Options show meaningful marketplace and FBA/FBM information, with loading/empty states,
scrolling and **Load more**. Confirm the link after verifying product identity.
Amazon seller SKUs can differ from the Master SKU. FBA- prefix matches are suggestions only.
Choose **Link eBay** and pick the eBay listing variation (see above). Multiple listings can connect to the same product.
Unlink keeps the listing, inventory and history. Conflicting identifiers require an override
reason. ASIN equality alone does not prove identity: check seller SKU, account, region and
fulfilment context. Source-ASIN and attribute differences are also flagged for review;
a listing or known Amazon physical pool cannot quietly map to different products.

**Show in Stock** is saved on the Master Product and managed in its settings gear or
Stock Visibility section. The table keeps this control inside the gear to avoid clutter.
Normal Stock uses Master SKUs and original Amazon quantities, counting shared barcode pools
once per region. Private storage remains separate. Disabling visibility never stops sync or
removes history. The Amazon listing settings checkbox changes the same visibility after mapping.
Unmapped quantities stay available from the **unmapped inventory** link on Stock; administrators
can review and confirm their links on **Amazon products**. Mapping is always manual.

Purchase orders and their inbound freight shipments can select products with no marketplace
listing. Their internal operational references are shown as Master SKUs. Existing orders,
shipments and original marketplace SKU fields are retained; new product identity snapshots
survive edits and mapping changes. Material/colour/size, commercial terms and carton checks
remain on the existing order/shipment forms. These are supplier orders, not customer orders.
Amazon customer-sales aggregates also capture the mapped product while retaining original
SKU/date/channel information; separate eBay API ingestion is now implemented (see EBAY.md), with live seller authorisation still required.

Migration **0031** preserves prior catalogue data, introduces groups and master visibility,
and creates compatible operational references. Historical family names become optional
groups; watch flags initialise mapped-product visibility. Review actual links and visibility
following deployment. Existing UNKNOWN Amazon observations cannot reveal a historical region
that the old sync merged; run the normal listings sync for known regional observations.

**One link per Amazon SKU.** Links made without a marketplace (UNKNOWN: the first catalogue
migration, "add a listing from an inventory SKU", Ignore) and the same Amazon SKU recorded under
UK by the listings sync were two links, so a product showed its FBA / FBM badges twice and the
link counts were higher. Migration **0051** merges each pair into the UK link, keeping the
product mapping (or Ignored) and the history ("listing_merged"), and lists any pair linked to
two different products (kept: fix it on Products → Amazon products). From then on the listings
sync joins any twin it finds, and a link without a marketplace is never added beside the UK one.
Stock, sales and Profit & Loss never counted twins twice: they follow each SKU's own product.

The manual CSV import of marketplace listings has been removed: eBay listings come from the
eBay sync. These tools never write to marketplaces. eBay API sync and secure developer setup are
under eBay products; image binary uploads and stock
publishing remain future work. Administrators manage products/links; read-only users view;
Inventory Manager access to other modules is unchanged and Returns remains restricted.

The authoritative architecture is [PLAN.md section 14](../PLAN.md#14-master-product-catalogue-authoritative-architecture).


### Products and Stock refinements

Your saved product names, Master SKUs, GTINs, groups, visibility and confirmed connections
are preserved. Status is derived from Amazon listing data: any active connection means
Active (no badge); all inactive means Inactive; missing status means Not Available; no
Amazon connection means Not Listed. Archive is a separate internal action.

Amazon products is for new, unlinked Amazon listings. When none exist it says
**All Amazon listings are linked.** Unresolved actual inventory appears there too,
including observations not yet present in a listings report. Inventory identity uses
confirmed scoped seller-SKU links and known physical pools; it never guesses from FBA-
prefixes or names. Stock warnings count genuine unresolved inventory SKUs, rather than
all legacy unbridged listing/sales records.

Filters: search, **marketplace** (All Amazon, Amazon UK, Amazon France, Marketplace unknown),
**mapping state** and **fulfilment** (FBA and FBM, FBA only, FBM only: the listing's own
fulfilment, else its Amazon SKU's). They stay as they are after Confirm mapping, Ignore,
Disconnect or Assign, and the page returns to the same results page.

**Confirm mapping** checks the listing against the chosen master product. When something
differs it isn't linked, and the listing's own card shows exactly what, with both values, e.g.
*Colour: the Amazon listing says "Naturel", BPB-2P-R says "Natural".* (also the GTIN, and an
ASIN already linked to another product or different from the product's other link in that
marketplace). The page scrolls to that card, keeping the product you chose and the reason you
typed. If it's still the same product (a French listing often has French attribute values),
write why in the reason box and confirm again: the reason is kept in the product's history.
Case, spaces and a decimal comma don't count as differences ("22,9 cm" and "22.9cm" match).

Click a Master SKU on Stock to open its product; inventory managers retain their existing
read-only SKU access. Card quantities and forecasts remain unchanged. Find forecast,
confidence and stock-status explanations in **Help & Guide** in your avatar/profile menu.
This page contains application guidance, independently of legal terms/privacy policies.

For a read-only deployment check, run `docker compose exec web python -m
scripts.check_product_mapping` in the dev environment. It prints counts and a saved-data
fingerprint, without listing product details. This refinement needs no database migration.


Unmapped inventory warnings and inventory exceptions require nonzero available, reserved,
inbound or unfulfillable quantities in at least one enabled marketplace. Empty historical
snapshots (including Stickered.MSKU aliases absent from listings reports) remain stored and
accessible on SKU detail pages, but do not require inventory allocation. They're never
hidden: at the end of Amazon products, a panel **Amazon SKUs without a
listing (n)** (closed until you open it) lists every Amazon SKU without a listing record, with **Record listing** and **Ignore** (a reason is required and logged).
Ignored SKUs move to the **Ignored** filter, where **Restore to unmapped** undoes it; nothing is
deleted. Stickered.MSKU SKUs are created by Amazon itself, not this app: they come only from
the FBA inventory report. Live unlinked
Amazon listings still appear on Amazon products even with zero stock. Name prefixes and
ASIN equality never automatically hide positive stock or confirm mappings. The read-only
mapping diagnostic uses the same nonempty-inventory criterion.


### Why a product's eBay sales show (or don't)

eBay's listing data doesn't say which variation an order's line is (when the variations have no
SKU). Until now such a sale was put on a **placeholder** variation (carrying eBay's variation
ID) that nothing was linked to, so it didn't count, even though the listing's variation was
linked. BPB-4P-OO's sale on item 376346832042 was missing from Stock this way.

Now each sale is matched to the listing variation by its specifics (Colour, Pack…), which eBay
sends with every order line (they aren't buyer details). Once a sale shows which variation a
placeholder was, a link on the placeholder moves to that variation.

eBay can also give a variation a **new variation ID** (e.g. when the listing is revised). A
sale with the new ID now still matches by SKU. Migration 0046 moved sales already sitting on such
placeholders to the variation with the same SKU, without calling eBay. This was BPB-4P-OO's case.

Sales on placeholders with no SKU stay there until their orders are read again:

```
docker compose exec web python -m scripts.ebay_sales_diagnostic BPB-4P-OO            # what's counted, and why not
docker compose exec web python -m scripts.ebay_sales_diagnostic BPB-4P-OO --reread   # re-read the last 400 days of orders
```

The diagnostic shows, for one master SKU:
- its eBay links and the sales syncs;
- what Stock shows for 7D / 30D / 3M / 6M / 1Y;
- for each period, every eBay order line counted or left out, and why. For example: a
  placeholder that isn't linked, linked to another product, Not tracked, another eBay site, or
  cancelled or refunded.

It shows order and item references only; no buyer details are stored. `--reread` is one more
sync, run by the worker like the Sync buttons: one at a time, and each kind at most every 10
minutes. When it has finished (Products → eBay shows it), run the diagnostic again.

Two more rules changed:
- **An older sync no longer hides figures.** If the last sales sync is before today (dev syncs
  by hand), figures run up to it, with a note.
- **A refund or cancellation still to confirm no longer hides the product's figures.** The sale
  counts as sold, with a note, until you confirm it on Products → eBay.

### The same eBay seller connected twice

After dev is refreshed from production, use **Reconnect** on the existing eBay connection. If
you connect it as a new seller instead, both connections import the same listings and orders.
- Figures count each eBay order once.
- The new connection's syncs stop with a message.

To combine the two (a dry run first; nothing is deleted):

```
docker compose exec web python -m scripts.ebay_accounts                          # lists them; says which to combine
docker compose exec web python -m scripts.ebay_accounts --merge 1 --into 2       # dry run
docker compose exec web python -m scripts.ebay_accounts --merge 1 --into 2 --yes # combine
```

Combining moves the old connection's links onto the same listings of the one kept, and any
order only the old one has. A different link on the one kept is listed as a conflict and left
as it is. The old connection is then marked **Replaced**: kept, but never synced or counted.

### eBay: reporting only, and never any buyer data

eBay is for **reporting**: units sold (with history pulled in from eBay's APIs) on the Stock
page. eBay sales are **not** used in forecasts, days left or reorder suggestions, and they
**don't reduce any stock** (a separate storage module will handle that later).

**No buyer data, ever.** Our production keyset is exempt from eBay's account deletion
notifications ("I do not persist eBay data"), so the app must never keep a buyer's username,
name, address, email or phone, in the database, the logs or the backups. Every eBay order is cut
down the moment it arrives to: order and line references, SKU / item, quantity, price, date, and
the status and refund amounts the sales totals need (app/services/ebay_privacy.py). Automatic
tests fail if any buyer detail is ever stored or logged, or if an eBay table gets a new column
nobody has checked.

To check a copy's data (and remove anything found, which should never happen):
```
docker compose exec web python -m scripts.ebay_privacy_check          # report
docker compose exec web python -m scripts.ebay_privacy_check --fix    # remove
```

**Keysets.** eBay allows one production keyset, so production and dev share it. Dev has its own
RuName (callback `https://dev.insights.homiely.com/ebay/callback`), its own `EBAY_TOKEN_KEY` and
its own seller connection, and syncs only when you press **Sync** (section 9).

### eBay sales reporting and compact forms

See [eBay setup, mapping, reporting accuracy and live acceptance](EBAY.md). Products filters
apply automatically. Initial orders can omit final specifications; production requires them.
Planning hides attachments without deleting records. eBay reporting uses separate integration
tables and never deducts physical stock.

### eBay REST connection and server keysets

Server `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` and `EBAY_RUNAME` override stored UI developer
settings. `EBAY_REDIRECT_URI` can hold the actual HTTPS callback URL and is distinct from
the RuName. Preserve `EBAY_TOKEN_KEY`. Connect starts OAuth directly when configured and
verifies seller access with REST Fulfillment (limit 1); Trading GetUser is not required.
Reconnect the selected existing connection as the same seller to retain its history; a
new connection has no fabricated seller identity. Migration 0034 preserves existing data
and permits absent identity. See [exact secure dev probes and approval-gated production
preparation/rollback](EBAY.md#existing-production-keyset-test-on-dev-first). Live tests remain
pending without real seller credentials; application authentication alone is insufficient.

The eBay REST diagnostics reuse the existing Production keyset. Request base, fulfillment
read-only and inventory read-only scopes; reauthorise the same seller once for the additional
Inventory scope. Select individual checks with `--checks A`, `--checks D`, or `--checks E F`
to avoid repeating probes. Listings use REST Inventory/Offers in diagnostics; an empty
Inventory response does not mean legacy listings are absent. Existing import mappings and
history remain intact. OAuth grants and connection verification use a single attempt.


The eBay Products page opens with Active listings selected. Its totals count
unique eBay item IDs separately from variations. Choose Historical / inactive
to review old sales references or removed variations, or All records to see
every stored record. Historical mappings still contribute to sales reporting.
After deploying the active-view correction, Sync Listings once to reconcile
existing active flags; do not delete history or reconnect the verified seller.


Dev-only unmapped eBay reset: preview/archive/remove unmapped variations and queue a fresh listing snapshot while retaining confirmed mappings and sales. Active summary excludes historical records. See docs/EBAY_SYNC_REVIEW.md for backup and reset commands. No new migration.
