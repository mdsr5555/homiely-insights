"""Remove the costs typed by hand for some products, so their Missing product cost (or landed
cost) is used again: their Reports → Product costs entries (also typed on Profit & Loss), the
costs chosen or typed for a month on the eBay monthly report, and their earlier Missing product
costs (the latest one stays). Shows everything first and changes nothing unless YES is typed.
Each eBay month it changes gets a line in that month's report log.

    docker compose exec web python -m scripts.clear_typed_costs BPB-15P-RO GE-10M-BK-N40-S2
"""
import sys

from sqlalchemy import select

from app.db import session_scope


def found(db, master_skus: list[str]) -> tuple[list, list[str]]:
    """(the rows to remove, what to show)."""
    from app.ebay_models import EbayMonthCost
    from app.models import ManualProductCost, ProductCost, ProductVariant
    rows, lines = [], []
    for code in master_skus:
        product = db.scalar(select(ProductVariant).where(ProductVariant.master_sku == code.strip().upper()))
        if product is None:
            lines.append(f"{code.upper()}: no such master product (left alone)")
            continue
        lines.append(f"{product.master_sku} ({product.name}):")
        for c in db.scalars(select(ProductCost).where(ProductCost.variant_id == product.id).order_by(ProductCost.effective_from)):
            rows.append(c)
            lines.append(f"  Reports → Product costs from {c.effective_from:%d/%m/%Y}: £{c.unit_cost_gbp:,.2f} excl. VAT ({(c.notes or '')[:70]})")
        for c in db.scalars(select(EbayMonthCost).where(EbayMonthCost.product_id == product.id).order_by(EbayMonthCost.month)):
            rows.append(c)
            lines.append(f"  eBay monthly report {c.month:%m/%Y}: £{c.unit_cost_ex:,.2f} excl., £{c.unit_cost_inc:,.2f} incl. ({c.source[:70]})")
        manual = list(db.scalars(select(ManualProductCost).where(ManualProductCost.variant_id == product.id)
                                 .order_by(ManualProductCost.effective_from, ManualProductCost.id)))
        for c in manual[:-1]:
            rows.append(c)
            lines.append(f"  earlier Missing product cost from {c.effective_from:%d/%m/%Y}: £{c.unit_cost_gbp:,.2f} excl. VAT")
        if manual:
            c = manual[-1]
            lines.append(f"  kept: Missing product cost from {c.effective_from:%d/%m/%Y}: £{c.unit_cost_gbp:,.2f} excl. VAT"
                         + (f" + {c.vat_percent:g}% VAT" if c.vat_percent else ""))
        if not any(r for r in rows if getattr(r, "variant_id", getattr(r, "product_id", None)) == product.id):
            lines.append("  nothing typed to remove")
    return rows, lines


def remove(db, rows: list) -> int:
    from app.ebay_models import EbayMonthCost, EbayReportLog
    from app.models import ProductVariant
    for row in rows:
        if isinstance(row, EbayMonthCost):
            sku = db.get(ProductVariant, row.product_id).master_sku
            db.add(EbayReportLog(month=row.month, action="cost", created_by="Clean-up script",
                                 detail=f"{sku}: the cost typed for this month (£{row.unit_cost_ex:,.2f} excl. VAT) removed: "
                                        "its usual cost applies again."))
        db.delete(row)
    db.flush()
    return len(rows)


def main(args: list[str], ask=input) -> int:
    if not args:
        print(__doc__)
        return 1
    with session_scope() as db:
        rows, lines = found(db, args)
        print("\n".join(lines))
        if not rows:
            print("Nothing to remove.")
            return 0
        if ask(f"\nRemove these {len(rows)} typed costs? Type YES to remove them: ").strip() != "YES":
            print("Nothing removed.")
            return 1
        print(f"Removed {remove(db, rows)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
