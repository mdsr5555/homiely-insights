"""Reports → Amazon reports → Ranking: Best Sellers Rank read daily from the Catalog Items API, its
history, the hints on why it moved, the page and its permission."""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from sqlalchemy import func, select

from app.amazon_ads_models import AmazonAdsDaily, AmazonAdsProfile
from app.amazon_rank_models import AmazonRank
from app.models import DailySales, InventorySnapshot, MarketplaceListing, MasterProduct, ProductVariant, Sku
from app.services import amazon, ranking
from worker import jobs

TODAY = date(2026, 12, 14)
UK = "A1F83G8C2ARO7P"


def item(asin, sub_rank, main_rank=5000, sub="Bread Proofing Baskets", market=UK):
    return {"asin": asin, "salesRanks": [{"marketplaceId": market,
            "classificationRanks": [{"classificationId": "1234", "title": sub, "link": "https://www.amazon.co.uk/gp/bestsellers/kitchen/1234",
                                     "rank": sub_rank}],
            "displayGroupRanks": [{"websiteDisplayGroup": "kitchen_display_on_website", "title": "Home & Kitchen",
                                   "link": "https://www.amazon.co.uk/gp/bestsellers/kitchen", "rank": main_rank}]}]}


def test_reading_amazons_ranks():
    rows = ranking.parse_ranks([item("B0OVAL0001", 12, 1234), item("B0FR000001", 3, market="A13V1IB3VIYZZH"), {"asin": "B0NONE0001"}], UK)
    assert [(r["asin"], r["main"], r["category"], r["rank"]) for r in rows] == [
        ("B0OVAL0001", False, "Bread Proofing Baskets", 12), ("B0OVAL0001", True, "Home & Kitchen", 1234)]
    assert rows[0]["category_id"] == "1234" and rows[0]["link"].endswith("/1234")


def shop(db):
    oval = Sku(seller_sku="AMZ-OVAL", asin="B0OVAL0001", title="Oval banneton", listing_status="active")
    round_ = Sku(seller_sku="AMZ-ROUND", asin="B0ROUND001", title="Round banneton", listing_status="active")
    parent = Sku(seller_sku="PARENT", asin="B0PARENT01", is_parent=True)
    db.add_all([oval, round_, parent])
    db.flush()
    db.add_all([
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k1", marketplace_sku="AMZ-ROUND",
                           listing_identifier="B0ROUND001", listing_status="Active"),
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k2", marketplace_sku="OLD",
                           listing_identifier="B0OLD00001", listing_status="Inactive"),
        MarketplaceListing(provider="amazon", region="UK", seller_account="main", listing_key="k3", marketplace_sku="PARENT",
                           listing_identifier="B0PARENT01", listing_status="Active"),
        DailySales(sku_id=oval.id, channel="amazon", marketplace="UK", date=TODAY - timedelta(days=3), units=2, orders=2,
                   revenue=D("25.98"), currency="GBP"),
    ])
    db.commit()
    return oval, round_


def test_which_asins_are_ranked(db):
    shop(db)
    # Sold lately or an active listing; not inactive listings or parents.
    assert ranking.asins_to_rank(db, "UK", TODAY) == ["B0OVAL0001", "B0ROUND001"]


def test_the_sync_reads_each_day_and_a_second_run_replaces_that_days(db, monkeypatch):
    shop(db)
    monkeypatch.setattr(jobs, "_local_today", lambda: TODAY)
    asked = []

    def fetch(asins, marketplace, included):
        asked.append((tuple(asins), marketplace, included))
        return [item(a, 12 if a == "B0OVAL0001" else 40) for a in asins]
    monkeypatch.setattr(amazon, "fetch_catalog_items", fetch)
    assert jobs._sync_rankings() == 4
    assert asked == [(("B0OVAL0001", "B0ROUND001"), "UK", "salesRanks")]
    assert jobs._sync_rankings() == 4  # the same day again: replaced, not added
    assert db.scalar(select(func.count()).select_from(AmazonRank)) == 4


def ranks(db, asin, by_days_ago, main=None):
    for back, rank in by_days_ago.items():
        db.add(AmazonRank(snapshot_date=TODAY - timedelta(days=back), marketplace="UK", asin=asin, main=False, category_id="1234",
                          category="Bread Proofing Baskets", link="https://www.amazon.co.uk/gp/bestsellers/kitchen/1234", rank=rank,
                          read_at=datetime.now(UTC)))
    if main:
        db.add(AmazonRank(snapshot_date=TODAY, marketplace="UK", asin=asin, main=True, category_id="kitchen_display_on_website",
                          category="Home & Kitchen", link="https://www.amazon.co.uk/gp/bestsellers/kitchen", rank=main,
                          read_at=datetime.now(UTC)))


def test_the_history_the_cards_and_the_hints(db):
    oval, round_ = shop(db)
    # Oval: #40 ten days ago, #12 now (the 20D reading is a day late: still counts); 1M never read.
    ranks(db, "B0OVAL0001", {0: 12, 10: 40, 21: 50, 5: 8}, main=1234)
    # Round: #10 ten days ago, #30 now: falling. It ran out of stock, ad spend was cut, price went up.
    ranks(db, "B0ROUND001", {0: 30, 10: 10})
    profile = AmazonAdsProfile(profile_id=1, country_code="UK", currency="GBP", marketplace="UK", selected=True)
    db.add(profile)
    db.flush()
    for back, cost in ((15, D("40")), (3, D("10"))):
        db.add(AmazonAdsDaily(profile_id=profile.id, ad_product="SP", date=TODAY - timedelta(days=back), seller_sku="AMZ-ROUND",
                              asin="B0ROUND001", cost=cost, currency="GBP"))
    for back, units, revenue in ((15, 10, D("100")), (3, 4, D("44"))):
        db.add(DailySales(sku_id=round_.id, channel="amazon", marketplace="UK", date=TODAY - timedelta(days=back), units=units,
                          orders=units, revenue=revenue, currency="GBP"))
    for back, stock in ((5, 0), (1, 6)):
        db.add(InventorySnapshot(sku_id=round_.id, marketplace="UK", captured_at=datetime.combine(TODAY - timedelta(days=back),
                                 datetime.min.time()), fulfillable=stock))
    db.commit()

    data = ranking.page_data(db, "UK", TODAY)
    p = {x.asin: x for x in data["products"]}
    assert [f.name for f in data["families"]] == ["Oval banneton", "Round banneton"]  # not in a family: each its own
    oval_p, round_p = p["B0OVAL0001"], p["B0ROUND001"]
    assert [x.asin for x in data["products"]] == ["B0OVAL0001", "B0ROUND001"]  # best rank first
    assert oval_p.rank == 12 and oval_p.main.rank == 1234 and oval_p.sub.category == "Bread Proofing Baskets"
    assert oval_p.history["10D"] == 40 and oval_p.history["20D"] == 50 and oval_p.history["1M"] is None
    assert oval_p.change("10D") == 28 and oval_p.moved == "up" and oval_p.best == 8 and oval_p.units_7d == 2
    assert oval_p.trend_points  # 4 readings in 30 days
    assert round_p.moved == "down" and round_p.change("10D") == -20
    texts = [h.text for h in round_p.hints]
    assert "Ran out of stock at Amazon in the last 10 days" in texts
    assert "Ad spend down 75% (£40.00 → £10.00)" in texts
    assert "Average price up 10% (£10.00 → £11.00)" in texts
    assert "Units sold down 60% (10 → 4)" in texts
    assert {h.tone for h in round_p.hints} == {"bad"}  # it's falling: each could be why
    k = data["kpis"]
    assert k["ranked"] == 2 and k["top"] == {10: 0, 100: 2} and (k["up"], k["down"]) == (1, 1)
    assert k["climber"].asin == "B0OVAL0001" and k["faller"].asin == "B0ROUND001"


def test_the_page_and_its_permission(logged_in, as_manager, db):
    page = logged_in.get("/reports/amazon/ranking").text
    assert "data-rank-empty" in page and "max-w-none" in page
    # The tab sits between Search & Brand and Returns & Quality.
    assert page.index('href="/reports/amazon/search-brand"') < page.index('href="/reports/amazon/ranking"') < page.index(
        'href="/reports/amazon/returns-quality"')
    shop(db)
    ranks(db, "B0OVAL0001", {0: 12, 10: 40}, main=1234)
    db.commit()
    page = logged_in.get("/reports/amazon/ranking").text
    assert "#12" in page and "Bread Proofing Baskets" in page and 'href="https://www.amazon.co.uk/gp/bestsellers/kitchen/1234"' in page
    assert "#1,234" in page and "Home &amp; Kitchen" in page and "10D ago" in page and "1Y ago" in page and "▲ 28" in page
    assert "data-rank-history-note" in page
    assert as_manager.get("/reports/amazon/ranking").status_code == 403  # admins by default, not inventory managers


def test_the_sync_is_on_the_schedule_and_has_a_button():
    from app.services import connected, manual_sync
    from worker import manual_jobs
    assert "sync_rankings" in jobs.JOBS and "sync_rankings" in manual_jobs._jobs()
    assert manual_sync.JOBS["sync_rankings"] == "Amazon rankings (Best Sellers Rank)" and "sync_rankings" in connected.SELLER_JOBS


def test_variations_of_one_product_are_one_family(logged_in, db):
    oval, round_ = shop(db)
    family = MasterProduct(name="Bread proofing baskets")
    db.add(family)
    db.flush()
    for sku, code in ((oval, "BPB-OVAL"), (round_, "BPB-ROUND")):
        variant = ProductVariant(master_sku=code, name=code, family_id=family.id)
        db.add(variant)
        db.flush()
        sku.master_variant_id = variant.id
    db.add(DailySales(sku_id=round_.id, channel="amazon", marketplace="UK", date=TODAY - timedelta(days=1), units=5, orders=5,
                      revenue=D("50"), currency="GBP"))
    ranks(db, "B0OVAL0001", {0: 9, 10: 12}, main=900)
    ranks(db, "B0ROUND001", {0: 11, 10: 12})
    db.commit()
    data = ranking.page_data(db, "UK", TODAY)
    [f] = data["families"]
    assert f.name == "Bread proofing baskets" and [m.asin for m in f.members] == ["B0OVAL0001", "B0ROUND001"]
    assert f.rank == 9 and f.history["10D"] == 12 and f.units_7d == 2 + 5  # the best variation's rank, everyone's units
    assert data["kpis"]["ranked"] == 1 and data["kpis"]["top"][10] == 1
    page = logged_in.get("/reports/amazon/ranking").text
    assert page.count("data-rank-family data-search") == 1 and "Bread proofing baskets" in page and "2 variations" in page
    assert page.count("hidden data-rank-variation") == 2 and "data-rank-toggle" in page  # collapsed (hidden) until opened
    assert "About the 30-day trend" in page


def test_a_change_is_coloured_only_when_it_could_explain_a_move():
    """Less ad spend isn't bad in itself: red only while the rank falls, green only while it climbs."""
    still = ranking.Product("B0STILL001", None, None, history={"10D": 10})
    still.sub = AmazonRank(rank=10)
    falling = ranking.Product("B0FALL0001", None, None, history={"10D": 10})
    falling.sub = AmazonRank(rank=30)
    assert (ranking._tone(still, "bad"), ranking._tone(still, "good")) == ("info", "info")
    assert (ranking._tone(falling, "bad"), ranking._tone(falling, "good")) == ("bad", "info")
