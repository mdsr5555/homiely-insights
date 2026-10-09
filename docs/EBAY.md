# eBay reporting and UI improvements

Implemented on dev. Live seller authorisation is still required; automated tests use
mocked official responses and isolated databases. No live connection has been claimed.

## Setup

Administrators now open **Products > eBay Products > Connect eBay account / Setup**.
The two-step wizard saves the developer configuration, then starts official seller OAuth.
Client ID, Client Secret and RuName can be entered there over HTTPS; stored values are
masked, and blank fields keep the saved values. The configuration is encrypted in the
database and shared by the web process and worker; it overrides the equivalent environment
variables. Changing it requires seller reconnection. No password, seller token or encryption
key is requested in the browser. Configuration requires the existing administrator mapping
permission, an authenticated HTTPS session and a single-use setup nonce.

The server administrator must still configure a valid **EBAY_TOKEN_KEY** for both web and
worker. Without it, the wizard disables credential entry and explains the server setup.
The key never appears in a browser response. Keep separate keys per deployed environment.
`EBAY_SYNC_ENABLED` remains a server-managed opt-in for scheduled synchronisation.
Disconnect clears local seller tokens and pending jobs while retaining listings, mappings,
orders and sales history. Seller authorisation can also be revoked in eBay account settings.

Create an eBay developer keyset for the intended environment. Configure its OAuth RuName
with the HTTPS accepted URL `https://<this-environment-host>/ebay/callback`, and a declined
URL returning to `/ebay`. Complete eBay's production keyset activation and marketplace account deletion notification
requirements using an appropriately configured endpoint. This integration persists eBay data,
so do not select an exemption that claims no eBay data is stored. This repository does not
implement the account-deletion webhook; configure existing external handling before activating
a new production keyset. See [eBay keyset setup](https://developer.ebay.com/develop/guides/sell/get-started-with-ebay-apis).

Set these server-only environment variables (web and worker read the same `.env`):

| Variable | Purpose |
| --- | --- |
| `EBAY_CLIENT_ID` | App ID from the appropriate keyset |
| `EBAY_CLIENT_SECRET` | Cert ID; never commit it |
| `EBAY_REDIRECT_URI` | eBay RuName, **not** the callback URL |
| `EBAY_TOKEN_KEY` | Dedicated Fernet key, separate for each environment |
| `EBAY_ENVIRONMENT` | `sandbox` (default) or `production` |
| `EBAY_SYNC_ENABLED` | `false` by default; `true` enables periodic sync requests |

Generate the encryption key in the server environment:

```bash
docker compose run --rm web python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Store the generated key securely in `.env` and back it up with your secrets. Losing it
requires seller reconnection. Access/refresh tokens are encrypted in the database; they
are never rendered. OAuth state is random, signed-session bound to the administrator,
expires after ten minutes, and is single use. Callback codes are stripped from Uvicorn
access logs. The stable eBay EIAS identifier prevents seller username changes from creating
duplicate accounts; the displayed seller name can update independently. Reconnect requires the appropriate environment's developer keyset.

Requested scopes: `https://api.ebay.com/oauth/api_scope` (Trading read calls) and
`https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly` (orders).
See [official OAuth guidance](https://developer.ebay.com/develop/guides/sell/authorization).

After deployment, an administrator opens Products → eBay Products → Connect eBay account.
Then Refresh Listings and Import Full Available History. The running worker consumes these
durable requests every 30 seconds even when periodic syncs are disabled. eBay has its own
serial worker executor, so a long historical import does not block Amazon jobs. With
`EBAY_SYNC_ENABLED=true`, it requests a sync every two hours and refreshes listings daily.
Transient network/429/5xx failures receive bounded retries; failed runs remain visible and
can be retried. Interrupted runs older than six hours are released for retry.

## Mapping and history

GetMyeBaySelling imports UK active listings, including variations. It paginates with
ReturnAll and HideVariations=false. Previously imported missing listings become inactive
only after a successful complete refresh. Ended items encountered in orders are retained
as listing records. Identifier matching is confined to the same account and item; no
internal SKU/name/ASIN guess is used to map a product.

Administrators map individual eBay identities to existing master products. Many identities
can reference one product. Changes/removals require a reason and are audited. Existing
legacy manually entered marketplace links remain intact; synced identities require
explicit confirmation and do not silently replace those legacy links.

Listings without SKUs are supported. Trading identifies variations by their original
attributes; Fulfillment can instead provide a legacy variation ID. When these cannot be
proven equivalent, the order's original variation ID becomes a separate unmapped identity
for manual confirmation. This avoids attributing sales to an ambiguous variation.

Fulfillment getOrders defaults to 90 days without filters, but explicitly filtered queries
can access **up to two years**. Backfill requests the available retention range in paginated
creation-date windows; a five-minute margin avoids crossing the rolling API retention
boundary during the request. Only complete contiguous windows advance coverage. Successful
pages persist, and retries are idempotent. Subsequent syncs import new creation windows and
overlapping last-modified windows, including changes to older imported sales.
Records remain stored after eBay's retrieval window passes.

See [Fulfillment release notes](https://developer.ebay.com/api-docs/sell/fulfillment/release-notes.html)
and [getOrders](https://developer.ebay.com/api-docs/sell/fulfillment/resources/order/methods/getOrders).

Net sold = sold − cancelled − **additional**, non-overlapping refunded units. Fully
cancelled and fully refunded orders contribute zero. Fulfillment's partial-refund records
contain money rather than trustworthy quantities. They require an administrator to confirm
units with a written evidence/reason; no quantity is inferred from prices or refund money.
Repeated evidence preserves that confirmation; changed refund/cancellation evidence reopens
reconciliation. Ambiguous cancellation states are handled in the same conservative way.

Stock uses the existing 7/30/90/180/365-day reporting windows, displayed simultaneously as
7D/30D/3M/6M/1Y in separate Amazon, eBay and TikTok Shop rows. eBay uses original order dates
and UTC boundaries, aggregates confirmed mapped identities, and keeps channel values separate.
Current-day totals are through the last successful sync. Missing/stale coverage, unlinked master products, unmapped
positive sales or ambiguous quantities show Unavailable instead of misleading zeros.
Sandbox and production sales are isolated; only the configured environment and UK marketplace
contribute. Amazon sales/forecast calculations and physical stock remain unchanged.
Unconnected marketplaces show one five-column **Not configured yet** cell. Connected
accounts without a successful sales import show **Not synced yet**. Incomplete eBay periods
show a dash with an explanatory tooltip; verified zero sales still show zero. TikTok Shop
has no live integration or synthetic sales. Existing persistent DailySales channel keys and
master/listing relationships support future channel reporting without changing Amazon tables.

## Order corrections and migration 0033

Initial planning forms omit all four specification inputs. Production retains required,
prefilled, editable product name, colour, size and material; existing snapshots are retained.
Order labelling fee, platform fee and deposit now use the shipment combined amount/unit
control, with a right-hand USD/% selector and no duplicated symbols. Labelling and platform
percentage fees use the goods total; fixed fees, deposit and balance calculations retain
their existing rules. Non-USD orders display their selected currency for fixed amounts.
Deposit mode/value are saved independently, including an explicit zero. Missing deposit
entries receive the specific agreement message, and missing lead time receives its own error.
Incoterm uses one required marker on its legend, and upload controls have no required star.

Migration **0033** adds `ebay_configuration` (encrypted credentials, update timestamp) and
`purchase_orders.labelling_fee_type`, defaulting existing orders to `amount`. No historical
deposit, specification, attachment or sales values are rewritten. Downgrading drops developer
configuration and the new fee mode; review percentage orders before rolling back. Environment
copy sanitisation also removes copied developer configuration. Existing migration 0032 remains
required. Server deployment applies migrations before starting the updated application.

Correction files: order line/form templates and routes, models, agreement/Asana/activity
services; shared forms script and sales macro; Stock route/template; eBay models/service,
routes, product/setup templates and worker jobs; copy sanitisation; migration 0033; regression
tests, GUIDE.md, PLAN.md and CHANGELOG.md. Live credentials and seller authorisation remain
external acceptance steps.

## Database and files

Migration **0032** adds seven tables: `ebay_accounts`, `ebay_listings`,
`ebay_listing_variations`, `ebay_product_mappings`, `ebay_orders`, `ebay_order_lines`,
`ebay_sync_runs`. Unique keys protect account/item, variation identity and order/line
upserts. The additive upgrade does not rewrite existing orders, files, products, mappings,
Amazon tables or stock. Standard downgrade drops the new integration tables and their data;
take a backup before any rollback. Environment-copy sanitisation retains reporting records,
clears copied tokens and cancels copied pending runs.

Main implementation files: `app/ebay_models.py`, `app/services/ebay.py`,
`app/routes/ebay.py`, `worker/ebay_jobs.py`, `worker/main.py`, `app/config.py`,
`app/main.py`, `app/models.py`, migration 0032, and `requirements.txt` (cryptography).
UI changes use `app/static/forms.js`, existing catalogue/order/shipment/stock routes and
templates, the shared sales macro, new eBay/error templates and existing design styles.
Regression coverage is in `tests/test_ebay.py`, `tests/test_ui_sales_browser.py` and the
updated `tests/test_refined_forms.py`.

Part A: Products search/filter changes apply automatically with 300 ms debounce and reset
pagination; Clear Filters and existing empty state remain. Pickup/address/payment fee fields
are compact and responsive. Initial orders accept unfinished specifications, while production
requires each line's final name/colour/size/material and prefills available master values.
Planning hides order attachments without removing records. Supplier has a red required marker.
Payments fit four columns on desktop. Shared browser validation labels missing fields, highlights
errors and identifies product/destination rows; existing server forms retain posted data.
Unexpected errors show a safe fallback and log details server-side. Stock removes redundant
Amazon FBA identity labels while retaining region distinctions, quantities and sales.

## Live acceptance still required

If authorisation returns a Trading API failure, report only the call name and numeric error
codes shown by Homiely. The connection first checks seller identity with GetUser; listing
imports use GetMyeBaySelling. Do not share callback URLs, OAuth codes, tokens or API bodies.
Requested Trading error diagnostics are logged server-side as JSON with ErrorCode,
ShortMessage, LongMessage, SeverityCode for every error, and CorrelationID when provided.
Browser messages retain only numeric codes; unrelated response and token fields are omitted.
Known OAuth tokens and the client secret are redacted if echoed in an error message.
After reproducing a failure, read them with:

```bash
docker compose logs --since 10m web | grep -F 'eBay Trading error response:'
```

Authorise a real seller, verify its listing variation identifiers and initial history coverage,
then compare all five periods to seller exports, including cancellations and refunds. Check
refresh/revocation and production API quotas with that account. No local credentials or
authorised seller were available for this implementation. API retention/permissions can limit
accessible history; periods remain unavailable until verified coverage exists. Refund quantity
reconciliation remains manual where the official response lacks reliable quantities.

Review/deploy dev only:

```bash
cd /opt/homiely-dev
scripts/deploy.sh dev
scripts/test.sh dev
```

Correction verification: 164 affected regression and browser checks passed, including
order/agreement persistence and all five sales columns. Nine dedicated correction tests
also passed after server-side setup nonce replay protection was added. Python modules compile
successfully. CI verifies the final full regression suite, PostgreSQL upgrade/downgrade,
security and the production image before review. Live seller acceptance remains pending.
