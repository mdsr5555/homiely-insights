"""The Freight Forwarding Service Agreement follows the reference document: same sections and
clauses in the same order, every figure from the shipment, the checklist blocks it until the
data is complete, and the clauses are edited in Settings → Agreement terms."""
import io
from decimal import Decimal as D

import pytest
from docx import Document
from sqlalchemy import select

from app.models import CompanyProfile, Shipment, Supplier
from app.services import agreement, freight, freight_agreement, freight_terms

from .test_shipments import big_order, shipment_form
from .test_supplier_agreement import company

UK_ADDRESS = "Amazon EU SARL (UK)\nPlot 1, Lyons Park, Sayer Dr\nCoventry CV5 9PF"
FR_ADDRESS = "XOR1 - Parc d'activité de l'A5\n2449 Rue Denis Papin\n77550 Réau"
STORE = "16 Robert Road\nCoventry CV7 9GU"
CARTON = (56.5, 37, 47.5, 12)


def tranbay(db):
    forwarder = Supplier(type="forwarder", name="Tranbay", company="Changsha Tranbay Supply Chain Co., Ltd.",
                         address="Units 101–102, Baohai E-commerce Logistics Center, Bao'an District", city="Shenzhen",
                         country="China", phone="+86 18073274678", registration_number="91430100MA4L000000",
                         representative_name="Simon Bush", representative_title="Sales Manager")
    db.add(forwarder)
    db.commit()
    return forwarder


def complete_shipment(client, db, **fields):
    """Three destinations (45 / 35 / 20 cartons of 56.5 × 37 × 47.5 cm at 12 kg), sea, pickup
    from the supplier at USD 30, agreed rates per destination."""
    order, orange, orange_fr = big_order(db)
    order.supplier.address, order.supplier.city, order.supplier.country = "No. 4 Shafu Road", "Shenzhen", "China"
    order.lines[1].product_name, order.lines[1].material = "Sacs Orange", "Felt"
    forwarder = tranbay(db)
    company(db).phone = "+44 7575 452148"
    db.commit()
    legs = [
        {"destination": "amazon_uk", "units": {orange: 45}, "cartons": [(45, *CARTON)], "fc_code": "BHX4",
         "address": UK_ADDRESS, "leg_eta": "08/11/2026"},
        {"destination": "amazon_fr", "units": {orange_fr: 35}, "cartons": [(35, *CARTON)], "fc_code": "XOR1",
         "fba_shipment_id": "FBA15K2X9QZ2", "address": FR_ADDRESS, "leg_eta": "13/11/2026"},
        {"destination": "private_uk", "units": {orange: 20}, "cartons": [(20, *CARTON)], "address": STORE,
         "leg_eta": "08/11/2026"},
    ]
    data = shipment_form(order, legs=legs, forwarder_id=str(forwarder.id), transport_mode="sea", vessel="Ever Given",
                         voyage="025W", dispatch_date="24/07/2026", refined_form="1", pickup_required="yes",
                         origin_address="Warehouse 101, Building B5, Jingge Technology Park\nShenzhen",
                         payment_choice="before_shipment", pickup_fee_type="fixed", pickup_fee_value="30",
                         platform_fee_type="fixed", platform_fee_value="0", platform_fee_base="freight")
    data.update({"leg-0-rate_per_kg": "1.12", "leg-1-rate_per_kg": "1.21", "leg-2-rate_per_kg": "1.24"})
    data.update(fields)
    response = client.post("/shipments/new", data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    return db.get(Shipment, int(response.headers["location"].rsplit("/", 1)[1]))


def doc_text(content: bytes) -> str:
    document = Document(io.BytesIO(content))
    cells = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    return "\n".join([p.text for p in document.paragraphs] + cells)


def test_agreement_follows_the_reference_and_reconciles(logged_in, db):
    s = complete_shipment(logged_in, db)
    profile = db.get(CompanyProfile, 1)
    assert freight_agreement.ready(freight_agreement.checklist(s, profile))
    doc = freight_agreement.build(s, profile, agreement.current_terms(db))

    # Sections and sub-headings in the reference's order.
    assert [section.title for section in doc.sections] == list(freight_agreement.SECTIONS)
    # No Goods (2.3) or Delivery Addresses (2.8) clauses any more: the packing list and each
    # destination's subsection (with its address) cover them; the rest renumber.
    assert [b.title for b in doc.sections[1].blocks if b.title] == [
        "Collection of Goods", "Cost", "Packing list (carton types)", "Cartons per destination", "Charges: As described below",
        "Shipping Method", "Payment Terms:", "Export Customs Clearance", "Import Customs Clearance", "Final Delivery"]
    assert [b.subheading for b in doc.sections[1].blocks if b.subheading] == [
        "Destination 1: Amazon UK", "Destination 2: Amazon FR", "Destination 3: Private UK"]
    assert [b.title for b in doc.sections[2].blocks] == [
        "All-Inclusive Freight Quote", "Payment Terms", "Price Guarantee & No Post-Collection Price Changes"]
    assert [b.title for b in doc.sections[3].blocks] == ["Incoterms", "Estimated Transit Times", "Tracking & Updates"]
    assert doc.title == "Freight Forwarder Agreement" and doc.subtitle == "China to the UK and France"
    assert doc.number == s.shipment_number

    # Two parties: the Customer (Company profile) and the Freight Forwarder (its supplier record).
    parties = {b.title: dict(b.pairs) for b in doc.sections[0].blocks if b.pairs}
    assert list(parties) == ["Customer:", "Freight Forwarder:"]
    collection = dict(doc.sections[1].blocks[1].pairs)
    assert collection == {"Pickup / collection address": "Warehouse 101, Building B5, Jingge Technology Park, Shenzhen"}
    assert parties["Customer:"]["Business Name"] == "Shopping Centre Limited (trading as Homiely)"
    assert parties["Customer:"]["Business Registration Number"] == "15760287"
    assert parties["Freight Forwarder:"]["Business Name"] == "Changsha Tranbay Supply Chain Co., Ltd."
    assert [(x.party, x.company, x.name) for x in doc.signatories] == [
        ("Customer", "Shopping Centre Limited", "Sam Owner"),
        ("Freight Forwarder", "Changsha Tranbay Supply Chain Co., Ltd.", "Simon Bush")]

    # Every number from one source, totals reconciled with the shipment and its costs.
    costs = freight.summary(s)
    f = doc.figures
    assert f["total"] == costs["total"] == f["freight"] + f["pickup"] + f["platform"]
    assert f["pickup"] == D("30.00") and f["leg_costs"] == [cost.cost for _, cost in costs["legs"]]
    assert (f["cartons"], f["units"]) == (100, 100) == (s.total_cartons, s.total_units)
    assert f["gross_kg"] == s.total_weight == D("1200") and f["cbm"] == s.total_cbm
    charges = next(b for b in doc.sections[1].blocks if b.title.startswith("Charges")).table
    assert [row[0] for row in charges.rows] == ["Amazon UK (45 Cartons)", "Amazon FR (35 Cartons)", "Private UK (20 Cartons)",
                                                "Platform fee", "Pickup fee"]
    assert charges.total == ["Grand Total", "", "", agreement.money("USD", costs["total"])]
    for row, (leg, cost) in zip(charges.rows, costs["legs"]):
        assert D(row[3].split()[1].replace(",", "")) == (cost.chargeable * leg.rate_per_kg).quantize(D("0.01"))
    # The packing list: a carton type per SKU (same carton), then each destination's cartons.
    packing_list = next(b for b in doc.sections[1].blocks if b.title == "Packing list (carton types)").table
    assert [(r[1], r[2], r[4]) for r in packing_list.rows] == [("BPB-2P-O", "56.5 × 37 × 47.5", "65"), ("BPB-2P-O - Fr", "56.5 × 37 × 47.5", "35")]
    assert packing_list.total[4] == "100" and packing_list.total[7] == "1,200.00"  # weights: 2 decimals
    # Each destination: its cartons (type, size, weight, cartons, units per SKU, totals), then
    # where they go (and FBA shipment ID / FC code for Amazon). No misc charges: none shown.
    destinations = [b for b in doc.sections[1].blocks if b.subheading]
    uk, fr, private = destinations
    assert [r[3] for r in uk.table.rows] == ["45"] and uk.table.total[3] == "45" and "56.5 × 37 × 47.5" in uk.table.rows[0]
    assert uk.table.rows[0][4] == "BPB-2P-O 45" and uk.table.total[5] == "540.00"
    assert dict(uk.pairs)["Delivery address"].startswith("Amazon EU SARL (UK), Plot 1")
    assert (dict(uk.pairs)["FBA shipment ID"], dict(uk.pairs)["FC code"]) == ("FBA15K2X9QZ1", "BHX4")
    assert (dict(fr.pairs)["FBA shipment ID"], dict(fr.pairs)["FC code"]) == ("FBA15K2X9QZ2", "XOR1")
    assert dict(private.pairs) == {"Delivery address": "16 Robert Road, Coventry CV7 9GU"}
    assert not any("Miscellaneous" in k for b in destinations for k, _ in b.pairs)
    method = dict(next(b for b in doc.sections[1].blocks if b.title == "Shipping Method").pairs)
    assert method == {"Transport Mode": "By sea", "Vessel": "Ever Given, voyage 025W", "Shipping Date": "24 July 2026 (Friday)"}

    # The clauses (placeholders filled), and the same words in the Word file and the PDF's HTML.
    text = doc_text(agreement.docx(doc))
    html = agreement.html(doc)
    assert "terms version" not in text.lower() and "terms version" not in html.lower()  # not printed
    for phrase in ["from China to the UK and France", "Collection of goods from the Supplier at the collection address stated below",
                   "between the Freight Forwarder and the Customer",
                   "in accordance with the payment terms stated in this Agreement", "Heavy Package",
                   "arrived in the destination country", "IN WITNESS WHEREOF", "Simon Bush", "Before Shipment",
                   "Collectively referred to as the"]:
        assert phrase in text and phrase.replace('"', "&#34;") in html.replace("&quot;", "&#34;"), phrase
    headings = [p.text for p in Document(io.BytesIO(agreement.docx(doc))).paragraphs if p.style.name == "Heading 1"]
    assert headings == [f"{n}. {name}" for n, name in enumerate(freight_agreement.SECTIONS, 1)]
    assert "{" not in text  # every placeholder filled
    # Every standard clause, in the reference's order.
    starts = [text.index(default.split("{")[0][:90]) for _, default in freight_terms.TERMS.values()]
    assert starts == sorted(starts)
    assert f"{s.shipment_number} · Freight Forwarder Agreement · Page" in "\n".join(
        p.text for p in Document(io.BytesIO(agreement.docx(doc))).sections[0].footer.paragraphs)
    assert "counter(pages)" in html and s.shipment_number in html


def test_checklist_blocks_until_complete(logged_in, db):
    s = complete_shipment(logged_in, db)
    profile = db.get(CompanyProfile, 1)
    s.forwarder.representative_name = None
    s.legs[0].fc_code = None
    s.payment_terms = None
    db.commit()
    checks = freight_agreement.checklist(s, profile)
    missing = [c.label for c in checks if not (c.ok or c.warning)]
    assert missing == ["Forwarder: authorised representative", "Destination 1 (Amazon UK)", "Agreed payment terms"]
    with pytest.raises(agreement.AgreementError, match="Not ready"):
        freight_agreement.build(s, profile)
    page = logged_in.get(f"/shipments/{s.id}").text
    assert "data-agreement-blocked" in page and f"/shipments/{s.id}/agreement/pdf" not in page
    refused = logged_in.post(f"/shipments/{s.id}/agreement/docx", follow_redirects=False)
    assert refused.status_code == 303


def test_one_forwarder_per_agreement(logged_in, db):
    s = complete_shipment(logged_in, db)
    other = Supplier(type="forwarder", name="Second Freight")
    db.add(other)
    db.flush()
    s.legs[1].forwarder_id = other.id
    db.commit()
    db.expire_all()
    s = db.get(Shipment, s.id)
    check = next(c for c in freight_agreement.checklist(s, db.get(CompanyProfile, 1)) if c.label.startswith("Every destination"))
    assert not check.ok and "Second Freight" in check.detail


def test_two_parties_only_and_no_pickup_fee_without_pickup(logged_in, db):
    s = complete_shipment(logged_in, db, pickup_required="no")
    doc = freight_agreement.build(s, db.get(CompanyProfile, 1))
    text = doc_text(agreement.docx(doc)) + agreement.html(doc)
    for gone in ("Old Freight Forwarder", "New Freight Forwarder", "old freight forwarder", "new freight forwarder"):
        assert gone not in text
    for _, clause in freight_terms.TERMS.values():
        assert "Old Freight" not in clause and "New Freight" not in clause
    assert [x.party for x in doc.signatories] == ["Customer", "Freight Forwarder"]
    charges = next(b for b in doc.sections[1].blocks if b.title.startswith("Charges")).table
    assert [row[0] for row in charges.rows][-1] == "Platform fee"  # no pickup, no pickup fee row
    assert doc.figures["pickup"] == 0 and doc.figures["total"] == doc.figures["freight"] + doc.figures["platform"]
    assert dict(doc.sections[1].blocks[1].pairs)["Pickup / collection address"] == freight_agreement.NO_PICKUP


def test_saved_clauses_with_old_placeholders_still_read_well(logged_in, db):
    import json
    from app.models import AgreementTerms
    s = complete_shipment(logged_in, db)
    clauses = dict(agreement.default_terms().clauses)
    clauses["ff_collection"] = "Collection of goods from {collection_party} at the address stated above."
    db.add(AgreementTerms(version=1, clauses=json.dumps(clauses), created_by="Earlier version"))
    db.commit()
    terms = agreement.current_terms(db)
    assert terms.clauses["ff_collection"] == "Collection of goods from the Supplier at the address stated above."
    assert "{" not in doc_text(agreement.docx(freight_agreement.build(s, db.get(CompanyProfile, 1), terms)))


def test_clauses_are_edited_in_templates(logged_in, db):
    s = complete_shipment(logged_in, db)
    page = logged_in.get("/templates").text
    assert "Freight Forwarder Agreement" in page and 'name="ff_price_guarantee"' in page
    form = {key: text for key, text in agreement.current_terms(db).clauses.items() if key in freight_terms.TERMS}
    form["ff_disputes"] = "Disputes go to arbitration in London."
    form["form_token"] = "t1"
    assert logged_in.post("/templates/freight", data=form, follow_redirects=False).status_code == 303
    terms = agreement.current_terms(db)
    assert terms.version == 1 and terms.clauses["ff_disputes"] == "Disputes go to arbitration in London."
    assert terms.clauses["pricing"] == agreement.TERMS["pricing"][1]  # the supplier clauses are unchanged
    doc = freight_agreement.build(s, db.get(CompanyProfile, 1), terms)
    assert doc.terms_version == 1 and "arbitration in London" in doc_text(agreement.docx(doc))
    with pytest.raises(agreement.AgreementError, match="unknown"):
        agreement.save_terms(db, {"ff_scope": "Goods from {place}."}, "x")  # supplier placeholders aren't freight ones


def test_downloads_are_logged_and_named(logged_in, db):
    s = complete_shipment(logged_in, db)
    response = logged_in.post(f"/shipments/{s.id}/agreement/docx", follow_redirects=False)
    assert response.status_code == 200 and response.content.startswith(b"PK")
    assert f"Freight%20Forwarder%20Agreement%20{s.shipment_number}.docx" in response.headers["content-disposition"]
    page = logged_in.get(f"/shipments/{s.id}").text
    assert "data-agreement-checklist" in page and "data-agreement-blocked" not in page


def test_pdf_when_weasyprint_can_run(logged_in, db):
    try:
        from weasyprint import HTML  # noqa: F401  (needs Pango, as on the server and in CI)
    except OSError:
        pytest.skip("WeasyPrint's system libraries aren't installed here")
    s = complete_shipment(logged_in, db)
    assert agreement.pdf(freight_agreement.build(s, db.get(CompanyProfile, 1))).startswith(b"%PDF")


def test_every_default_clause_uses_known_placeholders():
    import re
    for key, (_, text) in freight_terms.TERMS.items():
        assert set(re.findall(r"\{(\w+)\}", text)) <= set(freight_terms.PLACEHOLDERS), key
