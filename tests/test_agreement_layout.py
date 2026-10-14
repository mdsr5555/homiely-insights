"""Agreement PDF layout: sections flow across pages (no large blank areas from keep-together
rules) and the signature section is never split. Uses the real WeasyPrint layout, so it runs
where WeasyPrint's system libraries are installed (the server and CI); it's skipped elsewhere."""
from decimal import Decimal

import pytest

from app.models import CompanyProfile, PurchaseOrderLine, ShipmentCartonGroup, Sku
from app.services import agreement, freight_agreement

from .test_freight_agreement import complete_shipment
from .test_supplier_agreement import bread_baskets

MAX_BLANK = 0.25  # no page but the last may be more than about a quarter empty


@pytest.fixture(autouse=True)
def needs_weasyprint():
    try:
        import weasyprint  # noqa: F401
    except OSError:
        pytest.skip("WeasyPrint's system libraries aren't installed here")


def page_fill(page) -> float:
    """How much of the page's content area is used, top to the lowest box (0 to 1)."""
    box = page._page_box
    top, height = box.content_box_y(), box.height
    root = box.children[0]
    bottoms = [b.position_y + b.margin_height() for b in root.descendants()
               if getattr(b, "element_tag", None) not in ("html", "body") and hasattr(b, "margin_height")]
    return (max(bottoms) - top) / height if bottoms else 0


def pages_with(document, css_class: str) -> set[int]:
    return {n for n, page in enumerate(document.pages)
            for b in page._page_box.children[0].descendants()
            if getattr(b, "element", None) is not None and css_class in (b.element.get("class") or "").split()}


def check_layout(doc):
    document = agreement.render(doc)
    fills = [page_fill(page) for page in document.pages]
    assert len(fills) >= 3, fills  # long enough to test page breaks
    for n, used in enumerate(fills[:-1], 1):
        assert used >= 1 - MAX_BLANK, f"page {n} of {len(fills)} is {1 - used:.0%} blank: {[f'{u:.0%}' for u in fills]}"
    signing = pages_with(document, "signing")
    assert len(signing) == 1, f"the signature section is split across pages {sorted(signing)}"
    return document


def test_freight_agreement_with_long_tables_flows_without_gaps(logged_in, db):
    s = complete_shipment(logged_in, db)
    # Several carton types on every destination: long packing list and per-destination tables.
    from app.models import ShipmentCartonType, ShipmentLegContent
    for leg in s.legs:
        for n, (l, w, h, kg) in enumerate([(40, 30, 30, 8), (50, 40, 30, 10), (60, 40, 40, 14), (30, 30, 30, 6),
                                           (45, 35, 35, 9), (55, 45, 40, 13)], 1):
            leg.cartons.append(ShipmentCartonGroup(position=n, cartons=2 + n, length_cm=Decimal(l), width_cm=Decimal(w),
                                                   height_cm=Decimal(h), weight_kg=Decimal(kg)))
            kind = ShipmentCartonType(position=len(s.carton_types), sku_id=leg.lines[0].sku_id, length_cm=Decimal(l), width_cm=Decimal(w),
                                      height_cm=Decimal(h), weight_kg=Decimal(kg), cartons=2 + n, units_per_carton=1)
            s.carton_types.append(kind)
            leg.contents.append(ShipmentLegContent(position=n, cartons=2 + n, carton_type=kind))
    db.commit()
    doc = freight_agreement.build(s, db.get(CompanyProfile, 1))
    carton_rows = next(b for b in doc.sections[1].blocks if b.title in ("Cartons", "Cartons per destination")).table.rows
    assert len(carton_rows) == 21 and len(s.legs) == 3
    check_layout(doc)


def test_supplier_agreement_with_many_lines_flows_without_gaps(db):
    order = bread_baskets(db)
    for n in range(2, 22):
        sku = Sku(seller_sku=f"BPB-{n:02d}", title=f"Basket {n}", fnsku=f"X0BPB{n:05d}")
        db.add(sku)
        db.flush()
        order.lines.append(PurchaseOrderLine(position=n, sku_id=sku.id, units=100 + n, unit_price=Decimal("2.10"),
                                             product_name=f"Basket {n}", colour="Natural", size="Medium", material="Rattan",
                                             units_per_carton=20, carton_length_cm=50, carton_width_cm=40,
                                             carton_height_cm=30, carton_weight_kg=Decimal("11")))
    db.commit()
    db.refresh(order)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    assert len(doc.sections[1].blocks[0].table.rows) == 22
    check_layout(doc)


def test_both_agreements_share_the_design(logged_in, db):
    s = complete_shipment(logged_in, db)
    profile = db.get(CompanyProfile, 1)
    freight_html = agreement.html(freight_agreement.build(s, profile))
    for marker in ('class="band"', 'class="cards"', 'class="signing"', 'class="panel"', "Company stamp",
                   '"Inter"', "counter(pages)", '<span class="n">2.1</span>'):
        assert marker in freight_html, marker
