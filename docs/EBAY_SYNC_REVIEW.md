# eBay sync review - 10 October 2026

Implemented on dev only. No production deployment, restart, configuration edit or
server cleanup was performed. Server duplicate counts are not yet available.

## Root cause

The old 49-record summary counted processed records, not new insertions. Listing
rows already have account/item-ID uniqueness. Unchanged repeat imports were
idempotent. Variation identity used SKU, so changing SKU could create a new unmapped
variation, leaving the original mapping on the old row.

Identity now uses connection/item ID and explicit variation ID when supplied,
otherwise normalized variation specifics. A single product has a constant identity.
SKU/title are mutable metadata. Account identities remain separate. If specifics
change without a stable variation ID, a new variation is created without guessing
its mapping. Uniquely corroborated order-created ID stubs can be enriched later.
Missing metadata does not erase existing values. Removed variations/inactive
listings remain for history. Sales do not overwrite known listing metadata.
See eBay's variation contract:
https://developer.ebay.com/devzone/xml/docs/reference/ebay/types/VariationType.html

## Migration 0035 and rollback

Adds account labels, variation conflict evidence, sync summaries, the identity
archive table and a partial unique pending account/operation index. Existing
listing/variation/order/line uniqueness remains enforced. Existing connected
accounts without history automatically receive a sales job.

Exact normalized duplicates within a listing are consolidated transactionally.
A mapped row is preferred as canonical. Original variations, mappings/timestamps
and order-line references are archived before repointing references and removing
redundant rows. Nonconflicting mappings survive. Conflicting product IDs are kept
in the archive and displayed for manual review; the surviving mapping is unlinked
until an administrator resolves it with an audited reason. No conflicting product
is silently selected. Orders, units, master products and other marketplace data
are not deleted. Redundant pending jobs are marked failed, preserving job history.

Back up dev and stop its web/worker before migration. PostgreSQL locks affected
integration tables during consolidation. Empty-schema upgrade/downgrade works.
Populated consolidation refuses downgrade that would discard archived mappings:
restore the pre-upgrade backup instead. Subsequent writes make automatic unmerging
unsafe. Tests cover this explicit, conditional downgrade safeguard.

Actual server duplicates detected/consolidated: unknown. The read-only audit below
works before and after migration; no remote database was available to inspect.
Synthetic tests verify conflicting/nonconflicting consolidation and sales references.

## Synchronisation

Only Sync Listings and Sync Sales remain. Listing summaries distinguish added,
updated, unchanged and failed. Pending buttons are disabled. Account locks and a
partial unique index prevent duplicate pending operations.

OAuth connection automatically queues listings and initial available history.
Sync Sales uses saved coverage, up to the available two-year retention, pagination
and 30-day creation windows with adaptive subdivision for large responses. Each
completed window commits a checkpoint; an interrupted page replays its incomplete
window against unique order/line IDs. Subsequent updates use incremental creation
windows and overlapping modification windows for cancellations/refunds. Initial history also checks recent modifications occurring during the import,
without downloading another two years of modification history. Legacy
backfill requests resume coverage rather than resetting it.

The existing two-hour scheduler queues sales and refreshes listings when the last
successful snapshot is over 24 hours old, when EBAY_SYNC_ENABLED=true. Manual jobs
work with scheduling disabled. A PostgreSQL advisory lock serializes eBay workers
across commits and safely recovers jobs after worker death. Amazon remains separate.
Error 518/HTTP 429 stop without tight retries. Scheduled retries of that operation
pause until a deliberate manual retry after quota reset; no reset time is guessed.
Bounded network/5xx retries remain. Sales still use existing reconciliation rules
and 7/30/90/180/365-day reporting; Amazon/TikTok layouts and physical stock are unchanged.

## Seller labels and Products UI

REST Identity API requires additional commerce.identity consent not requested by
the existing seller token. It is not introduced as a mandatory connection check or
repeatedly probed. Existing verified names remain; administrators can set a name
clearly marked Administrator label (not verified by eBay). Connection IDs and
mappings remain account-specific. No Trading GetUser dependency is reintroduced.
Reference: https://developer.ebay.com/develop/api/buy/identity_api

Review Links is /catalogue?view=review with the shared Products header and three
tabs. Existing reconciliation data, forms and permissions are reused. Old
/catalogue/reconcile URLs redirect with filters preserved. Internal template links
and pagination use the new tab.

Add local listing opens /catalogue/listings/new and creates a local marketplace
identity, not a master product or a remote listing. Retain this useful function as
Record a marketplace listing manually, with explanatory text. Add Product remains
the shared primary product-creation control.

## Dev audit and review commands

Keep the existing valid encryption key and Production developer credentials.
Run only on dev. Continue past backup only after it succeeds.

```bash
cd /opt/homiely-dev
git fetch origin dev
git checkout --detach origin/dev
docker compose build web worker
docker compose run --rm -T --no-deps web python -m scripts.ebay_identity_audit
bash scripts/backup.sh dev
docker compose stop web worker
docker compose run --rm -T --no-deps web alembic upgrade head
docker compose up -d web worker
docker compose run --rm -T --no-deps web python -m scripts.ebay_identity_audit
docker compose exec -T web python - <<'PY'
from sqlalchemy import text
from app.db import get_engine
with get_engine().connect() as db:
    print('Consolidation groups archived:', db.scalar(text('SELECT COUNT(*) FROM ebay_identity_archives')))
    print('Mappings needing review:', db.scalar(text('SELECT COUNT(*) FROM ebay_listing_variations WHERE mapping_conflicts IS NOT NULL')))
PY
docker compose run --rm -T --no-deps web pytest -q
```

For periodic syncs set dev's .env EBAY_SYNC_ENABLED=true, then:

```bash
docker compose up -d --force-recreate web worker
```

Review the four existing mappings, resolve flagged conflicts, set an account label
if desired, then Sync Listings twice. The second unchanged snapshot should add zero.
Review sales/history progress and Stock coverage. Existing pending jobs may already
be running; follow Recent synchronisations. Production actions need separate approval.


## Verification and changed files

Local full suite: 664 passed, 3 skipped, 2 POSIX tests deselected (Windows).
Focused eBay/migration checks, lint (F rules), targeted mypy, compilation and
configured high-severity Bandit checks pass. Final Linux tests, PostgreSQL
roundtrips/concurrency/foreign keys, Docker build and security scans run in CI.
No live API tests were needed for these database/UI changes; existing server API
results remain valid but do not prove the new server data audit or migration.

Files: app/ebay_models.py; app/services/ebay.py and ebay_identity.py;
app/routes/ebay.py and catalogue.py; shared Products/eBay/reconciliation templates
and internal-link templates (stock, products, listing form); worker/ebay_jobs.py;
migration 0035; scripts/ebay_identity_audit.py; eBay regression/migration/PostgreSQL
tests; .github/workflows/ci.yml; PLAN.md, CHANGELOG.md, docs/GUIDE.md and EBAY.md.

Completed listing items commit individually and survive a later page failure.
Unseen listings are marked inactive only after a complete successful snapshot.
Failure summaries use committed counts; incomplete/ambiguous variation responses
stop safely rather than collapsing several SKUs into one identity.


## Active listing view correction (10 October 2026)

Server access-token introspection confirmed the current seller is `homiely`.
The successful listing snapshot returned 49 listings; 65 stored item IDs and
188 variations also included references from imported historical orders. These
are different counts, not evidence of 188 active listings. No historical records
or product mappings should be deleted to make the counts match.

The eBay Products page now defaults to active listings and active variations,
shows unique listings separately from variations, and offers Historical / inactive
and All records filters. Sales-only references start inactive; importing an old
order cannot reactivate a variation. A subsequent verified listing snapshot can
activate it while preserving its identity, mapping and sales references.

Deploy this correction to dev, resume the dev worker, then click Sync Listings
once and wait for success. This reconciles active flags already stored before
the correction. The active listing count should match the latest snapshot; 49 is
not hardcoded. No new migration, cleanup, OAuth reset or keyset change is needed.
Existing migration 0035 remains required. Production is unchanged.


## Requested fresh dev listing reset

The active linked/unmapped summary now excludes historical and inactive variations.
To remove all unmapped variations for connection 1 and queue a fresh listing sync:

```bash
cd /opt/homiely-dev
git fetch origin dev
git checkout --detach origin/dev
docker compose build web worker
docker compose stop web worker
bash scripts/backup.sh dev
docker compose run --rm -T --no-deps web python -m scripts.ebay_reset_listings --account-id 1
docker compose run --rm -T --no-deps web python -m scripts.ebay_reset_listings --account-id 1 --apply
docker compose up -d --force-recreate web worker
```

Stop if the backup or preview fails. The command rejects production and pending
sync jobs. It removes only unmapped variations for the selected account, archives
original rows and sales associations, retains confirmed mappings, orders and
quantities, removes empty listings, marks retained listings inactive until verified,
and queues one fresh listing sync without making API calls itself. No new migration.
Existing migration 0035 supplies the archive. After successful sync, exact item and
variation identities reconnect archived sales associations; unmatched historical
references remain archived. Sales sync can subsequently create historical references,
but these do not enter active totals. The listing count comes from eBay, not a fixed
49; multi-variation listings may yield more than 49 variations.
