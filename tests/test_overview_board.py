"""Overview: the sales pulse per channel, stock for FBA SKUs only, the compliance checks and
Amazon France's top movers (app/services/overview_board.py, app/routes/overview.py)."""
import re
from datetime import timedelta
from decimal import Decimal as D

from app.models import DailySales, ProductVariant, PurchaseOrder
from app.services import overview_board
from app.services.sales import local_today

from .test_web import _overview_seed


def test_stock_counts_and_action_needed_are_fba_skus_only(logged_in, db):
    orange, red = _overview_seed(db)
    html = logged_in.get("/").text
    assert f'href="/skus/{red.id}"' in html.split('id="action-stock"')[1].split('id="action-amazon"')[0]
    red.fulfillment_channel = "FBM"
    db.commit()
    html = logged_in.get("/").text
    action = html.split('id="action-stock"')[1].split('id="action-amazon"')[0]
    assert f'href="/skus/{red.id}"' not in action and ">FBA</span>" in action
    health = html.split('aria-label="Stock health"')[1].split("</section>")[0]
    assert [int(n) for n in re.findall(r'<strong class="text-base">(\d+)<', health)] == [0, 0, 1]


def test_the_compliance_checks(logged_in, db):
    _overview_seed(db)
    db.add(PurchaseOrder(po_number="PO-2026-001", year=2026, seq=1, status="in_production", deposit_type="percent",
                         deposit_value=D(30)))
    db.add(PurchaseOrder(po_number="PO-2026-002", year=2026, seq=2, status="in_production", deposit_type="percent",
                         deposit_value=D(30), deposit_paid_date=local_today()))
    db.add(ProductVariant(master_sku="NO-BARCODE", name="No barcode", identifier_reason="Missing", status="active"))
    db.commit()
    html = logged_in.get("/").text
    panel = html.split('id="compliance"')[1].split('id="action-stock"')[0]
    deposit = panel.split('data-check="deposit"')[1].split("</li>")[0]
    assert 'data-check="deposit" data-check-ok="no"' in panel
    assert "PO-2026-001" in deposit and "PO-2026-002" not in deposit and ">1<" in deposit
    assert "NO-BARCODE" in panel.split('data-check="barcode"')[1].split("</li>")[0]
    for key in ("balance", "tracking", "eta", "costs", "listings", "syncs", "company"):
        assert f'data-check="{key}"' in panel, key
    assert "checks OK" in html.split('data-health-card="compliance"')[1].split("</a>")[0]


def test_each_role_sees_only_its_checks(db):
    from app.models import User
    reader = User(email="r@example.com", name="Reader", role="read_only", password_hash="x")
    checks = {c.key for c in overview_board.compliance(db, reader, local_today())}
    assert "syncs" not in checks and "company" not in checks  # settings only


def test_the_sales_pulse_of_each_channel(db):
    from app.models import Sku
    orange = Sku(seller_sku="PULSE-1", asin="B0PULSE001", listing_status="active")
    db.add(orange)
    db.flush()
    today = local_today()
    db.add_all([DailySales(sku_id=orange.id, marketplace="UK", date=today - timedelta(days=1), units=2, orders=2, revenue=D("40"), currency="GBP"),
                DailySales(sku_id=orange.id, marketplace="UK", date=today - timedelta(days=40), units=1, orders=1, revenue=D("20"), currency="GBP"),
                DailySales(sku_id=orange.id, marketplace="FR", date=today - timedelta(days=2), units=3, orders=3, revenue=D("45"), currency="EUR")])
    db.commit()
    uk, fr, ebay, every = overview_board.sales_pulse(db, today)
    assert (uk.sales, uk.before, uk.change, uk.symbol) == (D(40), D(20), 100, "£") and len(uk.daily) == 30 and uk.spark
    assert (fr.sales, fr.units, fr.symbol) == (D(45), 3, "€")
    assert ebay.note == "Not synced yet"
    assert every.money is False and every.units == uk.units + fr.units


def test_amazon_france_top_movers(logged_in, db, monkeypatch):
    orange, red = _overview_seed(db)
    fr = db.query(type(orange)).filter_by(seller_sku="BPB-2P-O - Fr").one()
    today = local_today()
    for n in range(1, 31):
        db.add(DailySales(sku_id=fr.id, marketplace="FR", date=today - timedelta(days=n), units=1, orders=1, revenue=D(10), currency="EUR"))
        db.add(DailySales(sku_id=fr.id, marketplace="FR", date=today - timedelta(days=30 + n), units=2, orders=2, revenue=D(20), currency="EUR"))
    db.commit()
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "sales_marketplaces", "FR")
    movers = logged_in.get("/").text.split('data-movers="amazon_fr"')[1].split('data-movers="ebay"')[0]
    assert "BPB-2P-O - Fr" in movers and "Falling" in movers and "-51%" in movers  # 29 (today has none yet) against 60


def test_ebay_sales_are_uk_order_value_without_cancelled_items(db):
    from datetime import UTC, datetime

    from app.ebay_models import EbayAccount, EbayOrder, EbayOrderLine
    account = EbayAccount(seller_id="seller", marketplace="EBAY_GB", tokens="sealed", token_expires=datetime.now(UTC), scopes="")
    db.add(account)
    db.flush()
    today = local_today()
    when = datetime.combine(today - timedelta(days=1), datetime.min.time(), tzinfo=UTC).replace(hour=12)
    order = EbayOrder(account_id=account.id, order_id="1", order_date=when, status="PAID")
    db.add(order)
    db.flush()
    db.add_all([EbayOrderLine(order_id=order.id, line_id="a", quantity=2, net=2, price=D("30"), discount=D("5")),
                EbayOrderLine(order_id=order.id, line_id="b", quantity=1, net=0, cancelled=1, price=D("99"))])
    db.commit()
    ebay = overview_board.sales_pulse(db, today)[2]
    assert ebay.note is None and (ebay.sales, ebay.units) == (D(25), 2)
