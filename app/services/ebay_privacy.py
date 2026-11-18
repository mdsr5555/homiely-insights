"""eBay buyer privacy: what we may keep from an eBay order, and nothing else.

Our production keyset is exempt from eBay's account deletion notifications because we don't
persist eBay buyer data. So an order from the Fulfillment API is cut down to a whitelist the
moment it arrives (before it's imported, logged or stored): SKU, quantity, price, date, the
order and line references, the variation's specifics (e.g. Colour: Red), plus the status and refund amounts sales totals need,
and each line's discount (multi-buy or promotion: the discounted cost and the discount amounts only). The buyer
(username, name, addresses, email, phone, tax IDs), shipping instructions and checkout notes are
dropped. tests/test_ebay_privacy.py fails if any buyer field ever reaches the database or logs.
"""
import json
import re
from typing import Any

ORDER_KEYS = ("orderId", "legacyOrderId", "creationDate", "lastModifiedDate", "orderPaymentStatus",
              "orderFulfillmentStatus")
LINE_KEYS = ("lineItemId", "legacyItemId", "legacyVariationId", "sku", "quantity", "title", "listingMarketplaceId",
             "lineItemFulfillmentStatus")
AMOUNT_KEYS = ("value", "currency")
ASPECT_KEYS = ("name", "value")  # a variation's specifics (e.g. Colour: Red): which variation sold
REFUND_KEYS = ("refundDate", "refundStatus")
# Never kept anywhere (documentation, and the test's list of what to look for).
BUYER_FIELDS = ("buyer", "username", "fullName", "contactAddress", "email", "primaryPhone", "phoneNumber",
                "taxAddress", "buyerRegistrationAddress", "shipTo", "fulfillmentStartInstructions", "buyerCheckoutNotes",
                "addressLine1", "addressLine2", "postalCode", "city", "stateOrProvince", "companyName")


def _amount(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    return {k: str(value[k]) for k in AMOUNT_KEYS if k in value}


def _refunds(items: Any) -> list[dict]:
    kept = []
    for refund in items if isinstance(items, list) else []:
        if isinstance(refund, dict):
            entry = {k: str(refund[k]) for k in REFUND_KEYS if k in refund}
            if "amount" in refund:
                entry["amount"] = _amount(refund["amount"])
            kept.append(entry)
    return kept


def strip_order(order: dict) -> dict:
    """The parts of an eBay order we may keep (a new dict; the original isn't changed)."""
    kept: dict = {k: order[k] for k in ORDER_KEYS if k in order}
    cancel = order.get("cancelStatus")
    if isinstance(cancel, dict) and "cancelState" in cancel:
        kept["cancelStatus"] = {"cancelState": cancel["cancelState"]}
    summary = order.get("paymentSummary")
    if isinstance(summary, dict) and "refunds" in summary:
        kept["paymentSummary"] = {"refunds": _refunds(summary["refunds"])}
    lines = []
    for line in order.get("lineItems") or []:
        if not isinstance(line, dict):
            continue
        entry = {k: line[k] for k in LINE_KEYS if k in line}
        if "lineItemCost" in line:
            entry["lineItemCost"] = _amount(line["lineItemCost"])
        if "discountedLineItemCost" in line:  # after a multi-buy / promotion discount
            entry["discountedLineItemCost"] = _amount(line["discountedLineItemCost"])
        if isinstance(line.get("appliedPromotions"), list):  # the discount amounts only
            entry["appliedPromotions"] = [{"discountAmount": _amount(p.get("discountAmount"))}
                                          for p in line["appliedPromotions"] if isinstance(p, dict)]
        if "refunds" in line:
            entry["refunds"] = _refunds(line["refunds"])
        if isinstance(line.get("variationAspects"), list):
            entry["variationAspects"] = [{k: str(a[k]) for k in ASPECT_KEYS if k in a}
                                         for a in line["variationAspects"] if isinstance(a, dict)]
        lines.append(entry)
    if "lineItems" in order:
        kept["lineItems"] = lines
    return kept


# ---------------------------------------------------------------- checking stored data

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_KEYS = {k.lower() for k in BUYER_FIELDS}


def _clean_json(value: Any) -> tuple[Any, bool]:
    if isinstance(value, dict):
        changed, out = False, {}
        for key, item in value.items():
            if str(key).lower() in _KEYS:
                changed = True
                continue
            out[key], sub = _clean_json(item)
            changed |= sub
        return out, changed
    if isinstance(value, list):
        results = [_clean_json(v) for v in value]
        return [v for v, _ in results], any(c for _, c in results)
    if isinstance(value, str) and EMAIL.search(value):
        return EMAIL.sub("[removed]", value), True
    return value, False


def clean_text(text: str | None) -> tuple[str | None, bool]:
    """`text` without buyer details: buyer keys removed from JSON, email addresses replaced."""
    if not text:
        return text, False
    try:
        data = json.loads(text)
    except ValueError:
        return (EMAIL.sub("[removed]", text), True) if EMAIL.search(text) else (text, False)
    cleaned, changed = _clean_json(data)
    return (json.dumps(cleaned) if changed else text), changed


def scan(db, fix: bool = False) -> list[tuple[str, str, int]]:
    """Every eBay table's text columns checked for buyer details: (table, column, row id) found;
    with fix=True they're removed. The seller's own account (ebay_accounts) is ours, not a buyer's,
    and its tokens are encrypted, so it's left out."""
    from sqlalchemy import String, Text, select

    from app.models import Base

    found = []
    for table in Base.metadata.sorted_tables:
        if not table.name.startswith("ebay_") or table.name in ("ebay_accounts", "ebay_configuration", "ebay_configurations"):
            continue
        columns = [c for c in table.columns if isinstance(c.type, (String, Text))]
        if not columns or "id" not in table.c:
            continue
        for row in db.execute(select(table.c.id, *columns)).all():
            for column, value in zip(columns, row[1:]):
                cleaned, changed = clean_text(value)
                if changed:
                    found.append((table.name, column.name, row[0]))
                    if fix:
                        db.execute(table.update().where(table.c.id == row[0]).values({column.name: cleaned}))
    if fix:
        db.commit()
    return found


# A return request (Post-Order API): eBay's references, what came back, why, its state and the
# refund. Never the buyer's login name, the seller's, addresses, or the comments the buyer wrote.
RETURN_KEYS = ("returnId", "orderId", "currentType", "state", "status")
RETURN_CREATION_KEYS = ("reason", "reasonType", "type")
RETURN_ITEM_KEYS = ("itemId", "transactionId", "returnQuantity")


# An item not received case (Post-Order inquiries): its ids, the listing and transaction, its
# status, when it was opened and what the buyer claims. Never the buyer's or the seller's user ID.
INQUIRY_KEYS = ("inquiryId", "itemId", "transactionId", "inquiryStatusEnum")


def strip_inquiry(member: dict) -> dict:
    """The parts of an eBay item not received case we may keep (a new dict)."""
    kept: dict = {k: str(member[k]) for k in INQUIRY_KEYS if k in member and not isinstance(member[k], (dict, list))}
    when = member.get("creationDate")
    if isinstance(when, dict) and "value" in when:
        kept["creationDate"] = {"value": str(when["value"])}
    if isinstance(member.get("claimAmount"), dict):
        kept["claimAmount"] = _amount(member["claimAmount"])
    return kept


# An escalated case (Post-Order case management): its id, the listing and transaction, status,
# when it was opened and what the buyer claims. Never the buyer's or the seller's user ID.
CASE_KEYS = ("caseId", "itemId", "transactionId", "caseStatusEnum")
# A cancellation: its id, the order, who asked and why, its state and the refund asked for.
# Never the buyer's or seller's login name.
CANCEL_KEYS = ("cancelId", "legacyOrderId", "requestorType", "cancelReason", "cancelState", "cancelStatus")


def _dated(kept: dict, member: dict, field: str) -> None:
    when = member.get(field)
    if isinstance(when, dict) and "value" in when:
        kept[field] = {"value": str(when["value"])}


def strip_case(member: dict) -> dict:
    """The parts of an eBay case we may keep (a new dict)."""
    kept: dict = {k: str(member[k]) for k in CASE_KEYS if k in member and not isinstance(member[k], (dict, list))}
    _dated(kept, member, "creationDate")
    if isinstance(member.get("claimAmount"), dict):
        kept["claimAmount"] = _amount(member["claimAmount"])
    return kept


def strip_cancellation(member: dict) -> dict:
    """The parts of an eBay cancellation we may keep (a new dict)."""
    kept: dict = {k: str(member[k]) for k in CANCEL_KEYS if k in member and not isinstance(member[k], (dict, list))}
    _dated(kept, member, "cancelRequestDate")
    if isinstance(member.get("requestRefundAmount"), dict):
        kept["requestRefundAmount"] = _amount(member["requestRefundAmount"])
    return kept


def strip_return(member: dict) -> dict:
    """The parts of an eBay return we may keep (a new dict; the original isn't changed)."""
    kept: dict = {k: str(member[k]) for k in RETURN_KEYS if k in member and not isinstance(member[k], (dict, list))}
    creation = member.get("creationInfo")
    if isinstance(creation, dict):
        entry = {k: str(creation[k]) for k in RETURN_CREATION_KEYS if k in creation and not isinstance(creation[k], (dict, list))}
        item = creation.get("item")
        if isinstance(item, dict):
            entry["item"] = {k: str(item[k]) for k in RETURN_ITEM_KEYS if k in item and not isinstance(item[k], (dict, list))}
        when = creation.get("creationDate")
        if isinstance(when, dict) and "value" in when:
            entry["creationDate"] = {"value": str(when["value"])}
        kept["creationInfo"] = entry
    refund = member.get("sellerTotalRefund")
    if isinstance(refund, dict):
        kept["sellerTotalRefund"] = {k: _amount(refund[k]) for k in ("actualRefundAmount", "estimatedRefundAmount")
                                     if isinstance(refund.get(k), dict)}
    return kept
