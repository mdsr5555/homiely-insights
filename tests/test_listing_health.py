"""Reports → Amazon reports → Listing Health: each listing read from the Listings Items API, its
checks and content score, "Fix first", the page and its permission."""
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_listing_models import AmazonListingHealth, AmazonTraffic
from app.models import DailySales, MarketplaceListing, Sku
from app.services import amazon, amazon_ads, listing_health
from worker import jobs

TODAY = date(2026, 12, 14)
UK = "A1F83G8C2ARO7P"


def payload(asin="B0OVAL0001", status=("BUYABLE", "DISCOVERABLE"), title="T" * 120, bullets=5, images=7, description=300,
            keywords=150, issues=()):
    attributes = {"item_name": [{"value": title}], "bullet_point": [{"value": f"Point {i}"} for i in range(bullets)],
                  "product_description": [{"value": "d" * description}] if description else [],
                  "generic_keyword": [{"value": "k" * keywords}] if keywords else [],
                  "main_product_image_locator": [{"media_location": "x"}]}
    for i in range(1, images):
        attributes[f"other_product_image_locator_{i}"] = [{"media_location": "x"}]
    attributes["swatch_product_image_locator"] = [{"media_location": "x"}]
    return {"sku": "X", "summaries": [{"marketplaceId": UK, "asin": asin, "status": list(status), "itemName": title}],
            "attributes": attributes, "issues": list(issues),
            "offers": [{"marketplaceId": UK, "offerType": "B2C", "price": {"amount": "12.99", "currencyCode": "GBP"}}]}


def test_reading_a_listing():
    row = listing_health.parse_item("AMZ-OVAL", payload(issues=[{"code": "90220", "message": "Missing colour", "severity": "WARNING",
                                                                 "attributeNames": ["color"]}]), UK)
    assert row["found"] and row["status"] == "BUYABLE,DISCOVERABLE" and row["images"] == 7 and row["bullets"] == 5
    assert (row["title_length"], row["description_length"], row["keywords_bytes"]) == (120, 300, 150)
    assert row["price"] == D("12.99") and (row["errors"], row["warnings"]) == (0, 1)
    assert json.loads(row["issues"])[0]["attributes"] == ["color"]
    missing = listing_health.parse_item("GONE", None, UK)
    assert not missing["found"] and missing["errors"] == 1


def shop(db):
    oval = Sku(seller_sku="AMZ-OVAL", asin="B0OVAL0001", title="Oval banneton", listing_status="active")
    round_ = Sku(seller_sku="AMZ-ROUND", asin="B0ROUND001", title="Round banneton", listing_status="active")
    lid = Sku(seller_sku="AMZ-LID", asin="B0LID00001", title="Lid", listing_status="active")
    db.add_all([oval, round_, lid, Sku(seller_sku="PARENT", asin="B0PARENT01", is_parent=True)])
    db.flush()
    db.add_all([
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k1", marketplace_sku="AMZ-ROUND",
                           listing_identifier="B0ROUND001", listing_status="Active"),
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k2", marketplace_sku="AMZ-LID",
                           listing_identifier="B0LID00001", listing_status="Active"),
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k3", marketplace_sku="OLD",
                           listing_identifier="B0OLD00001", listing_status="Inactive"),
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k4", marketplace_sku="PARENT",
                           listing_identifier="B0PARENT01", listing_status="Active"),
        DailySales(sku_id=oval.id, channel="amazon", marketplace="UK", date=TODAY - timedelta(days=3), units=9, orders=9,
                   revenue=D("116.91"), currency="GBP"),
    ])
    db.commit()
    return oval, round_, lid


def test_which_skus_are_checked(db):
    shop(db)
    assert listing_health.skus_to_check(db, "UK", TODAY) == ["AMZ-LID", "AMZ-OVAL", "AMZ-ROUND"]


def test_the_sync_needs_the_seller_id_and_replaces_the_days_rows(db, monkeypatch):
    shop(db)
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    monkeypatch.setattr(amazon_ads, "seller_id", lambda db, marketplace: None)
    try:
        jobs._sync_listing_health()
        raise AssertionError("should fail")
    except RuntimeError as exc:
        assert "seller ID" in str(exc)
    monkeypatch.setattr(amazon_ads, "seller_id", lambda db, marketplace: "A2SELLER")
    asked = []

    def fetch(seller, skus, marketplace):
        asked.append((seller, tuple(skus), marketplace))
        return {s: (payload() if s != "AMZ-LID" else None) for s in skus}
    monkeypatch.setattr(amazon, "fetch_listing_items", fetch)
    assert jobs._sync_listing_health() == 3
    assert jobs._sync_listing_health() == 3  # the same day again: replaced
    assert asked[0] == ("A2SELLER", ("AMZ-LID", "AMZ-OVAL", "AMZ-ROUND"), "UK")
    assert db.scalar(select(func.count()).select_from(AmazonListingHealth)) == 3


def snapshot(db, day, sku, **values):
    db.add(AmazonListingHealth(snapshot_date=day, marketplace="UK", read_at=datetime.now(UTC),
                               **listing_health.parse_item(sku, values.pop("raw", payload(**values)), UK)))


def checked(db):
    shop(db)
    week_ago = TODAY - timedelta(days=7)
    snapshot(db, week_ago, "AMZ-ROUND", asin="B0ROUND001")
    snapshot(db, TODAY, "AMZ-OVAL")  # healthy, but loses the Buy Box
    snapshot(db, TODAY, "AMZ-ROUND", asin="B0ROUND001", status=("DISCOVERABLE",),
             issues=[{"code": "18027", "message": "Image doesn't meet the requirements", "severity": "ERROR"}])
    snapshot(db, TODAY, "AMZ-LID", asin="B0LID00001", bullets=2, images=3, description=0, keywords=0)
    for back in range(5):
        db.add(AmazonTraffic(marketplace="UK", date=TODAY - timedelta(days=back + 1), asin="B0OVAL0001", sessions=20, page_views=20,
                             units=2, order_items=2, sales=D(26), buy_box_pct=D(60)))
        db.add(AmazonTraffic(marketplace="UK", date=TODAY - timedelta(days=back + 1), asin="B0LID00001", sessions=20, page_views=20,
                             units=0, order_items=0, sales=D(0), buy_box_pct=D(100)))
    db.commit()


def test_the_checks_the_cards_and_fix_first(db):
    checked(db)
    data = listing_health.page_data(db, "UK", TODAY)
    by_sku = {x.row.seller_sku: x for x in data["listings"]}
    assert by_sku["AMZ-OVAL"].score == 100 and by_sku["AMZ-OVAL"].state == "ok" and by_sku["AMZ-OVAL"].buy_box == D("60.0")
    assert by_sku["AMZ-ROUND"].state == "not_buyable" and by_sku["AMZ-ROUND"].was_buyable
    lid = by_sku["AMZ-LID"]
    assert lid.score == 25 + 10 + 11 and [ok for _, ok, _, _ in lid.checks] == [True, False, False, False, False]
    assert data["listings"][0].row.seller_sku == "AMZ-ROUND"  # the worst first
    k = data["kpis"]
    assert (k["listings"], k["buyable"], k["not_buyable"], k["errors"], k["buy_box_lost"], k["content_gaps"], k["newly_unbuyable"]) == (
        3, 2, 1, 1, 1, 1, 1)
    labels = [(prio, label, item.row.seller_sku) for prio, label, item, _, _ in data["fixes"]]
    assert labels[0] == (0, "Can't be bought", "AMZ-ROUND")
    why, todo = data["fixes"][0][3:]
    assert why.startswith("Amazon's error: Image doesn't meet the requirements") and "white background" in todo
    lid_steps = dict(listing_health.content_steps(lid))
    assert lid_steps["Images"].startswith("Add 4 images (has 3") and lid_steps["Bullet points"].startswith("Add 3 bullet points")
    assert "Search terms" in lid_steps and "Description" in lid_steps
    assert (2, "Buy Box lost", "AMZ-OVAL") in labels and (3, "Low conversion", "AMZ-LID") in labels
    assert (5, "Content 46/100", "AMZ-LID") in labels


def test_why_a_listing_cant_be_bought():
    def listing(stock=None, inbound=0, fba=True, price="12.99", issues=(), status=("DISCOVERABLE",)):
        raw = payload(status=status, issues=list(issues))
        if price is None:
            raw["offers"] = []
        row = AmazonListingHealth(**listing_health.parse_item("X", raw, UK))
        item = listing_health.Listing(row, fba=fba, stock=stock, inbound=inbound)
        item.issues = json.loads(row.issues)
        return listing_health.advice(item, None)[0]
    assert listing(stock=0, inbound=40)[2:] == ("Out of stock at Amazon (0 available; 40 on the way).",
                                                "It comes back by itself when the 40 inbound are received.")
    assert "Send stock" in listing(stock=0)[3]
    assert listing(stock=5, price=None)[2] == "The offer has no price, so it can't be bought."
    assert "quantity" in listing(fba=False)[3].lower()
    assert "Manage All Inventory" in listing(stock=5)[3]
    long_title = listing(issues=[{"code": "1", "severity": "ERROR", "message": "Provide an Item Name that is 75 characters or less",
                                  "attributeNames": ["item_name"]}])
    assert "Item name" in long_title[3] and "120 characters now" in long_title[3]
    assert listing(status=("BUYABLE", "DISCOVERABLE"), issues=[{"code": "2", "severity": "WARNING", "message": "Add colour",
                                                                  "attributeNames": ["color"]}])[1:] == (
        "1 warning", "Add colour", "Fill in or correct color in Edit listing (the field Amazon names).")


def test_the_page_and_its_permission(logged_in, as_manager, db):
    page = logged_in.get("/reports/amazon/listing-health").text
    assert "data-lh-empty" in page and "max-w-none" in page
    checked(db)
    page = logged_in.get("/reports/amazon/listing-health").text
    assert 'data-lh-kpi="Can&#39;t be bought"' in page and "Fix first" in page and "Image doesn&#39;t meet the requirements" in page
    assert page.count("data-lh-listing ") == 3 and "data-lh-newly" in page and "new this week" in page
    assert "data-fix-todo" in page and "Do:</span>" in page and "searchTerm=AMZ-ROUND" in page and "data-lh-says" in page
    assert 'data-lh-chip="content"' in page and "Content checks (46/100)" in page and "£12.99" in page
    assert as_manager.get("/reports/amazon/listing-health").status_code == 403


# ---------------------------------------------------------------- Suggest with Claude


class FakeUsage:
    input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 3000, 2000, 0, 0


class FakeClient:
    def __init__(self, suggestion):
        self.asked = []
        outer = self

        class Messages:
            def parse(self, **kwargs):
                outer.asked.append(kwargs)
                return type("R", (), {"parsed_output": suggestion, "stop_reason": "end_turn", "usage": FakeUsage()})()
        self.messages = Messages()


def suggestion(**changes):
    from app.services.listing_ai import ListingSuggestion
    values = dict(summary="Shorten the title, add images.", title="Homiely Oval Banneton 25cm", title_why="Shorter.",
                  bullets=["EVEN RISE: a", "EASY: b", "SIZE: c", "CARE: d", "IN THE BOX: e"],
                  search_terms="proofing basket " * 30, description=None, image_ideas=["In use"],
                  amazon_fixes=[], other=["Check the price"], missing_facts=["Exact diameter"])
    values.update(changes)
    return ListingSuggestion(**values)


def test_a_suggestion_reads_the_listing_asks_claude_and_keeps_its_cost(db):
    from app.amazon_listing_models import AmazonListingSuggestion
    from app.services import listing_ai
    checked(db)
    client = FakeClient(suggestion())
    raw = payload(asin="B0ROUND001", issues=[{"code": "1", "severity": "ERROR", "message": "Provide an Item Name that is 75 characters or less",
                                              "attributeNames": ["item_name"]}])
    row = listing_ai.suggest(db, "UK", "AMZ-ROUND", "Owner", TODAY, client=client, fetch=lambda: raw)
    sent = json.loads(client.asked[0]["messages"][0]["content"].split("\n\n", 1)[1])
    assert sent["title_limit"] == 75 and sent["language"] == "British English" and len(sent["bullet_points"]) == 5
    assert sent["amazon_messages"][0]["severity"] == "ERROR" and "images" in sent and "buyer" not in json.dumps(sent).lower()
    assert client.asked[0]["output_format"] is listing_ai.ListingSuggestion and client.asked[0]["model"] == "claude-opus-5-5"
    s = listing_ai.parsed(row)
    assert row.ok and row.cost_usd == D("0.052") and s["title_limit"] == 75 and not s["title_over"]
    assert s["search_terms_bytes"] <= 249 and "," not in s["search_terms"]  # cut to Amazon's limit, at a word
    assert listing_ai.latest(db, "UK", ["AMZ-ROUND"])["AMZ-ROUND"].id == row.id
    assert listing_ai.spent_this_month(db) == D("0.052")
    assert db.scalar(select(func.count()).select_from(AmazonListingSuggestion)) == 1


def test_no_suggestion_without_a_key_over_the_budget_or_for_a_missing_listing(db, monkeypatch):
    from app.services import listing_ai
    checked(db)
    for setup, words in ((lambda: monkeypatch.setattr(listing_ai, "configured", lambda: False), "No Anthropic API key"),
                         (lambda: (monkeypatch.setattr(listing_ai, "configured", lambda: True),
                                   monkeypatch.setattr(listing_ai, "budget", lambda: D("0.01"))), "budget")):
        setup()
        try:
            listing_ai.suggest(db, "UK", "AMZ-OVAL", "Owner", TODAY, fetch=lambda: payload())
            raise AssertionError("should refuse")
        except listing_ai.Unavailable as exc:
            assert words in str(exc)
    monkeypatch.setattr(listing_ai, "budget", lambda: D(10))
    try:
        listing_ai.suggest(db, "UK", "NOPE", "Owner", TODAY, client=FakeClient(suggestion()), fetch=lambda: payload())
        raise AssertionError("should refuse")
    except listing_ai.Unavailable as exc:
        assert "isn't in the latest" in str(exc)


def test_the_suggest_button_and_the_saved_suggestion(logged_in, as_manager, db, monkeypatch):
    from app.services import listing_ai
    checked(db)
    page = logged_in.get("/reports/amazon/listing-health").text
    assert "Off: no Anthropic API key" in page and "data-lh-suggest " not in page
    monkeypatch.setattr(listing_ai, "configured", lambda: True)
    monkeypatch.setattr(listing_ai, "_client", lambda: FakeClient(suggestion()))
    from app.services import amazon, amazon_ads
    monkeypatch.setattr(amazon_ads, "seller_id", lambda db, marketplace: "A2SELLER")
    monkeypatch.setattr(amazon, "fetch_listing_items", lambda seller, skus, marketplace: {s: payload() for s in skus})
    answer = logged_in.post("/reports/amazon/listing-health/suggest", data={"marketplace": "UK", "sku": "AMZ-OVAL"}).text
    assert "Homiely Oval Banneton 25cm" in answer and "EVEN RISE: a" in answer and "Exact diameter" in answer and "data-copy" in answer
    page = logged_in.get("/reports/amazon/listing-health").text
    assert "data-lh-suggest " in page and "Suggest again" in page and "Claude's suggestion" in page and "Homiely Oval Banneton 25cm" in page
    refused = logged_in.post("/reports/amazon/listing-health/suggest", data={"marketplace": "UK", "sku": "NOPE"}).text
    assert "data-suggestion-error" in refused
    assert as_manager.post("/reports/amazon/listing-health/suggest", data={"marketplace": "UK", "sku": "AMZ-OVAL"}).status_code == 403
