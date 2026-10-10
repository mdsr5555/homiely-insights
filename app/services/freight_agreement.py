"""The Freight Forwarding Service Agreement for a shipment, following the reference document
(docs/reference/freight-forwarder-agreement-example.docx): the same sections and clauses in
the same order, filled from the app's data.

Like the Supplier Agreement (services/agreement.py), everything comes from the data once:
`build()` works out the parties (the shipment's forwarder, the Company profile, and where the
goods are collected from), the goods, cartons, weights, CBM, charges, dates and addresses,
checks the totals reconcile, and both outputs (PDF and Word) are drawn from that one result.
The standard clauses live in Settings → Agreement terms (services/freight_terms.py), version-
stamped with the Supplier Agreement's. `checklist()` lists what's missing; generating is
blocked until it's complete.
"""
from decimal import Decimal

from app.models import CompanyProfile, Shipment, Supplier
from app.services import agreement, freight
from app.services.agreement import AgreementError, Block, Check, Section, Signatory, Table, long_date, money, unit_money
from app.services.company import missing_labels
from app.services.orders import plain_number

TITLE = "Freight Forwarding Service Agreement"
FILE_TITLE = "Freight Forwarder Agreement"
SECTIONS = ("Parties to this Agreement", "Scope of Services", "Pricing & Payment Terms", "Shipping Terms & Timeline",
            "Liability & Limitations", "Quality & Packaging Compliance", "Dispute Resolution", "Term & Termination",
            "Signatures")
COUNTRIES = {"amazon_uk": "the UK", "private_uk": "the UK", "amazon_fr": "France"}
MODES = {"sea": "By sea", "air": "By air", "rail": "By rail", "truck": "By truck"}
NOT_PROVIDED = "Not provided"


def _join(*parts) -> str:
    return ", ".join(" ".join(str(p).split()) for p in parts if p and str(p).strip())


def _one_line(text: str | None) -> str:
    return ", ".join(line.strip().rstrip(",") for line in (text or "").splitlines() if line.strip())


def _contact(party) -> str:
    return " · ".join(x for x in [getattr(party, "contact_person", None), party.phone, party.email] if x) if party else ""


def collection(shipment: Shipment) -> tuple[str, Supplier | None, str]:
    """Where the forwarder collects the goods: (block title, party, how clauses name it).
    The order's China forwarder when the supplier delivers to it (EXW with free delivery),
    otherwise the supplier."""
    order = shipment.order
    if order.incoterm == "EXW" and order.free_delivery_to_forwarder and order.forwarder is not None:
        return "Old Freight Forwarder", order.forwarder, "the Old Freight Forwarder"
    return "Supplier", order.supplier, "the Supplier"


def collection_address(shipment: Shipment, party: Supplier | None) -> str:
    if shipment.pickup_required and (shipment.origin_address or "").strip():
        return _one_line(shipment.origin_address)
    return _join(party.address, party.city, party.country) if party else ""


def route(shipment: Shipment) -> str:
    """China to the UK and France (each destination country once, in leg order)."""
    countries = list(dict.fromkeys(COUNTRIES.get(leg.destination, "the destination country") for leg in shipment.legs))
    if not countries:
        return "China"
    return "China to " + (countries[0] if len(countries) == 1 else ", ".join(countries[:-1]) + " and " + countries[-1])


def _line_details(shipment: Shipment) -> dict[int, object]:
    """Each SKU's order line (product name and material come from the order)."""
    return {line.sku_id: line for line in shipment.order.lines}


# ---------------------------------------------------------------- the checklist


def checklist(shipment: Shipment, company: CompanyProfile | None) -> list[Check]:
    """Everything the agreement needs, in document order. Generating is blocked until every
    check that isn't a warning is ok."""
    edit = f"/shipments/{shipment.id}/edit"
    checks: list[Check] = []
    forwarder = shipment.forwarder
    forwarder_edit = f"/suppliers/{forwarder.id}/edit" if forwarder else edit
    checks.append(Check("Freight forwarder chosen", forwarder is not None, "", edit))
    if forwarder is not None:
        address_ok = bool((forwarder.address or "").strip() and (forwarder.city or "").strip() and (forwarder.country or "").strip())
        checks.append(Check("Forwarder: address, city and country", address_ok, "", forwarder_edit))
        checks.append(Check("Forwarder: phone or email", bool(forwarder.phone or forwarder.email), "", forwarder_edit))
        checks.append(Check("Forwarder: authorised representative", bool((forwarder.representative_name or "").strip()), "", forwarder_edit))
        if not (forwarder.registration_number or "").strip():
            checks.append(Check("Forwarder: business registration number", False, "shown as \"Not provided\"", forwarder_edit, warning=True))
    others = sorted({leg.forwarder.name for leg in shipment.legs if leg.forwarder and leg.forwarder_id != shipment.forwarder_id})
    checks.append(Check("Every destination uses the shipment's forwarder", not others,
                        f"also {', '.join(others)}: make one agreement per forwarder" if others else "", edit))
    missing_company = missing_labels(company or CompanyProfile())
    checks.append(Check("Company profile (the Customer)", not missing_company, ", ".join(missing_company), "/settings#company"))
    title, party, _ = collection(shipment)
    party_edit = f"/suppliers/{party.id}/edit" if party else f"/orders/{shipment.order_id}/edit"
    checks.append(Check(f"{title}: business name", party is not None, "", party_edit))
    if party is not None and not _contact(party):
        checks.append(Check(f"{title}: phone or email", False, "shown as \"Not provided\"", party_edit, warning=True))
    if shipment.pickup_required:
        checks.append(Check("Collection address", bool((shipment.origin_address or "").strip()), "", edit))
    else:
        checks.append(Check(f"{title}: address", bool(collection_address(shipment, party)), "", party_edit))
    checks.append(Check("Transport mode", shipment.transport_mode in MODES, "", edit))
    checks.append(Check("Dispatch date", shipment.dispatch_date is not None, "", edit))
    if not (shipment.vessel or "").strip():
        checks.append(Check("Vessel", False, "shown as \"To be advised\"", edit, warning=True))
    details = _line_details(shipment)
    gaps = sorted({line.display_sku for line in shipment.lines
                   if not ((getattr(details.get(line.sku_id), "product_name", None) or line.sku.display_name or "").strip()
                           and (getattr(details.get(line.sku_id), "material", None) or "").strip())})
    checks.append(Check("Goods: product name and material on the order", not gaps, ", ".join(gaps), f"/orders/{shipment.order_id}/edit"))
    for n, leg in enumerate(shipment.legs, 1):
        name = f"Destination {n} ({leg.destination_label})"
        problems = []
        if not (leg.address or "").strip():
            problems.append("address")
        if leg.is_amazon and not leg.fba_shipment_id:
            problems.append("FBA shipment ID")
        if leg.is_amazon and not leg.fc_code:
            problems.append("FC code")
        if leg.eta is None:
            problems.append("ETA")
        if not leg.cartons or any(None in (c.length_cm, c.width_cm, c.height_cm, c.weight_kg) for c in leg.cartons):
            problems.append("carton sizes and weights")
        if not leg.total_units:
            problems.append("contents")
        if leg.rate_per_kg is None:
            problems.append("agreed rate")
        checks.append(Check(name, not problems, ", ".join(problems), edit))
    checks.append(Check("Agreed payment terms", bool((shipment.payment_terms or "").strip()), "", edit))
    return checks


def ready(checks: list[Check]) -> bool:
    return agreement.ready(checks)


# ---------------------------------------------------------------- the document


def _days(start, end) -> str:
    days = (end - start).days
    return f"{days} day{'s' if days != 1 else ''} after dispatch"


def _day(value) -> str:
    """24 July 2026 (Friday)"""
    return f"{value.day} {value:%B %Y} ({value:%A})"


def build(shipment: Shipment, company: CompanyProfile | None, terms: agreement.Terms | None = None,
          effective=None) -> agreement.Agreement:
    """The whole agreement from the data. Raises AgreementError if it isn't complete or its
    figures don't reconcile. `effective`: the effective date (default today)."""
    from app.services.sales import local_today

    checks = checklist(shipment, company)
    if not ready(checks):
        raise AgreementError("Not ready: " + "; ".join(f"{c.label}" + (f" ({c.detail})" if c.detail else "")
                                                       for c in checks if not (c.ok or c.warning)) + ".")
    terms = terms or agreement.default_terms()
    effective = effective or local_today()
    forwarder: Supplier = shipment.forwarder
    company = company or CompanyProfile()
    old_title, party, party_name = collection(shipment)
    forwarder_party = "New Freight Forwarder" if old_title == "Old Freight Forwarder" else "Freight Forwarder"
    values = {"route": route(shipment), "collection_party": party_name, "forwarder_party": forwarder_party}

    def clause(key: str) -> list[str]:
        return [agreement.fill(line, values) for line in terms.bullets(key)]

    # ---- figures, once, from the data, and checked
    costs = freight.summary(shipment)
    if not costs["complete"]:
        raise AgreementError("Enter an agreed USD/kg rate for every destination before making the agreement.")
    leg_costs = [cost for _, cost in costs["legs"]]
    freight_total = sum((c.cost for c in leg_costs), Decimal("0"))
    total = freight_total + costs["pickup"] + costs["platform"]
    if freight_total != costs["freight"] or total != costs["total"]:
        raise AgreementError("The destination charges and fees don't add up to the shipment total: check the shipment.")
    cartons = sum(leg.total_cartons for leg in shipment.legs)
    gross = sum((leg.total_weight for leg in shipment.legs), Decimal("0"))
    cbm = sum((leg.total_cbm for leg in shipment.legs), Decimal("0"))
    units = sum(leg.total_units for leg in shipment.legs)
    if (cartons, gross, cbm, units) != (shipment.total_cartons, shipment.total_weight, shipment.total_cbm, shipment.total_units):
        raise AgreementError("The carton, weight and CBM totals don't reconcile: check the shipment.")
    figures = {"freight": freight_total, "pickup": costs["pickup"], "platform": costs["platform"], "total": total,
               "leg_costs": [c.cost for c in leg_costs], "chargeable": [c.chargeable for c in leg_costs],
               "cartons": cartons, "gross_kg": gross, "cbm": cbm, "units": units}

    # ---- 1. parties
    party_rows = [("Business Name", (party.company or party.name) if party else NOT_PROVIDED),
                  ("Address", collection_address(shipment, party) or NOT_PROVIDED),
                  ("Business Registration Number", (party.registration_number or "").strip() or NOT_PROVIDED if party else NOT_PROVIDED),
                  ("Contact", _contact(party) or NOT_PROVIDED)]
    customer_name = company.legal_name + (f" (trading as {company.trading_name})" if company.trading_name else "")
    customer_rows = [("Business Name", customer_name),
                     ("Address", _join(company.address, company.city, company.postcode, company.country)),
                     ("Business Registration Number", company.company_number),
                     ("Contact", " · ".join(x for x in [company.phone, company.email] if x) or NOT_PROVIDED)]
    forwarder_rows = [("Business Name", forwarder.company or forwarder.name),
                      ("Address", _join(forwarder.address, forwarder.city, forwarder.country)),
                      ("Business Registration Number", (forwarder.registration_number or "").strip() or NOT_PROVIDED),
                      ("Contact", _contact(forwarder))]
    parties = Section(SECTIONS[0], " ".join(clause("ff_parties")), [
        Block(old_title + ":", pairs=party_rows), Block("Customer:", pairs=customer_rows),
        Block(forwarder_party + ":", pairs=forwarder_rows),
        Block("", intro=["Collectively referred to as the \"Parties.\""]),
    ])

    # ---- 2. scope of services
    details = _line_details(shipment)
    goods_rows, seen = [], set()
    for line in shipment.lines:
        if line.sku_id in seen:
            continue
        seen.add(line.sku_id)
        order_line = details.get(line.sku_id)
        shipped = sum(l.units for l in shipment.lines if l.sku_id == line.sku_id)
        goods_rows.append([line.display_sku, (getattr(order_line, "product_name", None) or line.sku.display_name or "").strip(),
                           (order_line.material or "").strip(), f"{shipped:,}"])
    carton_rows = []
    for leg in shipment.legs:
        for group in leg.cartons:
            carton_rows.append([leg.destination_label, f"{group.cartons:,}",
                                f"{plain_number(group.length_cm)} × {plain_number(group.width_cm)} × {plain_number(group.height_cm)}",
                                plain_number(group.weight_kg), plain_number(group.total_weight), f"{group.cbm:.3f}"])
    goods = Block("Goods:", table=Table(["SKU", "Name", "Material", "Units"], goods_rows, widths=[20, 40, 24, 16]))
    carton_block = Block("Cartons", table=Table(
        ["Destination", "Cartons", "Carton size (cm)", "kg / carton", "Gross kg", "CBM"], carton_rows,
        total=["Total", f"{cartons:,}", "", "", plain_number(gross), f"{cbm:.3f}"], widths=[22, 12, 24, 14, 14, 14]))
    charge_rows = [[f"{leg.destination_label} ({leg.total_cartons:,} Cartons)", unit_money("USD", leg.rate_per_kg),
                    plain_number(cost.chargeable.quantize(Decimal("0.001"))), money("USD", cost.cost)] for leg, cost in costs["legs"]]
    platform_label = (f"Platform fee ({plain_number(shipment.platform_fee_value)}% of freight)"
                      if shipment.platform_fee_type == "percent" else "Platform fee")
    pickup_label = (f"Pickup fee ({plain_number(shipment.pickup_fee_value)}% of freight)"
                    if shipment.pickup_fee_type == "percent" else "Pickup fee")
    charge_rows += [[platform_label, "", "", money("USD", costs["platform"])], [pickup_label, "", "", money("USD", costs["pickup"])]]
    charges = Block("Charges: As described below", table=Table(["Delivery To", "Rate/kg", "Weight (kg)", "Total"], charge_rows,
                    total=["Grand Total", "", "", money("USD", total)], widths=[40, 18, 18, 24]),
                    bullets=["Weight is the agreed chargeable weight for each destination."])
    mode = MODES[shipment.transport_mode]
    vessel = _join(shipment.vessel, shipment.voyage and f"voyage {shipment.voyage}") or "To be advised"
    method = Block("Shipping Method", pairs=[("Transport Mode", mode), ("Vessel", vessel),
                                             ("Shipping Date", _day(shipment.dispatch_date))],
                   bullets=[f"ETA for {leg.destination_label} = {_day(leg.eta)} ({_days(shipment.dispatch_date, leg.eta)})"
                            for leg in shipment.legs])
    addresses = []
    for leg in shipment.legs:
        ids = ", ".join(x for x in [leg.fba_shipment_id and f"FBA shipment ID {leg.fba_shipment_id}",
                                    leg.fc_code and f"FC code {leg.fc_code}",
                                    leg.amazon_reference_id and f"Amazon Reference ID {leg.amazon_reference_id}"] if x)
        addresses.append(f"{leg.total_cartons:,} cartons = {leg.destination_label}{f' ({ids})' if ids else ''}: {_one_line(leg.address)}")
    scope = Section(SECTIONS[1], " ".join(clause("ff_scope")), [
        Block("Collection of Goods", bullets=clause("ff_collection")),
        Block("Cost", intro=clause("ff_cost")),
        goods,
        carton_block,
        charges,
        method,
        Block("Delivery Addresses", bullets=addresses),
        Block("Payment Terms:", intro=clause("ff_payment_due"), pairs=[("Agreed payment terms", shipment.payment_terms.strip())]),
        Block("Export Customs Clearance", bullets=clause("ff_export")),
        Block("Import Customs Clearance", bullets=clause("ff_import")),
        Block("Final Delivery", bullets=clause("ff_final_delivery")),
    ])

    # ---- 3.–8. the standard clauses
    pricing = Section(SECTIONS[2], blocks=[
        Block("All-Inclusive Freight Quote", bullets=clause("ff_quote")),
        Block("Payment Terms", bullets=clause("ff_payment")),
        Block("Price Guarantee & No Post-Collection Price Changes", bullets=clause("ff_price_guarantee")),
    ])
    shipping = Section(SECTIONS[3], blocks=[
        Block("Incoterms", bullets=clause("ff_incoterms")),
        Block("Estimated Transit Times", bullets=clause("ff_transit")),
        Block("Tracking & Updates", bullets=clause("ff_tracking")),
    ])
    liability = Section(SECTIONS[4], blocks=[
        Block("Freight Forwarder Liability", bullets=clause("ff_liability")),
        Block("Force Majeure", bullets=clause("ff_force_majeure")),
    ])
    quality = Section(SECTIONS[5], blocks=[Block("", bullets=clause("ff_quality"))])
    disputes = Section(SECTIONS[6], blocks=[Block("", bullets=clause("ff_disputes"))])
    term = Section(SECTIONS[7], blocks=[Block("", bullets=clause("ff_term"))])
    signatures = Section(SECTIONS[8], " ".join(clause("ff_signatures")))

    signatories = [
        Signatory("Customer", company.legal_name, company.signatory_name, company.signatory_title),
        Signatory("Freight Forwarder", forwarder.company or forwarder.name, forwarder.representative_name or "",
                  forwarder.representative_title or ""),
    ]
    return agreement.Agreement(shipment.shipment_number, effective.strftime("%d/%m/%Y"), terms.version,
                               [parties, scope, pricing, shipping, liability, quality, disputes, term, signatures],
                               signatories, "USD", figures, title=TITLE, subtitle=route(shipment))


def file_name(shipment: Shipment, kind: str) -> str:
    return f"{FILE_TITLE} {shipment.shipment_number}.{kind}"
