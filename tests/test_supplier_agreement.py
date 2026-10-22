"""The Supplier Agreement (EXW / FOB): built from the order's data, PDF and Word, checklist,
terms versions. The fixture matches the bread basket example (docs/reference)."""
import io
from datetime import date
from decimal import Decimal
from html import unescape

import pytest

from app.models import CompanyProfile, PurchaseOrder, PurchaseOrderLine, Sku, Supplier
from app.services import agreement

from .test_orders import order_form

PAYMENT = ("50% deposit (USD 1,170.00) payable on signing this Agreement; "
           "balance (USD 1,170.00) payable before shipment.")
BARCODE_SINGLE = 'Affix the BPB-2P-O barcode (GTIN 5065025105098) to each of the 600 units of 10" Single Oval Bread Basket.'
BARCODE_SET = ('Affix the BPB-4P-OO barcode (GTIN 5065025105081) to each of the 150 sets of '
               'Set of 2, 10" Oval Bread Baskets (one label per set).')


def company(db) -> CompanyProfile:
    profile = CompanyProfile(id=1, legal_name="Shopping Centre Limited", trading_name="Homiely", company_number="15760287",
                             address="16 Robert Road", city="Coventry", postcode="CV7 9GU", country="United Kingdom",
                             signatory_name="Sam Owner", signatory_title="Director")
    db.add(profile)
    return profile


def test_our_vat_number_is_in_the_supplier_agreement_only_when_set(db):
    order = bread_baskets(db)
    profile, terms = db.get(CompanyProfile, 1), agreement.current_terms(db)
    buyer = dict(next(b for b in agreement.build(order, profile, terms).sections[0].blocks if b.title == "Buyer").pairs)
    assert "VAT number" not in buyer
    profile.vat_number = "GB 123 4567 89"
    db.commit()
    buyer = dict(next(b for b in agreement.build(order, profile, terms).sections[0].blocks if b.title == "Buyer").pairs)
    assert buyer["VAT number"] == "GB 123 4567 89" and buyer["Company number"] == "15760287"


def test_our_vat_number_is_in_the_freight_forwarder_agreement_only_when_set(logged_in, db):
    from app.services import freight_agreement
    from .test_freight_agreement import complete_shipment
    shipment = complete_shipment(logged_in, db)
    profile = db.get(CompanyProfile, 1)
    customer = lambda: dict(next(b for b in freight_agreement.build(shipment, profile).sections[0].blocks if b.title == "Customer:").pairs)  # noqa: E731
    assert "VAT Number" not in customer()
    profile.vat_number = "GB 123 4567 89"
    db.commit()
    assert customer()["VAT Number"] == "GB 123 4567 89"
    profile.vat_number = "  "
    db.commit()
    assert "VAT Number" not in customer()


def bread_baskets(db, incoterm="EXW", **order_fields) -> PurchaseOrder:
    """BPB-2P-O × 600 at $2.60 and BPB-4P-OO × 150 sets of 2 at $5.20; EXW with free delivery to
    the forwarder; 50% deposit. Everything the agreement needs is filled in."""
    single = Sku(seller_sku="BPB-2P-O", asin="B0BPB2PO01", fnsku="X0BPB2PO01", gtin="5065025105098", gtin_type="EAN", title="Homiely Bread Proofing Basket Oval 10 inch …")
    pair = Sku(seller_sku="BPB-4P-OO", asin="B0BPB4PO01", fnsku="X0BPB4PO01", gtin="5065025105081", pack_qty=2, title="Homiely Set of 2 …")
    supplier = Supplier(type="goods", name="Henan Jinhong", company="Henan Jinhong Trading Co., Ltd.",
                        address="No. 98 Xuesong Road, High-tech Zone", city="Zhengzhou", country="China",
                        registration_number="91410100MA9F1A2B3C", representative_name="Jet Gu",
                        representative_title="Sales Manager")
    db.add_all([single, pair, supplier])
    company(db)
    db.flush()
    fields = dict(po_number="PO-2026-001", year=2026, seq=1, supplier_id=supplier.id, order_date=date(2026, 9, 5),
                  currency="USD", status="in_production", incoterm=incoterm,
                  free_delivery_to_forwarder=True if incoterm == "EXW" else None, deposit_type="percent",
                  deposit_value=Decimal("50"), lead_time_days=8, domestic_delivery_days="2-3",
                  customisation="Homiely logo printing on the linen cover of each basket",
                  packaging_notes="Each unit is packed in one OPP bag.")
    fields.update(order_fields)
    order = PurchaseOrder(**fields)
    detail = dict(material="Rattan", colour="Beige / Light Brown", size="26 × 15 × 9 cm", carton_length_cm=52,
                  carton_width_cm=52, carton_height_cm=52, carton_weight_kg=Decimal("13"))
    order.lines.append(PurchaseOrderLine(position=0, sku_id=single.id, units=600, unit_price=Decimal("2.60"),
                                         product_name='10" Single Oval Bread Basket', units_per_carton=60, **detail))
    order.lines.append(PurchaseOrderLine(position=1, sku_id=pair.id, units=150, unit_price=Decimal("5.20"),
                                         product_name='Set of 2, 10" Oval Bread Baskets', units_per_carton=30, **detail))
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def docx_text(data: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    parts.extend(p.text for p in document.sections[0].footer.paragraphs)
    return "\n".join(parts)


def test_bread_basket_agreement_comes_from_the_data(db):
    order = bread_baskets(db)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    assert doc.figures["total"] == Decimal("2340.00") and doc.figures["line_totals"] == [Decimal("1560.00"), Decimal("780.00")]
    assert doc.figures["deposit"] + doc.figures["balance"] == doc.figures["total"]
    html = unescape(agreement.html(doc))
    for text in [
        "Supplier Agreement", "Agreement No. PO-2026-001", "Effective date 05 September 2026",
        # parties
        "Henan Jinhong Trading Co., Ltd.", "No. 98 Xuesong Road, High-tech Zone, Zhengzhou, China", "91410100MA9F1A2B3C",
        "Shopping Centre Limited (trading as Homiely)", "16 Robert Road, Coventry, CV7 9GU, United Kingdom", "15760287",
        "Freight forwarder", "To be advised by the Buyer in writing",
        # products: short names, colour, size, material, quantities (sets × pack = pieces)
        '10" Single Oval Bread Basket', "Rattan", "Beige / Light Brown", "26 × 15 × 9 cm", "600 units",
        "150 sets × 2 = 300 pieces", "Homiely logo printing on the linen cover of each basket",
        # pricing
        "USD 2.60", "USD 5.20", "USD 1,560.00", "USD 780.00", "Order total", "USD 2,340.00", "Sample cost", "N/A",
        PAYMENT, "All amounts are in USD.",
        # manufacturing and delivery
        "8 days from receipt of the deposit.", "EXW (Incoterms® 2020) – Zhengzhou, China",
        "with the Supplier delivering the goods free of charge",
        "within 2-3 business days of the goods being ready",
        # packaging and labelling
        "Each unit is packed in one OPP bag.", "52 × 52 × 52", "No side of a carton shall be longer than 60 cm.",
        '"Heavy Package" label to five sides', BARCODE_SINGLE, BARCODE_SET,
        # terms: only the EXW shipping clause; governing law
        "the Buyer is responsible for export, freight, insurance and import", "governed by the laws of England and Wales",
        "replace them at its own cost or refund their price", "must be in writing and signed by both Parties",
        # signatures and footer
        "Sam Owner", "Director", "Jet Gu", "Sales Manager", "Authorised signatory", "Signature", "Company stamp",
        "PO-2026-001 · Supplier Agreement · Page ", "End of Agreement",
    ]:
        assert text in html, text
    assert "terms version" not in html.lower()  # the version is tracked on the Templates page, not printed
    assert "The goods are sold FOB" not in html and "Labelling fee" not in html and "Platform fee" not in html
    assert "Homiely Bread Proofing Basket Oval" not in html  # the short name, not the Amazon title
    cartons = [row[-1] for row in doc.sections[4].blocks[1].table.rows]
    assert cartons == ["10", "5"]  # 600 / 60 and 150 / 30


def test_word_and_pdf_say_the_same(db):
    order = bread_baskets(db)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    text = docx_text(agreement.docx(doc))
    for expected in [PAYMENT, "USD 2,340.00", "150 sets × 2 = 300 pieces", BARCODE_SINGLE, BARCODE_SET,
                     "To be advised by the Buyer in writing", "governed by the laws of England and Wales",
                     "PO-2026-001 · Supplier Agreement · Page", "Jet Gu", "Authorised signatory", "Company stamp"]:
        assert expected in text, expected
    assert "terms version" not in text.lower()  # tracked on the Templates page, not printed
    assert agreement.pdf(doc).startswith(b"%PDF")


def test_generating_stores_pdf_and_word_and_logs_it(logged_in, db):
    order = bread_baskets(db)
    page = logged_in.get(f"/orders/{order.id}").text
    assert 'id="agreement"' in page and "data-generate-agreement" in page and 'data-check="missing"' not in page
    preview = logged_in.get(f"/orders/{order.id}/agreement/preview")
    assert preview.status_code == 200 and PAYMENT in unescape(preview.text)
    assert logged_in.post(f"/orders/{order.id}/agreement", follow_redirects=False).status_code == 303
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    files = sorted(a.filename for a in order.attachments)
    assert len(files) == 2 and files[0].startswith("Supplier Agreement PO-2026-001 ")
    assert {f.rsplit(".", 1)[1] for f in files} == {"pdf", "docx"}
    word = next(a for a in order.attachments if a.filename.endswith(".docx"))
    response = logged_in.get(f"/orders/{order.id}/attachments/{word.id}")
    assert response.status_code == 200 and "wordprocessingml" in response.headers["content-type"]
    assert PAYMENT in docx_text(response.content)
    assert any(a.message.startswith("Supplier Agreement generated (standard terms version 0)") for a in order.activity)
    assert files[0] in logged_in.get(f"/orders/{order.id}").text  # listed on the panel


def test_ddp_orders_are_not_this_template(logged_in, db):
    """DDP orders have their own (tests/test_ddp_agreement.py): this one refuses them, and the
    order page shows the DDP checklist instead (blocked until the DDP details are in)."""
    order = bread_baskets(db, incoterm="DDP")
    with pytest.raises(agreement.AgreementError, match="DDP orders have their own"):
        agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    page = logged_in.get(f"/orders/{order.id}").text
    assert "data-ddp-agreement" in page and "Importer of record" in page and "data-generate-agreement" not in page
    logged_in.post(f"/orders/{order.id}/agreement")
    assert logged_in.get(f"/orders/{order.id}/agreement/preview").status_code == 409
    db.expire_all()
    assert db.get(PurchaseOrder, order.id).attachments == []


def test_the_checklist_blocks_an_incomplete_order(logged_in, db):
    order = bread_baskets(db)
    order.supplier.registration_number = None
    order.lines[0].material = None
    order.lines[1].units_per_carton = None
    order.deposit_value = None
    db.commit()
    checks = {c.label: c for c in agreement.checklist(order, db.get(CompanyProfile, 1))}
    for label in ("Supplier: business registration number", "Every line: product name, colour, size and material",
                  "Deposit"):
        assert not checks[label].ok, label
    assert "BPB-2P-O: material" in checks["Every line: product name, colour, size and material"].detail
    with pytest.raises(agreement.AgreementError, match="Deposit amount or percentage is required"):
        agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    page = unescape(logged_in.get(f"/orders/{order.id}").text)
    assert "3 things to fill in before the agreement can be made" in page and "data-generate-agreement" not in page
    assert f'href="/suppliers/{order.supplier_id}/edit"' in page  # where to fix it
    logged_in.post(f"/orders/{order.id}/agreement")
    db.expire_all()
    assert db.get(PurchaseOrder, order.id).attachments == []


def test_a_registration_number_that_isnt_18_characters_is_only_a_warning(logged_in, db):
    order = bread_baskets(db)
    order.supplier.registration_number = "15038330893"
    db.commit()
    checks = agreement.checklist(order, db.get(CompanyProfile, 1))
    [warning] = [c for c in checks if c.warning]
    assert "11 characters" in warning.detail and agreement.ready(checks)
    # Saving a supplier with a short number works, with a note.
    page = logged_in.post(f"/suppliers/{order.supplier_id}/edit",
                          data={"type": "goods", "name": "Henan Jinhong", "country": "China", "registration_number": "123"}).text
    assert "Check: The USCC has 3 characters; a Chinese USCC has 18." in unescape(page)
    db.expire_all()
    assert db.get(Supplier, order.supplier_id).registration_number == "123"


def test_fob_uses_the_port_and_its_own_clause(db):
    order = bread_baskets(db, incoterm="FOB")
    checks = {c.label: c.ok for c in agreement.checklist(order, db.get(CompanyProfile, 1))}
    assert checks["Port of loading (FOB)"] is False
    order.port_of_loading = "Ningbo"
    db.commit()
    html = unescape(agreement.html(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())))
    assert "FOB (Incoterms® 2020) – Ningbo, China." in html and "handles export clearance" in html
    assert "The goods are sold EXW" not in html and "Freight forwarder" not in html


def test_fees_and_sample_cost_are_in_the_total(db):
    order = bread_baskets(db, labelling_fee=Decimal("25"), sample_cost=Decimal("40"))
    assert order.total_value == Decimal("2405.00") and order.deposit_amount == Decimal("1202.50")
    html = unescape(agreement.html(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())))
    for text in ["Labelling fee", "USD 25.00", "Sample cost", "USD 40.00", "USD 2,405.00",
                 "50% deposit (USD 1,202.50) payable on signing this Agreement; balance (USD 1,202.50) payable before shipment."]:
        assert text in html, text


def test_balance_terms_wording(db):
    order = bread_baskets(db, balance_terms="against_bl", deposit_type="amount", deposit_value=Decimal("1000"))
    html = unescape(agreement.html(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())))
    assert ("Deposit of USD 1,000.00 payable on signing this Agreement; balance (USD 1,340.00) payable against a copy "
            "of the Bill of Lading.") in html


def test_terms_are_edited_in_templates_and_version_stamped(logged_in, as_admin, db):
    order = bread_baskets(db)
    page = logged_in.get("/templates").text
    assert 'id="supplier"' in page and "the standard wording" in page
    clauses = {key: text for key, (_, text) in agreement.TERMS.items()}
    clauses["governing_law"] = "This Agreement is governed by the laws of England and Wales. Courts of London."
    assert as_admin.post("/templates/supplier", data=clauses).status_code == 403
    assert "readonly" in as_admin.get("/templates").text.split('id="supplier"')[1].split("</section>")[0]
    logged_in.post("/templates/supplier", data={**clauses, "defects": "  "})  # every clause needs text
    assert agreement.current_terms(db).version == 0
    logged_in.post("/templates/supplier", data=clauses)
    terms = agreement.current_terms(db)
    assert terms.version == 1 and terms.clauses["governing_law"].endswith("Courts of London.")
    html = unescape(agreement.html(agreement.build(order, db.get(CompanyProfile, 1), terms)))
    assert "Courts of London." in html and "terms version" not in html.lower()


def test_move_to_production_saves_the_agreement_details(logged_in, db):
    order = bread_baskets(db)
    forwarder = Supplier(type="forwarder", name="Fast Freight", company="Fast Freight Ningbo Ltd",
                         address="1 Port Road", city="Ningbo", country="China", phone="+86 574 1234")
    db.add(forwarder)
    db.commit()
    lines = [(line.sku, line.units, str(line.unit_price)) for line in order.lines]
    data = order_form(order.supplier, lines, incoterm="EXW", free_delivery="yes", forwarder_id=str(forwarder.id),
                      lead_time_days="12", domestic_delivery_days="3", balance_terms="on_delivery", sample_cost="15",
                      deposit_value="50", order_date="2026-09-05")
    data.update(line_name=["Single basket", "Basket pair"], line_material=["Rattan", "Cane"],
                line_colour=["Natural", "Natural"], line_size=["26 cm", "26 cm"],
                line_per_carton=["60", "30"], line_length=["52", "52"], line_width=["52", "52"],
                line_height=["52", "52"], line_weight=["13", "13"])
    response = logged_in.post(f"/orders/{order.id}/edit", data=data, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert (order.forwarder_id, order.lead_time_days, order.domestic_delivery_days, order.balance_terms, order.sample_cost) == (
        forwarder.id, 12, "3", "on_delivery", Decimal("15.00"))
    assert [(line.product_name, line.material) for line in order.lines] == [("Single basket", "Rattan"), ("Basket pair", "Cane")]
    messages = [a.message for a in order.activity]
    assert "Freight forwarder: – → Fast Freight" in messages and "BPB-4P-OO material: Rattan → Cane" in messages
    html = unescape(agreement.html(agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())))
    assert "Fast Freight Ningbo Ltd" in html and "1 Port Road, Ningbo, China" in html and "payable on delivery" in html
    # Not EXW with free delivery: no forwarder kept.
    data.update(incoterm="FOB", port_of_loading="Ningbo")
    logged_in.post(f"/orders/{order.id}/edit", data=data)
    db.expire_all()
    order = db.get(PurchaseOrder, order.id)
    assert order.forwarder_id is None and order.port_of_loading == "Ningbo"


def test_lead_time_is_prefilled_from_the_dates(logged_in, db):
    order = bread_baskets(db, lead_time_days=None, expected_ready_date=date(2026, 9, 25))
    form = logged_in.get(f"/orders/{order.id}/edit").text
    assert 'name="lead_time_days" value="20"' in form


def test_catalog_material():
    from app.services import amazon

    uk = amazon.MARKETPLACES["UK"].marketplace_id
    info = amazon.parse_catalog_item({"asin": "B0X", "attributes": {"material": [{"value": "Rattan", "marketplace_id": uk}]}}, "UK")
    assert info.material == "Rattan"
    assert amazon.parse_catalog_item({"asin": "B0Y"}, "UK").material is None


@pytest.mark.parametrize("free,port", [(False, None), (True, None), (False, "Ningbo")])
def test_shipping_terms_match_responsibilities(db, free, port):
    order = bread_baskets(db, incoterm="FOB" if port else "EXW", free_delivery_to_forwarder=free,
                          port_of_loading=port)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    shipping = doc.sections[3].blocks[1].bullets
    responsibilities = next(b.bullets for b in doc.sections[5].blocks if b.title == "Shipping responsibilities")
    assert shipping == responsibilities
    wording = " ".join(shipping)
    if port:
        assert "FOB (Incoterms® 2020) – Ningbo, China." in wording
        assert "handles export clearance" in wording and "business days" not in wording
    elif free:
        assert "free of charge" in wording and "to be advised by the Buyer in writing" in wording
        assert "within 2-3 business days" in wording
    else:
        assert "EXW (Incoterms® 2020) – Zhengzhou, China." in wording
        assert "collection, export, freight, insurance and import" in wording
        assert "business days" not in wording and "free of charge" not in wording


@pytest.mark.parametrize("terms,wording", list(agreement.BALANCE_WORDING.items()))
def test_percentage_deposit_balance_rule(db, terms, wording):
    order = bread_baskets(db, balance_terms=terms)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    assert f"balance (USD 1,170.00) payable {wording}." in unescape(agreement.html(doc))
    assert f"balance (USD 1,170.00) payable {wording}." in docx_text(agreement.docx(doc))


@pytest.mark.parametrize("missing", [1, 2])
def test_cartons_optional_for_agreement_required_for_shipment(db, missing):
    from app.services.shipments import ShipmentError, check_cartons

    order = bread_baskets(db)
    for line in order.lines[:missing]:
        line.units_per_carton = None
    assert agreement.ready(agreement.checklist(order, db.get(CompanyProfile, 1)))
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    assert agreement.CARTONS_TO_CONFIRM in unescape(agreement.html(doc))
    assert agreement.CARTONS_TO_CONFIRM in docx_text(agreement.docx(doc))
    with pytest.raises(ShipmentError, match="add its cartons"):
        check_cartons([], "Private UK")
