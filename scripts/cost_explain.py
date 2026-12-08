"""Where a product's cost comes from, read-only: for one master SKU, whether it's on Products →
Product cost (automatic, landed costs by destination) or Missing product costs (and why not),
its Reports → Product costs, its Missing product costs, the eBay monthly choices, and the cost an
eBay sale on a given day uses, including or excluding VAT.

    docker compose exec web python -m scripts.cost_explain GE-10M-BK-N40-S2
    docker compose exec web python -m scripts.cost_explain BPB-15P-RO 2026-11
"""
import sys
from datetime import date

from sqlalchemy import func, select

from app.db import session_scope


def _m(value) -> str:
    return "–" if value is None else f"£{value:,.2f}"


def explain(db, master_sku: str, month: date | None = None, today: date | None = None) -> list[str]:
    from app.ebay_models import EbayMapping, EbayMonthCost
    from app.models import ManualProductCost, ProductCost, ProductVariant, Sku
    from app.services import ebay_reports, landed_cost, missing_costs
    from app.services.sales import local_today
    today = today or local_today()
    sku = master_sku.strip().upper()
    product = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == sku))
    if product is None:
        near = db.scalars(select(ProductVariant.master_sku).where(ProductVariant.master_sku.ilike(f"%{sku[:6]}%")).limit(8)).all()
        linked = db.scalars(select(Sku.seller_sku).where(func.upper(Sku.seller_sku) == sku)).all()
        return [f"No master product {sku}." + (f" An Amazon SKU has that name: {linked}." if linked else "")
                + (f" Similar master SKUs: {', '.join(near)}" if near else "")]
    out = [f"{product.master_sku} (id {product.id}): {product.name}", f"  Status: {product.status}"]
    ebay_links = db.scalar(select(func.count()).select_from(EbayMapping).where(EbayMapping.product_id == product.id,
                                                                                EbayMapping.status == "confirmed"))
    out.append(f"  eBay listings linked: {ebay_links}")
    costs = landed_cost.all_costs(db)
    mine = [c for c in costs if c.sku is not None and c.sku.master_variant_id == product.id]
    out.append(f"  Automatic (landed) costs: {len(mine)}")
    for c in mine[:10]:
        ref = c.shipment.shipment_number if c.shipment is not None else f"{c.order.po_number} (DDP)"
        out.append(f"    {c.leg.destination:10} {c.sku.seller_sku:22} {ref:16} total {_m(c.total)}"
                   + ("" if c.total is not None else f"  incomplete: {', '.join(getattr(c, 'missing', []) or [])}"))
    automatic = product.id in missing_costs.with_automatic_cost(db, costs)
    listed = any(r.product.id == product.id for r in missing_costs.missing(db, today, costs))
    out.append(f"  On Missing product costs: {'yes' if listed else 'no'}"
               + (" (it has an automatic cost)" if automatic else "" if listed else " (not active)" if product.status != "active" else ""))
    rates = landed_cost.product_vat_rates(db)
    rate = rates.get(product.id)
    out.append(f"  VAT rate for costs typed incl. VAT: {f'{rate * 100:.0f}%' if rate else 'none'}"
               " (its latest order's; with no order, its Missing product cost's)")
    saved = db.scalars(select(ProductCost).where(ProductCost.variant_id == product.id).order_by(ProductCost.effective_from)).all()
    out.append(f"  Reports → Product costs: {len(saved)}" + ("  <- these come before Missing product costs" if saved else ""))
    for c in saved:
        out.append(f"    from {c.effective_from:%d/%m/%Y}: {_m(c.unit_cost_gbp)} excl. VAT, by {c.created_by or '?'}"
                   + (f" ({c.notes[:80]})" if getattr(c, "notes", None) else ""))
    manual = db.scalars(select(ManualProductCost).where(ManualProductCost.variant_id == product.id)
                        .order_by(ManualProductCost.effective_from)).all()
    out.append(f"  Missing product costs: {len(manual)}")
    for c in manual:
        out.append(f"    from {c.effective_from:%d/%m/%Y}: {_m(c.unit_cost_gbp)} excl. VAT, VAT {c.vat_percent if c.vat_percent is not None else 'none'}"
                   f", by {c.created_by or '?'}")
    choices = db.scalars(select(EbayMonthCost).where(EbayMonthCost.product_id == product.id).order_by(EbayMonthCost.month)).all()
    out.append(f"  eBay monthly reports, cost chosen or typed for a month: {len(choices)}" + ("  <- these win for their month" if choices else ""))
    for c in choices:
        out.append(f"    {c.month:%m/%Y}: {_m(c.unit_cost_ex)} excl., {_m(c.unit_cost_inc)} incl. ({c.source[:80]}), by {c.created_by}")
    day = month or today
    chosen = [c for c in choices if (c.month.year, c.month.month) == (day.year, day.month)]
    if chosen:
        c = chosen[-1]
        out.append(f"  The eBay monthly report for {day:%m/%Y} uses the cost chosen or typed for that month: "
                   f"{_m(c.unit_cost_ex)} excl., {_m(c.unit_cost_inc)} incl.")
        return out
    landed = ebay_reports.landed_entries(db).get(product.id, [])
    found = ebay_reports.cost_on(landed, ebay_reports.product_cost_entries(db, rates).get(product.id, []), day,
                                 missing_costs.ebay_entries(db).get(product.id))
    if found is None:
        out.append(f"  An eBay sale on {day:%d/%m/%Y} uses: no cost")
    else:
        out.append(f"  An eBay sale on {day:%d/%m/%Y} uses: {_m(found.ex)} excl., {_m(found.inc)} incl. (VAT {found.vat_percent}%)")
        out.append(f"    from: {found.source}")
    return out


def main(args: list[str]) -> int:
    if not args:
        print(__doc__)
        return 1
    month = None
    if len(args) > 1:
        year, mon = args[1].split("-")
        month = date(int(year), int(mon), 15)
    with session_scope() as db:
        print("\n".join(explain(db, args[0], month)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
