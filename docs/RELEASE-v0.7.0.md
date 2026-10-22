# Release v0.7.0: runbook

From **v0.6.1** (production today, database version **0051**) to **v0.7.0** (database **0067**).
Do the steps in order and **stop** at any STOP condition: nothing in this runbook is worth
pushing through a surprise. Send Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server, as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.7.0`:
the reconciliation script, the snapshots (no personal data, but still: root only), the reports
and the logs.

## What this release does to the data

Sixteen database changes, all in one transaction (if one fails, the database stays at 0051).
Eleven only add (columns or tables); five change existing data:

| Migration | What it does to existing data |
|---|---|
| 0052 | Amazon settlement labels: longer columns. Nothing existing changes. |
| 0053 – 0055 | Page sizes, product pictures, internal notes, eBay reports. Only adds. |
| 0056 | eBay discounts and saved reports. Only adds; **queues one re-read of the last 400 days of eBay orders** per connected eBay account (the worker does it after the deploy, like the Sync buttons). |
| 0057 | eBay Promoted Listings. Only adds. |
| 0058 | **Master products' weights and sizes are rounded to 2 decimals** (1.9900 -> 1.99). eBay postage rates get a minimum weight. |
| 0059 | eBay Monthly report postage per price row. Only adds. |
| 0060 | **Suppliers' country** becomes a choice from a list (China, Pakistan, United Kingdom). Prints `Supplier countries: N matched to the list, N to choose by hand`, then any it couldn't match (they keep their text: choose from the list later). |
| 0061 – 0062 | Order VAT / misc charges (off: existing totals don't change), DDP carton details. Only adds. |
| 0063 | Returns detail columns. **Amazon links that clearly belong to Amazon France move under it.** Prints `Amazon France links: N moved under Amazon France, N uncertain (left as they are)` with each one. |
| 0064 | **Amazon links without a marketplace get one** (UK or France) when their sales, stock or returns say which. Prints how many, and the ones to assign by hand. |
| 0065 | **Undoes 0063's wrong France moves** (SKUs with "FRF", a product code). Prints `Amazon France links moved by mistake: N put back`. |
| 0066 – 0067 | DDP agreement details, EORI number, a shipment destination's "receipt reversed" time. Only adds. |

**The reconciliation** (`scripts/release_reconcile.py`, read-only, unchanged since v0.6.0)
proves the orders and shipments came through: a **snapshot** before the upgrade, a **compare**
after it. Its result line is one of:

- `RESULT: MATCH. Every order and shipment total is unchanged.` (exit code 0): go on.
- `RESULT: every total matches, but some other values changed` (exit code 3): read the
  `CHANGED` lines; STOP and send them unless you're sure they're expected.
- `RESULT: DIFFERENCES - STOP.` (exit code 1): a total differs or something is missing.

Amazon links are compared by SKU and product, not by marketplace, so 0063 – 0065 moving a link
between Amazon UK and Amazon France isn't a difference there: the migrations' own lines (step
3.2) list each move.

## Checks already done (22 October 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev, commit `741f9ad` | tests, migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Full suite on a PC, with the browser tests | 1,091 passed (the 3 that only fail on a PC: backups retention and 2 GitHub-token checks) |
| Migration 0067 on PostgreSQL | up, down, up: fine |
| Dev refreshed from production today (backup `2026-10-22_134423`), upgraded 0051 -> 0067 | ran on production's data; you checked the new features on dev and they're OK |

## Production settings (.env): nothing to change

- **No new setting is required.** New, optional: `SALES_MARKETPLACES` (default `UK,FR`):
  listings, sales and FBA stock are synced for Amazon UK **and Amazon France** from now on
  (Amazon France's stock shows apart on the Stock tab; forecasts and reorders stay Amazon UK).
  Production's Amazon keys already cover France (returns use them today).
- Keep a copy anyway, before the deploy (step 6.2): `cp .env .env.before-v0.7.0`.

## What changes for staff

- **Orders:** VAT and miscellaneous charges (Payments, off unless ticked); internal notes; the
  status is **one dropdown** (Completed, Cancelled and moving back ask first). **DDP orders:**
  carton details required, shipping details (importer of record, transport mode, vessel, ETA per
  destination) and their own **Supplier Agreement (DDP)**.
- **Shipments:** the status is **one dropdown** (Received opens the received-units form); after
  the order's last shipment, a window offers to complete the order; saving a freight paid date
  offers In transit. **Super admins** can move a status back, even from Received (the receipt is
  reversed: storage and Transit).
- **Products:** one picture per product; Amazon products filters (marketplace, mapping state,
  **FBA / FBM**) stay put, and a refused link says exactly what differs; weights and sizes to 2
  decimals.
- **Stock:** Amazon France's stock shows apart from Amazon UK's (when the product is linked to
  France).
- **Product cost:** USD left, GBP right; any order currency; DDP orders; VAT paid to UK
  suppliers.
- **Reports -> eBay reports:** Monthly report (real fees, discounts, postage by weight,
  advertising cost) and Settings.
- **Returns:** Amazon UK / France / both. **Suppliers:** country from a list. Lists: Show 25 /
  50 / 100, remembered per person.

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token (production's deploy uses it), disk space, and the
release folder:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.7.0 && chmod 700 /opt/backups/release-v0.7.0
```

Expected: the token file shows `-rw-------`; at least 10 GB free on both lines. **STOP if** the
token is missing or there's less than 10 GB.

---

## Step 1: full production backup, and your PC backup

**1.1 [SERVER]**

```
/opt/homiely-insights/scripts/backup.sh prod
```

Expected, at the end: `Backup ok: prod 2026-10-..._...... (off-site: ok)`. **Write the name**
(the date_time part): `______________________`. That backup is what dev gets in step 2.
**STOP if** it doesn't end with `Backup ok`. `(off-site: failed)` alone isn't a stop (the local
copy and your PC copy are enough), but tell me.

**1.2 [PC POWERSHELL]**

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

Expected: it finishes without errors and a new dated copy appears. **STOP if** it reports an
error.

---

## Step 2: refresh dev from that backup, with v0.6.1's code

Dev gets production's data **and production's code (v0.6.1)**, so the snapshot in step 3 sees
exactly what production has before the upgrade.

**2.1 [SERVER]** Save dev's catalogue first (dev has production's since this morning, plus
anything changed on dev since): the refresh in 2.3 replaces it.

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.7.0.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** it says `NOTHING EXPORTED`
or an error.

**2.2 [SERVER]** Dev's folder to v0.6.1 (code only):

```
cd /opt/homiely-dev
git fetch -q --tags origin
git checkout -q --detach v0.6.1
git log -1 --format='%h %s'
docker compose build
```

Expected: `3362f06 Merge pull request #13 from mdsr5555/dev`, then the image builds. **STOP
if** `git checkout` complains about local changes.

**2.3 [SERVER]** Copy production's backup from step 1 into dev. Dev's catalogue is saved (2.1),
so `--discard-dev-catalogue`. It asks you to type `YES` (capitals):

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --discard-dev-catalogue
```

Expected: `This replaces ALL the data in dev with production's backup <name>`: the name must be
**the one you wrote in 1.1**. Then the restore, `Making the dev copy safe`, and `dev now has
production's data from <name>.` **STOP if** the name isn't yours (type anything but YES and
nothing changes), or it doesn't end with `now has production's data`.

**2.4 [SERVER]** Dev runs v0.6.1 on production's data, at 0051:

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0051 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Snapshot, before the new code** (the script from the `dev` branch, run inside
dev's v0.6.1 container):

```
cd /opt/homiely-dev
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.7.0/release_reconcile.py
docker cp /opt/backups/release-v0.7.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.7.0/dev-before.json
```

Expected: `Snapshot: N orders, N shipments, database 0051`. **STOP if** there's an error or the
database isn't `0051`.

**3.2 [SERVER] Deploy the new code to dev** (the dev branch: builds, upgrades 0051 -> 0067,
starts), keeping the output:

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.7.0/dev-deploy.log
```

Expected (a few minutes):
1. `Deploying dev to dev`, `Checked out dev (...)`, the build.
2. `Running upgrade 0051 -> 0052` up to `Running upgrade 0066 -> 0067`, with these lines in
   between:
   - 0060: `Supplier countries: N matched to the list, N to choose by hand` (and those to
     choose).
   - 0063: `Amazon France links: N moved under Amazon France, N uncertain (left as they are)`,
     then each one.
   - 0064: `Amazon listings without a marketplace: N given their marketplace, N to assign by
     hand ...`, then each one.
   - 0065: `Amazon France links moved by mistake: N put back`.
3. `Deployed dev to dev`.

**STOP if** you see `Traceback`, `ERROR` or `DEPLOY FAILED`. Send me the 0060 / 0063 / 0064 /
0065 lines either way: I'll check the moves look right before production.

**3.3 [SERVER] Compare**, inside the new container:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.7.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.0/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.7.0/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected: every order and shipment `MATCHES`, `TOTALS THAT DIFFER OR RECORDS MISSING (0)`,
`OTHER VALUES THAT CHANGED (0)`, and **`RESULT: MATCH`**, `exit code: 0`. Every count the same
(suppliers, users, returns, sales rows, eBay orders, master products, catalogue links, orders,
shipments; activity log entries may only go up).

**STOP if** `exit code: 1` or `3`: send me `dev-compare.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests:**

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.7.0/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
```

Expected: the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link); `No eBay buyer
details stored.`; the tests end with **`0 failed`**. **STOP if** a test fails or buyer details
are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.inventory.homiely.com>. Open each link in `dev-checklist.txt`
(`cat /opt/backups/release-v0.7.0/dev-checklist.txt`):

1. **ORDERS** and **SHIPMENTS**: each page shows the status, units and totals in the checklist.
2. **PRODUCT COST**: the SKU in the checklist; USD left, GBP right.
3. **Products -> Amazon products**, Amazon France: the links 0063 – 0065 moved are under the
   right marketplace; **Marketplace unknown** lists the ones 0064 left to assign.
4. **Suppliers**: any 0060 couldn't match show their old country text; nothing else changed.
5. **Stock**: a product linked to Amazon France shows an Amazon France block.

**STOP if** a figure differs from the checklist, a page errors, or something looks wrong: send
me which and a screenshot.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.7.0": `## Unreleased` becomes `## v0.7.0
(DD October 2026)`, pushed to dev. **[GITHUB]** Wait for the checks on that commit.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.7.0**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.7.0** on main's merge commit, pushes the tag,
brings dev level with main, and waits until GitHub's checks on main are green (the production
deploy refuses otherwise). Expected: "v0.7.0 tagged on <commit>, CI green".

---

## Step 6: production

Pick a quiet moment, away from the sales syncs on the hour every 3 hours (00:00, 03:00 …
21:00), e.g. 10:20. Tell staff not to edit orders or shipments for 15 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**STOP if** it errors.

**6.2 [SERVER] Production snapshot**, with v0.6.1 still running. The script comes from the
v0.7.0 tag and must be the same file as dev's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.7.0
git fetch -q --tags origin
git show v0.7.0:scripts/release_reconcile.py > /opt/backups/release-v0.7.0/release_reconcile.prod.py
cmp /opt/backups/release-v0.7.0/release_reconcile.py /opt/backups/release-v0.7.0/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.7.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.7.0/prod-before.json
```

Expected: `same script as the rehearsal`, then `Snapshot: N orders, N shipments, database
0051` (the same as dev's in 3.1, or a few more if orders or shipments were added since step 1).
**STOP if** the scripts differ, or the database isn't `0051`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.7.0 2>&1 | tee /opt/backups/release-v0.7.0/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.7.0 to prod`.
2. `CI check: CI passed on <commit> (tests, migrations, security): https://github.com/...`.
3. The pre-deploy backup: `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before
   deploying: <date_time>`. **Write the name here:** `______________________` (for a rollback).
4. `Checked out v0.7.0 (...)`, the build.
5. `Running upgrade 0051 -> 0052` … `Running upgrade 0066 -> 0067`, with the same migration
   lines as in 3.2 (the same numbers, unless links or suppliers changed in production since).
6. `Deployed v0.7.0 to prod (...); was v0.6.1.`

**STOP if**:
- `Not deploying v0.7.0: ...` (CI check), `The backup failed, so nothing was deployed.`,
  `isn't on main` or `There's no tag`: **nothing was changed**. Send me the output.
- `DEPLOY FAILED` and `Putting the previous version (v0.6.1) back...`: go to **Rollback A**.

**6.4 [SERVER] Keep the pre-deploy backup safe.** A later backup the same day would replace it
(one per day is kept); `SAFE-` folders are never removed. Use the name from 6.3:

```
cp -a /opt/backups/prod/<THE-NAME-FROM-6.3> /opt/backups/SAFE-prod-before-v0.7.0
ls /opt/backups/SAFE-prod-before-v0.7.0
```

(Replace `<THE-NAME-FROM-6.3>` with the name you wrote, e.g. `2026-10-23_102012`.) Expected:
the backup's files listed.

**6.5 [SERVER] Compare** (it must match the dev rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.7.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.7.0/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.7.0/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.7.0/prod-compare.txt) && echo "same as the dev rehearsal"
```

Expected: `RESULT: MATCH`, `exit code: 0`, and `same as the dev rehearsal`. A `NOTES` line
"amazon_status updated by Amazon's inbound check" is fine (the new worker checked Amazon as it
started).

**STOP if** `exit code: 1` or `3`, or `diff` prints lines: don't let staff in yet, send me
`prod-compare.txt`, and be ready for **Rollback B**.

**6.6 [SERVER] Health and privacy:**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
```

Expected: `0067 (head)`; `web`, `worker`, `db` running; `{"status":"ok"}`; `No eBay buyer
details stored.` **STOP if** any of these differ.

**6.7 [SERVER] The syncs keep running** (Amazon UK and now France; the one-off eBay re-read
from 0056):

```
cd /opt/homiely-insights
docker compose logs --since 15m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, ...)`, then `sync_listings finished`, `sync_inventory finished`
and `sync_usd_rates finished` (they run at start-up), with no `failed`. The eBay re-read runs in
the background and can take a while.

**[BROWSER]** In production (<https://inventory.homiely.com>):
- **Settings -> Amazon sync**: those runs, green.
- **Products -> eBay products**: the eBay connection is still connected.
- **Stock**: Amazon France blocks appear once the inventory sync has run.
- Later, after the next sales sync on the next hour divisible by 3:
  `docker compose logs worker | grep -E "sync_sales (finished|failed)" | tail -2` (finished).

**STOP if** a sync says `failed` twice in a row: send me the lines.

**6.8 [BROWSER]** Log in; open one order and one shipment from `dev-checklist.txt` (the same
numbers exist in production, at `https://inventory.homiely.com/...` instead of `dev.`),
Products -> Product cost, Products -> Amazon products, Returns. Then tell staff they can carry
on.

---

## Step 7: afterwards

- **Assign by hand** what 0064 listed (Products -> Amazon products, Marketplace unknown) and
  choose the country for any supplier 0060 couldn't match.
- Bring back anything you changed only on dev, if needed: it's in
  `/opt/homiely-transfer/catalogue-export-dev-before-v0.7.0.json` (ask Claude Code).
- Next morning: the nightly backup ran (`ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.7.0` and `/opt/backups/SAFE-prod-before-v0.7.0` until the next
  release; delete them afterwards.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.6.1 back by itself. Check that
it says `The previous version (v0.6.1) is running again.` and that the site works. **Don't run
the restore command it prints** unless the site misbehaves: the upgrade runs as one transaction,
so a failed upgrade leaves the database at 0051, as it was. Confirm:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0051 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.7.0 is running but must go** (compare shows differences we can't accept, or something is
badly wrong): back to v0.6.1's code **and** the backup the deploy took in 6.3. A downgrade isn't
enough: 0058, 0060 and 0063 – 0065 change data. Anything entered since the deploy is lost from
the live app (the restore takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.6.1
cp .env.before-v0.7.0 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.7.0 --i-understand-prod
docker compose exec web alembic current       # 0051 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then check with the snapshot that production is back exactly as before the deploy: it should
say `RESULT: MATCH`:

```
docker cp /opt/backups/release-v0.7.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tail -3
```

Tell staff that changes since the deploy are gone. Dev keeps v0.7.0 for fixing; the next try
starts again at step 1.

---

## Known, not blocking

- rclone's shared Google Drive client_id (the off-site backups) is being retired during 2026:
  create your own client_id before it stops working (the backup prints the link).
- `shipments.usd_to_gbp` and `company_profile.card_fee_percent` are still unused; dropping them
  needs its own release (`--allow-destructive`).
- A CI check that upgrades from the last release **with data** is still worth adding: the
  rehearsal in step 3 does it by hand.
