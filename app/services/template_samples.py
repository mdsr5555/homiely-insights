"""Sample data for previewing the agreement templates (Templates → Preview).

Built in memory only, never added to the database: a complete sample order (for the Supplier
Agreement), a complete sample DDP order with two carton types (one mixed) and three delivery
destinations (for the DDP Supplier Agreement; also docs/samples/) and a complete sample shipment
(for the Freight Forwarder Agreement), so a preview
always shows every clause with realistic figures. The Customer / Buyer is the Company profile
when it's complete, otherwise a sample company.
"""
from datetime import date
from decimal import Decimal

from app.models import (CompanyProfile, DdpCartonItem, DdpCartonType, DdpDestination, DdpDestinationContent,
                        DdpDestinationLine, PurchaseOrder, PurchaseOrderLine, Shipment, ShipmentCartonGroup, ShipmentLeg,
                        ShipmentLine, Sku, Supplier)
from app.services import agreement, ddp_agreement, freight, freight_agreement

SAMPLE_NUMBER = "SAMPLE"


def _company(profile: CompanyProfile | None) -> CompanyProfile:
    if profile is not None and profile.complete:
        return profile
    return CompanyProfile(legal_name="Sample Company Limited", company_number="00000000", address="1 Sample Street",
                          city="Coventry", postcode="CV1 1AA", country="United Kingdom", phone="+44 20 0000 0000",
                          email="orders@example.com", signatory_name="Sample Signatory", signatory_title="Director")


def _supplier() -> Supplier:
    return Supplier(type="goods", name="Sample Supplier", company="Sample Supplier Trading Co., Ltd.",
                    address="No. 1 Sample Road", city="Shenzhen", country="China", phone="+86 000 0000 0000",
                    registration_number="910000000000000000", representative_name="Sample Representative",
                    representative_title="Sales Manager")


def _order(incoterm: str = "EXW") -> PurchaseOrder:
    order = PurchaseOrder(po_number=f"{SAMPLE_NUMBER}-PO", year=2026, seq=0, order_date=date(2026, 9, 5), currency="USD",
                          status="in_production", incoterm=incoterm, free_delivery_to_forwarder=False,
                          deposit_type="percent", deposit_value=Decimal("30"), lead_time_days=30,
                          labelling_fee_type="amount", labelling_fee=Decimal("0"), platform_fee_type="amount",
                          platform_fee=Decimal("0"), balance_terms="before_shipment",
                          customisation="Logo printed on each unit", packaging_notes="Each unit in an OPP bag.")
    order.supplier = _supplier()
    for n, (code, name, units, price) in enumerate([("SAMPLE-1", "Sample basket, oval", 600, "2.60"),
                                                    ("SAMPLE-2", "Sample basket, round", 400, "3.10")]):
        line = PurchaseOrderLine(position=n, units=units, unit_price=Decimal(price), product_name=name, colour="Natural",
                                 size="26 × 15 × 9 cm", material="Rattan", units_per_carton=50, carton_length_cm=56,
                                 carton_width_cm=37, carton_height_cm=47, carton_weight_kg=Decimal("12"))
        line.sku = Sku(seller_sku=code, title=name, fnsku=f"X00SAMPLE{n}")
        order.lines.append(line)
    return order


def supplier_agreement(profile: CompanyProfile | None, terms: agreement.Terms) -> agreement.Agreement:
    return agreement.build(_order(), _company(profile), terms)


def ddp_supplier_agreement(profile: CompanyProfile | None, terms: agreement.Terms, importer: str = "forwarder") -> agreement.Agreement:
    """600 + 400 baskets, DDP: type A (SAMPLE-1, 50 a carton), type B (mixed, 25 + 25); Amazon UK,
    Amazon FR and Private UK."""
    order = _order("DDP")
    order.free_delivery_to_forwarder = None
    order.importer_of_record, order.ddp_transport_mode, order.ddp_vessel = importer, "sea", "Sample Vessel 001W"
    order.ddp_dispatch_date = date(2026, 10, 20)
    order.label_notes = "Please stick the correct barcode on every individual unit:\nSAMPLE-1 Sample basket, oval: GTIN 5000000000001"
    one, two = order.lines[0].sku, order.lines[1].sku
    a = DdpCartonType(position=0, sku=one, units_per_carton=50, length_cm=Decimal("56"), width_cm=Decimal("37"),
                      height_cm=Decimal("47"), weight_kg=Decimal("12"), cartons=8)
    b = DdpCartonType(position=1, sku=None, units_per_carton=None, length_cm=Decimal("60"), width_cm=Decimal("40"),
                      height_cm=Decimal("40"), weight_kg=Decimal("14.5"), cartons=16)
    b.items.extend([DdpCartonItem(position=0, sku=one, units=25), DdpCartonItem(position=1, sku=two, units=25)])
    order.ddp_carton_types.extend([a, b])
    plan = [("amazon_uk", "Amazon EU SARL (UK)\nPlot 1, Lyons Park\nCoventry CV5 9PF", "FBA15SAMPLE1", "BHX4", [(a, 8)], date(2026, 11, 28)),
            ("amazon_fr", "XOR1, 2449 Rue Denis Papin\n77550 Reau, France", "FBA15SAMPLE2", "XOR1", [(b, 8)], date(2026, 12, 2)),
            ("private_uk", "1 Sample Street\nCoventry CV1 1AA", None, None, [(b, 8)], date(2026, 11, 30))]
    for n, (destination, address, fba, fc, contents, eta) in enumerate(plan):
        d = DdpDestination(position=n, destination=destination, address=address, fba_shipment_id=fba, fc_code=fc, eta=eta)
        units: dict = {}
        for i, (t, cartons) in enumerate(contents):
            d.contents.append(DdpDestinationContent(position=i, carton_type=t, cartons=cartons))
            for sku, per in t.per_carton:
                units[sku] = units.get(sku, 0) + per * cartons
        d.lines.extend(DdpDestinationLine(position=i, sku=sku, sku_id=sku.id, units=u) for i, (sku, u) in enumerate(units.items()))
        order.ddp_destinations.append(d)
    return ddp_agreement.build(order, _company(profile), terms)


def freight_forwarder_agreement(profile: CompanyProfile | None, terms: agreement.Terms) -> agreement.Agreement:
    order = _order()
    forwarder = Supplier(type="forwarder", name="Sample Freight", company="Sample Freight Forwarding Co., Ltd.",
                         address="Unit 1, Sample Logistics Park", city="Shenzhen", country="China",
                         phone="+86 000 1111 2222", registration_number="910000000000000001",
                         representative_name="Sample Agent", representative_title="Account Manager")
    shipment = Shipment(shipment_number=f"{SAMPLE_NUMBER}-SH", transport_mode="sea", vessel="Sample Vessel", voyage="001W",
                        dispatch_date=date(2026, 7, 24), pickup_required=True,
                        origin_address="No. 1 Sample Road\nShenzhen, China", payment_terms="Before Shipment",
                        pickup_fee_type="fixed", pickup_fee_value=Decimal("30"), platform_fee_type="none",
                        platform_fee_value=Decimal("0"), platform_fee_base="freight")
    shipment.order = order
    shipment.forwarder = forwarder
    plan = [("amazon_uk", "Amazon EU SARL (UK), Plot 1, Lyons Park, Coventry CV5 9PF", "FBA15SAMPLE1", "BHX4", 0, 400, "1.12"),
            ("amazon_fr", "XOR1 - Parc d'activite de l'A5, 2449 Rue Denis Papin, 77550 Reau, France", "FBA15SAMPLE2", "XOR1", 1, 300, "1.21"),
            ("private_uk", "1 Sample Street, Coventry CV1 1AA", None, None, 0, 200, "1.24")]
    sizes = [(Decimal("56"), Decimal("37"), Decimal("47"), Decimal("12")), (Decimal("40"), Decimal("30"), Decimal("30"), Decimal("8"))]
    for n, (destination, address, fba, fc, line_index, units, rate) in enumerate(plan):
        leg = ShipmentLeg(position=n, destination=destination, address=address, fba_shipment_id=fba, fc_code=fc,
                          eta=date(2026, 9, 1), shipping_method="sea", volumetric_divisor=freight.divisor_for("sea"),
                          rate_per_kg=Decimal(rate), chargeable_basis="total", status="booked")
        for position, (length, width, height, kg) in enumerate(sizes):
            leg.cartons.append(ShipmentCartonGroup(position=position, cartons=units // 50 - position * 2, length_cm=length,
                                                   width_cm=width, height_cm=height, weight_kg=kg))
        line = ShipmentLine(position=0, units=units)
        line.sku = order.lines[line_index].sku
        leg.lines.append(line)
        shipment.legs.append(leg)
    return freight_agreement.build(shipment, _company(profile), terms, effective=date(2026, 7, 22))
