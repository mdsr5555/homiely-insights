"""The Freight Forwarding Service Agreement for a shipment, following the reference document
(docs/reference/freight-forwarder-agreement-example.docx): the same sections and clauses in
the same order, filled from the app's data.

Like the Supplier Agreement (services/agreement.py), everything comes from the data once:
`build()` works out the two parties (the Customer: the Company profile; the Freight Forwarder:
the shipment's forwarder and its supplier record), the goods, cartons, weights, CBM, charges,
dates and addresses, checks the totals reconcile, and both outputs (PDF and Word) are drawn
from that one result. The standard clauses live in Templates → Freight Forwarder Agreement
(services/freight_terms.py), version-stamped with the Supplier Agreement's. `checklist()`
lists what's missing; generating is blocked until it's complete.
"""
from decimal import Decimal

from app.models import CompanyProfile, Shipment, Supplier
from app.services import agreement, dates, freight, freight_terms
from app.services.agreement import AgreementError, Block, Check, Section, Signatory, Table, long_date, money, unit_money
from app.services.company import missing_labels
from app.services.orders import plain_number

TITLE = "Freight Forwarder Agreement"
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


NO_PICKUP = "Not required: the Supplier delivers the goods to the Freight Forwarder."


def collection_address(shipment: Shipment) -> str:
    """The pickup / collection address, only when pickup is required."""
    return _one_line(shipment.origin_address) if shipment.pickup_required else ""


def route(shipment: Shipment) -> str:
    """China to the UK and France (each destination country once, in leg order)."""
    countries = list(dict.fromkeys(COUNTRIES.get(leg.destination, "the destination country") for leg in shipment.legs))
    if not countries:
        return "China"
    return "China to " + (countries[0] if len(countries) == 1 else ", ".join(countries[:-1]) + " and " + countries[-1])


def _line_details(shipment: Shipment) -> dict:
    """Each SKU's order line (product name and material come from the order)."""
    return {line.sku: line for line in shipment.order.lines}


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
    if shipment.pickup_required:
        checks.append(Check("Pickup / collection address", bool(collection_address(shipment)), "", edit))
    checks.append(Check("Transport mode", shipment.transport_mode in MODES, "", edit))
    checks.append(Check("Dispatch date", shipment.dispatch_date is not None, "", edit))
    if not (shipment.vessel or "").strip():
        checks.append(Check("Vessel", False, "shown as \"To be advised\"", edit, warning=True))
    details = _line_details(shipment)
    gaps = sorted({line.display_sku for line in shipment.lines
                   if not ((getattr(details.get(line.sku), "product_name", None) or line.sku.display_name or "").strip()
                           and (getattr(details.get(line.sku), "material", None) or "").strip())})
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


def _kg(value) -> str:
    """A weight in kg: always 2 decimals."""
    return f"{Decimal(value).quantize(Decimal('0.01')):,.2f}" if value is not None else ""


def contents_text(t) -> str:
    """What one carton of a type holds: its SKU, or "Mixed: 10× RUG-FF-WH-L + 10× RUG-FF-GR-L"."""
    if t.mixed:
        return "Mixed: " + " + ".join(f"{n}× {sku.display_sku}" for sku, n in t.per_carton)
    return t.sku.display_sku


def _packing_blocks(shipment, cartons: int, gross: Decimal, cbm: Decimal, units: int) -> list:
    """The packing list: one row per carton type, then what each destination gets. A shipment
    saved before the packing list (not converted) shows its cartons per destination instead."""
    if not shipment.carton_types:  # saved before the packing list: each destination's cartons only
        return [Block("Cartons per destination", intro=["Each destination's cartons, followed by where they go."]),
                *destination_blocks(shipment)]
    types = [[t.letter, contents_text(t), f"{plain_number(t.length_cm)} × {plain_number(t.width_cm)} × {plain_number(t.height_cm)}",
              _kg(t.weight_kg), f"{t.cartons:,}", f"{sum(n for _, n in t.per_carton):,}", f"{t.units:,}", _kg(t.total_weight), f"{t.cbm:.3f}"]
             for t in shipment.carton_types]
    packing_list = Block("Packing list (carton types)", table=Table(
        ["Type", "SKU (per carton)", "Carton size (cm)", "kg / carton", "Cartons", "Units / carton", "Units", "Gross kg", "CBM"], types,
        total=["Total", "", "", "", f"{cartons:,}", "", f"{units:,}", _kg(gross), f"{cbm:.3f}"], widths=[7, 17, 17, 10, 9, 10, 9, 11, 10]))
    return [packing_list, Block("Cartons per destination", intro=["Each destination's cartons, followed by where they go."]),
            *destination_blocks(shipment)]


def destination_blocks(shipment) -> list:
    """One subsection per destination: its cartons (type, size, weight, cartons, units per SKU),
    then its delivery address (and FBA shipment ID / FC code for Amazon), and its miscellaneous
    charges when there are some."""
    names = {}
    blocks = []
    for n, leg in enumerate(shipment.legs, 1):
        rows = []
        for c in leg.contents:
            t = c.carton_type
            per_sku = ", ".join(f"{sku.display_sku} {units * c.cartons:,}" for sku, units in t.per_carton)
            rows.append([t.letter, f"{plain_number(t.length_cm)} × {plain_number(t.width_cm)} × {plain_number(t.height_cm)}",
                         _kg(t.weight_kg), f"{c.cartons:,}", per_sku, _kg(t.weight_kg * c.cartons),
                         f"{(t.length_cm * t.width_cm * t.height_cm * c.cartons / Decimal(1_000_000)).quantize(Decimal('0.001')):.3f}"])
        if not leg.contents:  # saved before the packing list: its carton sizes
            per_sku = ", ".join(f"{line.display_sku} {line.units:,}" for line in leg.lines)
            rows = [["–", f"{plain_number(g.length_cm)} × {plain_number(g.width_cm)} × {plain_number(g.height_cm)}", _kg(g.weight_kg),
                     f"{g.cartons:,}", per_sku if i == 0 else "", _kg(g.total_weight), f"{g.cbm:.3f}"] for i, g in enumerate(leg.cartons)]
        table = Table(["Carton type", "Carton size (cm)", "kg / carton", "Cartons", "Units per SKU", "Gross kg", "CBM"], rows,
                      total=["Total", "", "", f"{leg.total_cartons:,}", ", ".join(f"{l.display_sku} {l.units:,}" for l in leg.lines),
                             _kg(leg.total_weight), f"{leg.total_cbm:.3f}"], widths=[10, 18, 11, 9, 26, 13, 13])
        pairs = [("Delivery address", _one_line(leg.address) or NOT_PROVIDED)]
        if leg.is_amazon:
            pairs += [("FBA shipment ID", leg.fba_shipment_id or NOT_PROVIDED), ("FC code", leg.fc_code or NOT_PROVIDED)]
            if leg.amazon_reference_id:
                pairs.append(("Amazon Reference ID", leg.amazon_reference_id))
        if leg.misc_amount is not None:
            pairs.append(("Miscellaneous charges", f"{money('USD', leg.misc_amount)} ({leg.misc_description})"))
        blocks.append(Block("", table=table, pairs=pairs, subheading=f"Destination {n}: {leg.destination_label}"))
    return blocks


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
    values = {"route": route(shipment)}

    def clause(key: str) -> list[str]:
        return [agreement.fill(freight_terms.upgrade(line), values) for line in terms.bullets(key)]

    # ---- figures, once, from the data, and checked
    costs = freight.summary(shipment)
    if not costs["complete"]:
        raise AgreementError("Enter an agreed USD/kg rate for every destination before making the agreement.")
    leg_costs = [cost for _, cost in costs["legs"]]
    freight_total = sum((c.cost for c in leg_costs), Decimal("0"))
    total = freight_total + costs["misc"] + costs["pickup"] + costs["platform"]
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
    customer_name = company.legal_name + (f" (trading as {company.trading_name})" if company.trading_name else "")
    customer_rows = [("Business Name", customer_name),
                     ("Address", _join(company.address, company.city, company.postcode, company.country)),
                     ("Business Registration Number", company.company_number),
                     ("Contact", " · ".join(x for x in [company.phone, company.email] if x) or NOT_PROVIDED)]
    if (company.vat_number or "").strip():  # only when it's set (Settings -> Company profile)
        customer_rows.insert(3, ("VAT Number", company.vat_number.strip()))
    forwarder_rows = [("Business Name", forwarder.company or forwarder.name),
                      ("Address", _join(forwarder.address, forwarder.city, forwarder.country)),
                      ("Business Registration Number", (forwarder.registration_number or "").strip() or NOT_PROVIDED),
                      ("Contact", _contact(forwarder))]
    parties = Section(SECTIONS[0], " ".join(clause("ff_parties")), [
        Block("Customer:", pairs=customer_rows),
        Block("Freight Forwarder:", pairs=forwarder_rows),
        Block("", intro=["Collectively referred to as the \"Parties.\""]),
    ], layout="parties")

    # ---- 2. scope of services
    carton_blocks = _packing_blocks(shipment, cartons, gross, cbm, units)
    charge_rows = [[f"{leg.destination_label} ({leg.total_cartons:,} Cartons)", unit_money("USD", leg.rate_per_kg),
                    _kg(cost.chargeable), money("USD", cost.cost)] for leg, cost in costs["legs"]]
    platform_label = (f"Platform fee ({plain_number(shipment.platform_fee_value)}% of freight)"
                      if shipment.platform_fee_type == "percent" else "Platform fee")
    pickup_label = (f"Pickup fee ({plain_number(shipment.pickup_fee_value)}% of freight)"
                    if shipment.pickup_fee_type == "percent" else "Pickup fee")
    for leg, _ in costs["legs"]:  # miscellaneous charges, only where there are some
        if leg.misc_amount is not None:
            charge_rows.append([f"{leg.destination_label}: {leg.misc_description}", "", "", money("USD", leg.misc_amount)])
    charge_rows.append([platform_label, "", "", money("USD", costs["platform"])])
    if shipment.pickup_required:  # no pickup: no pickup fee
        charge_rows.append([pickup_label, "", "", money("USD", costs["pickup"])])
    charges = Block("Charges: As described below", table=Table(["Delivery To", "Rate/kg", "Weight (kg)", "Total"], charge_rows,
                    total=["Grand Total", "", "", money("USD", total)], widths=[40, 18, 18, 24]),
                    bullets=["Weight is the agreed chargeable weight for each destination."])
    mode = MODES[shipment.transport_mode]
    vessel = _join(shipment.vessel, shipment.voyage and f"voyage {shipment.voyage}") or "To be advised"
    method = Block("Shipping Method", pairs=[("Transport Mode", mode), ("Vessel", vessel),
                                             ("Shipping Date", _day(shipment.dispatch_date))],
                   bullets=[f"ETA for {leg.destination_label} = {_day(leg.eta)} ({_days(shipment.dispatch_date, leg.eta)})"
                            if leg.eta else f"ETA for {leg.destination_label}: {dates.within_default('dispatch')}"
                            for leg in shipment.legs])
    scope = Section(SECTIONS[1], " ".join(clause("ff_scope")), [
        Block("Collection of Goods", bullets=clause("ff_collection")),
        Block("", pairs=[("Pickup / collection address", collection_address(shipment) or NO_PICKUP)]),
        Block("Cost", intro=clause("ff_cost")),
        *carton_blocks,
        charges,
        method,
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
    signatures = Section(SECTIONS[8], " ".join(clause("ff_signatures")), layout="signatures")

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
