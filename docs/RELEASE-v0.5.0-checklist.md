# v0.5.0 release day: checklist

The short card for steps 4, 7, 8 and 9 of `docs/RELEASE-v0.5.0.md` (the runbook has the reasons).
Do them in order. **[SERVER]** = in your SSH session on the server, as root. **[PC POWERSHELL]** =
on your Windows PC. If a **STOP** condition happens, don't go on: keep the screen output and ask.

Before you start: the release is merged and tagged (steps 5 and 6 done, checks on `main` green),
and the rehearsal on dev passed ("35 of 35 product cards, all present").

---

## Step 4: production settings (before the deploy)

**4.1 [SERVER]** Keep a copy of today's settings:

```
cd /opt/homiely-insights
cp .env .env.before-v0.5.0 && chmod 600 .env.before-v0.5.0
```

Expected: no output. **STOP if** it says the file doesn't exist.

**4.2 [SERVER]** Make the HR encryption key. (Production still runs v0.4.1, which can't make
one, so dev's app makes it. The key is printed only on your screen.)

```
cd /opt/homiely-dev && docker compose run --rm --no-deps web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Expected: one line of 44 letters, digits, `-` and `_`, ending in `=`. Production's key must be
**different** from dev's.

**4.3** Save that key in your password manager now, as "Homiely production HR_ENCRYPTION_KEY".
**STOP until it's saved**: without it, production's HR data and HR backups can never be read.

**4.4 [SERVER]** Add it to production's settings:

```
cd /opt/homiely-insights && nano .env
```

Add this line at the end (your key after the `=`), then save (Ctrl+O, Enter) and close (Ctrl+X):

```
HR_ENCRYPTION_KEY=paste-the-key-here
```

**4.5 [SERVER]** Make the HR backup passphrase:

```
cd /opt/homiely-insights
openssl rand -base64 48 > .hr-backup-passphrase && chmod 600 .hr-backup-passphrase
cat .hr-backup-passphrase
```

Expected: one line of about 64 characters.

**4.6** Save the passphrase in your password manager as "Homiely production HR backup
passphrase". **STOP until it's saved**: it's needed to restore HR from any backup.

**4.7 [SERVER]** Sea divisor and eBay:

```
cd /opt/homiely-insights
grep -E "^(DIVISOR_SEA|EBAY_)" .env
```

Expected: nothing, or `DIVISOR_SEA=6000`, or `EBAY_SYNC_ENABLED=false`. If it shows
`DIVISOR_SEA=1000`, change that line to `DIVISOR_SEA=6000` with `nano .env`. If it shows
`EBAY_SYNC_ENABLED=true` or any `EBAY_CLIENT_ID=...`: eBay must stay **off** for this release, so
set `EBAY_SYNC_ENABLED=false` and remove the eBay keys. Then:

```
grep -c "^HR_ENCRYPTION_KEY=" .env; ls -l .hr-backup-passphrase .env.before-v0.5.0
```

Expected: `1`, then both files listed with `-rw-------`. **STOP if** not.

**4.8 [SERVER]** The catalogue file from the rehearsal is there and intact:

```
ls -l /opt/homiely-transfer/catalogue-export.json
cd /opt/homiely-dev && docker compose exec -T web python -c "import json,sys; print(json.load(sys.stdin)['sha256'])" < /opt/homiely-transfer/catalogue-export.json
```

Expected: the file, and its SHA-256. Write it here: `______________________________________`.
It must be the same as the one shown when you exported it from the 10 October backup.
**STOP if** the file is missing or the SHA-256 differs.

---

## Final PC backup (right before deploying)

**[PC POWERSHELL]** Run your usual backup script, `homiely-backup.ps1`, the way you normally do
(for example `& "C:\path\to\homiely-backup.ps1"`).

Expected: it finishes without errors and a new dated copy appears where it saves them
(including `homiely-insights_uploads`). **STOP if** it reports an error.

---

## Step 7: deploy to production

Choose a quiet moment away from the hour (sales sync times are 00:00, 03:00 … 21:00), e.g. 10:20.

**7.1 [SERVER]**

```
/opt/homiely-insights/scripts/deploy.sh prod v0.5.0
```

Expected, in this order (it takes a few minutes):

1. `Deploying v0.5.0 to prod`
2. `CI check: CI passed on <7 characters> (tests, migrations, security): https://github.com/...`
   (GitHub confirms that exactly the commit the tag points to passed all three checks).
3. The **pre-deploy backup**: `Backing up prod (/opt/homiely-insights) to /opt/backups/prod/<date_time>`,
   `Saved …`, `Copied off-site …`, `Backup ok: prod <date_time> (off-site: ok)`, then
   `Backup before deploying: <date_time>`. **Write the backup name here:** `______________`
   (needed for a rollback).
4. `Checked out v0.5.0 (<commit> …)`, then the image build.
5. The database upgrade, one line per change, from `Running upgrade 0019 -> 0020` to
   `Running upgrade 0041 -> 0042`. Among them: `0036 -> 0037, HR Management, phase 1: the "hr"
   schema with employees …` (the HR tables are created here).
6. `Deployed v0.5.0 to prod (<commit> …); was v0.4.1.`

**STOP if** you see any of these. In every case **nothing was changed**:
- `Not deploying v0.5.0: …` (the CI check failed or couldn't ask GitHub);
- `The backup failed, so nothing was deployed.`;
- `isn't on main` or `There's no tag`.

Note: `(off-site: failed)` in the backup line doesn't stop the deploy. The local backup and
your PC backup are enough to go on, but tell me afterwards (the Google Drive copy needs fixing).

**If it says `DEPLOY FAILED` and `Putting the previous version (v0.4.1) back...`:** the script has
put v0.4.1 back by itself. Check that it says `The previous version (v0.4.1) is running again.`
and that the site works. Don't run the restore command it prints unless the site misbehaves:
the database upgrade runs as one transaction, so a failed upgrade leaves the database as it was.
Then send me the whole output. (Full rollback: at the end.)

**7.2 [SERVER]** Wait for the first listings sync, which starts with the worker:

```
cd /opt/homiely-insights
docker compose logs -f worker | grep -m 1 -E "sync_listings (finished|failed)"
```

Expected: after a few minutes, `sync_listings finished: <number> rows` (press Ctrl+C if the
prompt doesn't come back by itself). **STOP if** `sync_listings failed`.

---

## Step 8: import the catalogue

**8.1 [SERVER]** The dry run (changes nothing):

```
cd /opt/homiely-insights
docker compose exec -T web python -m scripts.catalogue_transfer dry-run < /opt/homiely-transfer/catalogue-export.json
```

Expected:
- `Export from dev at …, checksum OK.`
- `Master products to create: 42`
- `Listing mappings to create: 52` (or very close: the same as the rehearsal)
- `eBay mappings waiting …: 4` (eBay is off in production)
- NEEDS MAPPING lists like the rehearsal's
- `Stock view: 35 of 35 product cards from dev (all present)`
- `DRY RUN: nothing was changed.`

**STOP if** it says the checksum doesn't match, if the numbers differ a lot from the rehearsal,
or if the Stock line isn't "35 of 35 … (all present)".

**8.2 [SERVER]** The import (the same file; safe to run again later):

```
docker compose exec -T web python -m scripts.catalogue_transfer import --yes < /opt/homiely-transfer/catalogue-export.json
```

Expected: the same report as the dry run, ending with `Imported.`

**8.3 [SERVER]** Save the after-import report, and check a second run would create nothing:

```
docker compose exec -T web python -m scripts.catalogue_transfer dry-run --detail < /opt/homiely-transfer/catalogue-export.json > ~/catalogue-after-import.txt
grep -E "to create|to add|Stock view" ~/catalogue-after-import.txt
```

Expected: every `to create` / `to add` line is `0`, and `Stock view: 35 of 35 … (all present)`.

---

## Step 9: checks

**9.1 [SERVER]**

```
cd /opt/homiely-insights
docker compose exec web alembic current
docker compose ps
curl -fsS https://inventory.homiely.com/health
docker compose exec web python -m scripts.ebay_privacy_check
docker compose exec -T worker python -c "from apscheduler.schedulers.background import BackgroundScheduler as B; from datetime import datetime; from zoneinfo import ZoneInfo; from app.config import get_settings; from worker.main import add_jobs; s=B(timezone='Europe/London'); add_jobs(s, get_settings(), datetime.now(ZoneInfo('Europe/London'))); print(s.get_job('sync_sales').trigger)"
```

Expected, in order: `0042 (head)`; `db`, `web` and `worker` all `running` (or `Up`);
`{"status":"ok"}`; `No eBay buyer details stored.`; `cron[hour='*/3', minute='0']` (Amazon sales
every 3 hours). **STOP if** any differs.

**9.2 In the browser** (log in as yourself, a super admin):

- [ ] **Stock**: the same 35 product cards as on dev, with production's stock figures.
- [ ] **Stock → Unmapped**: only the SKUs the import report listed under NEEDS MAPPING.
- [ ] **Orders**: the list opens; open one order.
- [ ] **Shipments**: the list opens; open one shipment.
- [ ] **Reports → Amazon Profit & Loss** opens (mostly empty until the finances backfill).
- [ ] **Access Management → Users**: everyone is there; check each person's role still suits
  them under the new rules (read-only no longer sees Products, Returns, Tags; admins no longer
  see Settings and see HR read-only).
- [ ] **HR Management** opens without "not set up".
- [ ] **Settings → Backups** shows the backup from step 7.

**STOP if** a page shows an error: send me what it says. (Rollback is below if needed.)

---

## After the release

1. **Next morning, after the 05:00 listings sync [SERVER]**: run the import again (it only adds
   what's new and changes nothing else), then check the after-import report again:

   ```
   cd /opt/homiely-insights
   docker compose exec -T web python -m scripts.catalogue_transfer import --yes < /opt/homiely-transfer/catalogue-export.json
   ```

   Also check the night's backup has the encrypted HR files:
   `ls /opt/backups/prod/$(ls /opt/backups/prod | tail -1)` should list `hr.dump.enc` and
   `hr-files.tar.gz.enc`.
2. **Profit & Loss history [SERVER]** (once; about an hour or two, in the background):

   ```
   cd /opt/homiely-insights
   nohup docker compose exec -T worker python -m worker.jobs backfill_finances 24 > ~/finances.log 2>&1 &
   ```

   Check later with `tail ~/finances.log`.
3. **Needs mapping**: work through `~/catalogue-after-import.txt` (Products → Catalogue, Stock →
   Unmapped), SKUs with stock first. Re-enter the **product costs** (Reports → Product costs):
   the 10 October backup had none.
4. **Don't enter real HR data** for a day or two, until you're sure no rollback is needed.
5. **Keep** `/opt/homiely-transfer/catalogue-export.json`: importing it again after eBay is
   switched on applies the 4 waiting eBay mappings.

---

## Full rollback: back to v0.4.1 (only if v0.5.0 must be withdrawn)

Everything entered in production since the deploy is lost from the live site (a safety backup
of it is taken first). You need the backup name from step 7.

**[SERVER]**

```
cd /opt/homiely-insights
git checkout -q --detach v0.4.1
cp .env.before-v0.5.0 .env
docker compose build
scripts/restore.sh prod <BACKUP-NAME-FROM-STEP-7> --i-understand-prod
```

The restore asks you to type `YES`. Expected: it takes a safety backup, restores the database and
files, upgrades to v0.4.1's own version and restarts, ending with `Restored prod; the app is up.`
Then check:

```
docker compose exec web alembic current
curl -fsS https://inventory.homiely.com/health
```

Expected: `0019 (head)` and `{"status":"ok"}`. Tell everyone to log in again; anything since the
deploy is gone. To release again later: fix the problem, then repeat from step 7. The export file
brings the catalogue back.
