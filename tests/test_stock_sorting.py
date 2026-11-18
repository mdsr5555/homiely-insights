"""Stock page: no greying for an inactive Amazon listing (a badge next to "Amazon UK" in Units
sold instead), the new sorts and the filters."""
import re
from datetime import timedelta

from app.models import DailySales, Sku
from app.services.sales import local_today

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_overview_ebay import linked_listing, sell
from .test_simple_catalogue import link, product
from .test_web import snapshot


def sales(db, sku, per_day, first_day_ago, last_day_ago):
    today = local_today()
    for n in range(last_day_ago, first_day_ago + 1):
        db.add(DailySales(sku_id=sku.id, marketplace="UK", date=today - timedelta(days=n), units=per_day, orders=per_day,
                          revenue=0, currency="GBP"))
    db.commit()


def amazon_product(db, code, name, stock, inbound=0, status="active"):
    p = product(db, code, name=name)
    sku = Sku(seller_sku=f"FBA-{code}", asin=f"B0{code[:8]}", fnsku=f"X0{code[:8]}", listing_status=status)
    db.add(sku)
    db.flush()
    db.add(snapshot(sku, "UK", fulfillable=stock, inbound_shipped=inbound))
    db.commit()
    listing = link(db, sku, p)
    listing.listing_status = status
    db.commit()
    return p, sku


def shop(db):
    zebra, zebra_sku = amazon_product(db, "ALPHA", "Zebra rug", stock=10)
    sales(db, zebra_sku, 2, 60, 1)  # 2 a day for 60 days: about 5 days left (red), flat
    apple, apple_sku = amazon_product(db, "BRAVO", "Apple mat", stock=1000, inbound=50)
    sales(db, apple_sku, 1, 30, 1)  # new in the last 30 days, plenty left (green)
    mango, mango_sku = amazon_product(db, "CHARLIE", "Mango bowl", stock=100, status="inactive")
    sales(db, mango_sku, 4, 60, 31)  # 4 a day before, 1 a day now: -75%
    sales(db, mango_sku, 1, 30, 1)
    return zebra, apple, mango


def order(html):
    return re.findall(r'data-stock-card="([^"]+)"', html)


def test_an_inactive_amazon_listing_isnt_greyed_out_and_says_so_next_to_amazon_uk(logged_in, db):
    shop(db)
    html = logged_in.get("/stock").text
    assert "opacity-70" not in html
    card = html.split('data-stock-card="CHARLIE"')[1].split("data-stock-card=")[0]
    assert ">Amazon UK <span" in card and "data-amazon-inactive" in card
    other = html.split('data-stock-card="ALPHA"')[1].split("data-stock-card=")[0]
    assert ">Amazon UK</th>" in other and "data-amazon-inactive" not in other


def test_the_sorts(logged_in, db):
    shop(db)
    expected = {
        "low": ["ALPHA", "CHARLIE", "BRAVO"],          # red first, then the fewest days left
        "fewest_days": ["ALPHA", "CHARLIE", "BRAVO"],
        "most_days": ["BRAVO", "CHARLIE", "ALPHA"],
        "growing": ["BRAVO", "ALPHA", "CHARLIE"],      # new seller, flat, -75%
        "dropping": ["CHARLIE", "ALPHA", "BRAVO"],
        "inbound": ["BRAVO", "ALPHA", "CHARLIE"],      # 50 inbound first
        "name": ["BRAVO", "CHARLIE", "ALPHA"],         # Apple mat, Mango bowl, Zebra rug
    }
    for sort, cards in expected.items():
        assert order(logged_in.get("/stock", params={"sort": sort}).text) == cards, sort
    best = order(logged_in.get("/stock", params={"sort": "best"}).text)
    assert best[0] == "ALPHA"  # 60 units in the last 30 days
    html = logged_in.get("/stock").text
    for label in ("Low stock first", "Best selling first", "Fewest days left", "Most days left", "Fastest growing",
                  "Biggest drop", "Most inbound", "Name A–Z"):
        assert f">{label}</option>" in html


def test_the_filters(logged_in, db, configured):
    shop(db)
    a = account(db)
    cover(a)
    ebay_only = product(db, "DELTA", name="eBay only basket")
    linked_listing(db, a, "555", "DELTA-EBAY", ebay_only)
    sell(db, a, "555", "DELTA-EBAY", 3, 5, 1)
    get = lambda **params: order(logged_in.get("/stock", params=params).text)  # noqa: E731
    assert get(status="red") == ["ALPHA"]  # about 5 days left (10 or fewer)
    assert get(status="orange") == ["CHARLIE"]  # about 40 days left (up to 60)
    assert "BRAVO" in get(status="green") and "ALPHA" not in get(status="green")
    assert set(get(sold_on="amazon")) == {"ALPHA", "BRAVO", "CHARLIE"}
    assert get(sold_on="ebay") == ["DELTA"] and get(sold_on="both") == []
    assert get(has="inbound") == ["BRAVO"]
    assert get(inactive="1") == ["CHARLIE"]
    assert "DELTA" in get(low_confidence="1")
    html = logged_in.get("/stock", params={"status": "red", "has": "inbound"}).text
    assert order(html) == [] and 'data-active-filters>2<' in html and "0 of 4 products match the filters." in html
    toolbar = logged_in.get("/stock").text.split("data-stock-toolbar")[1].split("</form>")[0]
    assert 'name="status"' in toolbar and 'name="sold_on"' in toolbar and 'name="has"' in toolbar
    assert 'name="inactive"' in toolbar and 'name="low_confidence"' in toolbar


def test_the_product_group_sort(logged_in, db):
    from app.models import ProductGroup
    zebra, apple, mango = shop(db)
    rugs, bowls = ProductGroup(name="Rugs", normalised_name="rugs"), ProductGroup(name="Bowls", normalised_name="bowls")
    db.add_all([rugs, bowls])
    db.flush()
    zebra.group_id, mango.group_id = rugs.id, bowls.id  # Apple mat: no group
    db.commit()
    html = logged_in.get("/stock", params={"sort": "group"}).text
    assert order(html) == ["CHARLIE", "ALPHA", "BRAVO"]  # Bowls, Rugs, then ungrouped
    assert '<option value="group" selected>Product group</option>' in html
