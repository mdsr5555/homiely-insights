"""Reports (main menu): Amazon reports (Profit & Loss now; seven more coming), eBay and TikTok
Shop reports (coming soon), and Product costs. Super admins and admins only."""
import csv
import io
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require
from app.db import get_db
from app.models import CompanyProfile, ProductVariant, User
from app.services import dates, pnl, product_costs
from app.services.sales import local_today
from app.templating import flash, templates

router = APIRouter(prefix="/reports", dependencies=[Depends(require("reports.pl.view"))])

AMAZON_TABS = {
    "profit-loss": ("Profit & Loss", "Revenue, Amazon fees, refunds, ads, product costs and net profit, by SKU."),
    "sales-traffic": ("Sales & Traffic", "Sessions, page views, conversion and Buy Box share per ASIN, by day."),
    "inventory-health": ("Inventory Health", "Stock age, excess and stranded inventory, and storage fees ahead."),
    "lost-damaged": ("Lost & Damaged", "Units Amazon lost or damaged, and whether you were reimbursed."),
    "advertising": ("Advertising", "Spend, sales, ACoS and ROAS by campaign and SKU."),
    "search-brand": ("Search & Brand", "Search terms, impressions and click share from Brand Analytics."),
    "returns-quality": ("Returns & Quality", "Return rates, reasons and customer feedback by SKU."),
    "listing-health": ("Listing Health", "Suppressed or inactive listings, missing details and policy issues."),
}
CHANNELS = {"ebay": "eBay reports", "tiktok": "TikTok Shop reports"}
EXPORT_COLUMNS = [("label", "SKU"), ("name", "Product"), ("units", "Units"), ("revenue", "Revenue"),
                  ("referral", "Referral fees"), ("fba", "FBA fees"), ("storage", "Storage fees"), ("other", "Other fees"),
                  ("refunds", "Refunds"), ("ads", "Ads"), ("cogs", "COGS"), ("net", "Net profit"), ("margin", "Margin %"),
                  ("roi", "ROI %"), ("per_unit", "Profit per unit")]


@router.get("")
def reports_home():
    return RedirectResponse("/reports/amazon/profit-loss", status_code=303)


@router.get("/amazon")
def amazon_home():
    return RedirectResponse("/reports/amazon/profit-loss", status_code=303)


def read_filters(request: Request) -> tuple[pnl.Filters, dict, list[str]]:
    """The filters from the address (so every view can be bookmarked), and any problems."""
    q = request.query_params
    errors = []
    period = q.get("period", "30d") if q.get("period") in pnl.PERIODS else "30d"
    start = end = None
    if period == "custom":
        try:
            start = dates.parse(q.get("start"), "start date", required=True)
            end = dates.parse(q.get("end"), "end date", required=True)
        except dates.DateError as exc:
            errors.append(str(exc))
            period = "30d"
    first, last = pnl.period_range(period, local_today(), start, end)
    choice = lambda name, allowed, default: q.get(name) if q.get(name) in allowed else default  # noqa: E731
    filters = pnl.Filters(
        start=first, end=last,
        marketplace=choice("marketplace", ("UK", "FR", "all"), "all"),
        skus=tuple(dict.fromkeys(s for s in q.getlist("sku") if s)),
        group=choice("group", ("master", "amazon"), "master"),
        compare=choice("compare", ("previous", "last_year"), "previous"),
        vat=choice("vat", ("excl", "incl"), "excl"),
        allocate=choice("allocate", ("unallocated", "revenue"), "unallocated"),
    )
    values = {"period": period, "start": dates.fmt(first), "end": dates.fmt(last), "marketplace": filters.marketplace,
              "group": filters.group, "compare": filters.compare, "vat": filters.vat, "allocate": filters.allocate,
              "sku": list(filters.skus)}
    return filters, values, errors


def query_string(values: dict, **changes) -> str:
    merged = {**values, **changes}
    pairs = [(k, v) for k, v in merged.items() if k != "sku" and v not in (None, "")]
    pairs += [("sku", s) for s in merged.get("sku") or []]
    if merged.get("period") != "custom":
        pairs = [(k, v) for k, v in pairs if k not in ("start", "end")]
    return urlencode(pairs)


@router.get("/amazon/{tab}")
def amazon_tab(tab: str, request: Request, db: Session = Depends(get_db)):
    if tab not in AMAZON_TABS:
        raise HTTPException(status_code=404)
    context = {"tabs": AMAZON_TABS, "tab": tab}
    if tab != "profit-loss":
        return templates.TemplateResponse(request, "reports_amazon.html", context)
    filters, values, errors = read_filters(request)
    report = pnl.build(db, filters)
    comparison_range = pnl.compare_range(filters.start, filters.end, filters.compare)
    comparison = pnl.build(db, pnl.Filters(comparison_range[0], comparison_range[1], filters.marketplace, filters.skus,
                                           filters.group, filters.compare, filters.vat, filters.allocate), detail=False)
    # Everything the SKU picker can offer: every row of the period, whatever is selected.
    all_rows = pnl.build(db, pnl.Filters(filters.start, filters.end, filters.marketplace, (), filters.group,
                                         filters.compare, filters.vat, filters.allocate), detail=False).rows
    company = db.get(CompanyProfile, 1)
    context.update({
        "report": report, "comparison": comparison, "comparison_range": comparison_range,
        "kpis": pnl.kpis(report, comparison), "waterfall": pnl.waterfall(report.total),
        "chart": {"waterfall": [[label, float(value)] for label, value in pnl.waterfall(report.total)],
                  "trend": [[label, float(revenue), float(net)] for label, revenue, net in report.trend]},
        "reconciliation": pnl.reconcile(db, filters.start, filters.end, filters.marketplace),
        "last_synced": pnl.last_synced(db), "v": values, "errors": errors, "periods": pnl.PERIODS,
        "options": [r for r in all_rows if r.key != pnl.UNALLOCATED], "query": query_string(values),
        "query_string": query_string, "vat_registered": company.vat_registered if company else True,
    })
    return templates.TemplateResponse(request, "reports_amazon.html", context)


@router.get("/amazon/profit-loss/sku/{key}")
def sku_detail(key: str, request: Request, db: Session = Depends(get_db)):
    filters, values, errors = read_filters(request)
    report = pnl.build(db, filters)
    if filters.skus:
        report = pnl.build(db, pnl.Filters(**{**filters.__dict__, "skus": ()}))
    row = next((r for r in report.rows if r.key == key), None)
    if row is None:
        raise HTTPException(status_code=404, detail="No P&L for that SKU in this period")
    single = pnl.build(db, pnl.Filters(**{**filters.__dict__, "skus": (key,)}))
    return templates.TemplateResponse(request, "reports_pnl_sku.html", {
        "row": row, "report": single, "v": values, "query": query_string(values), "errors": errors,
        "costs": single.costs_used.get(key, []), "tabs": AMAZON_TABS, "tab": "profit-loss",
        "chart": [[label, float(revenue), float(net)] for label, revenue, net in single.trend],
    })


def _money(value) -> str:
    return "" if value is None else f"{value:.2f}"


def export_rows(report: pnl.Report) -> list[list]:
    rows = []
    for r in report.rows + [report.total]:
        line = []
        for attr, _ in EXPORT_COLUMNS:
            value = getattr(r, attr)
            if attr == "cogs" and r.missing_cost:
                value = None
            line.append(value if attr in ("label", "name", "units") else (round(float(value), 2) if value is not None else None))
        rows.append(line)
    return rows


@router.get("/amazon/profit-loss/export.{kind}")
def export(kind: str, request: Request, db: Session = Depends(get_db)):
    if kind not in ("csv", "xlsx"):
        raise HTTPException(status_code=404)
    filters, values, _ = read_filters(request)
    report = pnl.build(db, filters)
    header = [label for _, label in EXPORT_COLUMNS]
    stem = f"Amazon P&L {filters.start.isoformat()} to {filters.end.isoformat()}"
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([f"Amazon Profit & Loss, {dates.fmt(filters.start)} to {dates.fmt(filters.end)}, "
                         f"marketplace {filters.marketplace}, GBP, VAT {'excluded' if filters.vat == 'excl' else 'included'}"])
        writer.writerow(header)
        for line in export_rows(report):
            writer.writerow(["" if v is None else v for v in line])
        return Response(out.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "P&L by SKU"
    sheet.append([f"Amazon Profit & Loss, {dates.fmt(filters.start)} to {dates.fmt(filters.end)} (GBP)"])
    sheet.append(header)
    for cell in sheet[2]:
        cell.font = Font(bold=True)
    for line in export_rows(report):
        sheet.append(line)
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)
    fees = book.create_sheet("Fee breakdown")
    fees.append(["Category", "Amount (GBP)"])
    for _, label, amount in report.breakdown:
        fees.append([label, round(float(amount), 2)])
    out = io.BytesIO()
    book.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


# ---------------------------------------------------------------- product costs


@router.get("/product-costs")
def costs_page(request: Request, q: str = "", db: Session = Depends(get_db)):
    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.status != "archived").order_by(ProductVariant.master_sku)))
    if q:
        term = q.strip().casefold()
        variants = [v for v in variants if term in v.master_sku.casefold() or term in (v.name or "").casefold()]
    book = product_costs.CostBook.load(db)
    today = local_today()
    return templates.TemplateResponse(request, "product_costs.html", {
        "variants": variants, "book": book, "today": today, "q": q, "hints": product_costs.latest_po_prices(db),
        "current": {v.id: book.entry(v.id, today) for v in variants},
        "upcoming": {v.id: [c for c in book.history(v.id) if c.effective_from > today] for v in variants},
    })


@router.post("/product-costs")
def save_cost(request: Request, variant_id: int = Form(...), unit_cost: str = Form(""), effective_from: str = Form(""),
              notes: str = Form(""), db: Session = Depends(get_db), user: User = Depends(require("product_costs.edit"))):
    variant = db.get(ProductVariant, variant_id)
    if variant is None:
        raise HTTPException(status_code=404)
    try:
        product_costs.set_cost(db, variant, unit_cost, effective_from, notes, user.name or user.email)
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{variant.master_sku}: {exc}", "error")
    else:
        flash(request, f"{variant.master_sku}: cost saved.")
    return RedirectResponse(f"/reports/product-costs#cost-{variant.id}", status_code=303)


@router.post("/product-costs/bulk")
async def bulk_costs(request: Request, db: Session = Depends(get_db), user: User = Depends(require("product_costs.edit"))):
    """One effective date for every cost typed in the table (blank boxes are left alone)."""
    form = await request.form()
    effective = str(form.get("effective_from", ""))
    saved = 0
    try:
        for key, value in form.multi_items():
            if not key.startswith("cost-") or not str(value).strip():
                continue
            variant = db.get(ProductVariant, int(key[5:])) if key[5:].isdigit() else None
            if variant is None:
                continue
            try:
                product_costs.set_cost(db, variant, str(value), effective, str(form.get(f"notes-{variant.id}", "")),
                                       user.name or user.email)
            except product_costs.CostError as exc:
                raise product_costs.CostError(f"{variant.master_sku}: {exc}") from None
            saved += 1
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was saved.", "error")
    else:
        flash(request, f"Saved {saved} cost{'s' if saved != 1 else ''}." if saved else "No costs were entered.")
    return RedirectResponse("/reports/product-costs", status_code=303)


@router.get("/product-costs/export.csv")
def export_costs(db: Session = Depends(get_db)):
    return Response(product_costs.export_csv(db), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="Product costs {date.today().isoformat()}.csv"'})


@router.post("/product-costs/import")
def import_costs(request: Request, document: UploadFile = File(...), db: Session = Depends(get_db),
                 user: User = Depends(require("product_costs.edit"))):
    try:
        saved = product_costs.import_csv(db, document.file.read(2 * 1024 * 1024 + 1), user.name or user.email)
        db.commit()
    except product_costs.CostError as exc:
        db.rollback()
        flash(request, f"{exc} Nothing was imported.", "error")
    else:
        flash(request, f"Imported {saved} cost{'s' if saved != 1 else ''}.")
    return RedirectResponse("/reports/product-costs", status_code=303)


# Last: "/{channel}" would otherwise catch /reports/product-costs.
@router.get("/{channel}")
def channel_reports(channel: str, request: Request):
    if channel not in CHANNELS:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "reports_coming_soon.html", {"title": CHANNELS[channel], "channel": channel})
