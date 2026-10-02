import pytest
from sqlalchemy import select

from app.models import Product, Sku
from app.services.products import assign_products, merge_products, slugify

TITLES = {"B0PARENT01": "Homiely Grow Bags (Parent)", "B0LONE0001": "Homiely Doormat"}


def _products(db):
    return {p.source_asin: p for p in db.scalars(select(Product))}


def _seed(db):
    db.add_all(
        [
            Sku(seller_sku="BPB-2P-O", asin="B0CHILD001", parent_asin="B0PARENT01", title="Orange"),
            Sku(seller_sku="BPB-2P-O - Fr", asin="B0CHILD001", parent_asin="B0PARENT01"),
            Sku(seller_sku="BPB-2P-R", asin="B0CHILD002", parent_asin="B0PARENT01"),
            Sku(seller_sku="MAT-1", asin="B0LONE0001", title="Doormat"),
            Sku(seller_sku="BPB-PARENT", asin="B0PARENT01", is_parent=True),
            Sku(seller_sku="NO-ASIN"),
        ]
    )
    db.flush()


def _product_of(db, seller_sku):
    sku = db.scalar(select(Sku).where(Sku.seller_sku == seller_sku))
    return db.get(Product, sku.product_id) if sku.product_id else None


def test_one_product_per_parent_and_per_lone_child(db):
    _seed(db)
    assert assign_products(db, TITLES) == 2

    products = _products(db)
    assert set(products) == {"B0PARENT01", "B0LONE0001"}
    assert products["B0PARENT01"].name == "Homiely Grow Bags (Parent)"
    assert products["B0LONE0001"].name == "Homiely Doormat"

    for code in ["BPB-2P-O", "BPB-2P-O - Fr", "BPB-2P-R"]:
        assert _product_of(db, code) is products["B0PARENT01"]
    assert _product_of(db, "MAT-1") is products["B0LONE0001"]
    # Parents and SKUs without an ASIN are never put in a product.
    assert _product_of(db, "BPB-PARENT") is None
    assert _product_of(db, "NO-ASIN") is None


def test_running_again_creates_nothing_and_keeps_renames(db):
    _seed(db)
    assign_products(db, TITLES)
    product = _products(db)["B0PARENT01"]
    product.name = "Grow Bags"
    product.lead_time_days = 45

    assert assign_products(db, {"B0PARENT01": "New Amazon title"}) == 0
    assert (product.name, product.lead_time_days) == ("Grow Bags", 45)


def test_name_falls_back_to_child_title_then_asin(db):
    db.add_all(
        [
            Sku(seller_sku="A", asin="B0AAAAAAAA", title="Child title"),
            Sku(seller_sku="B", asin="B0BBBBBBBB"),
        ]
    )
    db.flush()
    assign_products(db, {})
    products = _products(db)
    assert products["B0AAAAAAAA"].name == "Child title"
    assert products["B0BBBBBBBB"].name == "B0BBBBBBBB"


def test_merge_survives_next_sync(db):
    _seed(db)
    assign_products(db, TITLES)
    products = _products(db)
    merge_products(db, products["B0LONE0001"], products["B0PARENT01"])
    assert _product_of(db, "MAT-1") is products["B0PARENT01"]

    assign_products(db, TITLES)
    assert _product_of(db, "MAT-1") is products["B0PARENT01"]


def test_merging_a_product_that_others_were_merged_into(db):
    db.add_all([Product(name=n, slug=n, source_asin=n) for n in ("a", "b", "c")])
    db.flush()
    a, b, c = (_products(db)[n] for n in ("a", "b", "c"))
    merge_products(db, a, b)
    merge_products(db, b, c)
    assert a.merged_into_id == c.id and b.merged_into_id == c.id


def test_merge_rules(db):
    db.add_all([Product(name=n, slug=n, source_asin=n) for n in ("a", "b", "c")])
    db.flush()
    a, b, c = (_products(db)[n] for n in ("a", "b", "c"))
    with pytest.raises(ValueError):
        merge_products(db, a, a)
    merge_products(db, a, b)
    with pytest.raises(ValueError):
        merge_products(db, c, a)  # a was merged away


def test_hand_made_product_is_adopted(db):
    """Products made by hand during v0.2 testing keep their name and settings."""
    manual = Product(name="My Grow Bags", slug="my-grow-bags", lead_time_days=30)
    db.add(manual)
    db.flush()
    db.add_all(
        [
            Sku(seller_sku="X-1", asin="B0CHILD001", parent_asin="B0PARENT01", product_id=manual.id),
            Sku(seller_sku="Y-1", asin="B0CHILD009", parent_asin="B0PARENT02", product_id=manual.id),
        ]
    )
    db.flush()

    assign_products(db, TITLES)
    assert manual.source_asin == "B0PARENT01"
    assert (manual.name, manual.lead_time_days) == ("My Grow Bags", 30)
    # A second parent that was in the same hand-made product stays with it.
    assert _product_of(db, "Y-1") is manual
    assert _products(db)["B0PARENT02"].merged_into_id == manual.id


def test_slugify():
    assert slugify("Homiely Grow Bags (10 Pack)") == "homiely-grow-bags-10-pack"
    assert slugify("!!!") == "product"
    assert len(slugify("x" * 500)) <= 80
