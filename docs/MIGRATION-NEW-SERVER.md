# Moving to the new server

From the **old server** `89.116.228.177` (srv2028451) to the **new server** `72.62.132.57`
(Ubuntu 24.04, Hostinger KVM 1). Everything moves: production, dev and the edge proxy (HTTPS for
both addresses). The addresses stay the same (`inventory.homiely.com`,
`dev.inventory.homiely.com`). So do every key and password: they're copied, not remade, so HR
data, eBay sign-ins and backups all keep opening.

**No data is lost.** On switch-over day the old app is stopped *before* the final backup, so
nothing can change after it. The copy is then checked table by table and file by file against
the old server (`scripts/migration_check.py`) before anyone uses it. The old server is left as it
was, apart from its stopped app and its paused nightly backup, for a week, so it can take over
again at any moment (see [Rollback](#rollback)).

| Part | When | Effect on the live app |
|---|---|---|
| **A. Prepare the new server** | any day(s) before | none: the old server keeps running as usual |
| **B. Switch-over** | a quiet slot, about 1 hour | offline for about 30 to 45 minutes |
| **C. Afterwards** | the next days | none |

Labels: **[OLD SERVER]** = `ssh homiely-old`, **[NEW SERVER]** = `ssh homiely-new` (both set up
in A1; keep a PowerShell window open on each), **[PC POWERSHELL]** = PowerShell on your PC, not
logged in to a server, **[DNS]** = Hostinger hPanel → Domains → homiely.com → DNS / Nameservers,
**[GITHUB]** / **[BROWSER]** / **[EBAY PORTAL]** = in the browser. Run everything on the servers
as root, as you log in.

Paste only the commands into a server, never its output (a pasted output line is run as a
command). After each step, send Claude Code the output where it says so.

---

## Have these ready (from your password manager)

- **Hostinger hPanel login**: the DNS change (B7), and the VPS firewall if A9's check fails.
- **GitHub login**: the new server's deploy key (A4).
- **The passphrase of your PC key** `~/.ssh/prod-homiely-insights`, if it has one.
- **A super admin login** for the app, and **dev's browser password** (user `homiely`), to test.

Nothing has to be typed in from the password manager: every key moves server to server. But if
the old server vanished tomorrow, these would be the only way to read HR data and backups, so
check your password manager has a copy of each:
- `/opt/homiely-insights/.env`, above all **`HR_ENCRYPTION_KEY`** and **`EBAY_TOKEN_KEY`**;
- the HR backup passphrase file **`/opt/homiely-insights/.hr-backup-passphrase`**.

If one is missing, show it on the old server and save it (it appears on your screen only):

```
grep -E '^(HR_ENCRYPTION_KEY|EBAY_TOKEN_KEY)=' /opt/homiely-insights/.env
cat /opt/homiely-insights/.hr-backup-passphrase
```

---

## Part A: prepare the new server

Nothing in part A touches the old server's app, data or settings. It only reads and copies.

### A1 [PC POWERSHELL] Short names for both servers

Both servers then get a keep-alive (it stops idle connections dropping), and the new one your
new key:

```
New-Item -ItemType Directory -Force "$HOME\.ssh" | Out-Null
if (Test-Path "$HOME\.ssh\config") { Copy-Item "$HOME\.ssh\config" "$HOME\.ssh\config.before-move" }
Add-Content -Encoding ascii -Path "$HOME\.ssh\config" -Value @'

Host homiely-old
    HostName 89.116.228.177
    User root
    ServerAliveInterval 30
    ServerAliveCountMax 6

Host homiely-new
    HostName 72.62.132.57
    User root
    IdentityFile ~/.ssh/prod-homiely-insights
    IdentitiesOnly yes
    ServerAliveInterval 30
    ServerAliveCountMax 6
'@
ssh homiely-old hostname
ssh homiely-new hostname
```

Expected: `srv2028451`, then the new server's name. From now on log in with `ssh homiely-old`
or `ssh homiely-new`. **STOP if** either asks for a password or says `Permission denied`.

### A2 [OLD SERVER] The helper scripts, and what the old server has

```
install -d -m 700 /root/homiely-migration
cd /opt/homiely-insights
git fetch -q origin
git show origin/dev:scripts/server_move.sh > /root/homiely-migration/server_move.sh
git show origin/dev:scripts/migration_check.py > /root/homiely-migration/migration_check.py
sha256sum /root/homiely-migration/*.sh /root/homiely-migration/*.py | cut -c1-16
bash /root/homiely-migration/server_move.sh inventory
```

Expected:
- **Code:** `/opt/homiely-insights: v0.7.3 0fbe3e6 Merge pull request #17 ...` and the dev
  checkout.
- **Settings:** production's `POSTGRES_PASSWORD`, `SESSION_SECRET`, `HR_ENCRYPTION_KEY` and
  `EBAY_TOKEN_KEY` say `set` (dev's too, apart from `HR_ENCRYPTION_KEY` if dev has no HR), and
  `SMTP_HOST` is an outside mail server (for example Hostinger's), not `localhost`.
- **Files:** every secret file is listed with a fingerprint, none `missing`; only dev's
  `.hr-backup-passphrase` may be missing.
- **Scheduled jobs:** the one crontab line with `backup.sh prod`, and nothing else.

**Send Claude Code the whole output.** **STOP if** production isn't on `v0.7.3`, a file other
than dev's passphrase is `missing`, or there's another scheduled job: the runbook needs
adjusting first.

### A3 [NEW SERVER] Packages, firewall, folders

```
apt-get update -q && apt-get install -y -q git curl openssl python3 dnsutils
ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp
ufw status
install -d -m 700 /opt/backups /opt/backups/prod /opt/backups/dev /opt/homiely-transfer /root/homiely-migration
docker --version && docker compose version
```

Expected:
- **UFW:** `Status: active`, with `OpenSSH`, `80/tcp`, `443/tcp` and `443/udp` on `ALLOW`
  lines.
- **Docker:** `Docker version 29.9.2` and `Docker Compose version v2...`.

**STOP if** `docker compose version` fails.

The database and app ports are bound to `127.0.0.1` in `docker-compose.yml`, so only 80 and 443
(the edge proxy) are reachable from the internet.

### A4 [NEW SERVER] A read-only GitHub deploy key

```
ssh-keygen -t ed25519 -N "" -C "homiely new server 72.62.132.57" -f /root/.ssh/github_homiely
printf '\nHost github.com\n    IdentityFile /root/.ssh/github_homiely\n    IdentitiesOnly yes\n' >> /root/.ssh/config
chmod 600 /root/.ssh/config
ssh-keyscan -t ed25519 github.com 2>/dev/null >> /root/.ssh/known_hosts
ssh-keygen -lf /root/.ssh/known_hosts | grep -i github
cat /root/.ssh/github_homiely.pub
```

Expected: `256 SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU github.com (ED25519)` (GitHub's
published fingerprint), then one line starting `ssh-ed25519`. **STOP if** the fingerprint is
different.

**[GITHUB]** <https://github.com/mdsr5555/homiely-insights/settings/keys> → **Add deploy key**:
- **Title:** `new server 72.62.132.57`.
- **Key:** the whole `ssh-ed25519 …` line.
- **Leave "Allow write access" unticked.**

Then press **Add key**.

**[NEW SERVER]**

```
ssh -T git@github.com
```

Expected: `Hi mdsr5555/homiely-insights! You've successfully authenticated, but GitHub does not
provide shell access.` **STOP if** `Permission denied`.

### A5 [NEW SERVER] The code: production's exact version, dev, the edge proxy

```
git clone -q git@github.com:mdsr5555/homiely-insights.git /opt/homiely-insights
git -C /opt/homiely-insights checkout -q --detach v0.7.3
git clone -q git@github.com:mdsr5555/homiely-insights.git /opt/homiely-dev
git -C /opt/homiely-dev checkout -q --detach origin/dev
mkdir -p /opt/homiely-edge && cp -r /opt/homiely-insights/deploy/edge/. /opt/homiely-edge/
git -C /opt/homiely-insights show origin/dev:scripts/server_move.sh > /root/homiely-migration/server_move.sh
git -C /opt/homiely-insights show origin/dev:scripts/migration_check.py > /root/homiely-migration/migration_check.py
sha256sum /root/homiely-migration/*.sh /root/homiely-migration/*.py | cut -c1-16
git -C /opt/homiely-insights log -1 --format='%h %s'
git -C /opt/homiely-dev log -1 --format='%h %s'
```

Expected:
- **The two fingerprints** are the same as in A2.
- **Production:** `0fbe3e6 Merge pull request #17 from mdsr5555/hotfix/ebay-signatures`.
- **Dev:** the newest commit on GitHub's `dev` branch.

### A6 Every secret file, copied via your PC

**[OLD SERVER]** Pack them, root-only:

```
bash /root/homiely-migration/server_move.sh pack
```

Expected: `Packed N files into /root/homiely-migration/secrets.tar ... (root only)`, then the
fingerprint list. **STOP if** it says `MISSING`.

**[PC POWERSHELL]** Copy it straight from one server to the other. It passes through your PC's
memory only; nothing is saved on the PC:

```
scp -3 homiely-old:/root/homiely-migration/secrets.tar homiely-new:/root/homiely-migration/secrets.tar
```

If scp complains about `-3`, run the same line with `-O` added after `scp`. If your key has a
passphrase, scp asks for it: type it when asked. (The same goes for every `scp -3` below.)

**[NEW SERVER]** Put each file in place (permissions 600, root only), then check:

```
bash /root/homiely-migration/server_move.sh unpack
```

**[OLD SERVER]** Remove the bundle there too:

```
rm -f /root/homiely-migration/secrets.tar
```

Expected: the fingerprint list on the new server is **exactly the same** as the old server's from
`pack`: every path, size and fingerprint. **STOP if** any line differs or says `missing`.

What moved (the checklist):

| What | Where | Holds |
|---|---|---|
| Production settings | `/opt/homiely-insights/.env` | `HR_ENCRYPTION_KEY`, `EBAY_TOKEN_KEY`, `SESSION_SECRET`, `POSTGRES_PASSWORD`, the Amazon, eBay, email and Asana keys |
| HR backup passphrase | `/opt/homiely-insights/.hr-backup-passphrase` | opens the encrypted HR part of every backup |
| Dev settings | `/opt/homiely-dev/.env` | dev's own keys (its own `EBAY_TOKEN_KEY`, database password, session secret) |
| Dev's HR passphrase | `/opt/homiely-dev/.hr-backup-passphrase` | only if dev has one |
| Edge proxy settings | `/opt/homiely-edge/.env` | the two addresses |
| Dev's browser password | `/opt/homiely-edge/auth/dev.caddy` | its hash |
| GitHub deploy-check token | `/etc/homiely/github-token` | read-only, Actions results of this repository |
| Google Drive access | `/root/.config/rclone/rclone.conf` | rclone's sign-in to the backup folder |
| Catalogue exports | `/opt/homiely-transfer/*.json` | earlier dev catalogue exports |

Moved separately:
- **The HTTPS certificates:** in A9.
- **The data** (database, uploaded files, encrypted HR files): in B3 to B5.
- **Dev's eBay sign-in:** in B1 and B9.

Made new:
- **The GitHub deploy key:** in A4.
- **The nightly backup:** in B10.

### A7 [NEW SERVER] Google Drive and the GitHub token work

```
curl -fsSLO https://downloads.rclone.org/rclone-current-linux-amd64.deb
dpkg -i rclone-current-linux-amd64.deb && rm rclone-current-linux-amd64.deb
rclone lsd "gdrive:Homiely Insights Backups"
rclone lsf "gdrive:Homiely Insights Backups/prod" | tail -n 3
python3 /opt/homiely-insights/scripts/ci_status.py "$(git -C /opt/homiely-insights remote get-url origin)" "$(git -C /opt/homiely-insights rev-parse 'v0.7.3^{commit}')"
```

Expected:
- **Google Drive:** the `prod` folder is listed, then the three newest production backups.
  rclone only reads here.
- **GitHub token:** `CI check: CI passed on 0fbe3e6 ...`.

**STOP if** rclone says `couldn't`/`error`, or the CI check says the token was refused.

### A8 [NEW SERVER] Docker: network, data volumes, images, containers (worker not started)

```
docker network create homiely-edge
for v in homiely-insights_pgdata homiely-insights_uploads homiely-dev_pgdata homiely-dev_uploads homiely-edge_caddy_data; do docker volume create "$v"; done
cd /opt/homiely-insights && docker compose build && docker compose up --no-start && docker compose start db
cd /opt/homiely-dev && docker compose build && docker compose up --no-start && docker compose start db
docker ps -a --format '{{.Names}}: {{.Status}}' | grep homiely
```

Expected, after the builds (a few minutes):
- `homiely-insights-db-1` and `homiely-dev-db-1` are `Up` (healthy).
- `homiely-insights-web-1`, `homiely-insights-worker-1`, `homiely-dev-web-1` and
  `homiely-dev-worker-1` are `Created`.

Created but never started, so there are no Amazon or eBay syncs from here yet. **STOP if** a
build fails.

### A9 The edge proxy, with the old server's certificates

The certificates move, so HTTPS works the moment DNS points here. Nothing needs to be requested
from Let's Encrypt on the day.

**[OLD SERVER]**

```
docker run --rm -v homiely-edge_caddy_data:/from:ro alpine tar -cf - -C /from . > /root/homiely-migration/caddy-data.tar
chmod 600 /root/homiely-migration/caddy-data.tar && ls -l /root/homiely-migration/caddy-data.tar
```

**[PC POWERSHELL]**

```
scp -3 homiely-old:/root/homiely-migration/caddy-data.tar homiely-new:/root/homiely-migration/caddy-data.tar
```

**[NEW SERVER]**

```
docker run --rm -i -v homiely-edge_caddy_data:/to alpine tar -xf - -C /to < /root/homiely-migration/caddy-data.tar
rm -f /root/homiely-migration/caddy-data.tar
cd /opt/homiely-edge
docker compose pull
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile
docker compose up -d
```

**[OLD SERVER]** `rm -f /root/homiely-migration/caddy-data.tar`

Expected: `Valid configuration`, then `Container homiely-edge-caddy-1 Started`.

**[PC POWERSHELL]** Ask the new server directly, as if DNS already pointed there:

```
curl.exe -sI --resolve inventory.homiely.com:443:72.62.132.57 https://inventory.homiely.com/login | Select-Object -First 1
curl.exe -sI --resolve dev.inventory.homiely.com:443:72.62.132.57 https://dev.inventory.homiely.com/ | Select-Object -First 1
```

Expected: `HTTP/1.1 502 Bad Gateway` (or `HTTP/2 502`) for production, which is right because
its app isn't running yet. For dev, `401 Unauthorized`: its password box. **STOP if**:
- **Nothing is printed, or `Failed to connect`:** the Hostinger VPS firewall (hPanel → VPS →
  Firewall) must allow TCP 80 and 443 too.
- **A certificate error:** the certificates didn't copy.

### A10 Rehearsal: last night's production backup on the new server

This proves the restore, the HR passphrase and the keys work here, days before they matter. The
copy stays offline: no worker, and nobody's DNS points here.

**[OLD SERVER]**

```
NAME=$(find /opt/backups/prod -mindepth 1 -maxdepth 1 -type d -name '20*' -printf '%f\n' | sort | tail -n 1); echo "Newest backup: $NAME"
tar -cf /root/homiely-migration/rehearsal.tar -C /opt/backups/prod --transform 's,^[^/]*,rehearsal-backup,' "$NAME"
chmod 600 /root/homiely-migration/rehearsal.tar && ls -l /root/homiely-migration/rehearsal.tar
```

**[PC POWERSHELL]**

```
scp -3 homiely-old:/root/homiely-migration/rehearsal.tar homiely-new:/root/homiely-migration/rehearsal.tar
```

**[NEW SERVER]** Restore it. It asks you to type `YES` (capitals). `--skip-safety-backup`, because
there's nothing on the new server to protect yet, and a backup of it must not reach Google Drive:

```
cd /root/homiely-migration && tar -xf rehearsal.tar && rm -f rehearsal.tar
/opt/homiely-insights/scripts/restore.sh prod /root/homiely-migration/rehearsal-backup --i-understand-prod --skip-safety-backup --no-start
cd /opt/homiely-insights
docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration web python /migration/migration_check.py keys
docker compose up -d web
sleep 10; curl -fsS http://127.0.0.1:8000/health; echo
```

Expected:
- **The restore:** `Restoring the uploaded files`, `Restoring the HR data (decrypting)`,
  `Bringing the database up to this code's version`, `Restored prod (the app is left stopped).`
- **The key check:**
  - `HR: N employee(s), N encrypted value(s): all open with HR_ENCRYPTION_KEY`;
  - `HR files: N open`, only when there are HR files;
  - `eBay: 1 of 1 eBay sign-in(s) open with EBAY_TOKEN_KEY`;
  - then `Keys ok.`
- **The health check:** `{"status":"ok"}`. If it says `Connection reset`, the website was still
  starting: run the `curl` line again.

**[PC POWERSHELL]**

```
curl.exe -s -o NUL -w "%{http_code}\n" --resolve inventory.homiely.com:443:72.62.132.57 https://inventory.homiely.com/login
```

Expected: `200`.

**[NEW SERVER]** Offline again, and the copy removed:

```
cd /opt/homiely-insights && docker compose stop web
rm -rf /root/homiely-migration/rehearsal-backup
```

**[OLD SERVER]** `rm -f /root/homiely-migration/rehearsal.tar`

**Send Claude Code the output.** **STOP if** the restore fails, or the key check says `PROBLEM`.

### A11 [DNS] Shorter DNS caching, at least a day before the switch

In hPanel → Domains → homiely.com → DNS / Nameservers, edit the **A** records **`inventory`** and
**`dev.inventory`**: change only **TTL** to **300**. Leave the value (`89.116.228.177`) as it is.
Then, on switch-over day, the change reaches everyone within about 5 minutes instead of hours.

**[PC POWERSHELL]** Is there an IPv6 (AAAA) record?

```
Resolve-DnsName inventory.homiely.com -Type AAAA -DnsOnly | Format-Table Name, Type, IPAddress
Resolve-DnsName dev.inventory.homiely.com -Type AAAA -DnsOnly | Format-Table Name, Type, IPAddress
```

If a line says **`AAAA`**, there is one: write it down, because B7 deletes it. (A line saying
`SOA` means there isn't.)

### A12 [NEW SERVER] Ready check

```
bash /root/homiely-migration/server_move.sh inventory
```

**Send Claude Code the output.** It should match the old server's from A2, except:
- **Containers:** the app containers are `Created` or `Exited`.
- **Scheduled jobs:** none yet.

---

## Part B: switch-over

**Pick a quiet slot.** For example, an evening starting at **18:15 UK time**: after the 18:00
sales sync, and well before 21:00. Both servers' clocks are on UK time in winter. Tell staff the
app is **offline for about 45 minutes**, and not to enter anything until you say so.

### B1 [OLD SERVER] Same version on both, no sync running, then stop the old app

```
git -C /opt/homiely-insights describe --tags --exact-match
cd /opt/homiely-insights
docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration web python /migration/migration_check.py busy
```

Expected: `v0.7.3`, then `No sync running or queued.`

**STOP if**:
- **The tag is newer than `v0.7.3`:** a release went out since part A; tell Claude Code.
- **It says `Wait: …`:** wait 5 minutes and run the last line again.

Then stop the old app, save dev's eBay sign-in, and pause the old nightly backup:

```
cd /opt/homiely-insights && docker compose stop web worker
cd /opt/homiely-dev
(umask 077 && docker compose run --rm --no-deps -T web python -m scripts.ebay_dev_connection save > /root/homiely-migration/dev-ebay-connection.json)
docker compose stop web worker
crontab -l > /root/homiely-migration/crontab-old-server.txt
crontab -l | sed '/homiely-insights\/scripts\/backup.sh/s/^/# moved to the new server: /' | crontab -
crontab -l
docker ps --format '{{.Names}}: {{.Status}}' | grep homiely
```

Expected:
- **The crontab:** its backup line now starts with `# moved to the new server:`.
- **Running containers:** only `homiely-insights-db-1`, `homiely-dev-db-1` and
  `homiely-edge-caddy-1`.

From now on nobody can change production data on the old server.

### B2 [PC POWERSHELL] Your PC backup (an extra copy of the final state)

```
& "$HOME\Documents\homiely-backups\homiely-backup.ps1"
```

Expected: `Done. Latest backup: ...` **STOP if** it errors.

### B3 [OLD SERVER] The final backup, kept apart, and the old server's fingerprint

```
/opt/homiely-insights/scripts/backup.sh prod
NAME=$(find /opt/backups/prod -mindepth 1 -maxdepth 1 -type d -name '20*' -printf '%f\n' | sort | tail -n 1); echo "Final backup: $NAME"
cp -a -T "/opt/backups/prod/$NAME" /opt/backups/SAFE-prod-final-old-server
rclone copy /opt/backups/SAFE-prod-final-old-server "gdrive:Homiely Insights Backups/SAFE-prod-final-old-server"
cd /opt/homiely-insights
docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration web python /migration/migration_check.py fingerprint --detail /migration/old-fingerprint.txt
tar -cf /root/homiely-migration/final.tar -C /opt/backups SAFE-prod-final-old-server -C /root/homiely-migration old-fingerprint.txt dev-ebay-connection.json
chmod 600 /root/homiely-migration/final.tar && ls -l /root/homiely-migration/final.tar
```

Expected:
- **The backup:** `Backup ok: prod 2026-…_…… (off-site: ok)`.
- **The final backup's name**, then the rclone copy (no output means it worked).
- **The fingerprint:** `Database version: 0069`, the counts (orders, shipments, suppliers,
  catalogue links, sales rows, users, HR employees), then the `Database: … fingerprint …` and
  `Files: … fingerprint …` lines.

**Send Claude Code this output.** **STOP if** the backup doesn't end with `Backup ok`.

The final backup is now in four places:
- the old server: `/opt/backups/SAFE-prod-final-old-server`;
- Google Drive: `SAFE-prod-final-old-server`, outside the `prod` folder, so no clean-up ever
  removes it;
- your PC (B2);
- the new server, after B4.

### B4 [PC POWERSHELL] Copy it to the new server

```
scp -3 homiely-old:/root/homiely-migration/final.tar homiely-new:/root/homiely-migration/final.tar
```

### B5 [NEW SERVER] Restore it, and prove it's the same data

It asks you to type `YES`:

```
cd /root/homiely-migration && tar -xf final.tar && rm -f final.tar
mv /root/homiely-migration/SAFE-prod-final-old-server /opt/backups/
/opt/homiely-insights/scripts/restore.sh prod /opt/backups/SAFE-prod-final-old-server --i-understand-prod --skip-safety-backup --no-start
cd /opt/homiely-insights
docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration web python /migration/migration_check.py fingerprint --detail /migration/new-fingerprint.txt
diff /root/homiely-migration/old-fingerprint.txt /root/homiely-migration/new-fingerprint.txt && echo "SAME DATA AS THE OLD SERVER"
docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration web python /migration/migration_check.py keys
```

Expected:
- **The restore** ends `Restored prod (the app is left stopped).`
- **The fingerprint output** is **identical** to the old server's in B3: every count and both
  fingerprints.
- **`diff`** prints nothing, then `SAME DATA AS THE OLD SERVER`.
- **The key check** ends `Keys ok.`

**Send Claude Code the output.** **STOP if** `diff` prints any line or the key check says
`PROBLEM`. Don't start anything: the old server can simply be started again
([Rollback A](#rollback)).

### B6 [NEW SERVER] Start production: the website, then the worker

```
cd /opt/homiely-insights
docker compose up -d web
sleep 10; curl -fsS http://127.0.0.1:8000/health; echo
```

Expected: `{"status":"ok"}`.

**[PC POWERSHELL]**

```
curl.exe -s -o NUL -w "%{http_code}\n" --resolve inventory.homiely.com:443:72.62.132.57 https://inventory.homiely.com/login
```

Expected: `200`. Then the worker. Its first Amazon syncs start straight away:

**[NEW SERVER]**

```
cd /opt/homiely-insights
docker compose up -d worker
docker compose logs --since 10m worker | grep -E "Worker started|finished|failed"
```

Expected: `Worker started (prod, marketplaces: UK)`. Run the last line again after 3 minutes:
`sync_usd_rates finished`, `sync_inventory finished`, `sync_listings finished`, and no `failed`.

### B7 [DNS] Point both addresses at the new server

In hPanel → Domains → homiely.com → DNS / Nameservers:
- **A `inventory`:** change the value from `89.116.228.177` to **`72.62.132.57`** (TTL 300).
- **A `dev.inventory`:** the same change.
- **If A11 found an AAAA record** for either: **delete it**. The new server answers on IPv4,
  which every visitor has.

Leave every other record (`@`, `www`, mail/`MX`, `TXT`) as it is.

**[PC POWERSHELL]** About 5 minutes later:

```
Clear-DnsClientCache
Resolve-DnsName inventory.homiely.com -Type A -DnsOnly -Server 1.1.1.1 | Format-Table Name, IPAddress
Resolve-DnsName dev.inventory.homiely.com -Type A -DnsOnly -Server 1.1.1.1 | Format-Table Name, IPAddress
curl.exe -s -o NUL -w "%{remote_ip} %{http_code}\n" https://inventory.homiely.com/login
curl.exe -s -o NUL -w "%{remote_ip} %{http_code}\n" https://dev.inventory.homiely.com/
```

Expected: both names `72.62.132.57`; `72.62.132.57 200` for production; and `72.62.132.57 401`
for dev, which is its password box (dev's app starts in B9). If it still shows `89.116.228.177`,
wait 5 minutes and run it again.

**[BROWSER]** Open <https://inventory.homiely.com> in a **new private window**. Check:
1. **Log in:** the padlock shows a valid certificate.
2. **Stock:** cards and forecasts.
3. **Orders and Shipments:** open one of each, and download an attachment (the uploaded files
   moved).
4. **HR Management:** open an employee. Their bank and NI details show (masked), which means
   they decrypted.
5. **Reports → eBay reports.**

**STOP if** a page errors or something is missing: [Rollback A](#rollback).

### B8 [BROWSER] The first eBay sync

**Products → eBay products → Sync Sales.** It shows its progress, then its result, with no
error. Otherwise the scheduled one runs at the next 06:15, 14:15 or 22:15 UK time. Check its
log:

**[NEW SERVER]**

```
cd /opt/homiely-insights && docker compose logs --since 30m worker | grep -iE "ebay" | tail -n 5
```

Expected: no `failed` and no "Reconnect required". eBay's sign-in moved with the data and opens
with the same key (see [eBay](#ebay)).

### B9 [NEW SERVER] Dev: a fresh copy of the new production, and dev's own eBay sign-in back

This takes a backup of the new production first (`--fresh`), which also tests backups to Google
Drive from the new server. It asks you to type `YES`:

```
/opt/homiely-dev/scripts/refresh_from_prod.sh dev --fresh --discard-dev-catalogue
cd /opt/homiely-dev
docker compose run --rm --no-deps -T web python -m scripts.ebay_dev_connection restore < /root/homiely-migration/dev-ebay-connection.json
rm -f /root/homiely-migration/dev-ebay-connection.json
curl -fsS http://127.0.0.1:8001/health; echo
```

Expected:
1. **The fresh backup:** `Backup ok: prod 2026-…_…… (off-site: ok)`.
2. **The refresh:** `This replaces ALL the data in dev with production's backup …` (today's
   name). Type `YES`.
3. **`Couldn't save dev's eBay connection`:** expected, because the new dev was empty.
4. **The end of the refresh:** `dev now has production's data from …`.
5. **Dev's eBay sign-in:** `Added dev's eBay connection for … (connected)`.
6. **The health check:** `{"status":"ok"}`.

Dev's catalogue on the old server is replaced, as with every refresh. Earlier exports are in
`/opt/homiely-transfer`.

**[BROWSER]** <https://dev.inventory.homiely.com>: dev's password box, then the app, with the
orange DEV banner.

### B10 [NEW SERVER] The nightly backup, here from now on

```
( crontab -l 2>/dev/null | grep -v 'homiely-insights/scripts/backup.sh'; echo '30 * * * * [ "$(TZ=Europe/London date +\%H)" = 02 ] && /opt/homiely-insights/scripts/backup.sh prod' ) | crontab -
crontab -l
rclone lsf "gdrive:Homiely Insights Backups/prod" | tail -n 2
```

Expected: the one backup line, and B9's backup as the newest in Google Drive.

**[BROWSER]** **Settings → Backups**: today's backup, "Uploaded to Google Drive", green.

### B11 Done

Tell staff they can carry on. Send Claude Code "switched".

---

## Part C: afterwards

**C1 Next morning [NEW SERVER]** The first nightly backup ran here:

```
tail -n 3 /var/log/homiely-backup-prod.log
```

Expected: `Backup ok: prod 2026-…_0230.. (off-site: ok)`. **Settings → Backups** is green.

**C2 [PC POWERSHELL] Your PC backup script now asks the new server**

```
$p = "$HOME\Documents\homiely-backups\homiely-backup.ps1"
Copy-Item $p "$p.before-move"
(Get-Content $p) -replace 'root@89\.116\.228\.177', 'homiely-new' | Set-Content -Encoding utf8 $p
Select-String -Path $p -Pattern '^\$Server'
& $p
```

Expected: `$Server = "homiely-new"`, then `Done. Latest backup: ...`

**C3 The old server's backup history (optional, small)**

Google Drive already has it. This also puts it in **Settings → Backups** on the new server.

**[OLD SERVER]**

```
cd /opt/backups && tar -cf /root/homiely-migration/history.tar prod $(ls -d SAFE-* 2>/dev/null)
chmod 600 /root/homiely-migration/history.tar && ls -lh /root/homiely-migration/history.tar
```

**[PC POWERSHELL]**

```
scp -3 homiely-old:/root/homiely-migration/history.tar homiely-new:/root/homiely-migration/history.tar
```

**[NEW SERVER]**

```
tar -xf /root/homiely-migration/history.tar -C /opt/backups --skip-old-files && rm -f /root/homiely-migration/history.tar
ls /opt/backups /opt/backups/prod | tail -n 25
```

The usual clean-up (14 daily, 8 weekly) then applies to all of them.

**C4 Leave the old server alone for at least 7 days.** Don't start its app or delete anything on
it. It's the instant way back ([Rollback](#rollback)).

**C5 Decommission it** (after 7 good days and green nightly backups on the new server):

1. **[OLD SERVER]** One last look that nothing is running except its databases and Caddy:
   `docker ps --format '{{.Names}}'`.
2. **[GITHUB]** <https://github.com/mdsr5555/homiely-insights/settings/keys>: delete the
   **old** server's deploy key, the one that isn't "new server 72.62.132.57".
3. **Hostinger:** cancel or delete the old VPS (hPanel → VPS → the old server). This can't be
   undone. The final backup is safe on the new server, in Google Drive and on your PC.
4. **[PC POWERSHELL]** Forget the old server:
   ```
   ssh-keygen -R 89.116.228.177
   ```

**C6 Follow-ups (not part of the move):**
- **rclone's Google Drive notice:** rclone says its shared Google sign-in ("client_id") is being
  retired during 2026. Setting up your own takes about 20 minutes; ask Claude Code. Backups to
  Google Drive keep working until then.
- **The old orphan container:** the old server's `homiely-insights-caddy-1` goes with the old
  server.

---

## eBay

**Production's eBay connection keeps working, with nothing to do at eBay.**
- **The sign-in moves with the data.** The OAuth tokens and the v0.7.3 signing key for the fees
  API are stored in the database, sealed with `EBAY_TOKEN_KEY`. Both the database and the key
  move unchanged, and the key check in A10 and B5 opens every one of them.
- **eBay doesn't know or care which server asks.** The connection is tied to the keyset and the
  seller, not to an IP address.
- **The RuName stays as it is.** Its accept URL is the address
  `https://inventory.homiely.com/ebay/callback` (dev's: `https://dev.inventory.homiely.com/ebay/callback`),
  which doesn't change. So there's no **[EBAY PORTAL]** step.

Only if eBay ever shows "Reconnect required" after the move: **Products → eBay products →
Connect**, with the same seller. If eBay then says the redirect URL doesn't match, look at the
RuName:

**[EBAY PORTAL]** <https://developer.ebay.com/my/keys> → the production keyset → **User Tokens**
→ **Get a Token from eBay via Your Application** → your RuName (the value of `EBAY_RUNAME`, in
production's `.env` or Products → eBay setup). Check two things:
- **"Your auth accepted URL"** is `https://inventory.homiely.com/ebay/callback`.
- **The privacy policy URL** is still valid.

Then **Save**, and connect again.

**Dev's** eBay sign-in moves separately (B1 saves it, B9 puts it back), because every refresh
replaces dev's data. If B9 says `No dev eBay connection was saved`, connect on dev's
**Products → eBay products → Connect**.

## Amazon, email, Asana

Nothing changes:
- **Amazon:** the keys (the SP-API refresh token) are in `.env`, and Amazon doesn't tie them to
  a server.
- **Email:** it goes through the outside mail server in `SMTP_HOST`, logged in with
  `SMTP_USER`, so it doesn't matter which server sends it.
- **Asana:** uses its key (`ASANA_PAT`) from `.env`.

A2 showed `SMTP_HOST`. If it had been `localhost`, mail would need setting up on the new server.

---

## Rollback

**A. Before staff have used the new server** (anything in B5 to B8 goes wrong): the old server
has every piece of data, because nothing was entered anywhere since B1.

1. **[NEW SERVER]** Stop the new one, and its nightly backup (only one server may back up to
   Google Drive):
   ```
   cd /opt/homiely-insights && docker compose stop web worker
   crontab -l 2>/dev/null | grep -v 'homiely-insights/scripts/backup.sh' | crontab -
   ```
2. **[DNS]** If B7 was done: put both A records back to `89.116.228.177`, and any AAAA record
   deleted in B7.
3. **[OLD SERVER]** Start the old one again, and its nightly backup:
   ```
   cd /opt/homiely-insights && docker compose up -d
   cd /opt/homiely-dev && docker compose up -d
   crontab /root/homiely-migration/crontab-old-server.txt
   crontab -l
   curl -fsS http://127.0.0.1:8000/health; echo
   ```
   Expected: the backup line without `#`, and `{"status":"ok"}`.
4. **[PC POWERSHELL]** After 5 minutes:
   ```
   curl.exe -s -o NUL -w "%{remote_ip} %{http_code}\n" https://inventory.homiely.com/login
   ```
   Expected: `89.116.228.177 200`. Then send Claude Code what went wrong.

**B. After staff have used the new server**: their new work must go back with you. Do step 1 of
rollback A (stop the new one), then:

**[NEW SERVER]** A final backup of the new server, kept apart:

```
/opt/homiely-insights/scripts/backup.sh prod
NAME=$(find /opt/backups/prod -mindepth 1 -maxdepth 1 -type d -name '20*' -printf '%f\n' | sort | tail -n 1); echo "Backup: $NAME"
tar -cf /root/homiely-migration/back.tar -C /opt/backups/prod --transform 's,^[^/]*,SAFE-prod-back-from-new-server,' "$NAME"
```

**[PC POWERSHELL]**

```
scp -3 homiely-new:/root/homiely-migration/back.tar homiely-old:/root/homiely-migration/back.tar
```

**[OLD SERVER]** Restore it. It asks for `YES`. The old server's own last state is already safe
in `SAFE-prod-final-old-server`:

```
tar -xf /root/homiely-migration/back.tar -C /opt/backups && rm -f /root/homiely-migration/back.tar
/opt/homiely-insights/scripts/restore.sh prod /opt/backups/SAFE-prod-back-from-new-server --i-understand-prod --skip-safety-backup
cd /opt/homiely-dev && docker compose up -d
crontab /root/homiely-migration/crontab-old-server.txt
```

Expected: `Restored prod; the app is up.` Then do steps 2 (DNS back) and 4 (the check) of
rollback A.

---

## Afterwards in this repository

Once the old server is gone, Claude Code updates the guide's server sections (`docs/GUIDE.md`,
sections 5, 9 to 11) with the new address and how to log in.
