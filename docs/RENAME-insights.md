# Rename: inventory.homiely.com → insights.homiely.com (done 8 December 2026)

| Before | After |
|---|---|
| inventory.homiely.com | **insights.homiely.com** |
| dev.inventory.homiely.com | **dev.insights.homiely.com** |

The owner chose to retire the old addresses rather than redirect them, since the team wasn't
using the portal that night. Their DNS records are gone, so old links (emails, Asana tasks,
bookmarks) no longer work. The eBay and Amazon connections kept working with no reconnecting,
because a return address only matters when someone connects again. Nothing in the app's
behaviour changed: the switch was server settings only.

## What was done

1. **[HOSTINGER] DNS:** A records `insights` and `dev.insights` → 72.62.132.57, TTL 300. The
   `inventory` record was removed.
2. **[AMAZON] Amazon Ads:** in the Login with Amazon security profile (Web Settings), the Allowed
   Return URLs are now `https://insights.homiely.com/amazon-ads/callback` and
   `https://dev.insights.homiely.com/amazon-ads/callback`.
3. **[SERVER] The proxy** (`/opt/homiely-edge/.env`, saved first as `.env.before-insights`):
   `PROD_DOMAIN=insights.homiely.com` and `DEV_DOMAIN=dev.insights.homiely.com`. Checked with
   `docker compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile`.
4. **[SERVER] The app's settings** (production's and dev's `.env`, each saved first as
   `.env.before-insights`): every `inventory.homiely.com` became `insights.homiely.com`. That
   changed `APP_DOMAIN`, `APP_BASE_URL` and `EBAY_REDIRECT_URI`.
   ```
   sed -i 's#inventory\.homiely\.com#insights.homiely.com#g' .env
   ```
5. **[SERVER] Restart:** `docker compose up -d --force-recreate web worker` in both app folders,
   then `docker compose up -d --force-recreate` in `/opt/homiely-edge`. Caddy obtained the two new
   certificates. `/health` answered `ok` on the new address, and the eBay deletion endpoint
   answered its challenge there.
6. **[EBAY] Accepted URLs** on the production keyset's RuNames:
   `https://insights.homiely.com/ebay/callback` (production) and
   `https://dev.insights.homiely.com/ebay/callback` (dev).
7. **[BROWSER] Checks:** log in on both addresses; on dev, Reconnect eBay and Connect Amazon Ads,
   to prove the new return addresses.

## Going back

The files saved in steps 3 and 4 put the settings back:
```
cd /opt/homiely-insights && cp .env.before-insights .env && docker compose up -d --force-recreate web worker
cd /opt/homiely-dev && cp .env.before-insights .env && docker compose up -d --force-recreate web worker
cd /opt/homiely-edge && cp .env.before-insights .env && docker compose up -d --force-recreate
```
You'd also need to add the `inventory` and `dev.inventory` DNS records again, and set the eBay
accepted URLs and the Amazon return URLs back.

## Next

The eBay keyset switch registers `https://insights.homiely.com/api/support/ebay-deletion`.
