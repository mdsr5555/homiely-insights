"""Reports → Amazon → Inventory Health: reading Amazon's inventory health and stranded reports, the
action list, the figures and the page."""
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_health_models import AmazonInventoryHealth, AmazonStranded
from app.config import get_settings
from app.models import StorageMovement, SyncRun
from app.services import amazon, inventory_health
from worker import jobs

from .test_reports import shop  # noqa: F401  (a fixture)
from .test_returns import fake_reports

TODAY = date(2026, 12, 10)
COLUMNS = ["snapshot-date", "sku", "fnsku", "asin", "product-name", "available", "inv-age-0-to-90-days", "inv-age-91-to-180-days",
           "inv-age-181-to-270-days", "inv-age-271-to-365-days", "currency", "units-shipped-t30", "units-shipped-t90",
           "recommended-action", "sell-through", "marketplace", "days-of-supply", "estimated-excess-quantity",
           "weeks-of-cover-t90", "estimated-storage-cost-next-month", "inbound-quantity", "Total Reserved Quantity",
           "unfulfillable-quantity", "quantity-to-be-charged-ais-181-210-days", "estimated-ais-181-210-days",
           "quantity-to-be-charged-ais-211-240-days", "estimated-ais-211-240-days", "fba-inventory-level-health-status",
           "Low-Inventory-Level fee applied in current week?", "inv-age-366-to-455-days"]


def planning(*rows) -> str:
    lines = ["\t".join(COLUMNS)]
    for r in rows:
        values = {"snapshot-date": "2026-12-09", "currency": "GBP", "marketplace": "UK", **r}
        lines.append("\t".join(str(values.get(c, "")) for c in COLUMNS))
    return "\n".join(lines) + "\n"


# Oval: aged stock being charged, plus ageing units that won't sell in time.
OVAL = {"sku": "AMZ-OVAL", "fnsku": "X00OVAL", "asin": "B0OVAL0001", "available": 120, "inv-age-0-to-90-days": 40,
        "inv-age-91-to-180-days": 50, "inv-age-181-to-270-days": 20, "inv-age-366-to-455-days": 10, "units-shipped-t30": 9,
        "units-shipped-t90": 30, "sell-through": "0.25", "days-of-supply": "400", "estimated-excess-quantity": "60",
        "estimated-storage-cost-next-month": "12.40", "Total Reserved Quantity": "5", "quantity-to-be-charged-ais-181-210-days": "20",
        "estimated-ais-181-210-days": "6.50", "quantity-to-be-charged-ais-211-240-days": "10", "estimated-ais-211-240-days": "4.00",
        "recommended-action": "Create removal order", "unfulfillable-quantity": "2"}
# The second Oval listing shares Oval's barcode: the same stock, listed again.
OVAL_2 = {**OVAL, "sku": "AMZ-OVAL-2", "units-shipped-t30": 3, "units-shipped-t90": 6}
# Round: low at Amazon (Amazon charged the low-inventory fee), with stock in the storage unit.
ROUND = {"sku": "AMZ-ROUND", "fnsku": "X00ROUND", "asin": "B0ROUND001", "available": 6, "inv-age-0-to-90-days": 6,
         "units-shipped-t30": 30, "units-shipped-t90": 80, "days-of-supply": "6", "inbound-quantity": "0",
         "fba-inventory-level-health-status": "Low stock", "Low-Inventory-Level fee applied in current week?": "Yes"}
FRENCH = {**ROUND, "sku": "AMZ-ROUND-FR", "marketplace": "FR", "currency": "EUR"}
STRANDED = ("primary-action\tdate-stranded\tDate-to-take-auto-removal\tstatus-primary\tstatus-secondary\terror-message\t"
            "stranded-reason\tasin\tsku\tfnsku\tproduct-name\tcondition\tfulfilled-by\tfulfillable-qty\tyour-price\t"
            "unfulfillable-qty\treserved-quantity\tinbound-shipped-qty\n"
            "Edit listing\t2026-11-30\t\tInactive\tMissing info\tPrice missing\tNo valid offer\tB0LOOSE001\tAMZ-LOOSE\tX00LOOSE\t"
            "Loose\tNew\tAmazon\t7\t\t0\t1\t0\n")


def test_reading_the_reports():
    rows = inventory_health.parse_planning(planning(OVAL, FRENCH), "UK")
    assert [r["seller_sku"] for r in rows] == ["AMZ-OVAL"]  # France's row waits for France's report
    oval = rows[0]
    assert oval["snapshot_date"] == date(2026, 12, 9) and oval["reserved"] == 5 and oval["age_366_plus"] == 10
    assert oval["ais_units"] == 30 and oval["ais_estimated"] == D("10.50") and oval["sell_through"] == D("0.25")
    assert oval["storage_cost_next_month"] == D("12.40") and oval["recommended_action"] == "Create removal order"
    [french] = inventory_health.parse_planning(planning(OVAL, FRENCH), "FR")
    assert french["low_fee_applied"] is True and french["currency"] == "EUR"
    [stranded] = inventory_health.parse_stranded(STRANDED)
    assert stranded["seller_sku"] == "AMZ-LOOSE" and stranded["reason"] == "No valid offer"
    assert stranded["fulfillable"] == 7 and stranded["reserved"] == 1 and stranded["status"] == "Inactive · Missing info"
    # A column Amazon dropped is simply empty, not an error.
    [bare] = inventory_health.parse_planning("sku\tavailable\nAMZ-X\t3\n", "UK")
    assert bare["available"] == 3 and bare["sell_through"] is None and bare["snapshot_date"] is None


def both_accounts(monkeypatch):
    monkeypatch.setattr(type(get_settings()), "stock_marketplace_list", property(lambda self: ("UK", "FR")))


def seed(db, shop):
    texts = {inventory_health.PLANNING_REPORT: planning(OVAL, OVAL_2, ROUND), inventory_health.STRANDED_REPORT: STRANDED}
    return texts


def test_the_sync_stores_each_day_once_and_the_page_says_what_to_do(db, shop, monkeypatch):  # noqa: F811
    db.add(StorageMovement(sku_id=shop["c"].id, type="count", quantity=40))
    db.commit()
    both_accounts(monkeypatch)
    asked = fake_reports(monkeypatch, seed(db, shop))
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    jobs._sync_inventory_health()
    jobs._sync_inventory_health()  # the same day again: replaced, not added
    assert {(m, r) for m, r, *_ in asked} == {(m, r) for m in ("UK", "FR") for r in (inventory_health.PLANNING_REPORT,
                                                                                    inventory_health.STRANDED_REPORT)}
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(AmazonInventoryHealth)) == 3  # UK's rows; France's report has none
    assert db.scalar(select(AmazonInventoryHealth.sku_id).where(AmazonInventoryHealth.seller_sku == "AMZ-OVAL")) == shop["a"].id
    assert db.scalar(select(func.count()).select_from(AmazonStranded)) == 2  # UK's and France's report each list it

    data = inventory_health.page_data(db, "UK", TODAY)
    assert data["day"] == date(2026, 12, 9)
    kinds = {(a.kind, a.item.h.seller_sku) for a in data["actions"]}
    assert ("aged", "AMZ-OVAL") in kinds and ("ageing", "AMZ-OVAL") in kinds and ("excess", "AMZ-OVAL") in kinds
    assert ("unfulfillable", "AMZ-OVAL") in kinds and ("low", "AMZ-ROUND") in kinds and ("stranded", "AMZ-LOOSE") in kinds
    assert [a.kind for a in data["actions"]][0] == "aged"  # most urgent first
    low = next(a for a in data["actions"] if a.kind == "low")
    assert "40 in the storage unit: send some in" in low.text and "charged the low-inventory-level fee" in low.text
    ageing = next(a for a in data["actions"] if a.kind == "ageing" and a.item.h.seller_sku == "AMZ-OVAL")
    assert ageing.item.ageing_at_risk == 14  # 50 units 91-180 days old; both listings sold 30 + 6 in 90 days
    assert not any(a.item.h.seller_sku == "AMZ-OVAL-2" for a in data["actions"])  # one stock: listed once
    assert "aged" in next(i for i in data["rows"] if i.h.seller_sku == "AMZ-OVAL-2").flags  # but its row says so too
    k = data["kpis"]
    # Oval's stock once (two listings, one barcode); its sales from both.
    assert k["on_hand"] == 125 + 6 + 8 and k["aged_units"] == 30 and k["ais"] == D("10.50") and k["excess"] == 60
    assert k["stranded_units"] == 8 and k["low_skus"] == 1 and k["low_fee_skus"] == 1
    assert k["sell_through"] == (D(30 + 6 + 80) / (125 + 6 + 8)).quantize(D("0.01"))
    # Oval's cost from 15/09/2026 is £5: its 30 aged units are worth £150.
    assert k["aged_value"] == D("150.00")


def test_the_page(logged_in, db, shop, monkeypatch):  # noqa: F811
    page = logged_in.get("/reports/amazon/inventory-health").text
    assert "max-w-none" in page and "data-health-empty" in page and "Not read from Amazon yet" in page
    fake_reports(monkeypatch, seed(db, shop))
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    jobs._sync_inventory_health()
    page = logged_in.get("/reports/amazon/inventory-health").text
    assert "data-health-empty" not in page and 'data-health-kpi="Aged 181+ days"' in page
    assert 'data-health-action="aged"' in page and 'data-health-action="low"' in page and "AMZ-LOOSE" in page
    assert "Create removal order" in page and "data-health-search" in page and "Storage charged by month" in page
    assert "Not read from Amazon yet for Amazon France" in logged_in.get("/reports/amazon/inventory-health?marketplace=FR").text


def test_the_sync_is_on_the_schedule_and_has_a_button(db):
    from app.services import connected, manual_sync
    from worker import manual_jobs
    assert "sync_inventory_health" in jobs.JOBS and "sync_inventory_health" in manual_jobs._jobs()
    assert manual_sync.JOBS["sync_inventory_health"] == "Amazon inventory health"
    assert connected.AMAZON_SCHEDULE["sync_inventory_health"] == "Daily 06:10" and "sync_inventory_health" in connected.SELLER_JOBS


def test_a_failing_marketplace_keeps_the_other(db, shop, monkeypatch):  # noqa: F811
    calls = []

    def fetch(marketplace, report_type, start=None, end=None, empty_if_cancelled=False, sleep=None):
        calls.append(marketplace)
        if marketplace == "FR":
            raise RuntimeError("throttled")
        return seed(db, shop).get(report_type, "")

    monkeypatch.setattr(amazon, "fetch_report", fetch)
    both_accounts(monkeypatch)
    ok = jobs.sync_inventory_health()
    assert not ok and db.scalar(select(func.count()).select_from(AmazonInventoryHealth)) == 3
    run = db.scalar(select(SyncRun).where(SyncRun.job == "sync_inventory_health"))
    assert run.status == "failed" and "FR: RuntimeError: throttled" in run.error
