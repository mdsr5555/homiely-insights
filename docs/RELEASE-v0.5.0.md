# Release v0.5.0: runbook

From **v0.4.1** (production today, database version **0019**) to **v0.5.0** (database **0042**).
Follow the steps in order. Commands are run on the server as root unless they say otherwise.
Stop at any step that doesn't give the expected result.

## What changes for people using the app

- **Five roles** and **Access Management** (account menu): Users moved here from Settings.
  Read-only users no longer see Products, Returns or Tags; admins lose Settings (logo, Amazon
  sync status) and get HR Management read-only. New **HR** role.
- **Master Product Catalogue**: the master products, mappings and costs you built on dev are
  **carried into production** with a catalogue export file (step 2 makes it, step 8 imports it),
  matched by master SKU, Amazon seller SKU / ASIN and eBay item ID, never by database IDs. The
  main **Stock view shows master products**, so after the import it shows the same product
  cards as dev. Production SKUs, orders or shipments the export doesn't cover are listed as
  **needs mapping** in the import report.
- **Reports**: Amazon Profit & Loss (needs the finances backfill, step 10), Product costs,
  storage costs entered by hand.
- **HR Management** (needs the HR key, step 4).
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

## Step 2: export the catalogue from dev (before the rehearsal)

The rehearsal (step 3) replaces **all** of dev's data with production's, so first save dev's
catalogue to a file, and back dev up. Make sure dev runs the release's code
(`/opt/homiely-dev/scripts/deploy.sh dev`) and stop editing products on dev from here on.

The rehearsal now **refuses to start** while dev has a catalogue that isn't saved in an export
file matching it exactly (in `/opt/homiely-transfer/` or `/opt/backups/catalogue-export-*.json`),
and the export refuses to write a file when there's nothing to export. (Only if you're sure
dev's catalogue can go: `--discard-dev-catalogue`.)

**11 October:** dev's catalogue was replaced by the first rehearsal, before these checks existed.
If dev's Stock and Catalogue are empty, get the file from the protected backup instead
(**Recovering the catalogue from a backup**, below), then carry on at step 3.

```
/opt/homiely-dev/scripts/backup.sh dev
mkdir -p /opt/homiely-transfer && chmod 700 /opt/homiely-transfer
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export.json
```

The screen shows what was exported and the file's **SHA-256** (e.g. `Exported 42 master products,
57 listing mappings, 3 eBay mappings, 40 product costs. SHA-256 3f9a…`): note it. Every import
checks it and refuses a file that was changed or cut short. Check the file on dev itself (it's
already all there, so it should create nothing):

```
docker compose exec -T web python -m scripts.catalogue_transfer dry-run < /opt/homiely-transfer/catalogue-export.json
```

Expected: "checksum OK", **Master products to create: 0**, **Listing mappings to create: 0**, and
"Stock view: N of N product cards from dev (all present)". Keep a second copy:
`cp /opt/homiely-transfer/catalogue-export.json /opt/backups/catalogue-export-$(date +%F).json`.

The file holds product data only (names, SKUs, barcodes, images, attributes, mappings, costs):
no suppliers, tags, orders, shipments, users, HR, templates or settings, and no eBay buyer data.

## Step 3: rehearse on dev with production's data, then import

This copies a **fresh** production backup into dev (asks you to type `YES`) and runs this
release's 23 database changes on it, exactly as production will. (The first rehearsal, on
11 October, stopped at 0037: the restore created the HR tables before the upgrade. Fixed: a
backup from before HR now says "Backup from before HR (version 0019): the upgrade creates the
HR tables." at "Checking the HR tables", and 0037 creates them. HR backups now hold the whole
"hr" schema, so pg_dump no longer warns about circular foreign keys on employees and payslips,
and a restore puts the data back before the constraints.)

```
/opt/homiely-dev/scripts/deploy.sh dev dev --rehearse
```

Expected: it ends with "Deployed dev to dev" and dev answers. Dev now has production's data and
no catalogue. Import the export, exactly as production will: the dry run first (read its report:
that's your go / no-go), then the import:

```
cd /opt/homiely-dev
docker compose exec web alembic current                                   # 0042 (head)
docker compose exec -T web python -m scripts.catalogue_transfer dry-run < /opt/homiely-transfer/catalogue-export.json
docker compose exec -T web python -m scripts.catalogue_transfer import --yes < /opt/homiely-transfer/catalogue-export.json
```

The dry run (and the import) report:

- **Master products to create** and **Listing mappings to create** (Amazon, by seller SKU with
  the ASIN checked; manual eBay links), **Ignored listings**, **eBay mappings** (these wait for
  eBay to be connected in production: eBay stays off, so they're listed as waiting), **Product
  costs to add**;
- **Lines linked**: production's own order lines, shipment lines and daily sales, linked to
  their master product through their SKU;
- **NEEDS MAPPING**: export mappings that couldn't be applied (e.g. an Amazon SKU production
  doesn't have yet, or a different ASIN), production SKUs still without a master product
  ("has stock at Amazon" marks the ones to do first), and the **orders and shipments** with a
  line that isn't linked (by PO and shipment number);
- **Stock view: N of N product cards from dev (all present)**.

Then check on dev:

1. The report says **all present**. Open Stock: the same product cards as dev had (the export's
   list; compare with a screenshot of dev's Stock taken before step 2 if you like), now with
   production's stock figures.
2. Stock → Unmapped and Products → Catalogue → Needs mapping match the report's NEEDS MAPPING
   lists. Note them: they're the work left after the release.
3. Run the import **again**: everything reports 0 to create (it's safe to repeat).
4. The rest: Overview, Orders (open a flagged one), Shipments, Reports, Access Management, and

```
docker compose exec web python -m scripts.ebay_privacy_check              # No eBay buyer details stored.
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30                      # all pass; 18 skipped
```

If the report shows something you'd rather fix on dev's catalogue first: restore dev's backup
from step 2 (`/opt/homiely-dev/scripts/restore.sh dev <its name>`), fix it, and start again at
step 2.

## Recovering the catalogue from a backup

This never touches dev or production: the backup is loaded into a temporary database in its own
container (removed afterwards). First update dev's code so the scripts exist (this doesn't change
dev's data):

```
/opt/homiely-dev/scripts/deploy.sh dev
```

1. **What's in the backup** (counts, the database version and the first master SKUs):
   ```
   /opt/homiely-dev/scripts/inspect_backup.sh /opt/backups/SAFE-dev-2026-10-10_163737
   ```
   A backup from 10 October 16:37 is at database version 0035 or earlier: it has master
   products and mappings, but **no product costs** (that table came later that evening), and
   nothing created on dev after 16:37.
2. **Export the catalogue from it** (the copy is brought up to the release's database version
   inside the temporary container first):
   ```
   mkdir -p /opt/homiely-transfer && chmod 700 /opt/homiely-transfer
   /opt/homiely-dev/scripts/inspect_backup.sh /opt/backups/SAFE-dev-2026-10-10_163737 --export /opt/homiely-transfer/catalogue-export.json
   cp /opt/homiely-transfer/catalogue-export.json /opt/backups/catalogue-export-$(date +%F).json
   ```
   The screen shows "Exported N master products, N listing mappings, … SHA-256 …": note it.
3. Re-enter on dev afterwards (after step 3's import) anything made after 16:37 on 10 October,
   and the product costs (Reports → Product costs, CSV import), then export again (step 2's
   command) so the file production gets is complete.

## Step 4: production settings (in `/opt/homiely-insights/.env`)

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

## Step 5: date the changelog and open the pull request

1. On `dev`, the changelog's "Unreleased" section becomes `## v0.5.0 (DD Month 2026)` (ask
   Claude Code, or edit CHANGELOG.md and push to dev). Wait for the three checks to go green.
2. Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press **Create pull
   request**, title **Release v0.5.0**, wait for the three checks, press **Merge pull request**
   (keep "Create a merge commit").

## Step 6: tag the release (on a PC with the repository, or ask Claude Code)

```
git checkout main && git pull
git tag -a v0.5.0 -m "v0.5.0: see CHANGELOG.md"
git push origin v0.5.0
git checkout dev && git merge --ff-only main && git push origin dev
```

Then wait for the checks on `main` (GitHub → Actions, the merge commit): the production deploy
refuses until they're green.

## Step 7: deploy to production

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

Wait for the worker's first listings sync (it runs when the worker starts), so any new Amazon
SKUs are there before the import:

```
cd /opt/homiely-insights
docker compose logs -f worker | grep -m 1 -E "sync_listings (finished|failed)"     # then Ctrl+C if it waits
```

## Step 8: import the catalogue into production

The same file: the dry run first (it should match step 3's report), then the import:

```
cd /opt/homiely-insights
docker compose exec -T web python -m scripts.catalogue_transfer dry-run < /opt/homiely-transfer/catalogue-export.json
docker compose exec -T web python -m scripts.catalogue_transfer import --yes < /opt/homiely-transfer/catalogue-export.json
docker compose exec -T web python -m scripts.catalogue_transfer dry-run --detail < /opt/homiely-transfer/catalogue-export.json > ~/catalogue-after-import.txt
```

The dry run should match step 3's report (production's data hasn't changed since the rehearsal
copy, apart from a few hours of sales). The last line saves the full after-import report (all 0
to create, and every NEEDS MAPPING item) for step 10. The import never touches suppliers, tags,
users, HR, templates or settings, or the orders' and shipments' own details: it only links their
lines to master products.

## Step 9: check production

```
docker compose exec web alembic current                         # 0042 (head)
docker compose ps                                               # web, worker, db: running
docker compose logs --since 10m worker | tail -20               # "Worker started (prod ...)", syncs scheduled
curl -fsS https://inventory.homiely.com/health                 # {"status":"ok"}
docker compose exec web python -m scripts.ebay_privacy_check
```

In the app: log in; **Stock shows the same product cards as dev** (the report said "all
present"); Stock → Unmapped lists only the report's NEEDS MAPPING SKUs; Overview; Orders and an
order page; Shipments; Reports → Amazon Profit & Loss opens (with the imported product costs);
Access Management → Users shows everyone with the right role (check each user's role still suits
them under the new rules); HR Management opens (with the key set); Settings → Backups.

## Step 10: the first night, and after

- The next **sales sync** runs on the next hour divisible by 3; check
  `docker compose logs worker | grep -i "sales"` afterwards.
- The **nightly backup** now writes `hr.dump.enc` and `hr-files.tar.gz.enc` too: next morning,
  `ls /opt/backups/prod/$(ls /opt/backups/prod | tail -1)` should list them.
- Until you're happy with the release (a day or two), **don't enter real HR data**: if a
  rollback were needed, it would go back to before HR existed.
- **Map what's left**: the NEEDS MAPPING items in `~/catalogue-after-import.txt` (Products →
  Catalogue, Stock → Unmapped). If it listed "no Amazon SKU … here yet", run the step 8 import
  again after the next listings sync (05:00): it picks those up and changes nothing else.
- **Profit & Loss history** (once, about an hour or two, in the background):
  `nohup docker compose exec -T worker python -m worker.jobs backfill_finances 24 > ~/finances.log 2>&1 &`
- Re-apply any custom shipping clauses on the Templates page (see the release notes).
- Keep `/opt/homiely-transfer/catalogue-export.json` until eBay is switched on in production:
  importing it again then applies the waiting eBay mappings.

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
lost from the live app (the restore keeps a safety backup of it first), including the imported
catalogue: the export file brings it back when v0.5.0 is deployed again (step 8).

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
