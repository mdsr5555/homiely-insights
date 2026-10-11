# Release v0.5.0: runbook

From **v0.4.1** (production today, database version **0019**) to **v0.5.0** (database **0042**).
Follow the steps in order. Commands are run on the server as root unless they say otherwise.
Stop at any step that doesn't give the expected result.

## What changes for people using the app

- **Five roles** and **Access Management** (account menu): Users moved here from Settings.
  Read-only users no longer see Products, Returns or Tags; admins lose Settings (logo, Amazon
  sync status) and get HR Management read-only. New **HR** role.
- **Master Product Catalogue**: every Amazon SKU is copied into the catalogue as an
  **unmapped** listing. **The main Stock view shows master products only**, so it shows no
  product cards until SKUs are mapped to master products (Products → Catalogue, or Stock →
  Unmapped). Overview, sales and forecasts keep working from the SKUs meanwhile. Plan time on
  release day to create or import the master products for the SKUs that have stock (step 9).
- **Reports**: Amazon Profit & Loss (needs the finances backfill, step 9), Product costs,
  storage costs entered by hand.
- **HR Management** (needs the HR key, step 3).
- **Templates**, new agreement layouts, freight forwarder agreements, shipment form redesign,
  sea freight ÷ 6000.
- **Amazon sales sync every 3 hours** instead of once a day.
- **eBay stays off** in production for this release (`EBAY_SYNC_ENABLED` not set). Switching it
  on later is a separate step (at the end).
- Release notes from the audit: migration 0025 replaces any **custom shipping clauses** in the
  agreement terms with the new standard wording (other clauses are kept): re-apply custom
  wording on the Templates page afterwards. Migration 0024 gives older orders whose ready date
  was on or before the order date a lead time of 0 or −1: their dates don't change, but their
  next edit asks for a lead time.

## Checks already done (11 October 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev, commit `ea70571` (run 38130144012) | **tests** ✓, **migrations** ✓ (every migration on an empty database, every downgrade, up again, the eBay PostgreSQL concurrency test), **security** ✓ (pip-audit, Bandit, Gitleaks, Trivy) |
| Full test suite on the dev server | 794 passed, 15 skipped |
| Browser tests (14, not run on GitHub or the server) | 14 passed on a PC with Chrome |
| eBay buyer data check on dev | none stored |

The skipped tests (18 from 11 October; 15 before): 14 browser tests (they need Chrome; run with
`BROWSER_TESTS=1`) and 4 PostgreSQL tests that need their own database and run in GitHub's
**migrations** job instead: `test_ebay_postgres.py` (eBay concurrency) and
`test_hr_schema_postgres.py` (restoring HR tables, 3 tests).

## Sync schedule in production and API calls

UK is the selling marketplace; returns cover UK and FR. Times are UK time.

| Job | When | Amazon calls a day | Limit |
|---|---|---|---|
| Sales (orders report, last 3 days) | **every 3 hours**: 00:00, 03:00 … 21:00 | 8 createReport, 8 getReportDocument, ~30–160 getReport (status checks every 15 s) | createReport and getReportDocument: 1 a minute (bursts of 15); getReport: 2 a second |
| Listings (+ catalogue images, barcodes) | 05:00, and at start-up | 1 createReport; searchCatalogItems in batches of 20 SKUs | as above; catalogue 2 a second |
| Inventory (FBA stock), inbound shipments | every 2 hours, and at start-up | ~12–60 getInventorySummaries, a few inbound calls | 2 a second |
| Returns (FBA + FBM, UK + FR) | 06:30 | 4 createReport | 1 a minute |
| Finances, settlements, fee estimates | 07:00, 07:20, 07:40 | ~10–30 listFinancialEvents, 1–5 report lists and documents, one fee estimate per SKU sold recently | 0.5 a second (finances), 1 a second (fees) |

In total about **13 report requests a day** against a limit of more than 1,000, and every other
call runs at well under its per-second limit (the code waits between calls and backs off when
Amazon asks it to). Jobs run one at a time, so the 06:00 sales sync and the 06:30 returns sync
never overlap.

**eBay** (only when `EBAY_SYNC_ENABLED=true`): sales at **06:15, 14:15 and 22:15**, listings
once a day. A day's calls: 3–6 getOrders (Fulfillment API, limit 100,000 a day), 1 page of
GetMyeBaySelling per 200 active listings (Trading API, limit 5,000 a day) and a few OAuth
token refreshes. Our own use is well under 1% of either limit.

## Volumes and your PC backup

**No volume names change.** Production keeps `homiely-insights_pgdata` and
`homiely-insights_uploads` (docker-compose.yml is unchanged since v0.4.1), so your PC backup
of `homiely-insights_uploads` keeps working. One addition: HR documents and issued letters are
stored in that volume under `hr/`, **encrypted** with the HR key. Your PC copy will contain them
encrypted; they can only be read with `HR_ENCRYPTION_KEY`. The server's own backup leaves
`hr/` out of the files archive and writes it separately, encrypted again with the backup
passphrase (`hr-files.tar.gz.enc`).

---

## Step 1: before release day

1. Make sure the read-only GitHub token is still in place (the production deploy uses it to
   check the release passed CI): `ls -l /etc/homiely/github-token` (expect `-rw-------`).
2. Make sure last night's production backup worked: Settings → Backups in production (green,
   less than a day old), or `ls /opt/backups/prod | tail -3`.
3. Free disk space for the copy and the new image: `df -h /opt /var/lib/docker` (keep at least
   10 GB free).

## Step 2: rehearse on dev with production's data

This copies a **fresh** production backup into dev (asks you to type `YES`) and runs this
release's 23 database changes on it, exactly as production will. (The first rehearsal, on
11 October, stopped at 0037: the restore created the HR tables before the upgrade. Fixed: a
backup from before HR now says "Backup from before HR (version 0019): the upgrade creates the
HR tables." at "Checking the HR tables", and 0037 creates them.)

```
/opt/homiely-dev/scripts/deploy.sh dev dev --rehearse
```

Expected: it ends with "Deployed dev to dev" and dev answers. Then, on dev:

```
cd /opt/homiely-dev
docker compose exec web alembic current                                   # 0042 (head)
docker compose exec web python -m scripts.catalogue_transfer_dry_run      # what the catalogue transfer did
docker compose exec web python -m scripts.catalogue_transfer_dry_run --list > /tmp/catalogue-transfer.txt
docker compose exec web python -m scripts.ebay_privacy_check              # No eBay buyer details stored.
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30                      # all pass; 18 skipped
```

`catalogue_transfer_dry_run` says what production will get: **ADDED** (Amazon listings copied
into the catalogue, one per listed child SKU, all unmapped; no master products are created
automatically), **CHANGED** (none: only new, empty columns), **SKIPPED** (parent ASINs and SKUs
with no listing status) and **NEEDS MAPPING** (every transferred listing, and how many have
stock at Amazon: map those first). Keep the `--list` file for step 9. Then log in to dev and
check: Overview, Stock (and Stock → Unmapped), Orders, Shipments, Reports, Access Management.

## Step 3: production settings (in `/opt/homiely-insights/.env`)

Nothing new is required for the app to start, but before the deploy:

1. **HR key and backup passphrase** (HR Management says "not set up" without them). Follow the
   guide, "Setting up the HR encryption key": generate the key, put `HR_ENCRYPTION_KEY=...` in
   `.env` (a different key from dev), create `/opt/homiely-insights/.hr-backup-passphrase`
   (`openssl rand -base64 48 > .hr-backup-passphrase && chmod 600 .hr-backup-passphrase`), and
   save **both** in your password manager.
2. **Sea divisor**: if `.env` has `DIVISOR_SEA=1000`, change it to `DIVISOR_SEA=6000` (or delete
   the line). Existing shipments keep their saved divisor.
3. **eBay**: leave `EBAY_SYNC_ENABLED` out (or `false`). Don't add eBay keys yet.
4. Keep a copy of the old file: `cp .env .env.before-v0.5.0`.

## Step 4: date the changelog and open the pull request

1. On `dev`, the changelog's "Unreleased" section becomes `## v0.5.0 (DD Month 2026)` (ask
   Claude Code, or edit CHANGELOG.md and push to dev). Wait for the three checks to go green.
2. Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press **Create pull
   request**, title **Release v0.5.0**, wait for the three checks, press **Merge pull request**
   (keep "Create a merge commit").

## Step 5: tag the release (on a PC with the repository, or ask Claude Code)

```
git checkout main && git pull
git tag -a v0.5.0 -m "v0.5.0: see CHANGELOG.md"
git push origin v0.5.0
git checkout dev && git merge --ff-only main && git push origin dev
```

Then wait for the checks on `main` (GitHub → Actions, the merge commit): the production deploy
refuses until they're green.

## Step 6: deploy to production

Pick a quiet time, away from the sales syncs on the hour every 3 hours (for example 10:20).

```
/opt/homiely-insights/scripts/deploy.sh prod v0.5.0
```

It checks the tag passed CI, **backs production up** (note the backup name it prints, e.g.
`2026-10-14_102000`), switches to v0.5.0, builds, upgrades the database 0019 → 0042 (a few
seconds: production has a few hundred SKUs and no eBay or catalogue rows), starts and checks
`/health`. Migration 0042 drops one unused table from 0041; it's on the reviewed list, so no
`--allow-destructive` flag is needed. If any step fails, the script puts v0.4.1 back by
itself and prints the restore command: then go to **Rollback**.

## Step 7: check production straight away

```
cd /opt/homiely-insights
docker compose exec web alembic current                         # 0042 (head)
docker compose ps                                               # web, worker, db: running
docker compose logs --since 10m worker | tail -20               # "Worker started (prod ...)", syncs scheduled
curl -fsS https://inventory.homiely.com/health                 # {"status":"ok"}
docker compose exec web python -m scripts.catalogue_transfer_dry_run
docker compose exec web python -m scripts.ebay_privacy_check
```

In the app: log in; Overview; Stock → **Unmapped** lists your SKUs; Orders and an order page;
Shipments; Reports → Amazon Profit & Loss opens; Access Management → Users shows everyone with
the right role (check each user's role still suits them under the new rules); HR Management
opens (with the key set); Settings → Backups.

## Step 8: the first night

- The next **sales sync** runs on the next hour divisible by 3; check
  `docker compose logs worker | grep -i "sales"` afterwards.
- The **nightly backup** now writes `hr.dump.enc` and `hr-files.tar.gz.enc` too: next morning,
  `ls /opt/backups/prod/$(ls /opt/backups/prod | tail -1)` should list them.
- Until you're happy with the release (a day or two), **don't enter real HR data**: if a
  rollback were needed, it would go back to before HR existed.

## Step 9: after the release

1. **Map the catalogue**: create or import master products for the SKUs with stock first
   (the `--list` file from step 2), then link the rest. Stock fills in as you go.
2. **Profit & Loss history** (once, about an hour or two, in the background):
   `nohup docker compose exec -T worker python -m worker.jobs backfill_finances 24 > ~/finances.log 2>&1 &`
3. **Product costs**: Reports → Product costs (CSV import), so COGS and profit are complete.
4. Re-apply any custom shipping clauses on the Templates page (see the release notes).

---

## Rollback

**If the deploy itself fails**, the script already put v0.4.1 back. If the database had been
upgraded, restore the backup it took (it prints this exact command):

```
cd /opt/homiely-insights
scripts/restore.sh prod <BACKUP-NAME-FROM-STEP-6> --i-understand-prod
```

**If v0.5.0 runs but must be withdrawn later** (a downgrade isn't enough: 0030–0035 move data),
go back to v0.4.1's code **and** the pre-deploy backup. Anything entered since the deploy is
lost from the live app (the restore keeps a safety backup of it first).

```
cd /opt/homiely-insights
git checkout -q --detach v0.4.1
cp .env.before-v0.5.0 .env                  # optional: the old settings
docker compose build
scripts/restore.sh prod <BACKUP-NAME-FROM-STEP-6> --i-understand-prod
curl -fsS https://inventory.homiely.com/health
docker compose exec web alembic current     # 0019 (head)
```

v0.4.1's `restore.sh` replaces the whole database (the HR schema goes with it) and the
uploaded files, then upgrades to v0.4.1's own version (0019) and restarts. Tell people to log
in again and that changes since the deploy are gone.

---

## Later: switching eBay on in production (separate step, not part of v0.5.0)

The production keyset is exempt from account deletion notifications because we never keep
buyer data (tested on every change). When you're ready: in production's `.env` set
`EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET`, `EBAY_RUNAME`, `EBAY_TOKEN_KEY` (a new key),
`EBAY_ENVIRONMENT=production`, `EBAY_SYNC_ENABLED=true`, then `docker compose up -d`, connect the
seller on Products → eBay, run **Sync Sales** once for the history, and check
`python -m scripts.ebay_privacy_check`. eBay sales are reported only: they don't feed forecasts,
reorder suggestions or stock.

## Known, not blocking

- Migration 0035 imports app code (`app.services.ebay_identity.consolidate`) rather than a
  frozen copy (audit F6). It does nothing in production (no eBay rows) and passes on an empty
  database in CI; freeze it in a later release.
