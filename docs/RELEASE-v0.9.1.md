# Release v0.9.1: runbook

From **v0.9.0** (production since 8 December 2026, database **0086**) to **v0.9.1** (database
**0086**: no migration). Code only, so no rehearsal on a fresh copy of production is needed.
Labels: **[SERVER]** (SSH, as root), **[PC POWERSHELL]**, **[GITHUB]**, **[BROWSER]**. Stop at
any STOP condition and send the output.

## What's in it

- **Amazon Ads: Sponsored Brands and Sponsored Display on production.** Production's first Ads
  sync (8 December, 90 days) loaded only Sponsored Products. Amazon may keep only about 60 days of
  Brands / Display, so it refused the oldest part. The sync then asked for none of them and said
  nothing, because a refusal there normally means "not used on this account". Dev never showed
  this, because its first sync is 21 days; on dev, UK Sponsored Display has 168 rows in 21 days.
- With v0.9.1, a refused part that starts more than 59 days back is skipped, and the newer parts
  are still asked for.
- **The gap fills itself.** A profile whose Brands / Display were never loaded by a first sync
  (not at all, or only by the daily 14-day syncs) goes back 90 days on its next sync. This
  happens even if that morning's 09:20 sync already ran.
- **Production .env:** nothing to change. **Data:** only new Amazon Ads rows.
- **Every day counts.** Each day before this is deployed, one more day of Brands / Display passes
  Amazon's limit and can't be fetched.

## Step 1: dev

**1.1 [GITHUB]** The newest run on `dev` is green:
<https://github.com/mdsr5555/homiely-insights/actions?query=branch%3Adev>.

**1.2 [SERVER]**
```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tail -2
/opt/homiely-dev/scripts/test.sh dev 2>&1 | grep -E "Part|RESULT"
```
Expected: `Deployed dev to dev`; 6 `passed` lines; `RESULT: all 6 parts passed (0 failed).`

**1.3 [BROWSER]** On dev, go to Reports → Amazon → Advertising, choose Amazon UK and Last 30
days, then click **Apply**. You should see spend and sales, and Sponsored Display rows under
"By ad type".

## Step 2: changelog, pull request, tag

1. Tell Claude Code "date the changelog for v0.9.1", then wait for the green checks.
2. **[GITHUB]** Open <https://github.com/mdsr5555/homiely-insights/compare/main...dev> and click
   **Create pull request**. Title it **Release v0.9.1**. Wait for the checks, then click **Merge
   pull request** and **Confirm merge**.
3. Tell Claude Code "merged". It tags v0.9.1 and waits for main's checks.

## Step 3: production

Do this away from the hour: the sales syncs run on the hour, UK time.

**3.1 [PC POWERSHELL]**
```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```
Expected: `OK: insights.sql.gz`, `OK: uploads.tar.gz`, `Done.` STOP on `FAILED` or `MISSING`.

**3.2 [SERVER] Deploy.** The script checks CI and takes its own backup first.
```
mkdir -p /opt/backups/release-v0.9.1 && chmod 700 /opt/backups/release-v0.9.1
/opt/homiely-insights/scripts/deploy.sh prod v0.9.1 2>&1 | tee /opt/backups/release-v0.9.1/prod-deploy.log | tail -2
grep -E "CI check|Backup before|Running upgrade|Deployed|ERROR|Traceback|FAILED|Not deploying" /opt/backups/release-v0.9.1/prod-deploy.log
```
Expected:
- `CI check: CI passed …`
- `Backup before deploying: <name>`. Write the name down: `______________`.
- No `Running upgrade` line, because there is no migration.
- `Deployed v0.9.1 to prod …; was v0.9.0.`

STOP on `Not deploying`, `The backup failed` or `DEPLOY FAILED`.

**3.3 [SERVER] Health:**
```
cd /opt/homiely-insights
docker compose exec web alembic current
curl -fsS https://inventory.homiely.com/health; echo
docker compose exec web python -m scripts.ebay_privacy_check
```
Expected: `0086 (head)`; `{"status":"ok"}`; `No eBay buyer details stored.`

**3.4 [SERVER] Fill the Brands / Display gap:**
```
cd /opt/homiely-insights
docker compose exec -T worker python -m worker.jobs sync_amazon_ads
```
Expected:
- `UK SB …` and `UK SD …` lines appear, each `ready, N row(s)`, covering about the last 60 days.
  UK SD should have rows; SB may be 0.
- The same for FR.
- It ends with `sync_amazon_ads finished: N rows`.
- Sponsored Products lines appear only if the last SP sync was more than 12 hours ago.
- Amazon may take longer than 3 minutes. If any report is still being made, the
  `collect_amazon_ads` job stores it within the next 15 minutes.

STOP and send the output if there are no `SB` or `SD` lines at all.

**3.5 [BROWSER]** Production:
- **Reports → Amazon → Advertising:** Amazon UK, Last 30 days, **Apply**. "By ad type" shows
  Sponsored Display.
- **Profit & Loss**, November: the Amazon ads line includes the Display spend. It shows as
  "Unallocated", because Display is per campaign, not per SKU.

## Rollback

There is no migration, so going back is just the code. The extra Ads rows can stay.
```
/opt/homiely-insights/scripts/deploy.sh prod v0.9.0 2>&1 | tail -2
```
Expected: `Deployed v0.9.0 to prod …; was v0.9.1.`
