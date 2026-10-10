"""The Supplier Agreement for EXW and FOB orders (PLAN.md section 9).

Everything in it comes from the app's data, once: `build()` works out every party, product,
quantity, price, total, payment sentence, delivery term, carton and barcode line from the
order, its supplier and forwarder, the SKUs and the company profile, and checks the totals
reconcile. Both outputs are drawn from that one result: the PDF (templates/
supplier_agreement.html through WeasyPrint, for signing) and the Word file (python-docx, for
small one-off changes), so they can never disagree. The standard clauses (pricing, shipping
responsibilities for the incoterm, quality, defects, disputes, amendments, governing law,
carton rules) live in Templates (account menu), version-stamped; until one is saved, the
defaults below.

DDP orders get their own template later. Freight agreements reuse these output renderers.
"""
import base64
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AgreementTerms, CompanyProfile, PurchaseOrder, PurchaseOrderLine, Supplier
from app.services import freight_terms
from app.services.company import missing_labels
from app.services.labels import barcode_for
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
# Agreement's, then the Freight Forwarding Service Agreement's (services/freight_terms.py).
ALL_TERMS = {**TERMS, **freight_terms.TERMS}


def allowed_placeholders(key: str) -> tuple[str, ...]:
    return freight_terms.PLACEHOLDERS if key in freight_terms.TERMS else PLACEHOLDERS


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
    """A unit price: two decimals, more only when the price has them (USD 2.60, USD 2.5375)."""
    value = Decimal(amount or 0).normalize()
    places = max(2, -value.as_tuple().exponent if value.as_tuple().exponent < 0 else 0)
    return f"{currency or ''} {Decimal(amount or 0):,.{min(places, 4)}f}".strip()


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
    """This template is for EXW and FOB orders (DDP has its own, coming)."""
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
    supplier: Supplier | None = order.supplier
    supplier_edit = f"/suppliers/{supplier.id}/edit" if supplier else "/suppliers"
    checks: list[Check] = []
    checks.append(Check("Incoterm EXW or FOB", order.incoterm in AGREEMENT_INCOTERMS,
                        "" if order.incoterm else "no incoterm yet", edit))
    reg = (supplier.registration_number or "").strip() if supplier else ""
    checks.append(Check("Supplier: business registration number", bool(reg), "", supplier_edit))
    if reg and len(reg) != USCC_LENGTH:
        checks.append(Check("Supplier: registration number length", False,
                            f"it has {len(reg)} characters; a Chinese USCC has {USCC_LENGTH}", supplier_edit, warning=True))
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
    if order.incoterm == "FOB":
        checks.append(Check("Port of loading (FOB)", bool((order.port_of_loading or "").strip()), "", edit))
    no_barcode = [line.display_sku for line in order.lines if not barcode_for(line.sku)]
    if no_barcode:
        checks.append(Check("Barcodes (FNSKU or GTIN)", False, f"none known for {', '.join(no_barcode)}", None, warning=True))
    return checks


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
    """Affix the BPB-2P-O barcode (FNSKU X002OJ4FTP) to each of the 600 units of 10" Single Oval Bread Basket."""
    code = barcode_for(line.sku)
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
        raise AgreementError("DDP agreement template coming soon: this one is for EXW and FOB orders.")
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
    total = goods + labelling + platform + (sample or Decimal("0"))
    deposit, balance = order.deposit_amount, order.balance_amount
    if goods != order.goods_total or total != order.total_value:
        raise AgreementError("The line totals and fees don't add up to the order total: check the order.")
    if deposit + balance != total:
        raise AgreementError("The deposit and balance don't add up to the order total: check the order.")
    figures = {"goods": goods, "labelling": labelling, "platform": platform, "sample": sample, "total": total,
               "deposit": deposit, "balance": balance, "line_totals": line_totals}

    # ---- parties
    supplier_rows = [("Business name", supplier.company or supplier.name),
                     ("Address", _join(supplier.address, supplier.city, supplier.country)),
                     ("Business registration number", supplier.registration_number.strip())]
    buyer_name = company.legal_name + (f" (trading as {company.trading_name})" if company.trading_name else "")
    buyer_rows = [("Business name", buyer_name),
                  ("Registered address", _join(company.address, company.city, company.postcode, company.country)),
                  ("Company number", company.company_number)]
    parties = Section("Parties", f"This {TITLE} (No. {order.po_number}) is made on {long_date(order.order_date)} between the "
                                 "Supplier and the Buyer below (together the \"Parties\").",
                      [Block("Supplier", pairs=supplier_rows), Block("Buyer", pairs=buyer_rows)])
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
        "within": f" within {order.domestic_delivery_days} business days of the goods being ready"
                  if exw_free and order.domestic_delivery_days else "",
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
          plain_number(line.carton_weight_kg), _cartons(line)] for line in with_cartons],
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

    signatories = [
        Signatory("Buyer", company.legal_name, company.signatory_name, company.signatory_title),
        Signatory("Supplier", supplier.company or supplier.name, supplier.representative_name,
                  supplier.representative_title or ""),
    ]
    sections = [parties, products, pricing, manufacturing, packaging, general,
                Section("Signatures", "IN WITNESS WHEREOF, the Parties have signed this Agreement on the date first written above.")]
    return Agreement(order.po_number, long_date(order.order_date), terms.version, sections, signatories, currency, figures)


# ---------------------------------------------------------------- outputs


LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def _logo_data_uri() -> str | None:
    path = find_logo()
    if path is None or path.suffix.lower() not in LOGO_TYPES:
        return None
    return f"data:{LOGO_TYPES[path.suffix.lower()]};base64,{base64.b64encode(path.read_bytes()).decode()}"


def html(doc: Agreement) -> str:
    from app.templating import templates  # avoid an import loop

    return templates.env.get_template("supplier_agreement.html").render(doc=doc, title=doc.title, logo=_logo_data_uri(),
                                                                      contents=[section.title for section in doc.sections])


def pdf(doc: Agreement) -> bytes:
    from weasyprint import HTML  # heavy: only for this

    return HTML(string=html(doc)).write_pdf()


def docx(doc: Agreement) -> bytes:
    """The same agreement as an editable Word file."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin"):
        setattr(section, side, Cm(2.2))
    section.top_margin, section.bottom_margin = Cm(2.2), Cm(2.0)
    normal = document.styles["Normal"]
    normal.font.name, normal.font.size = "Arial", Pt(10)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
    for name, size in (("Title", 20), ("Heading 1", 13), ("Heading 2", 11)):
        style = document.styles[name]
        style.font.name, style.font.size, style.font.color.rgb = "Arial", Pt(size), RGBColor(0x0F, 0x17, 0x2A)
        style.paragraph_format.keep_with_next = True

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

    # Header: the logo; footer: "PO-2026-001 · Supplier Agreement · Page X of Y".
    logo = find_logo()
    if logo is not None and logo.suffix.lower() in (".png", ".jpg", ".jpeg"):
        section.header.paragraphs[0].add_run().add_picture(str(logo), height=Cm(1.2))
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run(f"{doc.number} · {doc.title} · Page ")
    field_run(footer, "PAGE")
    footer.add_run(" of ")
    field_run(footer, "NUMPAGES")
    for run in footer.runs:
        run.font.size = Pt(8)

    def keep_rows_together(table) -> None:
        for row in table.rows:
            props = row._tr.get_or_add_trPr()
            props.append(OxmlElement("w:cantSplit"))
        header = table.rows[0]._tr.get_or_add_trPr()
        header.append(OxmlElement("w:tblHeader"))

    def add_table(header: list[str] | None, rows: list[list[str]], total: list[str] | None = None, widths=None):
        all_rows = ([header] if header else []) + rows + ([total] if total else [])
        table = document.add_table(rows=len(all_rows), cols=len(all_rows[0]))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for r, values in enumerate(all_rows):
            bold = (header and r == 0) or (total and r == len(all_rows) - 1)
            for c, value in enumerate(values):
                cell = table.cell(r, c)
                cell.text = value or ""
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.size, run.font.bold = Pt(9), bool(bold)
        if widths:
            usable = 16.6  # cm between the margins
            for c, weight in enumerate(widths):
                for row in table.rows:
                    row.cells[c].width = Cm(usable * weight / sum(widths))
        keep_rows_together(table)
        document.add_paragraph()
        return table

    title = document.add_paragraph(doc.title, style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if doc.subtitle:
        subtitle = document.add_paragraph(doc.subtitle)
        subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
        subtitle.runs[0].font.size, subtitle.runs[0].font.bold = Pt(12), True
    meta = document.add_paragraph(f"Agreement No. {doc.number} · Effective date {doc.effective_date}")
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.add_paragraph("Contents", style="Heading 2")
    for n, name in enumerate([section.title for section in doc.sections], 1):
        document.add_paragraph(f"{n}. {name}")
    for n, sec in enumerate(doc.sections, 1):
        document.add_paragraph(f"{n}. {sec.title}", style="Heading 1")
        if sec.intro:
            document.add_paragraph(sec.intro)
        for block in sec.blocks:
            if block.title:
                document.add_paragraph(block.title, style="Heading 2")
            for paragraph in block.intro:
                document.add_paragraph(paragraph)
            if block.pairs:
                table = add_table(None, [[k, v] for k, v in block.pairs], widths=[30, 70])
                for row in table.rows:
                    for run in row.cells[0].paragraphs[0].runs:
                        run.font.bold = True
            if block.table:
                add_table(block.table.header, block.table.rows, block.table.total, block.table.widths)
            for bullet, subs in block.nested():
                document.add_paragraph(bullet, style="List Bullet")
                for sub in subs:
                    document.add_paragraph(sub, style="List Bullet 2")
    # Signatures
    rows = [["", *[s.party for s in doc.signatories]],
            ["Company", *[s.company for s in doc.signatories]],
            ["Authorised representative", *[s.name for s in doc.signatories]],
            ["Designation", *[s.title for s in doc.signatories]],
            ["Signature / Stamp", *["\n\n" for s in doc.signatories]],
            ["Date", *["" for s in doc.signatories]]]
    if len(doc.signatories) == 2:
        add_table(None, rows, widths=[26, 37, 37])
    else:
        for signatory in doc.signatories:
            add_table(None, [["", signatory.party], ["Company", signatory.company],
                ["Authorised representative", signatory.name], ["Designation", signatory.title],
                ["Signature / Stamp", "\n\n"], ["Date", ""]], widths=[32, 68])
    end = document.add_paragraph(f"End of Agreement · standard terms version {doc.terms_version}")
    end.alignment = WD_ALIGN_PARAGRAPH.CENTER
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def file_stem(doc: Agreement, stamp: str) -> str:
    """Supplier Agreement PO-2026-001 2026-10-09 1432"""
    return f"{TITLE} {doc.number} {stamp}"
