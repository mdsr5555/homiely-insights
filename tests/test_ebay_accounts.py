"""The same eBay seller connected twice (on dev: the connection copied from production, then a
new one instead of Reconnect): sales count once, the product page shows each listing once, the
two can be combined without losing a link or an order, and a second connection of the same
seller can't sync. Also: an Amazon listing recorded with and without a region shows once."""
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.ebay_models import EbayAccount, EbayListing, EbayOrder, EbaySyncRun, EbayVariation
from app.services import catalogue, ebay, ebay_accounts, ebay_links

from .test_ebay import account, configured, cover, order_data, product  # noqa: F401

ITEM = "376346832042"


def second(db):
    row = EbayAccount(seller_id=None, tokens=ebay.seal(dict(access_token="a", refresh_token="r")), token_expires=datetime.now(UTC) + timedelta(hours=2),
                      scopes=ebay.SCOPES)
    db.add(row)
    db.commit()
    return row


def listing(db, a, item=ITEM):
    _, (variation,) = ebay.upsert_listing(db, a, dict(item_id=item, title="Bread proofing basket", status="active", sku="BPB-4P-OO",
                                                      variations=[dict(sku="BPB-4P-OO", attributes={"Shape & Packs": ["2x oval"]})]))
    return variation


def sold(db, a, order_id, quantity, item=ITEM, days_ago=2):
    data = order_data(id=order_id, date=datetime.now(UTC) - timedelta(days=days_ago))
    data["lineItems"][0].update(legacyItemId=item, sku="BPB-4P-OO", quantity=quantity, lineItemId=f"L-{order_id}")
    ebay.import_order(db, a, data)


def twice(db):
    """Connection 1 (copied from production) and 2 (a new connection, same seller): the same
    listing and the same 18 units under each, linked on both."""
    old, new = account(db), second(db)
    cover(old)
    cover(new)
    new.sales_synced_at = datetime.now(UTC) + timedelta(minutes=1)  # the most recently synced
    p = product(db, "BPB-4P-OO")
    for a in (old, new):
        ebay_links.link(db, listing(db, a), p, None)
        for n, quantity in enumerate((10, 8)):
            sold(db, a, f"O-{n}", quantity)
    db.commit()
    return old, new, p


def test_an_order_under_two_connections_counts_once(db, configured, logged_in):
    old, new, p = twice(db)
    totals, _ = ebay.sales(db, [p.id], datetime.now(UTC).date(), [7, 30])
    assert totals[p.id] == {7: 18, 30: 18}  # not 36
    detail = logged_in.get(f"/catalogue/{p.id}").text
    assert detail.count("data-ebay-link=") == 1  # the same listing, shown once
    from scripts.ebay_sales_diagnostic import report
    out = "\n".join(report(db, "BPB-4P-OO"))
    assert "Stock shows: 7D 18" in out and "counted once" in out


def test_combining_moves_links_and_orders_and_loses_nothing(db, configured, logged_in):
    old, new, p = twice(db)
    other = product(db, "BPB-2P-R")
    # Only the old connection has this listing's link, and an older order.
    ebay_links.link(db, listing(db, old, "555"), other, None)
    sold(db, old, "O-OLD", 3, item="555", days_ago=200)
    db.commit()
    before = ebay.sales(db, [p.id, other.id], datetime.now(UTC).date(), [7, 365])[0]
    assert before == {p.id: {7: 18, 365: 18}, other.id: {7: 0, 365: 3}}

    dry = ebay_accounts.merge(db, old.id, new.id)
    db.commit()
    assert not dry.applied and len(dry.links_moved) == 1 and dry.links_already == 1 and dry.orders_moved == 1 and dry.orders_shared == 2
    db.expire_all()
    assert db.get(EbayAccount, old.id).status != "replaced"  # a dry run changes nothing
    assert db.scalar(select(func.count()).select_from(EbayOrder).where(EbayOrder.account_id == old.id)) == 3

    report = ebay_accounts.merge(db, old.id, new.id, apply=True)
    db.commit()
    assert report.applied and not report.conflicts and "BPB-2P-R" in report.links_moved[0]
    db.expire_all()
    assert db.get(EbayAccount, old.id).status == "replaced"
    assert ebay.sales(db, [p.id, other.id], datetime.now(UTC).date(), [7, 365])[0] == before  # nothing lost
    # The replaced connection is kept but not shown, synced or counted.
    assert db.scalar(select(func.count()).select_from(EbayListing).where(EbayListing.account_id == old.id)) == 2
    page = logged_in.get("/ebay?linked=&status=").text
    assert page.count(f">{ITEM}<") <= 1 and "Replaced (combined into another connection" in page
    assert ebay.unlinked(db, datetime.now(UTC).date())["listings"] == 0
    with pytest.raises(ebay_accounts.SameSellerError, match="already replaced"):
        ebay_accounts.merge(db, old.id, new.id)


def test_a_different_link_on_the_one_kept_is_a_conflict_not_overwritten(db, configured):
    old, new, p = twice(db)
    other = product(db, "BPB-2P-R")
    kept = db.scalar(select(EbayVariation).join(EbayListing).where(EbayListing.account_id == new.id))
    ebay_links.link(db, kept, other, None, "test: linked differently")
    db.commit()
    report = ebay_accounts.merge(db, old.id, new.id, apply=True)
    assert len(report.conflicts) == 1 and "BPB-2P-R" in report.conflicts[0]
    db.expire_all()
    assert db.get(EbayVariation, kept.id).mapping.product_id == other.id


def test_a_second_connection_of_the_same_seller_cant_sync(db, configured):
    old, new, p = twice(db)

    class Client:
        def orders(self, start, end, modified=False):
            return []

        def listings(self):
            yield dict(item_id=ITEM, title="Bread proofing basket", status="active", sku="BPB-4P-OO")

    for kind in ("sales", "listings"):
        run = EbaySyncRun(account_id=new.id, kind=kind)
        db.add(run)
        db.commit()
        assert not ebay.sync(db, run, Client())
        assert run.status == "failed" and "same eBay seller as" in run.error and "Reconnect on connection" in run.error
    from scripts.ebay_accounts import listing as accounts_list
    assert any(f"--merge {old.id} --into {new.id}" in line for line in accounts_list(db))


def test_setup_page_points_to_reconnect_first(db, configured, logged_in):
    account(db)
    page = logged_in.get("/ebay/setup").text
    assert "data-reconnect-first" in page
    assert re.search(r"<details[^>]*>\s*<summary[^>]*>Connect a different eBay seller", page)


def test_an_amazon_listing_with_and_without_a_region_shows_once(db, logged_in):
    p = product(db, "BPB-4P-OO")
    rows = []
    for region in ("UNKNOWN", "UK"):
        row = catalogue.upsert_listing(db, dict(provider="amazon", region=region, seller_account=catalogue.AMAZON_ACCOUNT,
                                                marketplace_sku="BPB-4P-OO", listing_identifier="B0FW5RKD9H"))
        catalogue.connect(db, row, p, None)
        rows.append(row)
    lone = catalogue.upsert_listing(db, dict(provider="amazon", region="UNKNOWN", seller_account=catalogue.AMAZON_ACCOUNT,
                                             marketplace_sku="BPB-4P-OO-OLD", listing_identifier="B0OLDOLDOL"))
    catalogue.connect(db, lone, p, None, "an older listing of this product")
    db.commit()
    detail = logged_in.get(f"/catalogue/{p.id}").text
    assert f'data-amazon-link="{rows[1].id}"' in detail and f'data-amazon-link="{rows[0].id}"' not in detail
    assert "data-amazon-older" in detail and "Amazon UK" in detail
    assert f'data-amazon-link="{lone.id}"' in detail and "Amazon, region unknown" in detail  # no twin: shown, honestly labelled
