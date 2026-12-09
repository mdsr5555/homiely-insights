# eBay reporting and UI improvements

Latest identity/sync/UI changes and migration 0035: [eBay sync review and dev commands](EBAY_SYNC_REVIEW.md). This supersedes older three-button/manual-history instructions below.

Implemented on dev. Live seller authorisation is still required; automated tests use
mocked official responses and isolated databases. No live connection has been claimed.

## Setup

Administrators open **Products > eBay Products**. When a server keyset exists,
**Connect eBay Account** starts official seller OAuth directly. Without server credentials,
the HTTPS setup wizard can save an encrypted developer configuration. Server `.env` credentials
now take precedence over saved UI configuration, and the wizard explains that its fields are
server-managed. Web and worker use the same configuration. No credentials or tokens are
returned to the browser; database values remain encrypted with `EBAY_TOKEN_KEY`.

Connection verification is a single authorised REST **Fulfillment getOrders** request with
`limit=1`, including sellers without orders. The old Trading **GetUser** call was needed only
to fetch EIAS identity; quota error 518 blocked connection unnecessarily. Connection now
requires successful seller OAuth AND that REST read. An application-token grant is not
seller verification. No identity-only request is made. A new connection's seller identity is
nullable: its local database connection number is not represented as an eBay seller ID.
Existing verified seller identifiers and names are retained.

Reconnect by selecting the existing connection and confirming you will sign in as the same
seller. This preserves its mappings and history. Because seller identity is not fetched,
automatic seller deduplication is unavailable: do not create two connections for the same
seller or reconnect a different seller into existing history. A separate seller requires an
explicit new-connection choice. OAuth state also binds the selected connection and keyset
fingerprint, so a keyset change mid-flow invalidates the callback. Later keyset changes require
reconnection before API use; encrypted historical data is not deleted.

`EBAY_SYNC_ENABLED=false` keeps periodic syncing disabled during initial acceptance.
Disconnect clears local seller tokens and pending jobs while retaining historical records.
Seller authorisation can also be revoked in eBay account settings.

Use your existing eBay Production developer keyset; a new keyset is not required. Configure its OAuth RuName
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
| `EBAY_RUNAME` | OAuth RuName from the selected keyset, **not** a URL |
| `EBAY_REDIRECT_URI` | Optional actual HTTPS callback URL; checked against this application domain |
| `EBAY_TOKEN_KEY` | Dedicated Fernet key, separate for each environment |
| `EBAY_ENVIRONMENT` | `sandbox` (default) or `production` |
| `EBAY_SYNC_ENABLED` | `false` by default; `true` enables periodic sync requests |

Startup validates the environment, complete keyset, RuName/callback distinction and Fernet
key. Omit all developer credentials if using the wizard. Legacy `.env` installations that
used a RuName in `EBAY_REDIRECT_URI` still work when `EBAY_RUNAME` is absent; migrate to the
explicit names below. OAuth sends **RuName**, never the actual callback URL, to eBay.
Keep the existing valid encryption key when changing developer keysets; rotating it would
make saved credentials and tokens unreadable. The secure generation command below creates
a key only when missing and never prints it. Back up `.env` privately alongside database
backups. OAuth state is random, signed-session bound, expires after ten minutes and is
consumed server-side. Callback codes are removed from access logs.

Requested scopes: `https://api.ebay.com/oauth/api_scope` (existing legacy listing reads),
`https://api.ebay.com/oauth/api_scope/sell.fulfillment.readonly` (REST orders), and
`https://api.ebay.com/oauth/api_scope/sell.inventory.readonly` (REST Inventory/Offers reads).
Reconnect with the **same existing keyset** to authorise the additional read-only scope.
Refreshing an older token uses its original scopes and does not silently expand consent.
See [official OAuth guidance](https://developer.ebay.com/develop/guides/sell/authorization).

After deployment, an administrator opens Products → eBay Products → Connect eBay account.
Then Refresh Listings and Import Full Available History. The running worker consumes these
durable requests every 30 seconds even when periodic syncs are disabled. eBay has its own
serial worker executor, so a long historical import does not block Amazon jobs. With
`EBAY_SYNC_ENABLED=true`, it requests a sync every two hours and refreshes listings daily.
Transient network/5xx failures receive bounded retries; authentication, 429 and Trading 518 failures stop without retry loops; failed runs remain visible and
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
codes shown by Homiely. Connection verification uses REST Fulfillment, with no GetUser call. Listing
imports still use GetMyeBaySelling. Do not share callback URLs, OAuth codes, tokens or API bodies.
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

The earlier order/UI release passed its regression checks. For this connection change,
see the current task report for actual local and CI results. Live acceptance remains pending
until these commands are executed with a valid keyset and an authorised seller.

## Existing Production keyset: test on dev first

Production **eBay API** credentials can be tested in the **dev application**. Keep
`APP_ENV=dev`, existing Compose project/database settings and Amazon/Asana settings unchanged.
Do not create a keyset to evade an eBay restriction; resolve developer/account restrictions
with eBay. Activation, API permissions, consent and call quotas are separate requirements.

In eBay Developer Portal, choose your existing Production keyset and OAuth-enabled RuName.
Do not delete or replace the keyset. Configure a dev RuName under the same keyset if needed;
leave the production RuName and callbacks intact. Set:

- Accepted URL: `https://dev.insights.homiely.com/ebay/callback`
- Declined URL: `https://dev.insights.homiely.com/ebay`
- Privacy URL: an existing public, accurate privacy policy (do not use a nonexistent route).
- Scopes: base, `sell.fulfillment.readonly` and `sell.inventory.readonly` listed above.
- Keep the existing keyset activation/account-deletion handling; address missing requirements only if eBay reports them.

On your server (commands below affect **dev only**):

```bash
cd /opt/homiely-dev
git fetch origin dev
git switch dev
git pull --ff-only origin dev
nano .env
```

Add/update only the following lines. Enter real secrets privately in Nano:

```dotenv
EBAY_ENVIRONMENT=production
EBAY_CLIENT_ID=YOUR_PRODUCTION_APP_ID
EBAY_CLIENT_SECRET=YOUR_PRODUCTION_CERT_ID
EBAY_RUNAME=YOUR_PRODUCTION_RUNAME
EBAY_REDIRECT_URI=https://dev.insights.homiely.com/ebay/callback
EBAY_SYNC_ENABLED=false
# Preserve your existing valid EBAY_TOKEN_KEY; generate only if absent, as below.
```

Do not paste credentials into chat or shell arguments, or run `docker compose config`/printenv
when sharing diagnostics. To create the encryption key only if missing, with the current
image's cryptography library, and write it directly into `.env`:

```bash
cd /opt/homiely-dev
chmod 600 .env
docker compose run --rm -T --no-deps -v "$PWD:/config" web python - <<'PY'
from pathlib import Path
from cryptography.fernet import Fernet
from dotenv import dotenv_values
p = Path('/config/.env')
existing = dotenv_values(p).get('EBAY_TOKEN_KEY')
if existing:
    try:
        Fernet(existing.encode())
    except (ValueError, TypeError):
        raise SystemExit('Existing key is invalid. Restore the correct key; do not overwrite stored secrets.')
    print('Existing encryption key retained; value hidden.')
else:
    lines = [line for line in p.read_text().splitlines() if not line.strip().startswith('EBAY_TOKEN_KEY=')]
    lines.append('EBAY_TOKEN_KEY=' + Fernet.generate_key().decode())
    p.write_text('\n'.join(lines) + '\n')
    print('Encryption key saved; value hidden.')
PY
```

Build/check/migrate/start **dev**, then check application authentication separately:

```bash
scripts/test.sh dev
scripts/deploy.sh dev
docker compose up -d --force-recreate web worker
docker compose run --rm -T --no-deps web python -m scripts.ebay_diagnostics --checks A
```

The last command tests **A only** and exits 0 if application authentication succeeds.
This does not prove seller authorisation; the remaining checks must still be completed. Its OAuth HTTP status,
endpoint category and safe error codes identify keyset authentication problems without
printing tokens or raw API messages. It does not run large imports or enqueue jobs.

Open `https://dev.insights.homiely.com/ebay`, click Connect (or reconnect the existing
connection with same-seller confirmation), and complete eBay consent. Start from Homiely,
not the Developer Portal test-sign-in button. The callback must say Connected only after a
successful seller REST read. Use the local **Connection number** shown on that page:

```bash
# Replace 1 with the actual connection number. No seller token is pasted.
docker compose run --rm -T --no-deps web python -m scripts.ebay_diagnostics --account-id 1 --checks B C D E F
```

The JSON output independently reports:

- **A:** application client-credentials grant (never sufficient to prove seller access).
- **B:** encrypted seller OAuth credentials exist for the selected connection.
- **C:** one-order REST seller verification.
- **D:** REST getInventoryItems (limit 1), followed by getOffers (limit 1) for the returned
  SKU if available. At most two requests; no Trading call. Output distinguishes API access
  from an actual published listing sample. An empty Inventory response can coexist with
  legacy listings; it is not proof the seller has no products. Missing read-only consent
  leaves D pending without making an unauthorised request.
- **E:** two order pages (limit 2, offsets 0/2), a seven-day date filter, and a one-day
  historical probe 729 days ago (limit 1). Empty pages are legitimate and do not prove that
  every historical order is available. Archived/unavailable orders may be absent.
- **F:** original dates/line quantities are parsed through the existing importer in an
  ephemeral database only. No server sales/mappings are written. If no recent orders exist,
  F stays pending; compare a known seller order later. Confirm actual product links in the UI.

Diagnostics use one attempt per API request, including token refresh. OAuth code exchanges
and callback verification also make one attempt, avoiding retries of single-use codes after
an ambiguous timeout. Authentication/quota failures stop subsequent probes immediately.
Existing worker listing reads still report Trading 518 and stop without retries.
You can independently run one relevant probe without repeating successful checks:

```bash
docker compose run --rm -T --no-deps web python -m scripts.ebay_diagnostics --account-id 1 --checks D
docker compose run --rm -T --no-deps web python -m scripts.ebay_diagnostics --account-id 1 --checks E F
```

The latter probes REST orders without making a listing API request, useful when listing
permissions differ. F requires E for its small input sample. Do not rerun a failing quota
probe until the reported API quota resets or eBay resolves the restriction. Exit 0 requires all
A-F to pass, 1 indicates a failure, 2 means pending/insufficient seller data. A rotated or
revoked refresh token requires fresh seller consent. Token refresh during diagnostics uses
a detached account copy and does not alter saved server tokens. There is no application-token
fallback for seller reads. Diagnostic output excludes API bodies and buyer information.

Listings continue to use the supported Trading listing read to cover legacy listings and
variations. REST Inventory returns Inventory-model objects and replacing this read could
omit legacy listings; migration is a marketplace write and is outside this task. See
[eBay listing migration documentation](https://developer.ebay.com/api-docs/sell/static/inventory/migrating-listings.html).
A 518 listing restriction can remain even when REST connection succeeds; resolve the quota
with eBay, do not repeatedly reconnect or create keys to bypass a restriction.

After probes pass, Import Listings in dev, confirm product mappings and verify a small sales
sample against seller exports before requesting full history. Full history is a separate
explicit action, not part of this initial test. Compare all reporting periods and cancelled/
refunded quantities; partial-refund unit reconciliation remains manual.

## Migration 0034 and production preparation (approval required)

Migration **0034** makes `ebay_accounts.seller_id` nullable and adds nullable
`developer_key_hash`. Existing identities, tokens, listings, mappings, orders and sales are
unchanged. Legacy connected accounts are marked Reconnect Required once because their old
tokens have no trustworthy keyset fingerprint. Reconnect the original seller after the
upgrade; listings, mappings, history and encrypted token bytes are retained. New connections
do not fabricate seller IDs. All prior migrations remain required.
An empty-database downgrade works; downgrade refuses when identity-free accounts exist,
so rollback cannot silently delete accounts or manufacture identities.

**Do not execute the following production steps until explicitly approved and dev/live
acceptance is complete.** No production `.env` was changed, no main branch was modified,
and no release tag was created by this task. The deployment script requires an approved
release tag on main whose exact commit passed all CI jobs. That future release remains an
approval-controlled step.

After release approval, replace `vX.Y.Z` with the approved actual release tag:

```bash
cd /opt/homiely-insights
PREVIOUS_REF=$(git rev-parse HEAD)
ENV_BACKUP="/root/homiely-prod-env-$(date +%Y%m%d-%H%M%S)"
umask 077
cp .env "$ENV_BACKUP"
scripts/backup.sh prod
nano .env
```

Use the same entries as dev with the intended production keyset, preserve the existing
production encryption key, and set:

```dotenv
EBAY_REDIRECT_URI=https://insights.homiely.com/ebay/callback
EBAY_SYNC_ENABLED=false
```

Keep `APP_ENV=prod` and all non-eBay values unchanged. Configure a matching OAuth-enabled
RuName with accepted URL `https://insights.homiely.com/ebay/callback`, declined URL
`https://insights.homiely.com/ebay`, an actual privacy policy and account-deletion handling.
The production callback and dev callback may require distinct RuNames; use the appropriate
one in each environment. If production has no encryption key, use the generation command
above from this production directory only after approval, preserving existing keys.

```bash
scripts/deploy.sh prod vX.Y.Z
# deploy.sh builds and runs `alembic upgrade head` before starting services.
# Force recreation ensures both services read the updated .env.
docker compose up -d --force-recreate web worker
curl --fail https://insights.homiely.com/health
docker compose run --rm -T --no-deps web python -m scripts.ebay_diagnostics --checks A
```

Complete production seller consent from the app, reconnecting the same existing seller
where relevant. Then run `--account-id <actual-local-connection-number>` and verify listings,
orders, sales dates/units and existing Amazon pages. Leave scheduled eBay sync disabled until
acceptance completes; enable it deliberately later.

Rollback after approval, using the recorded previous code ref and private environment backup:

```bash
cd /opt/homiely-insights
cp "$ENV_BACKUP" .env
chmod 600 .env
git checkout --detach "$PREVIOUS_REF"
docker compose build web worker
docker compose up -d --force-recreate web worker
curl --fail https://insights.homiely.com/health
```

Prefer retaining additive migration 0034 and disabling/reconnecting eBay while investigating.
Old code can read its additional nullable column, but its old GetUser quota blocker returns
and identity-free new connections cannot be deduplicated by that old flow. Do not force an
Alembic downgrade with identity-free records. If a full database rollback is necessary, first
review writes made since backup; restoration replaces them. The existing restore command is:

```bash
# Replace the timestamp with the verified pre-release backup. Requires explicit restore approval.
scripts/restore.sh prod YYYY-MM-DD_HHMMSS --i-understand-prod
```

Restore the matching `.env` encryption key with its database backup. Keep backup paths and
credentials private. See the deployment guide for backup integrity and restore confirmation.

## Previous connection-change validation

Full Windows regression run: 642 passed, 3 skipped, 2 POSIX-only checks deselected,
including optional real-browser checks. A final focused run after credential-isolation
and parser changes passed 57 tests (3 optional checks skipped). Ruff F-rule checks,
Mypy with untyped function bodies checked (six source files), Python compilation and
Bandit high-severity/medium-confidence checks passed. Linux CI additionally validates
all standard tests, PostgreSQL migration upgrade/downgrade/upgrade, dependency/secret
scanning and the Docker image build. Live A-F API probes have **not** been run: no real
keyset or seller credentials are available locally. They remain required server acceptance.

## Existing-keyset REST follow-up

No new keyset or database migration is required for this follow-up. Reuse your existing
Production App ID, Cert ID and RuName; leave production configuration/services untouched.
Migration 0034 from the preceding change remains required. Default live diagnostics now
make only REST calls, with individually selectable checks and bounded read-only samples.
The existing full legacy listing importer is preserved because Inventory API coverage is
limited to Inventory-model items/offers. No marketplace listing migration is performed.
OAuth consent includes the additional inventory read-only scope; old refresh grants retain
their originally authorised scopes. Secrets and raw API/buyer payloads are never diagnostic
output. Live API results still require valid credentials on your server; no local .env or
seller credentials are available here. Use the dev procedure above, then request production
release approval only after live checks pass. Production deployment/rollback steps above
remain approval-controlled and must use the future approved release tag, not the dev branch.

Follow-up local validation: the full Windows regression suite passed 650 tests, with
3 skipped and 2 POSIX-only checks deferred to Linux CI, including browser verification.
The final focused eBay run passed 68 tests after adding unpublished-offer handling.
Ruff F-rule lint, Mypy checking untyped bodies in the three changed source modules,
Python compilation and Bandit high-severity checks passed. Docker/PostgreSQL/security
build checks are run by CI. Live application authentication, seller consent, Inventory/
Offers retrieval and Fulfillment order retrieval remain pending server execution with
your existing credentials. No live API pass or connected seller is claimed locally.

## Buyer privacy and the deletion-notification exemption

Changed (9 December 2026): the production keyset is no longer exempt. It sends Marketplace
Account Deletion notifications to `https://insights.homiely.com/api/support/ebay-deletion`
(docs/GUIDE.md, Support; contact@homiely.com is told if the endpoint is down). Support
(app/support) keeps the seller's eBay messages and the buyer's eBay name for at most 90 days, and
forgets a buyer at once when eBay's notification names them (app/support/privacy.py). That is the
only buyer data the app keeps; orders stay stripped as below.

Before 9 December the keyset was exempt ("I do not persist eBay data") and none were handled. The app must never keep eBay buyer data (username,
name, address, email, phone): orders are stripped to a whitelist as they arrive
(app/services/ebay_privacy.py), and tests/test_ebay_privacy.py fails if anything else is ever
stored or logged. Check a copy with `python -m scripts.ebay_privacy_check` (`--fix` removes).
Dev shares the production keyset (eBay allows only one): dev's own RuName (callback
https://dev.insights.homiely.com/ebay/callback), EBAY_TOKEN_KEY and seller connection, and no
scheduled syncs on dev: only the Sync buttons, one at a time, each at most every 10 minutes
(docs/GUIDE.md, section 9).
eBay is reporting only: its sales don't feed forecasts, days left, reorder suggestions or stock.
