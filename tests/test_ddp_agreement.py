"""The Supplier Agreement for DDP orders (services/ddp_agreement.py, clauses in
services/ddp_terms.py): made from the order's data (multi-destination, a mixed carton type,
Amazon and Private UK addresses), the importer-of-record wording for each choice, fees only when
the order has them, no leftover [placeholders], the checklist blocking incomplete orders, the
order form's DDP shipping details, the order page and the Templates page."""
import re
from datetime import date
from decimal import Decimal
from html import unescape

import pytest

from app.models import (CompanyProfile, DdpCartonItem, DdpCartonType, DdpDestination, DdpDestinationContent,
                        DdpDestinationLine, PurchaseOrder)
from app.services import agreement, ddp_agreement, template_samples

from .test_supplier_agreement import bread_baskets, docx_text

AMAZON_UK = "Amazon EU SARL (UK)\nPlot 1, Lyons Park\nCoventry CV5 9PF"
AMAZON_FR = "XOR1, 2449 Rue Denis Papin\n77550 Reau, France"
STORE = "Homiely storage\n1 High Street\nCoventry CV1 1AA"


def ddp_baskets(db, importer="forwarder", **order_fields) -> PurchaseOrder:
    """bread_baskets as DDP: A = 60 × BPB-2P-O a carton (9 cartons); B = mixed, 10 × BPB-2P-O +
    25 × BPB-4P-OO a carton (6 cartons). Amazon UK: A 5 + B 3; Amazon FR: A 2; Private UK: A 2 + B 3."""
    order = bread_baskets(db, incoterm="DDP", **order_fields)
    single, pair = order.lines[0].sku, order.lines[1].sku
    order.importer_of_record, order.ddp_transport_mode, order.ddp_vessel = importer, "sea", "COSCO Shipping Aries 045W"
    order.ddp_dispatch_date = date(2026, 10, 20)
    a = DdpCartonType(position=0, sku=single, units_per_carton=60, length_cm=Decimal("52"), width_cm=Decimal("52"),
                      height_cm=Decimal("52"), weight_kg=Decimal("13"), cartons=9)
    b = DdpCartonType(position=1, length_cm=Decimal("60"), width_cm=Decimal("40"), height_cm=Decimal("40"), weight_kg=Decimal("16"), cartons=6)
    b.items.extend([DdpCartonItem(position=0, sku=single, units=10), DdpCartonItem(position=1, sku=pair, units=25)])
    order.ddp_carton_types.extend([a, b])
    plan = [("amazon_uk", AMAZON_UK, "FBA15K2X9QZ1", "BHX4", [(a, 5), (b, 3)], date(2026, 11, 28)),
            ("amazon_fr", AMAZON_FR, "FBA15K2X9QZ2", "XOR1", [(a, 2)], date(2026, 12, 2)),
            ("private_uk", STORE, None, None, [(a, 2), (b, 3)], date(2026, 11, 30))]
    for n, (where, address, fba, fc, contents, eta) in enumerate(plan):
        d = DdpDestination(position=n, destination=where, address=address, fba_shipment_id=fba, fc_code=fc, eta=eta)
        units: dict = {}
        for i, (t, cartons) in enumerate(contents):
            d.contents.append(DdpDestinationContent(position=i, carton_type=t, cartons=cartons))
            for sku, per in t.per_carton:
                units[sku] = units.get(sku, 0) + per * cartons
        d.lines.extend(DdpDestinationLine(position=i, sku=sku, units=u) for i, (sku, u) in enumerate(units.items()))
        order.ddp_destinations.append(d)
    db.commit()
    db.refresh(order)
    return order


def build(db, order, terms=None):
    return ddp_agreement.build(order, db.get(CompanyProfile, 1), terms or agreement.default_terms())


def block(doc, section: str, title: str):
    return next(b for b in next(s for s in doc.sections if s.title == section).blocks if (b.title or b.subheading) == title)


def text_of(doc) -> str:
    return re.sub(r"<[^>]+>", " ", unescape(agreement.html(doc)))


def test_the_ddp_agreement_comes_from_the_data(db):
    order = ddp_baskets(db)
    doc = build(db, order)
    assert [s.title for s in doc.sections] == list(ddp_agreement.SECTIONS)
    assert doc.title == "Supplier Agreement" and doc.number == "PO-2026-001" and doc.effective_date == "05 September 2026"
    assert doc.subtitle == "Delivered Duty Paid (DDP), China to the UK and France"
    # Parties: the same cards as EXW / FOB (Supplier, Buyer), with contacts.
    supplier, buyer = (dict(b.pairs) for b in doc.sections[0].blocks[:2])
    assert supplier["Business name"] == "Henan Jinhong Trading Co., Ltd." and buyer["Company number"] == "15760287"
    # Products and prices: one row per line; no fee rows when there are none.
    products = block(doc, "Product details", "Products").table
    assert products.header == ["SKU", "Product name", "Material", "Size", "Colour", "Quantity"]
    assert products.rows[1] == ["BPB-4P-OO", 'Set of 2, 10" Oval Bread Baskets', "Rattan", "26 × 15 × 9 cm", "Beige / Light Brown",
                                "150 sets × 2 = 300 pieces"]
    prices = block(doc, "Pricing & payment terms", "DDP unit prices").table
    assert prices.rows == [["BPB-2P-O", "600", "USD 2.60", "USD 1,560.00"], ["BPB-4P-OO", "150", "USD 5.20", "USD 780.00"]]
    assert prices.total == ["Grand total", "", "", "USD 2,340.00"]
    payment = block(doc, "Pricing & payment terms", "Payment terms").bullets
    assert payment == ["50% deposit (USD 1,170.00) payable on signing this Agreement; balance (USD 1,170.00) payable before shipment.",
                       "Payment shall be made in USD."]
    # Shipping: the order's details and each destination's ETA.
    method = dict(block(doc, "Manufacturing, shipping & delivery", "Shipping method").pairs)
    assert method["Transport mode"] == "By sea" and method["Vessel / flight"] == "COSCO Shipping Aries 045W"
    assert method["Shipping date"] == "20 October 2026" and method["ETA, destination 2 (Amazon FR)"] == "02 December 2026"
    # The packing list (a mixed carton type) and each destination's cartons, address, FBA ID and FC code.
    packing = block(doc, "Manufacturing, shipping & delivery", "Packing list (carton types)").table
    assert packing.rows[1][:7] == ["B", "Mixed: 10× BPB-2P-O + 25× BPB-4P-OO", "60 × 40 × 40", "16.00", "6", "35", "210"]
    assert packing.total[4] == "15" and packing.total[6] == "750"
    uk = block(doc, "Manufacturing, shipping & delivery", "Destination 1: Amazon UK")
    assert dict(uk.pairs) == {"Delivery address": "Amazon EU SARL (UK), Plot 1, Lyons Park, Coventry CV5 9PF",
                              "FBA shipment ID": "FBA15K2X9QZ1", "FC code": "BHX4"}
    assert uk.table.total[:5] == ["Total", "", "", "8", "BPB-2P-O 330, BPB-4P-OO 75"]
    store = block(doc, "Manufacturing, shipping & delivery", "Destination 3: Private UK")
    assert dict(store.pairs) == {"Delivery address": "Homiely storage, 1 High Street, Coventry CV1 1AA"}  # no FBA ID / FC code
    assert doc.figures["cartons"] == 15 and doc.figures["units"] == 750 and doc.figures["total"] == Decimal("2340.00")
    # Clauses filled in: the supplier's country, packaging and barcode lines.
    text = text_of(doc)
    for words in ["export customs formalities in China", "within 48 hours of departure from China",
                  "Each unit is packed in one OPP bag.", "Affix the BPB-2P-O barcode (GTIN 5065025105098)",
                  "IN WITNESS WHEREOF, the Parties have executed this Supplier Agreement (DDP)", "End of Agreement",
                  "Collectively referred to as the \"Parties\"."]:
        assert words in text, words
    assert "Customer" not in text  # the Buyer, as in the EXW / FOB agreement
    assert not re.findall(r"\[[^\]]*\]", text)  # no leftover [placeholders]
    assert "Notes for review" not in text and "Draft" not in text


def test_word_and_pdf_say_the_same(db):
    order = ddp_baskets(db)
    doc = build(db, order)
    word = docx_text(agreement.docx(doc))
    for words in ["Supplier Agreement", "Delivered Duty Paid (DDP), China to the UK and France", "Destination 2: Amazon FR",
                  "FBA15K2X9QZ2", "Mixed: 10× BPB-2P-O + 25× BPB-4P-OO", "Importer of record: the Supplier's freight forwarder",
                  "PO-2026-001 · Supplier Agreement · Page"]:
        assert words in word, words
    assert not re.findall(r"\[[^\]]*\]", word)


@pytest.mark.parametrize("importer, wording", [
    ("supplier", "Importer of record: the Supplier."),
    ("forwarder", "Importer of record: the Supplier's freight forwarder, acting for the Supplier."),
    ("buyer", "Importer of record: the Buyer, using the Buyer's EORI number (GB151234567000). Where the Buyer's EORI number is used, "
              "the Supplier still pays all duties and taxes."),
])
def test_each_importer_of_record_has_its_wording(db, importer, wording):
    order = ddp_baskets(db, importer=importer)
    db.get(CompanyProfile, 1).eori_number = "GB151234567000"
    db.commit()
    doc = build(db, order)
    clause = block(doc, "Manufacturing, shipping & delivery", "Import customs clearance, duties and taxes").bullets
    assert clause[1] == wording and len(clause) == 3
    text = text_of(doc)
    for other in {"supplier", "forwarder", "buyer"} - {importer}:  # only the chosen one's wording
        assert agreement.default_terms().clauses[f"ddp_importer_{other}"].split("{")[0] not in text, other
    buyer = dict(doc.sections[0].blocks[1].pairs)
    assert buyer["EORI number"] == "GB151234567000"


def test_fees_vat_and_charges_only_when_the_order_has_them(db):
    order = ddp_baskets(db, labelling_fee=Decimal("25"), labelling_fee_type="amount", sample_cost=Decimal("40"),
                        vat_enabled=True, vat_type="percent", vat_value=Decimal("20"))
    rows = block(build(db, order), "Pricing & payment terms", "DDP unit prices").table.rows
    labels = [r[0] for r in rows[2:]]
    assert labels[:2] == ["Labelling fee", "Sample cost"] and labels[2].startswith("VAT (20%")
    assert not any(label.startswith(("Platform fee", "Miscellaneous")) for label in labels)


def test_the_checklist_blocks_an_incomplete_ddp_order(logged_in, db):
    order = ddp_baskets(db, importer="buyer")  # we import: our EORI number is needed
    order.ddp_transport_mode, order.ddp_dispatch_date, order.ddp_vessel = None, None, None
    order.ddp_destinations[1].eta = None
    order.ddp_destinations[1].fc_code = None
    db.commit()
    checks = {c.label: c for c in ddp_agreement.checklist(order, db.get(CompanyProfile, 1))}
    for label in ("Transport mode", "Shipping date", "Destination 2 (Amazon FR)",
                  "Company profile: EORI number (we're the importer of record)"):
        assert not checks[label].ok and not checks[label].warning, label
    assert checks["Destination 2 (Amazon FR)"].detail == "ETA"
    assert checks["Vessel / flight"].warning and checks["Destination 2 (Amazon FR): FC code"].warning  # shown, not blocking
    with pytest.raises(agreement.AgreementError, match="Not ready: .*Transport mode"):
        build(db, order)
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "4 things to fill in before the agreement can be made" in page and "data-generate-agreement" not in page
    assert logged_in.get(f"/orders/{order.id}/agreement/preview").status_code == 409
    # No importer of record chosen at all.
    order.importer_of_record = None
    db.commit()
    assert not {c.label: c for c in ddp_agreement.checklist(order, db.get(CompanyProfile, 1))}["Importer of record"].ok


def test_ddp_orders_download_and_store_their_agreement(logged_in, db):
    order = ddp_baskets(db)
    page = logged_in.get(f"/orders/{order.id}").text
    assert "data-ddp-agreement" in page and "data-generate-agreement" in page and 'data-check="missing"' not in page
    preview = unescape(logged_in.get(f"/orders/{order.id}/agreement/preview").text)
    assert "Delivered Duty Paid (DDP), China to the UK and France" in preview
    word = logged_in.post(f"/orders/{order.id}/agreement/docx")
    assert word.status_code == 200 and "wordprocessingml" in word.headers["content-type"]
    assert "Destination 3: Private UK" in docx_text(word.content)
    # Generate (and Regenerate): both files stored as attachments.
    assert logged_in.post(f"/orders/{order.id}/agreement", follow_redirects=False).status_code == 303
    db.expire_all()
    files = sorted(a.filename for a in db.get(PurchaseOrder, order.id).attachments)
    assert len(files) == 2 and files[0].startswith("Supplier Agreement PO-2026-001 ")


def test_the_order_form_saves_the_ddp_shipping_details(logged_in, db):
    from .test_ddp_cartons import form, packed
    from .test_shipments import FBA_ID
    from .test_super_admin_ddp import AMAZON_ADDRESS, STORE_ADDRESS, ddp_order

    order, orange, orange_fr = ddp_order(logged_in, db)
    a, b = packed(orange, orange_fr)
    data = form(order, orange, orange_fr, [a, b], [("amazon_uk", [("a", 6)], AMAZON_ADDRESS, FBA_ID), ("private_uk", [("b", 8)], STORE_ADDRESS, "")])
    data.update({"importer_of_record": "buyer", "ddp_transport_mode": "air", "ddp_shipping_date": "20/10/2026",
                 "ddp_vessel": "  CA 937  ", "dest-0-eta": "28/11/2026", "dest-1-eta": "30/11/2026"})
    response = logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert (order.importer_of_record, order.ddp_transport_mode, order.ddp_vessel) == ("buyer", "air", "CA 937")
    assert order.ddp_dispatch_date == date(2026, 10, 20) and [d.eta for d in order.ddp_destinations] == [date(2026, 11, 28), date(2026, 11, 30)]
    html = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'value="buyer" selected' in html and 'value="28/11/2026"' in html and 'value="CA 937"' in html
    assert "DDP importer of record" in unescape(logged_in.get(f"/orders/{order.id}").text)  # in the activity
    data["dest-0-eta"] = "31/02/2026"
    assert "ETA" in unescape(logged_in.post(f"/orders/{order.id}/edit", data=data).text)


def test_templates_has_the_ddp_agreement_with_its_sample(logged_in, db):
    page = unescape(logged_in.get("/templates").text)
    assert "Supplier Agreement (DDP)" in page and 'name="ddp_importer_buyer"' in page and 'data-template=ddp' in page
    form = {key: text for key, text in agreement.default_terms().clauses.items() if key.startswith("ddp_")}
    form["ddp_late_delivery"] = form["ddp_late_delivery"].replace("14 days", "21 days")
    preview = logged_in.post("/templates/ddp/preview?format=html", data=form)
    assert preview.status_code == 200 and "more than 21 days later" in unescape(preview.text)
    assert logged_in.post("/templates/ddp", data=form, follow_redirects=False).status_code == 303
    terms = agreement.current_terms(db)
    assert "21 days" in terms.clauses["ddp_late_delivery"] and terms.version == 1
    assert "21 days" in text_of(template_samples.ddp_supplier_agreement(None, terms))
    form["ddp_export"] = "Export from {nowhere}."
    assert "unknown {nowhere}" in unescape(logged_in.post("/templates/ddp", data=form).text)
    assert agreement.current_terms(db).version == 1  # refused: an unknown placeholder
