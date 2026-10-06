# Homiely Insights: owner's guide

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

**Address:** https://inventory.homiely.com

**Marketplaces:** Amazon UK only for now. Amazon France is built in but switched off (see
`ENABLED_MARKETPLACES` in [section 7](#7-configuration-env)).

---

## 2. How it works

### The four parts (Docker services)

The app runs on your Hostinger VPS as four small programs ("services"), started together by
Docker. Think of them as four workers in one office:

| Service | What it does | In plain English |
|---|---|---|
| **db** | PostgreSQL database | The filing cabinet. Holds every SKU, stock count, daily sale, user and setting. |
| **web** | The website (FastAPI) | The front desk. Builds the pages you see and handles logins and buttons. |
| **worker** | Background jobs (APScheduler) | The clerk who phones Amazon on a timetable and files what it hears. |
| **caddy** | Web server with HTTPS | The doorman. Answers `https://inventory.homiely.com`, keeps the padlock certificate up to date, and passes visitors to **web**. |

Only **caddy** can be reached from the internet (ports 80 and 443). The database and the
website itself only accept connections from inside the server.

### How data gets from Amazon to your screen

```
Amazon (SP-API)
   │  the worker asks Amazon on a timetable
   ▼
worker  ──writes──►  db (database)  ◄──reads──  web  ──►  caddy  ──►  your browser
```

The worker runs these jobs by itself:

| Job | When | What it fetches |
|---|---|---|
| **sync_listings** | Every day at 05:00, and when the worker starts | Your full list of Amazon listings (every SKU, active or not, with its title). Then it asks Amazon's catalogue which ASINs are "parents" (so they're hidden) and fetches each product's main image and barcode (GTIN / EAN / UPC). |
| **sync_inventory** | Every 2 hours, and when the worker starts | Current FBA stock for every SKU: available, reserved, inbound, unfulfillable. |
| **sync_sales** | Every day at 06:00 | Orders from the last 3 days, totalled into units sold per SKU per day. It re-reads 3 days because orders change after the fact (for example, cancellations). |
| **backfill_sales** | Only when you run it by hand, normally once | The last 365 days of orders, so the sales figures and forecasts have a full year of history. |

Each run is recorded and shown in **Settings → Amazon sync** (success or failure, and how
many rows).

**Privacy:** the orders report from Amazon contains some buyer details (for example, the
delivery town). The app never reads or stores those. It keeps only SKU-level numbers:
units, number of orders and revenue per day.

---

## 3. The tabs, and how the numbers are worked out

The top bar has:
- your **logo** (click it for the Overview);
- the tabs **Stock · Products · Shipments · Orders** (inventory managers don't have Products);
- a **bell** for notifications;
- your **initials**: click for your name and role, **Settings** and **Suppliers** (admins only) and **Log out**.

On a narrow phone the tabs sit on their own row, or fold into a small menu.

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

A summary of the SKUs on your Stock tab (those ticked **Show in Stock** and not archived).
Everyone can see it.

- **Health**: how many SKUs are red, orange and green.
- **Action needed**, in two panels side by side (one above the other on a phone), both the
  same fixed height: the heading stays put and the list scrolls inside the panel.
  - **Stock**: the red SKUs, then the orange ones, the most urgent first. Each row shows the
    days of stock left and the suggestion, e.g. "Suggested order: 76 units". Tap a row to open
    that SKU; its page has the run-out and order-by dates.
  - **Amazon shipments**: Amazon's FBA inbound shipments that need attention, the most serious
    first (then the oldest). Each row has the FBA shipment ID (a link to it in Seller Central),
    its name, destination fulfilment centre, Amazon's status, what's wrong in plain English,
    units shipped and received, and our shipment number if one of our shipments has that FBA
    ID. A coloured dot before the ID and a pill at the top right show what's wrong; if there's
    more than one problem the pill says "+1" (or more): tap or hover over it to see them all.
    - Red: **Missing tracking IDs** (shipped or in transit with no carrier tracking numbers for
      parcels, or no PRO / bill of lading number for freight), **Not shipped** (still Working in
      Seller Central) and **Discrepancy** (Amazon received a different number of units than were
      shipped once it's closed, or more than were shipped);
    - Orange: **Overdue** (past the ETA on our shipment and Amazon hasn't started receiving) and
      **Stalled** (still receiving three weeks after the ETA).

    The list is refreshed with every stock update (not on every page load); the time it was
    last checked is shown. When nothing needs attention it says "All Amazon shipments look
    good ✓". (It needs the SP-API app's **Amazon Fulfillment** role.)
- **Sales trend**: bars for each day (up to 3 months) or a line for each week (6 months, 1 year),
  starting from 0. Tap or hover over a point to see the date and the value. Three controls
  above it (it updates straight away):
  - **Show**: units sold, or sales in £ (order prices including VAT, as Amazon reports them);
  - **Period**: 7 days, 30 days, 3 months, 6 months or 1 year (one point per day up to 3 months, then one per week);
  - **Product**: all products, or one SKU. The list shows each SKU's picture and title, with a
    search box at the top.

  It starts on sales in £, 30 days, all products. The total for the period is shown next to the title.
- **Top movers**: the SKUs whose sales rose or fell the most, comparing the last 30 days with
  the 30 days before ("new" means it sold nothing before). SKUs selling fewer than 5 units in
  both periods are left out, because small numbers swing wildly.
- **Best sellers**: the top 5 SKUs by units sold in the last 30 days.

The Action needed, Top movers and Best sellers lists show a small picture of each SKU.

### Stock

One card for each SKU that has been ticked **Show in Stock** on the Products tab (archived
SKUs never appear here). At the top, one compact row:
- a **search box** with a magnifier (SKU or title);
- a **sort** pill: **Low stock first** (fewest days left) or **Best selling first** (most units sold in the last 30 days).

Each card shows:

- **Status**: a coloured dot next to the SKU (hover or press and hold for its label). Days
  left, dates and the suggested order are on the SKU page and in the Overview's Action needed list.
- **Stock**: the latest figures from Amazon UK (updated every 2 hours), plus storage, transit
  and production:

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
- **Units sold**: a small table with a row per sales channel (Amazon, eBay, TikTok Shop)
  and columns 7d · 30d · 3m · 6m · 1y (today included). eBay and TikTok Shop show 0 in grey
  until they're connected. All channels together drive the forecast and status.

There are deliberately no totals across SKUs, because adding up different products doesn't
mean anything useful. Hover over (or press and hold) any small label to see its full name.
The asterisk footnote at the bottom explains the forecast, confidence and status in plain
English.

### Products

Super admins and admins only: inventory managers don't see this tab (the server refuses it
too). They still open a SKU's page from its Stock card, an order or a shipment.

Every SKU listed on Amazon UK, active or inactive (inactive ones are greyed out and marked).
One row per SKU: picture, SKU, Amazon title, an **FBA** (Amazon ships it) or **FBM** (you ship
it) tag from the listings report, ASIN and UK available stock.

- **Search** by SKU or title (the list updates as you type).
- **Show only ticked**: just the SKUs on the Stock tab.
- **Show archived**: just the archived SKUs.
- **Show FBM**: by default only **FBA** SKUs are listed (the count says "FBA only"); tick this
  to include FBM ones too.
- **Show in Stock** tick box: puts the SKU on the Stock tab (and the Overview). It saves
  immediately.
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
- the **order date** (today), **currency** (USD unless you change it) and **expected ready
  date** (type the date the supplier gives you). Every price shows its currency symbol inside
  the box;
- the **lines**: SKU, units and **unit price** for each, plus optional carton details and the
  **planned split** between Amazon UK, Amazon FR and Private UK (it can't add up to more than
  the line's units; what's left shows as "unallocated"). You can add or remove SKUs;
- **payments**: a **labelling fee** (an amount) and a **platform fee** (e.g. Alibaba: a fixed
  amount or, with the small toggle next to it, a **%** of the goods total; the amount it comes
  to shows underneath), both 0 unless the supplier or platform charges one (rarely used); the
  deposit as a % or an amount, and the
  date you paid it; the balance (order total minus deposit) and the date you paid it. The
  **order total** is the goods plus the fees, and the deposit and balance are worked out on
  that total (the form shows the breakdown). Payment dates can't be before the order date,
  and the balance can't be paid before the deposit;
- **delivery terms**: the **incoterm** (required):
  - **EXW**: we collect from the supplier and arrange freight. Also asks whether the supplier
    delivers free to our freight forwarder in China;
  - **FOB**: the supplier delivers to the China port and we arrange freight;
  - **DDP**: the supplier delivers to our destination with duties paid (see below). A
    **Delivery destinations** section appears, with a row for each destination in the planned
    split (they follow the split as you type it, until you change a row yourself; **+ Add
    destination** adds another). Each row has the destination (Amazon UK, Amazon FR or Private
    UK), the **units per SKU**, and:
    - Private UK: the delivery address, filled in from the company profile (you can change it);
    - Amazon UK / FR: the **FBA shipment ID** (required, starts with FBA) and the fulfilment
      centre address. **Look up** asks Amazon which fulfilment centre the FBA shipment goes to
      and fills in its address if we've delivered there before; otherwise type it.
    Every address needs its postcode (a 5-digit code postal for Amazon FR), and the rows
    together can't have more units of a SKU than the order. Under each units box a grey hint
    says "of 500 total" on the first destination and "200 remaining" on later ones;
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
shipment ID with every stock update). When every destination is received, the order page
suggests **Mark as completed**.

**4. Mark as completed** (on a Ready for shipment order). Only when every unit is accounted for:
every SKU's ordered units on shipments (DDP: on delivery destinations), and every one of those
received. Until then the button is greyed out and the order page lists what's missing, each
with a link to fix it, e.g. "BPB-2P-R: 100 units not on any shipment · Create shipment" or
"SH-2026-003 → Amazon UK not yet received · Open shipment". Change status to Completed follows
the same rule.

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

**Cancel order** (admins and super admins) works on orders finding a supplier or in production
with no shipments.

**Change status** (admins and super admins): a window shows the current and new status; the
change is logged and nothing on the order is lost. Admins can only move an order forwards (or
to Cancelled). Super admins can also move it backwards (for example Completed → Ready for
shipment → In production → Finding supplier) or reopen a cancelled order.

Moving **forwards** gets the same checks as the normal buttons, so no stage is skipped without
its details: Finding supplier → In production opens the **production form** (it says what's
missing); a DDP order going to Ready for shipment opens the **dispatch date / ETA** window; an
order lacking production details can't become Ready for shipment; Cancelled needs its
shipments cancelled first. When the details are already there (say the order was moved back
earlier), it just moves.

**Override for testing** (super admins only): tick it in the Change status window and write why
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

**Asana**: each order has one task, from Finding supplier until it's completed. It isn't ticked
off on Submit any more; it stays open and gets a comment at every step:
- submitted: supplier, incoterm, lines with units and prices, fees, total, ready date and a link;
- ready for shipment: a short note (DDP: dispatch date and ETA);
- each shipment created or changed: number, mode, vessel, dispatch date, and per destination the
  address, FBA ID, units per SKU, cartons, tracking numbers and ETA;
- each destination received: the units received and any shortfall;
- completed: a summary, then the task is ticked off (cancelling ticks it off too; a super
  admin moving the order back re-opens it).

The task's description keeps a **Shipments** section (DDP: **Deliveries**) up to date. If the
Asana project has sections named like the statuses (**Finding supplier**, **In production**,
**Ready for shipment**, **Completed**, **Cancelled**), the task moves to the matching section
each time the status changes; without them it simply stays where it is. If Asana doesn't
answer, nothing in the app stops: the order page shows a warning ("2 updates waiting to be
sent") and **Retry Asana** sends them.

**Activity log** (orders and shipments): everything that happened, newest first, with who and
when: creation, status changes, every changed field as old → new ("Currency: USD → CNY",
"BPB-2P-O units: 100 → 120"), the Asana task, shipments created, changed and received, and
files added or removed. The latest few show; **Show all** opens the rest. A shipment's entries
also appear on its order.

**Download agreement** (In production or later): a PDF purchase agreement with your logo, your
company as the buyer (from **Settings → Company profile**), the supplier's details, the PO
number and date, the lines (with each SKU's colour and size from Amazon) and totals, the
fees (only those above 0), deposit and balance, the incoterm (and the DDP delivery
destinations with their FBA IDs and units), the expected ready date,
the customisation, packaging and label notes, the terms and signature blocks for both sides (yours with the authorised signatory).
If the company profile is missing something, the button shows a small warning; hover over it
to see what.

*To change the agreement's wording or layout*, edit `app/templates/agreement.html` in the
repository (it's plain HTML; the comment at the top lists what you can use). Your company's
details come from the company profile; replace the **[terms]** placeholders with your real
terms. Then deploy as usual; the next download uses the new
version.

**How orders feed the Stock tab**: units on **In production** and **Ready for shipment** orders that
aren't on a shipment yet appear in the **Production** box on the Stock card (tap it to see
those orders) and count towards days left and the stock status. Once units are on a shipment
they count as **Transit** instead.

### Suppliers (account menu; everyone)

Your initials (top right) → **Suppliers**. One list of **goods suppliers** (who make the
products) and **freight forwarders** (who ship them). Filter by type, search by name,
company, contact, city or country.

**Add supplier** asks for the type and name (required) and, optionally, company, address, city,
country, contact person, email, phone / WeChat, website / Alibaba link and notes. Goods
suppliers no longer have a default currency or production days: new orders start in USD and
you type the expected ready date on the order.

Everyone can view, add and edit suppliers. Admins and super admins can **deactivate** one: it
stays on its old orders but can't be chosen for new ones (**Reactivate** brings it back).
Only super admins can **delete** a supplier, and only one that no order or shipment uses;
otherwise the app says to deactivate it instead.

**Tags** (goods suppliers only) label suppliers, usually with what they make ("Rugs",
"Cushions"). A supplier can have several. On the supplier form, type in the Tags box: pick an
existing tag or press **+ Create tag**. On the list, tags show under each supplier; tap one, or
use the **Tags** filter, to see suppliers with any of the ticked tags. **Sort** by name (A–Z) or
most recently added. **Manage tags** at the bottom of the page: everyone can rename a tag; only
super admins can delete one (the suppliers keep everything else). Tag changes are recorded in
the supplier's activity, shown at the bottom of its form.

### Shipments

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

**Statuses**: each destination goes **Booked → In transit → Delivered → Received** (change it on
the shipment page). The shipment's own status follows its destinations: the earliest of them,
with "1 of 2 received" while some are received. **Cancel shipment** (admins and super admins,
only while nothing is received) gives the units back to the order. Every change is in the
activity log.

**Mark received** (per destination, on the shipment page): enter the units that actually
arrived for each SKU (filled in with the units shipped); any shortfall is highlighted in red as
you type and noted afterwards. For **Private UK** the received units are added to the storage
unit's stock (the **Storage** box). A received destination can't be changed. When every unit of
the order is on a shipment and every destination of every shipment is received, the order page
suggests **Mark as completed**.

**Delete** (super admins, the bin): type the shipment number to confirm. Its units go back to
the order as not shipped, and anything its received Private UK destinations added to storage is
taken back out.

### Settings (account menu; admins and super admins only)

Open it from your initials in the top right → **Settings**.

- **Company profile** (super admins only): your legal company name, trading name, company and
  VAT numbers, registered address, contact details, and who signs agreements (name and job
  title). Used as the buyer on purchase agreements.
- **Logo**: upload a PNG, JPG or WebP (up to 2 MB). It replaces the word "Homiely" in the top
  bar and appears in emails. You can remove it again.
- **Users**: invite people and manage them (see [section 4](#4-users-and-roles)).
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

**Status, days left and suggested order.** For each SKU:

1. **Pipeline** = everything we have or have coming: Amazon available + reserved + inbound (as
   Amazon reports them), plus **storage** (the storage unit), **transit** (to the storage unit,
   not yet received) and **production** (on orders, not yet on a shipment or delivery
   destination).
2. **Days left** = pipeline ÷ the daily sales rate (the base rate, without the seasonal factor). For SKUs
   sharing a barcode, the sales of all of them are added together, because they sell from
   the same pile of stock.
3. **Colour**: red under **60 days** (the lead time from China), orange under **90 days**
   (the target cover), green otherwise.
4. **Runs out** = today + days left. **Order by** = 60 days before that, so a new shipment
   arrives in time. A date in the past means you're already late.
5. **Suggested order** = enough for 60 + 90 = 150 days of sales, minus the pipeline, rounded
   up (never below 0). That covers the wait for the shipment plus 90 days after it lands.

SKUs that sold nothing in the last 180 days are green with "no recent sales". Shaky
forecasts (Low confidence) keep their colour but say "check manually".

The 60 and 90 can be changed with `LEAD_TIME_DAYS` and `TARGET_COVER_DAYS` in `.env` (see
[section 7](#7-configuration-env)). The 180-day history window is fixed.

---

## 4. Users and roles

### The three roles

| Role | Can do |
|---|---|
| **Super admin** | Everything, including managing other super admins, approving password resets, moving an order's status in any direction, deleting orders, shipments and suppliers, and the company profile. |
| **Admin** | Everything except: creating, renaming, changing, disabling or deleting super admins (or making anyone a super admin); moving an order's status backwards; deleting orders, shipments or suppliers; the company profile. Admins can change prices, currency, supplier, incoterm and payments after an order is submitted, cancel orders and shipments, and deactivate suppliers. |
| **Inventory manager** | Run the whole process on any order: start it, Move to production and Submit, Mark ready for shipment, create and edit shipments, mark destinations received (shipments and DDP deliveries), and Mark as completed; edit orders (including DDP delivery destinations) and attach files; add and edit suppliers; open SKU pages. Once an order is submitted they see its unit prices, fees, currency, supplier, incoterm, deposit and payment dates read-only (and can't add or remove SKUs). They don't see the **Products** tab, and can't cancel or delete orders or shipments, use Change status, remove attachments, deactivate or delete suppliers, tick "Show in Stock", archive or restore, or open Settings. These controls are hidden from them, and refused by the server even if someone tries. |

Safety rules: nobody can change their own role, disable or delete themselves, and there is
always at least one active super admin.

### Inviting someone

1. Click your **initials** (top right) → **Settings** → **Users** → **+ Invite someone**.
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
      agreement.py         the purchase agreement PDF
      trends.py            top movers and best sellers (Overview)
      accounts.py          roles, invites, password links, reset requests
      email.py             sending email
      ratelimit.py         login / reset limits
      logo.py              the uploaded logo
      skus.py              which SKUs are shown
    templates/           the page designs (HTML); templates/email/ = the emails;
                         _icons.html = the icons (Lucide); agreement.html = the purchase agreement
    static/picker.js     the SKU picker with pictures and search
  worker/
    main.py              the timetable (which job runs when)
    jobs.py              the jobs: sync_listings, sync_inventory, sync_sales, backfill_sales
  migrations/          step-by-step database changes (Alembic), numbered 0001, 0002, …
  scripts/
    create_user.py       create a login or reset a password from the command line
    set_role.py          change someone's role from the command line
    backup.sh            the nightly database backup
  tests/               automatic checks (run with pytest)
  docs/GUIDE.md        this guide
  docker-compose.yml   defines the four services
  Dockerfile           how the web and worker programs are built
  Caddyfile            HTTPS settings
  .env.example         list of every setting, with no real values
  PLAN.md              the full technical plan
  CHANGELOG.md         what changed in each version
  README.md            quick start and everyday commands
```

### On the server

| What | Where |
|---|---|
| The app (a copy of the repository) | `/opt/homiely-insights` |
| Secret settings (passwords, Amazon keys) | `/opt/homiely-insights/.env` (never in git) |
| Database files | Docker volume `homiely-insights_pgdata` |
| Uploaded logo | Docker volume `homiely-insights_uploads` (inside the web container at `/data/uploads`) |
| HTTPS certificates | Docker volumes `homiely-insights_caddy_data` and `_caddy_config` |
| Database backups | `/opt/backups/insights_YYYY-MM-DD_HHMM.sql.gz` (one a night at 03:00, kept 14 days) |
| Backup log | `/var/log/homiely-backup.log` |

Docker volumes survive restarts, rebuilds and updates. They're only removed if someone runs
`docker compose down -v` (**never do that**: the `-v` deletes the database).

---

## 6. Runbook: how to do common jobs

**Before any of these**, connect to the server and go to the app folder:

```
ssh root@inventory.homiely.com
cd /opt/homiely-insights
```

(Use your usual login if it isn't `root`. The exact SSH command is also shown in Hostinger
hPanel → VPS → your server → Overview.)

### Deploy an update

The server normally runs the `main` branch (the released version).

```
git checkout main
git pull
docker compose build
docker compose run --rm web alembic upgrade head
docker compose up -d
```

These commands:

1. make sure you're on the released version;
2. download the latest code;
3. build the new version (a few minutes when the app's software changes, for example the
   first time after PDF agreements were added);
4. apply any database changes, **before** the new version starts (so the worker's first sync
   never meets an old database);
5. restart whatever changed (the site may blip briefly).

Step 4 is always safe to run; if there's nothing to do, it does nothing.

### Run database migrations on their own

```
docker compose exec web alembic upgrade head
```

To see which version the database is at: `docker compose exec web alembic current`.

### Run the tests

```
docker compose build web
docker compose run --rm web pytest -q 2>&1 | tail -30
```

The first line rebuilds the app with the latest code; the tests run inside it, so after a
`git pull` they'd otherwise test the old code. The tests use a throwaway database and
never send email, so they're always safe. The last
line should say `N passed`. If anything says `failed`, don't release; send the output to
your developer.

### Run a sync now (instead of waiting)

| What | Command |
|---|---|
| Listings (incl. FBA / FBM tags), parents and images (a few minutes) | `docker compose exec worker python -m worker.jobs sync_listings` |
| Stock (then checks FBA shipments with Amazon) | `docker compose exec worker python -m worker.jobs sync_inventory` |
| Just the FBA shipment check | `docker compose exec worker python -m worker.jobs sync_inbound` |
| Just the Amazon shipments panel (Overview) | `docker compose exec worker python -m worker.jobs sync_fba_shipments` |
| Last 3 days of sales | `docker compose exec worker python -m worker.jobs sync_sales` |

Each one prints what it did, and the result also shows in Settings → Amazon sync.

### Load sales history (backfill)

Loads past sales, going back **up to 5 years** (more history = better seasonal forecasts).
Normally done once, after first setup, or if sales history ever needs rebuilding. It works
backwards a month at a time, newest first, and stops by itself when Amazon won't give older
data or after 6 months in a row with no orders. Amazon only allows about one report a minute,
so 5 years takes **1–2 hours** (less if your history is shorter). Don't start it around 06:00,
when the daily sales sync runs.

```
nohup docker compose exec -T worker python -m worker.jobs backfill_sales 5 > ~/backfill.log 2>&1 &
tail -f ~/backfill.log
```

The first line starts it in the background, so it keeps going even if you close the window
(the `5` is the number of years; `1` loads just a year). The second shows its progress; press
**Ctrl+C** to stop watching (the backfill carries on). Near the end it prints **"Sales history
now starts on <date>"**: that's how far back Amazon's data actually reached. The same date is
shown in Settings → Amazon sync. It's safe to run again: it replaces the days it covers.

### Check the logs

```
docker compose ps
docker compose logs --tail=100 worker
docker compose logs --tail=100 web
docker compose logs --tail=100 caddy
docker compose logs --tail=100 db
```

`docker compose ps` lists the four services; each should say `running` or `Up`. Then pick the
log of the service you're interested in:
- **worker**: Amazon syncs;
- **web**: website errors, email problems;
- **caddy**: HTTPS or certificate problems;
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
/opt/homiely-insights/scripts/backup.sh
ls -lh /opt/backups
```

### Restore a backup

This **replaces everything in the database** with the backup's contents. Anything changed
since that backup is lost.

1. Take a fresh backup first, just in case: `/opt/homiely-insights/scripts/backup.sh`
2. List the backups and pick one: `ls -lh /opt/backups`
3. Stop the website and worker so nothing writes while you restore:
   ```
   docker compose stop web worker
   ```
4. Empty the database:
   ```
   docker compose exec -T db psql -U homiely -d postgres -c "DROP DATABASE insights;" -c "CREATE DATABASE insights OWNER homiely;"
   ```
5. Load the backup (put your chosen file name in):
   ```
   gunzip -c /opt/backups/insights_2026-10-05_0300.sql.gz | docker compose exec -T db psql -U homiely -d insights
   ```
6. Start everything again and bring the database up to the current version:
   ```
   docker compose start web worker
   docker compose exec web alembic upgrade head
   ```

### When the Amazon sync fails

1. Look at **Settings → Amazon sync**. The error message is shown under the failed run.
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
5. Check Settings → Amazon sync shows **success**.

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

All settings live in `/opt/homiely-insights/.env` on the server. **It holds secrets: never
put it in git, email it, or paste it into chats.** `.env.example` in the repository lists
every setting with no real values. After changing `.env`, run `docker compose up -d`.

| Setting | What it is |
|---|---|
| `POSTGRES_PASSWORD` | Password for the database. Set once; **don't change it** on the live server (the existing database uses it). |
| `DATABASE_URL` | How the app finds the database. Leave as `postgresql+psycopg://homiely:${POSTGRES_PASSWORD}@db:5432/insights`. |
| `SP_CLIENT_ID` | Amazon SP-API app "Client identifier" (from Seller Central → Develop Apps). |
| `SP_CLIENT_SECRET` | Amazon SP-API app "Client secret". Expires periodically and must be rotated. |
| `SP_REFRESH_TOKEN` | Amazon refresh token from authorising your app on your seller account. Covers UK and FR. |
| `SESSION_SECRET` | Long random text that protects login cookies. Make one with `openssl rand -hex 32`. Changing it logs everyone out. |
| `APP_DOMAIN` | The website's address without `https://`: `inventory.homiely.com`. Caddy gets the HTTPS certificate for it. |
| `TIMEZONE` | `Europe/London`. Decides what counts as "a day" for sales and when the timetable runs. |
| `ENABLED_MARKETPLACES` | Which Amazon marketplaces to sync and show: `UK` for now; `UK,FR` turns France on. |
| `SMTP_HOST` | Your mail server, e.g. `smtp.hostinger.com`. Leave blank to switch email off (links are then shown on screen). |
| `SMTP_PORT` | `465` for Hostinger (secure connection); `587` for most others. |
| `SMTP_USER` | The full mailbox address the app logs in as, e.g. `contact@homiely.com`. |
| `SMTP_PASSWORD` | That mailbox's password (not your Hostinger account password). |
| `SMTP_FROM` | What people see in "From", e.g. `Homiely <contact@homiely.com>`. The address must match `SMTP_USER`. |
| `APP_BASE_URL` | The full address used in email links: `https://inventory.homiely.com`. |
| `LEAD_TIME_DAYS` | Optional, default `60`. Days from ordering to stock arriving at Amazon: SKUs with fewer days of stock than this are red, and "order by" is this many days before the run-out date. |
| `TARGET_COVER_DAYS` | Optional, default `90`. SKUs with fewer days of stock than this are orange; a suggested order covers this many days after it arrives. |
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

### Two branches

- **`main`**: the released, stable version. The live server runs this.
- **`dev`**: work in progress. New changes go here first.

Changes are made on `dev`, tested (including on the server when needed), and only then
merged into `main` as a **release**.

### Versions and tags

Each release gets a version number like **v0.2.0**, recorded as a git **tag** and described in
**CHANGELOG.md**. While work is in progress, CHANGELOG.md has a section marked
"(unreleased)"; at release time it gets the date.

- The middle number goes up for a new milestone (v0.2.0 → v0.3.0).
- The last number goes up for a small fix to a release (v0.2.0 → v0.2.1).

### How to release

On the developer's computer:

1. Make sure all tests pass on `dev`.
2. In CHANGELOG.md, change "(unreleased)" to the date, e.g. `## v0.3.0 (2026-11-01)`, and
   commit it on `dev`.
3. Merge and tag:
   ```
   git checkout main
   git pull
   git merge --no-ff dev -m "Release v0.3.0"
   git tag -a v0.3.0 -m "v0.3.0: short description"
   git push origin main v0.3.0
   git checkout dev
   git merge --ff-only main
   git push
   ```
   These lines:
   1. switch to `main`, update it and merge `dev` into it;
   2. tag the release and push both to GitHub;
   3. bring `dev` level with `main`, ready for the next changes.
4. On the server, follow "Deploy an update" in the runbook.

### Where things are written down

- **PLAN.md**: the full technical plan (data model, sync rules, forecast maths, screens).
- **CHANGELOG.md**: what changed in each version.
- **README.md**: quick start and everyday commands.
- **docs/GUIDE.md**: this guide.
