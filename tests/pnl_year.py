"""A year of Amazon money data for performance tests of the Profit & Loss report: SKUs linked to
master products with costs, and every day's orders (price, shipping, VAT, fees, some refunds),
storage and ad charges, for Amazon UK and Amazon France. Deterministic (seeded)."""
import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import insert

from app.amazon_finance_models import AmazonFinancialEvent, AmazonFxRate
from app.models import CompanyProfile, ProductCost, ProductVariant, Sku


def year_of_data(db, today: date, skus: int = 150, orders_per_day: int = 60, days: int = 366) -> int:
    """Returns how many money lines were added."""
    rng = random.Random(7)
    if db.get(CompanyProfile, 1) is None:
        db.add(CompanyProfile(id=1, legal_name="Shopping Centre Limited"))
    variants, sku_rows = [], []
    for n in range(skus):
        v = ProductVariant(master_sku=f"PERF-{n:03d}", name=f"Performance product {n} with a fairly long name", status="active")
        variants.append(v)
    db.add_all(variants)
    db.flush()
    groups = []
    for n, v in enumerate(variants):
        for market in ("UK", "FR"):
            sku_rows.append(Sku(seller_sku=f"PERF-{n:03d}-{market}", asin=f"B0PERF{n:03d}{market}", title=v.name,
                                master_variant_id=v.id))
        db.add(ProductCost(variant_id=v.id, unit_cost_gbp=D(rng.randint(150, 900)) / 100, effective_from=today - timedelta(days=days)))
        groups.append(v)
    db.add_all(sku_rows)
    db.flush()
    by_market = {"UK": [s for s in sku_rows if s.seller_sku.endswith("UK")], "FR": [s for s in sku_rows if s.seller_sku.endswith("FR")]}
    for d in range(days + 30):
        db.add(AmazonFxRate(currency="EUR", date=today - timedelta(days=d), rate_to_gbp=D("0.85")))
    rows = []
    start = today - timedelta(days=days - 1)
    order = 0
    for d in range(days):
        day = start + timedelta(days=d)
        when = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        for market, currency, share in (("UK", "GBP", 0.75), ("FR", "EUR", 0.25)):
            fx = D("1") if currency == "GBP" else D("0.85")
            for _ in range(int(orders_per_day * share)):
                order += 1
                sku = rng.choice(by_market[market])
                qty = 1 if rng.random() < 0.85 else 2
                price = D(rng.randint(999, 3999)) / 100 * qty
                ref = f"{market}-{order}"

                def line(category, charge, amount, quantity=0, sku=sku, event="ShipmentEvent"):
                    amount = D(amount).quantize(D("0.01"))
                    rows.append(dict(posted_at=when, posted_date=day, marketplace=market, event_type=event, category=category,
                                     charge_type=charge, order_id=ref, seller_sku=sku.seller_sku, sku_id=sku.id,
                                     quantity=quantity, amount=amount, currency=currency, fx_rate=fx,
                                     amount_gbp=(amount * fx).quantize(D("0.01"))))
                line("sales", "Principal", price, qty)
                line("referral_fee", "Commission", -price * D("0.15"))
                line("fba_fee", "FBAPerUnitFulfillmentFee", -D("3.10") * qty)
                line("other_fee", "DigitalServicesFee", -price * D("0.002"))
                line("tax", "Tax", price * D("0.2"))  # the VAT, as its own line (Amazon's VAT Calculation Service)
                if market == "FR":
                    line("tax", "MarketplaceFacilitatorVAT-Principal", -price * D("0.2"))  # withheld: Amazon pays it
                if rng.random() < 0.04:
                    line("refund", "Principal", -price, -qty, event="RefundEvent")
                    line("referral_fee", "Commission", price * D("0.12"), event="RefundEvent")
        if day.day == 15:
            for market, currency in (("UK", "GBP"), ("FR", "EUR")):
                for s in by_market[market][:40]:
                    rows.append(dict(posted_at=when, posted_date=day, marketplace=market, event_type="ServiceFeeEvent",
                                     category="storage_fee", charge_type="FBAStorageFee", order_id=None, seller_sku=s.seller_sku,
                                     sku_id=s.id, quantity=0, amount=D("-1.25"), currency=currency, fx_rate=D("1"),
                                     amount_gbp=D("-1.25")))
        for market, currency in (("UK", "GBP"), ("FR", "EUR")):
            rows.append(dict(posted_at=when, posted_date=day, marketplace=market, event_type="ProductAdsPaymentEvent",
                             category="advertising", charge_type="Charge", order_id=None, seller_sku=None, sku_id=None, quantity=0,
                             amount=D("-18.40"), currency=currency, fx_rate=D("1"), amount_gbp=D("-18.40")))
    for i in range(0, len(rows), 5000):
        db.execute(insert(AmazonFinancialEvent), rows[i:i + 5000])
    db.commit()
    return len(rows)
