"""eBay monthly report: sorting (control and column headers, sub-rows under their product),
Expand / Collapse all, the last-updated line, no Profit % column; the product cost box's last five
costs (choosing one, the VAT switch, typed amounts converted), a month's own cost, logged; costs
counting from the day their stock arrived (never in transit); VAT included for DDP orders that
recorded it; Use last month's postage; saved reports staying frozen."""
import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from html import unescape
from types import SimpleNamespace

from sqlalchemy import select

from app.ebay_models import (EbayMonthCost, EbayPostageRate, EbayPricePostage, EbayReportLog, EbaySavedReport, EbaySizePostage,
                             EbaySyncRun)
from app.models import ProductGroup
from app.services import ebay_reports as er
from app.services import landed_cost

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_ebay_postage import bands, order, setup
from .test_ebay_reports import DAY, MONTH, rate, sale, save, shop
from .test_overview_ebay import linked_listing
from .test_simple_catalogue import product
from .test_vat_costs import order_with_vat


def page(client, **params):
    return unescape(client.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m"), **params}).text)


def skus(html):
    return [part.split('"')[0] for part in html.split('data-sku-row="')[1:]]


def three_products(logged_in, db):
    """A (10 at £5), B (1 at £40 and 1 at £45: two price rows), C (5 at £12), all with costs."""
    a = account(db)
    cover(a)
    found = {}
    for code, item in (("A-MAT", "701"), ("B-RUG", "702"), ("C-BOWL", "703")):
        found[code] = product(db, code, name=code, weight="0.2")
        linked_listing(db, a, item, code, found[code])
    sale(db, a, "701", "A-MAT", 10, "5.00", 1)
    sale(db, a, "702", "B-RUG", 1, "40.00", 2)
    sale(db, a, "702", "B-RUG", 1, "45.00", 3)
    sale(db, a, "703", "C-BOWL", 5, "12.00", 4)
    rate(logged_in, max_weight_kg="", max_length_cm="", max_width_cm="", max_height_cm="")
    save(logged_in, {found["A-MAT"].id: "1.00", found["B-RUG"].id: "38.00", found["C-BOWL"].id: "2.00"})
    return a, found


# ---------------------------------------------------------------- sorting, expand / collapse, last updated


def test_sorting_keeps_sub_rows_under_their_product(logged_in, db, configured):
    a, found = three_products(logged_in, db)
    report = er.monthly(db, MONTH)
    by_net = [r.product.master_sku for r in sorted(report.rows, key=lambda r: -r.total.net)]
    expected = {
        "sales_desc": ["B-RUG", "C-BOWL", "A-MAT"], "sales_asc": ["A-MAT", "C-BOWL", "B-RUG"],
        "units_desc": ["A-MAT", "C-BOWL", "B-RUG"], "units_asc": ["B-RUG", "C-BOWL", "A-MAT"],
        "profit_desc": by_net, "profit_asc": list(reversed(by_net)),
    }
    for sort, order_ in expected.items():
        html = page(logged_in, sort=sort)
        assert skus(html) == order_, sort
        assert f'<option value="{sort}" selected>' in html
        # B's two price rows stay inside its own group, whatever the order.
        b = html.split('data-sku-row="B-RUG"')[1].split("</tbody>")[0]
        assert b.count("data-price-point=") == 2 and "B-RUG@40.00" in b and "B-RUG@45.00" in b
    # Product group: A–Z by group, ungrouped last.
    bowls, rugs = ProductGroup(name="Bowls", normalised_name="bowls"), ProductGroup(name="Rugs", normalised_name="rugs")
    db.add_all([bowls, rugs])
    db.flush()
    found["B-RUG"].group_id, found["C-BOWL"].group_id = rugs.id, bowls.id
    db.commit()
    assert skus(page(logged_in, sort="group")) == ["C-BOWL", "B-RUG", "A-MAT"]
    assert skus(page(logged_in)) == ["C-BOWL", "B-RUG", "A-MAT"]  # the default: product group
    assert '<option value="group" selected>' in page(logged_in)
    # Column headers sort too, and turn round when clicked again.
    html = page(logged_in, sort="sales_desc")
    revenue = html.split('data-sortable="revenue"')[1].split("</th>")[0]
    assert "sort=sales_asc" in revenue and "↓" in revenue
    assert "sort=units_desc" in html.split('data-sortable="units"')[1].split("</th>")[0]
    assert "sort=profit_desc" in html.split('data-sortable="net"')[1].split("</th>")[0]
    assert "sort=profit_asc" in page(logged_in, sort="profit_desc").split('data-sortable="net"')[1].split("</th>")[0]


def test_expand_collapse_last_updated_and_no_profit_percent(logged_in, db, configured):
    a, found = three_products(logged_in, db)
    html = page(logged_in)
    tools = html.split("data-report-tools")[1].split("data-report-form")[0]
    assert "data-expand-all>Expand all<" in tools and "data-collapse-all>Collapse all<" in tools and "data-sort-select" in tools
    assert "data-last-updated" not in html  # nothing synced yet
    when = {"sales": datetime(2026, 11, 17, 14, 15, tzinfo=UTC), "finances": datetime(2026, 11, 17, 14, 16, tzinfo=UTC),
            "ads": datetime(2026, 11, 17, 7, 10, tzinfo=UTC)}
    for kind, finished in when.items():
        db.add(EbaySyncRun(account_id=a.id, kind=kind, status="success", started_at=finished - timedelta(minutes=1), finished_at=finished))
        db.add(EbaySyncRun(account_id=a.id, kind=kind, status="failed", started_at=finished, finished_at=finished + timedelta(hours=1)))
    db.commit()
    line = page(logged_in).split("data-last-updated")[1].split("</p>")[0]
    # Europe/London is on GMT in November: the times as they are, the failed runs left out.
    assert "Updated: sales 17/11 14:15 · fees 17/11 14:16 · ads 17/11 07:10" in line
    assert 'title="Sales: 17/11/2026 14:15' in line and "Fees: 17/11/2026 14:16" in line and "Ads: 17/11/2026 07:10" in line
    # Profit % has gone (it always equalled Net %): Profit / item, Net and Net % stay.
    table = html.split("data-monthly-report")[1].split("</table>")[0]
    assert "Profit %" not in table and 'data-out="profit_pct"' not in html and "Profit / item" in table
    assert ">Net" in table and "Net %" in table
    exported = logged_in.get("/reports/ebay/monthly/export.csv", params={"month": MONTH.strftime("%Y-%m")}).text
    header = next(csv.reader(io.StringIO(exported)))
    assert "Profit %" not in header and "Profit per item" in header and "Net %" in header


# ---------------------------------------------------------------- the product cost box and its last five costs


def test_the_last_five_costs_choosing_one_and_typing(logged_in, as_admin, db, configured, monkeypatch):
    a, rug = shop(logged_in, db)  # £5.00 typed for the month (no VAT then)
    db.execute(EbayMonthCost.__table__.delete())
    db.commit()
    order_with_vat(db, rug)  # its latest order: 20% VAT
    # Six Private UK costs (the newest still on its way) and one to Amazon UK, which isn't listed.
    costs = [fake_cost(rug, f"SH-2026-00{n}", ex, "received", DAY - timedelta(days=60 - 10 * n), inc=inc)
             for n, (ex, inc) in enumerate([("4.00", "4.80"), ("4.10", "4.92"), ("4.20", "5.04"), ("4.30", "5.16"), ("4.40", "5.28")], 1)]
    costs.append(fake_cost(rug, "SH-2026-006", "5.00", "in_transit", None, inc="6.00", day=DAY + timedelta(days=2)))
    amazon = fake_cost(rug, "SH-2026-007", "9.99", "received", DAY - timedelta(days=1))
    amazon.leg.destination = "amazon_uk"
    costs.append(amazon)
    monkeypatch.setattr(landed_cost, "all_costs", lambda db: costs)
    html = page(logged_in)
    menu = html.split(f'id="costs-{rug.id}"')[1].split("</div>")[0]
    options = menu.split("data-cost-option")[1:]
    assert len(options) == 5 and "9.99" not in menu and "Private UK cost" in menu  # Private UK only, the newest five
    assert [o.split('data-ex="')[1].split('"')[0] for o in options] == ["5.00", "4.40", "4.30", "4.20", "4.10"]
    statuses = [o.split("data-option-status>")[1].split("<")[0] for o in options]
    assert statuses == ["In transit", "Received", "Received", "Received", "Received"]  # the shipment's own status
    first = options[0]
    # Including VAT: the incl. figure first, then the excl. one; the PO / shipment and date.
    assert 'data-inc="6.00"' in first and "£6.00 incl. VAT</strong>" in first and "(£5.00 excl.)" in first
    assert "PO-2026-006 · SH-2026-006" in first
    assert "£4.40 excl. VAT</strong>" in page(logged_in, vat="ex").split(f'id="costs-{rug.id}"')[1].split("data-cost-option")[2]
    box = html.split(f'name="cost-{rug.id}"')[1].split(">")[0]
    assert f'aria-controls=costs-{rug.id}' in box and "w-16 h-7" in box  # the same box, opening the list
    # Choosing the third: its excl. and incl. VAT amounts, for this month only, logged.
    response = logged_in.post("/reports/ebay/monthly/cost", headers={"Accept": "application/json"}, data={
        "month": MONTH.strftime("%Y-%m"), "vat": "inc", "product_id": rug.id, "entry": "landed:SH-2026-004"})
    assert response.status_code == 200 and response.json() == {"ok": True, "value": "5.16", "ex": "4.30", "inc": "5.16"}
    db.expire_all()
    chosen = er.month_costs(db, MONTH)[rug.id]
    assert (chosen.unit_cost_ex, chosen.unit_cost_inc, chosen.created_by) == (D("4.30"), D("5.16"), "Olivia Owner")
    assert er.month_costs(db, er.next_month(MONTH)) == {} and er.month_costs(db, er.previous_month(MONTH)) == {}
    # The box and every cost follow the VAT switch.
    assert 'value="5.16"' in page(logged_in).split(f'name="cost-{rug.id}"')[1][:200]
    assert 'value="4.30"' in page(logged_in, vat="ex").split(f'name="cost-{rug.id}"')[1][:200]
    assert er.monthly(db, MONTH, "inc").rows[0].unit_cost == D("5.16") and er.monthly(db, MONTH, "ex").rows[0].unit_cost == D("4.30")
    log = db.scalars(select(EbayReportLog).where(EbayReportLog.action == "cost")).all()[-1]
    assert "RUG-GR: £4.30 excl. VAT / £5.16 incl. VAT" in log.detail and log.created_by == "Olivia Owner"
    breakdown = page(logged_in).split(f'id="breakdown-{rug.id}"')[1].split("</dialog>")[0]
    assert f"For {MONTH:%B %Y} only" in breakdown and "PO-2026-004 · SH-2026-004" in breakdown
    # Typed: in the page's VAT mode, converted with the latest order's 20%.
    logged_in.post("/reports/ebay/monthly/cost", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "product_id": rug.id, "value": "12.00"})
    db.expire_all()
    chosen = er.month_costs(db, MONTH)[rug.id]
    assert (chosen.unit_cost_ex, chosen.unit_cost_inc) == (D("10.00"), D("12.00")) and chosen.source.startswith("Typed: £12.00 incl. VAT")
    logged_in.post("/reports/ebay/monthly/cost", data={"month": MONTH.strftime("%Y-%m"), "vat": "ex", "product_id": rug.id, "value": "3.00"})
    db.expire_all()
    assert (er.month_costs(db, MONTH)[rug.id].unit_cost_ex, er.month_costs(db, MONTH)[rug.id].unit_cost_inc) == (D("3.00"), D("3.60"))
    # Admins: no list, no box, refused.
    admin = unescape(as_admin.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m")}).text)
    assert f'id="costs-{rug.id}"' not in admin and "disabled" in admin.split(f'name="cost-{rug.id}"')[1].split(">")[0]
    assert as_admin.post("/reports/ebay/monthly/cost", data={"month": MONTH.strftime("%Y-%m"), "product_id": rug.id,
                                                             "entry": "landed:SH-2026-004"}).status_code == 403


# ---------------------------------------------------------------- costs count from the day the stock arrived


LEG_LABELS = {"booked": "Booked", "in_transit": "In transit", "delivered": "Delivered", "received": "Received"}


def fake_cost(rug, number, total, status, arrived, inc=None, day=None):
    """A Private UK landed cost (GBP) of a shipment whose destination has `status`."""
    when = datetime.combine(arrived, datetime.min.time(), tzinfo=UTC).replace(hour=12) if arrived else None
    return SimpleNamespace(leg=SimpleNamespace(destination="private_uk", status=status, status_label=LEG_LABELS.get(status, status),
                                               delivered_at=when, received_at=when),
                           total=D(total), total_inc_vat=D(inc or total), unit_vat=0, day=day or MONTH - timedelta(days=40), currency="GBP",
                           sku=SimpleNamespace(master_variant_id=rug.id), shipment=SimpleNamespace(shipment_number=number),
                           breakdown_key=number, order=SimpleNamespace(po_number="PO-2026-00" + number[-1]))


def test_a_shipments_cost_counts_from_the_day_its_stock_arrived(logged_in, db, configured, monkeypatch):
    a = account(db)
    cover(a)
    rug = product(db, "RUG-ARR", weight="0.5")
    linked_listing(db, a, "801", "RUG-ARR", rug)
    sale(db, a, "801", "RUG-ARR", 2, "20.00", 1, day=DAY)                      # sold on DAY
    sale(db, a, "801", "RUG-ARR", 3, "20.00", 2, day=DAY + timedelta(days=10))  # and ten days later
    rate(logged_in, max_weight_kg="")
    costs = [fake_cost(rug, "SH-2026-001", "3.00", "received", DAY - timedelta(days=30)),
             fake_cost(rug, "SH-2026-002", "9.00", "in_transit", None),                   # on its way: never
             fake_cost(rug, "SH-2026-003", "4.00", "delivered", DAY + timedelta(days=5))]  # arrived after the first sale
    monkeypatch.setattr(landed_cost, "all_costs", lambda db: costs)
    assert [e.reference for e in er.landed_entries(db)[rug.id]] == ["PO-2026-001 · SH-2026-001 · Private UK",
                                                                     "PO-2026-003 · SH-2026-003 · Private UK"]
    [row] = er.monthly(db, MONTH).rows
    assert row.cost_source == "landed" and row.total.product_cost == D("3.00") * 2 + D("4.00") * 3
    sources = list(row.landed_sources)
    assert sources[0].startswith("Private UK landed cost, PO-2026-001 · SH-2026-001, arrived") and "SH-2026-002" not in "".join(sources)
    assert any("SH-2026-003, arrived" in s for s in sources)
    breakdown = page(logged_in).split(f'id="breakdown-{rug.id}"')[1].split("</dialog>")[0]
    assert "PO-2026-001 · SH-2026-001" in breakdown and "counts from the day it arrived" in breakdown
    # Nothing arrived before a sale: the most recent earlier one there is (never the one in transit).
    costs.pop(0)
    [row] = er.monthly(db, MONTH).rows
    assert row.total.product_cost == D("4.00") * 5


def test_arrival_dates_follow_the_leg_and_ddp_delivery():
    day = datetime(2026, 10, 3, 12, tzinfo=UTC)
    shipped = lambda status, delivered=None, received=None: SimpleNamespace(  # noqa: E731
        shipment=object(), leg=SimpleNamespace(status=status, delivered_at=delivered, received_at=received), order=None)
    assert landed_cost.arrival(shipped("in_transit", day)) is None and landed_cost.arrival(shipped("booked")) is None
    assert landed_cost.arrival(shipped("delivered", day)) == date(2026, 10, 3)
    assert landed_cost.arrival(shipped("received", None, day)) == date(2026, 10, 3)
    ddp = lambda received, status, activity=(): SimpleNamespace(  # noqa: E731
        shipment=None, leg=SimpleNamespace(received_at=received), order=SimpleNamespace(status=status, activity=list(activity)))
    assert landed_cost.arrival(ddp(day, "ready_for_shipment")) == date(2026, 10, 3)
    assert landed_cost.arrival(ddp(None, "in_production")) is None
    done = SimpleNamespace(to_status="completed", created_at=datetime(2026, 10, 9, 9, tzinfo=UTC))
    assert landed_cost.arrival(ddp(None, "completed", [done])) == date(2026, 10, 9)


def test_marking_a_leg_delivered_records_when_and_moving_back_clears_it(logged_in, db):
    from app.models import Shipment
    from app.services.shipments import set_leg_status
    from .test_shipments import big_order, create
    order_, orange, _ = big_order(db)
    shipment = db.get(Shipment, create(logged_in, order_, {orange: 10}))
    leg = shipment.legs[0]
    set_leg_status(leg, "in_transit", None)
    assert leg.delivered_at is None
    set_leg_status(leg, "delivered", None)
    assert leg.delivered_at is not None
    set_leg_status(leg, "in_transit", None, any_direction=True)
    assert leg.delivered_at is None


# ---------------------------------------------------------------- VAT for a DDP product


def test_a_ddp_products_cost_includes_the_vat_its_order_recorded(logged_in, db, configured):
    from .test_product_cost_currency import with_cartons
    order_, orange = with_cartons(logged_in, db, currency="GBP", country="United Kingdom")
    order_.vat_enabled, order_.vat_type, order_.vat_value = True, "percent", D("20")
    rug = product(db, "DDP-RUG", weight="0.5")
    for line in order_.lines:
        line.sku.master_variant_id = rug.id
    for destination in order_.ddp_destinations:
        destination.received_at = datetime.combine(MONTH, datetime.min.time(), tzinfo=UTC)  # delivered before the sales
    db.commit()
    a = account(db)
    cover(a)
    linked_listing(db, a, "901", "DDP-RUG", rug)
    sale(db, a, "901", "DDP-RUG", 2, "10.00", 1)
    rate(logged_in, max_weight_kg="")
    inc, ex = er.monthly(db, MONTH, "inc").rows[0], er.monthly(db, MONTH, "ex").rows[0]
    assert (inc.cost_source, inc.unit_cost, ex.unit_cost) == ("landed", D("2.40"), D("2.00"))  # £2 + 20% VAT
    assert 'value="2.40"' in page(logged_in).split(f'name="cost-{rug.id}"')[1][:200]
    assert 'value="2.00"' in page(logged_in, vat="ex").split(f'name="cost-{rug.id}"')[1][:200]
    assert inc.cost_entries and all((e.ex, e.inc) == (D("2.00"), D("2.40")) and "(DDP)" in e.reference for e in inc.cost_entries)


# ---------------------------------------------------------------- Use last month's postage


def test_use_last_months_postage(logged_in, as_admin, db, configured):
    a, rug, mat = setup(logged_in, db)
    before = er.previous_month(MONTH)
    order(db, a, 1, [("100", "RUG", 1, "13.57")], day=before + timedelta(days=9))  # last month: RUG set by hand
    order(db, a, 2, [("200", "MAT", 1, "20.00")], day=before + timedelta(days=9))  # MAT automatic
    order(db, a, 3, [("100", "RUG", 1, "14.99")], day=DAY)  # this month: the same size, another price
    order(db, a, 4, [("200", "MAT", 1, "22.00")], day=DAY)
    key = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.service == "Tracked 48"))
    other = db.scalar(select(EbayPostageRate.rate_key).where(EbayPostageRate.rate_key != key))
    er.set_price_postage(db, rug, before, "13.57", key, None)
    er.set_price_postage(db, mat, MONTH, "22.00", other, None)  # this month's own change: replaced
    db.commit()
    html = page(logged_in)
    form = html.split('action="/reports/ebay/monthly/copy-postage"')[1].split("</form>")[0]
    assert "confirm(" in form and "Use last month's postage" in form
    response = logged_in.post("/reports/ebay/monthly/copy-postage", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc"},
                              follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    assert [(r.product_id, r.per_order, r.rate_key) for r in db.scalars(select(EbaySizePostage))] == [(rug.id, 1, key)]
    assert db.scalars(select(EbayPricePostage).where(EbayPricePostage.month == MONTH)).all() == []
    rows = {r.product.master_sku: r for r in er.monthly(db, MONTH).rows}
    [rug_point], [mat_point] = rows["RUG"].sorted_points, rows["MAT"].sorted_points
    last = {r.product.master_sku: r for r in er.monthly(db, before).rows}["RUG"].sorted_points[0]
    assert rug_point.postage_manual and rug_point.rate_label == last.rate_label  # the same rate, by hand
    assert not mat_point.postage_manual and not mat_point.product_manual  # automatic stays automatic
    log = db.scalars(select(EbayReportLog).where(EbayReportLog.action == "postage")).all()
    assert len(log) == 1 and f"copied from {before:%B %Y}" in log[0].detail and log[0].created_by == "Olivia Owner"
    # Admins can't (hidden and refused).
    assert "data-copy-postage" not in as_admin.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m")}).text
    assert as_admin.post("/reports/ebay/monthly/copy-postage", data={"month": MONTH.strftime("%Y-%m")}).status_code == 403


# ---------------------------------------------------------------- saved reports


def test_saved_reports_stay_frozen(logged_in, as_admin, db, configured):
    a, rug = shop(logged_in, db)
    response = logged_in.post("/reports/ebay/monthly/save", follow_redirects=False,
                              data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": "  Month end   final "})
    assert response.status_code == 303 and response.headers["location"].endswith("#saved-reports")
    record = db.scalar(select(EbaySavedReport))
    assert (record.name, record.vat, record.saved_by) == ("Month end final", "inc", "Olivia Owner")
    frozen = json.loads(record.snapshot)
    net_then = frozen["totals"]["net"]
    assert frozen["costs"]["RUG-GR"]["unit_cost"] == "5.00" and frozen["rows"][0]["sku"] == "RUG-GR"
    # Later changes: a new cost, new sales. The saved one doesn't move.
    save(logged_in, {rug.id: "9.00"})
    sale(db, a, "111", "RUG-GR", 5, "13.99", 9)
    db.expire_all()
    assert str(er.cents(er.monthly(db, MONTH).totals.net)) != net_then
    assert json.loads(db.get(EbaySavedReport, record.id).snapshot)["totals"]["net"] == net_then
    opened = unescape(logged_in.get(f"/reports/ebay/saved/{record.id}").text)
    assert "Month end final" in opened and f"£{net_then}" in opened and "Read-only" in opened and "<input" not in opened.split("data-saved-table")[1]
    exported = logged_in.get(f"/reports/ebay/saved/{record.id}/export.csv").text
    assert "5.00" in exported and "9.00" not in exported
    assert logged_in.get(f"/reports/ebay/saved/{record.id}/export.xlsx").status_code == 200
    # Listed at the bottom: name, month, VAT mode, who, when; Open, Download, Delete.
    listed = page(logged_in).split("data-saved-reports")[1].split("</section>")[0]
    row = listed.split(f'data-saved-report="{record.id}"')[1].split("</tr>")[0]
    for text in ("Month end final", MONTH.strftime("%B %Y"), "Including", "Olivia Owner", f"/reports/ebay/saved/{record.id}", "export.xlsx",
                 "export.csv", "data-delete-saved"):
        assert text in row, text
    # Admins see and open them, and save them (reports.ebay.save, on for admins by default), but don't delete.
    admin = unescape(as_admin.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m")}).text)
    assert f'data-saved-report="{record.id}"' in admin and "data-delete-saved" not in admin and "data-save-report" in admin
    assert "data-copy-postage" not in admin  # postage stays with super admins
    assert as_admin.get(f"/reports/ebay/saved/{record.id}").status_code == 200
    assert as_admin.post(f"/reports/ebay/saved/{record.id}/delete").status_code == 403
    assert as_admin.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "name": "Adam's"},
                         follow_redirects=False).status_code == 303
    # Unticked for admins (Roles & permissions): the button goes and the server refuses.
    from app.models import User
    from app.services import role_permissions
    role_permissions.apply(db, {("admin", "reports.ebay.save"): False}, db.scalar(select(User).where(User.role == "super_admin")))
    db.commit()
    assert "data-save-report" not in as_admin.get("/reports/ebay/monthly", params={"month": MONTH.strftime("%Y-%m")}).text
    assert as_admin.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "name": "x"}).status_code == 403
    db.execute(EbaySavedReport.__table__.delete().where(EbaySavedReport.name == "Adam's"))
    db.commit()
    # A name is needed.
    logged_in.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": " "})
    assert len(db.scalars(select(EbaySavedReport)).all()) == 1
    # A saved report never changes the table above it: the month's cost is still the one chosen.
    assert er.monthly(db, MONTH).rows[0].unit_cost == D("9.00") and 'value="9.00"' in page(logged_in).split(f'name="cost-{rug.id}"')[1][:200]
    # Super admins delete (logged).
    assert logged_in.post(f"/reports/ebay/saved/{record.id}/delete", follow_redirects=False).status_code == 303
    db.expire_all()
    assert db.scalars(select(EbaySavedReport)).all() == []
    assert any("Deleted saved report “Month end final”" in e.detail for e in db.scalars(select(EbayReportLog)))


def test_no_cost_until_the_stock_arrives_but_the_list_shows_it_with_its_status(logged_in, db, configured, monkeypatch):
    a = account(db)
    cover(a)
    rug = product(db, "RUG-ALL", weight="0.5")
    linked_listing(db, a, "811", "RUG-ALL", rug)
    sale(db, a, "811", "RUG-ALL", 2, "20.00", 1)
    rate(logged_in, max_weight_kg="")
    ddp = fake_cost(rug, "SH-2026-004", "5.68", "", None, inc="6.82")  # a DDP delivery not received yet
    ddp.shipment, ddp.order.status, ddp.order.status_label, ddp.order.activity = None, "ready_for_shipment", "Ready for shipment", []
    costs = [ddp]
    monkeypatch.setattr(landed_cost, "all_costs", lambda db: costs)
    [row] = er.monthly(db, MONTH).rows
    assert row.unit_cost is None and row.missing_cost  # the box stays empty until the stock arrives
    html = page(logged_in)
    assert 'value=""' in html.split(f'name="cost-{rug.id}"')[1][:200]
    menu = html.split(f'id="costs-{rug.id}"')[1].split("</div>")[0]
    assert menu.count("data-cost-option") == 1 and "data-option-status>Ready for shipment<" in menu and "(DDP)" in menu
    # Received: its cost is used, and the list says Received.
    ddp.leg.received_at = datetime.combine(MONTH, datetime.min.time(), tzinfo=UTC)
    assert er.monthly(db, MONTH).rows[0].unit_cost == D("6.82")
    assert "data-option-status>Received<" in page(logged_in).split(f'id="costs-{rug.id}"')[1].split("</div>")[0]


def test_vat_is_shared_by_value_and_the_note_shows_the_vat_in_the_cost_used(logged_in, db, configured):
    from app.models import PurchaseOrderLine
    from .test_orders import add_supplier, make_order
    from .test_vat_costs import local_sku
    cheap, dear = product(db, "VAT-CHEAP"), product(db, "VAT-DEAR")
    order_ = make_order(db, add_supplier(db, name="UK supplier", country="United Kingdom"), local_sku(db, cheap), 100)
    order_.lines[0].unit_price = D("1.00")
    order_.lines.append(PurchaseOrderLine(position=1, sku_id=local_sku(db, dear).id, units=100, unit_price=D("4.00"),
                                          product_name="Dear", colour="Natural", size="Standard", material="Felt"))
    order_.vat_enabled, order_.vat_type, order_.vat_value, order_.currency = True, "percent", D("20"), "GBP"
    db.commit()
    db.expire_all()
    # £500 goods, VAT £100: 20% of each product's own price, not the same per unit.
    from app.models import PurchaseOrder
    c = landed_cost.Cost(None, None, db.get(PurchaseOrder, order_.id), None, 100)
    c.inventory_cost = D("100")  # the cheap line
    landed_cost._share_order_charges(c, db.get(PurchaseOrder, order_.id), D("0"), 100, 200)
    d = landed_cost.Cost(None, None, db.get(PurchaseOrder, order_.id), None, 100)
    d.inventory_cost = D("400")
    landed_cost._share_order_charges(d, db.get(PurchaseOrder, order_.id), D("0"), 100, 200)
    assert (c.vat, d.vat) == (D("20"), D("80"))  # by units it would be £50 each
    # The note under the box: the VAT in the cost used (an older batch without VAT says so).
    a, rug = shop(logged_in, db)  # £5.00 typed, no VAT order then
    order_with_vat(db, rug)  # its latest order has 20% VAT
    note = page(logged_in).split(f'name="cost-{rug.id}"')[1].split("</td>")[0]
    assert "no VAT paid" in note and "incl. VAT 20%" not in note
    save(logged_in, {rug.id: "6.00"}, vat="inc")
    assert "incl. VAT 20%" in page(logged_in).split(f'name="cost-{rug.id}"')[1].split("</td>")[0]
    assert "data-cost-vat" not in page(logged_in, vat="ex").split(f'name="cost-{rug.id}"')[1].split("</td>")[0]


def test_old_style_saved_reports_are_removed_and_never_set_costs(logged_in, db, configured):
    """Reports saved before named snapshots held the month's typed costs: migration 0074 removes
    them, and the report reads costs only from the month's choices (else the landed cost)."""
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, text
    a, rug = shop(logged_in, db)
    db.execute(EbayMonthCost.__table__.delete())
    db.add(EbaySavedReport(month=MONTH, vat="inc", data=json.dumps({"costs": {str(rug.id): "4.73"}}), totals="{}", saved_by="Old"))
    db.commit()
    assert er.monthly(db, MONTH).rows[0].unit_cost is None  # the old save's £4.73 isn't used
    # The migration: old-style rows removed, snapshots kept.
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE ebay_saved_reports (id INTEGER PRIMARY KEY, month DATE, snapshot TEXT)"))
        connection.execute(text("INSERT INTO ebay_saved_reports (month, snapshot) VALUES ('2026-10-01', NULL), ('2026-11-01', NULL), ('2026-11-01', '{}')"))
        path = Path(__file__).parents[1] / "migrations" / "versions" / "0074_remove_old_ebay_saved_reports.py"
        spec = importlib.util.spec_from_file_location("m0074", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        module.op = Operations(MigrationContext.configure(connection))
        module.upgrade()
        assert connection.execute(text("SELECT count(*), max(snapshot) FROM ebay_saved_reports")).one() == (1, "{}")


def test_a_report_saved_before_the_table_was_kept_still_opens_laid_out(logged_in, db, configured):
    a, rug = shop(logged_in, db)
    logged_in.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": "Earlier"})
    record = db.scalar(select(EbaySavedReport))
    snapshot = json.loads(record.snapshot)
    snapshot.pop("table")  # as saved before the table was kept
    record.snapshot = json.dumps(snapshot)
    db.commit()
    table = er.saved_table(record)
    [product] = table["products"]
    assert product["sku"] == "RUG-GR" and len(product["points"]) == 2 and product["points"][0]["label"] == "£13.99"
    assert table["totals"]["net"] == D(snapshot["totals"]["net"])
    html = unescape(logged_in.get(f"/reports/ebay/saved/{record.id}").text)
    assert 'data-saved-product="RUG-GR"' in html and html.count("data-saved-point") == 2 and "Royal Mail" not in html


def test_a_saved_reports_header_has_the_periods_totals(logged_in, db, configured):
    from app.ebay_models import EbayOrderLine
    a, rug = shop(logged_in, db)  # 54 at £13.99 and 10 at £13.49, £5.00 a unit
    sale(db, a, "111", "RUG-GR", 4, "12.00", 8)
    line = db.scalar(select(EbayOrderLine).where(EbayOrderLine.line_id == "L-111-8"))
    line.refunded, line.net = 2, 2  # 2 of the 4 refunded
    db.commit()
    report = er.monthly(db, MONTH)
    assert report.refunds == D("24.00") and report.refunded_units == 2
    logged_in.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": "With header"})
    record = db.scalar(select(EbaySavedReport))
    header = er.saved_header(record)
    t = report.totals
    last = er.next_month(MONTH) - timedelta(days=1)
    assert (header["first"], header["last"]) == (MONTH, last)  # a finished month: all of it
    assert header["sales"] == er.cents(t.revenue) and header["refunds"] == D("24.00") and header["units"] == t.units
    assert header["ebay_costs"] == er.cents(t.fee + t.ad) and header["product_cost"] == er.cents(t.product_cost)
    assert header["net"] == er.cents(t.net) and header["postage"] == er.cents(t.postage)
    html = unescape(logged_in.get(f"/reports/ebay/saved/{record.id}").text)
    head = html.split("data-saved-header")[1].split("</section>")[0]
    for key, label in (("sales", "Total sales"), ("refunds", "Refunds"), ("ebay_costs", "eBay costs"), ("postage", "Postage"),
                       ("product_cost", "Product cost"), ("net", "Net profit"), ("margin", "Net margin")):
        assert f'data-header="{key}"' in head and label in head, key
    assert f"£{er.cents(t.revenue):,.2f}" in head and "£24.00" in head and "(2 units)" in head
    assert f"01/{MONTH:%m/%Y} – {last:%d/%m/%Y}" in head
    # The current month: up to today.
    first, until = er.period_of(er.month_start(date.today()))
    assert first == er.month_start(date.today()) and until == date.today()


def test_the_headers_refunds_match_ebays_and_other_refunds_come_off_the_net(logged_in, db, configured):
    """Refunds: eBay's own total for the month (as the eBay money summary), the part on master
    products' orders, the items already out of the sales, and the rest (partial refunds, refunds
    on earlier orders) taken off the net profit; refunds not tied to an order aren't."""
    from app.ebay_models import EbayFinanceTransaction, EbayOrderLine
    a, rug = shop(logged_in, db)
    sale(db, a, "111", "RUG-GR", 4, "12.00", 8)
    line = db.scalar(select(EbayOrderLine).where(EbayOrderLine.line_id == "L-111-8"))
    line.refunded, line.net = 2, 2  # 2 items refunded: £24.00 already out of the sales
    linked_listing(db, a, "999", "UNLINKED", None)
    sale(db, a, "999", "UNLINKED", 1, "30.00", 9)  # a listing not linked to a master product
    when = datetime.combine(DAY, datetime.min.time(), tzinfo=UTC)
    for ref, order, amount in [("R1", "O-111-8", "-24.00"),   # the items refunded above
                               ("R2", "O-111-1", "-5.00"),    # a partial refund (no item back)
                               ("R3", "O-999-9", "-30.00"),   # the unlinked listing's
                               ("R4", None, "-8.00")]:        # not tied to an order yet
        db.add(EbayFinanceTransaction(account_id=a.id, transaction_ref=ref, transaction_type="REFUND", transaction_date=when,
                                      amount=D(amount), order_ref=order))
    db.commit()
    report = er.monthly(db, MONTH)
    assert (report.ebay_refunds, report.master_refunds, report.refunds) == (D("67.00"), D("29.00"), D("24.00"))
    assert (report.other_refunds, report.unmatched_refunds, report.unmatched_count) == (D("5.00"), D("8.00"), 1)
    summary = {f.key: f.amount for f in er.finance_summary(db, MONTH, "inc").figures}
    assert summary["refunds"] == report.ebay_refunds  # the same as the eBay money summary
    logged_in.post("/reports/ebay/monthly/save", data={"month": MONTH.strftime("%Y-%m"), "vat": "inc", "name": "Refunds"})
    record = db.scalar(select(EbaySavedReport))
    header = er.saved_header(record)
    assert header["net_after"] == er.cents(report.totals.net - D("5.00"))
    head = unescape(logged_in.get(f"/reports/ebay/saved/{record.id}").text).split("data-saved-header")[1].split("</section>")[0]
    refunds = head.split('data-header="refunds"')[1].split("</div>")[0]
    assert "Refunds (whole eBay account)" in refunds and "£67.00" in refunds and "master products £29.00" in refunds
    net = head.split('data-header="net"')[1].split("</div>")[0]
    assert f"£{er.cents(report.totals.net - D('5.00')):,.2f}" in net and "after £5.00 other refunds" in net
    assert "£8.00 (1 refund) wasn't tied to an order" in head
