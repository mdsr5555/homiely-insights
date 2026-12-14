"""Release reconciliation, read-only: prove a release's migrations kept every order and shipment.

    python release_reconcile.py snapshot > before.json     before migrating
    python release_reconcile.py compare before.json        after migrating: the report
    python release_reconcile.py landed                     the landed costs, and what's missing
    python release_reconcile.py checklist [before.json]    real orders and shipments to open, with
                                                           the figures each page should show

Run inside an environment's web container (docs/RELEASE-v0.6.0.md has the exact commands). It is
one file that works with the code that's running, old or new: copy it into the container
(docker compose cp) and run it there, so the snapshot can be taken while the old version (and
its database) is still in place. It uses that version's own models and freight sums, so "before"
is what the old version showed and charged, and "after" what the new one does.

snapshot: every order (status, lines, units, prices, totals, payments, linked shipments, DDP
destinations) and every shipment (status, destinations, units per SKU per destination, cartons,
gross weight, CBM, chargeable weight, freight and fee amounts, tracking, FBA IDs), plus counts
(suppliers, returns, sales rows, activity log, catalogue links, users) and a fingerprint of the
Amazon catalogue links. No personal data: no addresses, emails or names; free text (notes,
terms) is kept only as a fingerprint, so a change shows without the text being copied.

compare: everything that matches, everything that changed (before -> after), what's new, and the
shipments without a packing list after the upgrade (the ones migration 0048 left as they were).
Exit code: 0 everything matches; 1 a total differs or an order, shipment, supplier, user or
Amazon catalogue link went missing (STOP); 3 the totals match but other values changed (check).

Nothing is written: the database transaction is read-only.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())  # the app (/app in the container), when run as a copied file

CENT, HUNDREDTH, THOUSANDTH = Decimal("0.01"), Decimal("0.01"), Decimal("0.001")
# Stored but not compared: timestamps that move by themselves, and Amazon's own status checks.
VOLATILE = {"created_at", "updated_at", "amazon_checked_at", "asana_error", "asana_pending"}
# Filled in by Amazon's inbound check (the worker runs it as it starts): listed as notes, not as
# changes, since a migration doesn't touch them.
SYNCED = {"amazon_status", "amazon_reference_id"}
# Never copied out (personal or free text): kept as a fingerprint only.
FINGERPRINT = {"address", "origin_address", "notes", "payment_terms", "freight_terms", "customisation",
               "packaging_notes", "label_notes", "shortfall", "shortfall_reason", "test_reason", "amazon_reference_id",
               "product_name", "material", "colour", "size", "vessel", "voyage", "asana_task_url", "alibaba_url"}


# ---------------------------------------------------------------- values

def _q(value, step) -> str | None:
    if value is None:
        return None
    return str(Decimal(value).quantize(step, rounding=ROUND_HALF_UP))


def money(value) -> str | None:
    return _q(value, CENT)


def kg(value) -> str | None:
    return _q(value, HUNDREDTH)


def cbm(value) -> str | None:
    return _q(value, THOUSANDTH)


def plain(value):
    """A stored value as JSON: decimals without trailing zeros (12.5000 and 12.5 are equal)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        text = f"{value.normalize():f}"
        return "0" if text in ("-0", "") else text
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def fingerprint(value) -> str | None:
    if value in (None, ""):
        return None
    return "sha256:" + hashlib.sha256(str(value).encode()).hexdigest()[:16]


def fields(obj) -> dict:
    """An ORM object's stored columns (this version's), personal and free text fingerprinted."""
    found = {}
    for attr in obj.__mapper__.column_attrs:
        key = attr.key
        if key in VOLATILE:
            continue
        value = getattr(obj, key)
        found[key] = fingerprint(value) if key in FINGERPRINT else plain(value)
    return found


def _get(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:  # a property this version doesn't have, or can't work out
        return default


# ---------------------------------------------------------------- snapshot

def _session():
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.db import get_engine
    engine = get_engine()
    session = Session(bind=engine)
    if engine.dialect.name == "postgresql":
        session.execute(text("SET TRANSACTION READ ONLY"))  # nothing can be written, whatever happens
    return session


def _orders(db) -> dict:
    from sqlalchemy import select

    from app.models import PurchaseOrder
    found = {}
    for order in db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id)):
        lines = {}
        for line in sorted(order.lines, key=lambda l: (l.position or 0, l.id)):
            lines[str(line.id)] = {
                "sku": line.sku.seller_sku if line.sku else None, "units": line.units,
                "unit_price": plain(line.unit_price), "target_unit_price": plain(_get(line, "target_unit_price")),
                "shipped_units": _get(line, "shipped_units"),
                "line_total": money(_get(line, "line_total")) if _get(line, "line_total") is not None else None,
            }
        ddp = {}
        for d in _get(order, "ddp_destinations", []) or []:
            units = defaultdict(int)
            for l in d.lines:
                units[l.sku.seller_sku if l.sku else str(l.sku_id)] += l.units
            ddp[str(d.id)] = {"destination": d.destination, "fba_shipment_id": d.fba_shipment_id, "fc_code": d.fc_code,
                              "received": d.received_at is not None, "units_by_sku": dict(sorted(units.items()))}
        found[order.po_number] = {
            "fields": fields(order),
            "totals": {
                "total_units": _get(order, "total_units"), "shipped_units": _get(order, "shipped_units"),
                "remaining_units": _get(order, "remaining_units"),
                "goods_total": money(_get(order, "goods_total")), "labelling_fee": money(_get(order, "labelling_fee_amount")),
                "platform_fee": money(_get(order, "platform_fee_amount")), "fees_total": money(_get(order, "fees_total")),
                "total_value": money(_get(order, "total_value")),
                "deposit": money(_get(order, "deposit_amount")), "balance": money(_get(order, "balance_amount")),
            },
            "lines": lines,
            "shipments": [s.shipment_number for s in order.shipments],
            "ddp_destinations": ddp,
        }
    return found


def _shipments(db) -> dict:
    from sqlalchemy import select

    from app.models import Shipment
    from app.services import freight
    found = {}
    for shipment in db.scalars(select(Shipment).order_by(Shipment.id)):
        summary = freight.summary(shipment)
        costs = {id(leg): cost for leg, cost in summary["legs"]}
        legs = {}
        for leg in shipment.legs:
            cost = costs.get(id(leg))
            units = defaultdict(int)
            for line in leg.lines:
                units[line.sku.seller_sku if line.sku else str(line.sku_id)] += line.units
            tracking = sorted(t.number for t in (_get(leg, "tracking", []) or []))
            legs[str(leg.id)] = {
                "destination": leg.destination,
                "fields": fields(leg),
                "units_by_sku": dict(sorted(units.items())),
                "cartons": [[g.cartons, plain(g.length_cm), plain(g.width_cm), plain(g.height_cm), plain(g.weight_kg)]
                            for g in leg.cartons],
                "tracking": tracking,
                "totals": {
                    "units": leg.total_units, "cartons": leg.total_cartons,
                    "gross_kg": kg(cost.gross) if cost else None, "volumetric_kg": kg(cost.volumetric) if cost else None,
                    "chargeable_kg": kg(cost.chargeable) if cost else None, "cbm": cbm(cost.cbm) if cost else None,
                    "freight": money(cost.cost) if cost and cost.cost is not None else None,
                    "misc_charges": money(_get(leg, "misc_amount")) if _get(leg, "misc_amount") is not None else None,
                },
            }
        found[shipment.shipment_number] = {
            "order": shipment.order.po_number if shipment.order else None,
            "fields": fields(shipment),
            "totals": {
                "units": shipment.total_units, "cartons": shipment.total_cartons,
                "gross_kg": kg(shipment.total_weight), "cbm": cbm(shipment.total_cbm),
                "received": _get(shipment, "total_received"),
                "freight": money(summary["freight"]), "pickup": money(summary["pickup"]),
                "platform_fee": money(summary["platform"]), "misc_charges": money(summary.get("misc") or 0),
                "total": money(summary["total"]), "freight_complete": summary["complete"],
            },
            "legs": legs,
            "shipment_tracking": sorted(t.number for t in (_get(shipment, "tracking", []) or [])),
        }
    return found


COUNTED = {
    "suppliers": "suppliers", "users": "users", "activity log entries": "activities",
    "Amazon returns": "amazon_returns", "Amazon sales rows (daily)": "daily_sales",
    "eBay orders": "ebay_orders", "eBay order lines": "ebay_order_lines",
    "master products": "product_variants", "catalogue links (all)": "marketplace_listings",
    "eBay links": "ebay_product_mappings", "product costs": "product_costs",
    "orders": "purchase_orders", "shipments": "shipments",
}


def _counts(db) -> dict:
    from sqlalchemy import inspect, text
    present = set(inspect(db.connection()).get_table_names())
    found = {}
    for name, table in COUNTED.items():
        found[name] = db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() if table in present else None  # noqa: S608 (fixed names)
    if "marketplace_listings" in present:
        for provider, mapped, n in db.execute(text(
                "SELECT provider, variant_id IS NOT NULL, COUNT(*) FROM marketplace_listings GROUP BY 1, 2")):
            found[f"catalogue links: {provider}, {'linked to a product' if mapped else 'not linked'}"] = n
    return found


def _amazon_links(db) -> dict:
    """Every Amazon catalogue link (Amazon SKU -> master product): its count and fingerprint, and
    the list itself (SKU codes and product ids only), so a lost or moved link is named. By SKU, not
    by marketplace: the same SKU recorded without a marketplace and under UK is one link
    (migration 0051 merges such twins), so merging them isn't a change."""
    from sqlalchemy import inspect, text
    if "marketplace_listings" not in inspect(db.connection()).get_table_names():
        return {"count": 0, "fingerprint": None, "links": []}
    rows = sorted({f"{r[0]}|{r[1]}|{r[2]}->{r[3]}" for r in db.execute(text(
        "SELECT seller_account, marketplace_sku, variation_identifier, variant_id FROM marketplace_listings "
        "WHERE provider = 'amazon' AND variant_id IS NOT NULL"))})
    return {"count": len(rows), "fingerprint": fingerprint("\n".join(rows)), "links": rows}


def snapshot(db) -> dict:
    from sqlalchemy import inspect, text
    version = None
    if "alembic_version" in inspect(db.connection()).get_table_names():
        version = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    return {
        "meta": {"taken_at": datetime.now(UTC).isoformat(timespec="seconds"), "environment": os.environ.get("APP_ENV"),
                 "database_version": version},
        "orders": _orders(db),
        "shipments": _shipments(db),
        "counts": _counts(db),
        "amazon_links": _amazon_links(db),
    }


# ---------------------------------------------------------------- compare

class Report:
    def __init__(self):
        self.failures: list[str] = []  # totals, missing records: STOP
        self.changes: list[str] = []  # other values
        self.matches: list[str] = []
        self.notes: list[str] = []

    def total(self, where, name, before, after, why=""):
        self.failures.append(f"{where}: {name} {before} -> {after}{'  (' + why + ')' if why else ''}")

    def change(self, where, name, before, after, why=""):
        self.changes.append(f"{where}: {name} {before!r} -> {after!r}{'  (' + why + ')' if why else ''}")


def _more_than_cents(value) -> bool:
    return value is not None and Decimal(value) != Decimal(value).quantize(CENT)


def _compare_fields(report, where, before: dict, after: dict, why=None):
    for key in sorted(set(before) & set(after)):
        if before[key] == after[key]:
            continue
        if key in SYNCED:
            report.notes.append(f"{where}: {key} updated by Amazon's inbound check since the snapshot (not a migration change)")
        else:
            report.change(where, key, before[key], after[key], (why or {}).get(key, ""))


def _compare_orders(report, before: dict, after: dict):
    for po in sorted(set(before) - set(after)):
        report.failures.append(f"Order {po}: MISSING after the upgrade")
    matched = 0
    for po in sorted(set(before) & set(after)):
        b, a = before[po], after[po]
        rounded = [l for l in b["lines"].values() if _more_than_cents(l["unit_price"])]
        why = f"unit price had more than 2 decimals ({', '.join(l['sku'] + ' ' + l['unit_price'] for l in rounded)}): migration 0047 rounds it to the cent" if rounded else ""
        failed = len(report.failures)
        for name in sorted(set(b["totals"]) & set(a["totals"])):
            if b["totals"][name] != a["totals"][name]:
                report.total(f"Order {po}", name, b["totals"][name], a["totals"][name], why)
        _compare_fields(report, f"Order {po}", b["fields"], a["fields"])
        for line_id in sorted(set(b["lines"]) - set(a["lines"])):
            report.failures.append(f"Order {po}: line {b['lines'][line_id]['sku']} MISSING")
        for line_id in sorted(set(b["lines"]) & set(a["lines"])):
            bl, al = b["lines"][line_id], a["lines"][line_id]
            for key in sorted(set(bl) & set(al)):
                if bl[key] != al[key]:
                    hint = "migration 0047 rounds prices to the cent" if _more_than_cents(bl["unit_price"]) and key in ("unit_price", "line_total") else ""
                    (report.total if key in ("units", "line_total") else report.change)(f"Order {po} line {bl['sku']}", key, bl[key], al[key], hint)
        if set(b["shipments"]) - set(a["shipments"]):
            report.failures.append(f"Order {po}: linked shipments {b['shipments']} -> {a['shipments']}")
        for ddp_id in sorted(set(b["ddp_destinations"]) | set(a["ddp_destinations"])):
            if b["ddp_destinations"].get(ddp_id) != a["ddp_destinations"].get(ddp_id):
                report.total(f"Order {po} DDP destination {ddp_id}", "", b["ddp_destinations"].get(ddp_id), a["ddp_destinations"].get(ddp_id))
        matched += len(report.failures) == failed
    report.matches.append(f"Orders with every total unchanged: {matched} of {len(before)}")
    if set(after) - set(before):
        report.notes.append(f"Orders created since the snapshot: {', '.join(sorted(set(after) - set(before)))}")


def _compare_shipments(report, before: dict, after: dict):
    for number in sorted(set(before) - set(after)):
        report.failures.append(f"Shipment {number}: MISSING after the upgrade")
    matched = 0
    for number in sorted(set(before) & set(after)):
        b, a = before[number], after[number]
        failed = len(report.failures)
        where = f"Shipment {number}"
        rates = [leg["fields"].get("rate_per_kg") for leg in b["legs"].values()]
        why = "a rate per kg had more than 2 decimals: migration 0047 rounds it to the cent" if any(_more_than_cents(r) for r in rates) else ""
        for name in sorted(set(b["totals"]) & set(a["totals"])):
            if b["totals"][name] != a["totals"][name]:
                report.total(where, name, b["totals"][name], a["totals"][name], why)
        _compare_fields(report, where, b["fields"], a["fields"])
        if b["order"] != a["order"]:
            report.failures.append(f"{where}: order {b['order']} -> {a['order']}")
        if b["shipment_tracking"] != a["shipment_tracking"]:
            report.change(where, "tracking", b["shipment_tracking"], a["shipment_tracking"])
        for leg_id in sorted(set(b["legs"]) - set(a["legs"])):
            report.failures.append(f"{where}: destination {b['legs'][leg_id]['destination']} MISSING")
        for leg_id in sorted(set(b["legs"]) & set(a["legs"])):
            bl, al = b["legs"][leg_id], a["legs"][leg_id]
            leg_where = f"{where} -> {bl['destination']}"
            for name in sorted(set(bl["totals"]) & set(al["totals"])):
                if bl["totals"][name] != al["totals"][name]:
                    report.total(leg_where, name, bl["totals"][name], al["totals"][name], why if name == "freight" else "")
            if bl["units_by_sku"] != al["units_by_sku"]:
                report.total(leg_where, "units per SKU", bl["units_by_sku"], al["units_by_sku"])
            if bl["cartons"] != al["cartons"]:
                report.total(leg_where, "cartons (count, L, W, H, kg)", bl["cartons"], al["cartons"])
            if bl["tracking"] != al["tracking"]:
                report.change(leg_where, "tracking", bl["tracking"], al["tracking"])
            _compare_fields(report, leg_where, bl["fields"], al["fields"],
                            {"rate_per_kg": "migration 0047 rounds rates to the cent"} if why else None)
        matched += len(report.failures) == failed
    report.matches.append(f"Shipments with every total unchanged: {matched} of {len(before)} "
                          "(units per SKU per destination, cartons, gross weight, CBM, chargeable weight, freight, fees)")
    if set(after) - set(before):
        report.notes.append(f"Shipments created since the snapshot: {', '.join(sorted(set(after) - set(before)))}")


MUST_NOT_SHRINK = {"suppliers", "users", "orders", "shipments", "master products", "product costs"}
EXPECTED = {
    "eBay links": "migration 0045 moves the catalogue eBay links into the eBay links: this can go up",
    "catalogue links (all)": "migrations 0045 (catalogue eBay links moved to the eBay links) and 0051 (Amazon links recorded "
                             "twice merged): this can go down",
    "catalogue links: amazon, linked to a product": "migration 0051 merges Amazon links recorded twice (no marketplace and UK): "
                                                    "this can go down; the Amazon catalogue links check below must still match",
    "catalogue links: amazon, not linked": "migration 0051 merges Amazon links recorded twice: this can go down",
}


def _compare_counts(report, before: dict, after: dict):
    same = []
    for name in sorted(set(before) | set(after)):
        b, a = before.get(name), after.get(name)
        if b == a:
            same.append(f"{name} {b}")
        elif name in MUST_NOT_SHRINK and (a or 0) < (b or 0):
            report.failures.append(f"Count of {name}: {b} -> {a} (fewer)")
        else:
            why = EXPECTED.get(name) or ("eBay catalogue links: migration 0045 moves them into the eBay links" if name.startswith("catalogue links: ebay")
                                         else "a sync or someone's work since the snapshot?" if a is not None and b is not None and a > b else "")
            report.change("Count", name, b, a, why)
    report.matches.append("Counts unchanged: " + ", ".join(same))


def _compare_amazon_links(report, before: dict, after: dict):
    if before["fingerprint"] == after["fingerprint"]:
        report.matches.append(f"Amazon catalogue links: all {before['count']} unchanged (same listings, same products)")
        return
    lost, added = sorted(set(before["links"]) - set(after["links"])), sorted(set(after["links"]) - set(before["links"]))
    for link in lost:
        report.failures.append(f"Amazon catalogue link MISSING or moved: {link}")
    for link in added:
        report.change("Amazon catalogue links", "new", None, link)


def flagged_shipments(db) -> list[str]:
    """After the upgrade: shipments with contents but no packing list (carton types), the ones
    migration 0048 couldn't convert without guessing; each needs its carton types entered."""
    from sqlalchemy import select

    from app.models import Shipment
    if not hasattr(Shipment, "carton_types"):
        return []
    found = []
    for s in db.scalars(select(Shipment).order_by(Shipment.id)):
        if not s.carton_types and any(leg.lines for leg in s.legs):
            found.append(f"{s.shipment_number} ({s.order.po_number if s.order else '?'}, {s.status}): no packing list; "
                         "open it, Edit and enter its carton types (totals are unchanged meanwhile)")
    return found


def landed(db) -> list[str]:
    """The landed unit costs for existing shipments, and the incomplete ones with what's missing."""
    try:
        from app.services import landed_cost
    except ImportError:
        return ["(This version has no landed costs.)"]
    rows = landed_cost.all_costs(db)
    complete = [c for c in rows if c.total is not None]
    lines = [f"Landed costs: {len(rows)} (SKU per destination per shipment), {len(complete)} complete, "
             f"{len(rows) - len(complete)} incomplete"]
    missing = defaultdict(int)

    def source(c):  # a shipment, or (DDP orders: the supplier delivers) the order itself
        shipment = getattr(c, "shipment", None)
        return shipment.shipment_number if shipment is not None else f"DDP {c.order.po_number}"

    for c in sorted(rows, key=lambda c: (source(c), c.leg.destination, c.sku.display_sku)):
        where = f"  {source(c)} ({c.order.po_number}) -> {c.leg.destination_label}: {c.sku.display_sku}"
        if c.total is None:
            lines.append(f"{where}: INCOMPLETE, missing {', '.join(c.missing)}")
            for m in c.missing:
                missing[m] += 1
        else:
            lines.append(f"{where}: {landed_cost.money(c.currency, c.total)}")  # in the order's currency
    if missing:
        lines.append("To fill in: " + "; ".join(f"{m} ({n})" for m, n in sorted(missing.items(), key=lambda kv: -kv[1])))
    return lines


def checklist(db, before: dict | None = None) -> list[str]:
    """Real orders and shipments to open in the browser after the upgrade, each with its link and
    the figures its page should show (from the snapshot when given, so they're the old version's):
    the newest order of each status, a shipment migration 0048 converted, each one it left as it
    was, one with several destinations and one with several SKUs in a destination, and the SKU
    with the longest landed-cost history."""
    from sqlalchemy import select

    from app.config import get_settings
    from app.models import PurchaseOrder, Shipment
    base = get_settings().base_url
    shown = (before or {}).get("shipments") or _shipments(db)
    orders_before = (before or {}).get("orders") or {}
    out = ["ORDERS (open each: status, units and total as below; its Shipments panel lists the shipments)"]
    newest: dict[str, PurchaseOrder] = {}
    for order in db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())):
        newest.setdefault(order.status, order)
    for status, order in sorted(newest.items()):
        t = orders_before.get(order.po_number, {}).get("totals") or {}
        out.append(f"  {order.po_number} ({status}): {t.get('total_units', order.total_units)} units, total "
                   f"{order.currency or ''} {t.get('total_value') or money(_get(order, 'total_value'))}, "
                   f"shipments {', '.join(s.shipment_number for s in order.shipments) or 'none'}  {base}/orders/{order.id}")

    def described(s, why: str) -> str:
        t = shown.get(s.shipment_number, {}).get("totals", {})
        return (f"  {s.shipment_number} ({why}): {t.get('units')} units, {t.get('cartons')} cartons, {t.get('gross_kg')} kg, "
                f"{t.get('cbm')} CBM, freight {t.get('freight')}, total {t.get('total') or 'not complete (a rate is missing)'}  {base}/shipments/{s.id}")

    shipments = list(db.scalars(select(Shipment).order_by(Shipment.id.desc())))
    has_types = hasattr(Shipment, "carton_types")
    picked: list = []
    converted = next((s for s in shipments if has_types and s.carton_types), None)
    if converted:
        picked.append((converted, "has a packing list: check Carton distribution and each destination's contents"))
    for s in [s for s in shipments if has_types and not s.carton_types and any(leg.lines for leg in s.legs)][:5]:
        picked.append((s, "left as it was by 0048: Edit, enter its carton types, Save; the totals stay the same"))

    def chosen():
        return [p for p, _ in picked]
    several = next((s for s in shipments if len(s.legs) > 1 and s not in chosen()), None)
    if several:
        picked.append((several, f"{len(several.legs)} destinations: also Download agreement, one subsection per destination"))
    mixed = next((s for s in shipments if s not in chosen()
                  and any(len({line.sku_id for line in leg.lines}) > 1 for leg in s.legs)), None)
    if mixed:
        picked.append((mixed, "several SKUs in one destination"))
    out += ["", "SHIPMENTS (open each: units, cartons, weight, CBM and freight as below)"]
    out += [described(s, why) for s, why in picked] or ["  (no shipments)"]
    try:
        from app.services import landed_cost
        groups = landed_cost.grouped(landed_cost.all_costs(db))
    except ImportError:
        groups = []
    if groups:
        g = max(groups, key=lambda g: sum(len(r.entries) for r in g.rows))
        costs = ", ".join(f"{r.label} " + (landed_cost.money(r.latest.currency, r.latest.total) if r.latest.total is not None else "Incomplete") for r in g.rows)
        out += ["", "PRODUCT COST (Products -> Product cost)", f"  {g.code}: {costs}  {base}/products/cost?q={g.code}"]
    return out


def compare(db, before: dict) -> tuple[int, list[str]]:
    after = snapshot(db)
    report = Report()
    _compare_orders(report, before["orders"], after["orders"])
    _compare_shipments(report, before["shipments"], after["shipments"])
    _compare_counts(report, before["counts"], after["counts"])
    _compare_amazon_links(report, before["amazon_links"], after["amazon_links"])
    flagged = flagged_shipments(db)
    out = [
        "RELEASE RECONCILIATION",
        f"Snapshot: {before['meta']['taken_at']} ({before['meta']['environment']}, database {before['meta']['database_version']})",
        f"Now:      {after['meta']['taken_at']} ({after['meta']['environment']}, database {after['meta']['database_version']})",
        "", "MATCHES", *[f"  OK    {m}" for m in report.matches],
        "", f"TOTALS THAT DIFFER OR RECORDS MISSING ({len(report.failures)})", *([f"  DIFF  {f}" for f in report.failures] or ["  none"]),
        "", f"OTHER VALUES THAT CHANGED ({len(report.changes)})", *([f"  CHANGED  {c}" for c in report.changes] or ["  none"]),
        "", f"SHIPMENTS WITHOUT A PACKING LIST (left as they were by migration 0048) ({len(flagged)})", *([f"  FLAG  {f}" for f in flagged] or ["  none"]),
    ]
    if report.notes:
        out += ["", "NOTES", *[f"  - {n}" for n in report.notes]]
    out += ["", "LANDED COSTS", *landed(db), ""]
    if report.failures:
        code = 1
        out.append("RESULT: DIFFERENCES - STOP. A total differs or something is missing (see above).")
    elif report.changes:
        code = 3
        out.append("RESULT: every total matches, but some other values changed (see above): check them before going on.")
    else:
        code = 0
        out.append("RESULT: MATCH. Every order and shipment total is unchanged.")
    return code, out


def main(argv: list[str]) -> int:
    if (not argv or argv[0] not in ("snapshot", "compare", "landed", "checklist")
            or (argv[0] == "compare" and len(argv) != 2) or (argv[0] == "checklist" and len(argv) > 2)):
        print(__doc__, file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    db = _session()
    try:
        if argv[0] == "snapshot":
            data = snapshot(db)
            json.dump(data, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
            print()
            print(f"Snapshot: {len(data['orders'])} orders, {len(data['shipments'])} shipments, "
                  f"database {data['meta']['database_version']}", file=sys.stderr)
            return 0
        if argv[0] == "landed":
            print("\n".join(landed(db)))
            return 0
        if argv[0] == "checklist":
            before = None
            if len(argv) == 2:
                with open(argv[1], encoding="utf-8") as f:
                    before = json.load(f)
            print("\n".join(checklist(db, before)))
            return 0
        with open(argv[1], encoding="utf-8") as f:
            before = json.load(f)
        code, lines = compare(db, before)
        print("\n".join(lines))
        return code
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
