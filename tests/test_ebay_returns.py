"""eBay returns (Returns -> eBay returns): the Post-Order sync keeps eBay's references, the item,
quantity, reason, state and refund, never the buyer (the privacy test extended to returns); the
tab's period, summary (returns opened, items returned, refunds, charges deducted), by product,
reasons and list."""
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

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


def test_item_not_received_cases_are_listed_with_the_returns(logged_in, db, configured, caplog):
    caplog.set_level(logging.DEBUG)
    a = account(db)
    cover(a)
    rug = product(db, "RUG-GR")
    linked_listing(db, a, "111", "RUG-GR", rug)
    sell(db, a, "111", "RUG-GR", 1, 5, 1)  # order O-111-1, line L-111-1
    recent = datetime.combine(local_today(), datetime.min.time(), tzinfo=UTC) + timedelta(hours=1)
    ebay_returns.store(db, a, member("R1", "O-111-1", "111", opened=recent, refund="12.00"))
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()
    # The returns sync asks for returns, then item not received cases, window by window.
    client = Pages([], [inquiry("5001", "111", "L-111-1", opened=recent)])
    assert ebay.sync(db, run, client=client)
    paths = [call[1] for call in client.calls]
    assert paths[:2] == ["/post-order/v2/return/search", "/post-order/v2/inquiry/search"]
    assert "inquiry_creation_date_range_from" in client.calls[1][2]["params"]
    case = db.scalar(select(EbayReturn).where(EbayReturn.kind == "inquiry"))
    assert (case.return_ref, case.order_ref, case.reason, case.claim_amount, case.refund_amount) == (
        "INR-5001", "O-111-1", "ITEM_NOT_RECEIVED", Decimal("19.99"), None)
    assert case.variation_id is not None  # matched to our order line by its transaction ID
    stored, logged = everything_stored(db), caplog.text
    assert "buyer_jane_99" not in stored and "buyer_jane_99" not in logged and "our-seller" not in stored
    # eBay's refund on that order is the case's refund.
    db.add(EbayFinanceTransaction(account_id=a.id, transaction_ref="T9", transaction_type="REFUND", transaction_date=recent,
                                  amount=Decimal("-19.99"), order_ref="O-111-1"))
    db.commit()
    html = logged_in.get("/returns", params={"tab": "ebay"}).text
    card = html.split('data-ebay-summary="cases"')[1].split("</div>")[0]
    assert "Item not received" in card and ">1<" in card and "£19.99 refunded" in card and "£19.99 claimed" in card
    assert html.split('data-ebay-summary="opened"')[1].split("</div>")[0].count(">1<") == 1  # returns alone
    row = html.split('data-ebay-return="INR-5001"')[1].split("</tr>")[0]
    assert "Item not received case 5001" in row and "£19.99" in row and "claimed £19.99" in row and "RUG-GR" in row
    assert "item not received" in html.split('data-ebay-return="INR-5001"')[1].split(">")[0]  # found by the search
    reasons = html.split('id="ebay-reasons"')[1].split("</section>")[0]
    assert "Item not received" in reasons


def test_a_refused_item_not_received_search_doesnt_stop_the_returns(db, configured):
    a = account(db)
    run = EbaySyncRun(account_id=a.id, kind="returns", status="queued")
    db.add(run)
    db.commit()

    asked = []

    class Refusing(Pages):
        def request(self, method, path, **kwargs):
            if "inquiry" in path:
                asked.append(path)
                raise ebay.EbayError("Missing permission: sell.fulfillment")
            return super().request(method, path, **kwargs)
    client = Refusing([member("R1", "O-1", "111")])
    assert ebay.sync(db, run, client=client)
    db.refresh(run)
    assert run.status == "success" and "Missing permission" in json.loads(run.summary)["item not received skipped"]
    assert db.scalar(select(EbayReturn).where(EbayReturn.return_ref == "R1")) is not None
    assert len(asked) == 1  # asked once (a year is many windows), then not again in this run
