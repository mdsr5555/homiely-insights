"""Amazon money data for the Profit & Loss report: Finances API events, settlement reports,
EUR → GBP rates and Product Fees API estimates.

Everything Amazon posts is stored as one row per money line (AmazonFinancialEvent) with one
of our categories (CATEGORIES), so the report never needs Amazon's own event shapes. Signs
are Amazon's: income is positive, costs (fees, refunds, ads) are negative.

The Finances API (listFinancialEvents) is read one day at a time: some events (service fees
such as storage or the subscription) carry no posted date of their own, so they take the
day they were listed for.
"""
from __future__ import annotations

import csv
from collections import Counter
import io
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

import requests

from app.config import get_settings

log = logging.getLogger(__name__)

# Our P&L categories (the order is the fee breakdown's).
CATEGORIES = {
    "sales": "Sales (product price)",
    "shipping": "Shipping charges",
    "gift_wrap": "Gift wrap",
    "promotion": "Promotions and discounts",
    "refund": "Refunds",
    "referral_fee": "Referral fees",
    "fba_fee": "FBA fulfilment fees",
    "variable_closing_fee": "Variable closing fees",
    "digital_services_fee": "Digital services fees",
    "refund_admin_fee": "Refund administration fees",
    "storage_fee": "Storage fees",
    "aged_inventory_fee": "Aged inventory surcharges",
    "inbound_placement_fee": "Inbound placement fees",
    "low_inventory_fee": "Low-inventory-level fees",
    "removal_fee": "Removal and disposal fees",
    "subscription_fee": "Subscription",
    "advertising": "Advertising (Sponsored Products, Brands, Display)",
    "reimbursement": "Reimbursements",
    "other_fee": "Other fees and charges",
    "tax": "VAT and taxes (not in the P&L)",
}
REVENUE = ("sales", "shipping", "gift_wrap", "promotion")
AMAZON_FEES = ("referral_fee", "fba_fee", "variable_closing_fee", "digital_services_fee", "refund_admin_fee",
               "storage_fee", "aged_inventory_fee", "inbound_placement_fee", "low_inventory_fee", "removal_fee",
               "subscription_fee", "other_fee", "reimbursement")
NOT_PROFIT = ("tax",)  # passed through to the tax authorities: in reconciliation, not in profit

MARKETPLACE_NAMES = {"amazon.co.uk": "UK", "amazon.fr": "FR", "amazon.de": "DE", "amazon.it": "IT", "amazon.es": "ES",
                     "amazon.nl": "NL", "amazon.se": "SE", "amazon.pl": "PL", "amazon.com.be": "BE", "amazon.ie": "IE"}
CURRENCY_MARKETPLACE = {"GBP": "UK", "EUR": "FR"}


def settlement_marketplace(name: str | None, currency: str) -> str | None:
    """The account a settlement belongs to, from its lines' marketplace-name (Amazon.co.uk: UK,
    Amazon.fr: FR, Amazon.de: DE…); only from its currency when no line names one (a euro
    settlement for Amazon.de is not Amazon France's)."""
    name = (name or "").strip().lower()
    if name.startswith("amazon."):
        country = name.rsplit(".", 1)[-1].upper()
        return "UK" if country in ("UK", "GB") else country[:2]
    return CURRENCY_MARKETPLACE.get(currency)

CHARGE_CATEGORIES = {
    "Principal": "sales", "Shipping": "shipping", "GiftWrap": "gift_wrap",
    "Tax": "tax", "ShippingTax": "tax", "GiftWrapTax": "tax", "LowValueGoodsTax-Principal": "tax",
    "LowValueGoodsTax-Shipping": "tax",
    "ShippingChargeback": "fba_fee", "GiftWrapChargeback": "fba_fee",
    "ReturnShipping": "refund", "Goodwill": "refund", "RestockingFee": "refund", "ExportCharge": "other_fee",
}
# Amazon fee types -> our categories. Anything else falls through to keyword rules, then other_fee.
FEE_CATEGORIES = {
    "Commission": "referral_fee", "ReferralFee": "referral_fee",  # ReferralFee: the Product Fees API's name
    "FBAFees": "fba_fee",
    "RefundCommission": "refund_admin_fee",
    "FBAPerUnitFulfillmentFee": "fba_fee", "FBAPerOrderFulfillmentFee": "fba_fee", "FBAWeightBasedFee": "fba_fee",
    "FBAPickAndPackFee": "fba_fee", "FBAWeightHandlingFee": "fba_fee", "FBAOrderHandlingFee": "fba_fee",
    "FBACustomerReturnPerUnitFee": "fba_fee", "FBACustomerReturnPerOrderFee": "fba_fee",
    "FBACustomerReturnWeightBasedFee": "fba_fee", "ShippingChargeback": "fba_fee", "GiftwrapChargeback": "fba_fee",
    "ShippingHB": "fba_fee",
    "VariableClosingFee": "variable_closing_fee", "FixedClosingFee": "variable_closing_fee",
    "DigitalServicesFee": "digital_services_fee", "DigitalServicesFeeFBA": "digital_services_fee",
    "DigitalServicesFeeMFN": "digital_services_fee",
    "FBAStorageFee": "storage_fee", "StorageRenewalBilling": "storage_fee",
    "FBALongTermStorageFee": "aged_inventory_fee", "AgedInventorySurcharge": "aged_inventory_fee",
    "FBAInboundTransportationFee": "inbound_placement_fee", "FBAInboundConvenienceFee": "inbound_placement_fee",
    "FBAInboundPlacementServiceFee": "inbound_placement_fee", "InboundPlacementServiceFee": "inbound_placement_fee",
    "FBAInboundDefectFee": "inbound_placement_fee",
    "FBALowInventoryLevelFee": "low_inventory_fee", "LowInventoryLevelFee": "low_inventory_fee",
    "FBARemovalFee": "removal_fee", "FBADisposalFee": "removal_fee", "FBALiquidationFee": "removal_fee",
    "Subscription": "subscription_fee", "SubscriptionFee": "subscription_fee",
}
KEYWORDS = (("storage", "storage_fee"), ("aged", "aged_inventory_fee"), ("lowinventory", "low_inventory_fee"),
            ("inbound", "inbound_placement_fee"), ("placement", "inbound_placement_fee"), ("removal", "removal_fee"),
            ("disposal", "removal_fee"), ("subscription", "subscription_fee"), ("advert", "advertising"),
            ("digitalservices", "digital_services_fee"), ("closing", "variable_closing_fee"),
            ("commission", "referral_fee"), ("fulfil", "fba_fee"), ("fba", "fba_fee"), ("tax", "tax"), ("vat", "tax"))


def fee_category(fee_type: str | None) -> str:
    """Our category for an Amazon fee type (FeeType, FeeReason or a service fee name)."""
    name = (fee_type or "").strip()
    if name in FEE_CATEGORIES:
        return FEE_CATEGORIES[name]
    plain = name.replace(" ", "").replace("_", "").replace("-", "").lower()
    for word, category in KEYWORDS:
        if word in plain:
            return category
    return "other_fee"


def charge_category(charge_type: str | None, refund: bool = False) -> str:
    """Our category for an item charge (Principal, Shipping, Tax…). In refunds every
    customer-facing charge counts as a refund (taxes stay taxes)."""
    name = (charge_type or "").strip()
    category = CHARGE_CATEGORIES.get(name) or ("tax" if "tax" in name.lower() or "vat" in name.lower() else "sales")
    if refund and category in ("sales", "shipping", "gift_wrap", "promotion", "refund"):
        return "refund"
    return category


# ---------------------------------------------------------------- parsing financial events


@dataclass
class Line:
    """One money line, before conversion to GBP and storing."""
    posted_at: datetime
    event_type: str
    category: str
    charge_type: str
    amount: Decimal
    currency: str
    marketplace: str | None = None
    order_id: str | None = None
    seller_sku: str | None = None
    quantity: int = 0


def _money(value: Any) -> tuple[Decimal, str] | None:
    """{"CurrencyCode": "GBP", "CurrencyAmount": -1.23} (or the camelCase of newer lists)."""
    if not isinstance(value, dict):
        return None
    currency = value.get("CurrencyCode") or value.get("currencyCode")
    amount = value.get("CurrencyAmount", value.get("currencyAmount", value.get("Amount", value.get("amount"))))
    if currency is None or amount is None:
        return None
    try:
        return Decimal(str(amount)), currency
    except InvalidOperation:
        return None


def _when(value: Any, default: datetime) -> datetime:
    if not value:
        return default
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return default
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _marketplace(name: Any, currency: str | None) -> str | None:
    found = MARKETPLACE_NAMES.get(str(name or "").strip().lower())
    return found or CURRENCY_MARKETPLACE.get(currency or "")


def parse_events(payload: dict[str, Any], default_posted: datetime) -> list[Line]:
    """All money lines in one listFinancialEvents page (its FinancialEvents object).
    `default_posted`: for events Amazon gives no posted date (service fees)."""
    lines: list[Line] = []

    def add(event_type, category, charge_type, money, when, market_name=None, order=None, sku=None, qty=0):
        parsed = _money(money)
        if parsed is None or parsed[0] == 0:
            return
        amount, currency = parsed
        lines.append(Line(when, event_type, category, str(charge_type or category), amount, currency,
                          _marketplace(market_name, currency), order, sku, qty))

    def order_events(kind: str, refund: bool):
        for event in payload.get(kind) or []:
            when = _when(event.get("PostedDate"), default_posted)
            market, order = event.get("MarketplaceName"), event.get("AmazonOrderId")
            items = event.get("ShipmentItemAdjustmentList" if refund else "ShipmentItemList") or \
                event.get("ShipmentItemList") or event.get("ShipmentItemAdjustmentList") or []
            for item in items:
                sku = item.get("SellerSKU")
                qty = int(item.get("QuantityShipped") or 0)
                for charge in item.get("ItemChargeAdjustmentList" if refund else "ItemChargeList") or []:
                    ctype = charge.get("ChargeType")
                    add(kind[:-4], charge_category(ctype, refund), ctype, charge.get("ChargeAmount"), when, market, order,
                        sku, qty if ctype == "Principal" else 0)
                for fee in item.get("ItemFeeAdjustmentList" if refund else "ItemFeeList") or []:
                    add(kind[:-4], fee_category(fee.get("FeeType")), fee.get("FeeType"), fee.get("FeeAmount"), when,
                        market, order, sku)
                for promo in item.get("PromotionAdjustmentList" if refund else "PromotionList") or []:
                    add(kind[:-4], "refund" if refund else "promotion", promo.get("PromotionType") or "Promotion",
                        promo.get("PromotionAmount"), when, market, order, sku)
                for withheld in item.get("ItemTaxWithheldList") or []:
                    for tax in withheld.get("TaxesWithheld") or []:
                        add(kind[:-4], "tax", tax.get("ChargeType"), tax.get("ChargeAmount"), when, market, order, sku)
            for fee in (event.get("ShipmentFeeList") or []) + (event.get("OrderFeeList") or []) + \
                    (event.get("ShipmentFeeAdjustmentList") or []) + (event.get("OrderFeeAdjustmentList") or []):
                add(kind[:-4], fee_category(fee.get("FeeType")), fee.get("FeeType"), fee.get("FeeAmount"), when, market, order)
            for charge in (event.get("OrderChargeList") or []) + (event.get("OrderChargeAdjustmentList") or []):
                ctype = charge.get("ChargeType")
                add(kind[:-4], charge_category(ctype, refund), ctype, charge.get("ChargeAmount"), when, market, order)

    order_events("ShipmentEventList", refund=False)
    for kind in ("RefundEventList", "GuaranteeClaimEventList", "ChargebackEventList"):
        order_events(kind, refund=True)

    for event in payload.get("ServiceFeeEventList") or []:
        # No posted date: the day being read. FeeReason / FeeDescription name the fee.
        for fee in event.get("FeeList") or []:
            name = fee.get("FeeType") or event.get("FeeReason") or event.get("FeeDescription")
            category = fee_category(name)
            if category == "other_fee" and event.get("FeeReason"):
                category = fee_category(event.get("FeeReason"))
            add("ServiceFeeEvent", category, name, fee.get("FeeAmount"), default_posted,
                None, event.get("AmazonOrderId"), event.get("SellerSKU"))

    for event in payload.get("AdjustmentEventList") or []:
        when = _when(event.get("PostedDate"), default_posted)
        kind = event.get("AdjustmentType") or "Adjustment"
        items = event.get("AdjustmentItemList") or []
        if items:
            for item in items:
                parsed = _money(item.get("TotalAmount"))
                category = "reimbursement" if parsed and parsed[0] > 0 else fee_category(kind)
                add("AdjustmentEvent", category, kind, item.get("TotalAmount"), when, None, None, item.get("SellerSKU"))
        else:
            parsed = _money(event.get("AdjustmentAmount"))
            category = "reimbursement" if parsed and parsed[0] > 0 else fee_category(kind)
            add("AdjustmentEvent", category, kind, event.get("AdjustmentAmount"), when)

    for event in payload.get("ProductAdsPaymentEventList") or []:
        # Sponsored Products invoices: the base is the ad cost; VAT on it is reclaimable.
        when = _when(event.get("postedDate") or event.get("PostedDate"), default_posted)
        kind = event.get("transactionType") or "ProductAds"
        add("ProductAdsPaymentEvent", "advertising", kind, event.get("baseValue"), when)
        add("ProductAdsPaymentEvent", "tax", f"{kind} VAT", event.get("taxValue"), when)

    for event in payload.get("RetrochargeEventList") or []:
        when = _when(event.get("PostedDate"), default_posted)
        for key in ("BaseTax", "ShippingTax"):
            add("RetrochargeEvent", "tax", key, event.get(key), when, event.get("MarketplaceName"), event.get("AmazonOrderId"))

    for kind in ("RemovalShipmentEventList", "RemovalShipmentAdjustmentEventList"):
        for event in payload.get(kind) or []:
            when = _when(event.get("PostedDate"), default_posted)
            for item in event.get("RemovalShipmentItemList") or event.get("RemovalShipmentItemAdjustmentList") or []:
                fee = _money(item.get("FeeAmount"))
                if fee:  # Amazon gives removal fees as a positive charge
                    add(kind[:-4], "removal_fee", "RemovalFee", {"CurrencyCode": fee[1], "CurrencyAmount": -abs(fee[0])}, when)
                add(kind[:-4], "reimbursement", "RemovalRevenue", item.get("Revenue") or item.get("RevenueAdjustment"), when)
                add(kind[:-4], "tax", "RemovalTax", item.get("TaxAmount"), when)

    for event in payload.get("FBALiquidationEventList") or []:
        when = _when(event.get("PostedDate"), default_posted)
        add("FBALiquidationEvent", "reimbursement", "LiquidationProceeds", event.get("LiquidationProceedsAmount"), when)
        add("FBALiquidationEvent", "removal_fee", "LiquidationFee", event.get("LiquidationFeeAmount"), when)

    for event in payload.get("SAFETReimbursementEventList") or []:
        when = _when(event.get("PostedDate"), default_posted)
        add("SAFETReimbursementEvent", "reimbursement", event.get("ReasonCode") or "SAFETReimbursement",
            event.get("ReimbursedAmount"), when)

    for event in payload.get("CouponPaymentEventList") or []:
        when = _when(event.get("PostedDate"), default_posted)
        fee, charge = event.get("FeeComponent") or {}, event.get("ChargeComponent") or {}
        add("CouponPaymentEvent", "promotion", charge.get("ChargeType") or "Coupon", charge.get("ChargeAmount"), when)
        add("CouponPaymentEvent", "other_fee", fee.get("FeeType") or "CouponFee", fee.get("FeeAmount"), when)

    for event in payload.get("SellerDealPaymentEventList") or []:
        when = _when(event.get("postedDate"), default_posted)
        add("SellerDealPaymentEvent", "other_fee", event.get("feeType") or "DealFee", event.get("feeAmount"), when)
        add("SellerDealPaymentEvent", "tax", "DealFeeTax", event.get("taxAmount"), when)

    for kind in ("ImagingServicesFeeEventList", "SellerReviewEnrollmentPaymentEventList", "AffordabilityExpenseEventList",
                 "ValueAddedServiceChargeEventList", "CapacityReservationBillingEventList"):
        for event in payload.get(kind) or []:
            when = _when(event.get("PostedDate") or event.get("postedDate"), default_posted)
            for fee in event.get("FeeList") or []:
                add(kind[:-4], fee_category(fee.get("FeeType")), fee.get("FeeType"), fee.get("FeeAmount"), when)
            for key in ("TotalAmount", "totalAmount", "TransactionAmount", "transactionAmount"):
                if event.get(key) and not event.get("FeeList"):
                    add(kind[:-4], fee_category(kind), kind[:-9], event.get(key), when)
                    break
    known = {"ShipmentEventList", "RefundEventList", "GuaranteeClaimEventList", "ChargebackEventList",
             "ServiceFeeEventList", "AdjustmentEventList", "ProductAdsPaymentEventList", "RetrochargeEventList",
             "RemovalShipmentEventList", "RemovalShipmentAdjustmentEventList", "FBALiquidationEventList",
             "SAFETReimbursementEventList", "CouponPaymentEventList", "SellerDealPaymentEventList",
             "ImagingServicesFeeEventList", "SellerReviewEnrollmentPaymentEventList", "AffordabilityExpenseEventList",
             "ValueAddedServiceChargeEventList", "CapacityReservationBillingEventList"}
    for kind, events in payload.items():
        if kind not in known and events:
            # Not mapped yet: it shows up as a reconciliation difference, never silently in the P&L.
            log.warning("Financial events of an unmapped kind skipped: %s (%s)", kind, len(events))
    return lines


# ---------------------------------------------------------------- reading the Finances API


def iter_day_events(day: date, fetch: Callable[[dict[str, Any]], Any] | None = None) -> Iterator[Line]:
    """Every money line Amazon posted on one day (UTC), following NextToken pages."""
    from app.services.amazon import MARKETPLACES, _credentials, with_backoff

    if fetch is None:
        from sp_api.api import Finances

        api = Finances(credentials=_credentials(), marketplace=MARKETPLACES[get_settings().marketplaces[0]])

        def fetch(params):
            return with_backoff(lambda: api.list_financial_events(**params))
    start = datetime.combine(day, time(0), tzinfo=UTC)
    end = min(start + timedelta(days=1), datetime.now(UTC) - timedelta(minutes=3))
    params: dict[str, Any] = {"PostedAfter": start.isoformat(), "PostedBefore": end.isoformat(), "MaxResultsPerPage": 100}
    default = start + timedelta(hours=12)
    while True:
        response = fetch(params)
        payload = getattr(response, "payload", response) or {}
        yield from parse_events(payload.get("FinancialEvents") or {}, default)
        token = payload.get("NextToken") or getattr(response, "next_token", None)
        if not token:
            break
        params = {"NextToken": token}


# ---------------------------------------------------------------- exchange rates


FX_URL = "https://api.frankfurter.app/{start}..{end}"


def fetch_rates(currency: str, start: date, end: date, get=requests.get) -> dict[date, Decimal]:
    """Daily ECB reference rates currency -> GBP (working days only)."""
    response = get(FX_URL.format(start=start.isoformat(), end=end.isoformat()), params={"from": currency, "to": "GBP"},
                   timeout=30)
    response.raise_for_status()
    rates = response.json().get("rates") or {}
    return {date.fromisoformat(day): Decimal(str(values["GBP"])) for day, values in rates.items() if "GBP" in values}


def rate_on(rates: dict[date, Decimal], day: date) -> tuple[Decimal, date]:
    """The rate for a day, or the latest working day before it (weekends and holidays). The
    date returned is the rate's own, so it's recorded with the converted amount."""
    for back in range(0, 10):
        candidate = day - timedelta(days=back)
        if candidate in rates:
            return rates[candidate], candidate
    raise LookupError(f"No exchange rate within 10 days before {day}")


def to_gbp(amount: Decimal, rate: Decimal) -> Decimal:
    return (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def local_date(when: datetime) -> date:
    return when.astimezone(ZoneInfo(get_settings().timezone)).date()


# ---------------------------------------------------------------- settlement reports

SETTLEMENT_REPORT = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"


@dataclass
class Settlement:
    settlement_id: str
    start_at: datetime
    end_at: datetime
    deposit_date: datetime | None
    total_amount: Decimal
    currency: str
    lines: list[dict[str, Any]]
    marketplace_name: str | None = None  # the most common marketplace-name of its lines (Amazon.co.uk, Amazon.fr, Amazon.de…)


def _settlement_time(value: str | None) -> datetime | None:
    """Settlement dates look like 2026-07-01 07:59:59 UTC, or 01.07.2026 07:59:59 UTC (EU)."""
    text = (value or "").replace(" UTC", "").replace("T", " ").replace("+00:00", "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _decimal(value: str | None) -> Decimal:
    """1234.56, 1,234.56, or the European 1.234,56 / 12,34 (French and German reports)."""
    text = (value or "").strip().replace(" ", "").replace(" ", "")
    if "," in text and ("." not in text or text.rfind(",") > text.rfind(".")):
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return Decimal(text or "0")
    except InvalidOperation:
        return Decimal("0")


def _label(value: str | None, limit: int) -> str | None:
    """A settlement field, trimmed, cut to its column's size: one unusually long label from Amazon
    must not lose the whole settlement."""
    value = (value or "").strip()
    return value[:limit] or None


def parse_settlement(text: str) -> Settlement | None:
    """A V2 settlement flat file: its first data row has the totals, the rest the lines."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter="\t")
    if reader.fieldnames is None:
        return None
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]
    header, lines, names = None, [], Counter()
    for row in reader:
        if header is None and (row.get("total-amount") or "").strip():
            header = row
            continue
        if not (row.get("amount") or "").strip():
            continue
        name = (row.get("marketplace-name") or "").strip()
        if name:
            names[name] += 1
        description = (row.get("amount-description") or "").strip()
        transaction = (row.get("transaction-type") or "").strip()
        posted = _settlement_time(row.get("posted-date-time") or row.get("posted-date"))
        lines.append({
            "transaction_type": _label(transaction, 255), "amount_type": _label(row.get("amount-type"), 255),
            "amount_description": _label(description, 255), "order_id": _label(row.get("order-id"), 40),
            "seller_sku": _label(row.get("sku"), 100), "posted_date": posted.date() if posted else None,
            "amount": _decimal(row.get("amount")),
            "is_reserve": "reserve" in (transaction + " " + description).lower(),
        })
    if header is None:
        return None
    start, end = _settlement_time(header.get("settlement-start-date")), _settlement_time(header.get("settlement-end-date"))
    if start is None or end is None:
        return None
    return Settlement(header["settlement-id"].strip(), start, end, _settlement_time(header.get("deposit-date")),
                      _decimal(header.get("total-amount")), (header.get("currency") or "").strip(), lines,
                      names.most_common(1)[0][0] if names else None)


def fetch_settlement_reports(since: datetime) -> Iterator[tuple[str, str]]:
    """(report id, text) for every settlement report Amazon created since `since`. Amazon makes
    these by itself every payout period; they're listed, never requested."""
    import gzip

    from sp_api.api import Reports

    from app.services.amazon import MARKETPLACES, _credentials, decode_report, with_backoff

    api = Reports(credentials=_credentials(), marketplace=MARKETPLACES[get_settings().marketplaces[0]])
    params: dict[str, Any] = {"reportTypes": [SETTLEMENT_REPORT], "createdSince": since.isoformat(), "pageSize": 100}
    while True:
        response = with_backoff(lambda: api.get_reports(**params), attempts=14, max_delay=65)
        payload = response.payload or {}
        for report in payload.get("reports") or []:
            if report.get("processingStatus") != "DONE" or not report.get("reportDocumentId"):
                continue
            # Report documents: a burst of 15, then about one a minute. Ninety days of settlements
            # (UK, France and other marketplaces) can be more: wait for the quota (up to ~10
            # minutes a document) rather than give up.
            document = with_backoff(lambda: api.get_report_document(report["reportDocumentId"]), attempts=14, max_delay=65).payload
            data = requests.get(document["url"], timeout=120).content
            if document.get("compressionAlgorithm") == "GZIP":
                data = gzip.decompress(data)
            yield report["reportId"], decode_report(data)
        token = payload.get("nextToken")
        if not token:
            break
        params = {"nextToken": token}


# ---------------------------------------------------------------- Product Fees API estimates


def parse_fee_estimate(payload: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal]:
    """(referral, FBA, other) fees, positive, from a getMyFeesEstimate result."""
    result = payload.get("FeesEstimateResult") or payload
    fees = ((result.get("FeesEstimate") or {}).get("FeeDetailList")) or []
    referral = fba = other = Decimal("0")
    for fee in fees:
        parsed = _money(fee.get("FinalFee") or fee.get("FeeAmount"))
        if not parsed:
            continue
        category = fee_category(fee.get("FeeType"))
        if category == "referral_fee":
            referral += parsed[0]
        elif category == "fba_fee":
            fba += parsed[0]
        else:
            other += parsed[0]
    return referral, fba, other


def fetch_fee_estimate(seller_sku: str, marketplace: str, price: Decimal, currency: str) -> tuple[Decimal, Decimal, Decimal]:
    from sp_api.api import ProductFees

    from app.services.amazon import MARKETPLACES, _credentials, with_backoff

    mp = MARKETPLACES[marketplace]
    api = ProductFees(credentials=_credentials(), marketplace=mp)
    response = with_backoff(lambda: api.get_product_fees_estimate_for_sku(
        seller_sku, price=float(price), currency=currency, is_fba=True, marketplace_id=mp.marketplace_id))
    return parse_fee_estimate(response.payload or {})
