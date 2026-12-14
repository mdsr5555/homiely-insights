"""Reports → Amazon → Returns & Quality: return rates by product against sales and the period before,
whether returns point at the product, the customer or the delivery, flags, the months, comments,
the page and its download."""
import csv
import io
from datetime import date, timedelta

from app.models import AmazonReturn, DailySales
from app.routes import reports
from app.services import returns_quality

from .test_reports import shop  # noqa: F401  (a fixture)

TODAY = date(2026, 12, 14)


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def returned(db, sku, days, reason, quantity=1, disposition="SELLABLE", comment=None, channel="fba", market="UK"):
    db.add(AmazonReturn(marketplace=market, channel=channel, return_date=ago(days), sku_id=sku.id, seller_sku=sku.seller_sku,
                        asin=sku.asin, quantity=quantity, reason=reason, disposition=disposition, comment=comment))


def sold(db, sku, days, units, market="UK"):
    db.add(DailySales(sku_id=sku.id, marketplace=market, date=ago(days), units=units, orders=units, currency="GBP"))


def seed(db, shop):
    oval, round_ = shop["a"], shop["c"]
    sold(db, oval, 10, 40)  # 40 sold in the last 90 days, 50 in the 90 before
    sold(db, oval, 120, 50)
    returned(db, oval, 5, "DEFECTIVE", 2, "DEFECTIVE", comment="Handle snapped on day one")
    returned(db, oval, 8, "QUALITY_UNACCEPTABLE", 1, "CUSTOMER_DAMAGED")
    returned(db, oval, 12, "UNWANTED_ITEM", 2)
    returned(db, oval, 130, "UNWANTED_ITEM", 1)  # the period before: 1 of 50
    sold(db, round_, 20, 100)
    returned(db, round_, 20, "DAMAGED_BY_CARRIER", 1, "CARRIER_DAMAGED")
    returned(db, round_, 21, "Item arrived broken and faulty", 1, None, comment="Broken", channel="fbm")
    returned(db, round_, 300, "UNWANTED_ITEM", 1)  # outside both periods, in the months
    db.commit()


def test_reasons_point_at_the_product_the_customer_or_the_delivery():
    group = returns_quality.reason_group
    assert group("DEFECTIVE") == group("NOT_AS_DESCRIBED") == group("CR-QUALITY_UNACCEPTABLE") == "quality"
    assert group("UNWANTED_ITEM") == group("ORDERED_WRONG_ITEM") == group(None) == group("SOME_NEW_CODE") == "customer"
    assert group("DAMAGED_BY_CARRIER") == group("NEVER_ARRIVED") == "delivery"
    # FBM reasons are the customer's words.
    assert group("Item is faulty") == "quality" and group("Arrived damaged in the post") == "delivery"
    assert group("Bought another one") == "customer"


def test_the_figures(db, shop):  # noqa: F811
    seed(db, shop)
    data = returns_quality.page_data(db, TODAY, ["UK"], 90)
    k = data["kpis"]
    assert (k["sold"], k["returned"], k["rate"]) == (140, 7, 5.0)
    assert k["quality"] == 4 and k["quality_share"] == 57  # Oval's 3, Round's FBM "broken and faulty"
    assert k["sellable_share"] == 33 and k["bad"] == 4  # FBA only: 2 of 6 sellable
    assert {g["key"]: g["units"] for g in data["groups"]} == {"quality": 4, "customer": 2, "delivery": 1}
    oval = next(x for x in data["by_sku"] if x["seller_sku"] == "AMZ-OVAL")
    assert (oval["sold"], oval["returned"], oval["rate"], oval["prev_rate"]) == (40, 5, 12.5, 2.0)
    assert oval["quality"] == 3 and oval["quality_rate"] == 7.5 and oval["bad"] == 3
    assert oval["flags"] == ["High return rate (12.5%)", "Product complaints (3 returns, 7.5%)", "Rising (was 2.0%)"]
    assert data["by_sku"][0]["seller_sku"] == "AMZ-OVAL"  # products to check first
    round_ = next(x for x in data["by_sku"] if x["seller_sku"] == "AMZ-ROUND")
    assert round_["rate"] == 2.0 and round_["flags"] == []
    assert [c.comment for c in data["comments"]] == ["Handle snapped on day one", "Broken"]
    months = {m["month"]: m for m in data["months"]}
    assert len(data["months"]) == 12 and months[date(2026, 12, 1)]["returned"] == 5 and months[date(2026, 11, 1)]["returned"] == 2
    assert months[ago(300).replace(day=1)]["returned"] == 1


def test_the_page_and_its_download(db, shop, logged_in, monkeypatch):  # noqa: F811
    seed(db, shop)
    monkeypatch.setattr(reports, "local_today", lambda: TODAY)
    html = logged_in.get("/reports/amazon/returns-quality").text
    assert "data-quality-kpis" in html and "data-coming-soon" not in html and "max-w-none" in html
    assert 'data-quality-sku="AMZ-OVAL"' in html and "High return rate (12.5%)" in html
    assert "Handle snapped on day one" in html and "The product" in html and 'value="ALL"' in html
    response = logged_in.get("/reports/amazon/returns-quality/export.csv?days=90")
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0][:5] == ["SKU", "Product", "Units sold", "Units returned", "Return rate %"]
    assert rows[1][:5] == ["AMZ-OVAL", "Oval basket", "40", "5", "12.5"]


def test_its_permission(as_manager):
    assert as_manager.get("/reports/amazon/returns-quality").status_code == 403
    assert as_manager.get("/reports/amazon/returns-quality/export.csv").status_code == 403
