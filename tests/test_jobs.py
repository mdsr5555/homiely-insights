from sqlalchemy import select

from app.models import InventorySnapshot, Product, Sku
from app.services import amazon
from worker import jobs

UK_ID = "A1F83G8C2ARO7P"

LISTINGS = [
    {"seller_sku": "BPB-2P-O", "asin": "B0CHILD001", "title": "Grow Bags Orange", "status": "active"},
    {"seller_sku": "BPB-2P-R", "asin": "B0CHILD002", "title": "Grow Bags Red", "status": "inactive"},
    {"seller_sku": "BPB-PARENT", "asin": "B0PARENT01", "title": "Grow Bags", "status": "inactive"},
    {"seller_sku": "MAT-1", "asin": "B0LONE0001", "title": "Doormat", "status": "active"},
]


def _item(asin, title, parents=(), children=()):
    return {
        "asin": asin,
        "summaries": [{"marketplaceId": UK_ID, "itemName": title}],
        "relationships": [
            {
                "marketplaceId": UK_ID,
                "relationships": [{"parentAsins": list(parents), "childAsins": list(children)}],
            }
        ],
    }


CATALOG = {
    "B0CHILD001": _item("B0CHILD001", "Grow Bags Orange", parents=["B0PARENT01"]),
    "B0CHILD002": _item("B0CHILD002", "Grow Bags Red", parents=["B0PARENT01"]),
    "B0PARENT01": _item("B0PARENT01", "Homiely Grow Bags", children=["B0CHILD001", "B0CHILD002"]),
    "B0LONE0001": _item("B0LONE0001", "Homiely Doormat"),
}


def _fake_amazon(monkeypatch, calls):
    def fetch_listings_report(marketplace):
        calls.append(("listings", marketplace))
        return "report text"

    def fetch_catalog_items(asins, marketplace):
        calls.append(("catalog", marketplace, tuple(asins)))
        return [CATALOG[a] for a in asins if a in CATALOG]

    def iter_inventory_summaries(marketplace):
        calls.append(("inventory", marketplace))
        yield {
            "sellerSku": "BPB-2P-O - Fr",
            "asin": "B0CHILD001",
            "fnSku": "X00SHARED",
            "inventoryDetails": {"fulfillableQuantity": 12},
        }

    monkeypatch.setattr(amazon, "fetch_listings_report", fetch_listings_report)
    monkeypatch.setattr(amazon, "parse_listings", lambda text: [dict(r) for r in LISTINGS])
    monkeypatch.setattr(amazon, "fetch_catalog_items", fetch_catalog_items)
    monkeypatch.setattr(amazon, "iter_inventory_summaries", iter_inventory_summaries)
    # The real pruning SQL is Postgres-only; the tests run on SQLite.
    monkeypatch.setattr(jobs, "prune_snapshots", lambda session, now: 0)


def _sku(db, code):
    return db.scalar(select(Sku).where(Sku.seller_sku == code))


def test_sync_listings_creates_skus_parents_and_products(db, monkeypatch):
    calls = []
    _fake_amazon(monkeypatch, calls)

    assert jobs._sync_listings() == 4
    db.expire_all()

    # Every listing exists as a SKU, with status and title, even with no FBA stock.
    assert _sku(db, "BPB-2P-O").listing_status == "active"
    assert _sku(db, "BPB-2P-R").listing_status == "inactive"
    assert _sku(db, "MAT-1").title == "Doormat"

    # The parent is flagged and never placed in a product.
    parent = _sku(db, "BPB-PARENT")
    assert parent.is_parent and parent.product_id is None
    assert _sku(db, "BPB-2P-O").parent_asin == "B0PARENT01"

    products = {p.source_asin: p for p in db.scalars(select(Product))}
    assert products["B0PARENT01"].name == "Homiely Grow Bags"
    assert products["B0LONE0001"].name == "Homiely Doormat"
    assert _sku(db, "BPB-2P-O").product_id == products["B0PARENT01"].id
    assert _sku(db, "BPB-2P-R").product_id == products["B0PARENT01"].id
    assert _sku(db, "MAT-1").product_id == products["B0LONE0001"].id

    # Only the UK marketplace is used.
    assert {c[1] for c in calls} == {"UK"}


def test_sync_inventory_uk_only_and_new_skus_get_a_product(db, monkeypatch):
    calls = []
    _fake_amazon(monkeypatch, calls)
    jobs._sync_listings()
    calls.clear()

    assert jobs._sync_inventory() == 1
    db.expire_all()

    assert [c for c in calls if c[0] == "inventory"] == [("inventory", "UK")]
    snaps = db.scalars(select(InventorySnapshot)).all()
    assert [(s.marketplace, s.fulfillable) for s in snaps] == [("UK", 12)]

    # The "- Fr" SKU only came from FBA; its catalog lookup put it with its parent.
    fr = _sku(db, "BPB-2P-O - Fr")
    assert fr.parent_asin == "B0PARENT01"
    assert fr.product_id == _sku(db, "BPB-2P-O").product_id
    # Only the new, unchecked ASIN was looked up.
    assert ("catalog", "UK", ("B0CHILD001",)) in calls


def test_merge_listings_active_in_any_marketplace():
    uk = [{"seller_sku": "A", "asin": "B0A", "title": None, "status": "inactive"}]
    fr = [{"seller_sku": "A", "asin": None, "title": "Titre", "status": "active"}]
    assert jobs.merge_listings([uk, fr]) == [
        {"seller_sku": "A", "asin": "B0A", "title": "Titre", "listing_status": "active"}
    ]
