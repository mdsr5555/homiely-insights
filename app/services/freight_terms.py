"""The standard clauses of the Freight Forwarding Service Agreement, in the reference order
(docs/reference/freight-forwarder-agreement-example.docx). They're edited in Templates →
Freight Forwarder Agreement and saved with the Supplier Agreement clauses as one versioned set.

The agreement is between two parties: the Customer (the Company profile) and the Freight
Forwarder (the shipment's forwarder and its supplier record).

One point per line. A line starting with "- " is a sub-point of the line above it.
Placeholder, filled from the shipment:
  {route}  "China to the UK and France" (from the destinations)
"""

PLACEHOLDERS = ("route",)
# Placeholders from an earlier version of these clauses, replaced by their fixed wording
# wherever saved text still has them.
LEGACY = {"{collection_party}": "the Supplier", "{forwarder_party}": "Freight Forwarder"}


def upgrade(text: str) -> str:
    for old, new in LEGACY.items():
        text = text.replace(old, new)
    return text

# key -> (title shown in Settings, default text)
TERMS = {
    "ff_parties": ("Parties (opening sentence)", (
        "This Freight Forwarding Service Agreement (the \"Agreement\") is made and entered into as of the Effective Date "
        "stated above, by and between the Freight Forwarder and the Customer."
    )),
    "ff_scope": ("Scope of services (opening sentence)", (
        "The Freight Forwarder agrees to provide the following logistics and freight forwarding services on behalf of the "
        "Customer for the shipment of goods from {route}."
    )),
    "ff_collection": ("Collection of goods", (
        "Collection of goods from the Supplier at the collection address stated below.\n"
        "Coordination with the Customer to arrange timely pickup following confirmation that the goods are ready for collection."
    )),
    "ff_cost": ("Cost (opening sentences)", (
        "Based on the quotation and invoice provided by the Freight Forwarder, the Parties agree to the following shipment "
        "details and charges.\n"
        "The Parties agree to the following terms with respect to the shipment of goods described herein."
    )),
    "ff_payment_due": ("Payment terms (scope)", (
        "Full payment (100%) of the total amount is due from the Customer to the Freight Forwarder named above prior to "
        "shipment, or as otherwise agreed."
    )),
    "ff_export": ("Export customs clearance", (
        "The Freight Forwarder shall handle all export customs formalities in China, including preparation and submission "
        "of all required export documentation.\n"
        "All applicable export duties, taxes, and customs clearance fees in China are included within the agreed freight charge."
    )),
    "ff_import": ("Import customs clearance", (
        "The Freight Forwarder shall arrange or coordinate import customs clearance into the destination country/countries.\n"
        "All import duties, VAT, and customs brokerage fees shall be clearly disclosed in advance and included in the agreed "
        "cost unless otherwise specified."
    )),
    "ff_final_delivery": ("Final delivery", (
        "Delivery to the Customer's designated delivery addresses specified in this Agreement.\n"
        "The Freight Forwarder shall confirm the delivery appointment with the Customer at least 24 hours in advance."
    )),
    "ff_quote": ("All-inclusive freight quote", (
        "The Freight Forwarder shall provide the Customer with a comprehensive, all-inclusive written quotation prior to the "
        "commencement of services. The agreed quotation shall cover all of the following, with no additional hidden charges:\n"
        "- Origin charges: pickup, export customs clearance, documentation, container stuffing/handling.\n"
        "- International freight charges: sea/air freight, fuel surcharge, security surcharge.\n"
        "- Destination charges: port handling, import customs clearance, customs brokerage (if applicable).\n"
        "- Final-mile delivery to the Customer's delivery addresses stated above.\n"
        "- Insurance, if opted for by the Customer."
    )),
    "ff_payment": ("Payment terms (pricing)", (
        "Payment shall be made through the Alibaba payment platform to the Freight Forwarder in accordance with the payment "
        "terms stated in this Agreement.\n"
        "The freight rate and all associated charges stated in this Agreement are fixed and may not be increased without the "
        "Customer's prior written consent."
    )),
    "ff_price_guarantee": ("Price guarantee and no post-collection price changes", (
        "Once the Freight Forwarder has accepted this Agreement, confirmed the quotation, received any agreed payment (whether "
        "full or partial), or collected the Customer's goods from the Supplier, the Freight Forwarder acknowledges that "
        "the freight charges and all related fees become final, fixed, and irrevocable.\n"
        "The Freight Forwarder shall not demand, impose, or request any increase in freight rates, pickup charges, handling "
        "fees, fuel surcharges, warehouse fees, documentation fees, or any other additional charges unless:\n"
        "- the Customer has expressly requested a change to the shipment after execution of this Agreement; or\n"
        "- both Parties have agreed to the additional charges in a separate written amendment signed before the additional "
        "services are performed.\n"
        "Any increase in shipping costs, carrier rates, market fluctuations, port charges, operational costs, or similar "
        "commercial risks arising after acceptance of this Agreement shall be borne solely by the Freight Forwarder and shall "
        "not entitle the Freight Forwarder to amend the agreed price.\n"
        "If the Freight Forwarder refuses to perform the agreed services unless additional payment is made, such conduct "
        "shall constitute a material breach of this Agreement.\n"
        "In the event of such breach:\n"
        "- the Customer may immediately terminate this Agreement without penalty;\n"
        "- the Freight Forwarder shall immediately release all goods to the Customer or to any replacement freight forwarder "
        "nominated by the Customer;\n"
        "- the Freight Forwarder shall not charge any pickup, warehouse, handling, release, transfer, or administrative fees "
        "for releasing the goods;\n"
        "- the Freight Forwarder shall remain liable for any reasonable additional costs, losses, or damages incurred by the "
        "Customer as a direct result of the breach.\n"
        "The Freight Forwarder shall have no lien, right of retention, or right to withhold the Customer's goods solely "
        "because it seeks payment of charges that are not expressly agreed in writing under this Agreement."
    )),
    "ff_incoterms": ("Incoterms", (
        "The shipping term agreed between the Freight Forwarder and the Customer is as per this Agreement. The Freight "
        "Forwarder's responsibility begins upon collection of goods from the Supplier's premises in China, and ends "
        "upon successful delivery to the Customer's delivery addresses."
    )),
    "ff_transit": ("Estimated transit times", (
        "The Freight Forwarder shall provide the Customer with a detailed timeline and booking confirmation within 48 hours "
        "of goods collection."
    )),
    "ff_tracking": ("Tracking and updates", (
        "The Freight Forwarder shall provide the Customer with real-time tracking information, including the booking number "
        "and vessel/flight details, within 48 hours of departure from China.\n"
        "The Customer shall be notified at each key milestone: goods collected, departed China, arrived in the destination "
        "country, cleared customs and out for delivery."
    )),
    "ff_liability": ("Freight forwarder liability", (
        "The Freight Forwarder shall be liable for any loss or damage to goods caused directly by its own negligence, error, "
        "or omission during the period the goods are under its care."
    )),
    "ff_force_majeure": ("Force majeure", (
        "Neither Party shall be held liable for delays or failures in performance arising from circumstances beyond their "
        "reasonable control, including but not limited to acts of God, natural disasters, strikes, government restrictions, "
        "port congestion, pandemics, or war. The affected Party shall notify the other Party in writing within 48 hours of "
        "such an event."
    )),
    "ff_quality": ("Quality and packaging compliance", (
        "The Freight Forwarder shall handle all goods with due care and ensure they are stored and transported under "
        "appropriate conditions.\n"
        "The Freight Forwarder shall not open, alter, or tamper with the Supplier's packaging except where required by "
        "customs inspection authorities.\n"
        "Cartons exceeding 15 kg must bear a \"Heavy Package\" label on all 5 sides (4 sides + 1 top). The Freight Forwarder "
        "shall verify this labelling upon collection and ensure compliance before shipment."
    )),
    "ff_disputes": ("Dispute resolution", (
        "Both Parties agree to first attempt to resolve any dispute arising from this Agreement through direct negotiation "
        "in good faith. If unresolved, disputes shall be submitted to arbitration under the rules of a mutually agreed "
        "arbitration body. Any amendments to this Agreement must be made in writing and signed by both Parties."
    )),
    "ff_term": ("Term and termination", (
        "This Agreement shall remain in force from the Effective Date until all obligations under this Agreement have been "
        "fully fulfilled by both Parties.\n"
        "Either Party may terminate this Agreement with written notice, provided that any goods already in transit shall be "
        "delivered to their destination and all outstanding payments settled before termination takes effect.\n"
        "Termination shall not relieve either Party of obligations incurred prior to the notice of termination."
    )),
    "ff_signatures": ("Signatures (opening sentence)", (
        "IN WITNESS WHEREOF, the Parties have executed this Freight Forwarding Service Agreement as of the Effective Date "
        "first stated above."
    )),
}
