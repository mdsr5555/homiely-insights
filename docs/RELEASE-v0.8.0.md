# Release v0.8.0: runbook

From **v0.7.3** (production today, database version **0069**) to **v0.8.0** (database **0076**).
Only the code moves: production's data stays as it is, apart from the changes the migrations make
(listed below). Do the steps in order and **stop** at any STOP condition: send Claude Code the
output and decide together.

- **[SERVER]**: in your SSH session on the server (`ssh homiely-new`), as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.8.0`
(root only): the check scripts, the snapshots, the reports and the logs.

## Keeping everything safe

- **Production's data:** a full backup before anything (step 1, kept on the server, off-site and
  on your PC), and the backup the deploy itself takes (step 6.3), copied to
  `/opt/backups/SAFE-prod-before-v0.8.0` (never removed by the nightly clean-up).
- **Production's code:** v0.7.3 stays tagged on GitHub; the deploy keeps the previous version
  ready and puts it back by itself if anything fails. Production's settings are copied to
  `.env.before-v0.8.0` (step 6.2).
- **Proof the data came through:** two read-only checks, before and after the upgrade, first on
  dev (the rehearsal) and then on production:
  - `release_reconcile.py`: every order and shipment (statuses, lines, units, prices, totals,
    payments, destinations, cartons, weights, freight), counts, and every Amazon catalogue link
    (Amazon SKU -> master product).
  - `release_tables.py`: every table's rows, byte for byte. **Products, master products, groups,
    product costs, eBay links, eBay costs and postage, suppliers, tags, orders, shipments, users'
    settings, storage and the uploaded files must be exactly the same**; the tables this release
    changes on purpose are listed with the reason; the ones the syncs write (stock, sales,
    listings' details, logs) show their counts.

## What this release does to the data

Seven database changes, in one transaction (if one fails, the database stays at 0069):

| Migration | What it does to existing data |
|---|---|
| 0070 | **Adds an empty table**: shipments saved for later (Draft). |
| 0071 | **Adds an empty table** for eBay returns, and a column on eBay finance transactions (the eBay order each names). Clears the eBay fees sync's "read up to" date, so the **next eBay fees sync reads the last year again** and fills that column in. |
| 0072 | **Adds role permissions**, seeded from the default permissions: prints `0072 Roles & permissions: 4 roles seeded from the defaults.` |
| 0073 | **Adds** eBay report choices (costs per month, postage copied, a log) and saved reports' name and frozen copy; a column on shipment destinations (when delivered), filled in from the received date or the activity log: prints `0073 Shipment legs: delivered dates filled in (N delivered but not received looked up).` |
| 0074 | **Removes the old saved eBay reports** (saved before this release; they held typed product costs that overrode the landed cost, which you agreed to): prints `0074 eBay saved reports: N old-style reports removed (…)`. On dev's copy of production: 6 (October 3, November 3). |
| 0075 | Linking listings is super admins' by default: on production (just seeded by 0072) it prints `(0 stored row changed)`. |
| 0076 | **Adds two columns** to eBay returns (item not received cases, cancellations). |

## What changes for staff

- **Permissions** (Access Management → Roles & permissions, editable by super admins):
  - **Admins see the Amazon and eBay reports read-only:** no product cost or postage changes, no
    "Use last month's postage", no storage costs. They can still **save** eBay reports (untick
    "Save eBay reports" to stop that).
  - **Admins see Products → Master products only** (and add products): Amazon products and eBay
    products are super admins' unless ticked; linking listings is super admins'.
- **Misc charges** on a shipment destination are saved and counted again (they were dropped).
- **Overview:** best sellers for Amazon UK, Amazon France and eBay.
- **eBay monthly report:** sorting, Expand / Collapse all, "Updated:" line, no Profit %, the
  product cost box's last five Private UK costs, costs per month (logged), costs from the day
  stock arrived, VAT shared by value, Use last month's postage, Save report (frozen copies with a
  header of the period's totals).
- **Returns:** the eBay returns tab (returns, item not received cases, cancellations, reasons with
  refunds, search); Amazon returns' filters apply to the whole page.
- **Shipments:** Save for later (Draft). **Orders:** Open on Alibaba next to Open in Asana.
  **Stock:** sort by product group. **Product cost:** "All prices are excluding VAT."
- **Super admins:** dispatch before an order's ready date, and change the ready date (logged).

## Production settings (.env): nothing to change

No new setting. Keep a copy anyway (step 6.2).

## Checks already done (18 November 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev | tests, migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Dev upgraded 0069 -> 0076 on production's data (17 November) | every migration ran; you checked the new features on dev |
| eBay returns sync on dev | returns, item not received cases, escalated cases and cancellations read with the current eBay connection (no new permission needed) |

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token, disk space, and the release folder with the two check
scripts and the per-table fingerprint script:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.8.0 && chmod 700 /opt/backups/release-v0.8.0
cd /opt/homiely-dev && git fetch -q --tags origin
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.8.0/release_reconcile.py
git show origin/dev:scripts/release_tables.py > /opt/backups/release-v0.8.0/release_tables.py
git show origin/dev:scripts/migration_check.py > /opt/backups/release-v0.8.0/migration_check.py
ls /opt/backups/release-v0.8.0
```

Expected: the token file shows `-rw-------`; at least 10 GB free on both lines; the three scripts
listed. **STOP if** the token is missing or there's less than 10 GB.

---

## Step 1: full production backup, and your PC backup

**1.1 [SERVER]**

```
/opt/homiely-insights/scripts/backup.sh prod
```

Expected, at the end: `Backup ok: prod 2026-11-..._...... (off-site: ok)`. **Write the name**
(the date_time part): `______________________`. That's what dev gets in step 2. **STOP if** it
doesn't end with `Backup ok`.

**1.2 [PC POWERSHELL]**

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

Expected: it finishes without errors and a new dated copy appears. **STOP if** it reports an error.

---

## Step 2: refresh dev from that backup, with v0.7.3's code

Dev gets production's data **and production's code (v0.7.3)**, so the "before" checks in step 3
see exactly what production has before the upgrade.

**2.1 [SERVER]** Save dev's catalogue first (the refresh replaces it):

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.8.0.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** `NOTHING EXPORTED` or an error.

**2.2 [SERVER]** Dev's folder to v0.7.3 (code only):

```
cd /opt/homiely-dev
git checkout -q --detach v0.7.3
git log -1 --format='%h %s'
docker compose build
```

Expected: `0fbe3e6 …`, then the image builds. **STOP if** `git checkout` complains about local changes.

**2.3 [SERVER]** Production's backup from step 1 into dev. It asks you to type `YES` (capitals):

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --discard-dev-catalogue
```

Expected: `This replaces ALL the data in dev with production's backup <name>`: **the name you
wrote in 1.1**. Then the restore, `Making the dev copy safe`, and `dev now has production's data
from <name>.` **STOP if** the name isn't yours (type anything but YES and nothing changes).

**2.4 [SERVER]**

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0069 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Before the new code:** the order and shipment snapshot, and every table's fingerprint:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.8.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.8.0/dev-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.8.0:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-before.txt
```

Expected: `Snapshot: N orders, N shipments, database 0069`; then `Database version: 0069`, the
counts, `Database: N tables, N rows …` and `Per table: /release/dev-tables-before.txt`. **STOP if**
there's an error or the database isn't `0069`.

**3.2 [SERVER] Deploy the new code to dev** (the dev branch: builds, upgrades 0069 -> 0076, starts):

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.8.0/dev-deploy.log
```

Expected (a few minutes): `Running upgrade 0069 -> 0070` … `0075 -> 0076`, with the 0072, 0073,
0074 and 0075 lines from the table above, then `Deployed dev to dev`. **STOP if** you see
`Traceback`, `ERROR` or `DEPLOY FAILED`. Send me the 0072-0075 lines either way.

**3.3 [SERVER] Compare**, orders and shipments, then every table:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.8.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.8.0/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.8.0/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.8.0:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-after.txt
python3 /opt/backups/release-v0.8.0/release_tables.py /opt/backups/release-v0.8.0/dev-tables-before.txt /opt/backups/release-v0.8.0/dev-tables-after.txt | tee /opt/backups/release-v0.8.0/dev-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. The reconciliation: every order and shipment `MATCHES`, **`RESULT: MATCH`**, `exit code: 0`.
2. The tables: `MUST MATCH (N tables the same, 0 problems)`, the RELEASE list (the 0070-0076
   tables), and **`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N
   tables the same.`**, `exit code: 0`.

**STOP if** either says `exit code: 1` (or the reconciliation `3`): send me `dev-compare.txt` and
`dev-tables.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests:**

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.8.0/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
```

Expected: the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link); `No eBay buyer
details stored.`; the tests end with **`0 failed`**. **STOP if** a test fails or buyer details are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.inventory.homiely.com>. Open each link in `dev-checklist.txt`
(`cat /opt/backups/release-v0.8.0/dev-checklist.txt`): each order and shipment shows the status,
units and totals in the checklist; Products → Master products, Amazon products and eBay products
look as before (the same products and links); Reports → eBay → Monthly opens. **STOP if** a
figure differs, a page errors, or something looks wrong.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.8.0". **[GITHUB]** Wait for the checks.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.8.0**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.8.0** on main's merge commit and waits until
GitHub's checks on main are green (the production deploy refuses otherwise).

---

## Step 6: production

Pick a quiet moment away from the sales sync (every 3 hours on the hour) and the eBay syncs (at a
quarter past 6, 14 and 22), e.g. 10:20. Tell staff not to edit anything for 20 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**6.2 [SERVER] Before the upgrade**, with v0.7.3 still running: settings copy, the snapshot and the
table fingerprints. The scripts come from the v0.8.0 tag and must be the rehearsal's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.8.0
git fetch -q --tags origin
git show v0.8.0:scripts/release_reconcile.py > /opt/backups/release-v0.8.0/release_reconcile.prod.py
cmp /opt/backups/release-v0.8.0/release_reconcile.py /opt/backups/release-v0.8.0/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.8.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.8.0/prod-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.8.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-before.txt
```

Expected: `same script as the rehearsal`; `Snapshot: N orders, N shipments, database 0069`;
`Database version: 0069` and `Per table: …`. **STOP if** the scripts differ or the database isn't `0069`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.8.0 2>&1 | tee /opt/backups/release-v0.8.0/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.8.0 to prod`; `CI check: CI passed on <commit> …`.
2. `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before deploying: <date_time>`.
   **Write the name here:** `______________________`.
3. `Checked out v0.8.0`, the build; `Running upgrade 0069 -> 0070` … `0075 -> 0076` with the
   0072-0075 lines (0075 says `0 stored row changed`).
4. `Deployed v0.8.0 to prod (...); was v0.7.3.`

**STOP if** `Not deploying …`, `The backup failed …`, `isn't on main` or `There's no tag`
(nothing was changed); or `DEPLOY FAILED` (go to **Rollback A**).

**6.4 [SERVER] Keep the pre-deploy backup safe** (use the name from 6.3, e.g. `2026-11-19_102012`):

```
cp -a /opt/backups/prod/<THE-NAME-FROM-6.3> /opt/backups/SAFE-prod-before-v0.8.0
ls /opt/backups/SAFE-prod-before-v0.8.0
```

**6.5 [SERVER] Compare** (it must match the rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.8.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.8.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.8.0/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.8.0/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.8.0/prod-compare.txt) && echo "same as the dev rehearsal"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.8.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-after.txt
python3 /opt/backups/release-v0.8.0/release_tables.py /opt/backups/release-v0.8.0/prod-tables-before.txt /opt/backups/release-v0.8.0/prod-tables-after.txt | tee /opt/backups/release-v0.8.0/prod-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected: `RESULT: MATCH`, `exit code: 0`, `same as the dev rehearsal`; then the tables'
`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N tables the same.`,
`exit code: 0`. A `NOTES` line "amazon_status updated by Amazon's inbound check" is fine.

**STOP if** an `exit code` is `1` or `3`, or `diff` prints lines: don't let staff in yet, send me
`prod-compare.txt` and `prod-tables.txt`, and be ready for **Rollback B**.

**6.6 [SERVER] Health and privacy:**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
```

Expected: `0076 (head)`; `web`, `worker`, `db` running; `{"status":"ok"}`; `No eBay buyer details stored.`

**6.7 [SERVER] The syncs keep running:**

```
cd /opt/homiely-insights
docker compose logs --since 20m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, ...)` and the start-up syncs `finished`, no `failed`.

**6.8 [BROWSER]** Log in; open one order and one shipment from `dev-checklist.txt` (at
`https://inventory.homiely.com/...`), Stock, Overview (best sellers), Products, Returns,
Reports → eBay reports → Monthly. Then tell staff they can carry on.

---

## Step 7: afterwards

- **eBay:** the next scheduled eBay fees sync reads the last year of eBay's money transactions
  again (0071), and the first daily returns sync reads a year of returns, item not received cases
  and cancellations. Next morning, Products → eBay products → Recent synchronisations shows both
  as `success`.
- **The nightly backup** ran (`ls /opt/backups/prod | tail -2`).
- **Dev** stays on the dev branch (3.2 put it back). Anything changed only on dev is in
  `/opt/homiely-transfer/catalogue-export-dev-before-v0.8.0.json`.
- Keep `/opt/backups/release-v0.8.0` and `/opt/backups/SAFE-prod-before-v0.8.0` until the next
  release; `release-v0.7.1` and `SAFE-prod-before-v0.7.1` can go once v0.8.0 has run well for a
  few days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.7.3 back by itself. Check that it
says `The previous version (v0.7.3) is running again.` and that the site works. The upgrade runs
as one transaction, so the database is still at 0069:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0069 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.8.0 is running but must go:** back to v0.7.3's code **and** the backup the deploy took
(6.3). Anything entered since the deploy is lost from the live app (the restore takes a safety
backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.7.3
cp .env.before-v0.8.0 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.8.0 --i-understand-prod
docker compose exec web alembic current       # 0069 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then check production is back exactly as before (it should say `RESULT: MATCH`):

```
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.8.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-restored.txt
python3 /opt/backups/release-v0.8.0/release_tables.py /opt/backups/release-v0.8.0/prod-tables-before.txt /opt/backups/release-v0.8.0/prod-tables-restored.txt | tail -2
```
