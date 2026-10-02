from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import select

from app.models import InventorySnapshot, Product, Sku
from app.routes.settings import suggest_product

from .conftest import PASSWORD

NOW = datetime(2026, 10, 2, 12, tzinfo=UTC)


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


def seed_bpb(db, product=None):
    """BPB-2P-O and BPB-2P-O - Fr share FNSKU B0FPGGGX47; BPB-2P-R - Fr has its own."""
    skus = [
        Sku(seller_sku="BPB-2P-O", asin="B0FPGGGX47", fnsku="B0FPGGGX47", product=product),
        Sku(seller_sku="BPB-2P-O - Fr", asin="B0FPGGGX47", fnsku="B0FPGGGX47", product=product),
        Sku(seller_sku="BPB-2P-R - Fr", asin="B0FPGGGX47", fnsku="X002OJ4FTP", product=product),
    ]
    db.add_all(skus)
    db.flush()
    orange, orange_fr, red_fr = skus
    db.add_all(
        [
            # The shared pool is reported under both SKUs: 1,234 must be counted once.
            snapshot(orange, "UK", fulfillable=1234),
            snapshot(orange_fr, "UK", fulfillable=1234),
            snapshot(red_fr, "UK", fulfillable=7),
            # The API returns every SKU for FR too, all zeros here.
            snapshot(orange, "FR"),
            snapshot(orange_fr, "FR"),
            snapshot(red_fr, "FR"),
        ]
    )
    db.commit()
    return skus


def test_pages_require_login(client):
    for path in ["/", "/settings", "/products/x", "/skus/1"]:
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


def test_overview_counts_shared_fnsku_once_and_hides_empty_fr(logged_in, db):
    product = Product(name="Plant Bags", slug="plant-bags", sku_prefix="BPB")
    db.add(product)
    seed_bpb(db, product)

    html = logged_in.get("/").text
    assert "Plant Bags" in html
    assert "1,241" in html  # 1,234 (shared pool, once) + 7
    assert "2,475" not in html  # would mean the shared pool was double-counted
    assert "🇫🇷" not in html  # FR has no stock, so its row is hidden


def test_product_page_shows_variant_with_its_skus(logged_in, db):
    product = Product(name="Plant Bags", slug="plant-bags", sku_prefix="BPB")
    db.add(product)
    seed_bpb(db, product)

    html = logged_in.get("/products/plant-bags").text
    assert html.count("1,241") == 2  # product total and the one variant
    for code in ["BPB-2P-O", "BPB-2P-O - Fr", "BPB-2P-R - Fr"]:
        assert code in html
    assert "ASIN B0FPGGGX47" in html
    assert "🇫🇷" not in html


def test_sku_page_mentions_shared_barcode(logged_in, db):
    orange, orange_fr, _ = seed_bpb(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "1,234" in html
    assert "This barcode is shared with" in html
    assert "BPB-2P-O - Fr" in html


def test_unknown_pages_are_friendly_404s(logged_in, db):
    response = logged_in.get("/products/does-not-exist")
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_unassigned_banner_and_accept_suggestions(logged_in, db):
    seed_bpb(db)
    assert "not linked to a product yet" in logged_in.get("/").text

    logged_in.post(
        "/settings/products",
        data={"name": "Plant Bags", "sku_prefix": "BPB", "lead_time_days": 60,
              "safety_days": 14, "target_cover_days": 90},
    )
    assert "Accept all 1 suggestion" in logged_in.get("/settings").text

    logged_in.post("/settings/assign-suggested")
    db.expire_all()
    product = db.scalar(select(Product).where(Product.slug == "plant-bags"))
    assert {s.product_id for s in db.scalars(select(Sku))} == {product.id}
    assert "not linked to a product yet" not in logged_in.get("/").text


def test_assign_and_unassign_variant(logged_in, db):
    skus = seed_bpb(db)
    product = Product(name="Plant Bags", slug="plant-bags")
    db.add(product)
    db.commit()
    ids = [s.id for s in skus]

    logged_in.post("/settings/assign", data={"sku_ids": ids, "product_id": str(product.id)})
    db.expire_all()
    assert {s.product_id for s in db.scalars(select(Sku))} == {product.id}

    logged_in.post("/settings/assign", data={"sku_ids": ids, "product_id": ""})
    db.expire_all()
    assert {s.product_id for s in db.scalars(select(Sku))} == {None}


def test_edit_product(logged_in, db):
    product = Product(name="Plant Bags", slug="plant-bags")
    db.add(product)
    db.commit()
    logged_in.post(
        f"/settings/products/{product.id}",
        data={"name": "Grow Bags", "sku_prefix": "BPB", "lead_time_days": 75,
              "safety_days": 10, "target_cover_days": 120, "active": "true"},
    )
    db.expire_all()
    product = db.get(Product, product.id)
    assert (product.name, product.slug, product.lead_time_days) == ("Grow Bags", "grow-bags", 75)


def _p(id, prefix):
    return SimpleNamespace(id=id, sku_prefix=prefix)


def test_suggest_product_by_prefix():
    ge, gel, ge10 = _p(1, "GE"), _p(2, "GEL"), _p(3, "GE-10M")
    assert suggest_product("GE-10M-BK-N40-S1", [ge, gel]) is ge
    assert suggest_product("GEL-5L-WH", [ge, gel]) is gel
    assert suggest_product("GE-10M-BK-N40-S1 - Fr", [ge]) is ge
    assert suggest_product("GE-10M-BK-N40-S1", [ge, ge10]) is ge10  # longest prefix wins
    assert suggest_product("XYZ-1", [ge, gel]) is None
    assert suggest_product("ge-5m", [ge]) is ge  # case doesn't matter
