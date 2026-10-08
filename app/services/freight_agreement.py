"""Editable shipment-specific draft, rendered through the existing agreement design."""
from app.services import agreement, freight
from app.services.addresses import company_address

DEFAULT_TERMS = """Collection and delivery: The forwarder shall collect at the stated origin and deliver to the nominated destinations within the agreed dates, notifying the Buyer promptly of delays.
Tracking and documents: The forwarder shall provide booking confirmation, tracking updates, transport documents, proof of delivery and invoices. The Buyer shall provide accurate goods and consignee information.
Customs: The parties shall agree in writing who performs export and import clearance and pays duties and taxes before collection. Quoted charges do not imply that duties or insurance are included.
Loss, damage and insurance: The parties shall agree insurance cover, claims procedures, liability limits and exclusions in writing before collection. The forwarder shall promptly report loss or damage and preserve evidence.
Unexpected charges: Any additional charge, change of route or subcontracting affecting the agreed service requires the Buyer's prior written approval. Charges must be supported by documents.
Disputes: The parties shall first seek a written, good-faith resolution. Governing law, jurisdiction and any arbitration procedure must be agreed in writing before signing.
Changes: Amendments to scope, charges and dates require written agreement by the affected parties."""


def build(shipment, company):
    costs = freight.summary(shipment)
    parties = []
    for leg in shipment.legs:
        forwarder = leg.forwarder or shipment.forwarder
        if forwarder and forwarder not in parties:
            parties.append(forwarder)
    if not company or not company.legal_name or not parties:
        raise agreement.AgreementError("Add the company profile and a freight forwarder before making the draft.")
    if not costs["complete"]:
        raise agreement.AgreementError("Enter an agreed USD/kg rate for every destination before making the draft.")
    sections = [agreement.Section("Draft and parties", "DRAFT — editable proposal for review and agreement by all parties. This document has not been legally approved.", [
        agreement.Block("Buyer", pairs=[("Company", company.legal_name), ("Address", company_address(company)),
            ("Company number", company.company_number or "To be advised"), ("VAT number", company.vat_number or "To be advised"),
            ("Contact", company.signatory_name or "To be agreed"),
            ("Email / phone", " / ".join(x for x in [company.email, company.phone] if x) or "To be advised")]),
        *[agreement.Block("Freight forwarder", pairs=[("Company", f.company or f.name), ("Address", f.address or "To be agreed"),
            ("Contact", f.contact_person or "To be agreed"), ("Email / phone", " / ".join(x for x in [f.email, f.phone] if x) or "To be agreed")]) for f in parties],
    ]), agreement.Section("Shipment and goods", blocks=[agreement.Block("Shipment", pairs=[
        ("Shipment / order", f"{shipment.shipment_number} / {shipment.order.po_number}"),
        ("Pickup required", "Yes" if shipment.pickup_required else "No" if shipment.pickup_required is False else "To be agreed"),
        ("Origin / collection", shipment.origin_address or "No pickup address specified"),
        ("Dispatch date", str(shipment.dispatch_date or "To be agreed")),
        ("Reference", shipment.forwarder_ref or "To be advised"),
    ])])]
    for leg, cost in costs["legs"]:
        f = leg.forwarder or shipment.forwarder
        method = leg.shipping_method or ("road" if shipment.transport_mode == "truck" else shipment.transport_mode)
        sections.append(agreement.Section(f"Destination: {leg.destination_label}", blocks=[
            agreement.Block("Service and goods", pairs=[("Forwarder", (f.company or f.name) if f else "To be agreed"),
                ("Method", freight.METHODS.get(method, "To be agreed")), ("Address", leg.address or "To be advised in writing"),
                ("ETA", str(leg.eta or "To be agreed")), ("FBA shipment ID", leg.fba_shipment_id or "N/A"),
                ("Amazon reference ID", leg.amazon_reference_id or "Not available / to be advised"),
                ("Tracking", ", ".join(t.number for t in leg.tracking) or "To be provided")],
                table=agreement.Table(["SKU / description", "Units"], [[f"{line.sku.seller_sku} / {line.sku.title or ''}", str(line.units)] for line in leg.lines])),
            agreement.Block("Packaging", table=agreement.Table(["Cartons", "L × W × H (cm)", "kg / carton"],
                [[str(c.cartons), f"{c.length_cm} × {c.width_cm} × {c.height_cm}", str(c.weight_kg)] for c in leg.cartons])),
            agreement.Block("Weight and freight", pairs=[("Gross kg", f"{cost.gross:.3f}"), ("Volumetric kg", f"{cost.volumetric:.3f}"),
                ("Divisor", str(leg.volumetric_divisor or 6000)), ("Calculated chargeable kg", f"{cost.calculated:.3f}"),
                ("Agreed chargeable kg", f"{cost.chargeable:.3f}"),
                ("Basis", "Manual agreed override" if leg.agreed_chargeable_weight is not None else "Greater of destination total gross and volumetric weight" if leg.chargeable_basis == "total" else "For each carton: greater of gross kg or L × W × H / divisor; multiply by carton count, then sum"),
                ("Rate USD/kg", str(leg.rate_per_kg)), ("Freight USD", f"{cost.cost:.2f}")]),
        ]))
    sections.extend([agreement.Section("Charges and payment", blocks=[agreement.Block("USD summary", pairs=[
        ("Freight subtotal", f"{costs['freight']:.2f}"), ("Pickup fee (once per shipment)", f"{costs['pickup']:.2f}"),
        ("Pickup fee basis", f"{shipment.pickup_fee_value or shipment.pickup_fee or 0} {'% of freight' if shipment.pickup_fee_type == 'percent' else 'USD'}"),
        ("Platform fee basis", f"{'Freight' if shipment.platform_fee_base == 'freight' else 'Freight + pickup'} = USD {costs['base']:.2f}; {shipment.platform_fee_type or 'none'} {shipment.platform_fee_value or 0}"),
        ("Platform fee", f"{costs['platform']:.2f}"), ("Grand total USD", f"{costs['total']:.2f}"),
        ("Payment terms", shipment.payment_terms or "To be agreed in writing before collection"),
    ])]), agreement.Section("Service terms (draft)", blocks=[agreement.Block("Proposed terms", bullets=(shipment.freight_terms or DEFAULT_TERMS).splitlines())]),
        agreement.Section("Signatures", "Review all outstanding items and agree the terms in writing before signing.")])
    signatories = [agreement.Signatory("Buyer", company.legal_name, company.signatory_name or "", company.signatory_title or "")]
    signatories.extend(agreement.Signatory("Forwarder", f.company or f.name, f.representative_name or f.contact_person or "", f.representative_title or "") for f in parties)
    return agreement.Agreement(shipment.shipment_number, str(shipment.dispatch_date or "To be agreed"), 0,
        sections, signatories, "USD", costs, title="Freight Forwarder Agreement (Draft)")
