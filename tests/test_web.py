from datetime import UTC, datetime

from app.models import ForecastSettings, InventorySnapshot, Sku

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
    for path in ["/", "/products", "/settings", "/skus/1"]:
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
    assert '<a href="/" class="font-semibold' in html  # "Homiely" goes to the overview
    assert ">Overview</a>" not in html  # no Overview tab any more
    assert 'href="/products" aria-current=page' not in html

    html = logged_in.get("/products").text
    assert 'href="/products" aria-current=page' in html
    assert 'href="/settings" aria-current=page' not in html

    assert 'href="/settings" aria-current=page' in logged_in.get("/settings").text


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


# ---------------------------------------------------------------- overview


def test_overview_with_nothing_ticked_is_friendly(logged_in, db):
    seed(db)
    html = logged_in.get("/").text
    assert "Nothing on your overview yet" in html
    assert 'href="/products"' in html


def test_overview_shows_only_ticked_skus(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    tick(db, red)
    html = logged_in.get("/").text
    assert "BPB-2P-R" in html and "Grow Bags Red 2 Pack" in html
    assert "BPB-2P-O" not in html
    assert ">7<" in html
    assert "Total for these" not in html  # one SKU: no total


def test_overview_total_counts_shared_fnsku_once(logged_in, db):
    orange, orange_fr, red, *_ = seed(db)
    tick(db, orange, orange_fr, red)
    html = logged_in.get("/").text
    assert "Total for these 3 SKUs" in html
    assert "1,241" in html  # 1,234 (shared pool, once) + 7
    assert "2,475" not in html  # would mean double counting
    assert html.count("1,234") == 2  # each SKU card shows its own pool
    assert "shares stock with BPB-2P-O - Fr" in html
    assert "9,999" not in html and "🇫🇷" not in html


# ---------------------------------------------------------------- sku page


def test_sku_page(logged_in, db):
    orange, *_ = seed(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "1,234" in html
    assert "This barcode is shared with" in html
    assert "🇫🇷" not in html


def test_parent_sku_page_is_not_found(logged_in, db):
    *_, parent, _ = seed(db)
    assert logged_in.get(f"/skus/{parent.id}").status_code == 404


def test_old_product_pages_are_gone(logged_in, db):
    assert logged_in.get("/products/plant-bags").status_code == 404
    assert logged_in.get("/settings/products/1").status_code == 404


# ---------------------------------------------------------------- settings


def test_settings_shows_forecast_defaults_and_no_products_section(logged_in, db):
    html = logged_in.get("/settings").text
    assert 'name="lead_time_days" value="60"' in html
    assert 'name="safety_days" value="14"' in html
    assert 'name="target_cover_days" value="90"' in html
    assert 'name="history_value" value="6"' in html  # 180 days shown as 6 months
    assert '<option value="months" selected' in html
    assert "Products</h2>" not in html and "Merge" not in html
    assert "Users" in html and "Amazon sync" in html


def test_save_forecast_settings(logged_in, db):
    logged_in.post(
        "/settings/forecast",
        data={"lead_time_days": 70, "safety_days": 10, "target_cover_days": 120,
              "history_value": 9, "history_unit": "months"},
    )
    db.expire_all()
    s = db.get(ForecastSettings, 1)
    assert (s.lead_time_days, s.safety_days, s.target_cover_days, s.history_days) == (70, 10, 120, 270)

    logged_in.post(
        "/settings/forecast",
        data={"lead_time_days": 70, "safety_days": 10, "target_cover_days": 120,
              "history_value": 45, "history_unit": "days"},
    )
    db.expire_all()
    assert db.get(ForecastSettings, 1).history_days == 45
    assert 'name="history_value" value="45"' in logged_in.get("/settings").text


def test_forecast_settings_are_validated(logged_in, db):
    html = logged_in.post(
        "/settings/forecast",
        data={"lead_time_days": 60, "safety_days": 14, "target_cover_days": 90,
              "history_value": 24, "history_unit": "months"},
    ).text
    assert "must be between" in html
    db.expire_all()
    assert db.get(ForecastSettings, 1).history_days == 180  # unchanged
