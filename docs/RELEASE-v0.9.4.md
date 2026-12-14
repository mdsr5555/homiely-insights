# Release v0.9.4: runbook

From **v0.9.3** (production since 9 December 2026, database **0091**) to **v0.9.4** (database
**0101**). Only the code moves: production's data stays as it is, apart from what the ten
migrations add (listed below). Do the steps in order and **stop** at any STOP condition: send
Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server (`ssh homiely-new`), as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser, or claude.ai.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.9.4`
(root only): the check scripts, the snapshots, the reports and the logs.

## Keeping everything safe

- **Production's data:** a full backup before anything (step 1, on the server, off-site and on your
  PC), and the backup the deploy itself takes (step 6.3), copied to
  `/opt/backups/SAFE-prod-before-v0.9.4` (never removed by the nightly clean-up).
- **Production's code:** v0.9.3 stays tagged on GitHub; the deploy keeps the previous version ready
  and puts it back by itself if anything fails. Production's settings are copied to
  `.env.before-v0.9.4` (step 6.2). **One setting is added, after the deploy:** the company Gmail for
  accountants' emails (step 7.1, typed at hidden prompts).
- **Proof the data came through:** the same two read-only checks as before, first on dev (the
  rehearsal) and then on production: `release_reconcile.py` (every order and shipment) and
  `release_tables.py` (every table, byte for byte). The deploy refuses a database release without
  production's "before" checks from step 6.2.

## What this release does to the data

Ten database changes, in one transaction (if one fails, the database stays at 0091). **No existing
row is changed or removed:** every migration adds new tables, except 0098 (renames a table 0097
created) and 0100 (removes a table 0098 created, never used in production; the migration guard
knows it's reviewed, so the deploy needs no extra flag).

| Migration | What it does to existing data |
|---|---|
| 0092 | **Two new empty tables:** Amazon's inventory health report (by day, kept 90 days) and its stranded inventory. |
| 0093 | **Four new empty tables:** Brand Analytics search queries and catalogue (by week), which weeks were read, and Amazon Ads search terms. |
| 0094 | **One new empty table:** each product's Best Sellers Rank by day. |
| 0095 | **Three new empty tables:** Sales & Traffic (account totals and by ASIN, by day) and each listing's state (Listing Health). |
| 0096 | **One new empty table:** Listing Health's "Suggest with Claude" suggestions, with their cost for the monthly cap. |
| 0097 | **Nine new tables for Reports → Expenses**, empty apart from 4 starting departments. |
| 0098 | The departments table is renamed (HR Management → Departments); **two new empty tables:** accountants, and the export's remembered columns. |
| 0099 | **Three new empty tables** for the Expenses connector's sign-in (apps, sign-ins waiting, token hashes). |
| 0100 | Removes the export's remembered columns table again (the Export page always opens on the default columns). |
| 0101 | **Two new empty tables:** Amazon's inventory ledger adjustments and its reimbursements (Lost & Damaged). |

## What changes for staff

- **Overview** is a compact dashboard: sales for Amazon UK, Amazon France, eBay UK and all channels
  (30 days, ▲/▼ against the 30 before, a daily line), then stock, Amazon shipments, Amazon UK
  listings and compliance. Every tile has an ⓘ saying what it counts.
- **Reports → Amazon:** every tab is built and full width: Profit & Loss, **Sales & Traffic**,
  **Inventory Health**, **Lost & Damaged**, Advertising (Ad orders, Ad units, Total sales, TACoS on
  every order), **Search & Brand**, **Ranking**, **Returns & Quality** and **Listing Health** (with
  Suggest with Claude, capped at 10 dollars a month). Each report has its own permission (inventory
  managers get Inventory Health).
- **Reports → Expenses** (super admins only): subscriptions, purchases, contractors, loans, credit
  cards (last 4 digits only) and an **Export** to CSV or PDF, downloaded or emailed to an accountant
  from the company Gmail. **HR Management** gains **Departments** and **Accountants**.
- **Settings → Claude connectors** shows both Claude connectors: Carrier claims and the new
  **Expenses** one.
- **Support → eBay:** the reply box goes after Approve and send; tracking status is just the
  status; the list keeps its place when you open a conversation.
- Products → Master products: a dot says whether each product shows in Stock. The first sales sync
  of each day re-reads the last 29 days.

## Checks already done (14 December 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev | tests (8 parts), migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Dev upgraded 0091 → 0101 during development | every migration ran |
| New reports on dev | Inventory Health, Search & Brand, Ranking, Sales & Traffic, Listing Health filled by Sync now; Returns & Quality and Lost & Damaged built |
| Expenses on dev | entries, export to PDF, email from the company Gmail to the test address (owner's test) |
| Full test suite on the PC | all pass apart from the 7 that need the server's tools (CI runs them) |

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** Check that production's support checks ran in the last day (from v0.9.3):

```
cd /opt/homiely-insights && docker compose logs --since 24h worker | grep -E "support_ebay.*(finished|failed)" | tail -5
```

Expected: `finished` lines, no `failed`. **STOP if** there are `failed` lines: send them to me.

**0.3 [SERVER]** Remove v0.9.2's rollback (v0.9.3 has run well since 9 December), then check the
token, disk space and make the release folder with the check scripts:

```
rm -rf /opt/backups/SAFE-prod-before-v0.9.2 /opt/backups/release-v0.9.2
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.9.4 && chmod 700 /opt/backups/release-v0.9.4
cd /opt/homiely-dev && git fetch -q --tags origin
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.9.4/release_reconcile.py
git show origin/dev:scripts/release_tables.py > /opt/backups/release-v0.9.4/release_tables.py
git show origin/dev:scripts/migration_check.py > /opt/backups/release-v0.9.4/migration_check.py
ls /opt/backups/release-v0.9.4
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

Expected: `OK: insights.sql.gz`, `OK: uploads.tar.gz`, `Done.` **STOP on** `FAILED` or `MISSING`.

---

## Step 2: refresh dev from that backup, with v0.9.3's code

Dev gets production's data **and production's code (v0.9.3)**, so the "before" checks in step 3
see exactly what production has before the upgrade.

**What dev loses** is everything only dev has:
- dev's Amazon Ads connection and its ad data;
- everything typed into Expenses on dev, the accountants and the HR departments you changed (dev
  copies of production leave Expenses out, and production has none yet);
- the Amazon report data dev synced (Inventory Health, Search & Brand, Ranking, Sales & Traffic,
  Listing Health, Lost & Damaged): Sync now fills them again (step 7.5);
- dev's support queue and suggestions, carrier claims typed on dev;
- both Claude connector approvals on dev: in Claude, the dev connectors need **Connect** again;
- Missing product costs typed on dev.

Dev's settings file is kept, so dev's Gmail settings stay. Expect to reconnect eBay on dev too
(step 7.5), as well as Amazon Ads.

**2.1 [SERVER]** Save dev's catalogue first (the refresh replaces it):

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.9.4.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** `NOTHING EXPORTED` or an error.

**2.2 [SERVER]** Dev's folder to v0.9.3 (code only):

```
cd /opt/homiely-dev
git checkout -q --detach v0.9.3
git log -1 --format='%h %s'
docker compose build
```

Expected: `ceb2ed2 Merge pull request …` (v0.9.3's merge), then the image builds. **STOP if**
`git checkout` complains about local changes.

**2.3 [SERVER]** Production's backup from step 1 into dev. It asks you to type `YES` (capitals):

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --discard-dev-catalogue
```

Expected:
1. `This replaces ALL the data in dev with production's backup <name>`, showing **the name you wrote
   in 1.1**.
2. `Saved dev's own eBay connection`.
3. The restore.
4. `Making the dev copy safe`.
5. `dev now has production's data from <name>.`

**STOP if** the name isn't yours (type anything but YES and nothing changes).

**2.4 [SERVER]**

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0091 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Before the new code:** the order and shipment snapshot, and every table's fingerprint:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.4/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.4/dev-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.4:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-before.txt
```

Expected: `Snapshot: N orders, N shipments, database 0091`; then `Database version: 0091`, the
counts, `Database: N tables, N rows …` and `Per table: /release/dev-tables-before.txt`. **STOP if**
there's an error or the database isn't `0091`.

**3.2 [SERVER] Deploy the new code to dev.** This uses the dev branch: it builds, upgrades 0091 to
0101 and starts.

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.9.4/dev-deploy.log
```

Expected (a few minutes): `Running upgrade 0091 -> 0092`, and so on up to `0100 -> 0101`, then
`Deployed dev to dev`. **STOP if** you see `Traceback`, `ERROR`, `drops a table` or `DEPLOY FAILED`.

**3.3 [SERVER] Compare**, orders and shipments, then every table:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.4/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.4/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.4/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.4:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-after.txt
python3 /opt/backups/release-v0.9.4/release_tables.py /opt/backups/release-v0.9.4/dev-tables-before.txt /opt/backups/release-v0.9.4/dev-tables-after.txt | tee /opt/backups/release-v0.9.4/dev-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. **The reconciliation:** every order and shipment `MATCHES`, **`RESULT: MATCH`**, `exit code: 0`.
   - `exit code: 3` is also fine if the only line is `CHANGED  Count: activity log entries …`. The
     shipment reminders are sent when the worker starts.
2. **The tables:**
   - `MUST MATCH (N tables the same, 0 problems)`;
   - the RELEASE list: the new `amazon_…` tables (inventory health, stranded, search, ranks,
     traffic, listing health, suggestions, ledger adjustments, reimbursements), `departments`,
     `accountants`, the `expense_…` tables;
   - **`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N tables the
     same.`**, `exit code: 0`.

**STOP if** either says `exit code: 1` (or the reconciliation `3` with anything else): send me
`dev-compare.txt` and `dev-tables.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests.** The tests take about 40 minutes,
so run them inside `tmux` (if the SSH connection drops, `tmux attach -t tests` gets you back):

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.9.4/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
tmux new -A -s tests
```

Then, inside tmux:

```
/opt/homiely-dev/scripts/test.sh dev 2>&1 | grep -E "Part|RESULT"
```

Expected:
- the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link). Landed costs now show in
  the order's own currency (£ for orders paid in pounds);
- `No eBay buyer details stored.`;
- 8 lines `Part N of 8: passed`, then **`RESULT: all 8 parts passed (0 failed).`** (The rehearsal on
  14 December still ran 6 parts: part 6 ran out of memory and its files were run in two halves.)

Leave tmux with `exit`. **STOP if** a test fails or buyer details are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.insights.homiely.com>.

1. Open each link in `dev-checklist.txt` (`cat /opt/backups/release-v0.9.4/dev-checklist.txt`):
   each order and shipment shows the status, units and totals in the checklist.
2. **Overview:** the 8 tiles, each with its ⓘ; the figures look like production's.
3. Products → Master products, Amazon products and eBay products look as before.
4. Reports → Amazon: Profit & Loss and Advertising show the same figures as production. **Returns
   & Quality** shows figures. The other new tabs open and say "Not read from Amazon yet" (dev
   doesn't sync them by itself).
5. Reports → **Expenses** opens, empty; Export shows the quarters and Default columns.
   HR Management → **Departments** shows the 4 departments; **Accountants** is empty.
6. Settings → **Claude connectors** shows Carrier claims and Expenses, both "Not connected".
7. Support → eBay and Support → Carrier claims open.

**STOP if** a figure differs, a page errors, or something looks wrong.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.9.4". **[GITHUB]** Wait for the checks.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.9.4**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.9.4** on main's merge commit and waits until
GitHub's checks on main are green (the production deploy refuses otherwise).

---

## Step 6: production

Pick a quiet moment, for example **11:12**. That avoids:
- the sales sync (every 3 hours, on the hour);
- the eBay syncs (a quarter past 6, 14 and 22);
- the support check (every 30 minutes, at 05 and 35 past);
- the morning Amazon report syncs (05:00 to 07:40);
- the Amazon shipments sync (07:50 and 19:50);
- the Ads sync (09:20).

Tell staff not to edit anything for 20 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**6.2 [SERVER] Settings copy, then the "before" checks**, with v0.9.3 still running. The scripts
come from the v0.9.4 tag and must be the rehearsal's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.9.4
git fetch -q --tags origin
git show v0.9.4:scripts/release_reconcile.py > /opt/backups/release-v0.9.4/release_reconcile.prod.py
cmp /opt/backups/release-v0.9.4/release_reconcile.py /opt/backups/release-v0.9.4/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.9.4/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.4/prod-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.4:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-before.txt
```

Expected: `same script as the rehearsal`; `Snapshot: N orders, N shipments, database 0091`;
`Database version: 0091` and `Per table: …`. **STOP if** the scripts differ or the database isn't
`0091`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.9.4 2>&1 | tee /opt/backups/release-v0.9.4/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.9.4 to prod`; `CI check: CI passed on <commit> …`.
2. `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before deploying: <date_time>`.
   **Write the name here:** `______________________`.
3. `Checked out v0.9.4`, the build; `Running upgrade 0091 -> 0092` and so on up to `0100 -> 0101`.
4. `Deployed v0.9.4 to prod (...); was v0.9.3.`

**STOP if** you see `Not deploying …`, `The backup failed …`, `isn't on main` or `There's no tag`:
nothing was changed. On `DEPLOY FAILED`, go to **Rollback A**.

**6.4 [SERVER] Keep the pre-deploy backup safe.** The first line asks for the name you wrote in
6.3 (for example `2026-12-15_111012`); type it and press Enter:

```
read -rp "Backup name from 6.3: " NAME
cp -a "/opt/backups/prod/$NAME" /opt/backups/SAFE-prod-before-v0.9.4
ls /opt/backups/SAFE-prod-before-v0.9.4
```

Expected: the backup's files are listed. **STOP if** `No such file or directory`.

**6.5 [SERVER] Compare** (it must match the rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.9.4/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.4/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.4/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.4/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.4/prod-compare.txt) && echo "same as the dev rehearsal"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.4:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-after.txt
python3 /opt/backups/release-v0.9.4/release_tables.py /opt/backups/release-v0.9.4/prod-tables-before.txt /opt/backups/release-v0.9.4/prod-tables-after.txt | tee /opt/backups/release-v0.9.4/prod-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. `RESULT: MATCH`, `exit code: 0`, `same as the dev rehearsal`.
   - As in the rehearsal, the reconciliation may say `exit code: 3` with only the activity log
     count changed. `diff` then prints that one line with production's numbers. That's fine.
2. The tables: `RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N
   tables the same.`, `exit code: 0`.
   - A `NOTES` line "amazon_status updated by Amazon's inbound check" is fine.

**STOP if:**
- an `exit code` is `1`;
- a `3` lists anything other than the activity log count;
- `diff` prints any other line.

Then don't let staff in yet: send me `prod-compare.txt` and `prod-tables.txt`, and be ready for
**Rollback B**.

**6.6 [SERVER] Health, privacy and the deletion endpoint:**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://insights.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
curl -sS "https://insights.homiely.com/api/support/ebay-deletion?challenge_code=release-check"; echo
```

Expected:
- `0101 (head)`;
- `web`, `worker` and `db` running;
- `{"status":"ok"}`;
- `No eBay buyer details stored.`;
- `{"challengeResponse":"…"}` with 64 letters and digits.

**STOP if** the last line is an error or `503`: eBay needs that endpoint working to send deletion
notifications.

**6.7 [SERVER] The worker:**

```
cd /opt/homiely-insights
docker compose logs --since 20m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, ...)` and the start-up syncs `finished`, no `failed`.

**6.8 [BROWSER]** Log in at <https://insights.homiely.com>. Open:
- one order and one shipment from `dev-checklist.txt`;
- Overview (the 8 tiles with their ⓘ), Stock, Products and Returns;
- Reports → Amazon → Profit & Loss, Advertising and Returns & Quality;
- Reports → eBay → Monthly;
- Support → eBay and Support → Carrier claims;
- Reports → Expenses (empty) and Settings → Claude connectors (Carrier claims connected, Expenses
  "Not connected").

Then tell staff they can carry on.

---

## Step 7: afterwards (the same day)

**7.1 [BROWSER, then SERVER] The company Gmail for accountants' emails.** Production uses the
same Google app password as dev, or a new one: <https://myaccount.google.com/apppasswords>, signed
in as the company Gmail, **Create** one named `Homiely Insights production`. Don't paste it in a
chat. Then, on the server, type the Gmail address and the app password at the prompts (the
password stays hidden; it must say `length 16`):

```
( umask 077; cd /opt/homiely-insights && read -p "Gmail address: " GADDR && read -s -p "Google app password (hidden): " GPASS && echo && GPASS=$(printf '%s' "$GPASS" | tr -d ' ') && echo "length ${#GPASS} (must be 16)" && [ ${#GPASS} -eq 16 ] && grep -v '^EXPENSES_SMTP_' .env > /tmp/env.new && printf '\n# Expenses: accountants emails from the company Gmail (added at v0.9.4)\nEXPENSES_SMTP_HOST=smtp.gmail.com\nEXPENSES_SMTP_PORT=465\nEXPENSES_SMTP_USER=%s\nEXPENSES_SMTP_PASSWORD=%s\nEXPENSES_SMTP_FROM=Shopping Centre Limited <%s>\n' "$GADDR" "$GPASS" "$GADDR" >> /tmp/env.new && cat /tmp/env.new > .env && rm -f /tmp/env.new && grep '^EXPENSES_SMTP_' .env | sed 's/^\(EXPENSES_SMTP_PASSWORD=\).*/\1(hidden)/' )
cd /opt/homiely-insights && docker compose up -d --force-recreate web worker
```

Expected: `length 16 (must be 16)`, the five `EXPENSES_SMTP_` lines with the password hidden, then
the web and worker restart. **STOP if** the length isn't 16 (nothing is changed: run it again).

**[BROWSER]** Reports → Expenses → Export: **Send from** shows "Shopping Centre Limited
<…@gmail.com>" first. Production emails real accountants, so only send when you mean to.

**7.2 [BROWSER] Fill the new reports.** Your name → Connected accounts → Amazon, press **Sync now**
for each, one after the other (each waits for Amazon's report, a few minutes):
1. Amazon inventory health;
2. Amazon lost & damaged (reimbursements): the first run reads 18 months;
3. Amazon listing health;
4. Amazon rankings (Best Sellers Rank);
5. Amazon search (Brand Analytics);
6. Amazon sales & traffic: press it a few times (8 older days by product each run);
7. Amazon Ads reports (search terms).

They also run by themselves every morning from tomorrow. If Amazon search says **403**, the
SP-API connection needs renewing with the Brand Analytics role: send me the message. If Listing
health asks for the seller ID, send me the message too.

**7.3 [BROWSER] Connect Claude to production's Expenses** (if you want it):
1. In claude.ai: your name → **Settings → Connectors → Add custom connector**.
2. Server URL `https://insights.homiely.com/connectors/expenses/mcp`, name `Homiely Expenses`.
   Press **Add**, then **Connect**.
3. On the app's page, press **Allow**.
4. In a new chat: "What are my expenses this month?". In the app, Settings → Claude connectors →
   Expenses shows the approval with **Revoke**.
5. Turn the **dev** Expenses connector off in Claude (its **…** menu), so real expenses never go
   to dev.

**7.4 Support autonomy (your choice, not part of the release).** Settings → Support autonomy: has
"Not received, tracking shows delivered" gone to Level 1 yet? Level 2 only after its replies have
gone out unchanged for a while.

**7.5 [BROWSER] Dev:** on <https://dev.insights.homiely.com>:
- reconnect Amazon Ads (your name → Connected accounts → Amazon → Amazon Ads → Connect, the UK
  and FR profiles, then Sync: 35 days);
- if Connected accounts → eBay says "Not connected", "Developer keyset changed" or "reconnect",
  reconnect eBay there too;
- the Amazon report syncs as in 7.2, if you want dev's reports filled;
- in Claude, the dev connectors (if you keep them): **…** → **Connect**, then **Allow**.

**Next morning:**
- Connected accounts → Amazon: the morning syncs `Done` (inventory health 06:10, listing health
  06:20, lost & damaged 06:40, rankings 06:50…); Connected accounts → eBay: every sync `Done`.
- The nightly backup ran (`ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.9.4` and `/opt/backups/SAFE-prod-before-v0.9.4` until the next
  release. `release-v0.9.3` and `SAFE-prod-before-v0.9.3` can go once v0.9.4 has run well for a few
  days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.9.3 back by itself. Check that it
says `The previous version (v0.9.3) is running again.` and that the site works. The upgrade runs as
one transaction, so the database is still at 0091:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0091 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.9.4 is running but must go:** this puts back v0.9.3's code, its settings **and** the backup
the deploy took (6.3). Anything entered since the deploy is lost from the live app (the restore
takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.9.3
cp .env.before-v0.9.4 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.9.4 --i-understand-prod
docker compose exec web alembic current       # 0091 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then check that production is back exactly as before (it should say `RESULT: MATCH`):

```
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.4:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-restored.txt
python3 /opt/backups/release-v0.9.4/release_tables.py /opt/backups/release-v0.9.4/prod-tables-before.txt /opt/backups/release-v0.9.4/prod-tables-restored.txt | tail -2
```
