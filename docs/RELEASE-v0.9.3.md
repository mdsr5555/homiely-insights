# Release v0.9.3: runbook

From **v0.9.2** (production since 9 December 2026, database **0089**) to **v0.9.3** (database
**0091**). Only the code moves: production's data stays as it is, apart from what the two
migrations add (listed below). Do the steps in order and **stop** at any STOP condition: send
Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server (`ssh homiely-new`), as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser, or claude.ai.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.9.3`
(root only): the check scripts, the snapshots, the reports and the logs.

## Keeping everything safe

- **Production's data:** a full backup before anything (step 1, on the server, off-site and on your
  PC), and the backup the deploy itself takes (step 6.3), copied to
  `/opt/backups/SAFE-prod-before-v0.9.3` (never removed by the nightly clean-up).
- **Production's code:** v0.9.2 stays tagged on GitHub; the deploy keeps the previous version ready
  and puts it back by itself if anything fails. Production's settings are copied to
  `.env.before-v0.9.3` (step 6.2). **One setting changes, after the deploy:** `SUPPORT_ALLOW_WRITES=true`
  (step 7.1).
- **Proof the data came through:** the same two read-only checks as before, first on dev (the
  rehearsal) and then on production: `release_reconcile.py` (every order and shipment) and
  `release_tables.py` (every table, byte for byte). The deploy now refuses a database release
  without production's "before" checks from step 6.2.

## What this release does to the data

Two database changes, in one transaction (if one fails, the database stays at 0089). **Both are
additive:** new columns and new empty tables. No existing row is changed or removed.

| Migration | What it does to existing data |
|---|---|
| 0090 | **Support's eBay queue gets two columns** (the parcel's tracking status from eBay, and when it was read), and **two new empty tables**: each case type's autonomy level (set only by the owner), and the replies sent to eBay (kept 90 days at most, like buyer messages). |
| 0091 | **Three new empty tables** for the Claude connector's sign-in: the apps registered (Claude), sign-ins waiting for approval, and token hashes. No buyer data. |

## What changes for staff

- **Reports → Amazon → Profit & Loss is always excluding VAT** (the VAT switch is gone). Every ⓘ
  says how its VAT is treated; Revenue's ⓘ also gives what buyers paid including VAT; exports say
  excluding VAT. The payouts reconciliation stays including VAT. Advertising's TACoS uses sales
  excluding VAT, matching Profit & Loss.
- **Support → eBay:**
  - each case shows **Tracking status** (Delivered, In transit…) from eBay's own tracking, read at
    every check, and **Payment status** (was "Status");
  - the right column is Assistant, Tracking, then Decide;
  - the header says "Suggest only" or "Sending on".
- **Sending replies (the owner decides, per case type, in Settings → Support autonomy):**
  - Level 0, suggest only: every type starts here, and stays until you change it;
  - Level 1: **Approve and send** sends the reply on eBay after you read it;
  - Level 2, only for "Not received, tracking shows delivered": sent by itself when every check in
    the code passes.

  Escalated cases can't be answered by apps (eBay has no way), so they stay copy-and-paste.
  **See the level comparison** shows the levels side by side.
- **The Claude connector for Carrier claims:** Claude can list, read, add and update claims (never
  delete), once a super admin allows it. Settings → Claude connector shows it, with Revoke.
- **Carrier claims refuse personal details:** a note with an email address, a UK phone number or a
  UK postcode is refused, on the form too.
- **Fixes:**
  - after a restart, Sync now is never stuck on a sync the restart cut off;
  - a refused Anthropic key stops the support check at once, with a red warning;
  - the deploy refuses a database release without the "before" checks.

## Checks already done (9 December 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev (557417d) | tests (6 parts), migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Dev upgraded 0089 -> 0090 -> 0091 during development | every migration ran |
| Support → eBay on dev | tracking status from eBay ("Delivered"), suggestions; sending refused (dev) |
| The Claude connector on dev | connected from claude.ai, tools used, a postcode refused (owner's test); MCP Inspector |
| Full test suite on the PC | all pass apart from the 7 that need the server's tools (CI runs them) |

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green. **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token, disk space, and the release folder with the check
scripts:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
mkdir -p /opt/backups/release-v0.9.3 && chmod 700 /opt/backups/release-v0.9.3
cd /opt/homiely-dev && git fetch -q --tags origin
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.9.3/release_reconcile.py
git show origin/dev:scripts/release_tables.py > /opt/backups/release-v0.9.3/release_tables.py
git show origin/dev:scripts/migration_check.py > /opt/backups/release-v0.9.3/migration_check.py
ls /opt/backups/release-v0.9.3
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

## Step 2: refresh dev from that backup, with v0.9.2's code

Dev gets production's data **and production's code (v0.9.2)**, so the "before" checks in step 3
see exactly what production has before the upgrade.

**What dev loses** is everything only dev has:
- dev's Amazon Ads connection and its ad data;
- dev's support queue, its suggestions, the autonomy levels and the replies' history;
- carrier claims typed on dev (including the ones Claude added in your test);
- dev's Claude connector approval: in Claude, the dev connector needs **Connect** again (step 7.6);
- Missing product costs typed on dev.

The refresh tries to save dev's own eBay connection and put it back. Last time it couldn't, so
expect to reconnect eBay on dev too (step 7.6), as well as Amazon Ads (its first sync loads 35
days). Pressing Check now on dev then reads dev's cases again.

**2.1 [SERVER]** Save dev's catalogue first (the refresh replaces it):

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.9.3.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** `NOTHING EXPORTED` or an error.

**2.2 [SERVER]** Dev's folder to v0.9.2 (code only):

```
cd /opt/homiely-dev
git checkout -q --detach v0.9.2
git log -1 --format='%h %s'
docker compose build
```

Expected: `812a014 Merge pull request …` (v0.9.2's merge), then the image builds. **STOP if** `git checkout`
complains about local changes.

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

Expected: `0089 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Before the new code:** the order and shipment snapshot, and every table's fingerprint:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.3/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.3/dev-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.3:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-before.txt
```

Expected: `Snapshot: N orders, N shipments, database 0089`; then `Database version: 0089`, the
counts, `Database: N tables, N rows …` and `Per table: /release/dev-tables-before.txt`. **STOP if**
there's an error or the database isn't `0089`.

**3.2 [SERVER] Deploy the new code to dev.** This uses the dev branch: it builds, upgrades 0089 to
0089 and starts.

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.9.3/dev-deploy.log
```

Expected (a few minutes): `Running upgrade 0089 -> 0090`, `0090 -> 0091`, then
`Deployed dev to dev`. **STOP if** you see `Traceback`, `ERROR` or `DEPLOY FAILED`.

**3.3 [SERVER] Compare**, orders and shipments, then every table:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.3/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.3/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.3/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.3:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-after.txt
python3 /opt/backups/release-v0.9.3/release_tables.py /opt/backups/release-v0.9.3/dev-tables-before.txt /opt/backups/release-v0.9.3/dev-tables-after.txt | tee /opt/backups/release-v0.9.3/dev-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. **The reconciliation:** every order and shipment `MATCHES`, **`RESULT: MATCH`**, `exit code: 0`.
   - `exit code: 3` is also fine if the only line is `CHANGED  Count: activity log entries …`. The
     shipment reminders are sent when the worker starts.
2. **The tables:**
   - `MUST MATCH (N tables the same, 0 problems)`;
   - the RELEASE list, including `support.support_threads` (new tracking columns), `support.support_autonomy`,
     `support.support_sends` and the three `support.support_oauth_…` tables;
   - **`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N tables the
     same.`**, `exit code: 0`.

**STOP if** either says `exit code: 1` (or the reconciliation `3` with anything else): send me
`dev-compare.txt` and `dev-tables.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests.** The tests take about 35 minutes,
so run them inside `tmux` (if the SSH connection drops, `tmux attach -t tests` gets you back):

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.9.3/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
tmux new -A -s tests
```

Then, inside tmux:

```
/opt/homiely-dev/scripts/test.sh dev 2>&1 | grep -E "Part|RESULT"
```

Expected:
- the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link);
- `No eBay buyer details stored.`;
- 6 lines `Part N of 6: passed`, then **`RESULT: all 6 parts passed (0 failed).`**

Leave tmux with `exit`. **STOP if** a test fails or buyer details are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.insights.homiely.com>.

1. Open each link in `dev-checklist.txt` (`cat /opt/backups/release-v0.9.3/dev-checklist.txt`):
   each order and shipment shows the status, units and totals in the checklist.
2. Products → Master products, Amazon products and eBay products look as before.
3. Reports → Amazon → Profit & Loss: no VAT switch; the cards say "All figures excluding VAT".
   Advertising opens without errors.
4. Support → eBay: press **Check now**, wait a few minutes and reload. The cases show
   **Tracking status** (for example "Delivered") and **Payment status**; the header says "Suggest
   only". On the right: Assistant, then Tracking, then Decide.
5. Settings → **Support autonomy**: every type at Level 0, "Sending is off on this server"; **See
   the level comparison** opens the table. Settings → **Claude connector** says "Not connected".
6. Support → Carrier claims opens; a new claim with "jo@example.com" in its notes is refused.

**STOP if** a figure differs, a page errors, or something looks wrong.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.9.3". **[GITHUB]** Wait for the checks.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.9.3**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.9.3** on main's merge commit and waits until
GitHub's checks on main are green (the production deploy refuses otherwise).

---

## Step 6: production

Pick a quiet moment, for example **11:12**. That avoids:
- the sales sync (every 3 hours, on the hour);
- the eBay syncs (a quarter past 6, 14 and 22);
- the support check (every 30 minutes, at 05 and 35 past);
- the Amazon shipments sync (07:50 and 19:50);
- the Ads sync (09:20).

Tell staff not to edit anything for 20 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**6.2 [SERVER] Settings copy, then the "before" checks**, with v0.9.2 still running. The scripts
come from the v0.9.3 tag and must be the rehearsal's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.9.3
git fetch -q --tags origin
git show v0.9.3:scripts/release_reconcile.py > /opt/backups/release-v0.9.3/release_reconcile.prod.py
cmp /opt/backups/release-v0.9.3/release_reconcile.py /opt/backups/release-v0.9.3/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.9.3/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.3/prod-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.3:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-before.txt
```

Expected: `same script as the rehearsal`; `Snapshot: N orders, N shipments, database 0089`;
`Database version: 0089` and `Per table: …`. **STOP if** the scripts differ or the database isn't
`0089`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.9.3 2>&1 | tee /opt/backups/release-v0.9.3/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.9.3 to prod`; `CI check: CI passed on <commit> …`.
2. `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before deploying: <date_time>`.
   **Write the name here:** `______________________`.
3. `Checked out v0.9.3`, the build; `Running upgrade 0089 -> 0090`, `0090 -> 0091`.
4. `Deployed v0.9.3 to prod (...); was v0.9.2.`

**STOP if** you see `Not deploying …`, `The backup failed …`, `isn't on main` or `There's no tag`:
nothing was changed. On `DEPLOY FAILED`, go to **Rollback A**.

**6.4 [SERVER] Keep the pre-deploy backup safe.** The first line asks for the name you wrote in
6.3 (for example `2026-12-10_111012`); type it and press Enter:

```
read -rp "Backup name from 6.3: " NAME
cp -a "/opt/backups/prod/$NAME" /opt/backups/SAFE-prod-before-v0.9.3
ls /opt/backups/SAFE-prod-before-v0.9.3
```

Expected: the backup's files are listed. **STOP if** `No such file or directory`.

**6.5 [SERVER] Compare** (it must match the rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.9.3/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.3/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.3/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.3/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.3/prod-compare.txt) && echo "same as the dev rehearsal"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.3:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-after.txt
python3 /opt/backups/release-v0.9.3/release_tables.py /opt/backups/release-v0.9.3/prod-tables-before.txt /opt/backups/release-v0.9.3/prod-tables-after.txt | tee /opt/backups/release-v0.9.3/prod-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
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
- `0091 (head)`;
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
- Stock, Overview, Products and Returns;
- Reports → Amazon → Profit & Loss and Advertising;
- Reports → eBay → Monthly;
- Support → eBay (each case shows **Tracking status** and **Payment status**) and Support → Carrier claims;
- Settings: **Support autonomy** (every type at Level 0, "Sending is off") and **Claude connector**
  ("Not connected").

Then tell staff they can carry on.

---

## Step 7: afterwards (the same day)

**7.1 [SERVER] Turn sending on for production.** Until now `SUPPORT_ALLOW_WRITES` stopped every
reply (it must stay false on dev). Turning it on sends nothing by itself: every case type is still
at Level 0 until you raise one in Settings.

```
cd /opt/homiely-insights
grep -n '^SUPPORT_ALLOW_WRITES' .env
```

Expected: nothing, or one line `SUPPORT_ALLOW_WRITES=false`. **STOP if** it shows more than one
line: send me the output.

```
cd /opt/homiely-insights
if grep -q '^SUPPORT_ALLOW_WRITES=' .env; then sed -i 's/^SUPPORT_ALLOW_WRITES=.*/SUPPORT_ALLOW_WRITES=true/' .env; else printf '\n# Support: replies may be sent to eBay (production only; added at v0.9.3)\nSUPPORT_ALLOW_WRITES=true\n' >> .env; fi
grep -n '^SUPPORT_ALLOW_WRITES' .env
docker compose up -d --force-recreate web worker
```

Expected: one line `SUPPORT_ALLOW_WRITES=true`, then the web and worker restart.

**[BROWSER]** Settings → Support autonomy now says "Sending is on for this server", and Support →
eBay's header says "Sending on". Every type is still Level 0: nothing goes to a buyer until you
choose Level 1 (Approve and send) or Level 2 for a type.

**7.2 [BROWSER] Connect Claude to production's Carrier claims:**
1. In claude.ai: your name → **Settings → Plugins → Add → Add custom connector**.
2. Server URL `https://insights.homiely.com/mcp`, name `Homiely Carrier claims`. Sign-in method
   shows **OAuth (Detected)**. Press **Add**, then **Connect**.
3. On the app's page "Connect Claude to Carrier claims?", press **Allow**.
4. In a new chat: "List my open Evri claims". Then, in the app, Settings → Claude connector shows
   the approval with **Revoke**.
5. Turn the **dev** connector off in Claude (its **…** menu), so real claims never go to dev.

**7.3 [BROWSER] Support → eBay on production:** press **Check now**. Within a few minutes the
cases show their **Tracking status**. Nothing is sent: every type is at Level 0.

**7.4 [SERVER]** The next morning, check that the checks ran:

```
cd /opt/homiely-insights
docker compose logs --since 24h worker | grep -E "support_ebay.*(finished|failed)" | tail -5
```

Expected: `finished` lines every 30 minutes in the day, no `failed`.

**7.5 Raising a level (when you choose, not part of the release).** Settings → Support autonomy:
for example "Not received, tracking shows delivered" to Level 1 first. Then each such reply has
**Approve and send** under it. Level 2 only after its replies have gone out unchanged for a while.

**7.6 [BROWSER] Dev:** on <https://dev.insights.homiely.com>:
- reconnect Amazon Ads (your name → Connected accounts → Amazon → Amazon Ads → Connect, the UK
  and FR profiles, then Sync: 35 days);
- if Connected accounts → eBay says "Not connected", "Developer keyset changed" or "reconnect",
  reconnect eBay there too;
- in Claude, the dev connector (if you keep it): **…** → **Connect**, then **Allow**.

**Next morning:**
- Connected accounts → eBay: every sync `Done`.
- The nightly backup ran (`ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.9.3` and `/opt/backups/SAFE-prod-before-v0.9.3` until the next
  release. `release-v0.9.2` and `SAFE-prod-before-v0.9.2` can go once v0.9.3 has run well for a few
  days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.9.2 back by itself. Check that it
says `The previous version (v0.9.2) is running again.` and that the site works. The upgrade runs as
one transaction, so the database is still at 0089:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0089 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.9.3 is running but must go:** this puts back v0.9.2's code, its settings **and** the backup
the deploy took (6.3). Anything entered since the deploy is lost from the live app (the restore
takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.9.2
cp .env.before-v0.9.3 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.9.3 --i-understand-prod
docker compose exec web alembic current       # 0089 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then check that production is back exactly as before (it should say `RESULT: MATCH`):

```
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.3:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-restored.txt
python3 /opt/backups/release-v0.9.3/release_tables.py /opt/backups/release-v0.9.3/prod-tables-before.txt /opt/backups/release-v0.9.3/prod-tables-restored.txt | tail -2
```
