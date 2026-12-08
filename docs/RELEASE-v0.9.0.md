# Release v0.9.0: runbook

From **v0.8.1** (production today, database version **0076**) to **v0.9.0** (database **0086**).
Only the code moves: production's data stays as it is, apart from the changes the migrations make
(listed below). Do the steps in order and **stop** at any STOP condition: send Claude Code the
output and decide together.

- **[SERVER]**: in your SSH session on the server (`ssh homiely-new`), as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.9.0`
(root only): the check scripts, the snapshots, the reports and the logs.

## Keeping everything safe

- **Production's data:** a full backup before anything (step 1, kept on the server, off-site and
  on your PC), and the backup the deploy itself takes (step 6.4), copied to
  `/opt/backups/SAFE-prod-before-v0.9.0` (never removed by the nightly clean-up).
- **Production's code:** v0.8.1 stays tagged on GitHub; the deploy keeps the previous version
  ready and puts it back by itself if anything fails. Production's settings are copied to
  `.env.before-v0.9.0` (step 6.2) before the new ones are added.
- **Proof the data came through:** the same two read-only checks as v0.8.0, before and after the
  upgrade, first on dev (the rehearsal) and then on production: `release_reconcile.py` (every
  order and shipment) and `release_tables.py` (every table, byte for byte; it now covers the new
  `support` schema too).

## What this release does to the data

Ten database changes, in one transaction (if one fails, the database stays at 0076). **All are
additive:** new tables, new columns, a wider list of notification kinds. No existing row is changed
or removed, and none of them prints anything.

| Migration | What it does to existing data |
|---|---|
| 0077 | **Adds two empty tables:** Amazon shipments (FBA inbound) and their SKU lines. |
| 0078 | **Adds three columns** to notifications (message, link, key) and two new kinds (shipment not arrived, freight paid). |
| 0079 | **Adds an empty table:** Missing product costs. |
| 0080 | **Adds three empty tables:** the Amazon Ads connection, profiles and daily rows. |
| 0081 | **Adds two columns** to Amazon shipments (ship-from country and town). |
| 0082 | **Adds a column** to Amazon shipments (partnered carrier). |
| 0083 | **Adds the `support` schema** with two empty tables: carrier claims and their history. |
| 0084 | **Adds an empty table:** eBay account deletion notifications, counts per day. |
| 0085 | **Adds four empty tables:** Support's eBay queue, suggestions, decisions and Claude calls. No buyer data. |
| 0086 | **Adds an empty table:** Amazon Ads reports asked for. |

## What changes for staff

- **Support** (new menu): eBay customer support (the inbox: Action needed, Waiting for buyer,
  Done; the assistant suggests, a person decides; **nothing is ever sent to a buyer**) and
  **Carrier claims** (Evri, Royal Mail, Yodel, Other).
- **Shipments → Amazon shipments:** every FBA inbound shipment, synced twice a day.
- **Notifications in the bell:** shipments not arrived after 30 days; freight paid but the order
  still Ready for shipment.
- **Products → Product cost → Missing product costs** (e.g. bundles).
- **Amazon Profit & Loss overhaul** (Including / Excluding VAT switch, faster, ROI, product costs).
- **Amazon reports → Advertising:** Amazon Ads spend per SKU and campaign (once connected, step 7).
- New permissions: `support.view`, `support.claims`, `support.review`,
  `product_cost.manual_edit`, `amazon_ads.manage`.

## Production settings (.env): new ones

Added in step 6.2, after the copy. Secrets are typed at a hidden prompt or generated on the server:
never pasted into a chat, never shown on screen.

| Setting | Value on production |
|---|---|
| `EBAY_DELETION_TOKEN` | generated on the server (48 characters); typed into eBay's developer portal later |
| `SUPPORT_ALLOW_WRITES` | `false` (nothing is sent to buyers in this release) |
| `ANTHROPIC_API_KEY` | the **homiely-support-prod** key, typed at a hidden prompt |
| `SUPPORT_AI_MODEL` | `claude-opus-5-5` |
| `SUPPORT_AI_EFFORT` | `medium` |
| `SUPPORT_AI_MONTHLY_BUDGET_USD` | `30` (a hard cap, in code: no Claude call once the month reaches it) |
| `SUPPORT_EBAY_SCHEDULED` | `true` (checks every 2 hours, 08:00-20:00) |
| `SUPPORT_CHECK_HOURS` | `8-20/2` |
| `AMAZON_ADS_CLIENT_ID`, `AMAZON_ADS_CLIENT_SECRET` | copied from dev's `.env` (the same security profile) |
| `AMAZON_ADS_TOKEN_KEY` | a new key generated on the server (each copy has its own) |

**[BROWSER] before step 6:** on Amazon's developer console, the Login with Amazon security
profile's **Allowed Return URLs** must include `https://inventory.homiely.com/amazon-ads/callback`
(next to the dev one).

## Checks already done (8 December 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev | tests (6 parts), migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Dev upgraded 0076 -> 0086 step by step during development | every migration ran |
| Support → eBay on dev | eBay's open cases read, tracking found (Evri), Claude suggestions ($0.02 a case), Waiting for buyer skips Claude |
| Amazon Ads on dev | connected, 515 rows, reports collected later when Amazon is slow |

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token, disk space, and the release folder with the check
scripts:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.9.0 && chmod 700 /opt/backups/release-v0.9.0
cd /opt/homiely-dev && git fetch -q --tags origin
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.9.0/release_reconcile.py
git show origin/dev:scripts/release_tables.py > /opt/backups/release-v0.9.0/release_tables.py
git show origin/dev:scripts/migration_check.py > /opt/backups/release-v0.9.0/migration_check.py
ls /opt/backups/release-v0.9.0
```

Expected: the token file shows `-rw-------`; at least 10 GB free on both lines; the three scripts
listed. **STOP if** the token is missing or there's less than 10 GB.

---

## Step 1: full production backup, and your PC backup

**1.1 [SERVER]**

```
/opt/homiely-insights/scripts/backup.sh prod
```

Expected, at the end: `Backup ok: prod 2026-12-..._...... (off-site: ok)`. **Write the name**
(the date_time part): `______________________`. That's what dev gets in step 2. **STOP if** it
doesn't end with `Backup ok`.

**1.2 [PC POWERSHELL]**

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

Expected: it finishes without errors and a new dated copy appears. **STOP if** it reports an error.

---

## Step 2: refresh dev from that backup, with v0.8.1's code

Dev gets production's data **and production's code (v0.8.1)**, so the "before" checks in step 3
see exactly what production has before the upgrade.

**What dev loses:** everything only dev has: its Amazon Ads connection and ad data, Support's
eBay queue and suggestions, carrier claims typed on dev, Missing product costs typed on dev.
Dev's own eBay connection is saved and put back by the refresh. You reconnect Amazon Ads on dev
afterwards (step 7); its first sync loads 3 weeks.

**2.1 [SERVER]** Save dev's catalogue first (the refresh replaces it):

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.9.0.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** `NOTHING EXPORTED` or an error.

**2.2 [SERVER]** Dev's folder to v0.8.1 (code only):

```
cd /opt/homiely-dev
git checkout -q --detach v0.8.1
git log -1 --format='%h %s'
docker compose build
```

Expected: `c2432d5 Merge pull request #20 …`, then the image builds. **STOP if** `git checkout`
complains about local changes.

**2.3 [SERVER]** Production's backup from step 1 into dev. It asks you to type `YES` (capitals):

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --discard-dev-catalogue
```

Expected: `This replaces ALL the data in dev with production's backup <name>`: **the name you
wrote in 1.1**. Then `Saved dev's own eBay connection`, the restore, `Making the dev copy safe`,
and `dev now has production's data from <name>.` **STOP if** the name isn't yours (type anything
but YES and nothing changes).

**2.4 [SERVER]**

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0076 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Before the new code:** the order and shipment snapshot, and every table's fingerprint:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.0/dev-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.0:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-before.txt
```

Expected: `Snapshot: N orders, N shipments, database 0076`; then `Database version: 0076`, the
counts, `Database: N tables, N rows …` and `Per table: /release/dev-tables-before.txt`. **STOP if**
there's an error or the database isn't `0076`.

**3.2 [SERVER] Deploy the new code to dev** (the dev branch: builds, upgrades 0076 -> 0086, starts):

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.9.0/dev-deploy.log
```

Expected (a few minutes): `Running upgrade 0076 -> 0077` … `0085 -> 0086`, then `Deployed dev to
dev`. **STOP if** you see `Traceback`, `ERROR` or `DEPLOY FAILED`.

**3.3 [SERVER] Compare**, orders and shipments, then every table:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.0/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.0/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.0:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-after.txt
python3 /opt/backups/release-v0.9.0/release_tables.py /opt/backups/release-v0.9.0/dev-tables-before.txt /opt/backups/release-v0.9.0/dev-tables-after.txt | tee /opt/backups/release-v0.9.0/dev-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. The reconciliation: every order and shipment `MATCHES`, **`RESULT: MATCH`**, `exit code: 0`.
   Or `exit code: 3` with only `CHANGED  Count: activity log entries 1290 -> 1298` (the rehearsal
   on 8 December): the new shipment reminders, sent when the worker starts, are logged on their
   orders and shipments (notifications 0 -> 16 in the tables). Fine.
2. The tables: `MUST MATCH (N tables the same, 0 problems)`, the RELEASE list (the 0077-0086
   tables), and **`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N
   tables the same.`**, `exit code: 0`.

**STOP if** either says `exit code: 1` (or the reconciliation `3`): send me `dev-compare.txt` and
`dev-tables.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests:**

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.9.0/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
```

Expected: the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link); `No eBay buyer
details stored.`; the tests run in 6 parts (each `Part N of 6: passed`) and end with **`RESULT: all 6 parts passed (0 failed).`**. **STOP if** a test fails or buyer details are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.inventory.homiely.com>.

1. Open each link in `dev-checklist.txt` (`cat /opt/backups/release-v0.9.0/dev-checklist.txt`):
   each order and shipment shows the status, units and totals in the checklist.
2. Products → Master products, Amazon products and eBay products look as before.
3. The new pages open without errors: Support → eBay (press **Check now**, wait a few minutes,
   reload: the open cases are listed), Support → Carrier claims, Shipments → Amazon shipments,
   Products → Product cost (Missing product costs at the bottom), Reports → Amazon → Profit & Loss
   (switch Including / Excluding VAT), Reports → eBay → Monthly.

**STOP if** a figure differs, a page errors, or something looks wrong.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.9.0". **[GITHUB]** Wait for the checks.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.9.0**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.9.0** on main's merge commit and waits until
GitHub's checks on main are green (the production deploy refuses otherwise).

---

## Step 6: production

Pick a quiet moment away from the sales sync (every 3 hours on the hour), the eBay syncs (a
quarter past 6, 14 and 22) and the Amazon shipments sync (07:50, 19:50), e.g. **11:10**. Tell
staff not to edit anything for 20 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**6.2 [SERVER] Settings:** a copy of production's `.env`, then the new settings. Nothing is shown
on screen. The last command asks for the **homiely-support-prod** key: paste it and press Enter
(nothing appears while you paste, that's normal).

```
cd /opt/homiely-insights
cp .env .env.before-v0.9.0
grep -cE '^(EBAY_DELETION_TOKEN|SUPPORT_|ANTHROPIC_API_KEY|AMAZON_ADS_)' .env
```

Expected: `0` (none of them set yet). **STOP if** it's not `0`: send me the number (not the file).

```
cd /opt/homiely-insights
{
  echo ""
  echo "# Added for v0.9.0"
  echo "EBAY_DELETION_TOKEN=$(openssl rand -hex 24)"
  echo "SUPPORT_ALLOW_WRITES=false"
  echo "SUPPORT_AI_MODEL=claude-opus-5-5"
  echo "SUPPORT_AI_EFFORT=medium"
  echo "SUPPORT_AI_MONTHLY_BUDGET_USD=30"
  echo "SUPPORT_EBAY_SCHEDULED=true"
  echo "SUPPORT_CHECK_HOURS=8-20/2"
  grep -E '^AMAZON_ADS_CLIENT_(ID|SECRET)=' /opt/homiely-dev/.env
  echo "AMAZON_ADS_TOKEN_KEY=$(docker compose run --rm --no-deps -T web python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
} >> .env
read -rsp "Anthropic key (homiely-support-prod): " KEY; echo; echo "ANTHROPIC_API_KEY=$KEY" >> .env; unset KEY
grep -E '^(EBAY_DELETION_TOKEN|SUPPORT_|ANTHROPIC_API_KEY|AMAZON_ADS_)' .env | sed -E 's/=(.{4}).+/=\1… (set)/; s/=$/= (EMPTY)/'
```

Expected: 11 lines. Long values show only their first 4 characters and `(set)` (e.g.
`SUPPORT_ALLOW_WRITES=fals… (set)`); short ones show whole (`SUPPORT_EBAY_SCHEDULED=true`,
`SUPPORT_AI_MONTHLY_BUDGET_USD=30`). **STOP if** any line says `(EMPTY)`, or
`SUPPORT_ALLOW_WRITES` doesn't start with `fals`.

**6.3 [SERVER] Before the upgrade**, with v0.8.1 still running: the snapshot and the table
fingerprints. The scripts come from the v0.9.0 tag and must be the rehearsal's:

```
cd /opt/homiely-insights
git fetch -q --tags origin
git show v0.9.0:scripts/release_reconcile.py > /opt/backups/release-v0.9.0/release_reconcile.prod.py
cmp /opt/backups/release-v0.9.0/release_reconcile.py /opt/backups/release-v0.9.0/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.9.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.0/prod-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-before.txt
```

Expected: `same script as the rehearsal`; `Snapshot: N orders, N shipments, database 0076`;
`Database version: 0076` and `Per table: …`. **STOP if** the scripts differ or the database isn't `0076`.

**6.4 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.9.0 2>&1 | tee /opt/backups/release-v0.9.0/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.9.0 to prod`; `CI check: CI passed on <commit> …`.
2. `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before deploying: <date_time>`.
   **Write the name here:** `______________________`.
3. `Checked out v0.9.0`, the build; `Running upgrade 0076 -> 0077` … `0085 -> 0086`.
4. `Deployed v0.9.0 to prod (...); was v0.8.1.`

**STOP if** `Not deploying …`, `The backup failed …`, `isn't on main` or `There's no tag`
(nothing was changed); or `DEPLOY FAILED` (go to **Rollback A**).

**6.5 [SERVER] Keep the pre-deploy backup safe** (use the name from 6.4, e.g. `2026-12-09_111012`):

```
cp -a /opt/backups/prod/<THE-NAME-FROM-6.4> /opt/backups/SAFE-prod-before-v0.9.0
ls /opt/backups/SAFE-prod-before-v0.9.0
```

**6.6 [SERVER] Compare** (it must match the rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.9.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.0/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.0/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.0/prod-compare.txt) && echo "same as the dev rehearsal"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-after.txt
python3 /opt/backups/release-v0.9.0/release_tables.py /opt/backups/release-v0.9.0/prod-tables-before.txt /opt/backups/release-v0.9.0/prod-tables-after.txt | tee /opt/backups/release-v0.9.0/prod-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected: `RESULT: MATCH`, `exit code: 0`, `same as the dev rehearsal`; then the tables'
`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N tables the same.`,
`exit code: 0`. A `NOTES` line "amazon_status updated by Amazon's inbound check" is fine. As in
the rehearsal, the reconciliation may say `exit code: 3` with only the activity log count changed
(the shipment reminders); then `diff` prints that one line with production's numbers: fine.

**STOP if** an `exit code` is `1`, a `3` lists anything other than the activity log count, or `diff`
prints any other line: don't let staff in yet, send me
`prod-compare.txt` and `prod-tables.txt`, and be ready for **Rollback B**.

**6.7 [SERVER] Health, privacy and the deletion endpoint:**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
curl -sS "https://inventory.homiely.com/api/support/ebay-deletion?challenge_code=release-check"; echo
```

Expected: `0086 (head)`; `web`, `worker`, `db` running; `{"status":"ok"}`; `No eBay buyer details
stored.`; `{"challengeResponse":"…"}` with 64 letters and digits (the endpoint is live and has
its token). **STOP if** the last line is an error or `503`.

**6.8 [SERVER] The syncs keep running:**

```
cd /opt/homiely-insights
docker compose logs --since 20m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, ...)` and the start-up syncs `finished`, no `failed`. (Amazon
Ads says it's not connected yet: that's fine until step 7.)

**6.9 [BROWSER]** Log in; open one order and one shipment from `dev-checklist.txt` (at
`https://inventory.homiely.com/...`), Stock, Overview, Products, Returns, Reports → Amazon →
Profit & Loss, Reports → eBay → Monthly, Support → eBay, Shipments → Amazon shipments. Then tell
staff they can carry on.

---

## Step 7: afterwards (the same day)

**7.1 [SERVER] Amazon settlements read again** for the new Profit & Loss (10-20 minutes; staff can
keep working):

```
cd /opt/homiely-insights
docker compose exec -T worker python -m worker.jobs sync_settlements
```

Expected: it ends without `Traceback` or `failed`. **STOP if** it does: send me the last 20 lines.

**7.2 [SERVER] The two hand-typed costs** you asked to remove (BPB-15P-RO and
GE-10M-BK-N40-S2). It shows everything first and changes nothing unless you type `YES`:

```
cd /opt/homiely-insights
docker compose exec web python -m scripts.clear_typed_costs BPB-15P-RO GE-10M-BK-N40-S2
```

**7.3 [BROWSER] Connect Amazon Ads on production:** Reports → Amazon → Advertising → **Connect
Amazon Ads**, sign in with the Amazon Ads account, then choose the **UK** and **FR** profiles.
Then **[SERVER]** load the first 90 days (it asks Amazon for the reports; the rest arrive by
themselves within a few hours):

```
cd /opt/homiely-insights
docker compose exec -T worker python -m worker.jobs sync_amazon_ads
```

From tomorrow it syncs by itself at 09:20.

**7.4 [BROWSER] Support → eBay on production:** press **Check now**; within a few minutes the open
cases appear with suggestions. From then on it checks every 2 hours, 08:00-20:00, within the $30 a
month cap. Nothing is ever sent to a buyer.

**7.5 [BROWSER] Dev:** reconnect Amazon Ads on <https://dev.inventory.homiely.com> (Reports →
Amazon → Advertising → Connect, the UK and FR profiles, then Sync: 3 weeks). If Support → eBay
on dev says the eBay connection needs renewing, reconnect it on Products → eBay products.

**7.6 Next:** the eBay keyset switch to deletion notifications (Claude Code gives the
click-by-click steps; it needs production's endpoint from 6.7), then step 3b (buyer messages).

**Next morning:**
- Reports → Amazon → Advertising shows the 90 days; its history shows the collections `done`.
- Products → eBay products → Recent synchronisations: all `success`.
- The nightly backup ran (`ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.9.0` and `/opt/backups/SAFE-prod-before-v0.9.0` until the next
  release; `release-v0.8.0` and `SAFE-prod-before-v0.8.0` can go once v0.9.0 has run well for a
  few days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.8.1 back by itself. Check that it
says `The previous version (v0.8.1) is running again.` and that the site works. The upgrade runs
as one transaction, so the database is still at 0076 (the new settings in `.env` do nothing to
v0.8.1):

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0076 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.9.0 is running but must go:** back to v0.8.1's code, its settings **and** the backup the
deploy took (6.4). Anything entered since the deploy is lost from the live app (the restore takes a
safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.8.1
cp .env.before-v0.9.0 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.9.0 --i-understand-prod
docker compose exec web alembic current       # 0076 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then check production is back exactly as before (it should say `RESULT: MATCH`):

```
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.0:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-restored.txt
python3 /opt/backups/release-v0.9.0/release_tables.py /opt/backups/release-v0.9.0/prod-tables-before.txt /opt/backups/release-v0.9.0/prod-tables-restored.txt | tail -2
```
