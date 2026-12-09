# Release v0.9.2: runbook

From **v0.9.1** (production since 8 December 2026, database **0086**) to **v0.9.2** (database
**0089**). Only the code moves: production's data stays as it is, apart from what the three
migrations add (listed below). Do the steps in order and **stop** at any STOP condition: send
Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server (`ssh homiely-new`), as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.
- **[EBAY]**: eBay's own pages, signed in as the seller.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.9.2`
(root only): the check scripts, the snapshots, the reports and the logs.

## Keeping everything safe

- **Production's data:** a full backup before anything (step 1, on the server, off-site and on your
  PC), and the backup the deploy itself takes (step 6.3), copied to
  `/opt/backups/SAFE-prod-before-v0.9.2` (never removed by the nightly clean-up).
- **Production's code:** v0.9.1 stays tagged on GitHub; the deploy keeps the previous version ready
  and puts it back by itself if anything fails. Production's settings are copied to
  `.env.before-v0.9.2` (step 6.2). **No setting has to change for this release.**
- **Proof the data came through:** the same two read-only checks as v0.9.0, before and after the
  upgrade, first on dev (the rehearsal) and then on production: `release_reconcile.py` (every order
  and shipment) and `release_tables.py` (every table, byte for byte).

## What this release does to the data

Three database changes, in one transaction (if one fails, the database stays at 0086). **All are
additive:** new columns and two new empty tables. No existing row is changed or removed.

| Migration | What it does to existing data |
|---|---|
| 0087 | **Support's eBay queue gets four columns** (buyer, last message, its time, unread) and a **new empty table for eBay buyer messages** (kept 90 days at most, deleted at once when eBay says a buyer closed their account). |
| 0088 | **Adds a column** to the assistant's suggestions: how urgent it says the conversation is. |
| 0089 | **Adds six columns** to carrier claims (what the carrier's emails say: their answer date, latest update, a suggested status) and a **new empty table** for the claim emails read (a Message-ID hash only, no email text). |

Production may keep eBay buyer messages now: the deletion endpoint is live and the keyset was
switched to Marketplace Account Deletion notifications on 9 December 2026. Dev copies of production
still leave them out.

## What changes for staff

- **Support → eBay customer support**, in three tabs:
  - **Cases:** item not received inquiries and cases escalated to eBay.
  - **Customer messages:** your eBay messages with buyers. Each one is sorted into Needs reply
    (Urgent in red), No action needed (moves to Done by itself after 7 days), Waiting for buyer and
    Done.
  - **eBay notifications:** eBay's own messages. These never need a reply.
- **In each conversation:**
  - a suggested reply to copy (no blank lines, ending "Kind regards," and "Homiely");
  - a **Tracking** box showing the courier, tracking number, listing, order and its status, and
    our carrier claim for that parcel;
  - the search filters as you type.
- **Replies fit what has happened.** When an order is refunded or cancelled, the reply apologises
  and confirms it. It never promises to "come back" about something already settled.
- **Nothing is ever sent to a buyer from the app:** you copy the reply into eBay.
- **The check runs every 30 minutes from 07:00 to 21:00** (07:05 to 20:35). It used to run every
  2 hours, 08:00 to 20:00. Check now still works any time.
- **Carrier claims:**
  - full width, with "Due today" and "N days overdue";
  - a follow-up email to copy for each open claim;
  - **I've chased them**, which sets the next follow-up 7 days later.
  - Reading the carriers' emails by itself is optional (step 7.4).
- **Connected accounts** (your name → Connected accounts) shows each channel's connection, every
  sync's last run and history, and the Sync buttons. It also shows when the eBay support check
  runs.
- **Reports:**
  - TACoS on Profit & Loss and Advertising;
  - Advertising's tiles say which figures include VAT;
  - the Advertising tables line up;
  - Profit & Loss says when Amazon Ads data doesn't reach back to the period chosen;
  - the payouts reconciliation has its own section.
- **Sync now** for the Amazon syncs on production too (one at a time, at most every 10 minutes).
- **Phones:** the main tabs fold into the menu; the support inbox works like a chat app.

## Checks already done (9 December 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev (6526a6f) | tests (6 parts), migrations (every migration on an empty database, every downgrade, up again) and security: all green |
| Dev upgraded 0086 -> 0089 step by step during development | every migration ran |
| Support → eBay on dev | messages and notifications read, tracking matched from eBay's orders, suggestions within the monthly cap |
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
mkdir -p /opt/backups/release-v0.9.2 && chmod 700 /opt/backups/release-v0.9.2
cd /opt/homiely-dev && git fetch -q --tags origin
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.9.2/release_reconcile.py
git show origin/dev:scripts/release_tables.py > /opt/backups/release-v0.9.2/release_tables.py
git show origin/dev:scripts/migration_check.py > /opt/backups/release-v0.9.2/migration_check.py
ls /opt/backups/release-v0.9.2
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

## Step 2: refresh dev from that backup, with v0.9.1's code

Dev gets production's data **and production's code (v0.9.1)**, so the "before" checks in step 3
see exactly what production has before the upgrade.

**What dev loses** is everything only dev has:
- dev's Amazon Ads connection and its ad data;
- dev's support queue, its messages and its suggestions;
- carrier claims typed on dev;
- Missing product costs typed on dev.

Dev's own eBay connection is saved and put back by the refresh. Afterwards you reconnect Amazon Ads
on dev (step 7.5); its first sync loads 35 days. Pressing Check now on dev reads dev's messages
again.

**2.1 [SERVER]** Save dev's catalogue first (the refresh replaces it):

```
cd /opt/homiely-dev
docker compose exec -T web python -m scripts.catalogue_transfer export > /opt/homiely-transfer/catalogue-export-dev-before-v0.9.2.json
```

Expected: `Exported N master products, ... SHA-256 ...`. **STOP if** `NOTHING EXPORTED` or an error.

**2.2 [SERVER]** Dev's folder to v0.9.1 (code only):

```
cd /opt/homiely-dev
git checkout -q --detach v0.9.1
git log -1 --format='%h %s'
docker compose build
```

Expected: `5ec9dba Merge pull request #22 …`, then the image builds. **STOP if** `git checkout`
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

Expected: `0086 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Before the new code:** the order and shipment snapshot, and every table's fingerprint:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.2/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.2/dev-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.2:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-before.txt
```

Expected: `Snapshot: N orders, N shipments, database 0086`; then `Database version: 0086`, the
counts, `Database: N tables, N rows …` and `Per table: /release/dev-tables-before.txt`. **STOP if**
there's an error or the database isn't `0086`.

**3.2 [SERVER] Deploy the new code to dev.** This uses the dev branch: it builds, upgrades 0086 to
0089 and starts.

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.9.2/dev-deploy.log
```

Expected (a few minutes): `Running upgrade 0086 -> 0087`, `0087 -> 0088`, `0088 -> 0089`, then
`Deployed dev to dev`. **STOP if** you see `Traceback`, `ERROR` or `DEPLOY FAILED`.

**3.3 [SERVER] Compare**, orders and shipments, then every table:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.9.2/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.2/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.2/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.2:/release web python /release/migration_check.py fingerprint --detail /release/dev-tables-after.txt
python3 /opt/backups/release-v0.9.2/release_tables.py /opt/backups/release-v0.9.2/dev-tables-before.txt /opt/backups/release-v0.9.2/dev-tables-after.txt | tee /opt/backups/release-v0.9.2/dev-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected:
1. **The reconciliation:** every order and shipment `MATCHES`, **`RESULT: MATCH`**, `exit code: 0`.
   - `exit code: 3` is also fine if the only line is `CHANGED  Count: activity log entries …`. The
     shipment reminders are sent when the worker starts.
2. **The tables:**
   - `MUST MATCH (N tables the same, 0 problems)`;
   - the RELEASE list, including `support.support_messages` and `support.support_claim_mails`;
   - **`RESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all N tables the
     same.`**, `exit code: 0`.

**STOP if** either says `exit code: 1` (or the reconciliation `3` with anything else): send me
`dev-compare.txt` and `dev-tables.txt`.

**3.4 [SERVER] The checklist for step 4, privacy and the tests.** The tests take about 35 minutes,
so run them inside `tmux` (if the SSH connection drops, `tmux attach -t tests` gets you back):

```
cd /opt/homiely-dev
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.9.2/dev-checklist.txt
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

1. Open each link in `dev-checklist.txt` (`cat /opt/backups/release-v0.9.2/dev-checklist.txt`):
   each order and shipment shows the status, units and totals in the checklist.
2. Products → Master products, Amazon products and eBay products look as before.
3. Support → eBay:
   - the line under the heading says "Only when you press Check now";
   - press **Check now**, wait a few minutes and reload;
   - the Cases, Customer messages and eBay notifications tabs fill;
   - type in the search box and the list narrows as you type.
4. Support → Carrier claims opens. Your name → Connected accounts opens on each tab.
5. Reports → Amazon → Profit & Loss and Advertising open without errors.

**STOP if** a figure differs, a page errors, or something looks wrong.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.9.2". **[GITHUB]** Wait for the checks.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.9.2**, wait for the checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.9.2** on main's merge commit and waits until
GitHub's checks on main are green (the production deploy refuses otherwise).

---

## Step 6: production

Pick a quiet moment, for example **11:10**. That avoids:
- the sales sync (every 3 hours, on the hour);
- the eBay syncs (a quarter past 6, 14 and 22);
- the support check (10:35 and 12:35);
- the Amazon shipments sync (07:50 and 19:50);
- the Ads sync (09:20).

Tell staff not to edit anything for 20 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again:

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

**6.2 [SERVER] Settings copy, then the "before" checks**, with v0.9.1 still running. The scripts
come from the v0.9.2 tag and must be the rehearsal's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.9.2
git fetch -q --tags origin
git show v0.9.2:scripts/release_reconcile.py > /opt/backups/release-v0.9.2/release_reconcile.prod.py
cmp /opt/backups/release-v0.9.2/release_reconcile.py /opt/backups/release-v0.9.2/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.9.2/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.9.2/prod-before.json
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.2:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-before.txt
```

Expected: `same script as the rehearsal`; `Snapshot: N orders, N shipments, database 0086`;
`Database version: 0086` and `Per table: …`. **STOP if** the scripts differ or the database isn't
`0086`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.9.2 2>&1 | tee /opt/backups/release-v0.9.2/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.9.2 to prod`; `CI check: CI passed on <commit> …`.
2. `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before deploying: <date_time>`.
   **Write the name here:** `______________________`.
3. `Checked out v0.9.2`, the build; `Running upgrade 0086 -> 0087`, `0087 -> 0088`, `0088 -> 0089`.
4. `Deployed v0.9.2 to prod (...); was v0.9.1.`

**STOP if** you see `Not deploying …`, `The backup failed …`, `isn't on main` or `There's no tag`:
nothing was changed. On `DEPLOY FAILED`, go to **Rollback A**.

**6.4 [SERVER] Keep the pre-deploy backup safe.** The first line asks for the name you wrote in
6.3 (for example `2026-12-10_111012`); type it and press Enter:

```
read -rp "Backup name from 6.3: " NAME
cp -a "/opt/backups/prod/$NAME" /opt/backups/SAFE-prod-before-v0.9.2
ls /opt/backups/SAFE-prod-before-v0.9.2
```

Expected: the backup's files are listed. **STOP if** `No such file or directory`.

**6.5 [SERVER] Compare** (it must match the rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.9.2/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.9.2/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.9.2/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.2/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.9.2/prod-compare.txt) && echo "same as the dev rehearsal"
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.2:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-after.txt
python3 /opt/backups/release-v0.9.2/release_tables.py /opt/backups/release-v0.9.2/prod-tables-before.txt /opt/backups/release-v0.9.2/prod-tables-after.txt | tee /opt/backups/release-v0.9.2/prod-tables.txt; echo "exit code: ${PIPESTATUS[0]}"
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
- `0089 (head)`;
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
- Support → eBay and Support → Carrier claims.

Then tell staff they can carry on.

---

## Step 7: afterwards (the same day)

**7.1 [BROWSER] + [EBAY] Give the app eBay's permission to read messages.** Production's eBay
connection was made before messages existed, so it lacks that permission:
1. Go to your name → **Connected accounts → eBay** and press **Reconnect**.
2. Sign in on eBay's page and press **Agree**.
3. Back in the app, the eBay syncs table no longer says "Needs eBay's permission to read messages".

**7.2 [BROWSER] Support → eBay on production:**
1. Check the line under the heading. It says "Checks by itself every 30 minutes from 07:00 to
   21:00".
2. Press **Check now**. Within a few minutes, Customer messages and eBay notifications fill with
   the last 90 days.
3. Suggestions arrive over the next checks. Each check asks at most 15, each costs about 1–3p, and
   the $30 a month cap stops it in code.
4. From then on it runs by itself every 30 minutes, 07:05 to 20:35. **Nothing is ever sent to a
   buyer.**

**7.3 [SERVER]** The next morning, check that the checks ran:

```
cd /opt/homiely-insights
docker compose logs --since 24h worker | grep -E "support_ebay.*(finished|failed)" | tail -5
```

Expected: `finished` lines every 30 minutes in the day, no `failed`.

**7.4 Optional: the carriers' claim emails, read by themselves.** Do this only when you want it.
You need:
- the claims mailbox's address (check its spelling before typing it);
- a Gmail **app password**: Google Account → Security → 2-Step Verification → App passwords. Make
  one named `homiely-claims`. Google shows 16 letters once.

**[SERVER]** Both are typed at prompts, and the password is never shown:

```
cd /opt/homiely-insights
grep -c '^SUPPORT_CLAIMS_MAIL_' .env
```

Expected: `0`. **STOP if** it isn't: send me the number.

```
cd /opt/homiely-insights
read -rp "Claims mailbox address: " MAILBOX
read -rsp "Gmail app password (16 letters): " PASS; echo
{
  echo ""
  echo "# Carrier claims: the carriers' emails, read-only (added after v0.9.2)"
  echo "SUPPORT_CLAIMS_MAIL_USER=$MAILBOX"
  echo "SUPPORT_CLAIMS_MAIL_PASSWORD=${PASS// /}"
  echo "SUPPORT_CLAIMS_MAIL_HOST=imap.gmail.com"
  echo "SUPPORT_CLAIMS_MAIL_SCHEDULED=true"
} >> .env
unset MAILBOX PASS
grep -E '^SUPPORT_CLAIMS_MAIL_' .env | sed -E 's/^(SUPPORT_CLAIMS_MAIL_PASSWORD)=.+/\1=(set)/; s/=$/= (EMPTY)/'
docker compose up -d --force-recreate web worker
```

Expected: 4 lines (the address, `PASSWORD=(set)`, `imap.gmail.com`, `true`), then the web and
worker restart. **STOP if** a line says `(EMPTY)`.

Then **[BROWSER]**: Support → Carrier claims → **Check carrier emails**. The emails are read
read-only: nothing is marked read, moved or deleted. Only Evri, Royal Mail and Yodel emails that
name an open claim are used. From then on this runs every 2 hours, 08:00 to 20:00.

**7.5 [BROWSER] Dev:** on <https://dev.insights.homiely.com>, reconnect Amazon Ads (your name →
Connected accounts → Amazon → Amazon Ads → Connect, the UK and FR profiles, then Sync: 35 days). If
Connected accounts → eBay says "Developer keyset changed" or "reconnect", reconnect eBay there too.

**Next morning:**
- Connected accounts → eBay: every sync `Done`.
- The nightly backup ran (`ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.9.2` and `/opt/backups/SAFE-prod-before-v0.9.2` until the next
  release. `release-v0.9.0` and `SAFE-prod-before-v0.9.0` can go once v0.9.2 has run well for a few
  days.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.9.1 back by itself. Check that it
says `The previous version (v0.9.1) is running again.` and that the site works. The upgrade runs as
one transaction, so the database is still at 0086:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0086 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.9.2 is running but must go:** this puts back v0.9.1's code, its settings **and** the backup
the deploy took (6.3). Anything entered since the deploy is lost from the live app (the restore
takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.9.1
cp .env.before-v0.9.2 .env
docker compose build
scripts/restore.sh prod /opt/backups/SAFE-prod-before-v0.9.2 --i-understand-prod
docker compose exec web alembic current       # 0086 (head)
curl -fsS https://insights.homiely.com/health; echo
```

Then check that production is back exactly as before (it should say `RESULT: MATCH`):

```
docker compose run --rm --no-deps -T -v /opt/backups/release-v0.9.2:/release web python /release/migration_check.py fingerprint --detail /release/prod-tables-restored.txt
python3 /opt/backups/release-v0.9.2/release_tables.py /opt/backups/release-v0.9.2/prod-tables-before.txt /opt/backups/release-v0.9.2/prod-tables-restored.txt | tail -2
```
