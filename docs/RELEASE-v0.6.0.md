# Release v0.6.0: runbook

From **v0.5.1** (production today, database version **0043**) to **v0.6.0** (database **0050**).
Do the steps in order and **stop** at any STOP condition: nothing in this runbook is worth
pushing through a surprise. Send Claude Code the output and decide together.

- **[SERVER]**: in your SSH session on the server, as root.
- **[PC POWERSHELL]**: PowerShell on your PC.
- **[GITHUB]**: in the browser, on github.com.
- **[BROWSER]**: the app in the browser.

Everything for this release is kept in one folder on the server, `/opt/backups/release-v0.6.0`:
the reconciliation script, the snapshots (no personal data, but still: root only), the reports
and the logs.

## What this release does to the data

Seven database changes, all in one transaction (if one fails, the database stays at 0043):

| Migration | What it does to existing data |
|---|---|
| 0044 | New table for the Sync buttons. Nothing existing changes. |
| 0045 | Moves the product pages' catalogue eBay links into the eBay links (one store). Prints before/after counts and must say **"Nothing lost"**. |
| 0046 | eBay sales on a placeholder variation move to the listing variation with the same SKU. Prints how many. |
| 0047 | New columns (Alibaba links, freight paid, returns' marketplace). **Rounds order unit prices, target prices and freight rates per kg to the cent.** If any had more decimals, that order's or shipment's totals change by a few cents: the reconciliation shows exactly which. |
| 0048 | Every shipment gets a **packing list** (carton types) built from its cartons, **only where every total stays the same**. The others are **left as they were** and listed (e.g. several SKUs in one destination's cartons): open them later, Edit, and enter their carton types. |
| 0049 | Mixed cartons (new table). Nothing existing changes. |
| 0050 | Misc charges per destination, the "landed costs in Profit & Loss" option (off). Nothing existing changes. |

**The reconciliation** (`scripts/release_reconcile.py`, read-only) proves the orders and
shipments came through: a **snapshot** before the upgrade, a **compare** after it. Its result
line is one of:

- `RESULT: MATCH. Every order and shipment total is unchanged.` (exit code 0): go on.
- `RESULT: every total matches, but some other values changed` (exit code 3): read the
  `CHANGED` lines; STOP and send them unless you're sure they're expected.
- `RESULT: DIFFERENCES - STOP.` (exit code 1): a total differs or something is missing. Each
  `DIFF` line says before -> after, and why where it can tell (e.g. "unit price had more than 2
  decimals: migration 0047 rounds it to the cent").

It also lists every shipment **without a packing list** (`FLAG` lines: the ones 0048 left as
they were) and every **landed cost**, marking the incomplete ones and what's missing (mostly
"rate/kg"), so you know what to fill in.

## Rehearsal on dev with production's data (15 October 2026)

Production backup `2026-10-15_140809` (your PC copy: `2026-10-15_1510`), restored into dev with
v0.5.1, snapshot (9 orders, 1 shipment, database 0043), upgraded to 0050, compared:

| | Result |
|---|---|
| Migrations | 0043 -> 0050 with no errors. 0045: 20 eBay links, nothing moved, **Nothing lost**. 0046: 4 placeholders, 194 sale lines moved to their listing variations. 0048: SH-2026-001 left as it was (several SKUs in its Amazon UK cartons). |
| Compare | 8 of 9 orders and the shipment with every total unchanged; every count unchanged (returns 78, sales rows 3,038, eBay orders 5,209, activity 238, suppliers 18, users 4, master products 45); all 93 Amazon catalogue links unchanged. |
| Accepted differences | **PO-2026-008**: one line's unit price 4.3499 -> 4.35 (migration 0047), so line total 434.99 -> 435.00, goods total and total 2,174.99 -> 2,175.00, balance 1,304.99 -> 1,305.00. **PO-2026-004**: a target price 2.569 -> 2.57 (no total changes). Accepted 15 October. Production's compare (6.4) must show exactly these lines, and no others, plus the FLAG below. |
| Flagged | SH-2026-001: enter its carton types after the release; its 8 landed costs (4 rugs x Amazon UK, Private UK) complete then. |
| Tests on dev | 894 passed, 22 skipped. No eBay buyer details stored. |

## Checks already done (15 October 2026)

| Check | Result |
|---|---|
| GitHub Actions on dev, commit `7bb2e38` ([run 38744817986](https://github.com/mdsr5555/homiely-insights/actions/runs/38744817986)) | **tests** ✓ 894 passed, 22 skipped · **migrations** ✓ every migration on an empty database, every downgrade, up again, the PostgreSQL tests (4 passed) · **security** ✓ pip-audit: no known vulnerabilities, Bandit: no high-severity issues, Gitleaks: no leaks, Trivy: 0 high or critical (69 targets) |
| Full suite on a PC, with the browser tests | 909 passed (the 3 that only fail on a PC: backups retention and 2 GitHub-token checks) |
| Rehearsal on PostgreSQL: a v0.5.1 database with orders and shipments, snapshot with v0.5.1's code, upgrade to 0050, compare | **Found and fixed a bug**: the upgrade failed in 0048 on any database with shipments (fixed in `7bb2e38`). Now: `RESULT: MATCH`, one shipment flagged as expected; with a 4-decimal price and rate planted, compare stops and names migration 0047's rounding |

The 22 skipped tests: the browser tests (they need Chrome) and the PostgreSQL ones that run in
the **migrations** job instead.

## Production settings (.env): nothing to change

- **No new setting is required.** Optional: `MANUAL_SYNC_MIN_MINUTES` (default 10: each Sync
  button at most once in 10 minutes).
- The worker now fetches **USD -> GBP rates** (ECB, from `api.frankfurter.app`) once a day at
  16:30 and at start-up, in every environment. Production already fetches EUR rates from the
  same place for Profit & Loss, so nothing new to allow.
- On **dev**, `SYNC_ENABLED` / `EBAY_SYNC_ENABLED` are now ignored: dev never syncs on a
  schedule (only the Sync buttons). Production is unchanged.
- Keep a copy anyway, before the deploy (step 7.1): `cp .env .env.before-v0.6.0`.

## What changes for staff

- **Shipments:** the New / Edit form is built around a **carton packing list** (carton types,
  then how many of each go to each destination), with **mixed cartons**, **misc charges** per
  destination, the Alibaba link, and **Freight payment** (paid, and when). Errors show on Save.
- **Shipments made before v0.6.0 that 0048 couldn't convert** open as they were. Their totals are
  right; to change one, Edit asks for its carton types once. The list is in the compare report.
- **Orders:** a Ready for shipment order can be **completed once every unit is on a shipment**
  (receiving is no longer needed). Every price and total shows 2 decimals.
- **Freight Forwarder Agreement:** no Goods or Delivery Addresses clauses; one subsection per
  destination (its cartons, address, FBA ID, FC code, misc charges).
- **Products:** tabs (Master products, eBay products, Amazon products, **Product cost**).
  **Inventory managers** now see Products, with only the Product cost tab.
- **Product cost** (new): landed unit cost per SKU and destination, with history, a Breakdown,
  and GBP at today's rate. Read-only. Incomplete ones say what's missing.
- **Returns:** two tabs (Amazon, eBay); UK and France separated correctly.
- **Profit & Loss:** simpler; optional landed costs (off until a super admin switches it on, on
  Reports -> Product costs).
- **Settings -> Amazon sync:** Sync buttons (one at a time, at most every 10 minutes).
- Weights show 2 decimals everywhere.

---

## Step 0: before you start

**0.1 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.
The newest run on `dev` is green (three ticks). **STOP if** it's red or still running.

**0.2 [SERVER]** The read-only GitHub token (production's deploy uses it), disk space, and dev's
sync settings:

```
ls -l /etc/homiely/github-token
df -h /opt /var/lib/docker
grep -E '^(SYNC_ENABLED|EBAY_SYNC_ENABLED)=' /opt/homiely-dev/.env
mkdir -p /opt/backups/release-v0.6.0 && chmod 700 /opt/backups/release-v0.6.0
```

Expected: the token file shows `-rw-------`; at least 10 GB free on both lines; the `grep`
prints **nothing**, or only lines ending in `=` or `=false`. **STOP if** the token is missing, there's less than 10 GB, or
the grep shows `=true`. Dev runs v0.5.1 for a few minutes in step 2, and v0.5.1 would obey those
settings with production's keysets. In that case put `#` in front of those lines in
`/opt/homiely-dev/.env` first; they can come back after step 3 (v0.6.0 ignores them on dev).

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

**1.2 [PC POWERSHELL]** Run your usual backup, `homiely-backup.ps1`, the way you normally do
(for example `& "C:\path\to\homiely-backup.ps1"`).

Expected: it finishes without errors and a new dated copy appears where it saves them
(including `homiely-insights_uploads`). **STOP if** it reports an error.

---

## Step 2: refresh dev from that backup

Dev gets production's data **and production's code (v0.5.1)**, so the snapshot in step 3 sees
exactly what production has before the upgrade.

**2.1 [SERVER]** Dev's folder to v0.5.1 (code only; dev's data is replaced in 2.2):

```
cd /opt/homiely-dev
git fetch -q --tags origin
git checkout -q --detach v0.5.1
git log -1 --format='%h %s'
docker compose build
```

Expected: `git log` shows v0.5.1's commit (`73e1e40 Merge pull request #10 from mdsr5555/dev`),
then the image builds. **STOP if** `git checkout` complains about local changes.

**2.2 [SERVER]** Copy production's backup from step 1 into dev. This **discards all of dev's
data, including dev's catalogue** (`--discard-dev-catalogue`). It asks you to type `YES`:

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --discard-dev-catalogue
```

Expected: `This replaces ALL the data in dev with production's backup <name>`. The name must be
**the one you wrote in 1.1**. Then the restore, `HR data left out (--no-hr)`, `Making the dev
copy safe`, and `dev now has production's data from <name>.` **STOP if** the name isn't yours
(type anything but YES and nothing changes), or it doesn't end with `now has production's data`.

**2.3 [SERVER]** Dev runs v0.5.1 on production's data, at 0043:

```
cd /opt/homiely-dev
docker compose exec web alembic current
```

Expected: `0043 (head)`. **STOP if** it says anything else.

---

## Step 3: the rehearsal on dev

**3.1 [SERVER] Snapshot, before the new code.** The script comes from the `dev` branch; it runs
inside dev's (v0.5.1) container:

```
cd /opt/homiely-dev
git show origin/dev:scripts/release_reconcile.py > /opt/backups/release-v0.6.0/release_reconcile.py
docker cp /opt/backups/release-v0.6.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.6.0/dev-before.json
```

Expected, on the screen: `Snapshot: N orders, N shipments, database 0043` (N: production's
numbers). **STOP if** there's an error or the database isn't `0043`.

**3.2 [SERVER] Deploy the new code to dev** (the dev branch: builds, upgrades 0043 -> 0050,
starts), keeping the output:

```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tee /opt/backups/release-v0.6.0/dev-deploy.log
```

Expected (a few minutes):
1. `Deploying dev to dev`, `Checked out dev (...)`, the build.
2. `Running upgrade 0043 -> 0044` up to `Running upgrade 0049 -> 0050`, with the migrations'
   own lines in between:
   - 0045: `eBay links: one store`, `Before: ...`, `After: ...`, `Moved into the eBay links: ...`,
     and **`Nothing lost: every eBay variation counted for a product before still is, for the
     same product.`**
   - 0046: `eBay sales on placeholders moved to their listing variation (same SKU): N
     placeholder(s)`.
   - 0048: `Shipment packing lists: N shipment(s) converted (totals unchanged), 0 already had
     one, N left as they were`, then one line per shipment left as it was, with why.
3. `Deployed dev to dev`.

**STOP if** you see `Traceback`, `ERROR`, `DEPLOY FAILED`, or 0045 doesn't say `Nothing lost`.

**3.3 [SERVER] Compare**, inside the new container:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.6.0/release_reconcile.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.6.0/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.6.0/dev-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
```

Expected: `MATCHES` with every order and shipment ("Orders with every total unchanged: N of
N", the same for shipments), `TOTALS THAT DIFFER OR RECORDS MISSING (0)`, `OTHER VALUES THAT
CHANGED (0)`, the `SHIPMENTS WITHOUT A PACKING LIST` (the same ones 0048 listed in 3.2), the
`LANDED COSTS`, and **`RESULT: MATCH`**, `exit code: 0`.

Counts that may differ, with the reason given next to them (not a stop on their own): the
**eBay links** go up and the **catalogue eBay links** go down by the same number (0045 moved
them).

**STOP if** `exit code: 1` or `3`: send me `dev-compare.txt`. In particular, if the only `DIFF`
lines say **"migration 0047 rounds it to the cent"**, production has prices or rates with more
than 2 decimals: the release rounds them on purpose, and we decide together whether that's OK
for those orders before going on.

**3.4 [SERVER] The checklist for step 4** (real orders and shipments, with the figures their
pages should show, from the snapshot) and the tests:

```
cd /opt/homiely-dev
docker cp /opt/backups/release-v0.6.0/dev-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py checklist /tmp/before.json | tee /opt/backups/release-v0.6.0/dev-checklist.txt
docker compose exec web python -m scripts.ebay_privacy_check
/opt/homiely-dev/scripts/test.sh dev 2>&1 | tail -30
```

Expected: the checklist (ORDERS, SHIPMENTS, PRODUCT COST, each with a link); `No eBay buyer
details stored.`; the tests end with **`0 failed`** (about 890 passed, about 22 skipped).
**STOP if** a test fails or buyer details are found.

---

## Step 4: your checks on dev, in the browser

**[BROWSER]** <https://dev.inventory.homiely.com> (the browser password, then the app's login).
Open each link in `dev-checklist.txt` (`cat /opt/backups/release-v0.6.0/dev-checklist.txt`).
It names real orders and shipments, picked from the data:

1. **ORDERS**: the newest order of each status. Each page shows the status, units and total in
   the checklist, and its shipments. For one **Ready for shipment** order whose units are all on
   shipments, the order page says "✓ Every unit is planned on a shipment destination."
2. **SHIPMENTS**: the units, cartons, kg, CBM and freight in the checklist.
   - The one marked **"has a packing list"**: Carton distribution and each destination's
     contents.
   - The ones marked **"left as it was by 0048"**: they open with their totals. On **dev** only,
     try **Edit** on one: it asks for the carton types; enter them, Save, and the totals stay
     the same.
   - The one with **several destinations**: Download agreement, one "Destination N: ..."
     subsection per destination, no Goods or Delivery Addresses clauses.
3. **PRODUCT COST**: the SKU in the checklist; one card per SKU code, open a destination's
   history, Breakdown. Incomplete ones say what's missing (the compare's LANDED COSTS list).
4. **Products**: four tabs. Returns: two tabs. Reports -> Amazon Profit & Loss opens.
5. **An inventory manager** (log in as one, or ask one): Products shows only Product cost.
6. **Settings -> Amazon sync**: `sync_usd_rates` ran (success) after the deploy; the Product cost
   page shows "GBP (≈) at today's rate".

**STOP if** a figure differs from the checklist, a page errors, or something looks wrong: send
me which and a screenshot.

---

## Step 5: changelog, pull request, tag

**5.1** Tell Claude Code "date the changelog for v0.6.0": `## Unreleased` becomes `## v0.6.0
(DD October 2026)`, pushed to dev. **[GITHUB]** Wait for the three checks on that commit.

**5.2 [GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev>, press
**Create pull request**, title **Release v0.6.0**, wait for the three checks, press **Merge pull
request** (keep "Create a merge commit"). **STOP if** a check fails.

**5.3** Tell Claude Code "merged". It tags **v0.6.0** on main's merge commit, pushes the tag,
brings dev level with main, and waits until GitHub's checks on main are green (the production
deploy refuses otherwise). Expected: "v0.6.0 tagged on <commit>, CI green".

---

## Step 6: production

Pick a quiet moment, away from the sales syncs on the hour every 3 hours (00:00, 03:00 …
21:00), e.g. 10:20. Tell staff not to edit orders or shipments for 15 minutes.

**6.1 [PC POWERSHELL]** Your PC backup again (`homiely-backup.ps1`). **STOP if** it errors.

**6.2 [SERVER] Production snapshot**, with v0.5.1 still running. The script comes from the
v0.6.0 tag and must be the same file as dev's:

```
cd /opt/homiely-insights
cp .env .env.before-v0.6.0
git fetch -q --tags origin
git show v0.6.0:scripts/release_reconcile.py > /opt/backups/release-v0.6.0/release_reconcile.prod.py
cmp /opt/backups/release-v0.6.0/release_reconcile.py /opt/backups/release-v0.6.0/release_reconcile.prod.py && echo "same script as the rehearsal"
docker cp /opt/backups/release-v0.6.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker compose exec -T web python /tmp/release_reconcile.py snapshot > /opt/backups/release-v0.6.0/prod-before.json
```

Expected: `same script as the rehearsal`, then `Snapshot: N orders, N shipments, database
0043`. The numbers are production's: the same as dev's in 3.1, or a few more if orders or
shipments were added since step 1. **STOP if** the scripts differ, or the database isn't `0043`.

**6.3 [SERVER] Deploy:**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.6.0 2>&1 | tee /opt/backups/release-v0.6.0/prod-deploy.log
```

Expected, in this order:
1. `Deploying v0.6.0 to prod`.
2. `CI check: CI passed on <commit> (tests, migrations, security): https://github.com/...`.
3. The pre-deploy backup: `Backup ok: prod <date_time> (off-site: ok)`, then `Backup before
   deploying: <date_time>`. **Write the name here:** `______________________` (for a rollback).
4. `Checked out v0.6.0 (...)`, the build.
5. `Running upgrade 0043 -> 0044` … `Running upgrade 0049 -> 0050`, with the same migration
   lines as in 3.2 (0045 `Nothing lost`, 0046, 0048's list).
6. `Deployed v0.6.0 to prod (...); was v0.5.1.`

**STOP if**:
- `Not deploying v0.6.0: ...` (CI check), `The backup failed, so nothing was deployed.`,
  `isn't on main` or `There's no tag`: **nothing was changed**. Send me the output.
- `DEPLOY FAILED` and `Putting the previous version (v0.5.1) back...`: go to **Rollback A**.

**6.4 [SERVER] Compare** (it must match the dev rehearsal):

```
cd /opt/homiely-insights
docker cp /opt/backups/release-v0.6.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.6.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tee /opt/backups/release-v0.6.0/prod-compare.txt; echo "exit code: ${PIPESTATUS[0]}"
diff <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.6.0/dev-compare.txt) <(grep -E '^  (DIFF|CHANGED|FLAG)' /opt/backups/release-v0.6.0/prod-compare.txt) && echo "same as the dev rehearsal"
```

Expected: `RESULT: MATCH`, `exit code: 0`, and `same as the dev rehearsal`.

- If the rehearsal had `DIFF` lines that we agreed to accept in 3.3, the same lines here, and
  `same as the dev rehearsal`, are fine.
- A `NOTES` line "amazon_status updated by Amazon's inbound check" is fine (the new worker
  checked Amazon as it started).
- Extra `FLAG` lines for shipments created after step 1 are fine.

**STOP if** `exit code: 1` with any `DIFF` the rehearsal didn't have, or `diff` prints lines
(other than extra FLAG lines for new shipments): don't let staff in yet, send me
`prod-compare.txt`, and be ready for **Rollback B**.

**6.5 [SERVER] Health and privacy:**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
docker compose exec -T web python -m scripts.release_reconcile landed | tail -3
```

Expected: `0050 (head)`; `web`, `worker`, `db` running; `{"status":"ok"}`; `No eBay buyer
details stored.`; the landed costs summary (how many are incomplete and what's missing).
**STOP if** any of these differ.

**6.6 [SERVER] The syncs keep running:**

```
cd /opt/homiely-insights
docker compose logs --since 15m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, marketplaces: ...)`, then `sync_listings finished`,
`sync_inventory finished` and `sync_usd_rates finished` (they run at start-up), with no
`failed`.

**[BROWSER]** In production (<https://inventory.homiely.com>):
- **Settings -> Amazon sync**: those runs, green.
- **Products -> eBay products**: the eBay connection is still connected, and the last sync time
  is as before.
- Later, after the next sales sync on the next hour divisible by 3, check again:
  `docker compose logs worker | grep -E "sync_sales (finished|failed)" | tail -2` (finished),
  and eBay's next run at 06:15, 14:15 or 22:15 (Products -> eBay products, last sync).

**STOP if** a sync says `failed` twice in a row: send me the lines.

**6.7 [BROWSER]** Log in; open one order and one shipment from `dev-checklist.txt` (the same
numbers exist in production, at `https://inventory.homiely.com/...` instead of `dev.`), Products
-> Product cost, Returns, Reports -> Profit & Loss. Then tell staff they can carry on.

---

## Step 7: afterwards

- **Fill in** what the compare listed: each `FLAG` shipment's carton types (Edit), and the
  landed costs' missing inputs (mostly a rate per kg on a destination). After that,
  `docker compose exec -T web python -m scripts.release_reconcile landed` lists what's left.
- **Landed costs in Profit & Loss** stays **off** until a super admin switches it on (Reports ->
  Product costs), once the landed costs are complete.
- Next morning: the nightly backup ran (Settings -> Backups, or `ls /opt/backups/prod | tail -2`).
- Keep `/opt/backups/release-v0.6.0` until the next release; delete it afterwards.

---

## Rollback

**A. The deploy failed** (`DEPLOY FAILED`): the script has put v0.5.1 back by itself. Check that
it says `The previous version (v0.5.1) is running again.` and that the site works. **Don't run
the restore command it prints** unless the site misbehaves: the upgrade runs as one transaction,
so a failed upgrade leaves the database at 0043, as it was. Confirm:

```
cd /opt/homiely-insights
docker compose exec web alembic current       # 0043 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then send me `prod-deploy.log`.

**B. v0.6.0 is running but must go** (compare shows differences we can't accept, or something is
badly wrong): back to v0.5.1's code **and** the backup the deploy took in 6.3. A downgrade isn't
enough: 0045–0048 move and round data. Anything entered since the deploy is lost from the live
app (the restore takes a safety backup of it first). It asks you to type `YES`:

```
cd /opt/homiely-insights
git checkout -q --detach v0.5.1
cp .env.before-v0.6.0 .env
docker compose build
scripts/restore.sh prod <THE-BACKUP-NAME-FROM-6.3> --i-understand-prod
docker compose exec web alembic current       # 0043 (head)
curl -fsS https://inventory.homiely.com/health; echo
```

Then check with the snapshot that production is back exactly as before the deploy (the same
command as 6.4, with v0.5.1's container): it should say `RESULT: MATCH`:

```
docker cp /opt/backups/release-v0.6.0/release_reconcile.prod.py "$(docker compose ps -q web)":/tmp/release_reconcile.py
docker cp /opt/backups/release-v0.6.0/prod-before.json "$(docker compose ps -q web)":/tmp/before.json
docker compose exec -T web python /tmp/release_reconcile.py compare /tmp/before.json | tail -3
```

Tell staff that changes since the deploy are gone. Dev keeps v0.6.0 for fixing; the next try
starts again at step 1.

---

## Known, not blocking

- `shipments.usd_to_gbp` and `company_profile.card_fee_percent` (added by 0050) are no longer
  used: GBP comes from the ECB and the card fee is fixed at 3%. Dropping columns needs its own
  release (`--allow-destructive`), so they stay until a later one.
- Migrations 0045, 0046 and 0048 use the app's code rather than frozen copies, like 0035 (audit
  F6). That's what broke 0048 on databases with shipments (fixed, and now covered by a test). A
  CI check that upgrades from the last release **with data** would catch this class of problem
  automatically; worth adding before the next release.
