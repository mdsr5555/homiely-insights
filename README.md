# Homiely Insights

Private stock, sales and forecast dashboard for Homiely's Amazon listings (UK for now).

**New here? Start with the [owner's guide](docs/GUIDE.md)**: what the app does, how it
works, every tab, users and roles, where things live, and a step-by-step runbook.
See [PLAN.md](PLAN.md) for the full technical plan, including the authoritative
[Master Product Catalogue architecture](PLAN.md#14-master-product-catalogue-authoritative-architecture), and [CHANGELOG.md](CHANGELOG.md) for what
changed in each version.

Everything runs in Docker: database, web app, background worker and Caddy (HTTPS).

## Settings (`.env`)

Copy `.env.example` to `.env` and fill it in. `.env` holds secrets and is never committed.

| Setting | What to put |
|---|---|
| `POSTGRES_PASSWORD` | Any long random text. On the server, keep the existing value. |
| `SP_CLIENT_ID`, `SP_CLIENT_SECRET`, `SP_REFRESH_TOKEN` | Your Amazon SP-API keys. |
| `SESSION_SECRET` | Long random text that protects login cookies. Make one with `openssl rand -hex 32`. If it changes, everyone has to log in again. |
| `APP_DOMAIN` | `insights.homiely.com` on the server; `localhost` on your own computer. |
| `TIMEZONE` | `Europe/London` |
| `ENABLED_MARKETPLACES` | `UK` for now. `UK,FR` switches France back on. Restart afterwards: `docker compose up -d`. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Your mail provider's SMTP details (Hostinger: `smtp.hostinger.com`, port `465`, your mailbox address and its password). Leave `SMTP_HOST` blank to skip email: links are then shown on screen. |
| `SMTP_FROM` | The sender, e.g. `Homiely <no-reply@homiely.com>` (must be a mailbox your SMTP login may send from). |
| `APP_BASE_URL` | `https://insights.homiely.com` (used in email links). |

## Deploying or updating on the server

Run these on the VPS, in `/opt/homiely-insights`.

**One-off, before the first HTTPS deploy:**
1. In Hostinger DNS, add an **A record**: name `inventory`, pointing to the VPS IP address.
2. Open the web ports in the firewall:
   `sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw allow 443/udp`
3. Add to `.env`: `SESSION_SECRET=` followed by the output of `openssl rand -hex 32`, and check `APP_DOMAIN=insights.homiely.com`.
4. Set up nightly backups (03:00, kept 14 days). Run `sudo crontab -e` and add:
   `0 3 * * * /opt/homiely-insights/scripts/backup.sh >> /var/log/homiely-backup.log 2>&1`

**Every update**: production runs a release tag from `main`, dev the `dev` branch. The deploy
script backs production up first and puts the previous version back if anything fails
(docs/GUIDE.md, sections 6 and 8):
```
/opt/homiely-dev/scripts/deploy.sh dev v0.4.0 --rehearse   # rehearse on a copy of production's data
/opt/homiely-insights/scripts/deploy.sh prod v0.4.0        # then production
/opt/homiely-dev/scripts/deploy.sh dev                     # dev: the latest dev branch
```
HTTPS for both is the edge proxy's job (`/opt/homiely-edge`, from `deploy/edge`).

## Everyday commands

| What | Command |
|---|---|
| Add people (normal way) | In the app: Access Management → Users → Invite |
| Create a login or reset a password from the server (first account, or if nobody can log in) | `docker compose exec web python -m scripts.create_user you@example.com --name "Your Name"` (new accounts are super admins unless you add `--role admin` or `--role inventory_manager`) |
| Change someone's role from the server | `docker compose exec web python -m scripts.set_role someone@example.com admin` (or `super_admin`, `inventory_manager`) |
| Run an inventory sync now | `docker compose exec worker python -m worker.jobs sync_inventory` |
| Fetch all listings, parents and images now (takes a few minutes) | `docker compose exec worker python -m worker.jobs sync_listings` |
| Fetch the last 3 days of sales now | `docker compose exec worker python -m worker.jobs sync_sales` |
| **Once:** load up to 5 years of sales (1-2 hours; keeps going if you close the window; the log ends with "Sales history now starts on …") | `nohup docker compose exec -T worker python -m worker.jobs backfill_sales 5 > ~/backfill.log 2>&1 &` then watch with `tail -f ~/backfill.log` (Ctrl+C stops watching, not the backfill) |
| Watch the worker's log | `docker compose logs -f worker` |
| Explain where a SKU's picture comes from (read-only) | `docker compose exec worker python -m scripts.check_sku_image SELLER-SKU` |
| Watch the edge proxy's log (HTTPS problems) | `cd /opt/homiely-edge && docker compose logs -f caddy` |
| Run the tests (they use a throwaway database, never the real one) | `docker compose build web` then `docker compose run --rm web pytest -q` (the build makes sure the latest code is tested) |
| Back up production now (database and files, also to Google Drive) | `/opt/homiely-insights/scripts/backup.sh prod` |
| Restore a backup | `scripts/restore.sh <env> <backup>` (docs/GUIDE.md, section 10) |
| Copy production's data into dev | `/opt/homiely-dev/scripts/refresh_from_prod.sh dev --fresh` |
| A one-off Amazon sync in dev (no timetable there) | `docker compose run --rm worker python -m worker.main --once` |
| Stop everything | `docker compose down` (your data is kept, even with `-v`: the volumes are external) |

## The Claude connector (Carrier claims)

Claude can work with Carrier claims through the app's MCP server at `https://<APP_DOMAIN>/mcp`
(Streamable HTTP, OAuth 2.1 sign-in a super admin allows in the app). In Claude: **Customize →
Connectors → + → Add custom connector**, paste the address, **Connect**, then **Allow** in the app.
Tools: `list_claims`, `get_claim`, `create_claim`, `add_claim_update`, `edit_claim` (no delete).
Revoke in **Settings → Claude connector**. Code in `app/support/connector/`; details in
docs/GUIDE.md (Support → The Claude connector). To try it with the MCP Inspector on dev:
`npx @modelcontextprotocol/inspector`, transport "Streamable HTTP", URL
`https://dev.insights.homiely.com/mcp`, then **Open Auth Settings → Quick OAuth Flow**.

## On your own computer

Copy `.env.dev.example` to `.env` (set `COMPOSE_PROJECT_NAME=homiely-local`, `APP_ENV=dev`,
the two passwords), then once: `docker network create homiely-edge`,
`docker volume create homiely-local_pgdata`, `docker volume create homiely-local_uploads`.
Then `docker compose up -d --build` and `docker compose run --rm web alembic upgrade head`,
and open http://localhost:8001 (the `WEB_PORT`).
