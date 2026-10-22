"""The standard clauses of the Supplier Agreement for DDP orders, from the reference
(docs/reference/ddp-supplier-agreement-clauses.md), with "Customer" read as "Buyer" (the party
label of the EXW / FOB Supplier Agreement). Edited in Templates → Supplier Agreement (DDP) and
saved with the other agreements' clauses as one versioned set.

One point per line. A line starting with "- " is a sub-point of the line above it.
Placeholders, filled from the order:
  {origin}    the supplier's country, e.g. "China"
  {importer}  (import clause) the importer-of-record clause for the order's choice
  {eori}      (the Buyer as importer) " (GB123456789000)": our EORI number, or nothing
"""

PLACEHOLDERS = ("origin", "importer", "eori")

# key -> (title shown in Templates, default text)
TERMS = {
    "ddp_parties": ("Parties (opening sentence)", (
        "This Supplier Agreement (DDP) (the \"Agreement\") is made and entered into as of the Effective Date stated above, by "
        "and between the Supplier and the Buyer. Under this Agreement the Supplier manufactures the goods and delivers them, "
        "duty paid, to the Buyer's delivery addresses, bearing all costs, duties, taxes and risks until delivery."
    )),
    "ddp_goods": ("Product details (opening sentence)", "The Supplier shall manufacture and supply the following goods (the \"Goods\"):"),
    "ddp_specifications": ("Specifications", (
        "The Goods shall match the approved sample and the specifications above in material, size, colour, finish and function."
    )),
    "ddp_all_inclusive": ("All-inclusive DDP price", (
        "The unit prices are delivered, duty-paid prices. They include, with no additional hidden charges:\n"
        "- Manufacturing, customisation, packaging and labelling.\n"
        "- Origin charges: export customs clearance, documentation, container stuffing and handling.\n"
        "- International freight: sea / air freight, fuel surcharge, security surcharge.\n"
        "- Destination charges: port handling, import customs clearance, customs brokerage, all import duties and import VAT.\n"
        "- Final delivery to each of the Buyer's delivery addresses in section 4.\n"
        "- Insurance of the Goods until delivery."
    )),
    "ddp_price_guarantee": ("Price guarantee", (
        "Once the Supplier has accepted this Agreement or received any payment, the DDP prices are final and fixed.\n"
        "The Supplier shall not request any increase for freight rates, duties, taxes, port charges, surcharges, warehouse or "
        "delivery fees, or any other cost, unless the Buyer has requested a change to the order, or both Parties have agreed "
        "the extra charge in a signed written amendment before the work is done.\n"
        "Any rise in freight, carrier rates, duties, taxes or other costs after acceptance is borne solely by the Supplier.\n"
        "If the Supplier refuses to deliver unless extra payment is made, this is a material breach: the Buyer may terminate "
        "without penalty, the Supplier shall release the Goods to the Buyer or a carrier the Buyer nominates without any "
        "release or handling fee, and shall remain liable for the Buyer's reasonable resulting costs. The Supplier has no right "
        "to withhold the Goods for charges not agreed in writing."
    )),
    "ddp_packing_list": ("Cartons per destination (opening sentence)", "Each destination's cartons, followed by where they go."),
    "ddp_export": ("Export customs clearance", (
        "The Supplier shall handle all export customs formalities in {origin}, including all export documentation, duties and "
        "fees, at its own cost."
    )),
    "ddp_import": ("Import customs clearance, duties and taxes", (
        "The Supplier shall arrange import customs clearance into each destination country and pay all import duties, import "
        "VAT, customs brokerage and inspection fees.\n"
        "{importer}\n"
        "For each destination, the Supplier shall give the Buyer the commercial invoice, packing list, bill of lading or air "
        "waybill, the import customs declaration (including the MRN for EU imports), and proof that duties and taxes were paid."
    )),
    # The importer of record, one of three (the order's choice), in place of {importer} above.
    "ddp_importer_supplier": ("Importer of record: the Supplier", "Importer of record: the Supplier."),
    "ddp_importer_forwarder": ("Importer of record: the Supplier's freight forwarder", (
        "Importer of record: the Supplier's freight forwarder, acting for the Supplier."
    )),
    "ddp_importer_buyer": ("Importer of record: the Buyer (our EORI number)", (
        "Importer of record: the Buyer, using the Buyer's EORI number{eori}. Where the Buyer's EORI number is used, the "
        "Supplier still pays all duties and taxes."
    )),
    "ddp_final_delivery": ("Final delivery", (
        "Delivery to the Buyer's delivery addresses in 4.4, with proof of delivery.\n"
        "For Amazon destinations, the Supplier's carrier shall book any required delivery appointment, use the FBA shipment IDs "
        "and box labels provided, and deliver only to the stated fulfilment centre.\n"
        "For the Buyer's own address, the Supplier shall confirm the delivery appointment at least 24 hours in advance."
    )),
    "ddp_tracking": ("Tracking and updates", (
        "The Supplier shall send the booking number, vessel / flight details and tracking numbers (and PRO / BOL for freight) "
        "within 48 hours of departure from {origin}.\n"
        "The Buyer shall be notified at each key milestone: goods ready, departed {origin}, arrived in the destination country, "
        "cleared customs, out for delivery and delivered.\n"
        "The Supplier shall tell the Buyer in writing as soon as it knows of any likely delay, with the reason and a new date."
    )),
    "ddp_packaging": ("Packaging type", (
        "Units per carton and carton sizes as in the packing list (4.3). Each carton holds one SKU unless a mixed carton is "
        "agreed in writing.\n"
        "Cartons must be strong, export-grade double-wall cartons."
    )),
    "ddp_package_size": ("Package size", (
        "No individual carton dimension (length, width or height) shall exceed 60 cm, and no carton shall exceed 23 kg."
    )),
    "ddp_labelling": ("Labelling requirements", (
        "Cartons exceeding 15 kg must bear a \"Heavy Package\" label on all 5 sides (4 sides + 1 top).\n"
        "Each carton for an Amazon destination shall carry that destination's FBA box label provided by the Buyer."
    )),
    "ddp_quality": ("Quality control and inspection", (
        "Products must meet the agreed specifications, including material, size and finishing. The Buyer reserves the right to "
        "inspect the Goods before shipment, and the balance is not due until any defects found are corrected.\n"
        "If defects are found, the Supplier must replace or refund the defective or non-conforming units, including the cost of "
        "returning or disposing of them.\n"
        "The Goods shall comply with the product safety and labelling rules of each destination (UK and EU general product "
        "safety rules, and UKCA or CE marking where required). The Supplier shall provide test reports and declarations of "
        "conformity before shipment.\n"
        "The Supplier warrants that all Goods conform to the agreed specifications and are free from material defects at delivery."
    )),
    "ddp_risk": ("Risk and insurance", (
        "Risk of loss or damage stays with the Supplier until the Goods are delivered at each delivery address. The Supplier "
        "shall insure the Goods for at least their full invoice value until delivery and handle any transit claim."
    )),
    "ddp_shortfalls": ("Shortfalls, damage and refusals", (
        "Missing, damaged or wrong units found on receipt (as recorded by Amazon or the Buyer) shall be replaced, delivered DDP, "
        "or refunded within 14 days, unless the Supplier shows signed proof of full delivery.\n"
        "Any refusal, fine, storage charge or extra cost caused by the Supplier's packaging, labelling, paperwork or customs "
        "information shall be paid by the Supplier."
    )),
    "ddp_late_delivery": ("Late delivery", (
        "If delivery to any destination is more than 14 days later than the agreed ETA without the Buyer's written agreement, "
        "the Buyer may agree a new date or cancel the undelivered part and receive a refund for it."
    )),
    "ddp_force_majeure": ("Force majeure", (
        "Neither Party shall be held liable for delays or failures arising from circumstances beyond their reasonable control, "
        "including acts of God, natural disasters, strikes, government restrictions, port congestion, pandemics or war. The "
        "affected Party shall notify the other Party in writing within 48 hours of such an event."
    )),
    "ddp_disputes": ("Dispute resolution", (
        "Both Parties agree to first attempt to resolve any dispute arising from this Agreement through direct negotiation in "
        "good faith. If unresolved, disputes shall be submitted to arbitration under the rules of a mutually agreed arbitration "
        "body. Any amendments to this Agreement must be made in writing and signed by both Parties."
    )),
    "ddp_term": ("Term and termination", (
        "This Agreement shall remain in force from the Effective Date until all obligations under it have been fully fulfilled "
        "by both Parties.\n"
        "Either Party may terminate this Agreement with written notice, provided that any Goods already in transit shall be "
        "delivered to their destination and all outstanding payments settled before termination takes effect.\n"
        "Termination shall not relieve either Party of obligations incurred before the notice of termination."
    )),
    "ddp_signatures": ("Signatures (opening sentence)", (
        "IN WITNESS WHEREOF, the Parties have executed this Supplier Agreement (DDP) as of the Effective Date first stated above."
    )),
}
IMPORTER_CLAUSES = {"supplier": "ddp_importer_supplier", "forwarder": "ddp_importer_forwarder", "buyer": "ddp_importer_buyer"}
