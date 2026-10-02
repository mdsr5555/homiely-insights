from datetime import UTC, datetime

from sqlalchemy import select

from app.models import InventorySnapshot, Product, Sku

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


def seed_bpb(db):
    """A product from parent B0PARENT01 with one variant (ASIN B0FPGGGX47).

    BPB-2P-O and BPB-2P-O - Fr share FNSKU B0FPGGGX47; BPB-2P-R - Fr has its own.
    The parent listing BPB-PARENT is also a SKU row, flagged as a parent.
    """
    product = Product(name="Plant Bags", slug="plant-bags", source_asin=PARENT)
    db.add(product)
    child = dict(asin="B0FPGGGX47", parent_asin=PARENT, product=product, listing_status="active")
    skus = [
        Sku(seller_sku="BPB-2P-O", fnsku="B0FPGGGX47", **child),
        Sku(seller_sku="BPB-2P-O - Fr", fnsku="B0FPGGGX47", **child),
        Sku(seller_sku="BPB-2P-R - Fr", fnsku="X002OJ4FTP", **child),
        Sku(seller_sku="BPB-PARENT", asin=PARENT, is_parent=True, listing_status="active"),
    ]
    db.add_all(skus)
    db.flush()
    orange, orange_fr, red_fr, parent = skus
    db.add_all(
        [
            # The shared pool is reported under both SKUs: 1,234 must be counted once.
            snapshot(orange, "UK", fulfillable=1234),
            snapshot(orange_fr, "UK", fulfillable=1234),
            snapshot(red_fr, "UK", fulfillable=7),
            # FR has stock, but FR isn't enabled, so it must never show.
            snapshot(orange, "FR", fulfillable=50),
            snapshot(orange_fr, "FR", fulfillable=50),
            # Parent rows must never be counted.
            snapshot(parent, "UK", fulfillable=9999),
        ]
    )
    db.commit()
    return product, skus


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


def test_overview_counts_shared_fnsku_once_uk_only_no_parents(logged_in, db):
    seed_bpb(db)
    html = logged_in.get("/").text
    assert "Plant Bags" in html
    assert "1,241" in html  # 1,234 (shared pool, once) + 7
    assert "2,475" not in html  # would mean the shared pool was double-counted
    assert "9,999" not in html and "11,240" not in html  # parent never counted
    assert "🇫🇷" not in html and "FR" not in html  # FR is disabled
    assert "1 variant" in html


def test_product_page_shows_variant_skus_but_not_parent(logged_in, db):
    seed_bpb(db)
    html = logged_in.get("/products/plant-bags").text
    assert html.count("1,241") == 2  # product total and the one variant
    for code in ["BPB-2P-O", "BPB-2P-O - Fr", "BPB-2P-R - Fr"]:
        assert code in html
    assert "BPB-PARENT" not in html
    assert "Parent ASIN B0PARENT01" in html
    assert "🇫🇷" not in html


def test_parent_sku_page_is_not_found(logged_in, db):
    _, skus = seed_bpb(db)
    assert logged_in.get(f"/skus/{skus[3].id}").status_code == 404


def test_sku_page(logged_in, db):
    _, (orange, *_rest) = seed_bpb(db)
    html = logged_in.get(f"/skus/{orange.id}").text
    assert "1,234" in html
    assert "This barcode is shared with" in html
    assert "BPB-2P-O - Fr" in html
    assert "Active" in html
    assert "🇫🇷" not in html  # FR history hidden too


def test_unknown_pages_are_friendly_404s(logged_in, db):
    response = logged_in.get("/products/does-not-exist")
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_unlinked_skus_banner(logged_in, db):
    db.add(Sku(seller_sku="NEW-1", asin="B0NEW00001"))
    db.add(Sku(seller_sku="PARENT-ONLY", asin="B0PAR", is_parent=True))
    db.commit()
    html = logged_in.get("/").text
    assert "1</strong> SKU not in a product yet" in html  # the parent isn't counted
    settings = logged_in.get("/settings").text
    assert "NEW-1" in settings
    assert "PARENT-ONLY" not in settings


def test_settings_has_no_manual_product_or_prefix_forms(logged_in, db):
    seed_bpb(db)
    html = logged_in.get("/settings").text
    assert "Add a product" not in html
    assert "prefix" not in html.lower()
    assert logged_in.post("/settings/products", data={"name": "X"}).status_code in (404, 405)


def test_edit_product(logged_in, db):
    product, _ = seed_bpb(db)
    logged_in.post(
        f"/settings/products/{product.id}",
        data={"name": "Grow Bags", "lead_time_days": 75, "safety_days": 10,
              "target_cover_days": 120, "notes": "Ships from Ningbo"},
    )
    db.expire_all()
    product = db.get(Product, product.id)
    assert (product.name, product.slug, product.lead_time_days, product.notes) == (
        "Grow Bags", "grow-bags", 75, "Ships from Ningbo"
    )
    assert product.source_asin == PARENT  # renaming keeps the Amazon link


def test_merge_product(logged_in, db):
    source, _ = seed_bpb(db)
    target = Product(name="Garden Bags", slug="garden-bags", source_asin="B0OTHER")
    db.add(target)
    db.commit()

    response = logged_in.post(
        f"/settings/products/{source.id}/merge", data={"target_id": target.id}
    )
    assert response.status_code == 200
    db.expire_all()
    assert db.get(Product, source.id).merged_into_id == target.id
    child_ids = {s.product_id for s in db.scalars(select(Sku).where(Sku.is_parent.is_(False)))}
    assert child_ids == {target.id}

    html = logged_in.get("/").text
    assert "Garden Bags" in html and "Plant Bags" not in html
    # Old links follow the merge.
    assert logged_in.get("/products/plant-bags", follow_redirects=False).headers[
        "location"
    ] == "/products/garden-bags"
    assert "Includes: Plant Bags" in logged_in.get("/settings").text


def test_cannot_merge_into_itself(logged_in, db):
    product, _ = seed_bpb(db)
    logged_in.post(f"/settings/products/{product.id}/merge", data={"target_id": product.id})
    db.expire_all()
    assert db.get(Product, product.id).merged_into_id is None
