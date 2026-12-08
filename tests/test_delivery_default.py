"""The 45-day delivery default: one setting (dates.DEFAULT_DELIVERY_DAYS). A new shipment's ETA is
dispatch + 45 days; an agreement with no delivery date says "within 45 days of dispatch" (or of
the goods being ready); a date entered on the order or shipment still wins."""
from datetime import date

from app.models import CompanyProfile
from app.services import agreement, dates, ddp_agreement, freight_agreement
from app.services.shipments import default_eta

from .test_ddp_agreement import build, ddp_baskets
from .test_freight_agreement import complete_shipment
from .test_supplier_agreement import bread_baskets


def everything(doc) -> str:
    words = []
    for section in doc.sections:
        for b in section.blocks:
            words += list(b.intro or []) + list(b.bullets or []) + [f"{k}: {v}" for k, v in (b.pairs or [])]
    return "\n".join(words)


def test_one_setting_45_days():
    assert dates.DEFAULT_DELIVERY_DAYS == 45
    assert default_eta(date(2026, 12, 1)) == date(2027, 1, 15)  # new shipments: dispatch + 45 days
    assert dates.within_default() == "within 45 days of dispatch"


def test_the_new_shipment_form_fills_in_45_days(logged_in, db):
    from .test_shipments import big_order
    order, _, _ = big_order(db)
    page = logged_in.get("/shipments/new", params={"order_id": order.id}).text
    assert "plusDays(dispatch.value, 45)" in page and "plusDays(dispatch.value, 60)" not in page


def test_freight_agreement_without_an_eta_says_within_45_days_of_dispatch(logged_in, db):
    shipment = complete_shipment(logged_in, db)
    shipment.legs[1].eta = None
    db.commit()
    checks = freight_agreement.checklist(shipment, db.get(CompanyProfile, 1))
    assert all("ETA" not in c.detail for c in checks)  # not needed any more
    text = everything(freight_agreement.build(shipment, db.get(CompanyProfile, 1)))
    assert "ETA for Amazon FR: within 45 days of dispatch" in text
    assert "ETA for Amazon UK = 8 November 2026" in text  # an ETA entered still wins


def test_ddp_agreement_without_an_eta_says_within_45_days_of_dispatch(db):
    order = ddp_baskets(db)
    order.ddp_destinations[1].eta = None
    db.commit()
    text = everything(build(db, order))
    assert "ETA, destination 2 (Amazon FR): Within 45 days of dispatch" in text
    assert "ETA, destination 1" in text and "Within 45 days" not in text.split("ETA, destination 1")[1].split("\n")[0]


def test_supplier_agreement_without_a_delivery_time_says_45_days_of_the_goods_being_ready(db):
    order = bread_baskets(db, incoterm="EXW", free_delivery_to_forwarder=True, domestic_delivery_days=None)
    text = everything(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms()))
    assert "within 45 days of the goods being ready" in text
    order.domestic_delivery_days = "2-3"  # entered: it wins
    text = everything(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms()))
    assert "within 2-3 business days of the goods being ready" in text and "45 days" not in text
