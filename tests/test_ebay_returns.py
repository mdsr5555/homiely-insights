"""eBay returns (Returns -> eBay returns): the Post-Order sync keeps eBay's references, the item,
quantity, reason, state and refund, never the buyer (the privacy test extended to returns); the
tab's period, summary (returns opened, items returned, refunds, charges deducted), by product,
reasons and list."""
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from html import unescape

from sqlalchemy import select

from app.ebay_models import EbayFinanceTransaction, EbayReturn, EbaySyncRun
from app.services import ebay, ebay_privacy, ebay_returns
from app.services.sales import local_today

from .test_ebay import account, configured, cover  # noqa: F401  (configured: a fixture)
from .test_ebay_privacy import SECRETS, everything_stored
from .test_overview_ebay import linked_listing, sell
from .test_simple_catalogue import product


def member(return_id, order_id, item_id, quantity=1, reason="NOT_AS_DESCRIBED", refund="12.50", opened=None, state="CLOSED"):
    """A return as the Post-Order API sends it, with every kind of buyer detail."""
    opened = opened or datetime.now(UTC) - timedelta(days=1)
    address = {"addressLine1": "7 Secret Lane", "addressLine2": "Flat 9 Hidden House", "postalCode": "SW1A 9ZZ"}
    return {
        "returnId": return_id, "orderId": order_id, "buyerLoginName": "buyer_jane_99", "sellerLoginName": "our-seller",
        "currentType": "MONEY_BACK", "state": state, "status": "CLOSED",
        "creationInfo": {"item": {"itemId": item_id, "transactionId": "T1", "returnQuantity": quantity},
                         "type": "MONEY_BACK", "reason": reason, "reasonType": "SNAD",
                         "comments": {"content": "Jane Buyer-Secret here, 07700 900999, jane.secret@example.com"},
                         "creationDate": {"value": opened.isoformat().replace("+00:00", "Z")}},
        "sellerTotalRefund": {"actualRefundAmount": {"value": refund, "currency": "GBP"}} if refund else {},
        "buyerAddress": address, "returnAddress": {"name": "Jane Buyer-Secret", "address": address},
    }


class Pages:
    """A Client whose request() answers the return search with the given pages."""

    def __init__(self, *pages):
        self.pages, self.calls = list(pages), []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        members = self.pages.pop(0) if self.pages else []
        left = len(self.pages)
        return type("R", (), {"json": lambda _self: {"members": members, "total": len(members),
                                                     "paginationOutput": {"totalPages": 1 + left}}})()


def test_strip_return_keeps_only_the_whitelist():
    stripped = ebay_privacy.strip_return(member("R1", "O-1", "111"))
    text = json.dumps(stripped)
    for secret in SECRETS:
        assert secret not in text, secret
    assert "buyerLoginName" not in text and "comments" not in text and "Address" not in text
    assert stripped["creationInfo"]["item"] == {"itemId": "111", "transactionId": "T1", "returnQuantity": "1"}
    assert stripped["sellerTotalRefund"] == {"actualRefundAmount": {"value": "12.50", "currency": "GBP"}}


def test_the_returns_sync_stores_no_buyer_detail(db, configured, caplog):
    caplog.set_level(logging.DEBUG)
    a = account(db)
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()
    client = Pages([member("R1", "O-1", "111"), member("R2", "O-2", "222", quantity=2)])
    assert ebay.sync(db, run, client=client)
    method, path, kwargs = client.calls[0]
    assert (method, path, kwargs["auth_scheme"]) == ("GET", "/post-order/v2/return/search", "IAF")
    assert kwargs["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_GB" and "creation_date_range_from" in kwargs["params"]
    rows = db.scalars(select(EbayReturn).order_by(EbayReturn.return_ref)).all()
    assert [(r.return_ref, r.order_ref, r.item_ref, r.quantity, r.reason, r.refund_amount) for r in rows] == [
        ("R1", "O-1", "111", 1, "NOT_AS_DESCRIBED", Decimal("12.50")), ("R2", "O-2", "222", 2, "NOT_AS_DESCRIBED", Decimal("12.50"))]
    db.refresh(a)
    assert a.returns_synced_at is not None and not ebay_returns.due(db, a)
    stored, logged = everything_stored(db), caplog.text
    for secret in SECRETS:
        assert secret not in stored, f"{secret!r} was stored"
        assert secret not in logged, f"{secret!r} was logged"
    assert ebay_privacy.scan(db) == []
    # Synced again: brought up to date, not added twice.
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()
    assert ebay.sync(db, run, client=Pages([member("R1", "O-1", "111", refund="20.00")]))
    assert db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "R1")).refund_amount == Decimal("20.00")
    assert len(db.scalars(select(EbayReturn)).all()) == 2


def test_the_post_order_api_gets_the_token_as_iaf(db, configured, monkeypatch):
    a = account(db)
    sent = {}

    def fake(method, url, headers=None, **kwargs):
        sent.update(url=url, headers=headers)
        return type("R", (), {"status_code": 200, "headers": {}, "json": lambda self: {"members": []}})()
    monkeypatch.setattr(ebay.requests, "request", fake)
    list(ebay_returns.search(ebay.Client(db, a), datetime.now(UTC) - timedelta(days=1), datetime.now(UTC)))
    assert sent["url"].endswith("/post-order/v2/return/search") and sent["headers"]["Authorization"] == "IAF access-secret"


def test_the_ebay_returns_tab(logged_in, db, configured):
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR")
    linked_listing(db, a, "111", "RUG-GR", rug)
    sell(db, a, "111", "RUG-GR", 3, 5, 1)   # order O-111-1
    sell(db, a, "111", "RUG-GR", 1, 4, 2)   # order O-111-2
    db.commit()
    now = datetime.now(UTC)
    recent = datetime.combine(local_today(), datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    for m in (member("R1", "O-111-1", "111", quantity=2, opened=recent, refund="30.00"),
              member("R2", "O-111-2", "111", reason="NO_LONGER_NEED_ITEM", opened=recent, refund="10.00"),
              member("R3", "O-999-9", "999", reason="ARRIVED_DAMAGED", opened=recent, refund=None),
              member("R4", "O-111-1", "111", opened=now - timedelta(days=100), refund="5.00")):  # not this month
        ebay_returns.store(db, a, m)
    # What eBay took for the returned orders: a return label and a charge after the return opened;
    # a label before it (the original postage) and another order's label are left out.
    for ref, order, kind, amount, when in [("T1", "O-111-1", "SHIPPING_LABEL", "-3.20", recent + timedelta(minutes=5)),
                                           ("T2", "O-111-2", "NON_SALE_CHARGE", "-0.80", recent + timedelta(minutes=5)),
                                           ("T3", "O-111-1", "SHIPPING_LABEL", "-2.99", recent - timedelta(days=6)),
                                           ("T4", "O-555-5", "SHIPPING_LABEL", "-4.00", recent)]:
        db.add(EbayFinanceTransaction(account_id=a.id, transaction_ref=ref, transaction_type=kind, transaction_date=when,
                                      amount=Decimal(amount), order_ref=order))
    db.commit()
    html = logged_in.get("/returns", params={"tab": "ebay"}).text
    assert "data-coming-soon" not in html and 'value="this_month" selected' in html
    for label in ("This month", "Last month", "Last 30 days", "Last 3 months", "Last 6 months"):
        assert f">{label}</option>" in html

    def card(key):
        return html.split(f'data-ebay-summary="{key}"')[1].split("</dd>")[0].rsplit(">", 1)[1]
    # R4 opened 100 days ago, so its label T3 (6 days before R1) still isn't a return charge.
    assert (card("opened"), card("units"), card("refunds"), card("charges")) == ("3", "4", "£40.00", "£4.00")
    rug_row = html.split('data-ebay-product="RUG-GR"')[1].split("</li>")[0]
    assert ">2</strong> returns" in rug_row and ">3</strong> units" in rug_row and "£40.00" in rug_row
    assert "Mostly: Not as described" in rug_row and "/catalogue/" in rug_row
    assert 'data-ebay-product="Item 999"' in html
    reasons = html.split('id="ebay-reasons"')[1].split("</section>")[0]
    assert "Not as described" in reasons and "No longer needed" in reasons and "Arrived damaged" in reasons
    listed = html.split('id="ebay-returns-list"')[1]
    assert listed.count("data-ebay-return=") == 3 and "O-111-2" in listed and "Return R2" in listed and "Return R4" not in listed
    # Last 6 months takes in the older one.
    assert logged_in.get("/returns", params={"tab": "ebay", "period": "180"}).text.count("data-ebay-return=") == 4


def test_all_ebay_refunds_side_by_side_sections_and_the_list_search(logged_in, db, configured):
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR")
    linked_listing(db, a, "111", "RUG-GR", rug)
    sell(db, a, "111", "RUG-GR", 3, 5, 1)
    recent = datetime.combine(local_today(), datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    ebay_returns.store(db, a, member("R1", "O-111-1", "111", opened=recent, refund="12.00"))
    # Refunds eBay booked this month: one for the return, two without a return (a cancellation, a
    # partial refund), a failed one (left out) and one last month (left out).
    for ref, amount, status, when in [("T1", "-12.00", "", recent), ("T2", "-30.00", "", recent), ("T3", "-8.50", "", recent),
                                      ("T4", "-99.00", "FAILED", recent), ("T5", "-40.00", "", recent - timedelta(days=40))]:
        db.add(EbayFinanceTransaction(account_id=a.id, transaction_ref=ref, transaction_type="REFUND", transaction_date=when,
                                      amount=Decimal(amount), status=status))
    db.commit()
    html = logged_in.get("/returns", params={"tab": "ebay"}).text
    card = lambda key: html.split(f'data-ebay-summary="{key}"')[1].split("</div>")[0]  # noqa: E731
    assert "Refunds on returns" in card("refunds") and "£12.00" in card("refunds")
    assert "All eBay refunds" in card("all_refunds") and "£50.50" in card("all_refunds") and "data-refunds-note" in html
    # By product and Reasons side by side on a wide screen; the list below, with its search.
    assert 'class="min-w-0" id="ebay-by-product"' in html and "lg:col-span-2" not in html.split('id="ebay-by-product"')[0][-120:]
    assert html.index('id="ebay-by-product"') < html.index('id="ebay-reasons"') < html.index('id="ebay-returns-list"')
    row = html.split('data-ebay-return="R1"')[1].split(">")[0]
    assert "o-111-1" in row and "r1" in row and "rug-gr" in row and "not as described" in row  # what the search looks in
    assert "data-returns-search" in html and "data-returns-none" in html


def inquiry(inquiry_id, item_id, transaction_id, claim="19.99", opened=None, status="CLOSED"):
    """An item not received case as the Post-Order API sends it, buyer included."""
    opened = opened or datetime.now(UTC) - timedelta(days=1)
    return {"inquiryId": inquiry_id, "itemId": item_id, "transactionId": transaction_id, "buyer": "buyer_jane_99",
            "seller": "our-seller", "inquiryStatusEnum": status, "claimAmount": {"value": claim, "currency": "GBP"},
            "creationDate": {"formattedValue": "x", "value": opened.isoformat().replace("+00:00", "Z")},
            "respondByDate": {"value": opened.isoformat().replace("+00:00", "Z")}}


class Api:
    """A Client whose request() answers each Post-Order search with its own items (once each, the
    first window): returns, item not received cases, escalated cases, cancellations (by role)."""

    def __init__(self, returns=(), inquiries=(), cases=(), cancels=None, refuse=()):
        self.items = {"return": list(returns), "inquiry": list(inquiries), "casemanagement": list(cases)}
        self.cancels = dict(cancels or {})
        self.refuse, self.calls = set(refuse), []

    def request(self, method, path, **kwargs):
        self.calls.append((path, kwargs.get("params", {})))
        name = path.split("/")[3]  # return, inquiry, casemanagement, cancellation
        if name in self.refuse:
            raise ebay.EbayError("Missing permission: sell.fulfillment")
        if name == "cancellation":
            found = self.cancels.pop(kwargs["params"]["role"], [])
            return type("R", (), {"json": lambda _self: {"cancellations": found, "total": len(found)}})()
        found, self.items[name] = self.items[name], []
        return type("R", (), {"json": lambda _self: {"members": found, "paginationOutput": {"totalPages": 1}}})()


def case(case_id, item_id, transaction_id, claim="19.99", opened=None, status="CLOSED"):
    opened = opened or datetime.now(UTC) - timedelta(days=1)
    return {"caseId": case_id, "itemId": item_id, "transactionId": transaction_id, "buyer": "buyer_jane_99", "seller": "our-seller",
            "caseStatusEnum": status, "claimAmount": {"value": claim, "currency": "GBP"},
            "creationDate": {"value": opened.isoformat().replace("+00:00", "Z")}}


def cancellation(cancel_id, order_id, requestor, reason, refund="15.00", opened=None, status="CANCEL_CLOSED_WITH_REFUND"):
    opened = opened or datetime.now(UTC) - timedelta(days=1)
    return {"cancelId": cancel_id, "legacyOrderId": order_id, "requestorType": requestor, "cancelReason": reason,
            "cancelState": "CLOSED", "cancelStatus": status, "buyerLoginName": "buyer_jane_99", "sellerLoginName": "our-seller",
            "requestRefundAmount": {"value": refund, "currency": "GBP"}, "marketplaceId": "EBAY_GB",
            "cancelRequestDate": {"value": opened.isoformat().replace("+00:00", "Z")}}


def test_item_not_received_cases_escalated_cases_and_cancellations(logged_in, db, configured, caplog):
    caplog.set_level(logging.DEBUG)
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR")
    linked_listing(db, a, "111", "RUG-GR", rug)
    for n in range(1, 6):
        sell(db, a, "111", "RUG-GR", 1, 5, n)  # orders O-111-1 … O-111-5, lines L-111-n
    recent = datetime.combine(local_today(), datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()
    api = Api(returns=[member("R1", "O-111-1", "111", opened=recent, refund="12.00")],
              inquiries=[inquiry("5001", "111", "L-111-2", opened=recent)],
              cases=[case("7001", "111", "L-111-3", opened=recent),     # an item not received case escalated
                     case("7002", "111", "L-111-2", opened=recent),     # the inquiry above, escalated: counted once
                     case("7003", "111", "T1", opened=recent)],         # return R1 (item 111, transaction T1) escalated: left out
              cancels={"SELLER": [cancellation("C1", "O-111-4", "SELLER", "OUT_OF_STOCK_OR_CANNOT_FULFILL", opened=recent)],
                       "BUYER": [cancellation("C2", "O-111-5", "BUYER", "ORDER_MISTAKE", refund="9.00", opened=recent),
                                 cancellation("C3", "O-111-5", "BUYER", "ORDER_MISTAKE", opened=recent, status="CANCEL_REJECTED")]})
    assert ebay.sync(db, run, client=api)
    paths = [path for path, _ in api.calls[:5]]
    assert paths == ["/post-order/v2/return/search", "/post-order/v2/inquiry/search", "/post-order/v2/casemanagement/search",
                     "/post-order/v2/cancellation/search", "/post-order/v2/cancellation/search"]
    assert [params.get("role") for _, params in api.calls[3:5]] == ["SELLER", "BUYER"]  # both, not just the seller's
    assert "case_creation_date_range_from" in api.calls[2][1]
    db.refresh(run)
    summary = json.loads(run.summary)
    assert (summary["returns"], summary["item not received cases"], summary["escalated cases"], summary["cancellations"]) == (1, 1, 3, 3)
    stored, logged = everything_stored(db), caplog.text
    assert "buyer_jane_99" not in stored and "buyer_jane_99" not in logged and "our-seller" not in stored
    cancel = db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "CXL-C1"))
    assert (cancel.kind, cancel.reason, cancel.return_type, cancel.refund_amount, cancel.order_ref) == (
        "cancel", "CANCELLED_BY_SELLER", "OUT_OF_STOCK_OR_CANNOT_FULFILL", Decimal("15.00"), "O-111-4")
    assert db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "CXL-C3")).refund_amount is None  # rejected: no refund
    # eBay's refunds in the month: the return, the two cases, the cancellations, and a partial refund.
    for ref, order, amount in [("T1", "O-111-1", "-12.00"), ("T2", "O-111-2", "-19.99"), ("T3", "O-111-3", "-19.99"),
                               ("T4", "O-111-4", "-15.00"), ("T5", "O-111-5", "-9.00"), ("T6", None, "-3.02")]:
        db.add(EbayFinanceTransaction(account_id=a.id, transaction_ref=ref, transaction_type="REFUND", transaction_date=recent,
                                      amount=Decimal(amount), order_ref=order))
    db.commit()
    data = ebay_returns.page_data(db, local_today(), "this_month")
    reasons = {r["label"]: (r["count"], r["refund"]) for r in data["reasons"]}
    assert reasons == {"Not as described": (1, Decimal("12.00")), "Item not received": (2, Decimal("39.98")),
                       "Cancelled by you": (1, Decimal("15.00")), "Cancelled at the buyer's request": (2, Decimal("9.00")),
                       "Other refunds": (None, Decimal("3.02"))}
    assert sum(r["refund"] for r in data["reasons"]) == data["all_refunds"] == Decimal("79.00")  # they add up
    assert data["opened"] == 1  # returns alone
    html = unescape(logged_in.get("/returns", params={"tab": "ebay"}).text)
    assert 'data-ebay-summary="cases"' not in html  # no item not received card at the top
    panel = html.split('id="ebay-reasons"')[1].split("</section>")[0]
    row = panel.split('data-reason="Item not received"')[1].split("</li>")[0]
    assert "· 2" in row and "£39.98" in row
    assert 'data-reason="Other refunds"' in panel and "They add up to All eBay refunds" in panel
    listed = html.split('id="ebay-returns-list"')[1]
    assert "Item not received case 5001" in listed and "Escalated case 7001" in listed and "Escalated case 7002" not in listed
    assert "Escalated case 7003" not in listed and "Cancellation C1" in listed and "Out of stock or cannot fulfill" in listed
    assert "cancellation" in listed.split('data-ebay-return="CXL-C1"')[1].split(">")[0]  # found by the search
    product_row = html.split('data-ebay-product="RUG-GR"')[1].split("</li>")[0]
    assert ">1</strong> return" in product_row and ">2</strong> not received" in product_row and ">3</strong> cancelled" in product_row


def test_a_refused_search_doesnt_stop_the_returns_or_the_others(db, configured):
    a = account(db)
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()
    api = Api(returns=[member("R1", "O-1", "111")], cancels={"SELLER": [cancellation("C1", "O-9", "SELLER", "ADDRESS_ISSUES")]},
              refuse={"inquiry", "casemanagement"})
    assert ebay.sync(db, run, client=api)
    db.refresh(run)
    summary = json.loads(run.summary)
    assert run.status == "success" and "Missing permission" in summary["item not received cases skipped"]
    assert "Missing permission" in summary["escalated cases skipped"] and summary["cancellations"] == 1
    assert db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "R1")) is not None
    assert sum(1 for path, _ in api.calls if "inquiry" in path) == 1  # asked once (a year is many windows), then not again


def test_a_cancellations_quantity_is_its_orders_and_order_numbers_link_to_ebay(logged_in, db, configured):
    from .test_ebay_reports import sale
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR")
    linked_listing(db, a, "111", "RUG-GR", rug)
    today = local_today()
    sale(db, a, "111", "RUG-GR", 8, "5.00", 1, day=today)  # order O-111-1: 8 units
    sale(db, a, "111", "RUG-GR", 3, "5.00", 2, day=today)  # order O-111-2: 3 units on line L-111-2
    recent = datetime.combine(today, datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    ebay_returns.store_cancellation(db, a, cancellation("C1", "O-111-1", "SELLER", "ADDRESS_ISSUES", opened=recent))
    ebay_returns.store_inquiry(db, a, inquiry("5001", "111", "L-111-2", opened=recent))
    ebay_returns.store(db, a, member("R1", "O-111-1", "111", quantity=2, opened=recent))
    db.commit()
    rows = {x["row"].return_ref: x["quantity"] for x in ebay_returns.page_data(db, today, "this_month")["rows"]}
    assert rows == {"CXL-C1": 8, "INR-5001": 3, "R1": 2}  # the whole order; the case's line; what the return says
    html = unescape(logged_in.get("/returns", params={"tab": "ebay"}).text)
    row = html.split('data-ebay-return="CXL-C1"')[1].split("</tr>")[0]
    assert "data-quantity>8<" in row
    assert 'href="https://www.ebay.co.uk/sh/ord/details?orderid=O-111-1" target="_blank" rel="noopener noreferrer"' in row
