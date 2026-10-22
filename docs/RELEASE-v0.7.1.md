# Release v0.7.1: runbook

From **v0.7.0** (production today, database version **0067**) to **v0.7.1** (database **0069**).
Do the steps in order and **stop** at any STOP condition: nothing in this runbook is worth
pushing through a surprise. Send Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server, as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.7.1`:
the reconciliation script, the snapshots (no personal data, but still: root only), the reports
and the logs.

## What this release does to the data

Two database changes, in one transaction (if one fails, the database stays at 0067):

| Migration | What it does to existing data |
|---|---|
| 0068 | eBay Finances API transactions (amounts, types, eBay's references; never buyer details) for the eBay Monthly report's summary. **Only adds an empty table**: the first eBay fees sync after the deploy reads a year back to fill it. |
| 0069 | **Storage disconnected.** The automatic Storage entries that receipts made (shipment legs and DDP deliveries to Private UK) and their reversals are kept, but **marked excluded**, so they no longer count in Storage. Entries made by hand stay. Prints `0069 Storage: N automatic entries kept but excluded from Storage figures.`, each entry, and the units it takes off Storage per product. On dev (22 October): 6 entries; the two that count take 100 and 200 units off two products (SH-2026-005 and SH-2026-007, received on 21/10). |

After the deploy, one more change to the data, by hand (step 6.8): **`scripts.fix_returns`** puts
every stored Amazon return under its own order's marketplace and removes the copies stored under
both (on dev: France 5 -> 6, UK 44 -> 38, 5 copies removed, none left undecided). It only reads
Amazon's reports and changes the returns table, nothing else.

**The reconciliation** (`scripts/release_reconcile.py`, read-only, unchanged since v0.7.0)
proves the orders and shipments came through: a **snapshot** before the upgrade, a **compare**
after it. It doesn't look at Storage or forecasts (both change on purpose in this release). Its
result line is one of:

- `RESULT: MATCH. Every order and shipment total is unchanged.` (exit code 0): go on.
- `RESULT: every total matches, but some other values changed` (exit code 3): read the
  `CHANGED` lines; STOP and send them unless you're sure they're expected.
- `RESULT: DIFFERENCES - STOP.` (exit code 1): a total differs or something is missing.

## Checks already done (22 October 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev, commits `b2feb82`, `7b38eae`, `13c8bc6` | tests, migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Full suite on a PC, with the browser tests | 1,099 passed (the 7 that only fail on a PC: 4 PDF tests without the PDF library, backups retention, 2 GitHub-token checks) |
| Dev upgraded 0067 -> 0069 on production's data | 0069 listed 6 entries, as above; you checked the new features on dev and they're OK |
| `scripts.fix_returns` on dev | 43 returns by their order's marketplace, 1 by its SKU's, 0 undecided; FBA-FRF-BLK-01-FR's 6 returns under Amazon France |

## Production settings (.env): nothing to change

- **No new setting is required.** New, optional (the defaults are what you want):
  - `ORDER_NOW_DAYS` (default `10`) and `ORDER_SOON_DAYS` (default `60`): the stock status
    colours. `LEAD_TIME_DAYS` / `TARGET_COVER_DAYS` now only set the order-by date and suggested
    order.
  - `STORAGE_AUTOMATION` (default `false`): Storage stays disconnected until it's redesigned.
- Keep a copy anyway, before the deploy (step 6.2): `cp .env .env.before-v0.7.1`.

## What changes for staff

- **Forecast** (Stock, SKU pages, Overview): Amazon UK, Amazon France and eBay sales combined, per
  master product; days left counts Amazon stock in every marketplace. The SKU page's forecast has
  a Breakdown by marketplace.
- **Stock status:** Order now (red) at 10 days or fewer, Order soon (orange) up to 60, Healthy
  (green, was "OK") over 60: expect more products orange and fewer red than before.
- **Orders and Shipments lists** (All statuses): sorted by status, Cancelled last, newest first.
- **Storage:** receiving to Private UK, completing an order and reversing a receipt no longer
  change it; the Storage box shows only what was entered by hand (often 0).
- **Reports -> eBay reports -> Monthly:** opens on this month, with a money summary at the top.
- **Returns:** France returns no longer show under Amazon UK (after step 6.8).
- **Every page:** explanations sit behind an ⓘ icon (hover or click).
- Draft master products save again from Edit Product.

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token (production's deploy uses it), disk space, and the
release folder:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.7.1 && chmod 700 /opt/backups/release-v0.7.1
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

## Step 2: refresh dev from that backup, with v0.7.0's code

Dev gets production's data **and production's code (v0.7.0)**, so the snapshot in step 3 sees
exactly what production has before the upgrade.

**2.1 [SERVER]** Save dev's catalogue first: the refresh in 2.3 replaces it.

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.7.1.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** it says `NOTHING EXPORTED`
or an error.

**2.2 [SERVER]** Dev's folder to v0.7.0 (code only):

```
cd /opt/homiely-dev
git fetch -q --tags origin
git checkout -q --detach v0.7.0
git log -1 --format='%h %s'
docker compose build
```

Expected: `82f6855 Merge pull request #14 from mdsr5555/dev`, then the image builds. **STOP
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

**2.4 [SERVER]** Dev runs v0.7.0 on production's data, at 0067:

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0067 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Snapshot, before the new code** (the script from the `dev` branch, run inside
dev's v0.7.0 container):

```
cd /opt/homiely-dev
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.7.1/release_reconcile.py
docker cp /opt/backups/release-v0.7.1/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.7.1/dev-before.json
```

Expected: `Snapshot: N orders, N shipments, database 0067`. **STOP if** there's an error or the
database isn't `0067`.

**3.2 [SERVER] Deploy the new code to dev** (the dev branch: builds, upgrades 0067 -> 0069,
starts), keeping the output:

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.7.1/dev-deploy.log
```

Expected (a few minutes):
1. `Deploying dev to dev`, `Checked out dev (...)`, the build.
2. `Running upgrade 0067 -> 0068`, `Running upgrade 0068 -> 0069`, then
   `0069 Storage: N automatic entries kept but excluded from Storage figures.` and each entry
   (by master SKU), then the units taken off Storage per product.
3. `Deployed dev to dev`.

**STOP if** you see `Traceback`, `ERROR` or `DEPLOY FAILED`. Send me the 0069 lines either way.

**3.3 [SERVER] Compare**, inside the new container:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.7.1/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.1/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.7.1/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected: every order and shipment `MATCHES`, `TOTALS THAT DIFFER OR RECORDS MISSING (0)`,
`OTHER VALUES THAT CHANGED (0)`, and **`RESULT: MATCH`**, `exit code: 0`. Every count the same
(activity log entries may only go up).

**STOP if** `exit code: 1` or `3`: send me `dev-compare.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests:**

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.7.1/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
```

Expected: the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link); `No eBay buyer
details stored.`; the tests end with **`0 failed`**. **STOP if** a test fails or buyer details
are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.inventory.homiely.com>. Open each link in `dev-checklist.txt`
(`cat /opt/backups/release-v0.7.1/dev-checklist.txt`):

1. **ORDERS** and **SHIPMENTS**: each page shows the status, units and totals in the checklist.
2. **PRODUCT COST**: the SKU in the checklist; same figures as in production.
3. **Stock**: the two products 0069 listed show Storage without those units; status dots follow
   10 / 60 days.
4. **Orders** and **Shipments** lists: sorted by status, Cancelled last.

**STOP if** a figure differs from the checklist, a page errors, or something looks wrong: send
me which and a screenshot.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.7.1": `## Unreleased` becomes `## v0.7.1
(DD October 2026)`, pushed to dev. **[GITHUB]** Wait for the checks on that commit.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.7.1**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.7.1** on main's merge commit, pushes the tag,
brings dev level with main, and waits until GitHub's checks on main are green (the production
deploy refuses otherwise). Expected: "v0.7.1 tagged on <commit>, CI green".

---

## Step 6: production

Pick a quiet moment, away from the sales syncs on the hour every 3 hours (00:00, 03:00 …
21:00), e.g. 10:20. Tell staff not to edit orders or shipments for 15 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**STOP if** it errors.

**6.2 [SERVER] Production snapshot**, with v0.7.0 still running. The script comes from the
v0.7.1 tag and must be the same file as dev's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.7.1
git fetch -q --tags origin
git show v0.7.1:scripts/release_reconcile.py > /opt/backups/release-v0.7.1/release_reconcile.prod.py
cmp /opt/backups/release-v0.7.1/release_reconcile.py /opt/backups/release-v0.7.1/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.7.1/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.7.1/prod-before.json
```

Expected: `same script as the rehearsal`, then `Snapshot: N orders, N shipments, database
0067` (the same as dev's in 3.1, or a few more if orders or shipments were added since step 1).
**STOP if** the scripts differ, or the database isn't `0067`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.7.1 2>&1 | tee /opt/backups/release-v0.7.1/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.7.1 to prod`.
2. `CI check: CI passed on <commit> (tests, migrations, security): https://github.com/...`.
3. The pre-deploy backup: `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before
   deploying: <date_time>`. **Write the name here:** `______________________` (for a rollback).
4. `Checked out v0.7.1 (...)`, the build.
5. `Running upgrade 0067 -> 0068`, `Running upgrade 0068 -> 0069`, with the same 0069 lines as
   in 3.2 (the same entries, unless shipments were received since).
6. `Deployed v0.7.1 to prod (...); was v0.7.0.`

**STOP if**:
- `Not deploying v0.7.1: ...` (CI check), `The backup failed, so nothing was deployed.`,
  `isn't on main` or `There's no tag`: **nothing was changed**. Send me the output.
- `DEPLOY FAILED` and `Putting the previous version (v0.7.0) back...`: go to **Rollback A**.

**6.4 [SERVER] Keep the pre-deploy backup safe.** A later backup the same day would replace it
(one per day is kept); `SAFE-` folders are never removed. Use the name from 6.3:

```
cp -a /opt/backups/prod/<THE-NAME-FROM-6.3> /opt/backups/SAFE-prod-before-v0.7.1
ls /opt/backups/SAFE-prod-before-v0.7.1
```

(Replace `<THE-NAME-FROM-6.3>` with the name you wrote, e.g. `2026-10-23_102012`.) Expected:
the backup's files listed.

**6.5 [SERVER] Compare** (it must match the dev rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.7.1/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.1/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.7.1/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.7.1/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.7.1/prod-compare.txt) && echo "same as the dev rehearsal"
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

Expected: `0069 (head)`; `web`, `worker`, `db` running; `{"status":"ok"}`; `No eBay buyer
details stored.` **STOP if** any of these differ.

**6.7 [SERVER] The syncs keep running:**

```
cd /opt/homiely-insights
docker compose logs --since 15m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, ...)`, then `sync_listings finished`, `sync_inventory finished`
and `sync_usd_rates finished` (they run at start-up), with no `failed`. **STOP if** a sync says
`failed` twice in a row: send me the lines.

**6.8 [SERVER] Returns under their own order's marketplace** (about an hour; it keeps running if
your connection drops). Start it away from the hour divisible by 3 (the sales sync), and **don't
deploy or restart anything while it runs** (it runs in the worker):

```
cd /opt/homiely-insights
nohup docker compose exec -T worker python -m scripts.fix_returns > /opt/backups/release-v0.7.1/prod-fix_returns.log 2>&1 &
sleep 2; tail -f /opt/backups/release-v0.7.1/prod-fix_returns.log
```

Expected: `Returns before: FR 5 rows ..., UK 44 rows ...` (or a few more), `orders 1/5 read …`
to `5/5`, `returns 1/2 re-read`, `2/2`, then `Returns after: …`, `Copies removed …` and how each
was decided. Ctrl+C stops watching (not the repair). If it says `Not started: … sync is running`,
wait a few minutes and run the `nohup` line again. Send me the lines from `Returns after:` down.
**STOP if** it ends with `Problems`: send me the log (nothing in those periods was changed; it can
run again).

**6.9 [BROWSER] eBay: reconnect** (the Monthly report summary and the red messages on eBay
reports need eBay's Finances and Marketing permissions): **Products -> eBay products ->
Connect**, the same seller. The next eBay fees sync then reads a year of eBay's money
transactions into the Monthly report's summary.

**6.10 [BROWSER]** Log in; open one order and one shipment from `dev-checklist.txt` (the same
numbers exist in production, at `https://inventory.homiely.com/...` instead of `dev.`), Stock,
Overview, Returns (FBA-FRF-BLK-01-FR under Amazon France, once 6.8 is done), Reports -> eBay
reports -> Monthly. Then tell staff they can carry on.

---

## Step 7: afterwards

- Bring back anything you changed only on dev, if needed: it's in
  `/opt/homiely-transfer/catalogue-export-dev-before-v0.7.1.json` (ask Claude Code).
- Next morning: the nightly backup ran (`ls /opt/backups/prod | tail -2`), and the eBay Monthly
  report's summary shows figures for October.
- Keep `/opt/backups/release-v0.7.1` and `/opt/backups/SAFE-prod-before-v0.7.1` until the next
  release; delete them afterwards. `/opt/backups/release-v0.7.0` and
  `/opt/backups/SAFE-prod-before-v0.7.0` can go once v0.7.1 has run well for a few days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.7.0 back by itself. Check that
it says `The previous version (v0.7.0) is running again.` and that the site works. **Don't run
the restore command it prints** unless the site misbehaves: the upgrade runs as one transaction,
so a failed upgrade leaves the database at 0067, as it was. Confirm:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0067 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.7.1 is running but must go** (compare shows differences we can't accept, or something is
badly wrong): back to v0.7.0's code **and** the backup the deploy took in 6.3 (0069 and the
returns repair change data). Anything entered since the deploy is lost from the live app (the
restore takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.7.0
cp .env.before-v0.7.1 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.7.1 --i-understand-prod
docker compose exec web alembic current       # 0067 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then check with the snapshot that production is back exactly as before the deploy: it should
say `RESULT: MATCH`:

```
docker cp /opt/backups/release-v0.7.1/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.7.1/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tail -3
```

Tell staff that changes since the deploy are gone. Dev keeps v0.7.1 for fixing; the next try
starts again at step 1.

---

## Known, not blocking

- rclone's shared Google Drive client_id (the off-site backups) is being retired during 2026:
  create your own client_id before it stops working (the backup prints the link).
- `shipments.usd_to_gbp` and `company_profile.card_fee_percent` are still unused; dropping them
  needs its own release (`--allow-destructive`).
- Storage is to be redesigned; until then `STORAGE_AUTOMATION=true` would bring the automatic
  entries back (new ones only: the excluded ones stay excluded).
