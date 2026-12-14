"""Reports: navigation, Amazon reports tabs, the Profit & Loss (financial events, fee mapping,
refunds and reimbursements, VAT, EUR conversion, product costs by date, account-level cost
allocation, estimates, settlement reconciliation, filters and grouping, exports) and
permissions."""
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.amazon_finance_models import AmazonFeeEstimate, AmazonFinancialEvent, AmazonFxRate, AmazonSettlement, AmazonSettlementLine
from app.models import CompanyProfile, DailySales, ProductCost, PurchaseOrder, PurchaseOrderLine, Sku, Supplier
from app.services import amazon_finance as af
from app.services import pnl, product_costs
from app.services.sales import local_today
from worker import finance_jobs

from .conftest import make_user, log_in, new_client
from .test_simple_catalogue import product

GBP = "GBP"


def money(amount, currency=GBP):
    return {"CurrencyCode": currency, "CurrencyAmount": amount}


# ---------------------------------------------------------------- financial events -> categories


SHIPMENT = {
    "AmazonOrderId": "202-1", "MarketplaceName": "Amazon.co.uk", "PostedDate": "2026-09-10T10:00:00Z",
    "ShipmentItemList": [{
        "SellerSKU": "BPB-2P-O", "QuantityShipped": 2,
        "ItemChargeList": [{"ChargeType": "Principal", "ChargeAmount": money(24.00)},
                           {"ChargeType": "Shipping", "ChargeAmount": money(3.00)},
                           {"ChargeType": "GiftWrap", "ChargeAmount": money(1.00)},
                           {"ChargeType": "Tax", "ChargeAmount": money(4.00)}],
        "ItemFeeList": [{"FeeType": "Commission", "FeeAmount": money(-3.60)},
                        {"FeeType": "FBAPerUnitFulfillmentFee", "FeeAmount": money(-5.20)},
                        {"FeeType": "VariableClosingFee", "FeeAmount": money(-0.50)},
                        {"FeeType": "DigitalServicesFee", "FeeAmount": money(-0.12)}],
        "PromotionList": [{"PromotionType": "PromotionMetaDataDefinitionValue", "PromotionAmount": money(-2.00)}],
    }],
}
REFUND = {
    "AmazonOrderId": "202-1", "MarketplaceName": "Amazon.co.uk", "PostedDate": "2026-09-12T10:00:00Z",
    "ShipmentItemAdjustmentList": [{
        "SellerSKU": "BPB-2P-O", "QuantityShipped": 1,
        "ItemChargeAdjustmentList": [{"ChargeType": "Principal", "ChargeAmount": money(-12.00)}],
        "ItemFeeAdjustmentList": [{"FeeType": "Commission", "FeeAmount": money(1.80)},
                                  {"FeeType": "RefundCommission", "FeeAmount": money(-0.36)}],
    }],
}


def test_fee_types_map_to_categories():
    payload = {
        "ShipmentEventList": [SHIPMENT],
        "RefundEventList": [REFUND],
        "ServiceFeeEventList": [
            {"FeeList": [{"FeeType": "FBAStorageFee", "FeeAmount": money(-7.00)}]},
            {"FeeReason": "Subscription", "FeeList": [{"FeeType": "Subscription", "FeeAmount": money(-30.00)}]},
            {"FeeList": [{"FeeType": "FBALongTermStorageFee", "FeeAmount": money(-1.50)}]},
            {"FeeList": [{"FeeType": "FBALowInventoryLevelFee", "FeeAmount": money(-0.40)}], "SellerSKU": "BPB-2P-O"},
            {"FeeList": [{"FeeType": "FBAInboundPlacementServiceFee", "FeeAmount": money(-2.10)}]},
            {"FeeList": [{"FeeType": "FBADisposalFee", "FeeAmount": money(-0.90)}]},
        ],
        "AdjustmentEventList": [{"AdjustmentType": "WAREHOUSE_DAMAGE", "PostedDate": "2026-09-11T09:00:00Z",
                                 "AdjustmentItemList": [{"SellerSKU": "BPB-2P-O", "Quantity": "1", "TotalAmount": money(9.50)}]}],
        "ProductAdsPaymentEventList": [{"postedDate": "2026-09-11T09:00:00Z", "transactionType": "Charge",
                                        "baseValue": money(-40.00), "taxValue": money(-8.00), "transactionValue": money(-48.00)}],
    }
    lines = af.parse_events(payload, datetime(2026, 9, 11, 12, tzinfo=UTC))
    got = {(l.charge_type, l.category, l.amount) for l in lines}
    for expected in [("Principal", "sales", D("24.00")), ("Shipping", "shipping", D("3.00")), ("GiftWrap", "gift_wrap", D("1.00")),
                     ("Tax", "tax", D("4.00")), ("Commission", "referral_fee", D("-3.60")),
                     ("FBAPerUnitFulfillmentFee", "fba_fee", D("-5.20")), ("VariableClosingFee", "variable_closing_fee", D("-0.50")),
                     ("DigitalServicesFee", "digital_services_fee", D("-0.12")),
                     ("PromotionMetaDataDefinitionValue", "promotion", D("-2.00")),
                     # Refunds: the customer's money back, the referral fee Amazon returns, its admin fee.
                     ("Principal", "refund", D("-12.00")), ("Commission", "referral_fee", D("1.80")),
                     ("RefundCommission", "refund_admin_fee", D("-0.36")),
                     ("FBAStorageFee", "storage_fee", D("-7.00")), ("Subscription", "subscription_fee", D("-30.00")),
                     ("FBALongTermStorageFee", "aged_inventory_fee", D("-1.50")),
                     ("FBALowInventoryLevelFee", "low_inventory_fee", D("-0.40")),
                     ("FBAInboundPlacementServiceFee", "inbound_placement_fee", D("-2.10")),
                     ("FBADisposalFee", "removal_fee", D("-0.90")),
                     ("WAREHOUSE_DAMAGE", "reimbursement", D("9.50")),  # reimbursements are income
                     ("Charge", "advertising", D("-40.00")), ("Charge VAT", "tax", D("-8.00"))]:
        assert expected in got, expected
    principal = next(l for l in lines if l.charge_type == "Principal" and l.category == "sales")
    assert principal.quantity == 2 and principal.marketplace == "UK" and principal.seller_sku == "BPB-2P-O"
    refund = next(l for l in lines if l.category == "refund")
    assert refund.quantity == 1
    storage = next(l for l in lines if l.category == "storage_fee")
    assert storage.posted_at == datetime(2026, 9, 11, 12, tzinfo=UTC)  # no date of its own: the day read
    assert af.fee_category("SomethingNewFee") == "other_fee"


def test_eur_converts_at_the_posting_days_rate_and_weekends_use_friday(db):
    rates = {date(2026, 9, 11): D("0.85"), date(2026, 9, 14): D("0.86")}  # Friday, Monday
    assert af.rate_on(rates, date(2026, 9, 13)) == (D("0.85"), date(2026, 9, 11))
    with pytest.raises(LookupError):
        af.rate_on(rates, date(2026, 8, 1))
    sku = Sku(seller_sku="BPB-FR", title="Sacs")
    db.add(sku)
    db.commit()
    line = af.Line(datetime(2026, 9, 13, 9, tzinfo=UTC), "ShipmentEvent", "sales", "Principal", D("100.00"), "EUR",
                   "FR", "403-1", "BPB-FR", 1)
    finance_jobs.store_day(db, date(2026, 9, 13), [line], lambda currency: rates)
    db.commit()
    row = db.scalar(select(AmazonFinancialEvent))
    assert row.amount == D("100.00") and row.currency == "EUR" and row.fx_rate == D("0.85") and row.amount_gbp == D("85.00")
    assert row.sku_id == sku.id and row.marketplace == "FR"
    # Reading the day again replaces it (no duplicates).
    finance_jobs.store_day(db, date(2026, 9, 13), [line], lambda currency: rates)
    db.commit()
    assert len(db.scalars(select(AmazonFinancialEvent)).all()) == 1


def test_missing_rates_are_fetched_once_and_stored(db):
    calls = []

    def fetch(currency, start, end):
        calls.append((currency, start, end))
        return {date(2026, 9, 10) + timedelta(days=n): D("0.85") for n in range(-12, 3)}
    rates = finance_jobs.ensure_rates(db, "EUR", date(2026, 9, 10), date(2026, 9, 10), fetch=fetch)
    assert rates[date(2026, 9, 10)] == D("0.85") and len(calls) == 1
    finance_jobs.ensure_rates(db, "EUR", date(2026, 9, 10), date(2026, 9, 10), fetch=fetch)
    assert len(calls) == 1  # stored: not fetched again


# ---------------------------------------------------------------- the P&L


def event(db, day, category, amount, sku=None, qty=0, charge=None, marketplace="UK", currency="GBP", gbp=None):
    db.add(AmazonFinancialEvent(posted_at=datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=10),
                                posted_date=day, marketplace=marketplace, event_type="Test", category=category,
                                charge_type=charge or category, seller_sku=sku.seller_sku if sku else None,
                                sku_id=sku.id if sku else None, quantity=qty, amount=D(amount), currency=currency,
                                fx_rate=D("1"), amount_gbp=D(gbp if gbp is not None else amount)))


@pytest.fixture
def shop(db):
    """Two master products, three Amazon SKUs (one not linked), a month of money lines."""
    from .test_simple_catalogue import link
    oval, round_ = product(db, "OVAL", name="Oval basket"), product(db, "ROUND", name="Round basket")
    a = Sku(seller_sku="AMZ-OVAL", asin="B0OVAL0001", title="Oval basket UK")
    b = Sku(seller_sku="AMZ-OVAL-2", asin="B0OVAL0001", title="Oval basket second listing")
    c = Sku(seller_sku="AMZ-ROUND", asin="B0ROUND001", title="Round basket")
    loose = Sku(seller_sku="AMZ-LOOSE", asin="B0LOOSE001", title="Not linked")
    db.add_all([a, b, c, loose])
    db.commit()
    link(db, a, oval)
    link(db, b, oval)
    link(db, c, round_)
    db.add_all([ProductCost(variant_id=oval.id, unit_cost_gbp=D("4"), effective_from=date(2026, 1, 1)),
                ProductCost(variant_id=oval.id, unit_cost_gbp=D("5"), effective_from=date(2026, 9, 15)),
                ProductCost(variant_id=round_.id, unit_cost_gbp=D("3"), effective_from=date(2026, 1, 1))])
    company = CompanyProfile(id=1, legal_name="Shopping Centre Limited", vat_registered=True, vat_rate_uk=D("20"), vat_rate_fr=D("20"))
    db.add(company)
    d1, d2 = date(2026, 9, 10), date(2026, 9, 20)
    event(db, d1, "sales", "120.00", a, qty=10, charge="Principal")  # 10 × £12 incl. VAT, cost £4
    event(db, d2, "sales", "60.00", b, qty=5, charge="Principal")  # cost £5 from 15/09
    event(db, d1, "referral_fee", "-18.00", a, charge="Commission")
    event(db, d1, "fba_fee", "-25.00", a, charge="FBAPerUnitFulfillmentFee")
    event(db, d2, "refund", "-12.00", b, qty=1, charge="Principal")
    event(db, d1, "sales", "48.00", c, qty=4, charge="Principal")  # cost £3
    event(db, d1, "storage_fee", "-6.00", c, charge="FBAStorageFee")
    event(db, d2, "sales", "24.00", loose, qty=2, charge="Principal")  # not linked: no cost
    event(db, d2, "reimbursement", "9.00", c, charge="WAREHOUSE_LOST")
    event(db, d1, "subscription_fee", "-30.00")  # account-level
    event(db, d1, "advertising", "-36.00")  # account-level ads
    event(db, d1, "tax", "-7.20")  # not in profit
    db.commit()
    return dict(oval=oval, round=round_, a=a, b=b, c=c, loose=loose)


def filters(**changes):
    base = dict(start=date(2026, 9, 1), end=date(2026, 9, 30), vat="incl")
    base.update(changes)
    return pnl.Filters(**base)


def test_pnl_by_master_sku_with_costs_by_date(db, shop):
    report = pnl.build(db, filters())
    rows = {r.key: r for r in report.rows}
    oval = rows[f"m{shop['oval'].id}"]
    assert oval.units == 15 and oval.revenue == D("180.00") and oval.referral == D("-18.00") and oval.fba == D("-25.00")
    assert oval.refunds == D("-12.00")
    assert oval.cogs == D("65")  # 10 × £4 before 15/09, 5 × £5 after
    # The account's £36 of Sponsored Products shared out by revenue (estimated until the Ads API).
    assert oval.ads == D("-25.71") and oval.ads_estimated
    assert oval.net == D("180") - 18 - 25 - 12 - 65 - D("25.71")
    rnd = rows[f"m{shop['round'].id}"]
    assert rnd.storage == D("-6.00") and rnd.other == D("9.00")  # reimbursement is income
    loose = rows[f"s{shop['loose'].id}"]
    assert not loose.mapped and loose.missing_cost and loose.missing_cost_units == 2
    assert report.missing_costs == [loose] and report.total.missing_cost  # never silently zero
    unallocated = rows[pnl.UNALLOCATED]
    assert unallocated.other == D("-30.00") and unallocated.ads == 0
    assert report.total.revenue == D("252.00") and report.total.ads == D("-36.00") and report.ads_estimated
    assert sum(r.ads for r in report.rows) == D("-36.00")  # to the cent
    assert "tax" not in {c for c, _, _ in report.breakdown[:-1]} and report.breakdown[-1][0] == "tax"


def test_vat_toggle_applies_to_revenue_and_fees_alike(db, shop):
    """As Amazon posts it (checked against real settlements): sales and refunds without VAT, the
    VAT as its own Tax line (France: the same VAT withheld again); fees including VAT."""
    assert pnl.Filters(date(2026, 9, 1), date(2026, 9, 30)).vat == "incl"  # including VAT by default
    d = date(2026, 9, 10)
    sale = AmazonFinancialEvent(posted_at=datetime(2026, 9, 10, 10, tzinfo=UTC), posted_date=d, marketplace="UK",
                                event_type="ShipmentEvent", category="tax", charge_type="Tax", seller_sku="AMZ-OVAL",
                                sku_id=shop["a"].id, quantity=0, amount=D("24.00"), currency="GBP", fx_rate=D("1"), amount_gbp=D("24.00"))
    refund = AmazonFinancialEvent(posted_at=datetime(2026, 9, 20, 10, tzinfo=UTC), posted_date=date(2026, 9, 20), marketplace="UK",
                                  event_type="RefundEvent", category="tax", charge_type="Tax", seller_sku="AMZ-OVAL-2",
                                  sku_id=shop["b"].id, quantity=0, amount=D("-2.40"), currency="GBP", fx_rate=D("1"), amount_gbp=D("-2.40"))
    db.add_all([sale, refund])
    db.commit()
    incl = pnl.build(db, filters(vat="incl")).total
    excl = pnl.build(db, filters(vat="excl")).total
    assert excl.revenue == D("252.00") and excl.refunds == D("-12.00")  # as posted: no VAT in them
    assert incl.revenue == D("276.00") and incl.refunds == D("-14.40")  # + the Tax lines: what buyers paid
    assert incl.units == excl.units == 21 and incl.refunded_units == 1  # Tax lines are never units
    assert incl.referral == D("-18.00") and excl.referral == D("-15.00")  # fees are posted with VAT: ÷ 1.20
    assert excl.fba == D("-20.83") and excl.storage == D("-5.00")
    assert excl.other - incl.other == D("5.00")  # subscription £30 → £25; the £9 reimbursement unchanged
    assert excl.ads == incl.ads and excl.cogs == incl.cogs
    company = db.get(CompanyProfile, 1)
    company.vat_registered = False
    db.commit()
    plain = pnl.build(db, filters(vat="excl")).total  # not registered: the VAT on fees is a cost, kept in
    assert plain.referral == incl.referral


def test_france_vat_withheld_by_amazon_cancels_out(db, shop):
    d = date(2026, 9, 12)
    db.add(AmazonFxRate(currency="EUR", date=d, rate_to_gbp=D("0.86")))
    for charge, amount, category in (("Principal", "50.00", "sales"), ("Tax", "10.00", "tax"),
                                     ("MarketplaceFacilitatorVAT-Principal", "-10.00", "tax"), ("Commission", "-9.00", "referral_fee")):
        db.add(AmazonFinancialEvent(posted_at=datetime(2026, 9, 12, 10, tzinfo=UTC), posted_date=d, marketplace="FR",
                                    event_type="ShipmentEvent", category=category, charge_type=charge, seller_sku="AMZ-OVAL",
                                    sku_id=shop["a"].id, quantity=1 if charge == "Principal" else 0, amount=D(amount),
                                    currency="EUR", fx_rate=D("0.86"), amount_gbp=D(amount) * D("0.86")))
    db.commit()
    incl = pnl.build(db, filters(marketplace="FR", vat="incl")).total
    excl = pnl.build(db, filters(marketplace="FR", vat="excl")).total
    assert incl.revenue == excl.revenue == D("50.00")  # Amazon keeps the VAT it collects: never ours
    assert incl.referral == D("-9.00") and excl.referral == D("-7.50")  # UK VAT on fees, reclaimed


def test_group_by_amazon_sku_and_sku_filter(db, shop):
    report = pnl.build(db, filters(group="amazon"))
    keys = {r.key for r in report.rows}
    assert {f"s{shop['a'].id}", f"s{shop['b'].id}", f"s{shop['c'].id}", f"s{shop['loose'].id}", pnl.UNALLOCATED} == keys
    just_a = pnl.build(db, filters(group="amazon", skus=(f"s{shop['a'].id}",)))
    assert [r.key for r in just_a.rows] == [f"s{shop['a'].id}"] and just_a.total.revenue == D("120.00")


def test_account_level_costs_are_one_line_and_ads_are_shared_by_revenue(db, shop):
    report = pnl.build(db, filters())
    rows = {r.key: r for r in report.rows}
    account = rows[pnl.UNALLOCATED]
    assert account.label == "Account-level costs" and account.fees == D("-30.00") and account.ads == 0  # the subscription
    # Ads: each SKU's share of the revenue (£252: oval £168 after the refund-free revenue £180…), estimated.
    revenue = sum(r.revenue for r in report.rows if r.key != pnl.UNALLOCATED)
    for r in report.rows:
        if r.key != pnl.UNALLOCATED:
            assert abs(r.ads - D("-36") * r.revenue / revenue) < D("0.02") and r.ads_estimated
    steps = dict(pnl.waterfall(report.total, pnl.account_level(report)))
    assert steps["Account-level costs"] == D("-30.00") and steps["Ads"] == D("-36.00")
    assert sum(v for k, v in steps.items() if k != "Net profit") == steps["Net profit"] == report.total.net  # it adds up


def test_roi_is_net_profit_over_cogs_and_ad_spend(db, shop):
    report = pnl.build(db, filters())
    oval = next(r for r in report.rows if r.key == f"m{shop['oval'].id}")
    assert oval.roi == oval.net / (oval.cogs - oval.ads) * 100
    loose = next(r for r in report.rows if r.key == f"s{shop['loose'].id}")
    assert loose.cogs == 0 and loose.ads < 0 and loose.roi is not None  # ads are a cost too
    assert pnl.Row("x", "x").roi is None  # no cost at all: "–"


def test_estimates_for_orders_not_yet_posted(db, shop):
    later = date(2026, 9, 25)
    db.add(DailySales(sku_id=shop["a"].id, channel="amazon", marketplace="UK", date=later, units=3, orders=3,
                      revenue=D("36.00"), currency="GBP"))
    db.add(AmazonFeeEstimate(seller_sku="AMZ-OVAL", marketplace="UK", price=D("12"), currency="GBP", referral_fee=D("1.80"),
                             fba_fee=D("2.50"), other_fees=D("0")))
    db.add(DailySales(sku_id=shop["a"].id, channel="amazon", marketplace="UK", date=date(2026, 9, 10), units=10, orders=10,
                      revenue=D("120.00"), currency="GBP"))  # already posted: not estimated again
    db.commit()
    report = pnl.build(db, filters())
    oval = next(r for r in report.rows if r.key == f"m{shop['oval'].id}")
    assert report.estimated and oval.estimated_units == 3 and oval.estimated_revenue == D("36.00")
    assert oval.units == 18 and oval.referral == D("-18.00") - D("5.40")
    assert oval.cogs == D("65") + 3 * D("5")


def test_compare_ranges_and_periods():
    today = date(2026, 10, 10)
    assert pnl.period_range("7d", today) == (date(2026, 10, 4), today)
    assert pnl.period_range("last_month", today) == (date(2026, 9, 1), date(2026, 9, 30))
    assert pnl.period_range("ytd", today) == (date(2026, 1, 1), today)
    assert pnl.period_range("custom", today, date(2026, 5, 2), date(2026, 5, 1)) == (date(2026, 5, 1), date(2026, 5, 2))
    # Always the same number of days, immediately before.
    assert pnl.compare_range(date(2026, 9, 1), date(2026, 9, 30)) == (date(2026, 8, 2), date(2026, 8, 31))
    for start, end in ((date(2026, 9, 25), date(2026, 10, 1)), (date(2026, 2, 1), date(2026, 2, 28)), (date(2026, 1, 1), date(2026, 10, 10))):
        first, last = pnl.compare_range(start, end)
        assert (last - first) == (end - start) and last == start - timedelta(days=1)
    assert pnl.trend_unit(date(2026, 9, 1), date(2026, 9, 30)) == "day"
    assert pnl.trend_unit(date(2026, 1, 1), date(2026, 6, 30)) == "week"
    assert pnl.trend_unit(date(2025, 1, 1), date(2026, 6, 30)) == "month"


# ---------------------------------------------------------------- settlement reconciliation

SETTLEMENT = "\n".join("\t".join(row) for row in [
    ["settlement-id", "settlement-start-date", "settlement-end-date", "deposit-date", "total-amount", "currency",
     "transaction-type", "order-id", "amount-type", "amount-description", "amount", "posted-date", "sku"],
    ["111", "01.09.2026 00:00:00 UTC", "15.09.2026 00:00:00 UTC", "17.09.2026 00:00:00 UTC", "95,00", "GBP",
     "", "", "", "", "", "", ""],
    ["111", "", "", "", "", "", "Order", "202-1", "ItemPrice", "Principal", "120,00", "10.09.2026", "AMZ-OVAL"],
    ["111", "", "", "", "", "", "Order", "202-1", "ItemFees", "Commission", "-18,00", "10.09.2026", "AMZ-OVAL"],
    ["111", "", "", "", "", "", "Current Reserve Amount", "", "other-transaction", "Current Reserve Amount", "-7,00", "", ""],
])


def test_settlement_reconciles_against_the_money_lines(db, shop):
    parsed = af.parse_settlement(SETTLEMENT)
    assert parsed.settlement_id == "111" and parsed.total_amount == D("95.00") and parsed.currency == "GBP"
    assert parsed.start_at == datetime(2026, 9, 1, tzinfo=UTC) and len(parsed.lines) == 3
    assert [l["is_reserve"] for l in parsed.lines] == [False, False, True]
    finance_jobs.store_settlement(db, "R1", parsed)
    db.commit()
    rec = pnl.reconcile(db, date(2026, 9, 1), date(2026, 9, 30))
    assert len(rec) == 1
    # Our GBP money lines from 01/09 to 15/09: everything on 10/09 (incl. tax and account-level).
    on_tenth = D("120") - 18 - 25 + 48 - 6 - 30 - 36 - D("7.20")
    assert rec[0].events_total == on_tenth and rec[0].reserves == D("-7.00")
    assert rec[0].difference == D("95.00") - (on_tenth - 7)
    assert not rec[0].matched
    settlement = db.scalar(select(AmazonSettlement))
    settlement.total_amount = on_tenth - 7
    db.commit()
    assert pnl.reconcile(db, date(2026, 9, 1), date(2026, 9, 30))[0].matched


def test_a_payout_that_differs_says_where_by_kind_and_sits_at_the_bottom(logged_in, db, shop):
    finance_jobs.store_settlement(db, "R1", af.parse_settlement(SETTLEMENT))
    db.commit()
    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026").text
    payouts = page.split("data-reconciliation")[1]
    assert "Amazon payouts reconciliation" in page and "By payout period, not the period above" in payouts
    assert 'data-difference-detail="111"' in payouts and 'data-kind="sales"' in payouts and "About this difference" in payouts
    # Its own section, after the breakdown and the storage costs.
    assert page.index("data-fee-breakdown") < page.index("data-storage-costs") < page.index("data-reconciliation")
    assert "Breakdown by type" in page and "data-breakdown-period" in page


def test_tacos_is_ad_spend_over_all_sales():
    row = pnl.Row("k", "K", revenue=D("3253.01"), ads=D("-626.30"))
    assert round(row.tacos, 1) == D("19.3")
    assert pnl.Row("k", "K").tacos is None  # no sales: "–"


def test_a_rate_the_service_returns_before_the_start_is_not_stored_twice(db):
    # A Saturday start: the service also returns Friday's rate, which is stored already (production,
    # 19 October: "duplicate key ... (EUR, 2026-10-02)" stopped sync_finances).
    friday, saturday = date(2026, 10, 2), date(2026, 10, 3)
    db.add(AmazonFxRate(currency="EUR", date=friday, rate_to_gbp=D("0.85033"), source="ECB"))
    db.commit()

    def fetch(currency, start, end):
        assert start == saturday
        return {friday: D("0.85033"), date(2026, 10, 13): D("0.8446")}
    rates = finance_jobs.ensure_rates(db, "EUR", date(2026, 10, 13), date(2026, 10, 13), fetch=fetch)
    db.commit()
    assert rates[date(2026, 10, 13)] == D("0.8446") and rates[friday] == D("0.85033")
    assert len(db.scalars(select(AmazonFxRate).where(AmazonFxRate.date == friday)).all()) == 1


def test_a_long_settlement_label_doesnt_lose_the_settlement(db):
    long_type = "Amazon Capital Services Loan Repayment and other very long transaction type text, " * 2
    text = SETTLEMENT.replace("Current Reserve Amount\t\tother-transaction", long_type.strip() + "\t\tother-transaction")
    parsed = af.parse_settlement(text)
    reserve = parsed.lines[-1]
    assert len(reserve["transaction_type"]) <= 255 and reserve["transaction_type"].startswith("Amazon Capital Services")
    assert AmazonSettlementLine.__table__.c.transaction_type.type.length == 255
    assert AmazonSettlementLine.__table__.c.amount_type.type.length == 255
    finance_jobs.store_settlement(db, "R1", parsed)
    db.commit()
    assert len(db.scalar(select(AmazonSettlement)).lines) == 3


def test_storing_a_settlement_again_replaces_its_lines(db):
    parsed = af.parse_settlement(SETTLEMENT)
    finance_jobs.store_settlement(db, "R1", parsed)
    finance_jobs.store_settlement(db, "R1", parsed)
    db.commit()
    assert len(db.scalars(select(AmazonSettlement)).all()) == 1 and len(db.scalar(select(AmazonSettlement)).lines) == 3


# ---------------------------------------------------------------- pages, filters, exports, permissions


def test_navigation_order_and_reports_menu(logged_in, as_manager):
    html = logged_in.get("/stock").text
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    order = [nav.index(word) for word in ("Stock", "Products", "Orders", "Shipments", "Returns", "Reports")]
    assert order == sorted(order)
    for link in ("/reports/amazon/profit-loss", "/reports/ebay", "/reports/tiktok"):
        assert f'href="{link}"' in nav
    # Inventory managers: Reports with Amazon reports opening on Inventory Health, their one report.
    manager_nav = as_manager.get("/stock").text.split('aria-label="Main"')[1].split("</nav>")[0]
    assert 'href="/reports/amazon/inventory-health"' in manager_nav
    assert 'href="/reports/ebay"' not in manager_nav and 'href="/reports/tiktok"' not in manager_nav


def test_tabs_each_have_a_url_and_coming_soon(logged_in):
    for slug in ("lost-damaged", "returns-quality"):
        page = logged_in.get(f"/reports/amazon/{slug}")
        assert page.status_code == 200 and "data-coming-soon" in page.text and 'aria-current=page' in page.text
    for slug, marker in (("sales-traffic", "data-traffic-filters"), ("listing-health", "data-lh-filters")):  # built (their own tests)
        page = logged_in.get(f"/reports/amazon/{slug}").text
        assert marker in page and "data-coming-soon" not in page
    advertising = logged_in.get("/reports/amazon/advertising").text  # built: the Amazon Ads connection (tests/test_amazon_ads.py)
    assert "data-ads-connection" in advertising and "data-coming-soon" not in advertising
    health = logged_in.get("/reports/amazon/inventory-health").text  # built (tests/test_inventory_health.py)
    assert "data-health-filters" in health and "data-coming-soon" not in health
    search = logged_in.get("/reports/amazon/search-brand").text  # built (tests/test_search_brand.py)
    assert "data-search-filters" in search and "data-coming-soon" not in search
    assert logged_in.get("/reports/amazon/nope").status_code == 404
    assert "Coming soon" in logged_in.get("/reports/ebay/overview").text and "Coming soon" in logged_in.get("/reports/tiktok").text
    assert logged_in.get("/reports/ebay", follow_redirects=False).headers["location"] == "/reports/ebay/monthly"
    assert logged_in.get("/reports", follow_redirects=False).headers["location"] == "/reports/amazon/profit-loss"


def test_dashboard_filters_table_and_banners(logged_in, db, shop):
    q = "period=custom&start=01/09/2026&end=30/09/2026&vat=incl"
    page = logged_in.get(f"/reports/amazon/profit-loss?{q}").text
    assert "data-kpis" in page and "data-pnl-table" in page and "data-fee-breakdown" in page and "data-reconciliation" in page
    assert "AMZ-LOOSE" in page and "data-no-cost" in page and "data-missing-costs" in page
    assert "OVAL" in page and "data-account-level" in page and "£252.00" in page
    # The account-level costs (the ads are shared out over the SKUs by revenue): −£30 as posted, −£25 without UK VAT,
    # shown excluding VAT however old the bookmark (vat=incl is ignored: Profit & Loss is always excluding VAT).
    assert 'Account-level costs: <span data-i="−£30.00" data-e="−£25.00">−£25.00</span>' in page
    assert "pnl-trend" not in page and "data-how" in page and "pnl-waterfall" not in page  # no charts any more (v0.9.2)
    # One SKU chosen.
    one = logged_in.get(f"/reports/amazon/profit-loss?{q}&sku=m{shop['round'].id}").text
    table = one.split("data-pnl-table")[1].split("</tbody>")[0]
    assert "ROUND" in table and "OVAL" not in table
    bad = logged_in.get("/reports/amazon/profit-loss?period=custom&start=31/02/2026&end=01/03/2026").text
    assert "isn&#39;t a real date" in bad or "isn't a real date" in bad
    detail = logged_in.get(f"/reports/amazon/profit-loss/sku/m{shop['oval'].id}?{q}")
    assert detail.status_code == 200 and "data-costs-used" in detail.text and "Referral fees" in detail.text
    assert "15/09/2026" in detail.text  # the cost from 15/09 was used


def test_exports_csv_and_excel(logged_in, db, shop):
    q = "period=custom&start=01/09/2026&end=30/09/2026&vat=incl"
    csv_text = logged_in.get(f"/reports/amazon/profit-loss/export.csv?{q}").text
    lines = csv_text.strip().splitlines()
    assert "excluding VAT (every figure" in lines[0]  # always excluding VAT, said in the header line
    assert lines[1].startswith("SKU,Product,Units,Revenue") and lines[-1].startswith("Total,")
    assert any(line.startswith("OVAL,") for line in lines)
    response = logged_in.get(f"/reports/amazon/profit-loss/export.xlsx?{q}")
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(response.content))
    sheet = book["P&L by SKU"]
    assert sheet.cell(2, 1).value == "SKU" and sheet.cell(sheet.max_row, 1).value == "Total"
    assert sheet.cell(sheet.max_row, 4).value == 252.0
    assert "Fee breakdown" in book.sheetnames and "excluding VAT" in sheet.cell(1, 1).value


def test_only_super_admins_and_admins(logged_in, as_admin, as_manager, db):
    make_user(db, "viewer@example.com", role="read_only", name="Vera Viewer")
    viewer = log_in(new_client(), "viewer@example.com")
    for url in ("/reports/amazon/profit-loss", "/reports/amazon/advertising", "/reports/product-costs",
                "/reports/ebay", "/reports/amazon/profit-loss/export.csv"):
        assert as_admin.get(url).status_code == 200, url
        assert as_manager.get(url).status_code == 403, url
        assert viewer.get(url).status_code == 403, url
    assert as_manager.post("/reports/product-costs/bulk", data={}).status_code == 403


def test_product_costs_page_bulk_csv_and_po_hint(logged_in, db):
    oval = product(db, "OVAL", name="Oval basket")
    sku = db.scalar(select(Sku).where(Sku.master_variant_id == oval.id))
    supplier = Supplier(type="goods", name="Ningbo")
    db.add(supplier)
    db.flush()
    order = PurchaseOrder(po_number="PO-2026-009", year=2026, seq=9, supplier_id=supplier.id, order_date=date(2026, 8, 1),
                          currency="USD", status="in_production")
    order.lines.append(PurchaseOrderLine(position=0, sku_id=sku.id, master_variant_id=oval.id, units=100, unit_price=D("2.35")))
    db.add(order)
    db.commit()
    page = logged_in.get("/reports/product-costs").text
    assert "No cost" in page and "USD 2.35" in page and "PO-2026-009" in page
    response = logged_in.post("/reports/product-costs/bulk", data={"effective_from": "01/09/2026", f"cost-{oval.id}": "4.10",
                                                                   f"notes-{oval.id}": "incl. freight"}, follow_redirects=False)
    assert response.status_code == 303
    cost = db.scalar(select(ProductCost))
    assert cost.unit_cost_gbp == D("4.1") and cost.effective_from == date(2026, 9, 1) and cost.notes == "incl. freight"
    exported = logged_in.get("/reports/product-costs/export.csv").text
    assert "OVAL,Oval basket,4.1,01/09/2026,incl. freight" in exported
    upload = "master_sku,unit_cost_gbp,effective_from,notes\nOVAL,4.50,01/10/2026,new supplier\n"
    logged_in.post("/reports/product-costs/import", files={"document": ("costs.csv", upload.encode(), "text/csv")})
    book = product_costs.CostBook.load(db)
    assert book.cost(oval.id, date(2026, 9, 30)) == D("4.1") and book.cost(oval.id, date(2026, 10, 1)) == D("4.5")
    assert book.cost(oval.id, date(2026, 8, 31)) is None
    bad = "master_sku,unit_cost_gbp,effective_from\nNOPE,1,01/10/2026\n"
    logged_in.post("/reports/product-costs/import", files={"document": ("bad.csv", bad.encode(), "text/csv")})
    assert len(db.scalars(select(ProductCost)).all()) == 2  # all or nothing
    with pytest.raises(product_costs.CostError):
        product_costs.parse_cost("-1")


def test_finance_jobs_are_scheduled_and_runnable():
    from worker import jobs
    from worker.main import add_jobs

    class Recorder:
        def __init__(self):
            self.ids = []

        def add_job(self, func, *args, id=None, **kwargs):
            self.ids.append(id)

    from app.config import get_settings
    settings = get_settings()
    original = settings.sync_enabled
    try:
        settings.sync_enabled = True
        recorder = Recorder()
        add_jobs(recorder, settings, datetime.now(UTC))
    finally:
        settings.sync_enabled = original
    assert {"sync_finances", "sync_settlements", "sync_fee_estimates"} <= set(recorder.ids)
    assert {"sync_finances", "backfill_finances", "sync_settlements", "sync_fee_estimates"} <= set(jobs._finance_jobs())


def test_sync_days_reads_each_day_and_stores_it(db, monkeypatch):
    seen = []

    def read(day):
        seen.append(day)
        return [af.Line(datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=9), "ShipmentEvent", "sales",
                        "Principal", D("10.00"), "GBP", "UK", "1", "X", 1)]
    rows = finance_jobs.sync_days([date(2026, 9, 1), date(2026, 9, 2)], read=read, sleep=lambda s: None)
    assert rows == 2 and seen == [date(2026, 9, 1), date(2026, 9, 2)]
    assert len(db.scalars(select(AmazonFinancialEvent)).all()) == 2


def test_fee_estimates_job_uses_recent_prices(db):
    sku = Sku(seller_sku="AMZ-1", title="x")
    db.add(sku)
    db.flush()
    db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="UK", date=local_today(), units=4, orders=4,
                      revenue=D("50.00"), currency="GBP"))
    db.commit()
    calls = []

    def estimate(seller_sku, marketplace, price, currency):
        calls.append((seller_sku, marketplace, price, currency))
        return D("1.88"), D("2.70"), D("0")
    assert finance_jobs._sync_fee_estimates(estimate) == 1
    assert calls == [("AMZ-1", "UK", D("12.50"), "GBP")]
    row = db.scalar(select(AmazonFeeEstimate))
    assert row.referral_fee == D("1.88") and row.fba_fee == D("2.70")
    payload = {"FeesEstimateResult": {"FeesEstimate": {"FeeDetailList": [
        {"FeeType": "ReferralFee", "FinalFee": money(1.50)}, {"FeeType": "FBAFees", "FinalFee": money(2.10)},
        {"FeeType": "VariableClosingFee", "FinalFee": money(0.50)}]}}}
    assert af.parse_fee_estimate(payload) == (D("1.50"), D("2.10"), D("0.50"))  # referral, FBA, other


def test_vat_settings_in_the_company_profile(logged_in, db):
    page = logged_in.get("/settings").text
    assert "data-vat-settings" in page and 'name="vat_rate_fr"' in page
    data = {"legal_name": "Shopping Centre Limited", "vat_form": "1", "vat_rate_uk": "20", "vat_rate_fr": "5.5"}
    assert logged_in.post("/settings/company", data=data, follow_redirects=False).status_code == 303
    profile = db.get(CompanyProfile, 1)
    db.refresh(profile)
    assert profile.vat_registered is False and profile.vat_rate_fr == D("5.5")  # unticked: not registered
    logged_in.post("/settings/company", data={"legal_name": "Shopping Centre Limited"})  # older form: VAT unchanged
    db.refresh(profile)
    assert profile.vat_registered is False and profile.vat_rate_fr == D("5.5")


def test_returns_never_reduce_cogs(db, shop):
    """Returned units aren't resold: the refund shows, COGS keeps every unit shipped."""
    oval = {r.key: r for r in pnl.build(db, filters()).rows}[f"m{shop['oval'].id}"]
    assert oval.refunded_units == 1 and oval.refunds == D("-12.00")
    assert oval.cogs == D("65")  # all 15 units shipped, the returned one included


def test_manual_storage_costs_count_with_amazons(logged_in, db, shop):
    from app.models import StorageCost

    page = logged_in.get("/reports/amazon/profit-loss?period=custom&start=01/09/2026&end=30/09/2026").text
    assert 'data-storage-month="2026-09"' in page
    response = logged_in.post("/reports/storage-costs", data={"storage_2026-09": "300.00", "storage_2026-08": "",
                                                               "back": "/reports/amazon/profit-loss"}, follow_redirects=False)
    assert response.status_code == 303 and db.get(StorageCost, date(2026, 9, 1)).amount_gbp == D("300.00")
    report = pnl.build(db, filters())
    unallocated = {r.key: r for r in report.rows}[pnl.UNALLOCATED]
    assert unallocated.storage == D("-300.00") and report.manual_storage == D("-300.00")
    assert report.total.storage == D("-306.00")  # with Amazon's £6 storage fee
    assert ("manual_storage", "Storage costs entered by hand", D("-300.00")) in report.breakdown
    half = pnl.build(db, filters(start=date(2026, 9, 1), end=date(2026, 9, 15))).manual_storage
    assert half == D("-150.00")  # spread over the month's days
    assert pnl.build(db, filters(marketplace="FR")).manual_storage == 0  # the UK account's (GBP) only
    logged_in.post("/reports/storage-costs", data={"storage_2026-09": ""})  # blank removes it
    db.expire_all()
    assert db.get(StorageCost, date(2026, 9, 1)) is None
    assert logged_in.post("/reports/storage-costs", data={"storage_2026-09": "-5"}).status_code in (200, 303)
    assert db.get(StorageCost, date(2026, 9, 1)) is None


def test_only_super_admins_enter_storage_costs(logged_in, as_manager, as_admin, db):
    assert as_manager.post("/reports/storage-costs", data={"storage_2026-09": "10"}).status_code == 403
    # Admins see the Amazon reports read-only.
    assert as_admin.post("/reports/storage-costs", data={"storage_2026-09": "10"}, follow_redirects=False).status_code == 403
    assert logged_in.post("/reports/storage-costs", data={"storage_2026-09": "10"}, follow_redirects=False).status_code == 303


# ---------------------------------------------------------------- the page: VAT switch, table, charts, cost pop-up


def test_pnl_is_always_excluding_vat_with_vat_in_every_column_help(logged_in, db, shop):
    q = "period=custom&start=01/09/2026&end=30/09/2026"
    page = logged_in.get(f"/reports/amazon/profit-loss?{q}&vat=incl").text
    # No VAT switch any more: one set of KPI cards and one breakdown, excluding VAT, whatever the address says.
    assert "data-vat-toggle" not in page and "data-vat-field" not in page and "data-only=" not in page and "data-excl-vat" in page
    assert page.count("<section class=\"grid grid-cols-3") == 1 and page.count("data-fee-breakdown") == 1
    assert 'Account-level costs: <span data-i="−£30.00" data-e="−£25.00">−£25.00</span>' in page
    # Revenue's ⓘ also gives what buyers paid including VAT; the payouts stay including VAT, and say why.
    assert "data-revenue-incl" in page and "Including VAT (what buyers paid)" in page
    assert "only including VAT can match the payout" in page
    # The 10 KPI cards (TACoS too), each with an ⓘ that says how VAT is treated; every column heading with an ⓘ.
    kpis = page.split("data-kpis")[1].split("</section>")[0]
    for label in ("Revenue", "Amazon fees", "Refunds", "Ad spend", "COGS", "Net profit"):
        assert "Excluding VAT" in kpis.split(f'data-kpi="{label}"')[1].split("data-kpi=")[0], label
    for label in ("Revenue", "Units sold", "Amazon fees", "Refunds", "Ad spend", "TACoS %", "COGS", "Net profit", "Margin %", "ROI %"):
        assert f'data-kpi="{label}"' in kpis and f'aria-label="About {label}"' in kpis, label
    head = page.split("data-pnl-table")[1].split("</thead>")[0]
    for text in ("Product", "Group", "Units", "Revenue", "Referral", "FBA", "Storage", "Other fees", "Refunds", "Ads", "TACoS", "Unit cost",
                 "COGS", "Net profit", "Margin", "ROI", "Per unit"):
        assert f'aria-label="About {text}"' in head, text
    for key in ("label", "group", "units", "revenue", "net", "roi"):
        assert f'data-sort="{key}"' in head, key
    for value in ("group-asc", "group-desc", "label-asc", "label-desc", "revenue-desc", "revenue-asc", "units-desc", "units-asc",
                  "net-desc", "net-asc", "roi-desc", "roi-asc"):
        assert f'<option value="{value}"' in page, value
    # Own scroll box, sticky header and product column, slim summary, pages; charts loaded separately.
    assert "data-report-scroll" in page and "[&>th]:sticky" in page and "sticky left-0" in page
    assert "data-summary" in page and "data-pager" in page and "chart.umd" not in page and "data-charts" not in page
    assert "data-cost-dialog" in page and f'data-cost-open="{shop["oval"].id}"' in page
    assert "Breakdown by type" in page and 'data-vat-note="fees"' in page and "VAT:" in page


def test_pnl_charts_load_separately_in_both_vat_modes(logged_in, db, shop):
    data = logged_in.get("/reports/amazon/profit-loss/charts.json?period=custom&start=01/09/2026&end=30/09/2026").json()
    report = pnl.build(db, filters())
    assert set(data) >= {"incl", "excl", "symbol"} and data["symbol"] == "£"
    for mode in ("incl", "excl"):
        waterfall = data[mode]["waterfall"]
        assert waterfall[0][0] == "Revenue" and waterfall[-1][0] == "Net profit"
        assert abs(sum(v for _, v in waterfall[1:-1]) + waterfall[0][1] - waterfall[-1][1]) < 0.01  # it adds up
        assert data[mode]["trend"] and data[mode]["unit"]
    assert data["incl"]["waterfall"][0][1] == float(report.total.revenue)
    assert data["excl"]["waterfall"][1][1] > data["incl"]["waterfall"][1][1]  # the VAT taken out of the fees


def test_pnl_cost_popup_saves_a_cost_from_the_periods_start(logged_in, as_admin, db, shop):
    oval = shop["oval"]
    before = pnl.cached(db, filters())["excl"]
    form = {"variant_id": oval.id, "start": "01/09/2026", "vat": "excl", "value": "6.00"}
    assert as_admin.post("/reports/amazon/profit-loss/cost", data=form).status_code == 403  # super admins only
    bad = logged_in.post("/reports/amazon/profit-loss/cost", data=form | {"value": "lots"})
    assert bad.status_code == 400 and "number" in bad.json()["error"]
    saved = logged_in.post("/reports/amazon/profit-loss/cost", data=form)
    assert saved.status_code == 200 and saved.json()["ex"] == "6.00" and saved.json()["from"] == "01/09/2026"
    db.expire_all()
    cost = db.scalar(select(ProductCost).where(ProductCost.variant_id == oval.id, ProductCost.effective_from == date(2026, 9, 1)))
    assert cost.unit_cost_gbp == D("6") and "Typed on Profit & Loss" in cost.notes
    after = pnl.cached(db, filters())["excl"]  # the cache was cleared: the new cost counts
    row = next(r for r in after.rows if r.key == f"m{oval.id}")
    assert after is not before and row.cogs == D("6") * 10 + D("5") * 5  # from 01/09, until the £5 from 15/09
    # A landed cost that isn't the product's: refused.
    wrong = logged_in.post("/reports/amazon/profit-loss/cost", data={"variant_id": oval.id, "start": "01/09/2026", "entry": "landed:nope"})
    assert wrong.status_code == 400


def test_pnl_reports_are_cached_until_the_data_changes(db, shop):
    pnl.clear_cache()
    first = pnl.cached(db, filters())
    assert pnl.cached(db, filters()) is first and set(first) == {"incl", "excl"}
    db.add(ProductCost(variant_id=shop["round"].id, unit_cost_gbp=D("9"), effective_from=date(2026, 9, 20)))
    db.commit()
    assert pnl.cached(db, filters()) is not first
    assert pnl.cached(db, filters(), now=10 ** 9) is not first  # and it never outlives CACHE_SECONDS


def test_a_settlement_adds_up_to_its_payout_in_both_vat_modes(db, shop):
    """Like the real Amazon UK settlement checked on dev: the sales without VAT, their Tax line,
    fees including VAT; both modes add up to the payout, with the VAT as its own lines."""
    start, end = datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 15, tzinfo=UTC)
    when, d = datetime(2026, 10, 5, 10, tzinfo=UTC), date(2026, 10, 5)
    for event_type, category, charge, amount in (("ShipmentEvent", "sales", "Principal", "100.00"), ("ShipmentEvent", "tax", "Tax", "20.00"),
                                                 ("ShipmentEvent", "referral_fee", "Commission", "-18.00"),
                                                 ("RefundEvent", "refund", "Principal", "-10.00"), ("RefundEvent", "tax", "Tax", "-2.00")):
        db.add(AmazonFinancialEvent(posted_at=when, posted_date=d, marketplace="UK", event_type=event_type, category=category,
                                    charge_type=charge, seller_sku="AMZ-OVAL", sku_id=shop["a"].id, quantity=0, amount=D(amount),
                                    currency="GBP", fx_rate=D("1"), amount_gbp=D(amount)))
    settlement = AmazonSettlement(settlement_id="900", marketplace="UK", currency="GBP", total_amount=D("90.00"), start_at=start, end_at=end)
    db.add(settlement)
    db.commit()
    modes = pnl.settlement_modes(db, settlement)
    incl, excl = dict(modes["incl"].lines), dict(modes["excl"].lines)
    assert modes["incl"].matched and modes["excl"].matched and modes["incl"].total == modes["excl"].total == D("90.00")
    assert incl["Revenue including VAT (sales, shipping, gift wrap, promotions)"] == D("120.00")
    assert incl["Refunds including VAT"] == D("-12.00") and incl["Amazon fees"] == D("-18.00")
    assert excl["Revenue excluding VAT (as Amazon posts it)"] == D("100.00") and excl["VAT on sales (Tax lines)"] == D("20.00")
    assert excl["Refunds excluding VAT"] == D("-10.00") and excl["VAT on refunds"] == D("-2.00")
    assert excl["Amazon fees excluding VAT"] == D("-15.00") and excl["VAT on fees"] == D("-3.00")


def settlement_text(settlement_id, currency, total, names, transaction="Order"):
    rows = [["settlement-id", "settlement-start-date", "settlement-end-date", "deposit-date", "total-amount", "currency",
             "transaction-type", "order-id", "amount-type", "amount-description", "amount", "posted-date", "sku", "marketplace-name"],
            [settlement_id, "20.10.2026 00:00:00 UTC", "17.11.2026 00:00:00 UTC", "19.11.2026 00:00:00 UTC", total, currency,
             "", "", "", "", "", "", "", ""]]
    rows += [[settlement_id, "", "", "", "", "", transaction, "403-1", "ItemFees", "FBAStorageFee", "-0,44", "01.11.2026", "", name]
             for name in names]
    return "\n".join("\t".join(r) for r in rows)


def test_a_settlement_belongs_to_the_marketplace_its_lines_name_not_its_currency(db):
    """Seen on dev: euro settlements of a few cents for another Amazon marketplace were taken for
    Amazon France's (by their currency) and shown as its latest payout."""
    assert af.settlement_marketplace("Amazon.fr", "EUR") == "FR" and af.settlement_marketplace("Amazon.co.uk", "GBP") == "UK"
    assert af.settlement_marketplace("Amazon.de", "EUR") == "DE" and af.settlement_marketplace("Amazon.com.be", "EUR") == "BE"
    assert af.settlement_marketplace(None, "EUR") == "FR"  # no line names one: its currency, as before
    germany = af.parse_settlement(settlement_text("701", "EUR", "-0,53", ["Amazon.de", "Amazon.de", "Amazon.fr"], "other-transaction"))
    assert germany.marketplace_name == "Amazon.de"
    finance_jobs.store_settlement(db, "R701", germany)
    finance_jobs.store_settlement(db, "R702", af.parse_settlement(settlement_text("702", "EUR", "208,41", ["Amazon.fr"])))
    finance_jobs.store_settlement(db, "R703", af.parse_settlement(settlement_text("703", "EUR", "-1,58", [""], "other-transaction")))
    db.commit()
    by_id = {s.settlement_id: s.marketplace for s in db.scalars(select(AmazonSettlement))}
    assert by_id == {"701": "DE", "702": "FR", "703": "FR"}
    # France's latest settlement for the checks: the one with orders in it, before a fees-only one.
    latest = pnl.last_settlements(db, "FR", 2, now=datetime(2026, 12, 7, tzinfo=UTC))
    assert [s.settlement_id for s in latest] == ["702", "703"]


def test_the_cost_popup_lists_the_accounts_own_destinations_each_tagged(db, monkeypatch):
    """Amazon UK: the last 5 landed costs of stock sent to Private UK or Amazon UK; Amazon France:
    Amazon FR's only."""
    from app.routes import reports as routes
    from app.services import ebay_reports
    entries = [ebay_reports.CostEntry(f"landed:{n}", date(2026, 9, n), D(n), D(n) * D("1.2"), f"source {n}", destination=where)
               for n, where in enumerate(["private_uk", "amazon_uk", "amazon_fr", "private_uk", "amazon_uk", "amazon_fr", "amazon_uk",
                                          "private_uk"], start=1)]
    monkeypatch.setattr(ebay_reports, "all_landed_entries", lambda db: {7: entries})
    uk = routes.cost_prices(db, {7}, "UK")[7]
    assert [p["key"] for p in uk] == ["landed:8", "landed:7", "landed:5", "landed:4", "landed:2"]  # newest first, no FR
    assert {p["where"] for p in uk} == {"Private UK", "Amazon UK"} and uk[0]["destination"] == "private_uk"
    fr = routes.cost_prices(db, {7}, "FR")[7]
    assert [p["key"] for p in fr] == ["landed:6", "landed:3"] and {p["where"] for p in fr} == {"Amazon FR"}


def test_payouts_panel_any_settlement_or_the_current_period(logged_in, db, shop):
    q = "period=custom&start=01/09/2026&end=30/09/2026"
    for sid, start, end, total in (("801", datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 9, 15, tzinfo=UTC), "95.00"),
                                   ("802", datetime(2026, 9, 15, tzinfo=UTC), datetime(2026, 9, 29, tzinfo=UTC), "40.00")):
        db.add(AmazonSettlement(settlement_id=sid, marketplace="UK", currency="GBP", total_amount=D(total), start_at=start, end_at=end))
    db.commit()
    page = logged_in.get(f"/reports/amazon/profit-loss?{q}").text
    panel = page.split("data-settlement-modes")[1].split("</section>")[0]
    assert "One payout, including VAT" in panel and panel.count("data-settlement-mode=") == 1  # including VAT only
    assert '<option value="current"' in panel and '<option value="802" selected' in panel and '<option value="801"' in panel
    older = logged_in.get(f"/reports/amazon/profit-loss?{q}&settlement=801").text.split("data-settlement-modes")[1]
    assert '<option value="801" selected' in older and "95.00" in older
    now = logged_in.get(f"/reports/amazon/profit-loss?{q}&settlement=current").text.split("data-settlement-modes")[1]
    assert '<option value="current" selected' in now and "Not paid out yet" in now
    assert "data-no-money-lines" in now  # nothing posted since 29/09 here: said so, not just 0.00
    start, _, currency = pnl.current_period(db, "UK")
    assert start == datetime(2026, 9, 29, tzinfo=UTC) and currency == "GBP"


def test_tacos_is_against_every_order_placed_once_the_orders_report_has_the_period(db, shop):
    """TACoS: ad spend ÷ the sales ordered in the period (Seller Central's Sales dashboard), not the
    revenue Amazon has posted so far, which lags; posted revenue only without the orders report."""
    before = pnl.build(db, filters(vat="excl"))
    assert not before.total.ordered_known and before.total.tacos == -before.total.ads / before.total.revenue * 100
    for sku, revenue, orders in ((shop["a"], "120.00", 10), (shop["c"], "48.00", 4), (shop["loose"], "36.00", 3)):
        db.add(DailySales(sku_id=sku.id, channel="amazon", marketplace="UK", date=date(2026, 9, 12), units=orders,
                          orders=orders, revenue=D(revenue), currency="GBP"))
    db.commit()
    for vat, total in (("excl", D("170.00")), ("incl", D("204.00"))):
        report = pnl.build(db, filters(vat=vat))
        rows = {r.key: r for r in report.rows}
        assert report.total.ordered_sales == total and report.total.ordered_orders == 17
        assert report.total.tacos == -report.total.ads / total * 100
        assert rows[f"m{shop['oval'].id}"].ordered_sales == (D("100.00") if vat == "excl" else D("120.00"))
    # Only the chosen rows' orders when SKUs are picked.
    chosen = pnl.build(db, filters(vat="excl", skus=(f"m{shop['round'].id}",)))
    assert chosen.total.ordered_sales == D("40.00") and chosen.total.ordered_orders == 4
