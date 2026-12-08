# Rename: inventory.homiely.com → insights.homiely.com

| Now | After | The old address |
|---|---|---|
| inventory.homiely.com | **insights.homiely.com** | redirects to the same page on the new one |
| dev.inventory.homiely.com | **dev.insights.homiely.com** | redirects too |

Old links keep working: emails, Asana tasks and bookmarks. Everyone logs in once on the new
address, because browsers keep logins per address. The eBay and Amazon connections keep working
with no reconnecting: the return address only matters when someone connects again.

Nothing in the app's behaviour changes, so no release is needed. The server's settings and the
edge proxy do the switch. Downtime is a few seconds while the proxy restarts, twice.

Labels: **[HOSTINGER]**, **[AMAZON]**, **[EBAY]**, **[SERVER]** (SSH, as root), **[PC
POWERSHELL]**, **[BROWSER]**. Stop at any STOP condition and send the output.

## Step 0: dev has the new proxy files

Claude Code has pushed the new proxy files to `dev`. Put them on the server:

**0.1 [SERVER]**
```
/opt/homiely-dev/scripts/deploy.sh dev 2>&1 | tail -1
ls /opt/homiely-dev/deploy/edge/sites/redirects.caddy
```
Expected: `Deployed dev to dev …` and the file name.

## Step 1: the DNS records [HOSTINGER]

1. Go to hPanel → **Domains** → **homiely.com** → **DNS / Nameservers** → **DNS records**.
2. Find the existing record named **`inventory`**. Note its **type** (A or CNAME) and **points
   to** value. Don't change or delete it: the redirect needs it.
3. Add a record: the same type, name **`insights`**, the same points-to value, TTL **300**.
4. Add a record: the same type, name **`dev.insights`**, the same points-to value, TTL **300**.
5. If there is an **AAAA** record for `inventory`, add the same for `insights` and
   `dev.insights`.

**1.6 [SERVER]** A few minutes later:
```
dig +short insights.homiely.com; dig +short dev.insights.homiely.com; dig +short inventory.homiely.com
```
Expected: all three lines show **72.62.132.57**. If the new ones are empty, wait 10 minutes and
try again. Don't go on until they show it.

## Step 2: the new return addresses (keep the old ones for now)

**2.1 [AMAZON]** Amazon Ads (Login with Amazon):
1. Go to <https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html> and open
   the security profile you made for Amazon Ads.
2. Open **Web Settings** → **Edit** → **Allowed Return URLs**. Keep the two `inventory` ones and
   add:
   - `https://insights.homiely.com/amazon-ads/callback`
   - `https://dev.insights.homiely.com/amazon-ads/callback`
3. Click **Save**.

**2.2 [EBAY]** Not yet: the eBay accepted URL changes in step 4, at the moment of the switch.

## Step 3: the proxy answers on both addresses

**3.1 [SERVER]** Save the proxy's settings, then serve the new addresses as well:
```
cd /opt/homiely-edge
cp .env .env.before-insights
cat .env
```
Expected: `PROD_DOMAIN=inventory.homiely.com` and `DEV_DOMAIN=dev.inventory.homiely.com`.
STOP and send it if it's anything else.

```
cd /opt/homiely-edge
sed -i -E 's#^PROD_DOMAIN=.*#PROD_DOMAIN=insights.homiely.com, inventory.homiely.com#; s#^DEV_DOMAIN=.*#DEV_DOMAIN=dev.insights.homiely.com, dev.inventory.homiely.com#' .env
cat .env
docker compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile 2>&1 | tail -1
```
Expected: the two lines with both addresses each, then `Valid configuration`.

STOP if it isn't valid. Put the old settings back with `cp .env.before-insights .env`; nothing
else changed.

```
cd /opt/homiely-edge
docker compose up -d --force-recreate
sleep 30
docker compose logs --since 2m caddy | grep -iE "certificate obtained|error" | tail -6
curl -fsS https://insights.homiely.com/health; echo
curl -fsS https://inventory.homiely.com/health; echo
```
Expected: `certificate obtained successfully` for `insights.homiely.com` and
`dev.insights.homiely.com`, then `{"status":"ok"}` twice.

If the new one fails with a certificate error, wait 2 minutes and run the two `curl` lines again.
STOP if it still fails. Put the old settings back with `cp .env.before-insights .env && docker
compose up -d --force-recreate`.

## Step 4: the switch

Do this away from the hour (the sales syncs run on the hour).

**4.1 [SERVER]** The app's address, production then dev. Save the settings first, then check
what will change:
```
cd /opt/homiely-insights && cp .env .env.before-insights && grep -n "inventory\.homiely" .env
cd /opt/homiely-dev && cp .env .env.before-insights && grep -n "inventory\.homiely" .env
```
Expected: the lines for `APP_DOMAIN`, `APP_BASE_URL` and `EBAY_REDIRECT_URI`. Possibly comments
too. Send them to Claude Code if there is any other line.

```
cd /opt/homiely-insights && sed -i 's#inventory\.homiely\.com#insights.homiely.com#g' .env && grep -nE "^(APP_DOMAIN|APP_BASE_URL|EBAY_REDIRECT_URI)=" .env
docker compose up -d --force-recreate web worker
cd /opt/homiely-dev && sed -i 's#inventory\.homiely\.com#insights.homiely.com#g' .env && grep -nE "^(APP_DOMAIN|APP_BASE_URL|EBAY_REDIRECT_URI)=" .env
docker compose up -d --force-recreate web worker
```
Expected: production's lines say `insights.homiely.com`, and dev's say `dev.insights.homiely.com`.

**4.2 [SERVER]** The old addresses become redirects:
```
cd /opt/homiely-edge
cp /opt/homiely-dev/deploy/edge/sites/redirects.caddy sites/
sed -i -E 's#^PROD_DOMAIN=.*#PROD_DOMAIN=insights.homiely.com#; s#^DEV_DOMAIN=.*#DEV_DOMAIN=dev.insights.homiely.com#' .env
printf 'OLD_PROD_DOMAIN=inventory.homiely.com\nOLD_DEV_DOMAIN=dev.inventory.homiely.com\n' >> .env
cat .env
docker compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile 2>&1 | tail -1
```
Expected: four lines (`PROD_DOMAIN=insights…`, `DEV_DOMAIN=dev.insights…`,
`OLD_PROD_DOMAIN=inventory…`, `OLD_DEV_DOMAIN=dev.inventory…`), then `Valid configuration`.

STOP if it isn't valid. Put the both-addresses settings back:
`sed -i '/^OLD_/d' .env && rm sites/redirects.caddy`, and set the two lines as in 3.1.

```
cd /opt/homiely-edge
docker compose up -d --force-recreate
sleep 15
curl -sI https://inventory.homiely.com/orders | grep -iE "^HTTP|^location"
curl -sI https://dev.inventory.homiely.com/ | grep -iE "^HTTP|^location"
curl -fsS https://insights.homiely.com/health; echo
curl -sS "https://insights.homiely.com/api/support/ebay-deletion?challenge_code=rename-check"; echo
```
Expected:
- `HTTP/2 308` with `location: https://insights.homiely.com/orders`;
- `HTTP/2 308` with `location: https://dev.insights.homiely.com/`;
- `{"status":"ok"}`;
- `{"challengeResponse":"…"}`, which means the deletion endpoint works on the new address.

**4.3 [EBAY]** The eBay accepted URL:
1. Go to <https://developer.ebay.com/my/auth/?env=production&index=0> (Application Keys →
   **User Tokens** on your production keyset).
2. Under **Get a Token from eBay via Your Application**, find your RuName(s).
3. Production's RuName: set **Your auth accepted URL** to
   `https://insights.homiely.com/ebay/callback` and click **Save**. If it has a declined URL or
   privacy policy URL on `inventory.homiely.com`, change those to `insights.homiely.com` too.
4. Dev's RuName: set **Your auth accepted URL** to
   `https://dev.insights.homiely.com/ebay/callback` and click **Save**.

## Step 5: checks

**5.1 [BROWSER]**
1. Open <https://inventory.homiely.com>. It should end up on **insights.homiely.com**. Log in.
2. Open an order and a shipment, and Support → eBay.
3. Open <https://dev.insights.homiely.com> (the browser password, then the app's login).
4. On dev, open Products → eBay products → eBay connection → **Reconnect** and go through eBay.
   It should come back to dev.insights and say Connected. That proves the new eBay return works.
5. On dev, open Reports → Amazon → Advertising and click **Disconnect**, then **Connect**. Choose
   the UK and FR profiles and click **Save profiles**. That proves the new Amazon Ads return
   works.

**5.2 [SERVER]** The syncs still run:
```
cd /opt/homiely-insights && docker compose logs --since 20m worker | grep -E "Worker started|finished|failed" | tail -8
```
Expected: `Worker started` and `finished` lines, with no `failed`.

**5.3 Tell your team** the new address: <https://insights.homiely.com>. The old one keeps
working.

## Afterwards

- Keep the `inventory` DNS records for good: they carry the redirects.
- A week or so later, in the Amazon console, you can remove the two `inventory` return URLs.
- Next: the eBay keyset switch registers `https://insights.homiely.com/api/support/ebay-deletion`.

## Going back

Each step can be undone with the files saved before it:
```
cd /opt/homiely-insights && cp .env.before-insights .env && docker compose up -d --force-recreate web worker
cd /opt/homiely-dev && cp .env.before-insights .env && docker compose up -d --force-recreate web worker
cd /opt/homiely-edge && cp .env.before-insights .env && rm -f sites/redirects.caddy && docker compose up -d --force-recreate
```
Then set the eBay accepted URLs back to `inventory`.
