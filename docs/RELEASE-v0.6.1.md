# Release v0.6.1: runbook

From **v0.6.0** (production today, database **0050**) to **v0.6.1** (database **0051**). The same
steps as v0.6.0 (docs/RELEASE-v0.6.0.md), shorter. Labels: **[SERVER]** (SSH, as root), **[PC
POWERSHELL]**, **[GITHUB]**, **[BROWSER]**. Stop at any STOP condition and send the output.

## What's in it

- **Supplier agreements print the product's GTIN** on every barcode line, never an FNSKU; the
  checklist warns only when a product has no GTIN (PO-2026-007's rugs said "none known").
- **One link per Amazon SKU.** Migration **0051** merges each Amazon SKU linked both without a
  marketplace (UNKNOWN) and under UK into the UK link, keeping the product mapping and history.
  On the dev copy of production (15 October): **51 merged, 0 kept**; for 10 of them the UK link
  had no product until now (their Amazon stock couldn't be matched to the product).
- Nothing else changes for staff: FBA / FBM badges show once; those 10 SKUs' stock shows on
  their products after the next inventory sync.
- **Production .env: nothing to change.**
- **Data:** production keeps all of its own data. 0051 changes only those duplicate Amazon links
  (and adds a "listing_merged" history entry for each). Nothing is copied from dev.

## Rehearsal on dev with production's data (15 October 2026)

Production backup `2026-10-15_200639` (PC copy `2026-10-15_2106`); dev's catalogue saved first
(`catalogue-export-dev-before-v0.6.1.json`: 45 master products, 52 listing mappings, 20 eBay
mappings). Snapshot: 10 orders, 1 shipment, database 0050. Upgraded to 0051: **51 merged, 0 kept**.

| | Result |
|---|---|
| Compare | 10 of 10 orders and the shipment with every total unchanged; every count unchanged except the catalogue links (all 105 -> 54; Amazon linked 93 -> 52; not linked 12 -> 2, all from 0051); **all 52 Amazon catalogue links unchanged**; SH-2026-001 flagged as before. Exit code 3 (only those counts). |
| Tests on dev | 901 passed, 22 skipped. No eBay buyer details stored. |
| Browser | PO-2026-007's agreement shows the three GTINs, no barcode warning; rugs show FBA / FBM once; the 10 SKUs' stock on their products. OK. |

Production's compare (6.4) must show the same: exit code 3, only those three count lines.

## Step 0: before you start

**0.1 [GITHUB]** The newest run on `dev` is green:
<https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.

**0.2 [SERVER]**
```
df -h /opt
mkdir -p /opt/backups/release-v0.6.1 && chmod 700 /opt/backups/release-v0.6.1 && ls -ld /opt/backups/release-v0.6.1
```
Expected: at least 10G free; `drwx------ … /opt/backups/release-v0.6.1`.

## Step 1: save dev, then back production up

Dev's data is replaced in step 2, so first keep what's on dev: a backup, and its catalogue
(products, mappings, costs) in a file that can be imported later if anything was changed on dev
by hand.

**1.1 [SERVER]**
```
/opt/homiely-dev/scripts/backup.sh dev
mkdir -p /opt/homiely-transfer && chmod 700 /opt/homiely-transfer
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.6.1.json
ls -l /opt/homiely-transfer/catalogue-export-dev-before-v0.6.1.json
```
Expected: `Backup ok: dev …`; the export prints `Exported N master products, N listing mappings,
… SHA-256 …`; the file is there (tens of KB). STOP if the backup or the export fails.

**1.2 [SERVER]**
```
/opt/homiely-insights/scripts/backup.sh prod
```
Expected: `Backup ok: prod 2026-10-…_…… (off-site: ok)`. Write the name: `______________`.

**1.3 [PC POWERSHELL]**
```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```
Expected: `OK: insights.sql.gz`, `OK: uploads.tar.gz`, `Done.` STOP on `FAILED` / `MISSING`.

## Step 2: refresh dev from that backup, on v0.6.0

**2.1 [SERVER]** Dev's folder to production's version (code only):
```
cd /opt/homiely-dev
git fetch -q --tags origin
git checkout -q --detach v0.6.0
git log -1 --format='%h %s'
docker compose build
```
Expected: `1f2f313 Merge pull request #12 from mdsr5555/dev`, then the build.

**2.2 [SERVER]** Production's backup into dev (type `YES` only if it names your backup from 1.2).
Dev's catalogue is saved (1.1), so no `--discard-dev-catalogue` is needed:
```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev
```
Expected: `The catalogue here (…) is saved in /opt/homiely-transfer/catalogue-export-dev-before-v0.6.1.json.`,
then the question with **your** backup name, … `dev now has production's data from <name>.`

**2.3 [SERVER]**
```
cd /opt/homiely-dev && docker compose exec web alembic current
```
Expected: `0050 (head)`.

## Step 3: the rehearsal on dev

**3.1 [SERVER] Snapshot** (the script from the dev branch, run in dev's v0.6.0 container):
```
cd /opt/homiely-dev
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.6.1/release_reconcile.py
docker cp /opt/backups/release-v0.6.1/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.6.1/dev-before.json
```
Expected: `Snapshot: N orders, N shipments, database 0050`.

**3.2 [SERVER] Deploy the new code to dev:**
```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.6.1/dev-deploy.log | tail -2
grep -E "0050 -> 0051|Amazon links recorded twice|  KEPT|ERROR|Traceback|FAILED" /opt/backups/release-v0.6.1/dev-deploy.log
```
Expected: `Running upgrade 0050 -> 0051`, `Amazon links recorded twice …: 51 merged …, 0 kept …`
(about 51: a few more or fewer if links changed in production since 15 October), `Deployed dev
to dev`. STOP on `ERROR`, `Traceback`, `FAILED`; send any `KEPT` lines.

**3.3 [SERVER] Compare:**
```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.6.1/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.6.1/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.6.1/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
```
Expected:
- every order and shipment with every total unchanged; `TOTALS THAT DIFFER OR RECORDS MISSING (0)`;
- `Amazon catalogue links: all N unchanged (same listings, same products)`;
- `OTHER VALUES THAT CHANGED`: only the **Count** lines for catalogue links, each with "migration
  0051 merges Amazon links recorded twice": `catalogue links (all)` down by about 51,
  `amazon, linked to a product` down by about 41, `amazon, not linked` down by about 10;
- `RESULT: every total matches, but some other values changed`, `exit code: 3`.

STOP if `exit code: 1`, or any CHANGED line other than those counts: send me the output.

**3.4 [SERVER]** Tests and privacy:
```
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -3
```
Expected: `No eBay buyer details stored.`; `0 failed` (about 900 passed, 22 skipped).

## Step 4: your checks on dev [BROWSER]

<https://dev.inventory.homiely.com>
1. **PO-2026-007** -> supplier agreement: no "Barcodes" warning; the Labelling section shows GTIN
   5065025105098 (GR), 5065025105081 (WH), 5065025105104 (WG).
2. **Products -> Master products**: each rug shows FBA and FBM once.
3. **Stock -> Unmapped**: RUG-FF-WH-L, SR-BLK-UK, BPB-4P-RO and the other 7 from 3.2's "mapping
   moved" lines are no longer listed (after an inventory sync: Settings -> Amazon sync -> Sync
   inventory, if they still are); their stock is on their products.

## Step 5: changelog, pull request, tag

1. Tell Claude Code "date the changelog for v0.6.1"; wait for the green checks.
2. **[GITHUB]** <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, **Create pull
   request**, title **Release v0.6.1**, wait for the checks, **Merge pull request**, **Confirm
   merge** (the purple "Merged" label).
3. Tell Claude Code "merged": it tags v0.6.1 and waits for main's checks.

## Step 6: production

Away from the hour (sales syncs 00:00, 03:00 … 21:00 UK).

**6.1 [PC POWERSHELL]** `homiely-backup.ps1` again.

**6.2 [SERVER] Snapshot** (v0.6.0 still running):
```
cd /opt/homiely-insights
cp .env .env.before-v0.6.1
git fetch -q --tags origin
git show v0.6.1:scripts/release_reconcile.py > /opt/backups/release-v0.6.1/release_reconcile.prod.py
cmp /opt/backups/release-v0.6.1/release_reconcile.py /opt/backups/release-v0.6.1/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.6.1/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.6.1/prod-before.json
```
Expected: `same script as the rehearsal`; `Snapshot: … database 0050`.

**6.3 [SERVER] Deploy:**
```
/opt/homiely-insights/scripts/deploy.sh prod v0.6.1 2>&1 | tee /opt/backups/release-v0.6.1/prod-deploy.log | tail -2
grep -E "CI check|Backup before|0050 -> 0051|Amazon links recorded twice|  KEPT|Deployed|ERROR|Traceback|FAILED|Not deploying" /opt/backups/release-v0.6.1/prod-deploy.log
```
Expected: `CI check: CI passed …`; `Backup before deploying: <name>` (**write it down**: the
rollback backup); `0050 -> 0051`; the same `N merged …, 0 kept` as in 3.2; `Deployed v0.6.1 to
prod …; was v0.6.0.` STOP as in v0.6.0 (nothing changed on `Not deploying` / `The backup failed`;
on `DEPLOY FAILED` the script restores v0.6.0 itself: see Rollback).

**6.4 [SERVER] Compare** (must match the rehearsal):
```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.6.1/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.6.1/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.6.1/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|FLAG)' /opt/backups/release-v0.6.1/dev-compare.txt) <(grep -E '^  (DIFF|FLAG)' /opt/backups/release-v0.6.1/prod-compare.txt) && echo "same as the dev rehearsal"
```
Expected: as 3.3 (`exit code: 3`, only the catalogue-link counts changed, Amazon catalogue links
unchanged), and `same as the dev rehearsal`. STOP if `exit code: 1`.

**6.5 [SERVER] Health, privacy, syncs:**
```
docker compose exec web alembic current
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
docker compose logs --since 15m worker | grep -E "Worker started|finished|failed"
```
Expected: `0051 (head)`; `{"status":"ok"}`; `No eBay buyer details stored.`; `Worker started
(prod …)`, `sync_usd_rates finished`, `sync_inventory finished`, `sync_listings finished` (a few
minutes), no `failed`.

**6.6 [BROWSER]** Production: log in; PO-2026-007's agreement (GTINs); Products (badges once);
Stock (the 10 SKUs on their products after the inventory sync). Then staff can carry on.

## Rollback

**A. `DEPLOY FAILED`:** the script puts v0.6.0 back; the upgrade is one transaction, so the
database stays at 0050. Check `docker compose exec web alembic current` (0050) and the health URL.

**B. v0.6.1 must go:** v0.6.0's code and the backup from 6.3 (asks for `YES`):
```
cd /opt/homiely-insights
git checkout -q --detach v0.6.0
cp .env.before-v0.6.1 .env
docker compose build
scripts/restore.sh prod <THE-BACKUP-NAME-FROM-6.3> --i-understand-prod
docker compose exec web alembic current       # 0050 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

## Afterwards

If something had been changed on dev by hand before step 1 and is wanted in production: the file
from 1.1 holds dev's catalogue as it was; ask Claude Code to compare it with production's and
import what's missing (dry run first).
