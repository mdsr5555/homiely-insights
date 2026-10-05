from datetime import UTC, datetime, timedelta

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
    for tab in ["/stock", "/products", "/shipments", "/production", "/settings"]:
        assert f'href="{tab}" aria-current=page' not in html
        page = logged_in.get(tab).text
        assert f'href="{tab}" aria-current=page' in page
        assert page.count("aria-current=page") == 1


def test_tabs_and_settings_gear(logged_in, db):
    html = logged_in.get("/stock").text
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    assert [t for t in ["Stock", "Products", "Shipments", "Production", "Settings"] if f">{t}</a>" in nav] == [
        "Stock", "Products", "Shipments", "Production"
    ]
    assert 'title="Settings" aria-label="Settings"' in html  # the gear, next to the bell
    assert 'aria-label="Sections"' in html  # compact menu for very narrow phones


def test_shipments_and_production_are_coming_soon(logged_in, as_manager, db):
    for path in ["/shipments", "/production"]:
        for client in (logged_in, as_manager):
            response = client.get(path)
            assert response.status_code == 200 and "Coming soon" in response.text


def test_overview_is_a_charts_placeholder(logged_in, db):
    html = logged_in.get("/").text
    assert "Charts coming soon" in html
    assert 'href="/stock"' in html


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
    assert "No SKUs on your Stock tab yet" in html
    assert 'href="/products"' in html


def test_stock_card_shows_stock_forecast_and_sales(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    add_sales(db, orange, per_day=3, days=100)
    tick(db, orange)

    html = logged_in.get("/stock").text
    assert f'href="/skus/{orange.id}"' in html and "Grow Bags Orange 2 Pack" in html
    assert "BPB-2P-R" not in html  # not ticked
    for label in [">Avail<", ">Resv<", ">Inbound<", ">Unfulf.<", ">Transit<", ">In prod.<", "Units sold in last"]:
        assert label in html
    assert ">1,234</div>" in html
    assert html.count(">N/A</div>") == 2
    # 3 a day for 100 days -> 180 in the next 60 days.
    assert ">180</span>" in html and "next 60 days" in html
    assert "High confidence" in html  # 100 steady days, no stockouts
    # Units sold in 7d, 30d, 3m, 6m and 1y (today has no sales yet): 18, 87, 267, 300, 300.
    for value in [18, 87, 267]:
        assert f">{value}</div>" in html
    assert html.count(">300</div>") == 2
    assert "shares stock with BPB-2P-O - Fr" in html
    assert "Total for" not in html  # no totals grid any more
    assert "9,999" not in html and "🇫🇷" not in html


def test_stock_card_flags_low_confidence(logged_in, db):
    orange, *_ = seed(db)
    add_sales(db, orange, per_day=1, days=10)
    tick(db, orange)
    assert "Low confidence" in logged_in.get("/stock").text


# ---------------------------------------------------------------- sku page


def test_sku_page(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "1,234" in html
    assert "This barcode is shared with" in html
    assert "🇫🇷" not in html


def test_sku_page_units_sold_in_last(logged_in, db):
    orange, *_ = seed(db)
    add_sales(db, orange, per_day=2, days=40)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "Units sold in last" in html and "Sales (units sold)" not in html
    # 7 days: 6 full days (today has none yet) = 12; 30 days = 58; 3 months and more = 80.
    for value in [12, 58]:
        assert f">{value}</div>" in html
    assert html.count(">80</div>") == 3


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
    assert "2.0</strong> units a day" in html
    assert "Based on 60 days of sales" in html
    assert "covers the next 30 days" in html  # 1,234 units at 2 a day


def test_sku_forecast_run_out_date(logged_in, db):
    _, _, red, *_ = seed(db)  # 7 units in stock
    add_sales(db, red, per_day=1, days=60)
    html = logged_in.get(f"/skus/{red.id}/forecast", params={"days": 30}).text
    run_out = local_today() + timedelta(days=7)
    assert "won't cover the next 30 days" in html or "won&#39;t cover the next 30 days" in html
    assert f"run out on <strong>{run_out.day} {run_out:%b %Y}</strong>" in html


def test_sku_forecast_counts_shared_stock_once(logged_in, db):
    orange, orange_fr, *_ = seed(db)
    add_sales(db, orange, per_day=2, days=60)
    add_sales(db, orange_fr, per_day=1, days=60)
    html = logged_in.get(f"/skus/{orange.id}/forecast", params={"days": 365}).text
    assert ">730</span>" in html  # this SKU's own sales: 2 a day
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
    for path in ["/products", "/stock", f"/skus/{orange.id}"]:
        html = logged_in.get(path).text
        assert 'src="https://m.media-amazon.com/images/I/orange._SL500_.jpg"' in html, path
    assert "<rect" in logged_in.get("/products").text  # placeholder for orange_fr


# ---------------------------------------------------------------- settings and logo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 200


def test_settings_has_logo_users_and_sync_but_no_forecast_form(logged_in, db):
    html = logged_in.get("/settings").text
    assert "Logo" in html and "Users" in html and "Amazon sync" in html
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
