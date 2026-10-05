"""The read-only image diagnostic (scripts/check_sku_image.py)."""
from app.models import Sku
from scripts.check_sku_image import diagnose

UK_ID = "A1F83G8C2ARO7P"
OWN = "https://m.media-amazon.com/images/I/own._SL500_.jpg"
PARENT = "https://m.media-amazon.com/images/I/parent._SL500_.jpg"


def _item(asin, title, link):
    return {
        "asin": asin,
        "summaries": [{"marketplaceId": UK_ID, "itemName": title}],
        "images": [{"marketplaceId": UK_ID, "images": [{"variant": "MAIN", "link": link, "width": 500, "height": 500}]}],
    }


def fake_fetch(asins, marketplace):
    items = {"B0CHILD001": _item("B0CHILD001", "Grow Bags 4 Pack", OWN), "B0PARENT01": _item("B0PARENT01", "Grow Bags", PARENT)}
    return [items[a] for a in asins if a in items]


def _seed(db, image_url):
    db.add(Sku(seller_sku="BPB-4P-OO", asin="B0CHILD001", parent_asin="B0PARENT01", fnsku="X00AAA",
               title="Grow Bags 4 Pack", image_url=image_url))
    db.add(Sku(seller_sku="BPB-4P-OO - Fr", asin="B0CHILD001", fnsku="X00BBB"))
    db.commit()


def test_correct_picture_points_at_seller_central(db):
    _seed(db, OWN)
    text = "\n".join(diagnose("BPB-4P-OO", fetch=fake_fetch))
    assert "Shares ASIN with BPB-4P-OO - Fr" in text
    assert f"{OWN}  <- the app uses this" in text
    assert "Amazon's catalog itself is wrong" in text and "Seller Central" in text


def test_parent_picture_is_spotted(db):
    _seed(db, PARENT)
    assert "The stored picture is the PARENT's" in "\n".join(diagnose("BPB-4P-OO", fetch=fake_fetch))


def test_stale_picture_is_spotted(db):
    _seed(db, "https://m.media-amazon.com/images/I/old.jpg")
    text = "\n".join(diagnose("BPB-4P-OO", fetch=fake_fetch))
    assert "isn't this ASIN's current MAIN image" in text


def test_unknown_sku(db):
    assert diagnose("NOPE", fetch=fake_fetch) == ["No SKU called 'NOPE' in the app."]
