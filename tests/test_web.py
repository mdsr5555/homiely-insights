import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.models import DailySales, InventorySnapshot, Sku
from app.services.sales import local_today

from .conftest import PASSWORD

NOW = datetime(2026, 10, 2, 12, tzinfo=UTC)
PARENT = "B0PARENT01"


def snapshot(sku, marketplace, fulfillable=0, inbound_shipped=0):
    return InventorySnapshot(
        sku_id=sku.id,
        marketplace=marketplace,
        captured_at=NOW,
        fulfillable=fulfillable,
        fc_processing=0,
        fc_transshipment=0,
        pending_customer_orders=0,
        inbound_working=0,
        inbound_shipped=inbound_shipped,
        inbound_receiving=0,
        unfulfillable=0,
    )


def seed(db):
    """Three listed children, one parent, and one FBA-only SKU (not in the UK listings).

    BPB-2P-O and BPB-2P-O - Fr share FNSKU B0FPGGGX47 (one stock pool).
    """
    child = dict(asin="B0FPGGGX47", parent_asin=PARENT)
    skus = [
        Sku(seller_sku="BPB-2P-O", fnsku="B0FPGGGX47", title="Grow Bags Orange 2 Pack",
            listing_status="active", **child),
        Sku(seller_sku="BPB-2P-O - Fr", fnsku="B0FPGGGX47", title="Sacs Orange",
            listing_status="active", **child),
        Sku(seller_sku="BPB-2P-R", fnsku="X002OJ4FTP", asin="B0RED00001", parent_asin=PARENT,
            title="Grow Bags Red 2 Pack", listing_status="inactive"),
        Sku(seller_sku="BPB-PARENT", asin=PARENT, title="Grow Bags Parent", is_parent=True,
            listing_status="active"),
        Sku(seller_sku="FBA-ONLY", asin="B0FBAONLY1", fnsku="X00FBAONLY"),
    ]
    db.add_all(skus)
    db.flush()
    orange, orange_fr, red, parent, fba_only = skus
    db.add_all(
        [
            snapshot(orange, "UK", fulfillable=1234),
            snapshot(orange_fr, "UK", fulfillable=1234),  # same pool as orange
            snapshot(red, "UK", fulfillable=7),
            snapshot(orange, "FR", fulfillable=50),  # FR is disabled: never shown
            snapshot(parent, "UK", fulfillable=9999),  # parents never shown
            snapshot(fba_only, "UK", fulfillable=5),
        ]
    )
    db.commit()
    return skus


def tick(db, *skus):
    for s in skus:
        s.show_in_overview = True
    db.commit()


# ---------------------------------------------------------------- login and nav


def test_pages_require_login(client):
    for path in ["/", "/stock", "/products", "/settings", "/skus/1", "/notifications"]:
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_wrong_password_is_rejected(client, db):
    from app.auth import hash_password
    from app.models import User

    db.add(User(email="owner@example.com", password_hash=hash_password(PASSWORD)))
    db.commit()
    response = client.post("/login", data={"email": "owner@example.com", "password": "nope"})
    assert response.status_code == 400
    assert "incorrect" in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_logout(logged_in):
    assert logged_in.get("/").status_code == 200
    logged_in.post("/logout")
    assert logged_in.get("/", follow_redirects=False).status_code == 303


def test_nav_tabs_and_active_highlight(logged_in, db):
    html = logged_in.get("/").text
    assert '<a href="/" title="Overview" aria-current=page' in html  # name/logo -> Overview
    assert 'src="/logo' not in html  # no logo uploaded: the name "Homiely" shows instead
    assert ">Overview</a>" not in html  # no Overview tab
    for tab in ["/stock", "/catalogue", "/shipments", "/orders", "/settings", "/suppliers"]:
        assert f'href="{tab}" aria-current=page' not in html
        page = logged_in.get(tab).text
        assert f'href="{tab}" aria-current=page' in page
        assert page.count("aria-current=page") == 1


def test_tabs_and_settings_gear(logged_in, db):
    html = logged_in.get("/stock").text
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    tabs = ["Stock", "Products", "Shipments", "Returns", "Orders", "Production", "Settings"]
    assert [t for t in tabs if f">{t}</a>" in nav] == ["Stock", "Products", "Shipments", "Returns", "Orders"]
    assert 'aria-label="Sections"' in html  # compact menu for very narrow phones
    # Settings and Suppliers live in the account menu, above Log out (no gear in the top bar).
    assert 'aria-label="Settings"' not in html
    menu = html.split('aria-label="Account menu"')[1].split("</details>")[0]
    assert menu.index('href="/settings"') < menu.index('href="/suppliers"') < menu.index('action="/logout"')
    # One icon set (Lucide): the gear, the factory and the log-out arrow.
    assert 'd="M12.22 2h-.44' in menu and 'd="M2 20a2 2 0 0 0 2 2h16' in menu and 'points="16 17 21 12 16 7"' in menu


def test_inventory_manager_menu_has_suppliers_but_not_settings(as_manager, db):
    menu = as_manager.get("/stock").text.split('aria-label="Account menu"')[1].split("</details>")[0]
    assert 'href="/settings"' not in menu and 'href="/suppliers"' in menu
    assert 'action="/logout"' in menu


def test_shipments_tab_and_production_moved_to_orders(logged_in, as_manager, db):
    for client in (logged_in, as_manager):
        response = client.get("/shipments")
        assert response.status_code == 200 and "No shipments yet" in response.text
        response = client.get("/production", follow_redirects=False)
        assert response.status_code == 301 and response.headers["location"] == "/orders"


def test_overview_with_nothing_ticked(logged_in, as_manager, db):
    seed(db)
    html = logged_in.get("/").text
    assert "Nothing to show yet" in html and 'href="/catalogue"' in html
    assert "An administrator chooses" in as_manager.get("/").text


def _overview_seed(db):
    orange, orange_fr, red, *_ = seed(db)
    add_sales(db, orange, per_day=3, days=100)  # 1,234 in stock: ~411 days left, green
    add_sales(db, red, per_day=1, days=60)  # 7 in stock: 7 days left, red
    tick(db, orange, red)
    return orange, red


def test_overview_health_and_action_needed(logged_in, as_manager, db):
    orange, red = _overview_seed(db)
    for client in (logged_in, as_manager):  # every role sees the Overview
        html = client.get("/").text
        health = html.split('aria-label="Stock health"')[1].split("</section>")[0]
        assert [int(n) for n in re.findall(r'text-3xl font-semibold tabular-nums mt-1">(\d+)<', health)] == [1, 0, 1]

        action = html.split("Action needed")[1].split("Sales trend")[0]
        assert f'href="/skus/{red.id}"' in action and f'href="/skus/{orange.id}"' not in action
        assert ">7</strong> days left" in action
        assert "runs out" not in action and "order by" not in action  # dates are on the SKU page
        assert "Suggested order: <strong class=\"tabular-nums\">143</strong> units" in action  # 150 - 7


def test_overview_sales_trend_movers_and_best_sellers(logged_in, db):
    orange, red = _overview_seed(db)
    html = logged_in.get("/", params={"metric": "units"}).text  # the chart opens on £; units here
    assert 'id="sales-trend"' in html and "Chart.js" in html
    values = json.loads(re.search(r"data: (\[[\d, ]*\])", html).group(1))
    assert len(values) == 30  # 30 days by default, one point a day
    assert values[-1] == 0 and values[-2] == 4  # today none yet; yesterday 3 + 1

    best = html.split("Best sellers")[1]
    assert best.index("BPB-2P-O") < best.index("BPB-2P-R")  # 87 vs 29 units
    assert ">87</span>" in best

    movers = html.split("Amazon UK top movers")[1].split("eBay top movers")[0]
    assert "Falling" in movers  # 87 vs 90, and 29 vs 30
    assert "-3%" in movers


# ---------------------------------------------------------------- products tab


def test_products_lists_listed_children_only(logged_in, db):
    seed(db)
    html = logged_in.get("/products").text
    for code in ["BPB-2P-O", "BPB-2P-O - Fr", "BPB-2P-R"]:
        assert code in html
    assert "BPB-PARENT" not in html and "Grow Bags Parent" not in html  # parent
    assert "FBA-ONLY" not in html  # not in the UK listings
    assert "Grow Bags Orange 2 Pack" in html  # title sub-line
    assert "Inactive" in html  # BPB-2P-R is marked
    assert "UK available <strong" in html and "1,234" in html
    assert "FR" not in html.replace("- Fr", "")  # FR disabled
    assert "3 SKUs" in html


def test_products_search_and_ticked_filter(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get("/products", params={"q": "red 2"}).text
    assert "BPB-2P-R" in html and "BPB-2P-O" not in html  # matches the title
    html = logged_in.get("/products", params={"q": "bpb-2p-o"}).text
    assert "BPB-2P-O" in html and "BPB-2P-R" not in html  # matches the SKU
    assert "No SKUs match" in logged_in.get("/products", params={"q": "zzz"}).text
    # "%" and "_" are searched literally, not as wildcards.
    response = logged_in.get("/products", params={"q": "100%"})
    assert response.status_code == 200 and "No SKUs match" in response.text

    tick(db, orange)
    html = logged_in.get("/products", params={"ticked": "true"}).text
    assert "BPB-2P-O" in html and "BPB-2P-R" not in html and "1 SKU" in html


def test_show_in_overview_checkbox_saves_immediately(logged_in, db):
    orange, *_ = seed(db)
    headers = {"HX-Request": "true"}
    response = logged_in.post(
        f"/skus/{orange.id}/show-in-overview", data={"show": "true"}, headers=headers
    )
    assert response.status_code == 204
    db.expire_all()
    assert db.get(Sku, orange.id).show_in_overview is True

    # An unticked checkbox sends no value at all.
    assert logged_in.post(f"/skus/{orange.id}/show-in-overview", headers=headers).status_code == 204
    db.expire_all()
    assert db.get(Sku, orange.id).show_in_overview is False


def test_checkbox_cannot_tick_a_parent(logged_in, db):
    *_, parent, _ = seed(db)
    assert logged_in.post(f"/skus/{parent.id}/show-in-overview", data={"show": "true"}).status_code == 404


def test_checkbox_when_logged_out_tells_htmx_to_go_to_login(client, db):
    orange, *_ = seed(db)
    response = client.post(
        f"/skus/{orange.id}/show-in-overview", data={"show": "true"}, headers={"HX-Request": "true"}
    )
    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == "/login"
    db.expire_all()
    assert db.get(Sku, orange.id).show_in_overview is False


# ---------------------------------------------------------------- stock tab


def add_sales(db, sku, per_day, days):
    """`per_day` units on each of the last `days` days (not today)."""
    today = local_today()
    for n in range(1, days + 1):
        db.add(DailySales(sku_id=sku.id, marketplace="UK", date=today - timedelta(days=n),
                          units=per_day, orders=per_day, revenue=0, currency="GBP"))
    db.commit()


def test_stock_tab_with_nothing_ticked_is_friendly(logged_in, db):
    seed(db)
    html = logged_in.get("/stock").text
    assert "No products on your Stock tab yet" in html
    assert 'href="/catalogue"' in html


def test_stock_card_shows_stock_forecast_and_sales(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    add_sales(db, orange, per_day=3, days=100)
    tick(db, orange)

    html = logged_in.get("/stock?view=unmapped").text
    assert f'href="/skus/{orange.id}"' in html and "Grow Bags Orange 2 Pack" in html
    assert "BPB-2P-R" in html  # all unmapped inventory remains available for review
    labels = re.findall(r'uppercase text-slate-500 leading-tight">([^<]+)<', html)
    assert labels[:7] == ["Avail", "Resv", "Inbound", "Unfulf.", "Storage", "Transit", "Production"]
    assert "In prod." not in html and "Units sold in last" not in html
    assert ">1,234</div>" in html
    assert ">N/A</div>" not in html  # Storage, Transit and Production are real figures now
    assert f'href="/shipments?sku_id={orange.id}&amp;open=1"' in html  # Transit lists the shipments
    # Production: units on open orders (none yet), linking to them.
    assert f'href="/orders?sku_id={orange.id}&amp;open=1"' in html
    # 3 a day for 100 days -> 270 in the next 90 days.
    assert "Forecast (90 days)" in html and ">270</span>" in html
    # Status: 1,234 in stock at 3 a day (BPB-2P-O - Fr shares the stock but has no sales).
    assert 'aria-label="Healthy"' in html and ">411</strong> days left" not in html  # just the dot on cards
    # 100 steady days, no stockouts, but under a year of history: no seasons to compare yet.
    assert "Medium confidence" in html and "High confidence" not in html
    # Units sold in 7d, 30d, 3m, 6m and 1y (today has no sales yet): 18, 87, 267, 300, 300.
    for value in [18, 87, 267]:
        assert f">{value}</td>" in html
    assert html.count(">300</td>") == 2
    assert "shares stock with BPB-2P-O - Fr" in html
    assert "Total for" not in html  # no totals grid any more
    assert "9,999" not in html and "🇫🇷" not in html


def test_stock_search_and_sort(logged_in, db):
    orange, red = _overview_seed(db)  # red: 7 days left, 29 sold in 30 days; orange: 411 days, 87
    low = logged_in.get("/stock?view=unmapped").text
    assert low.index(f'href="/skus/{red.id}"') < low.index(f'href="/skus/{orange.id}"')
    assert 'aria-label="Order now"' in low
    best = logged_in.get("/stock", params={"view":"unmapped", "sort": "best"}).text
    assert best.index(f'href="/skus/{orange.id}"') < best.index(f'href="/skus/{red.id}"')
    assert '<option value="best" selected>' in best

    found = logged_in.get("/stock", params={"view":"unmapped", "q": "red 2"}).text
    assert f'href="/skus/{red.id}"' in found and f'href="/skus/{orange.id}"' not in found
    nothing = logged_in.get("/stock", params={"view":"unmapped", "q": "zzz"}).text
    assert "No SKUs match" in nothing and "No SKUs on your Stock tab yet" not in nothing
    assert logged_in.get("/stock", params={"view":"unmapped", "sort": "nonsense"}).status_code == 200


def test_stock_card_flags_low_confidence(logged_in, db):
    orange, *_ = seed(db)
    add_sales(db, orange, per_day=1, days=10)
    tick(db, orange)
    assert "Low confidence" in logged_in.get("/stock?view=unmapped").text


# ---------------------------------------------------------------- sku page


def test_sku_page(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "1,234" in html
    assert "This barcode is shared with" in html
    assert "🇫🇷" not in html


def test_sku_page_status_gtin_and_no_history(logged_in, db):
    orange, _, red, *_ = seed(db)
    red.gtin, red.gtin_type = "5012345678900", "EAN"
    db.commit()
    add_sales(db, red, per_day=1, days=60)
    html = logged_in.get(f"/skus/{red.id}").text
    assert ">EAN</dt>" in html and "5012345678900" in html
    assert "Stock status" in html and 'aria-label="Order now"' in html
    assert ">143</dd>" in html  # suggested order
    assert "Recent stock updates" not in html

    html = logged_in.get(f"/skus/{orange.id}").text
    assert ">GTIN</dt>" in html  # no barcode yet: labelled GTIN, shown as –
    assert "No recent sales" in html


def test_sku_page_units_sold_in_last(logged_in, db):
    orange, *_ = seed(db)
    add_sales(db, orange, per_day=2, days=40)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert ">Amazon UK</th>" in html and ">eBay</th>" in html and ">TikTok Shop</th>" in html
    # 7 days: 6 full days (today has none yet) = 12; 30 days = 58; 3 months and more = 80.
    for value in [12, 58]:
        assert f">{value}</td>" in html
    assert html.count(">80</td>") == 3


def test_parent_sku_page_is_not_found(logged_in, db):
    *_, parent, _ = seed(db)
    assert logged_in.get(f"/skus/{parent.id}").status_code == 404


def test_old_product_pages_are_gone(logged_in, db):
    assert logged_in.get("/products/plant-bags").status_code == 404
    assert logged_in.get("/settings/products/1").status_code == 404



# ---------------------------------------------------------------- sku forecast


def test_sku_forecast_via_htmx(logged_in, db):
    orange, *_ = seed(db)
    add_sales(db, orange, per_day=2, days=60)
    html = logged_in.get(f"/skus/{orange.id}/forecast", params={"days": 30}).text
    assert "<html" not in html  # just the result, for htmx to swap in
    assert ">60</span>" in html and "next 30 days" in html
    assert "Base rate" in html and "2.0/day" in html and "× 1.00" in html
    assert "2.0 a day × 1.00 × 30 days = 60 units." in html
    assert "less than a year of sales history" in html  # no seasonal adjustment yet
    assert "uses 60 days of sales" in html
    assert "covers the next 30 days" in html  # 1,234 units at 2 a day


def test_sku_forecast_run_out_date(logged_in, db):
    _, _, red, *_ = seed(db)  # 7 units in stock
    add_sales(db, red, per_day=1, days=60)
    html = logged_in.get(f"/skus/{red.id}/forecast", params={"days": 30}).text
    run_out = local_today() + timedelta(days=7)
    assert "won't cover the next 30 days" in html or "won&#39;t cover the next 30 days" in html
    assert f"run out on <strong>{run_out:%d/%m/%Y}</strong>" in html  # DD/MM/YYYY


def test_sku_forecast_counts_shared_stock_once(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    add_sales(db, orange, per_day=2, days=60)
    add_sales(db, orange_fr, per_day=1, days=60)
    html = logged_in.get(f"/skus/{orange.id}/forecast", params={"days": 365}).text
    assert ">1,095</span>" in html  # no master product: the SKUs sharing its barcode together, 3 a day
    # One stock pool of 1,234 sold by both SKUs at 3 a day: lasts about 411 days.
    assert "shared with BPB-2P-O - Fr" in html and "3.0 units a day together" in html
    assert "covers the next 1 year" in html


def test_sku_forecast_without_history(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get(f"/skus/{orange.id}/forecast", params={"days": 7}).text
    assert "no sales history" in html and "Low confidence" in html


def test_sku_forecast_rejects_unknown_periods(logged_in, db):
    orange, *_ = seed(db)
    assert logged_in.get(f"/skus/{orange.id}/forecast", params={"days": 45}).status_code == 400


def test_sku_page_has_forecast_form_and_works_without_javascript(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert f'hx-get="/skus/{orange.id}/forecast"' in html
    for label in ["7 days", "30 days", "3 months", "6 months", "1 year"]:
        assert f">{label}</option>" in html
    assert "See forecast" in html
    assert "units expected to sell" not in html  # nothing until asked
    html = logged_in.get(f"/skus/{orange.id}", params={"days": 365}).text
    assert "units expected to sell in the next 1 year" in html


# ---------------------------------------------------------------- images


def test_images_with_placeholder_fallback(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    orange.image_url = "https://m.media-amazon.com/images/I/orange._SL500_.jpg"
    tick(db, orange, orange_fr)
    for path in ["/products", "/stock?view=unmapped", f"/skus/{orange.id}"]:
        html = logged_in.get(path).text
        assert 'src="https://m.media-amazon.com/images/I/orange._SL500_.jpg"' in html, path
    assert "<rect" in logged_in.get("/products").text  # placeholder for orange_fr


# ---------------------------------------------------------------- settings and logo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 200


def test_settings_has_logo_but_no_sync_users_or_forecast_form(logged_in, db):
    html = logged_in.get("/settings").text  # the syncs are on Connected accounts now
    assert "Logo" in html and 'data-job=' not in html and 'action="/access/users/invite"' not in html
    assert 'name="lead_time_days"' not in html and "Forecast settings" not in html


def test_upload_show_and_remove_logo(logged_in, db):
    html = logged_in.post("/settings/logo", files={"logo": ("brand.png", PNG, "image/png")}).text
    assert "Logo updated." in html  # shown once, on the page the upload returns to
    assert html.count('src="/logo?v=') == 2  # in the top bar and the preview
    assert 'alt="Homiely"' in html

    response = logged_in.get("/logo")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG

    # Replacing with a WebP removes the old PNG.
    logged_in.post("/settings/logo", files={"logo": ("brand.webp", WEBP, "image/webp")})
    assert logged_in.get("/logo").headers["content-type"] == "image/webp"

    logged_in.post("/settings/logo/remove")
    assert logged_in.get("/logo").status_code == 404
    assert 'src="/logo' not in logged_in.get("/").text


def test_logo_must_be_png_jpg_or_webp_under_2mb(logged_in, db):
    too_big = PNG + b"\x00" * (2 * 1024 * 1024)
    for name, data, error in [
        ("big.png", too_big, "2 MB or smaller"),
        ("anim.gif", b"GIF89a" + b"\x00" * 50, "PNG, JPG or WebP"),
        ("fake.png", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "PNG, JPG or WebP"),
        ("logo.txt", PNG, "PNG, JPG or WebP"),
    ]:
        html = logged_in.post("/settings/logo", files={"logo": (name, data, "image/png")}).text
        assert error in html, name
    assert logged_in.get("/logo").status_code == 404


def test_jpeg_extension_is_accepted(logged_in, db):
    jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 100
    logged_in.post("/settings/logo", files={"logo": ("brand.JPEG", jpg, "image/jpeg")})
    assert logged_in.get("/logo").headers["content-type"] == "image/jpeg"


def test_logo_settings_need_login(client, db):
    response = client.post(
        "/settings/logo", files={"logo": ("brand.png", PNG, "image/png")}, follow_redirects=False
    )
    assert response.status_code == 303 and response.headers["location"] == "/login"


# ---------------------------------------------------------------- sales trend controls


def _trend(client, **params):
    html = client.get("/overview/trend", params=params).text
    values = json.loads(re.search(r"data: (\[[\d., ]*\])", html).group(1))
    return html, values


def test_trend_defaults_and_controls(logged_in, db):
    orange, red = _overview_seed(db)
    html = logged_in.get("/").text
    trend = html.split('<section id="trend"')[1].split("</section>")[0]
    for control in ['name="metric"', 'name="period"', 'name="product"', 'hx-get="/overview/trend"']:
        assert control in trend
    assert '<option value="sales" selected>' in trend  # Sales (£) by default
    assert '<option value="30" selected>' in trend
    assert '<option value="all" selected>All products</option>' in trend
    # Products: every SKU on the Stock tab, by SKU.
    assert trend.index(f'<option value="{orange.id}"') < trend.index(f'<option value="{red.id}"')
    # Units sold: total next to the title, 30 days = 29 full days of 3 + 1 (today has none yet).
    html = logged_in.get("/", params={"metric": "units"}).text
    assert ">116 units</span>" in html.split('<section id="trend"')[1].split("</section>")[0]


def test_trend_partial_period_product_and_weekly_points(logged_in, db):
    orange, red = _overview_seed(db)
    html, values = _trend(logged_in, period=7, metric="units")
    assert "<html" not in html and len(values) == 7 and ">24 units<" in html  # 6 days x 4

    html, values = _trend(logged_in, period=90, product=red.id, metric="units")
    assert len(values) == 90 and sum(values) == 60 and ">60 units<" in html  # red only
    assert "last 3 months, BPB-2P-R." in html  # the chosen SKU is named in the caption

    html, values = _trend(logged_in, period=365, metric="units")
    assert len(values) == 53  # weekly points: 52 full weeks + 1 short one
    assert sum(values) == 300 + 60 and "per week" in html

    html, values = _trend(logged_in, period=180, metric="units")
    assert len(values) == 26 and "per week" in html  # 25 full weeks + 1 short one


def test_trend_sales_in_pounds_with_vat_note(logged_in, db):
    orange, red = _overview_seed(db)
    today = local_today()
    for n, revenue in [(1, "19.99"), (2, "1000.01")]:
        row = db.scalar(select(DailySales).where(DailySales.sku_id == orange.id, DailySales.date == today - timedelta(days=n)))
        row.revenue = Decimal(revenue)
    db.commit()
    html, values = _trend(logged_in, metric="sales", period=7)
    assert ">£1,020</span>" in html  # £1,020.00, shown without pence
    assert "including VAT" in html
    assert values[-2] == 19.99 and values[-3] == 1000.01


def test_trend_ignores_unknown_choices(logged_in, db):
    _overview_seed(db)
    html, values = _trend(logged_in, metric="profit", period=45, product="999999")
    assert len(values) == 30 and '<option value="all" selected>' in html
    assert '<option value="sales" selected>' in html  # back to the default


def test_trend_without_javascript(logged_in, db):
    orange, _ = _overview_seed(db)
    html = logged_in.get("/", params={"period": 7, "product": orange.id}).text
    assert '<option value="7" selected>' in html and f'<option value="{orange.id}" selected>' in html


def test_units_sold_table_shows_other_channels_in_grey(logged_in, db):
    orange, *_ = seed(db)
    tick(db, orange)
    add_sales(db, orange, per_day=2, days=10)
    db.add(DailySales(sku_id=orange.id, channel="tiktok", marketplace="UK", date=local_today(),
                      units=5, orders=5, revenue=0, currency="GBP"))
    db.commit()
    html = logged_in.get("/stock?view=unmapped").text
    table = html.split("Units sold per sales channel")[1].split("</table>")[0]
    assert re.search(r'text-slate-400" data-units-row="ebay">\s*<th scope="row" class="[^"]*font-normal">eBay', table)
    tiktok = table.split(">TikTok Shop</th>")[1].split("</tr>")[0]
    assert 'colspan="5"' in tiktok and 'Not configured yet' in tiktok
    assert db.scalar(select(DailySales.units).where(DailySales.channel=='tiktok'))==5



def test_trend_bar_for_daily_line_for_weekly(logged_in, db):
    _overview_seed(db)
    html, _ = _trend(logged_in, period=90)
    assert "const weekly = false;" in html and 'weekly ? "line" : "bar"' in html
    html, _ = _trend(logged_in, period=180)
    assert "const weekly = true;" in html and "tension: 0," in html
    # Fixed-height box (plain CSS) and the old chart destroyed before drawing a new one.
    assert 'class="chart-box"' in html and "homielyTrendChart.destroy()" in html
    assert "beginAtZero: true, min: 0" in html and "autoSkip: true" in html


def test_trend_product_picker_has_pictures_titles_and_search(logged_in, db):
    orange, red = _overview_seed(db)
    orange.image_url = "https://m.media-amazon.com/images/I/orange._SL500_.jpg"
    db.commit()
    html, _ = _trend(logged_in, product=orange.id)
    picker = html.split("data-picker>")[1].split("<noscript>")[0]
    assert 'role="listbox"' in picker and "data-picker-search" in picker and 'aria-haspopup="listbox"' in picker
    opts = re.findall(r'<li role="option" data-value="(\w+)"', picker)
    assert opts == ["all", str(orange.id), str(red.id)]  # All products first, then by SKU
    assert "Grow Bags Red 2 Pack" in picker  # the title as a sub-line
    assert 'src="https://m.media-amazon.com/images/I/orange._SL500_.jpg"' in picker
    assert 'aria-selected="true"' in picker.split(f'data-value="{orange.id}"')[1].split("</li>")[0]
    # The chosen SKU shows on the closed picker button.
    current = picker.split("data-picker-current")[1].split("</button>")[0]
    assert "BPB-2P-O" in current and "orange._SL500_.jpg" in current
    # The shared script (app/static/picker.js) runs it.
    assert "homielyPicker.initAll" in html
    assert logged_in.get("/static/picker.js").status_code == 200


def test_overview_lists_have_thumbnails(logged_in, db):
    orange, red = _overview_seed(db)
    red.image_url = "https://m.media-amazon.com/images/I/red.jpg"
    db.commit()
    html = logged_in.get("/").text
    for section, end in [("Action needed", "Sales trend"), ("Amazon UK top movers", "eBay top movers"), ("Best sellers", "</main>")]:
        part = html.split(section)[1].split(end)[0]
        assert 'w-8 h-8' in part, section
    assert 'src="https://m.media-amazon.com/images/I/red.jpg"' in html.split("Action needed")[1].split("Sales trend")[0]


def test_seven_tabs_fold_into_the_menu_on_phones_and_tablets(logged_in, db):
    """With Support, a super admin has seven tabs: they don't fit one row on a phone (they overlapped),
    so they show from large screens; smaller ones get the compact menu."""
    html = logged_in.get("/stock").text
    nav = html.split('aria-label="Main"')[1].split(">")[0]
    assert "lg:flex" in nav and "min-[420px]:flex" not in nav
    assert 'class="relative lg:hidden' in html


def test_overview_follows_the_master_products_show_in_stock(db):
    from app.models import ProductVariant
    from app.services.skus import listed_skus
    orange, *_ = seed(db)
    shown = [s.id for s in listed_skus(db, only_ticked=True)]
    hidden_product = ProductVariant(master_sku="HIDE-ME", name="Hidden", identifier_reason="Missing", show_in_stock=False)
    db.add(hidden_product)
    db.flush()
    orange.show_in_overview = True
    orange.master_variant_id = hidden_product.id  # the product is unticked: not shown, whatever the SKU's own tick
    db.commit()
    assert orange.id not in [s.id for s in listed_skus(db, only_ticked=True)]
    hidden_product.show_in_stock = True
    db.commit()
    assert orange.id in [s.id for s in listed_skus(db, only_ticked=True)]
    assert set(shown) - {orange.id} <= {s.id for s in listed_skus(db, only_ticked=True)}
