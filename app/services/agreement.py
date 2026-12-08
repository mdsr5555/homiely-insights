"""The Supplier Agreement for EXW and FOB orders (PLAN.md section 9).

Everything in it comes from the app's data, once: `build()` works out every party, product,
quantity, price, total, payment sentence, delivery term, carton and barcode line from the
order, its supplier and forwarder, the SKUs and the company profile, and checks the totals
reconcile. Both outputs are drawn from that one result: the PDF (templates/
agreement_document.html through WeasyPrint, for signing) and the Word file (python-docx, for
small one-off changes), so they can never disagree. The standard clauses (pricing, shipping
responsibilities for the incoterm, quality, defects, disputes, amendments, governing law,
carton rules) live in Templates (account menu), version-stamped; until one is saved, the
defaults below.

DDP orders have their own (services/ddp_agreement.py, clauses in services/ddp_terms.py): it
shares the checks, party details and both output renderers here, as Freight agreements do.
"""
import base64
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AgreementTerms, CompanyProfile, PurchaseOrder, PurchaseOrderLine, Supplier
from app.services import dates, ddp_terms, freight_terms, order_charges, supplier_countries
from app.services.company import missing_labels
from app.services.labels import gtin_for
from app.services.logo import find_logo
from app.services.orders import plain_number

TITLE = "Supplier Agreement"
AGREEMENT_INCOTERMS = ("EXW", "FOB")
USCC_LENGTH = 18  # a Chinese Unified Social Credit Code

# The standard clauses, in the order they're shown in Settings: key -> (title, default text,
# one bullet per line).
TERMS = {
    "pricing": ("Pricing and adjustments", (
        "The prices in this Agreement are valid for the confirmed order quantity unless both Parties agree otherwise in writing.\n"
        "Any change to the product specifications, materials, packaging, labelling, quantity or other requirements after the "
        "order is confirmed may lead to a price adjustment, which must be agreed in writing by both Parties.\n"
        "The Supplier shall tell the Buyer of anything that may affect the price before making any change.\n"
        "No price adjustment is effective unless approved in writing by both Parties.\n"
        "Any discount, rebate or special pricing agreed between the Parties shall be recorded in writing and forms part of this Agreement."
    )),
    # The three shipping clauses: the one for the order's case is both the agreement's
    # "Shipping terms" and its "Shipping responsibilities" clause, so the two always match.
    # {place}: the supplier's city and country; {port}: the port of loading and country;
    # {forwarder}: the forwarder's name and address (or "to be advised by the Buyer in
    # writing"); {within}: " within 2-3 business days of the goods being ready" (or nothing).
    "shipping_exw": ("Shipping (EXW, no free delivery)", (
        "EXW (Incoterms® 2020) – {place}. The goods are made available at the Supplier's premises; the Buyer arranges "
        "and pays for collection, export, freight, insurance and import."
    )),
    "shipping_exw_delivered": ("Shipping (EXW, free delivery to our forwarder)", (
        "EXW (Incoterms® 2020) – {place}, with the Supplier delivering the goods free of charge to the Buyer's nominated "
        "freight forwarder in China ({forwarder}){within}. From delivery to the forwarder, the Buyer is responsible for "
        "export, freight, insurance and import."
    )),
    "shipping_fob": ("Shipping (FOB)", (
        "FOB (Incoterms® 2020) – {port}. The Supplier delivers the goods on board the vessel nominated by the Buyer and "
        "handles export clearance; the Buyer is responsible for freight, insurance and import from that point."
    )),
    "quality": ("Quality control and inspection", (
        "The goods must meet the agreed specifications, including material, size, colour and finish.\n"
        "The Buyer may inspect the goods, itself or through a third party, before shipment.\n"
        "The Supplier warrants that all goods supplied under this Agreement conform to the agreed specifications and are free "
        "from material defects at the time of shipment."
    )),
    "defects": ("Defects", (
        "If defective or non-conforming units are found, the Supplier shall, at the Buyer's choice, replace them at its own "
        "cost or refund their price."
    )),
    "disputes": ("Dispute resolution", (
        "This Agreement remains in effect until both Parties have fulfilled all their obligations.\n"
        "The Parties shall try to resolve any dispute amicably. A dispute not resolved within 30 days shall be settled by arbitration."
    )),
    "amendments": ("Amendments", "Any amendment to this Agreement must be in writing and signed by both Parties."),
    "governing_law": ("Governing law", "This Agreement is governed by the laws of England and Wales."),
    "carton_rules": ("Carton rules (Packaging and labelling)", (
        "No side of a carton shall be longer than 60 cm.\n"
        "If a carton weighs more than 15 kg, affix a \"Heavy Package\" label to five sides (the four sides and the top).\n"
        "Each carton holds one SKU only and is marked with the SKU, the quantity and the carton number."
    )),
}
GENERAL_TERMS = ("pricing", "shipping", "quality", "defects", "disputes", "amendments", "governing_law")
BALANCE_WORDING = {
    "before_shipment": "before shipment",
    "against_bl": "against a copy of the Bill of Lading",
    "on_delivery": "on delivery",
}
SECTIONS = ("Parties", "Product details", "Pricing and payment", "Manufacturing and delivery",
            "Packaging and labelling", "General terms and conditions", "Signatures")
TO_BE_ADVISED = "To be advised by the Buyer in writing"
CARTONS_TO_CONFIRM = ("Carton quantity, dimensions and gross weight to be confirmed by the Supplier in writing before "
                      "shipment.")


PLACEHOLDERS = ("place", "port", "forwarder", "within")

# Every clause in Templates (account menu), saved together as one version: the Supplier
# Agreement's, the Freight Forwarding Service Agreement's (services/freight_terms.py) and the
# DDP Supplier Agreement's (services/ddp_terms.py).
ALL_TERMS = {**TERMS, **freight_terms.TERMS, **ddp_terms.TERMS}


def allowed_placeholders(key: str) -> tuple[str, ...]:
    if key in freight_terms.TERMS:
        return freight_terms.PLACEHOLDERS
    return ddp_terms.PLACEHOLDERS if key in ddp_terms.TERMS else PLACEHOLDERS


def fill(text: str, values: dict[str, str]) -> str:
    """Put the order's (or shipment's) details into a clause: {place}, {port}, {route}…"""
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)


def shipping_key(order: PurchaseOrder) -> str:
    if order.incoterm == "FOB":
        return "shipping_fob"
    return "shipping_exw_delivered" if order.free_delivery_to_forwarder else "shipping_exw"


class AgreementError(ValueError):
    """The agreement can't be made (or its figures don't add up); the message is shown."""


# ---------------------------------------------------------------- terms (Templates, account menu)


@dataclass(frozen=True)
class Terms:
    version: int  # 0: the built-in defaults (none saved yet)
    clauses: dict[str, str]
    created_by: str | None = None
    created_at: object = None

    def bullets(self, key: str) -> list[str]:
        return [line.strip() for line in (self.clauses.get(key) or "").splitlines() if line.strip()]


def default_terms() -> Terms:
    return Terms(0, {key: text for key, (_, text) in ALL_TERMS.items()})


def current_terms(db: Session) -> Terms:
    latest = db.scalar(select(AgreementTerms).order_by(AgreementTerms.version.desc()).limit(1))
    if latest is None:
        return default_terms()
    saved = json.loads(latest.clauses or "{}")
    # A version saved before a clause existed uses that clause's standard wording.
    clauses = {key: saved.get(key, text) for key, (_, text) in ALL_TERMS.items()}
    clauses.update({key: freight_terms.upgrade(clauses[key]) for key in freight_terms.TERMS})
    return Terms(latest.version, clauses, latest.created_by, latest.created_at)


def clean_terms(db: Session, clauses: dict[str, str]) -> dict[str, str]:
    """Check the clauses (each needs some text, known placeholders only) and return the whole
    set. A clause that isn't sent at all keeps its current wording."""
    current = current_terms(db).clauses
    cleaned = {}
    for key, (title, _) in ALL_TERMS.items():
        raw = clauses[key] if key in clauses else current[key]
        text = "\n".join(line.rstrip() for line in (raw or "").strip().splitlines())
        if not text.strip():
            raise AgreementError(f"{title}: please write something (each clause appears in every agreement).")
        if len(text) > 5000:
            raise AgreementError(f"{title}: too long (5,000 characters at most).")
        allowed = allowed_placeholders(key)
        unknown = sorted({name for name in re.findall(r"\{(\w+)\}", text)} - set(allowed))
        if unknown:
            raise AgreementError(f"{title}: unknown {', '.join('{' + u + '}' for u in unknown)} "
                                 f"(you can use {', '.join('{' + p + '}' for p in allowed)}).")
        cleaned[key] = text
    return cleaned


def save_terms(db: Session, clauses: dict[str, str], who: str) -> Terms:
    """Save the clauses as a new version (see clean_terms)."""
    cleaned = clean_terms(db, clauses)
    version = (db.scalar(select(func.max(AgreementTerms.version))) or 0) + 1
    db.add(AgreementTerms(version=version, clauses=json.dumps(cleaned), created_by=who))
    db.flush()
    return current_terms(db)


@dataclass(frozen=True)
class Change:
    """One saved version that changed some of a template's clauses."""
    version: int
    created_by: str | None
    created_at: object
    clauses: list[tuple[str, str, str]]  # (title, before, after)


def history(db: Session, keys) -> list[Change]:
    """The versions that changed any of these clauses, newest first, with what changed."""
    previous = default_terms().clauses
    changes = []
    for row in db.scalars(select(AgreementTerms).order_by(AgreementTerms.version)):
        saved = json.loads(row.clauses or "{}")
        now = {key: saved.get(key, previous[key]) for key in ALL_TERMS}
        changed = [(ALL_TERMS[key][0], previous[key], now[key]) for key in keys if now[key] != previous[key]]
        if changed:
            changes.append(Change(row.version, row.created_by, row.created_at, changed))
        previous = now
    return changes[::-1]


# ---------------------------------------------------------------- formatting


def money(currency: str | None, amount: Decimal | int | None) -> str:
    """USD 2,340.00 (always the currency code and two decimals)."""
    return f"{currency or ''} {Decimal(amount or 0):,.2f}".strip()


def unit_money(currency: str | None, amount: Decimal | None) -> str:
    """A unit price or rate: two decimals, like all money (USD 2.60)."""
    return money(currency, amount)


def kg_text(value) -> str:
    """A weight in kg, always 2 decimals (9.99)."""
    return "" if value is None else f"{Decimal(value).quantize(Decimal('0.01')):,.2f}"


def long_date(value: date | None) -> str:
    return value.strftime("%d %B %Y") if value else ""


def _join(*parts: str | None) -> str:
    return ", ".join(p.strip() for p in parts if p and p.strip())


# ---------------------------------------------------------------- the checklist


@dataclass(frozen=True)
class Check:
    label: str
    ok: bool
    detail: str = ""  # what's missing
    fix: str | None = None  # where to fix it
    warning: bool = False  # shown, but doesn't block


def applies(order: PurchaseOrder) -> bool:
    """This template is for EXW and FOB orders (DDP has its own: services/ddp_agreement.py)."""
    return order.incoterm in AGREEMENT_INCOTERMS


def _line_name(line: PurchaseOrderLine) -> str:
    return (line.product_name or "").strip()


def line_gaps(line: PurchaseOrderLine) -> list[str]:
    names = {"product name": _line_name(line), "colour": line.colour, "size": line.size, "material": line.material}
    return [label for label, value in names.items() if not (value or "").strip()]


def carton_gaps(line: PurchaseOrderLine) -> list[str]:
    values = {"units per carton": line.units_per_carton, "length": line.carton_length_cm, "width": line.carton_width_cm,
              "height": line.carton_height_cm, "gross weight": line.carton_weight_kg}
    return [label for label, value in values.items() if not value]


def checklist(order: PurchaseOrder, company: CompanyProfile | None) -> list[Check]:
    """Everything the agreement needs, in the order it appears. Generating is blocked until
    every check that isn't a warning is ok."""
    edit = f"/orders/{order.id}/edit"
    checks: list[Check] = []
    checks.append(Check("Incoterm EXW or FOB", order.incoterm in AGREEMENT_INCOTERMS,
                        "" if order.incoterm else "no incoterm yet", edit))
    checks += common_checks(order, company)
    if order.incoterm == "FOB":
        checks.append(Check("Port of loading (FOB)", bool((order.port_of_loading or "").strip()), "", edit))
    checks += barcode_checks(order)
    return checks


def common_checks(order: PurchaseOrder, company: CompanyProfile | None) -> list[Check]:
    """The checks every Supplier Agreement shares (EXW, FOB and DDP): the supplier's details,
    the Company profile, the lines, the deposit and the lead time."""
    edit = f"/orders/{order.id}/edit"
    supplier: Supplier | None = order.supplier
    supplier_edit = f"/suppliers/{supplier.id}/edit" if supplier else "/suppliers"
    checks: list[Check] = []
    # The registration details the supplier's country needs (services/supplier_countries.py).
    country_fields = supplier_countries.fields(supplier.country if supplier else None)
    lacking = {f.name for f in supplier_countries.missing(supplier)} if supplier else {f.name for f in country_fields if f.required}
    for f in country_fields:
        if f.name in ("representative_name", "representative_title") or not f.required:
            continue
        label = "Supplier: business registration number" if f.name == "registration_number" else f"Supplier: {f.label}"
        checks.append(Check(label, f.name not in lacking, f.label if f.name in lacking and f.name == "registration_number" else "", supplier_edit))
    for note in (supplier_countries.warnings(supplier.country, supplier) if supplier else []):
        checks.append(Check("Supplier: registration details", False, note, supplier_edit, warning=True))
    address_ok = bool(supplier and (supplier.address or "").strip() and (supplier.city or "").strip() and (supplier.country or "").strip())
    checks.append(Check("Supplier: address, city and country", address_ok, "", supplier_edit))
    checks.append(Check("Supplier: authorised representative", bool(supplier and (supplier.representative_name or "").strip()),
                        "", supplier_edit))
    missing_company = missing_labels(company or CompanyProfile())
    checks.append(Check("Company profile (the Buyer)", not missing_company, ", ".join(missing_company), "/settings#company"))
    gaps = [f"{line.display_sku}: {', '.join(line_gaps(line))}" for line in order.lines if line_gaps(line)]
    checks.append(Check("Every line: product name, colour, size and material", not gaps, "; ".join(gaps), edit))
    unpriced = [line.display_sku for line in order.lines if line.unit_price is None]
    checks.append(Check("Every line: unit price", not unpriced, ", ".join(unpriced), edit))
    checks.append(Check("Deposit", order.deposit_value is not None,
                        "Deposit amount or percentage is required before generating the Supplier Agreement." if order.deposit_value is None else "", edit))
    checks.append(Check("Production lead time", bool(order.lead_time_days), "", edit))
    return checks


def barcode_checks(order: PurchaseOrder) -> list[Check]:
    no_barcode = [line.display_sku for line in order.lines if not gtin_for(line.sku)]
    if no_barcode:
        return [Check("Barcodes (GTIN)", False, f"no GTIN for {', '.join(no_barcode)}: add it on the product (Products)",
                      None, warning=True)]
    return []


def ready(checks: list[Check]) -> bool:
    return all(c.ok or c.warning for c in checks)


# ---------------------------------------------------------------- the document (one data model, two outputs)


@dataclass
class Table:
    header: list[str]
    rows: list[list[str]]
    total: list[str] | None = None  # a bold last row
    widths: list[int] | None = None  # relative column widths


@dataclass
class Block:
    """A titled part of a section: opening paragraphs, bullets, a key/value table or a
    table. A bullet starting with "- " is a sub-point of the bullet above it."""
    title: str
    bullets: list[str] = field(default_factory=list)
    pairs: list[tuple[str, str]] = field(default_factory=list)
    table: Table | None = None
    intro: list[str] = field(default_factory=list)
    subheading: str = ""  # an unnumbered heading inside the clause above (e.g. "Destination 1: Amazon UK")

    def nested(self) -> list[tuple[str, list[str]]]:
        items: list[tuple[str, list[str]]] = []
        for bullet in self.bullets:
            if bullet.startswith("- ") and items:
                items[-1][1].append(bullet[2:].strip())
            else:
                items.append((bullet[2:].strip() if bullet.startswith("- ") else bullet, []))
        return items


@dataclass
class Section:
    title: str
    intro: str = ""
    blocks: list[Block] = field(default_factory=list)
    # How the outputs lay it out: "parties" (side-by-side party cards), "signatures" (the
    # signing panels, kept together on one page) or "" (numbered clauses and tables).
    layout: str = ""


@dataclass
class Signatory:
    party: str
    company: str
    name: str
    title: str


@dataclass
class Agreement:
    number: str
    effective_date: str
    terms_version: int
    sections: list[Section]
    signatories: list[Signatory]
    currency: str
    figures: dict  # the reconciled totals (for checks and tests)
    title: str = TITLE
    subtitle: str = ""  # e.g. "China to the UK and France"


def quantity_text(line: PurchaseOrderLine) -> str:
    """600 units, or for a multi-pack 150 sets × 2 = 300 pieces."""
    pack = line.sku.pack_qty or 1
    if pack > 1:
        return f"{line.units:,} sets × {pack} = {line.units * pack:,} pieces"
    return f"{line.units:,} units"


def barcode_line(line: PurchaseOrderLine) -> str:
    """Affix the BPB-2P-O barcode (GTIN 5065025105098) to each of the 600 units of 10" Single Oval Bread Basket.
    Always the product's GTIN: the supplier prints it on every unit (FNSKU labels are the buyer's)."""
    code = gtin_for(line.sku)
    pack = line.sku.pack_qty or 1
    what = f"{line.units:,} sets of {_line_name(line)} (one label per set)" if pack > 1 else f"{line.units:,} units of {_line_name(line)}"
    which = f"the {line.display_sku} barcode ({code})" if code else f"the {line.display_sku} barcode (supplied by the Buyer)"
    return f"Affix {which} to each of the {what}."


def payment_sentence(order: PurchaseOrder, deposit: Decimal, balance: Decimal) -> str:
    """50% deposit (USD 1,170.00) payable on signing this Agreement; balance (USD 1,170.00)
    payable before shipment."""
    when = BALANCE_WORDING.get(order.balance_terms or "before_shipment", BALANCE_WORDING["before_shipment"])
    currency = order.currency
    if not deposit:
        return f"The full amount ({money(currency, balance)}) is payable {when}."
    if order.deposit_type == "percent":
        start = f"{plain_number(order.deposit_value)}% deposit ({money(currency, deposit)})"
    else:
        start = f"Deposit of {money(currency, deposit)}"
    if not balance:
        return f"{start} payable on signing this Agreement (the full amount)."
    return f"{start} payable on signing this Agreement; balance ({money(currency, balance)}) payable {when}."


def _cartons(line: PurchaseOrderLine) -> str:
    return f"{math.ceil(line.units / line.units_per_carton):,}" if line.units_per_carton else "–"


def _cm(value) -> str:
    return plain_number(value)


def build(order: PurchaseOrder, company: CompanyProfile | None, terms: Terms) -> Agreement:
    """The whole agreement from the data. Raises AgreementError if it doesn't apply, isn't
    complete, or its figures don't reconcile."""
    if order.incoterm == "DDP":
        raise AgreementError("This agreement is for EXW and FOB orders: DDP orders have their own (services/ddp_agreement.py).")
    checks = checklist(order, company)
    if not ready(checks):
        if order.deposit_value is None:
            raise AgreementError("Deposit amount or percentage is required before generating the Supplier Agreement.")
        missing = [c.label for c in checks if not (c.ok or c.warning)]
        raise AgreementError("Not ready: " + "; ".join(missing) + ".")
    company = company or CompanyProfile()
    supplier: Supplier = order.supplier
    currency = order.currency
    lines = list(order.lines)
    exw_free = order.incoterm == "EXW" and order.free_delivery_to_forwarder is True

    # ---- figures, once, from the data, and checked
    line_totals = [line.line_total for line in lines]
    goods = sum(line_totals, Decimal("0"))
    labelling, platform, sample = order.labelling_fee_amount, order.platform_fee_amount, order.sample_cost
    vat, misc = order.vat_amount, order.misc_amount
    total = goods + labelling + platform + (sample or Decimal("0")) + vat + misc
    deposit, balance = order.deposit_amount, order.balance_amount
    if goods != order.goods_total or total != order.total_value:
        raise AgreementError("The line totals and fees don't add up to the order total: check the order.")
    if deposit + balance != total:
        raise AgreementError("The deposit and balance don't add up to the order total: check the order.")
    figures = {"goods": goods, "labelling": labelling, "platform": platform, "sample": sample, "vat": vat, "misc": misc, "total": total,
               "deposit": deposit, "balance": balance, "line_totals": line_totals}

    # ---- parties
    supplier_rows, buyer_rows = supplier_party(supplier), buyer_party(company)
    parties = Section("Parties", f"This {TITLE} (No. {order.po_number}) is made on {long_date(order.order_date)} between the "
                                 "Supplier and the Buyer below (together the \"Parties\").",
                      [Block("Supplier", pairs=supplier_rows), Block("Buyer", pairs=buyer_rows)], layout="parties")
    forwarder = order.forwarder
    if exw_free:
        if forwarder is not None:
            contact = _join(forwarder.contact_person, forwarder.phone, forwarder.email)
            rows = [("Name", forwarder.company or forwarder.name),
                    ("Address", _join(forwarder.address, forwarder.city, forwarder.country) or TO_BE_ADVISED),
                    ("Contact", contact or TO_BE_ADVISED)]
        else:
            rows = [("Name", TO_BE_ADVISED), ("Address", TO_BE_ADVISED), ("Contact", TO_BE_ADVISED)]
        parties.blocks.append(Block("Freight forwarder", pairs=rows))

    # ---- product details
    product_table = Table(
        ["SKU", "Product", "Colour", "Size", "Material", "Quantity"],
        [[line.display_sku, _line_name(line), line.colour, line.size, line.material, quantity_text(line)] for line in lines],
        widths=[16, 24, 14, 14, 14, 18],
    )
    product_blocks = [Block("Products", table=product_table)]
    custom = [line.strip() for line in (order.customisation or "").splitlines() if line.strip()]
    product_blocks.append(Block("Customisation requirements", bullets=custom or ["None."]))
    products = Section("Product details", blocks=product_blocks)

    # ---- pricing and payment
    price_rows = [[line.display_sku, _line_name(line), f"{line.units:,}", unit_money(currency, line.unit_price),
                   money(currency, total_)] for line, total_ in zip(lines, line_totals)]
    if labelling > 0:
        price_rows.append(["", "Labelling fee", "", "", money(currency, labelling)])
    if platform > 0:
        label = (f"Platform fee ({plain_number(order.platform_fee)}% of the goods)" if order.platform_fee_type == "percent"
                 else "Platform fee")
        price_rows.append(["", label, "", "", money(currency, platform)])
    price_rows.append(["", "Sample cost", "", "", money(currency, sample) if sample is not None else "N/A"])
    # VAT and miscellaneous charges: their own lines, only when the order has them.
    for prefix, title in (("vat", "VAT"), ("misc", "Miscellaneous charges")):
        charge = getattr(order, f"{prefix}_charge")
        if not charge.enabled:
            continue
        amount = vat if prefix == "vat" else misc
        what = f": {charge.description}" if prefix == "misc" and charge.description else ""
        price_rows.append(["", f"{title}{what} ({order_charges.text(charge.kind, charge.value, currency, amount, charge.rate, charge.rate_day)})",
                           "", "", money(currency, amount)])
    price_table = Table(["SKU", "Item", "Quantity", "Unit price", "Amount"], price_rows,
                        total=["", "Order total", "", "", money(currency, total)], widths=[16, 34, 12, 18, 20])
    pricing = Section("Pricing and payment", blocks=[
        Block("Prices", table=price_table),
        Block("Payment terms", bullets=[payment_sentence(order, deposit, balance), f"All amounts are in {currency}."]),
    ])

    # ---- manufacturing and delivery
    lead = [f"{order.lead_time_days} days from receipt of the deposit."]
    if order.expected_ready_date:
        lead.append(f"Expected ready date: {long_date(order.expected_ready_date)}"
                    + (" (estimated, as the deposit isn't paid yet)." if order.ready_is_estimate else "."))
    place = _join(supplier.city, "China")
    if exw_free and forwarder is not None:
        where = _join(forwarder.address, forwarder.city, forwarder.country)
        forwarder_text = f"{forwarder.company or forwarder.name}, {where}" if where else (forwarder.company or forwarder.name)
    else:
        forwarder_text = "to be advised by the Buyer in writing"
    values = {
        "place": place,
        "port": _join(order.port_of_loading, "China"),
        "forwarder": forwarder_text,
        # No delivery time entered: the default (45 days) of the goods being ready.
        "within": (f" within {order.domestic_delivery_days} business days of the goods being ready" if order.domestic_delivery_days
                   else f" {dates.within_default('the goods being ready')}") if exw_free else "",
    }
    shipping = [fill(b, values) for b in terms.bullets(shipping_key(order))]
    if order.incoterm == "FOB":
        address = [f"On board the vessel nominated by the Buyer at {values['port']}."]
    elif exw_free:
        address = [f"The Buyer's freight forwarder in China: {forwarder_text}."]
    else:
        address = [f"Collection from the Supplier's premises: {_join(supplier.address, place)}."]
    manufacturing = Section("Manufacturing and delivery", blocks=[
        Block("Production lead time", bullets=lead), Block("Shipping terms", bullets=shipping),
        Block("Delivery address", bullets=address),
    ])

    # ---- packaging and labelling
    notes = [line.strip() for line in (order.packaging_notes or "").splitlines() if line.strip()]
    # Carton details are optional on the order: lines without them are confirmed by the
    # Supplier in writing before shipment.
    with_cartons = [line for line in lines if not carton_gaps(line)]
    carton_table = Table(
        ["SKU", "Units per carton", "Carton size (cm)", "Gross weight (kg)", "Cartons"],
        [[line.display_sku, f"{line.units_per_carton:,}",
          f"{_cm(line.carton_length_cm)} × {_cm(line.carton_width_cm)} × {_cm(line.carton_height_cm)}",
          kg_text(line.carton_weight_kg), _cartons(line)] for line in with_cartons],
        widths=[20, 18, 26, 18, 18],
    ) if with_cartons else None
    to_confirm = []
    if len(with_cartons) < len(lines):
        missing = [line.display_sku for line in lines if carton_gaps(line)]
        prefix = "" if not with_cartons else f"{', '.join(missing)}: "
        to_confirm = [f"{prefix}{CARTONS_TO_CONFIRM}"]
    packaging = Section("Packaging and labelling", blocks=[
        Block("Packaging", bullets=notes or ["Export-grade cartons, packed to prevent movement and damage."]),
        Block("Cartons", table=carton_table, bullets=to_confirm + terms.bullets("carton_rules")),
        Block("Labelling", bullets=["The Buyer's barcode labels are affixed to every sellable unit:"]
              + [barcode_line(line) for line in lines]),
    ])

    # ---- general terms (only the shipping clause for this incoterm)
    general = Section("General terms and conditions")
    for key in GENERAL_TERMS:
        if key == "shipping":  # the same words as the Shipping terms above
            general.blocks.append(Block("Shipping responsibilities", bullets=shipping))
            continue
        general.blocks.append(Block(TERMS[key][0], bullets=terms.bullets(key)))

    signatories = signing_parties(supplier, company)
    sections = [parties, products, pricing, manufacturing, packaging, general,
                Section("Signatures", "IN WITNESS WHEREOF, the Parties have signed this Agreement on the date first written above.",
                        layout="signatures")]
    return Agreement(order.po_number, long_date(order.order_date), terms.version, sections, signatories, currency, figures)


# ---------------------------------------------------------------- shared by every Supplier Agreement (EXW, FOB and DDP)


def supplier_name(supplier: Supplier) -> str:
    """The supplier's name as the agreement shows it (UK: the Companies House registered name)."""
    registered = (supplier.registered_name or "").strip() if supplier.country == "United Kingdom" else ""
    return registered or supplier.company or supplier.name


def supplier_party(supplier: Supplier) -> list[tuple[str, str]]:
    """The Supplier's party card: the registration details as its country names them (UK: the
    registered name; China: the USCC; Pakistan: the SECP number, NTN and STRN when given)."""
    return [("Business name", supplier_name(supplier)),
            ("Address", _join(supplier.address, supplier.city, supplier.country)),
            *supplier_countries.agreement_rows(supplier)]


def buyer_party(company: CompanyProfile) -> list[tuple[str, str]]:
    """The Buyer's party card (the Company profile)."""
    buyer_name = company.legal_name + (f" (trading as {company.trading_name})" if company.trading_name else "")
    rows = [("Business name", buyer_name),
            ("Registered address", _join(company.address, company.city, company.postcode, company.country)),
            ("Company number", company.company_number)]
    if (company.vat_number or "").strip():  # only when it's set (Settings -> Company profile)
        rows.append(("VAT number", company.vat_number.strip()))
    return rows


def signing_parties(supplier: Supplier, company: CompanyProfile) -> list[Signatory]:
    return [
        Signatory("Buyer", company.legal_name, company.signatory_name, company.signatory_title),
        Signatory("Supplier", supplier_name(supplier), supplier.representative_name, supplier.representative_title or ""),
    ]


# ---------------------------------------------------------------- outputs


LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def _logo_data_uri() -> str | None:
    path = find_logo()
    if path is None or path.suffix.lower() not in LOGO_TYPES:
        return None
    return f"data:{LOGO_TYPES[path.suffix.lower()]};base64,{base64.b64encode(path.read_bytes()).decode()}"


FONTS = Path(__file__).resolve().parent.parent / "static" / "vendor" / "fonts" / "inter"


def html(doc: Agreement) -> str:
    """The printable page both PDFs are made from (templates/agreement_document.html)."""
    from app.templating import templates  # avoid an import loop

    return templates.env.get_template("agreement_document.html").render(
        doc=doc, title=doc.title, logo=_logo_data_uri(), fonts=FONTS.as_uri(),
        contents=[section.title for section in doc.sections])


def render(doc: Agreement):
    """The laid-out PDF pages (WeasyPrint), for writing or measuring."""
    from weasyprint import HTML  # heavy: only for this

    return HTML(string=html(doc)).render()


def pdf(doc: Agreement) -> bytes:
    return render(doc).write_pdf()


def docx(doc: Agreement) -> bytes:
    """The same agreement as an editable Word file, in the same design as the PDF: a header
    band, side-by-side party cards, numbered clauses, light data tables and signing panels.
    Spacing and fonts come from Word styles (Normal, Heading 1/2, List Bullet, …), not from
    blank paragraphs, so edits keep the layout."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    ink, muted, accent, rule, shade = (RGBColor(0x0F, 0x17, 0x2A), RGBColor(0x64, 0x74, 0x8B),
                                       RGBColor(0x04, 0x78, 0x57), "CBD5E1", "F1F5F9")
    font = "Arial"  # a sans-serif every copy of Word has (the PDF uses Inter, bundled with the app)
    document = Document()
    section = document.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    section.left_margin = section.right_margin = Cm(1.8)
    section.top_margin, section.bottom_margin = Cm(1.6), Cm(1.8)
    usable = 17.4  # cm between the margins

    # ---- styles
    styles = document.styles
    normal = styles["Normal"]
    normal.font.name, normal.font.size, normal.font.color.rgb = font, Pt(9.5), RGBColor(0x1E, 0x29, 0x3B)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), font)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.2
    normal.paragraph_format.widow_control = True
    for name, size, before, after, colour in (("Title", 18, 0, 2, ink), ("Heading 1", 12.5, 14, 6, ink),
                                              ("Heading 2", 10.5, 8, 3, ink)):
        style = styles[name]
        style.font.name, style.font.size, style.font.bold, style.font.color.rgb = font, Pt(size), True, colour
        style.element.rPr.rFonts.set(qn("w:eastAsia"), font)
        style.paragraph_format.space_before, style.paragraph_format.space_after = Pt(before), Pt(after)
        style.paragraph_format.keep_with_next = True
    for name in ("List Bullet", "List Bullet 2"):
        styles[name].font.name, styles[name].font.size = font, Pt(9.5)
        styles[name].paragraph_format.space_after = Pt(3)
    small = styles.add_style("Agreement Small", 1)  # 1 = paragraph style
    small.base_style = normal
    small.font.size, small.font.color.rgb = Pt(7.5), muted
    small.paragraph_format.space_after = Pt(0)
    role = styles.add_style("Agreement Role", 1)
    role.base_style = normal
    role.font.size, role.font.bold, role.font.color.rgb, role.font.all_caps = Pt(7.5), True, accent, True
    role.paragraph_format.space_after = Pt(1)
    cell_style = styles.add_style("Agreement Cell", 1)
    cell_style.base_style = normal
    cell_style.font.size = Pt(8.8)
    cell_style.paragraph_format.space_after = Pt(0)
    cell_style.paragraph_format.line_spacing = 1.1

    # ---- low-level helpers
    def borders(cell_or_table, sides: dict[str, tuple[str, int]], table=False):
        """sides: {"top": (colour, eighths of a point), ...}; colour "nil" removes it."""
        element = cell_or_table._tbl if table else cell_or_table._tc
        props = element.tblPr if table else element.get_or_add_tcPr()
        box = OxmlElement("w:tblBorders" if table else "w:tcBorders")
        for side, (colour, size) in sides.items():
            edge = OxmlElement(f"w:{side}")
            edge.set(qn("w:val"), "nil" if colour == "nil" else "single")
            if colour != "nil":
                edge.set(qn("w:sz"), str(size))
                edge.set(qn("w:color"), colour)
            box.append(edge)
        props.append(box)

    def fill(cell, colour: str):
        shading = OxmlElement("w:shd")
        shading.set(qn("w:val"), "clear")
        shading.set(qn("w:fill"), colour)
        cell._tc.get_or_add_tcPr().append(shading)

    def no_borders(table):
        borders(table, {side: ("nil", 0) for side in ("top", "left", "bottom", "right", "insideH", "insideV")}, table=True)

    def keep_rows(table, header=True):
        for row in table.rows:
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        if header:
            table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))

    def widths(table, weights):
        for c, weight in enumerate(weights):
            for row in table.rows:
                row.cells[c].width = Cm(usable * weight / sum(weights))

    def write(cell, text: str, style="Agreement Cell", bold=False, align=None, keep=False):
        paragraph = cell.paragraphs[0] if not cell.paragraphs[0].text and len(cell.paragraphs) == 1 and not cell.paragraphs[0].runs else cell.add_paragraph()
        paragraph.style = styles[style]
        run = paragraph.add_run(text or "")
        run.bold = bold or None
        if align:
            paragraph.alignment = align
        paragraph.paragraph_format.keep_with_next = keep or None
        return paragraph

    def field_run(paragraph, code: str) -> None:
        run = paragraph.add_run()
        for kind, text in (("begin", None), (None, code), ("separate", None), (None, "1"), ("end", None)):
            if kind:
                element = OxmlElement("w:fldChar")
                element.set(qn("w:fldCharType"), kind)
            elif text == code:
                element = OxmlElement("w:instrText")
                element.set(qn("xml:space"), "preserve")
                element.text = f" {code} "
            else:
                element = OxmlElement("w:t")
                element.text = text
            run._r.append(element)

    # ---- footer on every page: "SH-2026-001 · Freight Forwarder Agreement · Page X of Y"
    footer = section.footer.paragraphs[0]
    footer.style = small
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run(f"{doc.number} · {doc.title} · Page ")
    field_run(footer, "PAGE")
    footer.add_run(" of ")
    field_run(footer, "NUMPAGES")

    # ---- header band: logo, title, subtitle | number and date
    band = document.add_table(rows=1, cols=2)
    no_borders(band)
    widths(band, [70, 30])
    left, right = band.rows[0].cells
    for cell in (left, right):
        fill(cell, shade)
    borders(left, {"left": ("047857", 36)})
    logo = find_logo()
    if logo is not None and logo.suffix.lower() in (".png", ".jpg", ".jpeg"):
        left.paragraphs[0].add_run().add_picture(str(logo), height=Cm(1.1))
    title = write(left, doc.title, style="Title")
    title.paragraph_format.keep_with_next = None
    if doc.subtitle:
        sub = write(left, doc.subtitle, bold=True)
        sub.runs[0].font.size, sub.runs[0].font.color.rgb = Pt(10.5), RGBColor(0x33, 0x41, 0x55)
    number = write(right, f"Agreement No. {doc.number}", bold=True, align=WD_ALIGN_PARAGRAPH.RIGHT)
    number.runs[0].font.size = Pt(10)
    write(right, f"Effective date {doc.effective_date}", style="Agreement Small", align=WD_ALIGN_PARAGRAPH.RIGHT)
    document.add_paragraph()

    # ---- contents
    for n, name in enumerate([s.title for s in doc.sections], 1):
        document.add_paragraph(f"{n}. {name}", style=small)

    numeric = {"Quantity", "Unit price", "Amount", "Units per carton", "Gross weight (kg)", "Cartons", "Units",
               "Rate/kg", "Weight (kg)", "Total", "kg / carton", "Gross kg", "CBM", "Unit price (DDP)", "Line total"}

    def data_table(t: Table):
        rows = [t.header] + t.rows + ([t.total] if t.total else [])
        table = document.add_table(rows=len(rows), cols=len(t.header))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        no_borders(table)
        for r, values in enumerate(rows):
            head, total = r == 0, bool(t.total) and r == len(rows) - 1
            for c, value in enumerate(values):
                cell = table.cell(r, c)
                align = WD_ALIGN_PARAGRAPH.RIGHT if t.header[c] in numeric else None
                write(cell, value, bold=head or total, align=align)
                if head:
                    fill(cell, shade)
                    borders(cell, {"bottom": (rule, 6)})
                elif total:
                    fill(cell, "F8FAFC")
                    borders(cell, {"top": ("94A3B8", 8)})
                else:
                    borders(cell, {"bottom": ("E2E8F0", 4)})
        if t.widths:
            widths(table, t.widths)
        keep_rows(table)
        document.add_paragraph().paragraph_format.space_after = Pt(2)

    def pairs_table(pairs):
        table = document.add_table(rows=len(pairs), cols=2)
        no_borders(table)
        for r, (key, value) in enumerate(pairs):
            k, v = table.rows[r].cells
            write(k, key).runs[0].font.color.rgb = muted
            write(v, value)
            for cell in (k, v):
                borders(cell, {"bottom": ("E2E8F0", 4)})
        widths(table, [30, 70])
        keep_rows(table, header=False)
        document.add_paragraph().paragraph_format.space_after = Pt(2)

    def bullets(block: Block):
        for bullet, subs in block.nested():
            document.add_paragraph(bullet, style="List Bullet")
            for sub in subs:
                document.add_paragraph(sub, style="List Bullet 2")

    def panels(items, build):
        """Side-by-side bordered panels (two per row)."""
        table = document.add_table(rows=(len(items) + 1) // 2, cols=2)
        no_borders(table)
        widths(table, [50, 50])
        for i, item in enumerate(items):
            cell = table.cell(i // 2, i % 2)
            borders(cell, {side: (rule, 6) for side in ("top", "left", "bottom", "right")})
            build(cell, item)
        keep_rows(table, header=False)
        return table

    def party_card(cell, block: Block):
        write(cell, block.title.rstrip(":"), style="Agreement Role", keep=True)
        name = write(cell, block.pairs[0][1], bold=True, keep=True)
        name.runs[0].font.size = Pt(10)
        for key, value in block.pairs[1:]:
            write(cell, key, style="Agreement Small", keep=True)
            write(cell, value, keep=True)

    def signing_panel(cell, s: Signatory):
        write(cell, s.party, style="Agreement Role", keep=True)
        company = write(cell, s.company, bold=True, keep=True)
        company.runs[0].font.size = Pt(10)
        for label, value in (("Authorised signatory", s.name), ("Title", s.title)):
            write(cell, label, style="Agreement Small", keep=True)
            write(cell, value or " ", keep=True)
        for label in ("Signature", "Date"):
            line = write(cell, "", keep=True)
            line.paragraph_format.space_before = Pt(18)
            bottom = OxmlElement("w:pBdr")
            edge = OxmlElement("w:bottom")
            for key, val in (("w:val", "single"), ("w:sz", "6"), ("w:color", "475569"), ("w:space", "1")):
                edge.set(qn(key), val)
            bottom.append(edge)
            line._p.get_or_add_pPr().append(bottom)
            write(cell, label, style="Agreement Small", keep=True)
        stamp = write(cell, "Company stamp", style="Agreement Small", align=WD_ALIGN_PARAGRAPH.CENTER, keep=True)
        stamp.paragraph_format.space_before = Pt(10)
        stamp.paragraph_format.space_after = Pt(28)

    # ---- sections
    for n, sec in enumerate(doc.sections, 1):
        signing = sec.layout == "signatures"
        heading = document.add_paragraph(f"{n}. {sec.title}", style="Heading 1")
        heading.runs[0].font.color.rgb = ink
        if sec.intro:
            intro = document.add_paragraph(sec.intro)
            intro.paragraph_format.keep_with_next = signing or None
        if signing:
            panels(doc.signatories, signing_panel)
            end = document.add_paragraph("End of Agreement", style="Heading 2")
            end.alignment = WD_ALIGN_PARAGRAPH.CENTER
            continue
        if sec.layout == "parties":
            panels([b for b in sec.blocks if b.pairs], party_card)
            for block in sec.blocks:
                if not block.pairs:
                    for paragraph in block.intro:
                        document.add_paragraph(paragraph)
                    bullets(block)
            continue
        m = 0
        for block in sec.blocks:
            if block.title:
                m += 1
                document.add_paragraph(f"{n}.{m} {block.title.rstrip(':')}",
                                       style="Heading 2")
            if block.subheading:
                document.add_paragraph().add_run(block.subheading).bold = True
            for paragraph in block.intro:
                document.add_paragraph(paragraph)
            if block.pairs:
                pairs_table(block.pairs)
            if block.table:
                data_table(block.table)
            bullets(block)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def file_stem(doc: Agreement, stamp: str) -> str:
    """Supplier Agreement PO-2026-001 2026-10-09 1432"""
    return f"{TITLE} {doc.number} {stamp}"
