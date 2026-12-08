"""The Supplier Agreement for DDP orders, following the reference
(docs/reference/ddp-supplier-agreement-clauses.md): the Supplier manufactures the goods and
delivers them, duty paid, to the order's delivery destinations.

It looks exactly like the EXW / FOB Supplier Agreement (services/agreement.py): the same data
model, the same party cards, checks and signing panels, and the same two output renderers (PDF
and Word), only the clauses differ. Everything comes from the data once: `build()` works out the
parties, products, prices, fees, payment terms, lead time, shipping details, the packing list
and each destination's cartons (with addresses, FBA shipment IDs and FC codes), checks the
totals reconcile, and both outputs are drawn from that one result. The standard clauses live in
Templates → Supplier Agreement (DDP) (services/ddp_terms.py), version-stamped with the others.
Anything the order doesn't have is left out (never shown as a [placeholder]).
"""
from decimal import Decimal

from app.models import TRANSPORT_MODES, CompanyProfile, PurchaseOrder, Supplier
from app.services import agreement, dates, ddp_terms, order_charges
from app.services.agreement import (AgreementError, Block, Check, Section, Table, kg_text, long_date, money,
                                    payment_sentence, quantity_text, unit_money)
from app.services.freight_agreement import contents_text
from app.services.orders import plain_number

TITLE = agreement.TITLE  # "Supplier Agreement", as EXW / FOB (the subtitle says DDP)
SECTIONS = ("Parties to this Agreement", "Product details", "Pricing & payment terms", "Manufacturing, shipping & delivery",
            "Packaging & labelling", "Quality control & inspection", "Risk, liability & insurance", "Dispute resolution",
            "Term & termination", "Signatures")
COUNTRIES = {"amazon_uk": "the UK", "private_uk": "the UK", "amazon_fr": "France"}
MODES = {"sea": "By sea", "air": "By air", "rail": "By rail", "truck": "By truck"}
TO_BE_ADVISED = "To be advised"


def applies(order: PurchaseOrder) -> bool:
    return order.incoterm == "DDP"


def _one_line(text: str | None) -> str:
    return ", ".join(line.strip().rstrip(",") for line in (text or "").splitlines() if line.strip())


def origin(order: PurchaseOrder) -> str:
    """Where the goods ship from: the supplier's country (China, Pakistan…)."""
    return (order.supplier.country if order.supplier and order.supplier.country else "") or "the Supplier's country"


def route(order: PurchaseOrder) -> str:
    """China to the UK and France (each destination country once, in destination order)."""
    countries = list(dict.fromkeys(COUNTRIES.get(d.destination, "the destination country") for d in order.ddp_destinations))
    if not countries:
        return origin(order)
    to = countries[0] if len(countries) == 1 else ", ".join(countries[:-1]) + " and " + countries[-1]
    return f"{origin(order)} to {to}"


# ---------------------------------------------------------------- the checklist


def checklist(order: PurchaseOrder, company: CompanyProfile | None) -> list[Check]:
    """Everything the DDP agreement needs, in document order. Generating is blocked until every
    check that isn't a warning is ok."""
    edit = f"/orders/{order.id}/edit"
    checks = [Check("Incoterm DDP", applies(order), "", edit)]
    checks += agreement.common_checks(order, company)
    # Carton details: the packing list, and every unit on a delivery destination.
    checks.append(Check("Carton details (carton types)", bool(order.ddp_carton_types), "", edit))
    placed: dict[int, int] = {}
    for d in order.ddp_destinations:
        for line in d.lines:
            placed[line.sku_id] = placed.get(line.sku_id, 0) + line.units
    short = [f"{line.display_sku}: {line.units - placed.get(line.sku_id, 0):,} not placed" for line in order.lines
             if placed.get(line.sku_id, 0) < line.units]
    checks.append(Check("Every unit on a delivery destination", bool(order.ddp_destinations) and not short, "; ".join(short), edit))
    for n, d in enumerate(order.ddp_destinations, 1):
        problems = []
        if not (d.address or "").strip():
            problems.append("address")
        if d.is_amazon and not d.fba_shipment_id:
            problems.append("FBA shipment ID")
        if not d.contents and not d.received:
            problems.append("cartons")
        checks.append(Check(f"Destination {n} ({d.destination_label})", not problems, ", ".join(problems), edit))
        if d.is_amazon and not d.fc_code:
            checks.append(Check(f"Destination {n} ({d.destination_label}): FC code", False, "left out (Look up fills it in)", edit,
                                warning=True))
    checks.append(Check("Importer of record", order.importer_of_record in ddp_terms.IMPORTER_CLAUSES, "", edit))
    if order.importer_of_record == "buyer":
        checks.append(Check("Company profile: EORI number (we're the importer of record)",
                            bool(company and (company.eori_number or "").strip()), "", "/settings#company"))
    checks.append(Check("Transport mode", order.ddp_transport_mode in TRANSPORT_MODES, "", edit))
    checks.append(Check("Shipping date", order.ddp_dispatch_date is not None, "", edit))
    if not (order.ddp_vessel or "").strip():
        checks.append(Check("Vessel / flight", False, f"shown as \"{TO_BE_ADVISED}\"", edit, warning=True))
    checks += agreement.barcode_checks(order)
    return checks


def ready(checks: list[Check]) -> bool:
    return agreement.ready(checks)


# ---------------------------------------------------------------- the document


def _cm(t) -> str:
    return f"{plain_number(t.length_cm)} × {plain_number(t.width_cm)} × {plain_number(t.height_cm)}"


def _cbm(t, cartons: int) -> str:
    return f"{(t.length_cm * t.width_cm * t.height_cm * cartons / Decimal(1_000_000)).quantize(Decimal('0.001')):.3f}"


def _clause(title: str, lines: list[str]) -> Block:
    """A clause as the reference lays it out: one paragraph on its own; an opening sentence with
    its list ("- " points) as a paragraph and bullets; otherwise bullets."""
    if len(lines) == 1:
        return Block(title, intro=lines)
    if lines and not lines[0].startswith("- ") and all(line.startswith("- ") for line in lines[1:]):
        return Block(title, intro=[lines[0]], bullets=[line[2:].strip() for line in lines[1:]])
    return Block(title, bullets=lines)


def build(order: PurchaseOrder, company: CompanyProfile | None, terms: agreement.Terms) -> agreement.Agreement:
    """The whole DDP agreement from the data. Raises AgreementError if it doesn't apply, isn't
    complete, or its figures don't reconcile."""
    if not applies(order):
        raise AgreementError("This agreement is for DDP orders.")
    checks = checklist(order, company)
    if not ready(checks):
        if order.deposit_value is None:
            raise AgreementError("Deposit amount or percentage is required before generating the Supplier Agreement.")
        missing = [c.label + (f" ({c.detail})" if c.detail else "") for c in checks if not (c.ok or c.warning)]
        raise AgreementError("Not ready: " + "; ".join(missing) + ".")
    company = company or CompanyProfile()
    supplier: Supplier = order.supplier
    currency = order.currency
    lines = list(order.lines)
    eori = (company.eori_number or "").strip()
    values = {"origin": origin(order), "eori": f" ({eori})" if eori else ""}
    # The importer-of-record clause for the order's choice (its own placeholders filled first).
    values["importer"] = agreement.fill(" ".join(terms.bullets(ddp_terms.IMPORTER_CLAUSES[order.importer_of_record])), values)

    def clause(key: str) -> list[str]:
        return [agreement.fill(line, values) for line in terms.bullets(key)]

    # ---- figures, once, from the data, and checked
    line_totals = [line.line_total for line in lines]
    goods = sum(line_totals, Decimal("0"))
    labelling, platform, sample = order.labelling_fee_amount, order.platform_fee_amount, order.sample_cost or Decimal("0")
    vat, misc = order.vat_amount, order.misc_amount
    total = goods + labelling + platform + sample + vat + misc
    deposit, balance = order.deposit_amount, order.balance_amount
    if goods != order.goods_total or total != order.total_value:
        raise AgreementError("The line totals and fees don't add up to the order total: check the order.")
    if deposit + balance != total:
        raise AgreementError("The deposit and balance don't add up to the order total: check the order.")
    types = list(order.ddp_carton_types)
    cartons = sum(t.cartons for t in types)
    units = sum(t.units for t in types)
    gross = sum((t.total_weight for t in types), Decimal("0"))
    cbm = sum((t.cbm for t in types), Decimal("0"))
    placed = sum(d.total_cartons for d in order.ddp_destinations)
    if placed != cartons:
        raise AgreementError("The cartons on the delivery destinations don't add up to the packing list: check the order.")
    figures = {"goods": goods, "labelling": labelling, "platform": platform, "sample": sample, "vat": vat, "misc": misc,
               "total": total, "deposit": deposit, "balance": balance, "line_totals": line_totals,
               "cartons": cartons, "units": units, "gross_kg": gross, "cbm": cbm}

    # ---- 1. parties
    supplier_rows = agreement.supplier_party(supplier)
    contact = " · ".join(x for x in [supplier.contact_person, supplier.phone, supplier.email] if x)
    if contact:
        supplier_rows.append(("Contact", contact))
    buyer_rows = agreement.buyer_party(company)
    if eori:
        buyer_rows.append(("EORI number", eori))
    if company.phone or company.email:
        buyer_rows.append(("Contact", " · ".join(x for x in [company.phone, company.email] if x)))
    parties = Section(SECTIONS[0], " ".join(clause("ddp_parties")), [
        Block("Supplier", pairs=supplier_rows), Block("Buyer", pairs=buyer_rows),
        Block("", intro=["Collectively referred to as the \"Parties\"."]),
    ], layout="parties")

    # ---- 2. product details
    product_table = Table(["SKU", "Product name", "Material", "Size", "Colour", "Quantity"],
                          [[line.display_sku, agreement._line_name(line), line.material, line.size, line.colour, quantity_text(line)]
                           for line in lines], widths=[15, 23, 14, 14, 14, 20])
    custom = [line.strip() for line in (order.customisation or "").splitlines() if line.strip()]
    products = Section(SECTIONS[1], blocks=[
        Block("Products", intro=clause("ddp_goods"), table=product_table),
        Block("Customisation requirements", bullets=custom or ["None."]),
        _clause("Specifications", clause("ddp_specifications")),
    ])

    # ---- 3. pricing & payment terms (fees, VAT and charges only when the order has them)
    rows = [[line.display_sku, f"{line.units:,}", unit_money(currency, line.unit_price), money(currency, total_)]
            for line, total_ in zip(lines, line_totals)]
    if labelling > 0:
        rows.append(["Labelling fee", "", "", money(currency, labelling)])
    if platform > 0:
        label = f"Platform fee ({plain_number(order.platform_fee)}% of the goods)" if order.platform_fee_type == "percent" else "Platform fee"
        rows.append([label, "", "", money(currency, platform)])
    if sample > 0:
        rows.append(["Sample cost", "", "", money(currency, sample)])
    for prefix, title in (("vat", "VAT"), ("misc", "Miscellaneous charges")):
        charge = getattr(order, f"{prefix}_charge")
        amount = vat if prefix == "vat" else misc
        if not charge.enabled or amount <= 0:
            continue
        what = f": {charge.description}" if prefix == "misc" and charge.description else ""
        rows.append([f"{title}{what} ({order_charges.text(charge.kind, charge.value, currency, amount, charge.rate, charge.rate_day)})",
                     "", "", money(currency, amount)])
    price_table = Table(["SKU", "Units", "Unit price (DDP)", "Line total"], rows,
                        total=["Grand total", "", "", money(currency, total)], widths=[46, 14, 18, 22])
    through = " through the Alibaba payment platform" if "alibaba." in (order.alibaba_url or "").lower() else ""
    pricing = Section(SECTIONS[2], blocks=[
        Block("DDP unit prices", table=price_table),
        _clause("All-inclusive DDP price", clause("ddp_all_inclusive")),
        Block("Payment terms", bullets=[payment_sentence(order, deposit, balance), f"Payment shall be made{through} in {currency}."]),
        _clause("Price guarantee", clause("ddp_price_guarantee")),
    ])

    # ---- 4. manufacturing, shipping & delivery
    ready_text = f" (expected ready date: {long_date(order.expected_ready_date)}" + (", estimated" if order.ready_is_estimate else "") + ")" \
        if order.expected_ready_date else ""
    lead = f"The Goods shall be ready within {order.lead_time_days} days of the Supplier receiving the deposit{ready_text}."
    destinations = list(order.ddp_destinations)
    method = [("Shipping terms", "DDP (Incoterms® 2020), delivered to each address in 4.4"),
              ("Transport mode", MODES[order.ddp_transport_mode]),
              ("Vessel / flight", (order.ddp_vessel or "").strip() or TO_BE_ADVISED),
              ("Shipping date", long_date(order.ddp_dispatch_date))]
    method += [(f"ETA, destination {n} ({d.destination_label})", long_date(d.eta) if d.eta else dates.within_default("dispatch").capitalize())
               for n, d in enumerate(destinations, 1)]
    packing_list = Table(
        ["Type", "SKU (per carton)", "Carton size (cm)", "kg / carton", "Cartons", "Units per carton", "Units", "Gross kg", "CBM"],
        [[t.letter, contents_text(t), _cm(t), kg_text(t.weight_kg), f"{t.cartons:,}", f"{sum(n for _, n in t.per_carton):,}",
          f"{t.units:,}", kg_text(t.total_weight), f"{t.cbm:.3f}"] for t in types],
        total=["Total", "", "", "", f"{cartons:,}", "", f"{units:,}", kg_text(gross), f"{cbm:.3f}"],
        widths=[7, 19, 16, 10, 9, 10, 9, 11, 9])
    shipping = [Block("Manufacturing lead time", intro=[lead]), Block("Shipping method", pairs=method),
                Block("Packing list (carton types)", table=packing_list),
                Block("Cartons per destination", intro=clause("ddp_packing_list"))]
    for n, d in enumerate(destinations, 1):
        rows = [[c.carton_type.letter, _cm(c.carton_type), kg_text(c.carton_type.weight_kg), f"{c.cartons:,}",
                 ", ".join(f"{sku.display_sku} {per * c.cartons:,}" for sku, per in c.carton_type.per_carton),
                 kg_text(c.carton_type.weight_kg * c.cartons), _cbm(c.carton_type, c.cartons)] for c in d.contents]
        table = Table(["Carton type", "Carton size (cm)", "kg / carton", "Cartons", "Units per SKU", "Gross kg", "CBM"], rows,
                      total=["Total", "", "", f"{d.total_cartons:,}", ", ".join(f"{line.sku.display_sku} {line.units:,}" for line in d.lines),
                             kg_text(d.gross_kg), f"{d.cbm:.3f}"], widths=[10, 17, 11, 9, 27, 13, 13])
        pairs = [("Delivery address", _one_line(d.address))]
        if d.is_amazon:
            pairs.append(("FBA shipment ID", d.fba_shipment_id))
            if d.fc_code:
                pairs.append(("FC code", d.fc_code))
        shipping.append(Block("", table=table, pairs=pairs, subheading=f"Destination {n}: {d.destination_label}"))
    shipping += [_clause("Export customs clearance", clause("ddp_export")),
                 _clause("Import customs clearance, duties and taxes", clause("ddp_import")),
                 _clause("Final delivery", clause("ddp_final_delivery")),
                 _clause("Tracking & updates", clause("ddp_tracking"))]
    manufacturing = Section(SECTIONS[3], blocks=shipping)

    # ---- 5. packaging & labelling
    packaging_notes = [line.strip() for line in (order.packaging_notes or "").splitlines() if line.strip()]
    label_notes = [line.strip() for line in (order.label_notes or "").splitlines() if line.strip()]
    labelling_bullets = [agreement.barcode_line(line) for line in lines] + clause("ddp_labelling")
    if label_notes:
        labelling_bullets += [f"Labelling notes: {label_notes[0]}"] + [f"- {line}" for line in label_notes[1:]]
    packaging = Section(SECTIONS[4], blocks=[
        Block("Packaging type", bullets=packaging_notes + clause("ddp_packaging")),
        _clause("Package size", clause("ddp_package_size")),
        Block("Labelling requirements", bullets=labelling_bullets),
    ])

    # ---- 6.–10. the standard clauses
    quality = Section(SECTIONS[5], blocks=[Block("", bullets=clause("ddp_quality"))])
    risk = Section(SECTIONS[6], blocks=[_clause("Risk and insurance", clause("ddp_risk")),
                                        _clause("Shortfalls, damage and refusals", clause("ddp_shortfalls")),
                                        _clause("Late delivery", clause("ddp_late_delivery")),
                                        _clause("Force majeure", clause("ddp_force_majeure"))])
    disputes = Section(SECTIONS[7], blocks=[_clause("", clause("ddp_disputes"))])
    term = Section(SECTIONS[8], blocks=[_clause("", clause("ddp_term"))])
    signatures = Section(SECTIONS[9], " ".join(clause("ddp_signatures")), layout="signatures")

    return agreement.Agreement(order.po_number, long_date(order.order_date), terms.version,
                               [parties, products, pricing, manufacturing, packaging, quality, risk, disputes, term, signatures],
                               agreement.signing_parties(supplier, company), currency, figures,
                               subtitle=f"Delivered Duty Paid (DDP), {route(order)}")
