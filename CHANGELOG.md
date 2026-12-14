# Changelog

## v0.9.4 (14 December 2026)

- **Reports → Expenses (new, super admins only).** Tabs for Overview, Subscriptions & memberships,
  Purchases (with receipts), Contractors (with payments and invoices), Loans (repayments,
  outstanding, internal notes), Credit cards (last 4 digits only, business or personal, limit,
  promotion with a warning 60 days before it ends) and Departments. Each tab has its own view and
  edit permissions; nothing is deleted (archive and restore); every change is logged. Migration 0097.
  **Export**: any tabs at once for chosen dates and columns (remembered), CSV or PDF, with receipts
  and invoices; download, or **email to an accountant** (internal notes are never emailed); logged.
  **HR Management → Departments** (moved from Expenses; employees' Department picks from the same
  list) and **HR Management → Accountants**. Dev copies of production leave Expenses out.
  Migration 0098. **Claude connector for Expenses** ("Homiely Expenses", separate from Carrier
  claims, at /connectors/expenses/mcp): a super admin allows it; it lists, reads, adds and corrects
  expenses, records contractor payments and loan repayments, and gives monthly totals, within the
  approver's permissions; no delete, archive, export or email. Migration 0099. **Settings → Claude
  connectors** shows both connectors (Carrier claims and Expenses) side by side: the name to use in
  Claude, the address with a Copy button, and the approvals with Revoke. **Export emails to
  accountants can go from the company's Gmail** (EXPENSES_SMTP_* with a Google app password; the
  default under "Send from" when set); every other email still goes from the usual address.
  Export's period box is smaller, with **Default columns / Every column** beside it; the page
  always opens on the default columns (no longer remembered; migration 0100 drops their table);
  in the Email box, Send from comes before Accountant.

- **Reports → Amazon → Lost & Damaged (new).** Units Amazon lost or damaged in its warehouses,
  found again, reimbursed, and **still owed**, with the date to claim by (60 days) and which to
  claim now; by reason, by SKU and every reimbursement, each as CSV. A new daily sync
  (`sync_lost_damaged`, 06:40, with a Sync now button) reads Amazon's inventory ledger
  adjustments and reimbursements report (18 months the first time). Migration 0101.
- **Reports → Amazon → Returns & Quality (new).** Return rate by product against sales and the
  period before, whether returns point at the product, the customer or the delivery, condition
  when returned, the last 12 months, products to check (high rate, product complaints, rising) and
  the customers' comments; Export CSV. From the returns and sales already synced.
- **CI runs the tests in 8 parts** (was 6), about 200 each; past that the run warns to add one.
- **Overview: every tile has its own ⓘ** saying what it counts, for which channel, period and basis
  (Amazon UK, Amazon France, eBay UK, All channels, Stock, Amazon shipments, Amazon UK listings and
  Compliance). Expenses → Export's button says **Send email**. The release checklist shows landed
  costs in the order's own currency (£ for GBP orders; it printed $ for all).

- **Overview redesigned as a compact dashboard.** At the top, sales for Amazon UK, Amazon France,
  eBay and all channels (30 days, ▲ / ▼ against the 30 before, a small daily line); then one row
  for stock (FBA: order now / soon / healthy), Amazon shipments, Amazon UK listings and
  compliance. **Compliance** checks (deposit and balance paid dates, tracking and ETAs on
  shipments, Amazon FBA tracking, product costs, barcodes, listings, syncs, company details) with
  what fails and a link to fix it. **Stock** in Action needed is FBA SKUs only. **Top movers** now
  has Amazon France too, three side by side. The big sales trend chart is gone.

- **Products → Master products: a small dot by each product says whether it shows in Stock**
  (green: visible in Stock, red: not; hover for the words). **Overview's stock grid now follows the
  product's "Show in Stock"**: a product unticked there no longer appears on Overview (before, an
  SKU ticked on its own still showed). An SKU not linked to a product keeps its own tick.

- **Amazon reports → Sales & Traffic and Listing Health are built**, both full width.
  **Sales & Traffic**: Amazon's Business Reports figures for 7, 30 or 90 days against the days
  before: sessions, page views, units, sales, conversion, Buy Box and sales per session; a daily
  chart; "Needs attention" (Buy Box lost, conversion or traffic down, low conversion, traffic up);
  and every product family with its variations. **Listing Health**: each listing's status from
  Amazon (buyable or not, errors, warnings and Amazon's messages), a content score (title, bullet
  points, images, description, search terms), "Fix first" in order of urgency, and every listing
  with its selling figures, filters and the details. New daily syncs at 05:50 and 06:20, with Sync
  now on Connected accounts. Migration 0095. Each problem says **why** (Amazon's message, the
  stock at Amazon, the offer) and **what to do**, with a link to the SKU in Seller Central; every
  listing shows Amazon's message and the step instead of "1 err". **Suggest with Claude** on a
  listing: a better title, bullet points, search terms, description and fixes from the listing as
  it is on Amazon now (copy into Seller Central; nothing is changed on Amazon), with its own $10 a
  month cap (LISTING_AI_MONTHLY_BUDGET_USD). Migration 0096.

- **Support → eBay: after Approve and send, the suggested reply box goes.** The reply sent is in the
  conversation (green), and the box says when it went; a new suggestion comes when the buyer
  answers.
- **Support → eBay Tracking box: Tracking status is just the status** (for example "Delivered"). The
  small date next to it was when the app last read it, not when the parcel was delivered (eBay
  doesn't give a delivery date; Track on Evri shows it).
- **Amazon reports: TACoS is now ad spend ÷ every order placed in the period** (ads and organic,
  excluding VAT), the same sales as Seller Central's Sales dashboard, on the Advertising tab and in
  Profit & Loss. It was ÷ the revenue Amazon had posted so far, which lags the orders, so TACoS
  looked too high (for example 22.1% instead of about 15%). Each SKU's TACoS uses its own orders.
- **Amazon reports → Ranking (new tab, between Search & Brand and Returns & Quality).** Each
  product's Amazon Best Sellers Rank: its best sub-category rank large (e.g. #12 in Bread Proofing
  Baskets) and the main category's smaller, each linked to Amazon's best-sellers list; one row per
  product family (variations collapsed underneath, units of all of them together); the rank 10
  and 20 days, 1, 3 and 6 months and a year ago with the places gained or lost; best rank, a 30-day
  trend line, units sold in 7 days; cards for top 10 / top 100, climbing, falling and the biggest
  movers; and "why it moved" hints (out of stock, ad spend, price, units sold). New daily sync at
  06:50, with Sync now on Connected accounts; Amazon gives only today's rank, so the history builds
  from the first read. Own permission (admins by default). Migration 0094.
- **Support → eBay: opening a conversation keeps the list where it was scrolled** instead of jumping
  back to the top.
- **Info (ⓘ) pop-ups stay on the screen** near its edges. **Search & Brand** says when no ad search
  terms are loaded yet instead of showing £0.00.
- **Roles & permissions: each Amazon report has its own permission** (Profit & Loss with Product
  costs, Sales & Traffic, Inventory Health, Lost & Damaged, Advertising, Search & Brand, Returns &
  Quality, Listing Health), so a role can be given just the reports it needs. Admins have them all
  by default; inventory managers now have Inventory Health. Reports and its tabs show only the
  reports someone may see. eBay reports keep their own permission.
- **Amazon sales: the first sales sync of each day re-reads the last 29 days** (the others still 3),
  so an order cancelled more than 3 days after it was placed drops out too. Order and sales totals
  now match Seller Central's Sales dashboard (November showed 881 order items against Amazon's 876).
- **Advertising: Orders and Units are now "Ad orders" and "Ad units"**, with new **Total sales** and
  **Total orders** cards (ads and organic) and a Total orders column in every table.
- **Amazon reports → Inventory Health is built.** From Amazon's daily inventory health and
  stranded reports: stock value at Amazon, sell-through, weeks of cover, stock ageing towards and
  past the 181-day aged-inventory surcharge, Amazon's storage and surcharge estimates, low stock
  (the low-inventory-level fee), excess, stranded and unfulfillable stock; a "What to do now" list
  (for example "send from the storage unit"), stock by age, storage charged by month, and a table
  by SKU. New daily sync at 06:10, with Sync now on Connected accounts. Migration 0092.
- **Amazon reports → Search & Brand is built.** From Amazon Brand Analytics (Search Query Performance
  and Search Catalog Performance, by week): your impression, click, basket and purchase share of the
  searches that show your products, your click rate and conversion against the market's, lists of
  opportunities, leaks ("seen, not clicked", "clicked, not bought") and strongholds, the top search
  queries and each product's search funnel. With Amazon Ads: search terms that cost money without
  orders, and ones to target as exact keywords (the Amazon Ads sync now also loads the Sponsored
  Products search term report). New daily sync at 05:30, with Sync now on Connected accounts.
  Migration 0093. The Top search queries table shows the 200 most searched (every query at once
  made the page freeze); its search box looks through all of them.
- **Amazon reports: Inventory Health, Lost & Damaged and Search & Brand use the whole screen width**, like Profit &
  Loss and Advertising.

## v0.9.3 (9 December 2026)

- **The Claude connector for Carrier claims:** Claude (claude.ai → Connectors → Add custom
  connector, address `https://insights.homiely.com/mcp`) can list, read, add and update carrier
  claims, never delete them. A super admin allows it on a page in the app; **Settings → Claude
  connector** shows it with **Revoke**. A second claim for the same tracking number and carrier
  returns the existing one; every change is in the claim's history as "Claude connector". Notes
  with an email address, a UK phone number or a UK postcode are now refused, on the claim form
  too. Migration 0091.
- **Support → eBay: tracking status and sending replies.** The Tracking box has a **Tracking
  status** (Delivered, In transit…) from eBay's own tracking of the parcel on each item not
  received inquiry and case, read at every check (free, through the eBay connection; a message
  about the same order shows it too), and **Payment status** (was "Status"); eBay's own state of the case or inquiry (Open, Waiting
  seller response…) is its own row, **Case on eBay** / **Inquiry on eBay**, no longer after the payment. **Settings → Support
  autonomy** (the owner only) sets each case type's level: 0 suggest only, 1 **Approve and send**
  (sends the reply on the inquiry or in eBay Messages, edits with a reason), 2 sends by itself, for
  "not received, tracking shows delivered" only and only when every safety check passes. Never
  more than one reply to a buyer in 2 hours, at most 10 automatic replies a day, no refunds;
  escalated cases stay on eBay's case page (eBay has no call to answer them). Sending works only
  where `SUPPORT_ALLOW_WRITES=true` (production). Migration 0090.
- **Amazon Profit & Loss is always excluding VAT:** the VAT switch is gone. VAT is neither profit
  nor cost (the VAT buyers pay is paid over, the VAT on Amazon's fees, UK ads and product imports
  is reclaimed), so every card, column, the Breakdown and the CSV / Excel exports are excluding VAT,
  and say so. Every ⓘ says how its VAT is treated and where Amazon charges it; Revenue's ⓘ also
  gives what buyers paid including VAT. The payouts reconciliation stays including VAT (Amazon's
  payout is), and its ⓘ says why. Advertising's TACoS now uses sales excluding VAT too, so it
  matches Profit & Loss's.
- **Sync now is never stuck after a restart:** when the worker starts, every sync still marked
  running (scheduled ones too, not only Sync now) was cut off by the restart, so it's marked
  "Interrupted (the worker restarted)" at once. Before, a scheduled sync cut off by a deploy kept
  the Sync now buttons grey for up to 3 hours.
- **A refused Anthropic key stops the check:** at the first 401 or 403 from Anthropic, Support →
  eBay asks for no more suggestions in that check (it used to try every waiting conversation),
  and says in red under the heading and in Connected accounts → Support AI that the key was
  refused and must be replaced. The next check tries once more, so a replaced key works by itself.
  The carriers' claim emails stop the same way.
- **The production deploy refuses a database release without its "before" checks** (the
  snapshot and table fingerprints the runbook takes just before deploying, in
  `/opt/backups/release-<tag>`, from the last 3 hours). `--skip-before-checks` to go ahead anyway.

## v0.9.2 (9 December 2026)

- **eBay support: the search filters as you type** (Cases, Customer messages, eBay notifications),
  in the page with no reload, so it never waits on the server. It searches the same things as
  before (username, item, SKU, references, the messages' text); Enter doesn't reload; the search is
  kept when a conversation is opened.
- **eBay support checks every 30 minutes on production**, 07:00 to 21:00 (07:05, 07:35 … 20:35, with
  `SUPPORT_EBAY_SCHEDULED=true`; it was every 2 hours, 08:00-20:00). Dev only when Check now is
  pressed. The schedule in force is written under the Support → eBay heading and in Connected
  accounts → Support AI. The carriers' claim emails stay every 2 hours (`SUPPORT_CHECK_HOURS`).
- **eBay support: tracking for message conversations.** A conversation about a listing finds its
  order (the listing's recent orders asked from eBay in one call; the buyer's username only
  compared, never kept) and the order's tracking. A **Tracking** box on the right shows the courier,
  tracking number, sent date, order and status, with **Track on …**; the assistant names the courier
  and tracking number in its reply instead of "[courier]". Orders are matched from eBay's own order
  list (last 120 days, read in one go at each check), so every conversation is tried at every
  check. The box also shows our carrier claim for the parcel (status, See the claim), and the
  assistant says when we've already claimed. The header shows only the item's title and SKU; the
  listing and the order (linked to eBay) sit in the Tracking box.
- **eBay support: replies fit what has happened.** The assistant is told the order's eBay status
  (for example fully refunded or cancelled) in conversations and in cases. When the money is
  already back it apologises and kindly confirms the refund, and never promises to check or come
  back about something already settled. Suggested replies have no blank lines and end with
  "Kind regards," and "Homiely" on the next line. Open conversations are suggested again once
  under the new rules, and again whenever the order's status changes.
- **Carrier claims keep up by themselves** (migration 0089): the carriers' emails (Evri, Royal Mail,
  Yodel) are read from the claims mailbox, read-only (production, every 2 hours, once
  SUPPORT_CLAIMS_MAIL_* are set; or Check carrier emails). Only emails naming one of our open claims
  are read further; personal details are taken out before the assistant sees them; nothing of the
  email is kept. Each claim gets its status, **From the carrier** (latest update) and **Answer due**
  (the follow-up the day after); paid or rejected waits for **Confirm**. Each open claim's page has
  a follow-up email ready to copy and **I've chased them** (next follow-up in 7 days); a new claim
  gets a follow-up 14 days after it's made.
- **Carrier claims easier to read:** full width with the columns lined up; the follow-up date says
  **Due today** or **N days overdue** under it (red means it's time to chase the carrier, with an
  ⓘ); **Late delivery by the carrier** (a late dispatch by us can't be claimed); each row's link
  is a small **See details**, so it isn't read as the claim being open.
- **eBay customer messages sorted by what they need** (migration 0088): the assistant gives each a
  priority, so the list shows **Needs reply** (**Urgent** in red for problems), **No action needed**
  (thank-yous, FYIs: Done by themselves after 7 days without a new message) and **Waiting for
  buyer**; filters with counts, a search box (username, item, message text) and a sort (most
  urgent, newest, oldest first). The tab count is only what needs a reply; eBay notifications
  never need one (Unread / Read). Every conversation where the buyer wrote last gets a suggested
  reply (the playbook now drafts one for delivered-to-the-wrong-address, listing complaints and
  other; a thank-you gets an optional one-liner); open conversations get one new suggestion under
  the new playbook. **Ask the assistant about a follow-up** where we wrote last (on request only).
  Clearer buttons with ⓘ: **Copy suggested reply** (greyed out when empty), **Done**,
  **Suggestion is wrong**; Decide is optional.
- **Advertising says which figures include VAT**, in each card's ⓘ and the ⓘ by the heading:
  spend and CPC excluding VAT, ad sales including VAT, as Amazon reports them (no switch, so ACoS
  and ROAS match Seller Central). TACoS is now measured against sales including VAT, like ad sales.
- **Advertising tables line up**: the same column widths in every table (SKU names cut short, in
  full on hover).
- **Profit & Loss says when Amazon Ads doesn't reach back to the period**: ad spend then comes from
  the ad charges in Amazon's payouts (which may be none, showing 0); the note gives the first day
  Amazon Ads has and points to Sync now.
- **Advertising: TACoS in every table.** By ad type and by campaign: spend ÷ all the account's
  sales (the ad types add up to the TACoS card); by SKU: the SKU's spend ÷ its own sales, organic
  ones too.
- **Amazon Ads on dev loads 35 days** (was 21), and a dev copy with fewer is filled back once at the
  next sync, so "last 30 days" can be compared with Seller Central. Production is unchanged.
- **eBay messages in Support** (step 3b; migration 0087): **Customer messages** and **eBay
  notifications** fill from eBay's Message API, read-only, every check (Check now; every 2 hours on
  production). Chat style: the buyer on the left, us on the right, photos shown in the message
  (tap for full size). eBay's notices show as eBay designed them, in a sandboxed frame. A buyer's
  new message needs an answer and gets a suggestion; our reply last waits for the buyer; eBay
  notices need a look while unread. Needs eBay's `commerce.message` permission: **reconnect eBay**
  (Connected accounts → eBay) once on each copy. Buyer data (messages, the buyer's eBay name) is
  kept 90 days at most and forgotten when eBay's account deletion notification names the buyer; a
  copy of production for dev leaves it out. The eBay keyset was switched to account deletion
  notifications on 9 December 2026.
- **Connected accounts → eBay → eBay syncs**: every eBay call in one table (last run, how long it
  took, result, rows, last success), with Support's message reading shown as not switched on yet.
- **eBay customer support, message style**: full width; the tabs are kinds of conversation
  (**Cases**, **Customer messages**, **eBay notifications**), each the last 90 days with its count
  in a green circle; Action needed / Waiting for buyer / Done is a badge on each row. The case reads like a chat,
  oldest first: eBay's events centred in grey, the team's decisions as yellow "only our team sees
  this" notes; buyers' messages will be on the left and ours on the right. Customer messages and
  eBay notifications fill once message reading is switched on (after the eBay keyset switch).
- **Fix: Reset on Notifications** (password reset requests) opened "Page not found": the button
  still pointed at the old Settings address; it now goes to Access, where users are managed.
- **Connected accounts** (account menu, super admins): every outside account in one place, a tab
  each. **eBay**: the connection, Reconnect / Disconnect, label, Sync buttons, API limits, history.
  **Amazon**: Seller Central's syncs (schedule, last run, last success, **Sync now**) and their
  history, then Amazon Ads (Connect, profiles, Sync now, history). **Support AI**: key, model, this
  month's spend against the cap, the case checks, the eBay deletion endpoint. **Other**: the
  server's settings (never a secret), the background jobs, today's exchange rate, and Backups.
  Products → eBay products and Reports → Amazon → Advertising now just say whether it's connected,
  with a link; Settings loses Backups and Amazon sync (old links go to the new place), and
  Shipments → Amazon shipments its sync button.
- **Sync now on production too:** the Amazon syncs can be asked for in between the schedule, with
  the same rules as dev (one at a time, each at most every 10 minutes; the worker runs them on the
  scheduled jobs' single thread, so they never overlap).

- **Profit & Loss tidied:** the filters and the VAT switch on one line (two a row on a phone);
  ten compact cards with the comparison arrows explained (green better, red worse, against the
  previous period of the same length); every figure from the chosen period only; the revenue and
  net profit chart removed; the summary above the table now equals the cards (account-level costs
  included, with a note); the Breakdown shows its dates; exports sit by the table.
- **TACoS** (ad spend ÷ all sales, organic too): a card and a column on Profit & Loss, and a card
  next to ACoS on Advertising.
- **Amazon payouts reconciliation** is its own section at the bottom ("by payout period, not the
  period above"); a payout that doesn't match explains why (ⓘ) and where: by kind, and the orders
  paid in another period.
- **Ads in Profit & Loss:** Sponsored Display was already counted; the Breakdown now names
  Sponsored Products, Brands and Display apart, and the labels no longer say "Sponsored Products"
  for all ads.
- **Advertising** uses the whole screen width, with its filters (custom dates too) on one line.
- **Phones:** the seven main tabs no longer overlap: below large screens they fold into the menu.
  The eBay support inbox works like a chat app: the list of cases fills the screen (two short
  lines each), and a case opens on its own with "← All cases".

- **The address is now insights.homiely.com** (dev: dev.insights.homiely.com), switched on the
  server on 8 December 2026 (docs/RENAME-insights.md). The old addresses were retired, not
  redirected (the owner's choice), so old links to inventory.homiely.com no longer work.
  Defaults, example settings and the guide use the new name.

## v0.9.1 (8 December 2026)

- **Amazon Ads: Sponsored Brands and Sponsored Display are loaded on production too.** Amazon may
  keep only about 60 days of them, so on production's first sync (90 days) it refused the oldest
  part, and the sync then asked for none of them at all, silently (dev's first sync is 21 days, so
  it never showed). Now a refused part starting more than 59 days back is skipped and the newer
  parts are still asked for; a profile whose Brands / Display were never loaded by a first sync
  (only by daily 14-day syncs, or not at all) goes back that far on its next sync, so production
  fills in from about mid-October on its own. Profit & Loss then has Sponsored Display's spend.

## v0.9.0 (8 December 2026)

- **Server tests run in 6 parts** (scripts/test.sh), one container each in turn: the whole suite in one
  process outgrew dev's memory cap. The tests never use the server's own keys and switches.

- **Amazon Ads: reports are collected when Amazon has made them.** Amazon can take hours, so a sync
  asks for the reports (remembered in amazon_ads_reports, migration 0086), waits about 3 minutes,
  and a new **collect_amazon_ads** job (every 15 minutes, every copy; it only calls Amazon when some
  are waiting) stores the rest once ready. Nothing is asked for twice; the card shows how many are
  being made, and History shows the collections. Amazon's "425 duplicate" (the same report already
  being made) uses the report Amazon names instead of failing.

- **Support: an inbox for eBay customer support, and the channel as the heading.** Three panes:
  the conversations (Action needed, Waiting for buyer, Done) on the left, the conversation (order,
  tracking, timeline, the reply box with the draft: Copy reply, Open on eBay) in the middle, the
  assistant's suggestion and Decide on the right; checks and set-up fold away below. Each Support
  page is headed by what was chosen in the Support menu (e.g. "eBay customer support", "Carrier
  claims") and the row of channel tabs is gone. Tracking is read through the eBay account each case
  came from.

- **Amazon Ads syncs are much quicker.** Every report is asked for at once and each is collected when
  Amazon has made it, so a sync takes about as long as the slowest report, not all of them in turn
  (each is logged as it arrives).
- **Sync history.** Under Amazon Ads' sync button and Support → eBay's Check now: the recent runs,
  scheduled or asked for (who and when), how long each took, the result, rows and any error; the page
  refreshes itself while one is queued or running.

- **A sync cut off by a deploy no longer blocks the Sync buttons for 3 hours.** When the worker
  starts, a manual sync it was running is marked "Interrupted (the worker restarted)" at once.

- **Amazon Ads: the first sync loads 90 days (was 60), in parts.** Enough for whole months in Profit &
  Loss (Amazon keeps about 95 days). Amazon allows 31 days a report at most, so
  a longer period is asked for in parts (the first sync failed with "range (59 days) must not exceed
  maximum range (31 days)"). On dev the first sync loads 3 weeks (its data is never released).

- **Support, step 3: the eBay queue at Level 0.** Support → eBay lists every open item not received
  inquiry and escalated case with its item, SKU, order and tracking (read from eBay's Fulfillment
  API once, never the address) and a suggestion from Claude: case type, summary, next step, draft
  reply (Copy reply), flagged for a person when it should be. Mark done, Reject (with why) or Start
  a carrier claim (filled in). **Check now** (manual queue, allowed on production too); on
  production also every 2 hours 08:00-20:00 when `SUPPORT_EBAY_SCHEDULED=true`. Cost kept low:
  only new or changed cases, one call each, at most 15 a check, the playbook cached, and a hard
  monthly cap in code (`SUPPORT_AI_MONTHLY_BUDGET_USD`, 20 by default; spend shown on the page).
  New settings `ANTHROPIC_API_KEY`, `SUPPORT_AI_MODEL`, `SUPPORT_AI_EFFORT`. The playbook moved to
  app/support/playbook.md. Migration 0085 (support_threads, support_proposals, support_reviews,
  support_ai_calls: no buyer data). New permission `support.review`. Requires `anthropic`.

- **Support, step 2: eBay account deletion notifications and the 90-day limit.** A public endpoint,
  `/api/support/ebay-deletion`, answers eBay's challenge (with `EBAY_DELETION_TOKEN`, new in
  `.env`) and acts on Marketplace Account Deletion notifications checked with eBay's signature
  (ECDSA, eBay's public key by key ID, cached; at most 30 key look-ups an hour): Support forgets
  that buyer in every table holding buyer data (app/support/privacy.py; none yet). Only counts per
  day are kept (migration 0084, support_ebay_deletion_days), shown on Support → eBay with the
  endpoint's address. A nightly **support_purge** job (every environment) removes buyer data
  older than 90 days. `SUPPORT_ALLOW_WRITES` is now a setting (false by default).

- **Support tab (new), step 1: Carrier claims.** A **Support** menu with each channel's customer
  support (eBay first, being set up at Level 0: suggest only, never send; Amazon, TikTok Shop,
  Website and Temu later) and **Carrier claims**: Evri, Royal Mail, Yodel and Other tabs, each
  claim with its tracking number (carrier tracking link), the order on any platform (linked),
  SKU, reason, status, the carrier's claim number, amounts claimed and paid, dates, a follow-up
  date (due ones first and counted per carrier) and a history of every change. Its own module
  (app/support) and its own schema, `support` (migration 0083: support_carrier_claims and
  support_carrier_claim_events); new permissions `support.view` and `support.claims` (inventory
  managers, admins, super admins). References only: no buyer personal data.

- **CI tests in parallel:** the suite runs in 4 parts on 4 machines at once (`TEST_SHARD`, whole
  files, about 319 tests each), each part over the machine's processors (pytest-xdist, `-n auto`).
  A final job, still named **tests**, passes only when every part did, so the production deploy's
  CI check is unchanged. Locally, `pytest -n 4 --dist loadfile` runs everything in about 5 minutes
  instead of 17.

- **Amazon shipments: a UK shipment no longer shows as France's.** Amazon UK and France share one
  seller account, and a plan filed under Amazon France (its marketplaceIds) can ship to a UK
  warehouse; the UK sync never lists that plan. Whichever sync finds a shipment now stores it under
  its destination country (GB: Amazon UK, FR: Amazon France), on the tab and the Overview panel
  (cached under its own marketplace); a wrongly stored row is put right by the next sync. The
  finished-shipment skip looks at every marketplace's stored rows. The **Created** column is now
  **Plan created**: Amazon's API dates only the plan, so Seller Central's own "Created" on the
  shipment summary can be a few days later. `fba_shipment_check` also shows the plan's dates and marketplaces,
  the shipment's dates and its destination.

- **Amazon shipments: FBA IDs open the shipment summary in Seller Central**
  (`/fba/inbound-shipment/summary/<FBA ID>`, on the tab and the Overview panel; was the Send to
  Amazon workflow page, which has no tracking), and the partnered-carrier link opens its
  **Carrier updates** tab (`…/tracking`) with each box's tracking number.

- **Amazon shipments: Amazon's partnered carrier is never "Missing tracking IDs".** With UPS
  booked through Amazon, Amazon keeps the tracking and the Fulfillment Inbound API gives none
  (`trackingDetails` is null; v0 getTransportDetails is retired): the chosen transportation
  option's `shippingSolution` is now read (migration 0082, `carrier_partnered`), such shipments
  link to Seller Central instead, on the tab and the Overview panel. Amazon's own v0 status is
  used when further along. Not Overdue once units are received, nor when marked as shipped after
  its delivery window (then expected 5 days after shipping). New read-only
  `scripts/fba_shipment_check.py FBA…`: what's stored and what Amazon says about one shipment.

- **Missing product costs, simpler:** every one carries 20% VAT; **incl. VAT 20%** is ticked to
  start with and only says whether the price typed includes it. Unticking takes the VAT off the
  figure in the box at once (£5.00 → £4.17), ticking puts it back. The newest typed cost wins: a
  Missing product cost dated after a Reports → Product costs entry is what later sales use (eBay
  reports and Profit & Loss). Saving refreshes Profit & Loss's cached figures (a same-day change
  was missed). New `scripts/clear_typed_costs.py SKU…`: removes a product's old typed costs
  (Reports → Product costs, eBay monthly ones, earlier Missing product costs) after YES.

- **A product with no order (e.g. a bundle) takes its VAT rate from its Missing product cost.**
  Costs typed including VAT on Profit & Loss or the eBay monthly report used the product's latest
  order's VAT rate; a bundle has no order, so "£7.60 incl. VAT" was kept as £7.60 with no VAT.
  Now, with 20% VAT ticked on its Missing product cost, it's kept as £6.33 + 20%.

- **Missing product costs: one price box and an "incl. VAT 20%" tick box** (ticked: the price
  includes VAT and is kept as price ÷ 1.20 with VAT 20%; unticked: no VAT). Saving no longer moves
  the row (fixed column widths). Inactive or draft products still sold or listed (Amazon, eBay)
  are listed too, with their status; before, only active ones were, so an inactive product sold
  on eBay appeared nowhere. New read-only `scripts/cost_explain.py SKU [YYYY-MM]`: where a
  product's cost comes from, and what an eBay sale uses.

- **Amazon shipments: route, our shipment, layout.** A **Route** column and filter: China → UK or
  UK → UK, from Amazon's ship-from country (country and town only; migration 0081 adds them to
  `amazon_fba_shipments`; finished shipments are read once more on the next sync to get them).
  **Our shipment** also shows a *likely* match (our number in Amazon's name, or the same SKUs and
  about the same units on an Amazon destination with no FBA ID yet), marked with a ?, never saved.
  The FBA ID is bold, the delivery window's two dates are one under the other, and the tab uses
  the full screen width (no sideways scrolling on a laptop). Fixed: the check that skips
  finished, unchanged shipments compared dates of different kinds and fell back to the old API.

- **Amazon Profit & Loss, tidied:** the revenue → net profit waterfall is gone (the trend chart
  now spans the page); the Profit & Loss tab uses the full screen width. **One payout** chooses
  any of the last 26 settlements or the current period (not paid out yet), and says when no money
  lines are held for those dates instead of showing only 0.00. The **Unit cost** pop-up lists the
  last 5 landed costs of stock sent to Private UK or Amazon UK (UK) or Amazon FR (France), each
  tagged with its destination.
- **Dev: sync buttons for Amazon settlements and Amazon shipments** (Settings → Sync, and on
  Shipments → Amazon shipments), since dev syncs only when asked.

- **Delivery time: 45 days by default** (one setting, `dates.DEFAULT_DELIVERY_DAYS`). A new
  shipment's ETA, and a DDP order's, is dispatch (or today) + 45 days until changed (was 60).
  Where no delivery date is entered, the agreements say so instead of waiting for one: the
  freight forwarder agreement "ETA for Amazon FR: within 45 days of dispatch", the DDP agreement
  "Within 45 days of dispatch", and the supplier EXW agreement with free delivery to our
  forwarder "within 45 days of the goods being ready". A date entered on the order or shipment
  still wins. Tests whose fixed ETAs have now passed use a date in the future.
- **Shipments: two tabs.** Overview is the Shipments page as before. **Amazon shipments** (new,
  read-only) lists every FBA inbound shipment Amazon has for us, UK and France: FBA shipment ID
  and name, marketplace, destination FC, status, created date, the delivery window chosen when
  it was created, shipped / expected arrival / receiving dates, carrier and tracking numbers (PRO
  and bill of lading for freight), cartons, units shipped vs received with each SKU, the issue
  pills as on the Overview (Missing tracking, Not shipped, Discrepancy, Overdue, Stalled), and our
  shipment (or DDP order) with that FBA ID. Filters: period (15 days to 6 months), status,
  marketplace, issue; search as you type (FBA ID, name, SKU, tracking number); sorting; an ⓘ on
  where it comes from, how often and what each pill means. Synced from the Fulfillment Inbound API
  (2024-03-20; v0 for the units received per SKU, and for everything if 2024-03-20 fails) at
  07:50 and 19:50 and at start-up, into its own tables (migration 0077); finished shipments
  aren't asked about again. Amazon's API gives no shipped or receiving dates: they're the day a
  sync first saw the status, or our own shipment's dates when it's linked.
- **Shipment notifications in the bell** (in-app only, nothing is emailed; checked daily at 08:05
  and when the worker starts, in every environment; each one is logged on the order and the
  shipment; migration 0078):
  - **Not arrived:** a shipment dispatched 30 days ago that isn't Delivered or Received:
    "SH-2026-xxx was dispatched 30 days ago and hasn't arrived. Check with the
    forwarder/supplier.", with a link, once per shipment, to super admins, inventory managers and
    the order's assignee.
  - **Freight paid, order still Ready for shipment:** saving a freight paid date on a shipment
    whose purchase order is Ready for shipment asks "Freight is paid for SH-xxx. Mark PO-xxx as
    Completed?" (the usual completion rules, with the balance paid date if it's missing). If it's
    skipped, super admins and inventory managers get a reminder 3 days after the freight paid
    date, then weekly until the order moves on.
- Tests: the worker's scheduled-job counts include the Amazon shipments sync.
- **Products → Product cost: Missing product costs** (at the bottom; migration 0079). Every active
  master product with no automatic (landed) cost, e.g. bundles: image, SKU, name, where it's sold
  (Amazon UK / FR, eBay) with its units in the last 30 days, and a unit cost box (GBP excluding
  VAT, with an optional VAT %), with the date it was set and who set it; saved in place. New
  permission **product_cost.manual_edit** (super admins by default; Access Management can change
  it). Each cost counts from the day it's set (the first one also covers earlier sales), so a
  later change doesn't alter past reports. Used only where no automatic cost exists: Amazon Profit
  & Loss (after Reports → Product costs and the landed costs; including VAT uses its own VAT %)
  and the eBay reports (after the Private UK landed costs and Reports → Product costs). When a
  product gets an automatic cost it leaves the list; that cost applies from its own date and the
  manual one stays for the sales before.
- **Overview: Best sellers lines up again.** Long product names (Amazon France's especially) pushed
  their row past its column, over the next one, on a computer and on a phone. Each column now
  keeps its width: a long name ends with "…" (the full name shows on hover) and the units stay on
  the right. The browser test now uses long names and checks every row stays in its column.
- **Amazon Profit & Loss overhaul.**
  - **Never hangs:** one pass over the money builds both VAT modes; each filter combination is
    kept for 10 minutes or until the data changes; the charts load after the page; the table
    shows 50 products a page. A year of UK and France data (about 97,000 money lines) builds in
    about 1.5 s (a test checks it).
  - **Including VAT / Excluding VAT** is a switch that changes every figure at once, without
    reloading. VAT is applied per marketplace, as checked against real settlements:
    - Amazon posts sales and refunds without VAT and the VAT as its own Tax line. Including VAT
      adds it back (UK). In France Amazon withholds that VAT again as the deemed supplier, so
      revenue is the same in both modes.
    - Amazon's fees are posted including UK VAT (invoiced from its UK branch for both
      marketplaces since August 2024): ÷ 1.20 when VAT-registered.
    - Ads have their VAT line added back including VAT (France: reverse charge).
    - Reimbursements are unchanged. Each Breakdown line says how. Docs: GUIDE.md, "VAT in Amazon
    Profit & Loss", with sources.
  - Settlements belong to the marketplace their lines name, not their currency. On dev, two
    euro settlements of a few cents for another marketplace had been shown as Amazon France's
    latest payout. The checks use the latest settlements that have orders in them.
  - The reconcile script (`scripts.pnl_reconcile`) also shows each settlement including and
    excluding VAT (both adding up to the payout), and VAT checks; the page shows the latest
    settlement in the mode chosen.
  - Charts: a fixed height, axes from 0, every waterfall step labelled, redrawn when the VAT
    switch changes.
  - The table fits the screen like the eBay report: it scrolls inside its own box, with a sticky
    header row and product column. It has a product group column and an ⓘ on every heading.
    You can sort by group, name, revenue, units, profit or ROI both ways (headings or a list),
    and search live. Slim summary boxes show the products matching the search.
  - Nine large KPI cards, each with an ⓘ (profit per unit stays in the table).
  - **ROI = net profit ÷ (COGS + ad spend)**.
  - **Product cost** for a sale: a Reports → Product costs one, else the landed cost (Products
    → Product cost) of stock that had arrived by the sale's day, else Missing product costs.
    The Unit cost box opens the last 5 landed costs in the VAT mode shown; super admins choose
    or type one, which is saved from the period's first day.
  - Ad spend Amazon charges for the whole account is shared over the SKUs by revenue and
    marked estimated (until Amazon Ads is connected).

- **Amazon Ads API (Amazon reports → Advertising), ready to switch on** (migration 0080, its own
  module and tables).
  - **Connect:** a super admin clicks Connect Amazon Ads (Login with Amazon, EU). The callback is
    https://inventory.homiely.com/amazon-ads/callback, or the dev address. The refresh token is
    kept encrypted with its own key (`AMAZON_ADS_TOKEN_KEY`).
  - **Profiles:** choose the UK and FR profiles.
  - **Syncs:** daily SP (by SKU), SB and SD (by campaign) reports at 09:20 on production; the
    Sync button on dev.
  - **The tab:** spend, ad sales, ACoS, ROAS, orders, units, impressions, clicks, CTR, CPC, by ad
    type, SKU and campaign. "Not connected" until set up.
  - **Profit & Loss:** once connected, each SKU's own ad spend replaces the estimate.
  - **Keys:** `AMAZON_ADS_CLIENT_ID`, `AMAZON_ADS_CLIENT_SECRET` and `AMAZON_ADS_TOKEN_KEY`
    (in .env.example).
  - **Permission:** `amazon_ads.manage` (super admins).

## v0.8.1 (18 November 2026)

- **eBay Monthly report: changes happen in place, nothing moves.** A product cost (typed, or one
  of its last five) and a postage change (Change on a price row) are saved in the background:
  only that product's row and the totals change. The page no longer reloads, jumps to the
  product or re-sorts the table, and the other rows stay open or closed as they were (the next
  visit shows the chosen sort). The columns keep their widths, with the price rows open or not,
  so a figure changing never shifts the table. Typing works out only that product and the
  totals, so a long month doesn't hold the typing up. Save report waits for a cost still being
  saved, so the saved copy includes it. After a save, switching VAT fetches fresh figures.
  Fixed too: after choosing one of the last five costs, typing a different amount in the same box
  is saved again.
- **eBay Monthly report: sorted by product group by default** (first in the Sort list); the other
  sorts are as before. Export and Save report follow the same default.

## v0.8.0 (18 November 2026)

- **Moving to a new server** (`docs/MIGRATION-NEW-SERVER.md`): production, dev and the edge
  proxy from 89.116.228.177 to 72.62.132.57, step by step, with a rehearsal, checks and a
  rollback. Two helpers, run from a copy on each server (whatever version it runs):
  `scripts/server_move.sh` lists what a server has and moves the secret files root-only
  (fingerprints, never contents), and `scripts/migration_check.py` proves the copy is complete
  (every table's rows and contents, and every uploaded file, as two fingerprints), that the keys
  open the HR and eBay data, and whether a sync is running.
- The HR backup passphrase file (`.hr-backup-passphrase`) is kept out of the app's Docker images.

Database: 0069 → 0076 (shipment drafts, eBay returns, role permissions, eBay report choices, old eBay saved
reports removed).

- **Fix: miscellaneous charges dropped on save.** A destination's misc charges switch sends a
  hidden "no" before the ticked "yes"; the server read only the first, so the charge was lost.
  They now count in the destination and shipment totals (shown on the shipment page), the order
  total, deposit and balance, the agreements, landed cost and Asana (the submit comment lists
  sample cost, VAT and misc charges; an edit that changes the order total comments the new total,
  deposit and balance).
- **Overview: best sellers** for Amazon UK, Amazon France and eBay in one card, three columns
  (top 5 by units, last 30 days, with pictures and a bar against the best seller; stacked on phones).
- **eBay monthly report:**
  - **Sorting:** a sort control (sales, units, profit each way, product group); the Units,
    Revenue and Net headers sort too. Price rows stay under their product.
  - **Expand all / Collapse all**, and an **"Updated: sales … · fees … · ads …"** line from the
    latest successful syncs.
  - **Profit % removed** (it always equalled Net %).
  - **Product costs:** the box opens the product's last five costs (excl. and incl. VAT, date,
    PO / shipment). A chosen or typed cost is for that month only and is logged. Typed amounts
    are in the VAT switch's mode, converted with the latest order's VAT rate.
  - **Default product cost:** the landed cost of the stock there on the sale date. A shipment
    counts from the day its stock arrived (Delivered / Received; DDP: delivered, else completed),
    never while in production or transit. The source is in the Breakdown.
  - **Fix:** DDP and UK orders that recorded VAT include it with "Including VAT". An order's VAT is shared
    between its products by value (20% of each one's own price), not by units.
  - **Use last month's postage** (with confirmation, logged).
  - **Old saved reports removed** (migration 0074): reports saved before this release held typed
    product costs that overrode the landed cost, often an excl.-VAT cost typed with Including VAT on.
  - **Save report:** a named, frozen snapshot that never changes the table. Saved reports open read-only
    laid out like the Monthly report (as wide, the same columns and figures), with a header of the period's totals:
    sales, refunds (eBay's own total for the month, as the eBay money summary), eBay costs, postage,
    product cost, net profit and margin. Refunds on master products not already out of the sales
    (partial refunds, refunds on earlier orders) are taken off the net profit. Saved reports open read-only, download as
    Excel / CSV, and super admins can delete them.
- **Product cost tab:** "All prices are excluding VAT." at the top.
- **Stock:** sort by product group.
- **Returns:**
  - **eBay returns tab** (Post-Order API, synced daily, or Sync Returns on Products → eBay):
    - period: this month, last month, 30 days, 3 or 6 months;
    - returns opened, items returned, refunds on returns, all eBay refunds (as in Reports → eBay:
      cancellations and partial refunds too) and charges deducted;
    - by product and reasons side by side, and the list below with a search that filters as you type.
    - **item not received cases** (those escalated to eBay too) and **cancellations** (by you, or
      at the buyer's request), synced with the returns and listed with them (0076);
    - **Reasons** gives each reason's count and refunds (returns' reasons, Item not received,
      Cancelled by you, Cancelled at the buyer's request) and Other refunds, the rest of eBay's
      refunds (e.g. partial refunds): together they make up All eBay refunds.
  - **No buyer details** (username, name, address, comments) are ever stored; the privacy tests
    cover returns.
  - **Amazon returns:** the filters sit at the top, and every section follows them.
- **Order page:** Open on Alibaba next to Open in Asana.
- **Shipments: Save for later (Draft).** Incomplete fields are allowed; drafts are listed with a
  Draft badge and count nowhere until created with the full checks.
- **Super admins:** may dispatch before an order's ready date, and may change the ready date
  (both logged).
- **Permissions:**
  - **Fix:** admins see the Amazon and eBay reports read-only. Product costs, postage, storage
    costs and saved reports are super admins' (hidden and refused on the server).
  - **Products:** admins see Master products (and add products) by default. Amazon products and eBay
    products are permissions of their own (super admins by default), and linking listings is super
    admins' (0075).
  - **Save eBay reports** is a permission of its own (admins have it by default; untick it to remove).
  - **Editable roles:** super admins edit each role's permissions in Access Management →
    Roles & permissions. Changes are stored, take effect at once and are logged, with Reset to
    defaults per role. The Super admin role always has everything, and nobody can be locked out
    of Access Management.
- The Docker image takes Debian's security updates (zlib) when it's built.

## v0.7.3 (24 October 2026)

Hotfix from v0.7.2 (eBay only; no database change, still 0069).

- **Fix: eBay fees (Finances API) refused with eBay error 215001.** eBay requires a digital
  signature on UK and EU sellers' Finances API calls. The app now makes a signing key once with
  eBay's Key Management API (Ed25519; kept encrypted with the seller's tokens, and kept across a
  reconnect) and signs each fees request (`x-ebay-signature-key`, `Signature-Input`, `Signature`).
  Sales, listings and ads aren't signed (eBay doesn't ask). A 215xxx error now reads "eBay refused
  the digital signature…", not "Missing permission".
- **Fix: Check API limits failed with HTTP 410**: eBay has retired GetAPIAccessRules. It now asks
  eBay's Developer Analytics API (getRateLimits, read-only, an application token): each call's
  limit, use, calls left and reset time, GetMyeBaySelling first.

## v0.7.2 (24 October 2026)

Hotfix from v0.7.1 (eBay only; no database change, still 0069).

- **Fix: one refused eBay permission marked the whole connection "Token Expired / Reconnect
  Required"**, which stopped scheduled sales too. A refusal (HTTP 403) from the Finances API (fees)
  or the Marketing API (ads) now stops only that feature: the run says "Missing permission:
  sell.finances" (or sell.marketing) with eBay's error id, the connection stays connected, and
  sales and listings carry on. A 401 gets a new access token once. Only a refresh token eBay
  refuses (expired or revoked) sets "Reconnect required". An account marked by the old rule is
  connected again by the next eBay schedule if eBay still accepts its refresh token.
- **Reconnect asks eBay for a fresh sign-in** (`prompt=login`), so eBay shows its consent page
  for permissions not granted yet. It asks for every scope (orders and inventory read-only,
  sell.finances, sell.marketing) and replaces the stored token. The connection now shows the
  **permissions granted**, checked with eBay one by one (eBay's token doesn't list them), instead
  of the ones asked for.
- **eBay listings once a day.** GetMyeBaySelling has a small daily allowance: listings are read
  once per eBay day (from midnight Pacific time), and a reconnect no longer reads them again the
  same day. After a 518 (daily limit reached) no listings call is made until eBay's reset: Sync
  Listings is disabled with when it resumes, and the schedule carries on after the reset.
- **Check API limits** (Products → eBay products): eBay's daily and hourly limit and today's usage
  for each call (GetAPIAccessRules, read-only), and the permissions granted (eBay had retired
  GetAPIAccessRules: fixed in v0.7.3).

## v0.7.1 (23 October 2026)

- **Fix: draft master products couldn't be saved** ("Choose a valid product status. Nothing was
  saved."): older products created as drafts (e.g. GE-10M-BK-N40-S1) now save from Edit Product
  and keep their status.
- **Fix: France returns showing under Amazon UK.** A return whose order the app hadn't seen
  (orders before 12 October 2026, when it started noting each order's marketplace) was put under
  UK. Now it goes under the only marketplace its SKU sells in (else is listed in), so e.g.
  FBA-FRF-BLK-01-FR's returns count for France. Returns already stored are put right by
  `scripts.fix_returns`.
- **Forecast uses all marketplaces**: the 90-day forecast, days left, run-out date and suggested
  order use Amazon UK, Amazon France and eBay sales combined, per master product (replacing the
  rule that left eBay and France out); days left counts Amazon stock in every marketplace. The
  explanations (Stock card, SKU page, Help) say so, and the SKU page's forecast has a **Breakdown
  by marketplace** (units in the last 30 and 180 days, share). A SKU's status is its master product's.
- **Stock status thresholds** (Overview's Action needed and Stock card dots): **Order now** (red)
  at 10 days or fewer, **Order soon** (orange) up to 60, **Healthy** (green, was "OK") over 60.
  Settings `ORDER_NOW_DAYS` (10) and `ORDER_SOON_DAYS` (60); `LEAD_TIME_DAYS` / `TARGET_COVER_DAYS`
  now only set the order-by date and suggested order.
- **Orders and Shipments lists sorted by status.** With "All statuses", orders go Finding supplier
  → In production → Ready for shipment → Completed, with Cancelled last; shipments go Booked → In
  transit → Delivered → Received, with Cancelled last. Within each status, the newest is first.
- **Storage disconnected** (until it's redesigned; `STORAGE_AUTOMATION=false`, the default):
  receiving a shipment leg or DDP delivery (Private UK included), completing an order and
  reversing a receipt no longer change Storage. The automatic entries already made are kept but
  marked excluded (migration `0069` lists each one and the units it took off per SKU), so Stock
  cards' Storage shows only what was entered by hand (0 if none). The code stays, behind the setting.
- **eBay Monthly report: opens on this month** (earlier months in the list), with a **money
  summary** at the top: sales revenue, refunds, eBay selling fees, ad fees, shipping labels bought
  through eBay, other eBay charges and the net payout, from eBay's Finances API (no buyer data).
  Each follows the VAT toggle and shows the change vs last month; **Breakdown** lists the
  transaction types behind each figure. Migration `0068` adds the table; the first eBay fees sync
  after deploying reads a year back to fill it.
- **Explanations behind an ⓘ icon, everywhere**: page and section intros, "how this is worked out"
  notes and long field help no longer sit on the screen; an ⓘ at the end of the title row, tab bar
  or section heading shows them on hover or click (another click, a click outside or Escape closes
  it; it fits a phone). Warnings, empty states, live figures and short form hints stay visible.
  The Products header's "Your products and marketplace connections." line went too.

## v0.7.0 (22 October 2026)

From v0.6.1: database 0051 -> 0067 (docs/RELEASE-v0.7.0.md). Rehearsed on dev with production's data
on 22 October: every order and shipment total unchanged.

- **Shipment and order status: one dropdown** (no Change status button). Simple changes save at
  once ("Saved"); Received (with the received-units form), Completed, Cancelled and any move back
  ask first, and closing the question puts the dropdown back. Shipments with several
  destinations have one per destination too. Override for testing stays (super admins).
- **Super admins can change a shipment's status in any direction**, back from Received too:
  the receipt is reversed (Private UK storage with reversing entries, units back in Transit),
  the order's status is kept with a note on the order page, and it's all logged. They can also
  cancel a shipment with a received destination and reopen a cancelled one. Everyone else:
  forwards only (migration 0067, new permission shipments.status_backward).
- **After creating an order's last shipment**: "All units of PO-… are now on shipments. Mark the
  order as Completed?", asking for the balance paid date when the order lacks one; with units
  left, a note says how many are still to ship.
- **Freight paid**: saving a Freight paid on date while a destination is Booked asks whether to
  move them to In transit.
- **Products → Amazon products**: a refused link now says exactly what differs (e.g. *Colour: the
  Amazon listing says "Naturel", BPB-2P-R says "Natural".*), on that listing's card, keeping the
  chosen product and reason; "22,9 cm" / "22.9cm" and case no longer count as differences. The
  search and filters stay after every action (they used to reset to All Amazon). New **FBA / FBM**
  filter.
- **Supplier Agreement for DDP orders**: every incoterm now makes one. Same look as the EXW / FOB
  agreement (shared generator; their output is unchanged, checked against snapshots), with the
  DDP clauses from docs/reference/ddp-supplier-agreement-clauses.md, filled from the order: lines,
  fees / VAT / charges (only above 0), payment terms, lead time, shipping method, the packing list
  and cartons per destination (addresses, FBA shipment IDs, FC codes), customs with the importer
  of record, packaging and label notes. Download PDF / Word, Preview and Generate as for EXW / FOB,
  with its own checklist. **Templates → Supplier Agreement (DDP)**: the editable clauses, version
  history and a sample preview. Sample: docs/samples/ddp-supplier-agreement-sample.pdf.
- **DDP shipping details** (order form, Delivery destinations): importer of record (Supplier /
  Supplier's freight forwarder / Buyer with our EORI number), transport mode, shipping date,
  vessel / flight and each destination's ETA (migration 0066). **Company profile: EORI number.**
- **One-off sync shows its progress** (`python -m worker.main --once`): "Step 1 of 4: listings…"
  and "… done (2 min 10 s)" for listings, stock, sales and returns, and while Amazon prepares a
  report, "still waiting … (3 min so far; it gives up after 30)" about every minute, so a long
  wait no longer looks like a hang.
- **Product cost: history lines up**: each history entry uses its destination row's columns (date
  and references under the row's, USD and GBP exactly under the row's and the header's, the
  "paid in" tag no longer cut off); on phones, the date beside the cost and the references below.
- **DDP orders: carton details required**, as on shipments (carton types: SKU or mixed, L × W ×
  H, gross kg, units per carton, cartons; each delivery destination takes cartons of them), so
  every unit is on a destination. Save lists what's missing; the server refuses it too. Older DDP
  orders saved without them show their units and need the carton details on their next save.
- **Stock tab: Amazon France stock**: Amazon France's FBA stock is now synced (with Amazon UK's;
  `SALES_MARKETPLACES`) and each card shows it in its own **Amazon France** block (Avail, Resv,
  Inbound, Unfulf.) when the product has an Amazon France link; then **Our stock** (shared by
  all marketplaces): Storage, Transit, Production. Not linked: no France boxes. Forecasts, status
  and reorder suggestions stay Amazon UK only.
- **eBay Monthly report: instant VAT switch**: the other VAT view (Including / Excluding VAT) is
  fetched quietly once the page shows, so choosing it swaps at once, and switching back too (kept
  2 minutes; otherwise it's worked out as before). Filters can opt in with `data-prefetch`.
- **DDP delivery destinations: no units to type**: without carton details a destination only
  needs its address (and FBA shipment ID); its units come with the carton details (cartons of
  each type). A destination saved earlier with units keeps and shows them; one without units can't
  be marked received until the carton details are in.
- **Fix: Amazon France links by SKU name**: migration 0063 read "FRF" in a SKU as France, but it's
  a product code, so FBM-FRF-BLK-01-UK was moved under Amazon France. Only "FR" as its own part of
  a SKU counts now (FBA-FRF-BLK-01-FR), never one marked UK or GB; migration 0065 puts back the
  links moved by name alone (without France sales, stock or returns of their own) and reports them.
- **Products → Amazon products**: fix: "All mapping states" showed nothing (the filters leave
  empty values out of the address, so it came back as Unmapped); it's now a value of its own and
  shows every listing. New **marketplace filter**: All Amazon, Amazon UK, Amazon France,
  Marketplace unknown (to find France's listings and link them under Amazon France). Listings
  without a marketplace (old merged data) get theirs from their SKU's sales, stock or returns when
  it's clear (migration 0064 reports it; `python -m scripts.amazon_unknown_regions [--apply]`
  checks again); the rest are listed and have an **Assign** (Amazon UK / Amazon France) button.
- **Product cost: USD left, GBP right**, for every row, the history and the Breakdown, whatever
  the order was paid in; a small "paid in GBP" / "paid in USD" tag marks the order's own currency,
  the other is at today's ECB rate.
- **VAT paid to suppliers** (UK suppliers; the order's VAT field): landed costs are kept excluding
  VAT with the VAT apart (split by units). The Breakdown shows the cost excl. VAT, the VAT and the
  cost incl. VAT. The **eBay Monthly report** and **Amazon Profit & Loss** follow their VAT
  toggle: with VAT, the cost including that VAT; without, excluding it. Costs typed in the reports
  are kept excluding VAT, with the VAT of the product's latest order added when VAT is included
  (the eBay cost box says "incl. VAT 20%"); suppliers without VAT cost the same both ways.
- **DDP orders on Product cost**: a DDP order with no delivery destination (with units) yet now
  shows a row per SKU, "Incomplete: missing delivery destinations", instead of nothing; completed
  DDP orders from China (USD, 3% card fee) and the UK (GBP, no card fee) both show.
  `python -m scripts.product_cost_check PO-2026-NNN` says where an order's rows are (or why not):
  an older order's row sits in its destination's history when a newer order has the same SKU.
- **Amazon France alongside Amazon UK**: listings and sales (orders reports) are synced for both,
  each kept under its own marketplace (SALES_MARKETPLACES, default UK,FR; production on the usual
  schedule, dev by hand: `python -m scripts.amazon_fr_sync [--days N]`). A master product's
  Marketplace connections have separate **Amazon UK**, **Amazon France** and **eBay** sections; a
  France listing (e.g. FBA-FRF-BLK-01-FR) links on its own (Link Amazon France lists France's
  listings only). Existing links that clearly belong to France (France sales, stock or returns, or
  a France SKU name, and nothing in the UK) move under Amazon France; uncertain ones are listed,
  not moved (migration 0063 reports both; `python -m scripts.amazon_fr_links [--apply]` checks
  again later). Stock cards' **Units sold**: Amazon UK, Amazon France ("Not linked yet" without a
  France link), eBay, TikTok Shop. The stock boxes, forecasts and reorder suggestions stay on
  Amazon UK (France's FBA stock is a separate pool).
- **Returns tab**: the marketplace filter offers Amazon UK (default), Amazon France and Amazon UK +
  France; the most returned SKUs and every list follow it (the UK and France summary cards stay).
  Each return shows the order ID, return date, SKU and picture, quantity, reason, condition,
  status, fulfilment centre, licence plate number and the customer's comment, with the SKU's
  return rate in the chosen marketplace (France's from its synced sales). Still no buyer details
  (name, address, email, phone). Migration 0063 (the new details fill in as the returns sync
  reads each period again).
- **Product cost in any currency**: orders in GBP (or CNY) now get a cost, in the order's currency
  (£ main with ≈ $ underneath; $ main with ≈ £), at today's ECB rate for the other one; USD
  freight on a shipment is converted at the ECB rate on its date. The **3% card processing fee**
  only applies to suppliers outside the United Kingdom; UK suppliers' breakdowns say "Card fee:
  not applicable (UK supplier)". Profit & Loss and the eBay report use a GBP cost as it is.
- **Payments: one currency for the whole order**: VAT and Miscellaneous charges are plain fields
  like the fees (no tick boxes, 0 until filled in; the charges keep their "what for" box). Every
  amount is in the order's currency; Platform fee, VAT, Misc charges and Deposit choose % or that
  currency only; Labelling fee and Sample cost are amounts. The Deposit row's four fields share
  one height and line (notes underneath no longer push them out of line).
- **Order form**: "Alibaba order link" is now **Order link**; the DDP carton section's long help
  paragraph is gone.
- **DDP orders: carton details** (Move to production / Edit), as on shipments: carton types (one
  SKU or Mixed SKUs, L × W × H cm, gross kg per carton to 2 decimals, cartons, units per carton,
  units) that together pack the order's units per SKU, and each delivery destination's contents
  as cartons of a type, with "N of M left" as you type and problems listed only on Save (checked
  again on the server). Each destination shows its units, cartons, gross weight, CBM and
  chargeable weight (higher of gross and L × W × H ÷ 6000 per carton). Optional: they can be added
  once the supplier confirms; until then destinations take units per SKU as before. Received
  destinations keep their cartons. Migration 0062.
- **Product cost for DDP orders**: a row per SKU and delivery destination: (goods + commission +
  the order's fees and miscellaneous charges, its share by units) ÷ units × 1.03 card fee, no
  shipping (delivery is in the supplier's price); the cartons, weights and CBM are shown for
  reference. "Incomplete: missing carton details" until they're in.
- **VAT and miscellaneous charges** on orders (Payments): each off unless ticked, then a % of the
  goods or a fixed USD / GBP amount (miscellaneous charges with a short description). An amount in
  another currency than the order's is converted at the ECB rate on the order date (the working
  day before when it's a weekend or holiday), both shown, and kept with the order. They're in the
  order total, deposit and balance, the order page, the Supplier Agreement (own lines, only when
  present) and the activity log; the same locks as the other prices after submission. Landed costs
  include the miscellaneous charges (split by units) and leave VAT out, shown separately as "VAT,
  reclaimable". The daily ECB rate fetch now also covers order dates and CNY orders. Migration 0061.
- **Suppliers: country dropdown** (China, Pakistan, United Kingdom; a list in the code) with each
  country's Supplier Agreement details: China the USCC (warning if not 18 characters); United
  Kingdom the Companies House registered name, company registration number (CRN, warning if not
  8 characters like 12345678 or SC123456) and optional VAT number (GB…); Pakistan the SECP
  registration number (CUIN), NTN and optional STRN; all with the authorised representative and
  designation. The agreement shows the right labels and fields, and checks the required ones.
  Existing suppliers' country text is matched to the list ("UK", "PRC", "china"…); any that
  doesn't match keeps its text and details and is listed on the Suppliers page (and by
  `python -m scripts.supplier_countries`) to choose by hand. Migration 0060.
- **Alibaba order link** on the order form: the same size as the other fields in its section.
- **Search filters in place** on Master / eBay / Amazon products, Product cost, the eBay link
  picker, Reports → Product costs and HR employees: no reload, the search box keeps its focus,
  filters and page size stay, the address follows (history.replaceState). The cause was the
  shared auto-filter script submitting the whole form on each keystroke.
- **One picture per product, everywhere**: an uploaded override, else the linked Amazon listing's
  picture, else the linked eBay listing's (the eBay listings sync now keeps the gallery picture),
  else the placeholder. **Super admins** upload a picture (JPG / PNG / WebP, up to 5 MB) or remove
  it; both logged. Migration 0053.
- **One pager** for every paginated list: Show 25 / 50 / 100 (remembered per user), page numbers
  with the current one highlighted, Previous / Next.
- **Overview**: "Amazon UK top movers", and **eBay top movers** beside it (master products linked
  to eBay, last 30 days vs the 30 before, at least 5 units), stacked on phones.
- **Agreements**: our VAT number (Company profile) in the Buyer / Customer details of the Supplier
  and Freight Forwarder Agreements, when it's set.
- **Internal notes** on orders and shipments (a white panel like the others): private, editable at any status, who and when shown,
  every change in the activity log; never in agreements, Asana, emails or exports. Migration 0054.
- **Freight paid date**: super admins may set any past date (not a future one), e.g. for a
  shipment entered late; logged as an override. The rule stays for everyone else.
- **Stock**: cards aren't greyed out for an inactive Amazon listing; the Units sold row is
  "Amazon UK" (Stock and SKU pages) with an Inactive badge. New sorts (fewest / most days left,
  fastest growing, biggest drop, most inbound, name) and filters (status, sold on, has inbound /
  transit / production, Amazon UK inactive, low-confidence forecast).
- **Reports → eBay reports**: Overview (coming soon), **Monthly report** and **Settings**.
  - Settings (super admins change, admins view): postage rates and the eBay fee % (13%), each
    change a new dated version (who and when kept), so past months never change.
  - Monthly report: master products only (a note counts unlinked sales left out), one row per SKU
    opening into one row per selling price (weighted average on the SKU row), product cost
    (Private UK landed cost at the ECB rate on the shipment date, else a cost entered here),
    postage (chosen per product, suggested from weight and size), eBay fee (actual, else the %),
    ad cost (Promoted Listings Standard per sale; other ad charges to their listing, else shared
    by revenue), VAT toggle, profit / net in green or red, totals, a Breakdown per SKU, CSV and
    Excel. Missing costs are flagged and left out of the totals.
  - eBay's actual fees and ad charges come from the eBay **Finances API**: a new **fees** sync
    (needs the **sell.finances** permission: reconnect eBay on Products → eBay products). Amounts
    and eBay references only, never buyer details. Migration 0055.
  - Not yet: allocating Promoted Listings Advanced costs per listing from eBay's Marketing API
    reports; until then those charges are shared by revenue (the Breakdown says so).
- **eBay postage worked out per order from weight** (Reports → eBay reports):
  - Each eBay order is one parcel: weight = units × each master product's weight (orders with
    several SKUs combined). The rate whose weight band fits (min included, max excluded) and
    whose maximum size fits, at its price on the sale date. The parcel's postage is shared by
    weight; each selling-price row uses its own orders' postage.
  - The Postage column shows the rate used ("Evri · £2.94", "+1 more" when orders went by
    different rates) instead of a dropdown. **Change** overrides it for a product from a date
    ("manual"), **Back to automatic** undoes it. The Breakdown shows each order's parcel weight,
    rate, postage and share.
  - Postage goes by each product's **package** weight and size (new Package section on Edit
    product: length, width, height, unit, weight), else its own. An item without any weight counts
    as 0 kg: a parcel with no known weight goes by the 0–1 kg band. A parcel no band covers shows
    "—" quietly (out of the totals); the Breakdown names the weight. No new warnings.
  - **Change** next to the postage of each price row too (that price row only, this month;
    migration 0059), and **Ad spend with no sales** as a grid at the bottom, closed by default.
  - Sub-rows group orders sharing the selling price, the units per order (parcel size) and the
    postage rate: "£13.57 × 6 units", with "2 orders · 3 per order" underneath in small grey text.
    An order no rate covers is its own quiet "—" row; the price's other rows keep their figures.
  - The Postage column shows just the parcel's price as set in Settings (e.g. £3.75) and Change;
    the carrier and service are its tooltip, the details are in the Breakdown. Never a per-unit
    figure: cost / item, profit, total cost and net use it divided by the units in the order.
    Parent rows show the rates used ("£2.94 · £3.50") and the total postage; the totals row the
    total postage. An order with other SKUs shows the full rate tagged "shared"; the SKU's share
    (by weight) is used in the figures. Exports get a Postage rate column.
  - A Breakdown link on each sub-row: its orders (date, units, parcel weight, band, carrier, rate,
    per-unit share) and how cost per item and profit are worked out (live with the product cost).
  - Settings: rates get a minimum weight (the band is min–max); overlapping or gapped bands are
    listed there only. Migration 0058.
  - Fix: a 2.00 kg parcel (4 × 0.50 kg rugs) showed no postage. Bands set up in Settings start
    from their effective date (today), so earlier sales still went by the old versions without
    them. A rate's weight band and maximum size now always come from its latest version (the price
    still from the version valid on the sale's date). Parcel weights are exact decimals rounded to
    2 decimals before matching (min included, max excluded); a maximum size of 0 or blank means
    no size limit. When no rate takes a parcel, the Breakdown says why for each rate.
  - Layout tidy-up: a compact product cost box without the "Product costs" text under it; a SKU
    shows only its total postage on its own row, with no Change and no tag (changes are on the
    sub-rows; a rate set for the whole product shows "manual" on the sub-rows it applies to, and
    their Change window offers Back to automatic for the whole product); Cost / item on SKU rows in normal weight with
    "average" underneath, like Price; Profit / item, Profit %, Net and Net % green above zero, red
    below, grey at zero, never bold (the totals row too). Every value on a row shares one baseline,
    numbers are right-aligned (Postage too: Change sits before the price), sub-rows use the same
    size, padding and columns as their SKU's row, and the secondary grey text is one style.
  - Fix: changing a sub-row's postage cleared the product costs typed on the page (it reloads the
    page). They're now carried over (still not saved until Save this report), the page comes back
    at that product with its sub-rows open, and the button shows "Saving…" while it works.
- **Master products: weights and sizes to 2 decimals** (1.99 kg, 23.50 cm, never 1.9900): saved
  rounded, inputs in steps of 0.01, stored values rounded by migration 0058.
- **eBay Monthly report: real advertising cost per unit** from eBay's Promoted Listings reports
  (Marketing API, **sell.marketing**: eBay refuses reports with the read-only scope; the app only
  reads campaigns and asks for reports, any other change is refused. Reconnect eBay to allow it).
  - Campaigns (General = cost per sale, Priority = cost per click); the per-sale report (each fee
    to the exact item sold, halo sales included; the Finances API's fees if eBay can't give it);
    cost per click per campaign and listing, split across the listing's variations by units sold
    (else revenue; with no sales kept as "ad spend with no sales"); a listing in several
    campaigns adds up.
  - New **Ad spend** column beside Ad / unit; both in cost per item, profit, total cost and net.
  - At the top: eBay's total ad fees (cost per sale / cost per click), to master products,
    unlinked listings, spend with no sales, and whether it reconciles; when it was read;
    "Provisional" until eBay's 72 hours have passed.
  - Breakdown: each campaign, listing and variation, clicks, impressions, attributed units and
    sales, the method and share, total ÷ units = per unit, ROAS.
  - eBay's fees exclude VAT: + 20% "Including VAT". Months on eBay's MST report days.
  - Finished months are kept for good, the current month read at most once a day, never more
    than eBay's 200 report calls an hour. **Sync Ads** on Products → eBay products, **Read ad
    data from eBay** on the report (super admins), and with the scheduled syncs in production.
    `python -m scripts.ebay_ads 2026-09` reads a month from the server. Migration 0057.
- **eBay Monthly report works as a live worksheet**:
  - Sales are at the **price the buyer paid**, after a multi-buy or promotion discount (e.g. 2 ×
    £13.49 sold at £13.22 each). eBay's discount amounts are kept per order line (amounts only).
    Migration 0056 queues an eBay sales re-read so past sales get their discount.
  - **Product cost**: a plain white box (no up/down arrows), filled in from the costs already
    kept: the Private UK landed cost (Products → Product cost), else Reports → Product costs,
    else the product's first known cost when every cost is dated after the sale. Typed costs are for the report only, not
    saved as product costs.
  - **Postage**: a plain dropdown per SKU with every active rate from Settings, "(suggested)"
    from weight and size; starts from the rate saved with an earlier month. A rate set up after
    a month's sales prices them at its first price (the list was empty for past months).
  - Cost per item, profit, profit %, total cost, net, net % and the totals **update as you type**.
  - **Save this report** (super admins, admins) keeps the month's costs and postage with who and
    when; it opens with them next time and exports use them. Migration 0056.
  - No more "Fee % setting" text under the fee (the Breakdown says it).
  - The table **fits the screen**: the Monthly report uses the full width, the table scrolls
    inside a box as tall as the screen (sideways scrollbar always in view), and the header row,
    the product column and the totals row stay put.
- **Refreshing dev from production keeps dev's own eBay connection** (it was cleared with
  production's sign-ins, so dev said "Not configured yet" until reconnected):
  scripts/ebay_dev_connection.py saves it before the copy and puts it back after.
- New permissions: products.image_override (super admin), shipments.freight_paid_any_date (super
  admin), reports.ebay.view (admin, super admin), reports.ebay.settings (super admin),
  reports.ebay.costs (admin, super admin).

- **Profit & Loss sync (sync_finances) no longer stops on an exchange rate it already has.** The
  rates service also returns the working day before a weekend start (e.g. Friday for Saturday),
  which could already be stored outside the range checked, so saving it again failed the whole
  job (production, 19 October: "duplicate key … (EUR, 2026-10-02)"). Days already stored are now
  skipped. The daily USD rates use the same code.
- **Settlement sync (sync_settlements) keeps every settlement:** an Amazon label longer than 80
  characters failed the whole report ("value too long for type character varying(80)").
  Migration **0052** widens a settlement line's transaction type, amount type and description to
  255 characters (only widens), and anything longer is cut to fit rather than rejected.
- Both jobs catch up by themselves on their next run (finances re-read the last 7 days,
  settlements the last 90).

## v0.6.1 (15 October 2026)

**Upgrade notes (rehearsed on a copy of production, 15 October):** migration 0051 merges 51
Amazon links recorded twice (none kept); catalogue links go from 105 to 54 (Amazon: 93 linked to
52, 12 not linked to 2) while every Amazon SKU keeps its product. For 10 SKUs the UK link takes
over the product mapping (BPB-4P-RO, DFT-BKR-2P-A, DFT-BKR-7P, FBA-DFT-BKR-5P-UK, FBA-SR-BLK-UK,
FBM-FRF-BLK-01-UK, IFR-FK-LG-S2, IFR-FK-LGBK-S2, RUG-FF-WH-L, SR-BLK-UK), so their Amazon stock
matches their products from the next inventory sync. Every order and shipment total unchanged.

- **Supplier agreements print the product's GTIN** on every barcode line ("Affix the
  RUG-FF-GR-L barcode (GTIN 5065025105098) to each …"): the master product's GTIN, else the
  SKU's own, never an FNSKU (FBA labels are the buyer's). Before, a product linked to an FBA SKU
  (with its FNSKU) and an FBM SKU (the EAN) had two different barcodes, so the agreement gave
  up: PO-2026-007's checklist said "none known" for all three rugs although they have GTINs.
  The checklist ("Barcodes (GTIN)") now warns only when a product has no GTIN at all. The
  order's label notes are unchanged.
- **One link per Amazon SKU:** an Amazon SKU linked without a marketplace (UNKNOWN) and again
  under UK by the listings sync counted as two links (the rugs, for example: FBA and FBM badges
  twice on Products, higher link counts). Migration **0051** merges each pair into the UK link,
  keeping the product mapping or Ignored status and the history, and lists pairs linked to
  different products (kept). The listings sync joins any twin from now on, and no link without
  a marketplace is added beside a UK one. Stock, sales and Profit & Loss weren't affected (they
  follow each SKU's own product).
- **scripts/release_reconcile.py** checks Amazon catalogue links by Amazon SKU and product, so a
  merged twin isn't reported as a lost link.

## v0.6.0 (15 October 2026)

**Upgrade notes (rehearsed on a copy of production, 15 October):** migration 0047 rounds money to
the cent. In production that changes one order: PO-2026-008's line priced $4.3499 becomes $4.35,
so its total goes from $2,174.99 to $2,175.00 and its balance from $1,304.99 to $1,305.00
(accepted). PO-2026-004's target price 2.569 becomes 2.57 (no total changes). Migration 0046
moves 194 eBay sale lines from 4 placeholders to their listing variations (BPB-4P-OO, BPB-4P-RO,
BPB-4P-RR, BPB-2P-O), so those products' eBay figures include them. Migration 0048 leaves
SH-2026-001 (mixed rug cartons) without a packing list: enter its carton types once (Edit); its
totals are unchanged, and its landed costs complete once that's done.

- **Upgrading from v0.5.1 with shipments works:** migration 0048 (packing lists) converted
  shipments with today's models, which by now read a table (shipment_carton_items, 0049) and
  columns (misc charges, 0050) that don't exist yet at 0048. It failed on any database with
  shipments (GitHub's check upgrades an empty one; dev was upgraded one step at a time). It now
  leaves out what doesn't exist yet. Found by rehearsing v0.5.1 -> v0.6.0 on PostgreSQL with data.
- **scripts/release_reconcile.py** (read-only), for releases: `snapshot` (every order and
  shipment with its totals, counts, the Amazon catalogue links; no personal data) before the
  upgrade, `compare` after it (what matches, what changed, the shipments without a packing list,
  the landed costs and what's missing; exit 1 if a total differs), and `checklist` (real orders
  and shipments to open, with the figures their pages should show). One file that runs with the
  old or the new code. See docs/RELEASE-v0.6.0.md.

- **Products → Product cost** (new tab): the landed unit cost of each SKU per destination and
  shipment, read-only, worked out from the orders and shipments.
  - **What it adds up:** inventory, manufacturer commission and misc charges, supplier →
    forwarder and forwarder → destination shipping, shipping commission, destination misc
    charges, and the card processing fee (a fixed 3%).
  - **Several SKUs at one destination:** shared by each SKU's part of the chargeable weight
    (mixed cartons by units inside).
  - **The page:** one group per SKU code (picture, SKU and title once, even when the code is on
    more than one SKU record, e.g. the Amazon listing's and the catalogue's own), a row per destination with
    the latest cost, its date, PO and shipment, the change against the previous order (↑ / ↓ %)
    and the number of earlier entries. The arrow opens that destination's history, newest first.
    Search as you type and a destination filter. Fits a phone (360 px) with no sideways
    scrolling.
  - **Breakdown pop-up** like the costing spreadsheet. Every amount, weight and rate per kg
    shows 2 decimals; the sums keep full precision and only the display is rounded.
    "Incomplete: missing …" replaces a wrong number.
  - **GBP at today's ECB rate**, display only: "≈ £4.86", with the rate and its date. The worker
    fetches USD → GBP once a day, in every environment (sync_usd_rates, with the other ECB
    rates); without a rate the page shows USD only.
  - **Checked against the Garden Edging example:** $6.11 / $6.45 / $7.19.
- **Product cost permissions:**
  - `product_cost.view`: inventory manager, admin, super admin.
  - `product_cost.edit`: super admin (using landed costs in P&L). Nothing on the tab itself
    is editable: no settings box, no exchange rates to enter.
  - Inventory managers now see Products, with only this tab. Master, eBay and Amazon products
    are unchanged.
- **Profit & Loss:** an option, "use landed costs automatically" (Reports → Product costs).
  With it on, each Amazon account uses its destination's landed cost from the shipment date,
  converted at the ECB rate on that date. A manual cost always wins.
- **Shipments:** each destination has a Miscellaneous charges switch (amount in USD, what it's
  for). It's counted in the freight totals and the summary, and shown in the activity log, Asana
  and the agreement (only when present). Migration 0050. (Its `shipments.usd_to_gbp` and
  `company_profile.card_fee_percent` are no longer used: GBP comes from the ECB and the card fee
  is fixed. A later release can drop them.)
- **Freight Forwarder Agreement:**
  - Goods (2.3) and Delivery Addresses (2.8) removed; the clauses renumber.
  - Cartons per destination is now one subsection per destination, with its cartons table, its
    address (FBA shipment ID / FC code for Amazon) and its misc charges, if any.
- **Orders:** a Ready for shipment order can be completed once every unit is planned on
  shipment (or DDP) destinations; receiving is no longer required. Complete with shortfall
  stays for genuine shortfalls. The Asana task completes at the same moment.

- **Shipment form:**
  - **Look:** the same as the order's Move to production form (cards, plain section titles,
    fields, buttons); the numbered badges are gone.
  - **Summary:** at the bottom of Carton distribution (carton types, cartons, units per SKU "of"
    the units in this shipment, gross weight, CBM). The chargeable weight is shown with each
    destination and in the Freight cost and payment summary. The bar at the top is gone.
  - **Errors only on Save:** while typing, hints are neutral ("140 of 150", "15 of 37 left").
    Save lists every problem at the top, each linking to its field; a field filled in wrongly
    says so when you leave it.
  - **Fixed:** "N cartons of type A not yet allocated" stayed after the cartons were allocated.
    It was a browser validity message on the carton type's own field, which was only cleared
    when that same field changed. The packing checks now run on Save, and their list rebuilds
    on every change after that.
- **Mixed cartons:** a carton type's SKU can be **Mixed SKUs**, with what one carton holds
  (SKU and units, + Add SKU), e.g. "C · Mixed (10× RUG-FF-WH-L + 10× RUG-FF-GR-L) · 40×40×60".
  - Each SKU's units count towards its total and each destination's units.
  - They're shown on the shipment page, in the Freight Forwarder Agreement's packing list, in
    Asana and in the activity log.
  - Migration 0049 (shipment_carton_items).

- **The New / Edit shipment form is built around a carton packing list.** Five numbered
  sections: 1 Basics, 2 Transport, 3 Carton distribution, 4 Destinations, 5 Freight cost and
  payment. A summary bar (cartons, units, gross weight, CBM, chargeable weight) stays in view on
  a desktop and folds on a phone.
  - **Carton distribution:** one row per carton type (SKU, L × W × H, kg per carton, cartons,
    units per carton; the units are worked out), labelled like `A · BPB-2P-R · 40×40×60 · 20/ctn`.
    A summary shows the types, cartons, units per SKU, weight and CBM. Each SKU's packed units
    must equal its units in this shipment, shown live ("750 of 750 ✓"); saving waits until they
    do.
  - **Destinations:** the per-destination units and carton sizes are replaced by Contents rows
    (a carton type and its cartons, "15 of 37 left" live, + Add content). Over-allocation is
    blocked, and every carton must be allocated.
  - **From the contents:** each destination's units per SKU, weights, CBM, volumetric and
    chargeable weight. Transit, receiving, the shipment page, Asana and the activity log read
    the same units as before.
  - **Freight Forwarder Agreement:** a packing list table (per carton type) and a table of
    cartons per destination.
  - **The Alibaba link** moved to Basics.
  - **Migration 0048** converts existing shipments, totals unchanged, where it can be told
    without guessing, and lists the rest (`python -m scripts.shipment_packing`).
- **Orders:** the Alibaba link is in the first section (supplier, order date, currency) on Move
  to production and Edit.
- **Weights in kg have exactly 2 decimals everywhere:**
  - carton weight, totals, volumetric, chargeable and agreed weight;
  - on forms, pages, the summary bar, agreements, Asana and the activity log.

  Weight inputs step by 0.01 and round when saved, and totals are sums of the rounded values.
  CBM keeps 3 decimals.

- Returns has two tabs: Amazon returns (everything that was on Returns) and eBay returns
  (coming soon).
- Amazon returns: the UK and France sections showed the same figures. With the unified EU
  account both returns reports list every return, and each was stored under the marketplace it
  was requested for, so every return was stored twice, once under UK and once under France.
  - Each return is now stored once, under its own order's marketplace. The sales sync keeps
    which marketplace each order was placed on (a one-way key, never the order number).
  - Where the order isn't known: the FBM report's currency, else the only marketplace whose
    report had it, else UK. How each return's marketplace was decided is stored.
  - `python -m scripts.fix_returns` fixes the existing rows and prints UK / France before and
    after, and the copies removed. Migration 0047.
- Orders and Shipments: every price, cost, fee and total has exactly 2 decimals, on forms,
  pages, lists, the agreements, Asana comments and the activity log.
  - Money inputs step by 0.01, and amounts are rounded to the cent when saved. Unit prices,
    target prices and freight rates already stored are rounded too (migration 0047).
  - Totals are sums of the rounded lines.
  - CBM keeps 3 decimals, weights 2, and units are whole numbers.
- An Alibaba link (optional, https:// only):
  - on the order: Move to production, and editable later;
  - on the shipment: pre-filled from the order's link.

  It's shown as "Open on Alibaba" (in a new tab), and included in the Asana comments and the
  activity log.
- Shipments: Freight payment (Not paid yet / Paid). When Paid, a Freight paid on date
  (DD/MM/YYYY) is required. It can't be before the shipment was created or before the order
  date. It's shown on the shipment page and in the activity log and Asana.
- Profit & Loss, simpler:
  - **Filters:**
    - Account (Amazon UK, the default, or Amazon France), each in its own currency: £ or €.
      Product costs are converted to € for France.
    - Period (last 30 days by default) and SKUs (all, or chosen).
    - Compare with the previous period, on or off: always the same number of days, immediately
      before.
    - VAT, including (the default) or excluding: revenue, refunds and fees alike.
  - **Removed:** Group by, the Amazon fees dropdown and the account-level costs dropdown.
  - **Account-level costs** are one line in the totals and the waterfall, never shared out
    across SKUs.
  - **UK and France stay apart:** only the account's own marketplace's money is counted.
  - `python -m scripts.pnl_reconcile` compares the last two Amazon UK settlements with the
    P&L's money lines (sales, refunds, fees, ads, VAT, reserve, payout), with timing
    differences explained.

- eBay can give a variation a new variation ID (e.g. when a listing is revised). An order with
  the new ID then didn't match the variation, even with the same SKU, and its sale went to an
  unlinked placeholder. This is why BPB-4P-OO, BPB-4P-RR and BPB-4P-RO showed no eBay sales.
  - New orders now match by SKU, or by specifics, whatever the ID.
  - Migration 0046 moves sales already on such placeholders to the listing variation with the
    same SKU, without calling eBay. It also runs after each listings sync.
  - A placeholder's link moves with its sales, unless it disagrees with the variation's link;
    those are listed instead.
- The sales diagnostic is shorter:
  - one line per period;
  - each of the product's order lines listed once;
  - sales of the listing's other products, and copies on a replaced connection, are only
    counted, not listed.

- The same eBay seller connected twice (on dev: the connection copied from production, then a
  new connection instead of Reconnect) counted its sales twice. Now:
  - an eBay order counts once, whichever connections imported it;
  - `python -m scripts.ebay_accounts` lists the connections and spots the same seller twice;
    `--merge OLD --into NEW` (a dry run; `--yes` to do it) moves the old one's links and any
    orders only it has to the one kept, and marks it replaced: kept, never synced or counted;
  - a second connection of the same seller can't sync (it says to Reconnect or combine);
  - eBay setup makes Reconnect the obvious choice.
- A product's page shows each listing once: an eBay listing under two connections, or an Amazon
  listing recorded with and without a region (older Amazon data). An Amazon listing without a
  region says "region unknown" (it said "Amazon UK").

- Products has three tabs: Master products (with Add product), eBay products and Amazon
  products. Amazon products (formerly Review links) lists Amazon listings only, opens on
  Unmapped and searches as you type (no marketplace filter, no Apply button). The CSV import
  of marketplace listings is gone. The mapping actions and the "Amazon SKUs without a listing"
  panel stay. eBay products opens on Unlinked and keeps its filters and Sync buttons.
- One place for each marketplace's links (audit F5). eBay links are the eBay variations' links,
  read and written by the eBay tab, a product's page, Stock, Reports and the sales figures.
  BPB-4P-OO showed as linked on the eBay tab but not on its page; that can't happen now.
  Migration 0045 moves the product pages' older eBay links into them without losing any,
  including items whose variations sell different products (e.g. 376346832042: BPB-2P-R and
  BPB-4P-OO). It prints the counts before and after, and lists conflicts and links waiting for
  an eBay sync rather than guessing; those are kept and moved after the next listings sync.
  `python -m scripts.ebay_links` shows the report again.
- A product's page lists every linked listing, each with a link to it and Unlink:
  - Amazon: seller SKU, ASIN, FBA/FBM, marketplace.
  - eBay: item ID, variation, title, active or ended.

  Link eBay there searches the synced eBay listings.
- eBay sales missing from Stock (e.g. BPB-4P-OO's sale in the last 7 days). eBay's listing data
  doesn't say which variation an order line is when the variations have no SKU, so the sale
  went to an unlinked placeholder variation. Order lines are now matched by their variation
  specifics, which eBay sends with each line and the privacy whitelist now keeps (Colour,
  Pack...: not buyer data). A placeholder's link moves to the variation an order reveals.
- Two rules no longer hide eBay figures:
  - An older sales sync: figures run to the last sync, with a note.
  - A refund or cancellation still to confirm: counted as sold, with a note.
- `python -m scripts.ebay_sales_diagnostic <master SKU>` shows, for 7D / 30D / 3M / 6M / 1Y,
  every eBay order line counted or left out and why. `--reread` re-reads the last 400 days of
  eBay orders, so older sales move off placeholders. It's one manual sync, under the same
  one-at-a-time and 10-minute rules.

- Dev shares production's eBay keyset (eBay allows one production keyset): the rule refusing a
  production keyset outside production is gone. Dev keeps its own RuName, EBAY_TOKEN_KEY and OAuth
  tokens; connecting or disconnecting dev doesn't touch production's connection.
- Dev never syncs on a schedule, whatever SYNC_ENABLED / EBAY_SYNC_ENABLED say: only the Sync
  buttons. Production's schedules are unchanged.
- Manual syncs: Settings -> Amazon sync has Sync buttons for Amazon inventory, sales, listings,
  returns and finances (where schedules are off); Products -> eBay keeps Sync Listings / Sync
  Sales. One sync at a time (a database lock stops double clicks and overlaps, Amazon or eBay),
  each kind at most once every 10 minutes (MANUAL_SYNC_MIN_MINUTES); progress, result, rows and
  the API calls used are shown. Migration 0044 (manual_syncs).

## v0.5.1 (11 October 2026)

- eBay figures are no longer hidden by unlinked listings: a product linked to eBay shows its
  units sold (7D to 1Y) on Stock cards and SKU pages straight away. The blocking banner is now a
  small note: "N eBay listings aren't linked to a product. Their sales aren't included", with
  the units the figures leave out in the last year and a link to the list.
- eBay listings can be marked **Not tracked** (discontinued, eBay-only) on Products → eBay, one
  at a time or in bulk (select all on the page, or every listing matching the filters), and
  tracked again. Their sales stay stored but are left out of product figures and the unlinked
  count (migration 0043: a new eBay mapping status). Linked listings are never changed.
- A product's eBay figures also count listings linked by a manual eBay link on Products →
  Catalogue, not only synced eBay mappings, so the eBay row agrees with the catalogue's eBay
  column.
- eBay stays out of forecasts, days left, reorder suggestions and stock.

## v0.5.0 (11 October 2026)

- Catalogue safety: a rehearsal (refresh from production) refuses to replace dev's catalogue
  unless it's saved in an export file matching it exactly (--discard-dev-catalogue to go ahead
  anyway); an export with nothing in it writes no file. scripts/inspect_backup.sh reports what a
  backup holds and can export its catalogue from a temporary database, never touching dev or
  production.
- HR backups hold the whole "hr" schema again (no circular foreign-key warnings on employees and
  payslips); a restore replaces the empty HR tables with it, so the data goes in before the
  constraints.

- Release preparation for v0.5.0 (docs/RELEASE-v0.5.0.md): Amazon sales sync every 3 hours
  (was daily at 06:00); eBay syncs at 06:15, 14:15 and 22:15 when switched on (was every 2
  hours); two browser checks updated for the 10 October shipment form redesign.
- Catalogue transfer from dev to production (scripts/catalogue_transfer, app/services/
  catalogue_transfer.py): export dev's master products (attributes, images, identifiers,
  groups), Amazon and manual listing mappings, ignored listings, eBay mappings and product costs
  to a JSON file with a SHA-256 checksum; dry-run and import it elsewhere, matched by master
  SKU, Amazon seller SKU (ASIN checked) and eBay item ID and variation, never database IDs;
  production's order lines, shipment lines and daily sales are linked through their SKU; what
  can't be matched is reported as needs mapping; re-running changes nothing. Replaces the
  read-only transfer report added earlier the same day.
- Restores of backups from before HR (production's v0.4.1) no longer stop at migration 0037:
  backups now keep the HR tables' structure (no data) in the main dump, the HR data dump is
  data only, and the restore checks the HR tables before upgrading (app/hr/schema.py). Tested
  on PostgreSQL in GitHub's migrations job.

- Profit & Loss: storage costs entered by hand per month (spread over the month, counted with
  Amazon's storage fees; migration 0040, permission storage_costs.edit); Amazon fees shown
  including VAT by default, with an "excluding VAT" option; returns never reduce COGS
  (documented and tested).
- Sea freight: L × W × H ÷ 6000 by default (DIVISOR_SEA=6000, was W/M 1000); a freight forwarder
  can set its own divisors per method. Saved shipments keep their divisor.
- HR: everyone "No pension" by default, with the pension fields, payslip lines, year-to-date
  rows and summary columns hidden until a pension is switched on; payslips emailed as normal
  PDFs (no password step).
- eBay: no buyer data is ever kept (the production keyset is exempt from account deletion
  notifications). Orders are stripped to references, SKU, quantity, price and date as they
  arrive; each order line now keeps its price and currency (migration 0042, which also drops
  the unused notices table from 0041). Tests fail if a buyer detail is stored or logged; a
  check-and-clean command (scripts/ebay_privacy_check). The production keyset is refused
  outside production (dev uses a sandbox keyset or no eBay). eBay sales stay out of
  forecasts and stock (tested).

- Access Management (account menu): **Users** (moved from Settings; old links redirect) and
  **Roles & permissions**, a table drawn from the one list of permissions the app enforces
  (app/services/permissions.py, dotted names such as orders.cancel or hr.reveal_sensitive).
  Every page and button checks a permission, never a role name, and tests/test_access.py checks
  every route for every role. Five roles: Read-only, HR (new, migration 0038; HR Management
  only, starting there after login), Inventory manager, Admin, Super admin. Changes for
  existing roles: Read-only no longer sees Products, Returns or Tags; Admins lose Settings
  (logo, Amazon sync) and gain HR Management read-only (masked) and their own Users tab.
- HR Management for staff in any country (migration 0039): country of employment, pay
  currency, employee or contractor, payment method, national and tax IDs and international
  bank details (encrypted); UK-only fields and right-to-work reminders only for UK staff;
  payslips in the employee's currency with generic lines outside the UK; year to date by each
  country's tax year (configurable; Pakistan 1 July); summary totals per currency with a GBP
  equivalent at the run's exchange rates; letters in the employee's currency without UK-only
  wording.
- Templates: every template is a collapsed panel grouped Agreements / HR letters, showing when
  and by whom it was last edited; the HR letter templates moved here from HR Management.
- The Supplier and Freight Forwarder Agreements no longer print "Standard terms version"; the
  version stays in the order's activity and on the Templates page.

- HR Management (phase 1), a separate module (app/hr, schema "hr", migration 0037), super
  admins only (hr_* permissions ready for an HR manager role): employees with encrypted
  sensitive fields (date of birth, NI, bank details, right-to-work reference) masked on screen
  with logged Reveal, encrypted documents, reminders, archive and a retention-blocked hard
  delete; payroll runs with hand-entered tax and NI, totals, net and YTD checks, approve and
  lock, adjustment payslips, payslip PDF, email with optional password, summary CSV/Excel;
  employer letters (four templates on the Templates page, PDF and Word, references, log). An
  access log of every view and change. Backups write HR only encrypted (hr.dump.enc,
  hr-files.tar.gz.enc); restore decrypts it; dev refreshes leave it out. New settings:
  HR_ENCRYPTION_KEY, HR_ENCRYPTION_OLD_KEYS, HR_UPLOAD_DIR, HR_BACKUP_PASSPHRASE_FILE. New
  dependency: pypdf.

- Reports: main menu is now Stock · Products · Orders · Shipments · Returns · Reports. Reports
  (super admins and admins) has Amazon, eBay and TikTok Shop reports; eBay and TikTok say
  Coming soon. Amazon reports has eight tabs with their own addresses; Profit & Loss is built,
  the other seven say what they'll show.
- Amazon Profit & Loss from the Finances API (daily sync, 2-year backfill): revenue, every fee
  type, refunds, reimbursements, ads, COGS, net profit, margin, ROI and profit per unit, with
  period, marketplace, SKU, grouping, comparison, VAT and allocation filters; KPI cards,
  waterfall, trend, sortable SKU table with totals, fee breakdown, SKU detail, CSV and Excel
  export, estimates for orders not posted yet, and reconciliation against settlement reports.
  EUR converted at the daily ECB rate (recorded). Product costs page (landed GBP unit cost per
  master SKU from a date, bulk edit, CSV import/export, latest PO price hint). VAT settings in
  Settings → Company profile. Migration 0036 (additive). New dependency: openpyxl.
- Phones show the compact section menu below 420px when there are six tabs.

- New professional layout for both agreements (content unchanged): a header band with logo,
  title, agreement number and date; side-by-side party cards; numbered clauses (1, 1.1…);
  light data tables with right-aligned numbers; a footer with "number · title · Page X of Y";
  and signing panels (company, authorised signatory, title, signature and date lines, company
  stamp space) kept together on one page. One font family (Inter, bundled under
  app/static/vendor/fonts, SIL Open Font Licence). Fixes the large blank areas: every block
  and long table used to be "keep together", so whole sections jumped to the next page; now
  sections flow and only headings with what follows, table rows and the signatures stay
  together (table headers repeat). The Word version follows the same design using Word
  styles. The freight document's header and footer now say "Freight Forwarder Agreement".
  Sample PDFs (sample data only) are in docs/samples/; regenerate with
  `python -m scripts.make_sample_agreements`.
- Review Links: both panels (Amazon SKUs without a listing, Import marketplace listings) use
  one shared collapsible header with an icon, the title and the chevron on the right, as do
  the product page's Shipments and Activity history and the Templates version history.

- Fix the shipment form's live weights and "Use calculated weight": browsers kept an old cached
  freight.js after the redesign. Every script and stylesheet now loads with a content hash
  (`?v=`), so a deploy always serves the current file.
- Shipment form order: Basics, Transport, Destinations (+ Add destination under the last card),
  then Freight cost and payment (summary across destinations). Each destination has its own
  Sea/Air/Rail/Truck method, following the Transport mode until changed by hand. Live gross,
  CBM, volumetric (sea W/M, 1 m³ = 1,000 kg; air 6000; rail and truck 3000; express 5000;
  configurable with DIVISOR_* in .env) and chargeable weights per destination; the server
  sets divisors and recalculates on save. Pickup fee and Pickup / collection address only
  when pickup is Yes (required, address pre-filled from the supplier); No clears both and
  drops the fee from totals and the agreement. New sea destinations use W/M instead of
  divisor 6000, so their chargeable weight can be higher; saved destinations keep their
  divisor unless their method changes.
- Review Links: "Amazon SKUs without a listing (n)" is a collapsed panel above Import.
- Templates (account menu) replaces Settings → Agreement terms: Supplier Agreement and
  Freight Forwarder Agreement, each with its clauses, version history and a sample PDF
  preview. Super admins edit; admins view and preview. Old links redirect.
- Freight Forwarder Agreement follows the updated reference: two parties only (Customer and
  Freight Forwarder); the old/new freight forwarder is removed.

- New order and Move to production pickers list master products only (thumbnail, master SKU,
  name). Amazon/eBay channel SKUs are no longer offered; existing order lines keep theirs.
  Review Links now lists Amazon SKUs without a listing record (e.g. Amazon's Stickered.MSKU
  inventory aliases) with Record listing and Ignore (reason required, audited, reversible);
  "Rejected" listings are shown as "Ignored". Nothing is deleted. No migration.

- Products without an image show a grey box placeholder of the same size everywhere,
  including the Products list and product page.

- Redesigned shipment form: Basics, Transport, Freight cost and payment, Destinations cards on
  one grid; Sea/Air/Rail/Truck segmented mode; fees with their unit inside the field; cost
  summary with per-unit cost; tidy destination cards. Same fields and rules.

- Freight Forwarder Agreement rebuilt on the reference document (same sections, clauses and
  order), filled from the shipment, forwarder and Company profile, with an accuracy checklist
  that blocks generation, reconciled totals and the Supplier Agreement styling. Its clauses
  are edited in Settings → Agreement terms (versioned with the supplier clauses). One
  agreement per forwarder. Adds docs/reference/freight-forwarder-agreement-example.docx.

- Default eBay Products to active listings, count unique listings separately from variations, and retain historical records behind explicit filters. Sales imports no longer activate historical variations. Preserve mappings and sales; refresh listings once after deployment. No new migration.

- Fix eBay identities across SKU changes; migration 0035 archives exact duplicate consolidation, preserves sales references and flags conflicting mappings. Add sync summaries, automatic resumable history, unique pending jobs, worker recovery and paused quota retries. Keep two sync actions, administrator account labels and Products Review Links tab. Retain the manual listing form with clear wording. See docs/EBAY_SYNC_REVIEW.md.

- Reuse the existing eBay Production keyset with REST-only read-only connectivity probes:
  Inventory/Offers listings and Fulfillment orders. Add sell.inventory.readonly consent,
  retain old token scopes during refresh, and allow individually selected diagnostic checks.
  OAuth grants and callback verification make one attempt; authentication/quota failures
  stop immediately. Legacy listing imports, mappings, sales and other channels are preserved.
  No additional migration; existing migration 0034 remains required. Live tests need server
  credentials; no production configuration changes or restarts were performed.

- Verify seller OAuth using a one-order REST Fulfillment read, removing mandatory Trading
  GetUser and its 518 quota blocker. Server keysets override saved UI credentials;
  EBAY_RUNAME is distinct from an optional HTTPS EBAY_REDIRECT_URI callback. Configuration
  validates at startup. Explicit reconnection preserves mappings/history without guessing
  seller identity; migration 0034 allows absent identity and records a keyset fingerprint.
  Add bounded A–F read-only diagnostics, safe error codes and no auth/quota retry loops.
  New keysets require seller consent again. Production deployment and live API acceptance
  remain pending; exact dev tests, production preparation and rollback are in docs/EBAY.md.

- Capture requested eBay Trading error fields in server-side JSON diagnostics:
  ErrorCode, ShortMessage, LongMessage, SeverityCode and optional CorrelationID.
  Browser errors remain compact; unrelated XML response fields are excluded.

- eBay Trading failures now identify the failing call and numeric API error codes.
  Seller identity errors are no longer mislabelled as listing failures; raw response
  messages, tokens and seller details are excluded from diagnostics.

- Correct order planning to omit specification inputs; retain production requirements.
  Use combined amount/unit payment controls, persist percentage labelling fees, and validate
  deposits (including explicit zero) and lead time with specific messages. Fix Incoterm and
  attachment required markers. Restore all five Stock sales columns and channel status rows.
- Administrator eBay setup wizard: HTTPS-only encrypted developer configuration, masked
  editing, official OAuth continuation and reconnect/disconnect preserving history. Migration
  0033 adds encrypted configuration and an amount-defaulted order labelling fee mode.
  Server-only encryption key and live seller authorisation remain required; see docs/EBAY.md.

- Automatic Products search/filters; compact shipment and order fees; product specifications
  optional during planning and required/prefilled at production; planning attachments hidden;
  required supplier marker, field-specific browser validation and safe server error fallback.
- Separate UK eBay reporting integration (migration 0032): encrypted OAuth, Products tab,
  explicit audited mappings, durable sync queue, historical/incremental order imports and
  net-sales reporting across all five Stock periods. Ambiguous refund quantities require
  reconciliation; incomplete or unmapped sales show Unavailable. No physical stock deductions.
  See docs/EBAY.md for credentials, developer setup, API limitations and live acceptance.


- **Empty inventory aliases**: zero-quantity historical snapshots no longer trigger Stock
  unmapped warnings or inventory exceptions. Reserved, inbound and unfulfillable quantities
  still require review; zero-stock unlinked live listings remain in Review Links. Historical
  records and confirmed mappings are preserved; diagnostic counts use the same criterion.

- **Products/Stock refinements**: remove the Amazon Listings tab, add confirmed FBA/FBM
  filtering, derive displayed status from Amazon, remove editable lifecycle status and
  retain separate archive/restore. Manually maintained products and mappings are preserved.
- **Consistent inventory reconciliation**: read-only scoped link/physical-pool resolution
  fixes missing legacy-bridge warnings; only real unresolved inventory counts. Review Links
  includes corresponding inventory exceptions. No guessed or automatically persisted links.
- **Cleaner Stock and help**: Master SKUs link directly to products; redundant labels/links
  and forecast footer removed. Help & Guide is available in the signed-in profile menu.
  A read-only saved-data/count diagnostic supports deployment validation. No schema changes.

- **Unified Products UI**: one Products navigation destination, a compact Master Product
  list and retained Amazon listing view (FBA/FBM, unlinked, inventory and archive controls).
  Existing Amazon Products URLs redirect with filters preserved. Row/detail actions use
  one gear menu with Stock visibility and accessible hover/focus tooltip.
- **Searchable marketplace selectors**: paginated SKU/ASIN/Item ID/name/GTIN search,
  meaningful fulfilment/marketplace labels, keyboard selection and loading/empty states.
  Unknown/internal account placeholders are omitted. Native fallback remains available.
- **Mapping review**: validated GTIN suggestions precede ASIN-context and SKU suggestions;
  identifier/attribute conflicts require an audited reason. Confirmed links and hard
  inventory-pool protections remain. No stock calculation, Amazon API or schema changes.

- **Simpler Master Products**: independent products, optional Product Groups, compact
  creation/editing and direct Amazon/eBay link/unlink actions replace family/category/
  variant interfaces. Barcode integrity and audit history remain; old metadata is retained.
- **Master stock visibility and identity**: Show in Stock belongs to the master product;
  Stock displays Master SKUs with original Amazon quantities and deduplicated physical pools.
  Unmapped inventory remains available for review. Existing Amazon retrieval is unchanged.
- **Master-only orders and shipments**: stable local references reuse existing workflows,
  capture product identity and preserve historic SKU references. Amazon customer-sales
  refreshes retain captured product identity and original marketplace SKU fields.
- **Migration 0031**: adds groups/barcodes/visibility, optional legacy family relationship,
  operational references and PO/sales product snapshots, with safe retained-data rollback.
  PLAN.md section 14 documents the simplified architecture and remaining manual mapping.

- **Master Product Catalogue**: Products dropdown opens the central catalogue or the
  existing Amazon Products page. Families, sellable variants, unique Master SKUs,
  validated GTINs/exemptions, measurements, image URLs and additional attributes;
  searchable/filterable/paginated listing, product editing and non-destructive archiving.
- **Marketplace reconciliation**: scoped Amazon/eBay listing identities, explicit mapping,
  conflict reasons, suggested matches, rejection and before/after audit history. Existing
  Amazon sync feeds a separate local mirror without external writes or overwriting mappings;
  eBay supports manual entry and transactional CSV import, with no live API claimed.
- **Catalogue migration `0030`**: five new tables, nullable SKU and shipment-line master
  references, historical child Amazon listings copied as unmapped with UNKNOWN regions.
  Existing inventory pools and references stay intact; new shipment lines capture confirmed
  identity and preserve it on edit. PLAN.md section 14 is the architectural source of truth.

- **Inventory Manager permissions**: Returns navigation hidden and direct requests denied;
  other roles and modules retain their permissions.
- **Required shipment forwarder**: new shipments require a forwarder with an explicit
  validation message; assigned forwarders cannot be cleared. Historical records without
  one remain editable and accessible.
- **General shipment attachments**: multiple private PDF, Word, Excel and image documents,
  optional type, uploader/date, view/download and authorised deletion replace dedicated
  signed uploads. Migration `0029` preserves signed documents and their storage paths;
  freight agreement generation remains available. Types/content and 10 MB limits are checked.

- **Shipment cost summary**: one live breakdown below all destination cards, with actual
  destination names and shared fees counted once. Details costs move below destinations;
  redundant top cards and the listing's aggregate ETA are removed, retaining destination ETAs.
- **Pickup suggestions**: structured EXW/free-delivery and FOB order terms suggest collection
  requirements; unclear terms require a choice, users can override, and edits retain their choice.
- **Freight agreements**: Download PDF/Word and document titles no longer say Draft. Private
  signed-document uploads (PDF/JPG/PNG, 10 MB) show filename/date and upload status; confirmed
  replacement rejects stale forms. Migration `0028` adds metadata without changing historical
  shipments. Existing authenticated shipment viewing/editing permissions apply.

- **Refined order forms**: four equal desktop production fields; mandatory product name,
  colour, size and material, with editable catalogue prefills and server validation.
- **Refined shipment creation**: Sea default and inherited destination methods; shared
  forwarder, compact pickup radios/address, payment choices with required Other wording,
  and USD/percentage fee controls. Both new percentage fees use freight only. Notes,
  tracking, divisor and agreement service-terms inputs are removed from creation.
- **Automatic freight weights**: carton group totals, destination max(total gross, total
  volumetric), automatic agreed weight until manually overridden, reset control and live
  costs. Sea uses 6000; historical calculations and overrides remain preserved.
- **Tracking per carton**: add/edit after saving, tracked/missing indicators, pagination,
  existing permissions and preserved historical tracking. Carton count/size changes require
  removing assigned tracking first. Migration `0027` adds nullable fields and constraints;
  existing fees, notes, terms, destination forwarders and statuses stay intact.
- **Validation**: desktop/mobile browser checks, catalogue attributes, pickup/payment rules,
  fees, tracking, weight overrides, historical data migration and agreement rendering.

- **Independent agreement downloads**: separate Supplier Agreement PDF and Word buttons,
  rendered in memory without uploads-volume writes. Failures show actionable messages and
  log only exception types and call locations. A read-only diagnostic checks both renderers
  inside the deployed container; the reported production error still needs deployment verification.
- **Order fixes**: inactive and unlisted internal child SKUs can be ordered without changing
  inventory filters. Completion warnings appear after attempted completion; Mark ready leads
  to Create shipment and actual completion still enforces allocation and receipt checks.
- **Shipment freight**: destination forwarders and Air/Sea/Road/Rail/Other methods, per-carton
  volumetric and chargeable weights (default divisor 6000), agreed overrides, USD/kg rates and
  persisted freight charges. Pickup is charged once; platform fees are None, fixed USD or a
  percentage of freight plus pickup. Other destinations do not add Storage.
- **Amazon Reference ID**: stored separately from the FBA Shipment ID; refresh uses Amazon's
  2024 API and cached plan identifiers. Missing identifiers/API failures allow manual entry
  and retry. The form confirms replacement of entered values.
- **Freight Forwarder Agreement (Draft)**: editable shipment-specific service/payment terms,
  independent PDF and Word downloads, destination goods/cartons/weights/rates, shared fees
  once, and signatures for all forwarders. Migration `0026` adds nullable fields and Other
  destinations without inventing historical charges or changing existing statuses.

- **Expected ready date is calculated**: deposit paid date + production lead time; before payment,
  an approximate date from the order date is marked estimated. Live preview on the production/edit
  form, updated dates on order and SKU pages, the agreement and Asana. Migration `0024` fills missing
  lead times from existing dates without changing those dates.
- **Domestic delivery** appears and is saved only for EXW with free delivery to the forwarder Yes.
  Payments keep the Balance due dropdown (default Before shipment), with fewer helper lines.
- **Attachments**: paperclip heading, drag/choose drop zone, removable selected files, Upload button
  and progress, metadata rows and download/delete icons. Failed uploads keep selected files and show
  the server's validation error; deletion permissions remain unchanged.
- **Agreement cartons are optional**: missing details are to be confirmed by the Supplier in writing
  before shipment; the 60 cm maximum and heavy-package labels above 15 kg remain. Shipments still need
  complete carton details, prefilled where available.
- **Shipping wording** covers EXW collection, EXW free delivery to the nominated forwarder, and FOB.
  Shipping responsibilities uses the same wording. Migration `0025` creates a new saved terms version
  with these shipping clauses, preserving other clauses and historical versions. Payment wording uses
  the agreed Balance due rule; Balance paid on remains the actual date.

- **Supplier Agreement** for EXW and FOB orders replaces the old purchase agreement: modelled
  on the reference agreement (same sections and style), made entirely from the app's data so
  nothing is typed by hand. Parties (supplier record, company profile, and for EXW with free
  delivery the freight forwarder or "To be advised by the Buyer in writing"); product details
  per line (short name, colour, size, material, quantity, multi-packs as sets × pack =
  pieces); prices, fees, sample cost and order total; payment terms written out from the
  deposit and balance; lead time, shipping terms, domestic delivery time and delivery address;
  cartons and a barcode instruction per SKU; the standard terms with only the shipping clause
  for the incoterm; and a signature table. Every page has "PO-… · Supplier Agreement · Page X
  of Y" and the logo. **PDF** (to sign) and **Word** (to edit) from the same data, stored as
  timestamped order attachments and logged. A **checklist** on the order page blocks it until
  everything it needs is filled in, and the totals are checked to add up. **DDP** orders show
  "DDP agreement template coming soon".
- **Settings → Agreement terms** (super admins edit, admins read): the standard clauses,
  saved as numbered versions; each agreement prints the version it used.
- **Suppliers**: business registration number (warns if it isn't a USCC's 18 characters),
  authorised representative and designation.
- **Move to production**: our freight forwarder in China (EXW with free delivery), port of
  loading (FOB), production lead time (pre-filled from the dates), domestic delivery time,
  when the balance is due, the sample cost (N/A or an amount, added to the order total), and
  per line a short product name, material (from Amazon's catalogue where known), colour and
  size.
- Migration `0023`.
- **Returns tab** (after Shipments, every role): Amazon customer returns (FBA and FBM) for UK
  and France, whatever marketplaces are switched on (`RETURNS_MARKETPLACES`, default UK,FR).
  Summary cards per marketplace (returned in the last 7 / 30 / 90 days and the return rate:
  units returned ÷ units sold in the same period), the most returned SKUs with thumbnails,
  rate and most common reason, reasons and condition bars, and the list with filters
  (marketplace, period, SKU, reason). SKU pages get a Returns section. Synced daily at 06:30
  (last 45 days); `python -m worker.jobs backfill_returns` loads 12 months once. No buyer
  details are kept.
- **Tags** in the account menu: one place for every tag, with its colour and how many goods
  suppliers and freight forwarders use it. Add, rename and recolour (anyone who edits
  suppliers); delete (super admins, the confirmation says how many items use it). Tags are
  shared and generic (`tags`, `tag_links` with an entity type), so freight forwarders can be
  tagged too, and SKUs or orders later. Existing supplier tags were moved across (migration
  `0021`; the old tables stay until a later release). The supplier filter works for both types.
- **Read-only role**: sees Overview, Stock, Shipments, Orders, Returns, Products, Suppliers and
  Tags, with no buttons for changes and no Settings; the server refuses any change from it.
  In the role picker; can't be an order's assignee. Super admins change anyone's role (other
  super admins too), never their own, and there's always a super admin.
- **Amazon shipments panel**: every issue is its own pill (wrapping on a phone) instead of one
  pill and "+1"; a shipment not yet shipped and without tracking shows both "Not shipped" and
  "Missing tracking IDs" (with tracking: only "Not shipped"). The dot takes the most serious
  colour.
- **One menu open at a time** everywhere (`static/menus.js`): opening a menu, dropdown, picker
  or calendar closes any other; an outside click or Escape closes it.
- **Asana**: the task is ticked off and moved to the Done section (`ASANA_DONE_SECTION`, or a
  section called "Done" or "Completed") only when the order is Completed with everything
  received or a recorded shortfall. Before, it was also ticked off when an order was
  cancelled or forced to Completed for testing, and it moved to a section named like the
  status ("Completed"), so a "Done" section was never used.
- **Tests show live progress**: `scripts/test.sh <env>` runs the suite with a progress bar
  (percentage, count, current file) that moves as each test finishes.
- The deploy script says when it couldn't ask GitHub about CI (e.g. no token) rather than
  that CI failed.
- Migrations `0020` (Read-only role), `0021` (shared tags), `0022` (`amazon_returns`).

## v0.4.1 (2026-10-07)

- **Production deploys check CI**: `scripts/deploy.sh prod` asks GitHub whether exactly the
  commit being deployed passed all three checks (tests, migrations, security), and refuses if
  not (or while they're still running). It uses a read-only token (only "Actions: Read-only"
  on this repository) from `/etc/homiely/github-token` on the server, never from the
  repository; the guide explains how to make one. CI now also runs on pushes to `main`, so a
  release commit gets its own run.

## v0.4.0 (2026-10-07)

- **Backups** (`scripts/backup.sh <env>`): the database (compressed `pg_dump`) and the uploaded
  files, in `/opt/backups/<env>/<date_time>/` with checksums; production's are also copied to
  Google Drive with rclone ("Homiely Insights Backups"). Kept: the newest of each of the last 14
  days and 8 weeks, on the server and in Drive. Nightly at 02:30 UK time, before every
  production deploy and before a production restore. Logged; the super admins are emailed if a
  backup or its upload fails.
- **Settings → Backups** (super admins): the last backup's time and size, its Google Drive copy,
  a failed attempt, and the newest backups on the server.
- **Restore** (`scripts/restore.sh <env> <backup>`): type YES to go ahead; production also needs
  `--i-understand-prod` and is backed up first. Old database-only backups still restore.
- **Two environments on the server**: production (`/opt/homiely-insights`, unchanged data) and
  **dev** (`/opt/homiely-dev`, `dev.inventory.homiely.com`), each with its own database, files,
  `.env`, passwords and secrets. `APP_ENV` (required): outside production an orange **DEV**
  banner on every page, email only to `MAIL_REDIRECT_TO` (or links on screen), Asana off or a
  sandbox project (`ASANA_ENABLED`), no Amazon timetable (`SYNC_ENABLED`; a one-off sync with
  `python -m worker.main --once`). Dev has hard memory limits and a small database so it can
  never starve production.
- **Edge proxy** (`deploy/edge`, `/opt/homiely-edge`): one Caddy for both addresses with automatic
  HTTPS, on a shared Docker network; dev has a browser password before the app's login.
  Production's built-in Caddy goes. A staging copy can be added the same way later.
- **Refresh dev from production** (`scripts/refresh_from_prod.sh dev`): production's latest backup
  into dev, with confirmation; never into production. Afterwards every account is
  mail-blocked (no email can reach a real person) and orders forget their Asana tasks.
- **Deploys** (`scripts/deploy.sh <env> <ref>`): dev deploys the dev branch; production a release
  tag from main: backup first (stops if it fails), build, database upgrade, health check, and
  on failure the previous version is put back and the restore command printed. `--rehearse`
  runs a release on dev with a fresh copy of production's data first.
- **Safer database changes**: an upgrade that drops a table or column is refused unless named
  (`--allow-destructive REV`); migrations 0013-0015 got real downgrades, so every change can
  be undone. "Expand, then contract" rules in the guide.
- **Data volumes are external**, so `docker compose down -v` can't delete them (production keeps
  the same volumes).
- **Checks on GitHub** (on pushes to dev and pull requests to main): tests; every migration up,
  down and up again on an empty Postgres; pip-audit, Bandit, Gitleaks and Trivy. Dependabot
  for Python packages, the Docker image and the Actions. `main` changes by pull request.
- Migration `0019` (`users.mail_blocked`).
- WeasyPrint 70 (a security fix for the PDF library).

## v0.3.0 (2026-10-06)

- **Stock status** (days of cover): every SKU gets a red / orange / green status from its
  pipeline (Amazon available + reserved + inbound, plus storage, transit and production,
  0 for now) divided by its daily sales rate: red under 60 days, orange under 90. Also its
  run-out date, order-by date (run-out − 60 days) and suggested order (enough for 150 days
  of sales, minus the pipeline, rounded up). No recent sales: green, "no recent sales".
  Low-confidence forecasts show "check manually". `LEAD_TIME_DAYS` / `TARGET_COVER_DAYS`
  settings (defaults 60 / 90).
- **Overview** (every role): health counts, an "Action needed" list (most urgent first), a
  sales trend chart, top movers (30 days vs the previous 30) and the top 5 best sellers.
  The chart has controls that update it in place: Show (units sold / sales in £, including
  VAT), Period (7 days to 1 year; weekly points beyond 3 months) and Product (all, or one SKU),
  with the period total next to the title.
- **Stock tab**: search box, sort (low stock first / best selling first), a status dot on each
  card (the full status is on the SKU page and Overview), "Forecast (90 days)", boxes
  Avail · Resv · Inbound · Unfulf. · Storage · Transit · Production, and a "Units sold" table
  per channel (Amazon · eBay · TikTok Shop × 7d · 30d · 3m · 6m · 1y).
- **SKU page**: GTIN (or EAN / UPC) from the Catalog Items API, refreshed daily; a Stock status
  box; the same "Units sold" table; the "Recent stock updates" table is gone.
- **Sales channels**: `daily_sales` has a `channel` (amazon / ebay / tiktok; existing rows are
  Amazon). Totals, forecasts and status use all channels combined (Amazon only, so far).
- **Settings** moved from the top bar into the account menu, above Log out (admins only).
- **Sales trend chart**: bars for daily points, a straight line for weekly ones, y-axis from 0,
  readable date labels and tooltips; a fixed-height box so it's never cut off. The Product
  control is now a picker with thumbnails, titles and a search box.
- **Thumbnails** (32px) in Action needed, Top movers and Best sellers.
- **Product pictures**: a SKU always shows its own ASIN's UK MAIN image (or a placeholder);
  an old picture is no longer kept when the catalog has none, and only the listings report
  can change a SKU's ASIN. New `scripts/check_sku_image.py` explains any SKU's picture.
- Migrations `0007` (`skus.gtin`, `skus.gtin_type`) and `0008` (`daily_sales.channel`).
- **Suppliers** (account menu, admins and super admins): one list of goods suppliers and freight
  forwarders with type filter and search; add, edit, deactivate / reactivate (never deleted).
  Goods suppliers have a default currency (USD / CNY / GBP) and production days.
- **Orders tab** (replaces the Production placeholder; `/production` redirects): purchase orders
  with automatic PO numbers (`PO-YYYY-NNN`, per year), supplier, dates, currency, lines (SKU
  picker with pictures, units, unit price, optional cartons and planned UK / FR / Private split
  with the unallocated remainder), deposit and balance with paid dates, notes, packaging notes
  and attachments (PDF / JPG / PNG, 10 MB, stored in the uploads volume). Statuses Draft →
  Confirmed → In production → Ready → Partly shipped → Shipped → Closed, or Cancelled, with a
  history of who changed what and when; only drafts can be deleted. Inventory managers can
  view orders only (enforced by the server).
- **Production on the Stock tab**: units on Confirmed / In production / Ready orders minus
  shipped units fill the Production box (linking to those orders) and count in the pipeline
  for days left and status. SKU pages list their **open orders**.
- **Seasonal forecast**: forecast = base rate × seasonal factor × days. The factor compares the
  same upcoming window with the 180 days before it in up to 5 past years (recent years count
  more), capped to 0.5–2.5; 1.0 with under a year of history or too few sales. Confidence High
  drops to Medium without a usable season or when the factor is capped. The SKU page shows the
  base rate, same period last year, last year's daily average and the factor.
- **backfill_sales** goes back up to 5 years (`backfill_sales [years]`), newest month first,
  stopping when Amazon refuses older dates or after 6 empty months, and reports where the
  history now starts (also shown in Settings → Amazon sync).
- **FBA / FBM tag** on Products rows, from the listings report's fulfillment channel
  (`skus.fulfillment_channel`, refreshed daily).
- **Icons**: one Lucide set (settings gear, factory for Suppliers, log-out, search, …). Stock tab
  toolbar: compact search with a magnifier and a sort pill side by side.
- The SKU picker is now shared (`app/static/picker.js`) by the Overview chart and order lines.
- Migration `0009` (suppliers, purchase orders, lines, history, attachments,
  `skus.fulfillment_channel`).
- **Simpler order statuses**: Draft → In production → Shipped → Completed, or Cancelled. Existing
  orders moved (Confirmed / Ready / Partly shipped → In production, Closed → Completed); the
  history keeps the old entries. Shipped is set automatically when every unit is on a shipment,
  Completed when all those shipments are received (admins can also complete by hand); "120 / 300
  shipped" shows while in production. Orders with shipments can't go back to Draft, be cancelled
  or drop below the units already shipped.
- **Payment dates**: the deposit and balance can't be paid before the order date, nor the
  balance before the deposit (checked in the browser and on the server).
- **Shipments tab** (replaces the placeholder): automatic `SH-YYYY-NNN` numbers; created from the
  tab or with **Create shipment** on an order; forwarder and reference; destination Amazon UK /
  Amazon FR / Private UK; contents pre-filled with what's left (or the planned split), never
  more than is left; cartons, size and weight from the order's packing details; mode, vessel,
  voyage, dispatch date and ETA (dispatch + 60 days); courier and pasted tracking numbers as
  tracking links; FBA shipment ID for Amazon destinations; notes. Statuses Booked → In transit →
  Delivered → Received, or Cancelled, with history. **Mark received** records the units that
  arrived (shortfalls highlighted); Private UK units go into the storage ledger. The list puts
  shipments on the way first with an ETA countdown (overdue in red), filters and search.
- **Stock tab**: Storage (storage ledger), Transit (shipments not yet received) and Production
  (In production orders not yet shipped) are real figures and all count in the pipeline. After
  each inventory sync the app asks Amazon (Fulfillment Inbound API) about FBA shipments; once
  Amazon counts one as inbound it leaves Transit, so nothing is counted twice. Amazon-bound
  shipments without an FBA shipment ID stay in Transit with a warning. Transit and Production
  link to the shipments and orders. SKU pages list shipments on the way.
- **Products**: only FBA SKUs by default; **Show FBM** includes FBM ones.
- **Overview → Action needed**: rows show days left and "Suggested order: N units" (dates are on
  the SKU page).
- Shipments are created and edited by super admins and admins; inventory managers can view.
- Migration `0010` (order statuses, `shipments`, `shipment_lines`, `shipment_tracking`,
  `shipment_history`, `storage_movements.shipment_id`; the unused v0.1 shipment tables are
  replaced).
- **Order stages** (replacing the automatic Shipped / Completed above): Finding supplier → In
  production → Shipped → Completed, or Cancelled; Draft orders became Finding supplier. Statuses
  change only through confirmed, logged actions; the status filter, badges and history use
  exactly these five.
  - **+ New order**: a short form (SKUs and units, who finds the supplier, optional target unit
    price and date, notes). The PO number is given on saving.
  - **Asana**: a "Source: PO-… – SKU × units" task for the assignee in the configured project,
    with a link back and the target date as due date; **Open in Asana** on the order. If Asana
    isn't set up or fails, the order is still saved, with a warning and **Retry Asana**.
  - **Move to production**: the full form, pre-filled; **Submit order** needs a supplier, order
    date, currency and every unit price, moves the order to In production and comments on and
    completes the Asana task.
  - **Mark as shipped** (then **Create shipment**), **Mark as completed** (suggested once all
    shipments are received), **Cancel order** (finding supplier or in production).
  - **Download agreement**: a purchase agreement PDF (WeasyPrint) from the editable
    `app/templates/agreement.html`.
  - **Stock**: Production = In production and Shipped orders minus units on shipments;
    orders finding a supplier count nowhere and show on SKU pages as "Planned (finding
    supplier)". Shipments are created from Shipped orders.
  - **Permissions**: anyone can start an order; super admins and admins do everything;
    inventory managers can fill in and submit the orders assigned to them, but can't cancel,
    delete or change other orders (enforced on the server).
- New settings `ASANA_PAT`, `ASANA_WORKSPACE_GID`, `ASANA_PROJECT_GID`. The Docker image now
  includes the libraries WeasyPrint needs.
- Deploying now applies database changes before restarting (`build`, `alembic upgrade`, `up -d`).
- Migration `0011` (order statuses, assignee, targets, Asana task link; supplier, order date,
  currency and unit prices may be empty until an order moves to production).
- **Super admins on orders**: **Change status** to any status, backwards too (confirmed in a
  window showing current and new status, logged, nothing lost). **Delete order** at any status
  (super admins only; a window lists what goes and needs the PO number typed): deletes the
  Asana task (warning with its link if that fails), the order's shipments and attachments, and
  reverses in the storage ledger any units its received shipments added to storage.
- **Suppliers** in the menu for everyone: all roles view, add and edit; admins deactivate; only
  super admins delete, and only suppliers no order or shipment uses.
- **Company profile** (Settings, super admins): legal and trading name, company and VAT
  numbers, address, contacts and the authorised signatory; used as the buyer on agreements,
  with a warning on Download agreement while it's incomplete.
- **Move to production**: required **incoterm** (EXW / FOB / DDP, with hints), free delivery to
  our forwarder (EXW), and **customisation**; shown on the order page and in the agreement.
- **DDP orders**: no shipments; Mark as shipped asks for dispatch date and ETA; units count as
  Transit until completed; on completion Private UK units go into storage (reversed if a super
  admin moves it back).
- **Currency**: USD by default on the production form (still editable); every price field
  shows its symbol ($ ¥ £) inside the box, the deposit % or symbol; target price in USD.
- **Form controls**: inputs, selects, the SKU picker and buttons share one 40px height, set once
  in `base.html`; the closed SKU picker shows a smaller picture and just the SKU.
- **Colour and size** for each SKU from the Catalog Items API attributes (refreshed daily),
  shown in the agreement's lines.
- Migration `0012` (`company_profile`; incoterm, free delivery, customisation and DDP dates on
  orders; `storage_movements.order_id`; `skus.colour` and `size`).
- **Permissions by role** (checked by the server, controls hidden): inventory managers run the
  whole process on any order (create, Move to production and Submit, Mark ready for shipment,
  shipments, receiving, Mark as completed) and add / edit suppliers, but once an order is
  submitted its unit prices, currency, supplier, incoterm, deposit and payment dates are
  read-only for them (and they can't add or remove SKUs); they can't cancel or delete. Admins
  do everything except delete and move a status backwards. Super admins do everything.
- **Shipped is now "Ready for shipment"**: Finding supplier → In production → Ready for shipment
  → Completed, or Cancelled. Existing orders and their history were renamed. Button: **Mark
  ready for shipment**.
- **DDP delivery addresses**: a DDP order needs a full address with postcode for each
  destination in its planned split (Private UK pre-filled from the company profile); shown on
  the order page and in the agreement.
- **Label and packaging notes** pre-filled on Move to production: one line per SKU with its
  barcode (the FNSKU when it differs from the ASIN, otherwise the GTIN / EAN), kept in step
  with the lines until you edit them; the standard export carton text.
- **Activity log** for orders and shipments, replacing the status history: creation, status
  changes, every field change (old → new), Asana, shipments, receiving and attachments, with
  who and when. Newest first, with Show all.
- **Shipments with several destinations**: each destination (leg) has its own address, FBA
  shipment ID (with a lookup that fills the fulfilment centre code), contents, carton sizes
  (with carton, weight and CBM totals), courier, tracking, ETA and status (Booked → In transit
  → Delivered → Received). The shipment's status follows its legs ("2 of 3 received").
  Receiving is per leg; Private UK units go into storage. Transit counts legs not yet received
  (minus Amazon legs Amazon already counts as inbound). Existing shipments became one leg each.
- Migration `0013` (order status rename, DDP addresses and label notes, `shipment_legs`,
  `shipment_carton_groups`, `activities`; old shipment columns and history tables moved in and
  dropped). It can't be downgraded: take a backup first.
- **Products tab for super admins and admins only**: hidden from inventory managers and refused
  by the server (with "Show in Stock" and archiving). They still open SKU pages from Stock
  cards, orders and shipments (read-only), with a link back to Stock.
- **Order fees**: a labelling fee and a platform fee (e.g. Alibaba) under Payments, in the order
  currency, 0 by default. Order total = goods + fees; the deposit and balance use the full
  total. Shown on the form, the order page and the agreement (only fees above 0). Locked for
  inventory managers after Submit, like prices; changes are in the activity log.
- **DDP delivery destinations** replace the three DDP address boxes: one row per destination
  (from the planned split, or **+ Add destination**) with the address (Private UK from the
  company profile), the FBA shipment ID for Amazon (required; **Look up** fills in the
  fulfilment centre and an address used before) and the units per SKU. A ready DDP order's
  units count as Transit until each destination is received (Amazon ones drop out once Amazon
  counts them as inbound); **Mark received** per destination on the order page puts Private UK
  units into storage. Completing a DDP order no longer adds storage by itself.
- **Asana: one task for the whole order**. It stays open until the order is completed (or
  cancelled) and gets a comment at each stage: submitted (supplier, incoterm, lines, fees,
  total, ready date, link), ready for shipment, each shipment created or changed (every
  destination's address, FBA ID, units, cartons, tracking and ETA), each destination received
  (with any shortfall), and completed (a summary, then ticked off). Its description keeps a
  Shipments (or DDP Deliveries) section up to date, and it moves to the project section named
  like the order's status, if there is one. Comments that don't go through wait on the order
  with a **Retry Asana** button; nothing ever stops because of Asana. Tasks the old Submit
  ticked off are re-opened for orders not yet completed (`scripts/reopen_asana_tasks.py`).
- **Suppliers**: no more default currency or production days. Orders start in USD and the
  expected ready date is typed on the order. (The columns stay in the database, unused.)
- **FBA shipment ID required** for every Amazon shipment destination and DDP Amazon delivery
  (it starts with FBA; checked in the browser and on the server). Older ones without it show
  **FBA ID missing** and must get one on their next edit.
- Migration `0014` (fees, `asana_pending`, `ddp_destinations`, `ddp_destination_lines`; existing
  DDP orders get destinations from their split and addresses, which then go). It can't be
  downgraded: take a backup first.
- **Target price per SKU**: the New order form's lines are SKU · Units · Target unit price
  (optional, USD). Existing order-level targets were copied onto each line. Shown per line on
  the order page, in the Asana task and next to the agreed price on the production form.
- **Change status checks forward moves** like the normal buttons: Finding supplier → In
  production opens the production form; a DDP order going to Ready for shipment opens the
  dispatch / ETA window; Cancelled needs no live shipments. Super admins can tick **Override for
  testing** with a written reason instead: the order gets a **TEST** badge, the reason goes in
  the activity log, and it's left out of Stock, Production, Transit, forecasts and the
  Overview. Pages cope with the details such an order lacks (no agreement until it has them).
- **Dates are DD/MM/YYYY everywhere**: on every page and in Asana comments, and typed that way
  in every date field (with a "DD/MM/YYYY" hint), checked on the server with clear messages.
  New rules: the expected ready date not before the order date or the day the order was
  created; a shipment not dispatched before the order was marked Ready for shipment.
- **Platform fee as % or amount**: a toggle next to it (% of the goods total, or a fixed
  amount), with the worked-out amount shown; used in the total, deposit, balance and agreement.
- **DDP destinations**: switching a row to Amazon clears its address (ready for the FBA-based
  one); back to Private UK fills in ours again. New rows start with the units not yet on the
  rows above, and too many units for a SKU are flagged as you type (and refused on saving).
- **Double submits**: one click saves once. Buttons disable with a spinner after the first
  click, and every form that creates or changes something carries a one-time token, so a
  repeat (double click, resent request) gets the first result instead of a second order,
  shipment, supplier, invite or receipt. `scripts/find_duplicate_orders.py` lists possible
  duplicates made before this (nothing is deleted).
- **Shipments**: no shipment-level ETA; each destination has its own, required (the list shows
  the earliest–latest range, Asana each destination's). Every destination with units needs at
  least one carton size with the number of cartons, L × W × H and weight, all above 0. New
  destinations start with what the ones above them haven't taken, and follow them as they
  change until you type your own.
- Migration `0015` (line target prices, `is_test`, `test_reason`, `ready_at`,
  `platform_fee_type`, `form_submissions`; legs without an ETA get their shipment's). It can't
  be downgraded: take a backup first.
- **Date picker**: every date field has a small calendar button at its right edge (flatpickr,
  served by the app itself, d/m/Y, weeks from Monday; typing still works). The hint lines under
  date fields are gone: the DD/MM/YYYY placeholder stays in the box.
- **Live checks**: date rules (expected ready ≥ order date; payments ≥ order date, balance ≥
  deposit; dispatch ≥ the day the order was ready for shipment; each ETA ≥ dispatch) and units
  limits (DDP destinations, shipment legs) are checked as you type or pick: a short red message
  under the field, and the save button is off until it's fixed. The server still checks.
- **Order lines by stage** on the order page: finding a supplier shows units and target price;
  in production adds unit price and line total; ready for shipment and later add shipped and
  remaining. The New order form lost its "target prices are per line" note.
- **Production form lines** line up: SKU, Units, Unit price and Line total share one row at the
  same height; the "Target $5" hint no longer pushes the price box up.
- **Units hints** under each SKU's units box on DDP destinations and shipment legs: "of 500
  total" on the first, "200 remaining" on later ones, kept up to date as you type.
- **Completing an order** needs every unit accounted for: on shipment legs (DDP: delivery
  destinations), all received. Otherwise Mark as completed is off and the order page lists
  what's missing with links to fix it (Change status follows the same rule). Admins and super
  admins can **Complete with shortfall** with a reason: the units never shipped / received are
  recorded per SKU on the order and in the activity log, and drop out of Production and
  Transit.
- Migration `0016` (`shortfall`, `shortfall_reason` on orders).
- **Stock boxes, exactly**: **Inbound** is Amazon's own figure, never changed by anything in the app (creating, receiving or completing). **Transit** is only units on their way to our storage unit (Private UK shipment destinations and DDP deliveries) not yet received; Amazon UK / FR shipments never count there (Amazon reports them in Inbound), so the "Amazon counts it" adjustment and the Stock card's missing-FBA-ID Transit warning are gone. **Production** is units on in-production and ready orders not yet on a shipment destination (or DDP delivery destination). **Storage** is the ledger, as before. The pipeline (days left, status) is Amazon available + reserved + inbound + storage + transit + production.
- **Overview → Action needed** has two panels: **Stock** (as before) and **Amazon shipments**: FBA inbound shipments that need attention (overdue, receiving discrepancies, missing tracking, receiving stalled, not marked as shipped), with our linked shipment and a Seller Central link, most serious first. Fetched with every stock update via the Fulfillment Inbound API 2024-03-20 (v0 for units received, and as a fallback) and cached. "All Amazon shipments look good ✓" when there's nothing.
- **Sales trend** starts on Sales (£) (30 days, all products, as before).
- Migration `0017` (`amazon_inbound_shipments`).
- **Action needed panels** are the same width and a fixed 420px high, side by side (stacked on
  phones at the same height). The header stays put and the list scrolls inside with a slim
  scrollbar; rows in both panels have the same padding and a 32px picture or icon.
- **Amazon shipment rows**: a status dot (red for missing tracking IDs, not marked as shipped or a
  receiving discrepancy; orange for overdue or receiving stalled; grey for information only) and
  a pill at the top right naming the most serious issue ("Missing tracking IDs", "Not shipped",
  "Discrepancy", "Overdue", "Stalled"), with "+1" for more; tap or hover for the full list. The
  rest fits on two lines on a phone.
- **Supplier tags** (goods suppliers only): a supplier can have several tags and a tag many
  suppliers. On the supplier form, type to search the existing tags or **+ Create tag**
  (freight forwarders don't show the field). The Suppliers list shows tag chips, a **Tags**
  filter (suppliers with any of the ticked tags) and **Sort** (Name A–Z / Recently added).
  **Manage tags** at the bottom: everyone who edits suppliers can rename a tag; only super
  admins delete one (the confirmation says how many suppliers use it; the suppliers stay). Tag
  changes are recorded in the supplier's activity log, shown on its form.
- **Supplier picker** on Move to production: a searchable list of active goods suppliers (name
  or company) with a tag filter at the top right; each option shows the name, company,
  city / country and tags. It loads as you type (the first 50 matches), so hundreds of
  suppliers stay quick; works with the keyboard and on phones. The **Add** button is gone:
  suppliers are added from the Suppliers menu only.
- Migration `0018` (`supplier_tags`, `supplier_tag_links`; activity entries can belong to a
  supplier).

## v0.2.0 (2026-10-05)

Web app basics, plus sales and forecasting (brought forward from v0.4).

- Login with email and password (session cookie, 30 days). Every page needs a login.
- Top bar: your **logo** (or "Homiely") links to the Overview; tabs **Stock**, **Products**,
  **Shipments** and **Production** ("Coming soon" pages for now), with the current tab
  highlighted; on very narrow phones they fold into a compact menu.
- **Overview**: a placeholder for future charts ("Charts coming soon").
- **Stock** tab: one card per SKU ticked "Show in Stock". Each card shows Amazon stock
  (available, reserved, inbound, unfulfillable; "Transit" and "In prod." are N/A for
  now), the units expected to sell in the next 60 days, and "Units sold in last" 7 days,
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
- **Users and roles**: super admin (everything), admin (everything except managing super
  admins), inventory manager (read-only Stock, Products and SKU pages). Controls are hidden
  and the server refuses them too. Existing accounts became super admins.
- **Invites** (Settings → Users: name, email, role): a single-use set-password link by
  email, valid 72 hours. Each user row shows the name and role; a gear menu offers the
  email, rename, change role (in a window), resend invite, disable/enable and delete
  (with confirmation; you can't delete yourself or the last super admin).
- **Forgot password**: always the same neutral message; super admins get a notification
  (the bell) and an email, press Reset, and the user is emailed a single-use 24-hour link,
  then a confirmation once the password is changed. Links are stored only as hashes.
  Login and forgot-password are rate-limited.
- **Top bar**: a notification bell with an unread count, a gear icon for Settings (admins
  only), and an account menu with your name, role and Log out.
- **Email** via SMTP (`SMTP_*` and `APP_BASE_URL` in `.env`), clean HTML with the logo. If
  email isn't set up, links are shown on screen with a Copy button instead.
- **Archive** SKUs on the Products tab with a small archive icon (asks to confirm first);
  archived SKUs are hidden from Products and Stock, and "Show archived" lists them with a
  restore icon.
- **Forecast confidence**: High / Medium / Low from days of history, sales volume, how
  steady sales are and days out of stock, with a plain-English footnote.
- **Phones**: every page fits a 360px-wide screen with no sideways scrolling; Stock boxes
  use short labels (Avail, Resv, Inbound, Unfulf., Transit, In prod.) with tooltips.
- `scripts/set_role.py`; `scripts/create_user.py` takes `--name` and `--role`.
- Migrations `0002`-`0006`. The `products` and `forecast_settings` tables are kept but unused.
- Caddy serves the app over HTTPS at `APP_DOMAIN`, with security headers.
- **Owner's guide** (`docs/GUIDE.md`): how the app works, every tab, users and roles, where
  things live, configuration, a step-by-step runbook, and how to release.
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


Dev-only unmapped eBay reset: preview/archive/remove unmapped variations and queue a fresh listing snapshot while retaining confirmed mappings and sales. Active summary excludes historical records. See docs/EBAY_SYNC_REVIEW.md for backup and reset commands. No new migration.
