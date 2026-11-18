"""eBay buyer privacy. Our production keyset is exempt from account deletion notifications because
we never keep eBay buyer data: these tests fail if a buyer's username, name, address, email or
phone ever reaches the database (and so backups) or the logs, or if an eBay table grows a column
nobody has reviewed. Also: the production keyset only in production, and eBay sales kept out of
forecasts and stock."""
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import String, Text, select

from app.config import get_settings
from app.ebay_models import EbayOrderLine, EbaySyncRun
from app.models import Base, DailySales, Sku
from app.services import ebay, ebay_privacy
from app.services.sales import daily_series, sales_rates

from .test_ebay import account, configured, map_listing, order_data, product  # noqa: F401

# Made-up buyer details: none of these strings may ever be stored or logged.
SECRETS = ("buyer_jane_99", "Jane Buyer-Secret", "7 Secret Lane", "Flat 9 Hidden House", "jane.secret@example.com",
           "07700 900999", "SW1A 9ZZ", "Leave with neighbour at no. 5", "GB-TAX-123456")


def full_order(order_id="O-PRIV", date=None):
    """A Fulfillment API order with every kind of buyer detail eBay can send."""
    address = {"addressLine1": "7 Secret Lane", "addressLine2": "Flat 9 Hidden House", "city": "London",
               "stateOrProvince": "Greater London", "postalCode": "SW1A 9ZZ", "countryCode": "GB"}
    data = order_data(id=order_id, date=date)
    data.update({
        "buyer": {"username": "buyer_jane_99", "taxAddress": address, "taxIdentifier": {"taxpayerId": "GB-TAX-123456"},
                  "buyerRegistrationAddress": {"fullName": "Jane Buyer-Secret", "contactAddress": address,
                                               "email": "jane.secret@example.com",
                                               "primaryPhone": {"phoneNumber": "07700 900999"}}},
        "fulfillmentStartInstructions": [{"shippingStep": {"shipTo": {
            "fullName": "Jane Buyer-Secret", "contactAddress": address, "email": "jane.secret@example.com",
            "primaryPhone": {"phoneNumber": "07700 900999"}}}}],
        "buyerCheckoutNotes": "Leave with neighbour at no. 5",
        "sellerId": "our-seller", "pricingSummary": {"total": {"value": "25.00", "currency": "GBP"}},
    })
    data["lineItems"][0].update(lineItemCost={"value": "24.50", "currency": "GBP"},
                                deliveryCost={"shippingCost": {"value": "0.00", "currency": "GBP"}},
                                lineItemFulfillmentInstructions={"shipByDate": "2026-10-20T00:00:00.000Z"})
    return data


def everything_stored(db) -> str:
    """Every text value in every table: what a backup would contain."""
    values = []
    for table in Base.metadata.sorted_tables:
        columns = [c for c in table.columns if isinstance(c.type, (String, Text))]
        if columns:
            for row in db.execute(select(*columns)).all():
                values.extend(str(v) for v in row if v is not None)
    return "\n".join(values)


def test_strip_order_keeps_only_the_whitelist():
    stripped = ebay_privacy.strip_order(full_order())
    assert set(stripped) <= set(ebay_privacy.ORDER_KEYS) | {"cancelStatus", "paymentSummary", "lineItems"}
    assert set(stripped["lineItems"][0]) <= set(ebay_privacy.LINE_KEYS) | {"lineItemCost", "refunds"}
    text = json.dumps(stripped)
    for secret in SECRETS:
        assert secret not in text, secret
    for field in ebay_privacy.BUYER_FIELDS:
        assert f'"{field}"' not in text, field
    assert stripped["lineItems"][0]["lineItemCost"] == {"value": "24.50", "currency": "GBP"}


def test_no_buyer_detail_reaches_the_database_or_the_logs(db, configured, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    a = account(db)
    p = product(db)
    map_listing(db, a, p)

    run = EbaySyncRun(account_id=a.id, kind="sales", status="queued")
    db.add(run)
    db.commit()
    # The real sync path: eBay's API returns full orders; Client.orders strips them.
    client = ebay.Client.__new__(ebay.Client)
    monkeypatch.setattr(client, "request", lambda *a, **k: type("R", (), {"json": lambda self: {
        "total": 1, "orders": [full_order("O-API")]}})(), raising=False)
    assert all("buyer" not in o for o in client.orders(datetime.now(UTC) - timedelta(days=3), datetime.now(UTC)))
    assert ebay.sync(db, run, client=client)
    ebay.import_order(db, a, full_order("O-DIRECT"))  # a caller passing a full order is stripped too
    db.commit()
    line = db.scalar(select(EbayOrderLine).limit(1))
    assert line.price == Decimal("24.50") and line.currency == "GBP" and line.quantity == 10
    stored = everything_stored(db)
    logged = caplog.text
    for secret in SECRETS:
        assert secret not in stored, f"{secret!r} was stored"
        assert secret not in logged, f"{secret!r} was logged"
    assert ebay_privacy.scan(db) == []


def test_ebay_tables_have_only_reviewed_columns():
    """A new eBay column must be added here on purpose, after checking it holds no buyer data."""
    reviewed = {
        "ebay_configuration": {"id", "credentials", "updated_at"},
        "ebay_accounts": {"id", "seller_id", "developer_key_hash", "seller_name", "display_name", "marketplace", "environment",
                          "status", "tokens", "token_expires", "scopes", "created_at", "updated_at", "listings_synced_at",
                          "sales_synced_at", "coverage_start", "coverage_end", "finances_through", "finances_synced_at",
                          "returns_synced_at"},  # our own seller account
        "ebay_listings": {"id", "account_id", "item_id", "sku", "title", "status", "marketplace", "created_at", "updated_at",
                          "synced_at", "image_url"},  # image_url: the listing's own gallery picture
        "ebay_listing_variations": {"id", "listing_id", "identity", "legacy_variation_id", "mapping_conflicts", "sku",
                                    "attributes", "active"},
        "ebay_product_mappings": {"id", "variation_id", "product_id", "status", "updated_by", "created_at", "updated_at"},
        "ebay_orders": {"id", "account_id", "order_id", "order_date", "status", "cancellation_status", "updated_at"},
        "ebay_order_lines": {"id", "order_id", "line_id", "marketplace", "variation_id", "quantity", "cancelled", "refunded",
                             "net", "price", "discount", "currency", "ambiguous", "evidence_signature", "reconciled_signature", "synced_at"},
        # Promoted Listings (Marketing API): campaign settings, eBay's report lines (eBay's IDs and
        # amounts: no buyer details exist in them), each month's read status, and the call log.
        "ebay_ad_campaigns": {"id", "account_id", "campaign_ref", "name", "funding_model", "status", "marketplace",
                              "bid_percentage", "daily_budget", "budget_currency", "start_date", "end_date", "fetched_at"},
        "ebay_ad_months": {"id", "account_id", "month", "status", "final", "fetched_at", "cps_source", "cps_total", "cpc_total",
                           "pending_tasks", "error"},
        "ebay_ad_spend": {"id", "account_id", "month", "funding_model", "campaign_ref", "listing_ref", "transaction_ref", "sale_type",
                          "ad_fee", "sale_amount", "quantity", "clicks", "impressions"},
        "ebay_api_calls": {"id", "api", "called_at"},
        # A price row's postage change (a product, a month, a price paid, a rate, who and when).
        "ebay_price_postage": {"id", "product_id", "month", "price", "rate_key", "created_by", "created_at"},
        # A saved Monthly report: the month, the costs and postage typed in, totals and who saved it.
        "ebay_saved_reports": {"id", "month", "vat", "data", "totals", "saved_by", "saved_at", "name", "snapshot"},
        # The Monthly report's choices for a month: product costs, postage per order size, and the log.
        "ebay_month_costs": {"id", "product_id", "month", "unit_cost_ex", "unit_cost_inc", "source", "created_by", "created_at"},
        "ebay_size_postage": {"id", "product_id", "month", "per_order", "rate_key", "created_by", "created_at"},
        "ebay_report_log": {"id", "month", "action", "detail", "created_by", "created_at"},
        "ebay_sync_runs": {"id", "account_id", "kind", "status", "started_at", "finished_at", "records", "error",
                           "checkpoint", "summary"},
        "ebay_identity_archives": {"id", "canonical_id", "snapshot", "created_at"},
        # eBay reports: fee amounts and eBay's own references (Finances API), our own settings.
        "ebay_line_fees": {"id", "account_id", "order_ref", "line_ref", "transaction_date", "final_value_fee", "ad_fee",
                           "currency", "fee_types", "fetched_at"},
        "ebay_ad_charges": {"id", "account_id", "transaction_ref", "charge_date", "amount", "currency", "fee_type", "item_id",
                            "fetched_at"},
        "ebay_finance_transactions": {"id", "account_id", "transaction_ref", "transaction_type", "fee_type", "status",
                                      "transaction_date", "amount", "selling_fees", "ad_fees", "fee_types", "currency", "fetched_at",
                                      "order_ref"},  # eBay's order ID, so a return's charges can be found
        # Returns (Post-Order API): eBay's references, the item, quantity, reason, state and refund only.
        "ebay_returns": {"id", "account_id", "return_ref", "order_ref", "item_ref", "transaction_ref", "variation_id", "quantity",
                         "reason", "return_type", "state", "status", "opened_at", "refund_amount", "currency", "synced_at",
                         "kind", "claim_amount"},  # item not received cases too: never the buyer
        "ebay_postage_rates": {"id", "rate_key", "carrier", "service", "parcel_size", "min_weight_kg", "max_weight_kg", "max_length_cm",
                               "max_width_cm", "max_height_cm", "price", "includes_vat", "active", "effective_from",
                               "created_by", "created_at"},
        "ebay_fee_settings": {"id", "fee_percent", "effective_from", "created_by", "created_at"},
        "ebay_product_postage": {"id", "product_id", "rate_key", "effective_from", "created_by", "created_at"},
        "ebay_product_costs": {"id", "product_id", "unit_cost_gbp", "effective_from", "created_by", "created_at"},
    }
    actual = {t.name: {c.name for c in t.columns} for t in Base.metadata.sorted_tables if t.name.startswith("ebay_")}
    assert actual == reviewed
    words = ("buyer", "username", "fullname", "full_name", "address", "email", "phone", "postcode", "postal", "ship_to")
    for table, columns in actual.items():
        for column in columns:
            assert not any(w in column.lower() for w in words), f"{table}.{column}"


def test_existing_buyer_details_are_found_and_removed(db, configured):
    a = account(db)
    run = EbaySyncRun(account_id=a.id, kind="sales", status="failed",
                      error="Order for jane.secret@example.com failed",
                      summary=json.dumps({"added": 1, "buyer": {"username": "buyer_jane_99"}}))
    db.add(run)
    db.commit()
    found = ebay_privacy.scan(db)
    assert {(t, c) for t, c, _ in found} == {("ebay_sync_runs", "error"), ("ebay_sync_runs", "summary")}
    ebay_privacy.scan(db, fix=True)
    db.expire_all()
    run = db.get(EbaySyncRun, run.id)
    assert "jane.secret" not in run.error and json.loads(run.summary) == {"added": 1}
    assert ebay_privacy.scan(db) == []


def test_production_keyset_is_allowed_on_dev(monkeypatch, configured):
    """eBay allows one production keyset: dev shares it (own RuName, token key, tokens; manual
    syncs only)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ebay_environment", "production")
    for env in ("prod", "dev"):
        monkeypatch.setattr(settings, "app_env", env)
        assert ebay.configuration() is settings


def test_ebay_sales_stay_out_of_forecasts_and_stock(db, configured):
    a = account(db)
    p = product(db)
    map_listing(db, a, p)
    a.coverage_start = datetime.now(UTC) - timedelta(days=740)
    a.coverage_end = a.sales_synced_at = datetime.now(UTC)
    ebay.import_order(db, a, order_data())
    db.commit()
    totals, _ = ebay.sales(db, [p.id], datetime.now(UTC).date(), [30])
    assert totals[p.id][30] == 10  # reported (Stock page, units sold)…
    # …but never in the daily sales behind forecasts, days left and reorder suggestions,
    # and no stock figure changes.
    assert db.scalar(select(DailySales).where(DailySales.channel == "ebay")) is None
    sku_ids = list(db.scalars(select(Sku.id).where(Sku.master_variant_id == p.id)))
    assert sku_ids
    today = datetime.now(UTC).date()
    assert all(r.per_day == 0 for r in sales_rates(db, sku_ids, today).values())
    assert sum(units for _, units in daily_series(db, sku_ids, today - timedelta(days=30), today)) == 0
