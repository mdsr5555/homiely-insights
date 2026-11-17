"""Amazon France alongside Amazon UK: its listings and sales synced (each kept under its own
marketplace), France listings linked to a master product on their own (and existing links that
belong to France moved, uncertain ones listed), the Units sold rows (Amazon UK, Amazon France,
eBay, TikTok Shop; "Not linked yet"), and the Returns tab (Amazon UK by default, Amazon France,
both; each return's detail and its SKU's return rate)."""
from datetime import date, timedelta
from decimal import Decimal
from html import unescape

from sqlalchemy import select

from datetime import UTC, datetime

from app.models import AmazonReturn, DailySales, InventorySnapshot, MarketplaceListing, ProductMappingHistory, Sku
from app.services import amazon, fr_links, returns
from app.services import catalogue as c
from app.services.sales import local_today, sales_by_channel, sales_totals
from worker import jobs

from .test_returns import FBA_REPORT, FBM_REPORT, TZ
from .test_simple_catalogue import link, product


def amazon_sku(db, code, asin="B0FR000001"):
    sku = Sku(seller_sku=code, asin=asin, title=code)
    db.add(sku)
    db.commit()
    return sku


def listing(db, sku, region):
    row = c.upsert_listing(db, dict(provider="amazon", region=region, seller_account=c.AMAZON_ACCOUNT,
                                    marketplace_sku=sku.seller_sku, listing_identifier=sku.asin, title=sku.title))
    row.source_sku = sku
    db.commit()
    return row


def sale(db, sku, marketplace, units, day=None):
    db.add(DailySales(sku_id=sku.id, master_variant_id=sku.master_variant_id, channel="amazon", marketplace=marketplace,
                      date=day or local_today(), units=units, orders=units, revenue=Decimal("0"), currency="GBP" if marketplace == "UK" else "EUR"))
    db.commit()


# ---------------------------------------------------------------- sync


def france_on(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "sales_marketplaces", "UK,FR")  # the default outside the tests


def test_listings_and_sales_are_synced_for_uk_and_france_each_under_its_own_marketplace(db, monkeypatch):
    france_on(monkeypatch)
    today = date(2026, 10, 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: today)
    asked = []
    monkeypatch.setattr(amazon, "fetch_report", lambda m, *a, **k: asked.append(m) or f"orders {m}")
    sales = {"UK": [amazon.DailySale("RUG-UK", "B0UK000001", date(2026, 10, 4), units=3, order_ids={"a", "b", "c"})],
             "FR": [amazon.DailySale("FBA-FRF-BLK-01-FR", "B0FR000001", date(2026, 10, 4), units=2, order_ids={"d", "e"})]}
    monkeypatch.setattr(amazon, "parse_orders", lambda text, m, tz: sales[m])
    assert jobs._sync_sales() == 2
    assert asked == ["UK", "FR"]
    rows = {(db.get(Sku, r.sku_id).seller_sku, r.marketplace): r.units for r in db.scalars(select(DailySales))}
    assert rows == {("RUG-UK", "UK"): 3, ("FBA-FRF-BLK-01-FR", "FR"): 2}
    # The France SKU is in the catalogue under Amazon France, ready to link.
    [fr] = db.scalars(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku == "FBA-FRF-BLK-01-FR")).all()
    assert fr.region == "FR" and fr.mapping_status == "unmapped"
    # Listings: both marketplaces read, each mirrored under its own marketplace.
    read = []
    monkeypatch.setattr(amazon, "fetch_listings_report", lambda m: read.append(m) or m)
    monkeypatch.setattr(amazon, "parse_listings", lambda m: [{"seller_sku": f"L-{m}", "asin": f"B0L{m}00001", "title": m, "status": "active",
                                                               "fulfillment_channel": "FBA"}])
    monkeypatch.setattr(jobs, "refresh_catalog", lambda only_unchecked: 0)
    jobs._sync_listings()
    assert read == ["UK", "FR"]
    regions = {l.marketplace_sku: l.region for l in db.scalars(select(MarketplaceListing).where(MarketplaceListing.marketplace_sku.like("L-%")))}
    assert regions == {"L-UK": "UK", "L-FR": "FR"}


def test_a_france_sync_failing_keeps_the_uk_sales(db, monkeypatch):
    france_on(monkeypatch)
    monkeypatch.setattr(jobs, "_local_today", lambda: date(2026, 10, 5))

    def fetch(m, *a, **k):
        if m == "FR":
            raise RuntimeError("FR down")
        return "uk"
    monkeypatch.setattr(amazon, "fetch_report", fetch)
    monkeypatch.setattr(amazon, "parse_orders", lambda text, m, tz: [amazon.DailySale("RUG-UK", "B0UK000001", date(2026, 10, 4), units=1, order_ids={"a"})])
    try:
        jobs._sync_sales()
    except RuntimeError as exc:
        assert "1 rows saved" in str(exc) and "FR" in str(exc)
    assert [r.marketplace for r in db.scalars(select(DailySales))] == ["UK"]


def test_the_fr_sync_command_reads_listings_and_france_sales(monkeypatch):
    from scripts import amazon_fr_sync
    calls = []
    monkeypatch.setattr(jobs, "_sync_listings", lambda: calls.append("listings") or 5)
    monkeypatch.setattr(jobs, "_local_today", lambda: date(2026, 10, 5))
    monkeypatch.setattr(jobs, "_sync_sales_range", lambda m, first, end: calls.append((m, first, end)) or 1)
    assert amazon_fr_sync.main(["--days", "45"], sleep=lambda s: None) == 0
    assert calls[0] == "listings" and [x[0] for x in calls[1:]] == ["FR", "FR"]  # 45 days: two 30-day reports
    assert calls[1][2] == date(2026, 10, 6) and calls[-1][1] == date(2026, 10, 5) - timedelta(days=44)


# ---------------------------------------------------------------- links


def test_france_listings_link_on_their_own_in_their_own_section(logged_in, db):
    p = product(db, "RUG-BLK")
    uk_sku, fr_sku = amazon_sku(db, "RUG-BLK", "B0UK000001"), amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001")
    link(db, uk_sku, p)
    fr = listing(db, fr_sku, "FR")
    page = unescape(logged_in.get(f"/catalogue/{p.id}").text)
    uk_box = page.split('data-connections="amazon-uk"')[1].split('data-connections=')[0]
    fr_box = page.split('data-connections="amazon-fr"')[1].split('data-connections=')[0]
    assert "Amazon UK" in uk_box and "RUG-BLK" in uk_box and "FBA-FRF-BLK-01-FR" not in uk_box
    assert "Amazon France" in fr_box and "Not Linked" in fr_box and "link?provider=amazon&region=FR" in fr_box
    assert 'data-connections="ebay"' in page
    # The France link page offers France's listings only; the UK's, the UK's.
    fr_page = logged_in.get(f"/catalogue/{p.id}/link?provider=amazon&region=FR").text
    assert "Link Amazon France" in fr_page and "FBA-FRF-BLK-01-FR" in fr_page and 'name="region" value="FR"' in fr_page
    assert "FBA-FRF-BLK-01-FR" not in logged_in.get(f"/catalogue/{p.id}/link?provider=amazon&region=UK").text
    api = logged_in.get("/catalogue/api/listings", params={"provider": "amazon", "unlinked": "true", "region": "FR"}).json()
    assert [l["marketplace_sku"] for l in api["listings"]] == ["FBA-FRF-BLK-01-FR"]
    # A UK listing can't be linked from the France page.
    other = listing(db, amazon_sku(db, "OTHER-UK", "B0UK000009"), "UK")
    response = logged_in.post(f"/catalogue/{p.id}/link", data={"provider": "amazon", "region": "FR", "listing_id": str(other.id)})
    assert response.status_code == 400 and "Choose a listing from the selected marketplace." in unescape(response.text)
    response = logged_in.post(f"/catalogue/{p.id}/link", data={"provider": "amazon", "region": "FR", "listing_id": str(fr.id)}, follow_redirects=False)
    assert response.status_code == 303, unescape(response.text)
    db.expire_all()
    assert db.get(MarketplaceListing, fr.id).variant_id == p.id and db.get(Sku, fr_sku.id).master_variant_id == p.id
    fr_box = unescape(logged_in.get(f"/catalogue/{p.id}").text).split('data-connections="amazon-fr"')[1].split('data-connections=')[0]
    assert "FBA-FRF-BLK-01-FR" in fr_box and "amazon.fr" in fr_box


def test_existing_links_that_belong_to_france_move_and_uncertain_ones_are_listed(db):
    p = product(db, "RUG-BLK")
    named = link(db, amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001"), p)  # a France SKU name, no UK evidence
    sold_in_france = link(db, amazon_sku(db, "RUG-SOLD", "B0FR000001"), p)
    sale(db, sold_in_france.source_sku, "FR", 3)
    both = link(db, amazon_sku(db, "RUG-BOTH", "B0FR000001"), p)
    sale(db, both.source_sku, "FR", 1)
    sale(db, both.source_sku, "UK", 1)
    twin = link(db, amazon_sku(db, "FBA-FR-TWIN", "B0FR000001"), p)
    listing(db, twin.source_sku, "FR")  # already recorded under Amazon France too
    plain = link(db, amazon_sku(db, "RUG-UK-ONLY", "B0FR000001"), p)
    sale(db, plain.source_sku, "UK", 2)
    report = fr_links.move(db.connection(), apply=False)  # a report first: nothing moves
    assert db.get(MarketplaceListing, named.id).region == "UK"
    assert len(report.moved) == 2 and len(report.uncertain) == 2
    report = fr_links.move(db.connection())
    db.commit()
    db.expire_all()
    regions = {l.marketplace_sku: l.region for l in db.scalars(select(MarketplaceListing).where(MarketplaceListing.variant_id == p.id))}
    assert regions == {"FBA-FRF-BLK-01-FR": "FR", "RUG-SOLD": "FR", "RUG-BOTH": "UK", "FBA-FR-TWIN": "UK", "RUG-UK-ONLY": "UK"}
    lines = report.lines()
    assert lines[0] == "Amazon France links: 2 moved under Amazon France, 2 uncertain (left as they are)."
    assert any("RUG-BOTH: France sales, stock or returns, but also UK sales" in line for line in lines)
    assert any("FBA-FR-TWIN: also recorded under Amazon France already" in line for line in lines)
    assert db.scalar(select(ProductMappingHistory).where(ProductMappingHistory.listing_id == named.id,
                                                         ProductMappingHistory.action == "listing_region_moved")) is not None


# ---------------------------------------------------------------- Units sold


def test_units_sold_rows_and_france_not_linked_yet(logged_in, db):
    p = product(db, "RUG-BLK")
    uk_sku = amazon_sku(db, "RUG-BLK", "B0UK000001")
    link(db, uk_sku, p)
    sale(db, uk_sku, "UK", 4)
    page = logged_in.get("/stock").text
    card = page.split('data-units-row="amazon"')[0].rsplit("<section", 1)[1] + page.split('data-units-row="amazon"')[1].split("</table>")[0]
    order = [chunk.split('"')[0] for chunk in page.split("data-units-row=\"")[1:5]]
    assert order == ["amazon", "amazon_fr", "ebay", "tiktok"]
    fr_row = page.split('data-units-row="amazon_fr"')[1].split("</tr>")[0]
    assert "Amazon France" in fr_row and "Not linked yet" in fr_row
    assert "Not configured yet" in page.split('data-units-row="tiktok"')[1].split("</tr>")[0]
    assert card
    # Linked to an Amazon France listing: its France units sold.
    fr_sku = amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001")
    link(db, fr_sku, p, region="FR")
    sale(db, db.get(Sku, fr_sku.id), "FR", 2)
    fr_row = logged_in.get("/stock").text.split('data-units-row="amazon_fr"')[1].split("</tr>")[0]
    assert "Not linked yet" not in fr_row and ">2<" in fr_row
    # France isn't in the UK figures, forecasts or reorder suggestions.
    today = local_today()
    assert sales_totals(db, [uk_sku.id, fr_sku.id], today)[fr_sku.id][7] == 0
    assert sales_by_channel(db, [fr_sku.id], today)[fr_sku.id]["amazon_fr"][7] == 2


def snapshot(db, sku, marketplace, available, inbound=0):
    db.add(InventorySnapshot(sku_id=sku.id, marketplace=marketplace, captured_at=datetime.now(UTC), fulfillable=available,
                             inbound_shipped=inbound))
    db.commit()


def test_stock_is_synced_for_uk_and_france(db, monkeypatch):
    france_on(monkeypatch)
    asked = []
    monkeypatch.setattr(amazon, "iter_inventory_summaries", lambda m: asked.append(m) or [])
    monkeypatch.setattr(jobs, "refresh_catalog", lambda only_unchecked: 0)
    monkeypatch.setattr(jobs, "prune_snapshots", lambda session, now: 0)  # Postgres SQL
    jobs._sync_inventory()
    assert asked == ["UK", "FR"]


def test_stock_cards_show_amazon_france_apart_only_when_linked(logged_in, db, monkeypatch):
    france_on(monkeypatch)
    p = product(db, "RUG-BLK")
    uk_sku = amazon_sku(db, "RUG-BLK", "B0UK000001")
    link(db, uk_sku, p)
    snapshot(db, uk_sku, "UK", 120, inbound=50)

    def card():
        page = unescape(logged_in.get("/stock").text)
        return page.split('data-stock-card="RUG-BLK"')[1].split("</section>")[0]

    def figures(html, block):
        return html.split(f'data-market-figures="{block}"')[1].split("<h3")[0] if f'data-market-figures="{block}"' in html else ""

    # Not linked to Amazon France: Amazon UK and our own stock only, no France zeros.
    html = card()
    assert ">Amazon UK<" in html and "Amazon France</h3>" not in html and 'data-market-figures="FR"' not in html
    assert "data-shared-block" in html and ">Our stock<" in html
    assert ">120<" in figures(html, "UK") and ">50<" in figures(html, "UK")
    # Linked, no France stock reported yet: its four boxes, at 0.
    fr_sku = amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001")
    link(db, fr_sku, p, region="FR")
    html = card()
    assert ">Amazon France<" in html and figures(html, "FR").count(">0<") == 4
    # France's own stock: its own block, never added to the UK's.
    snapshot(db, fr_sku, "FR", 18, inbound=6)
    html = card()
    assert ">18<" in figures(html, "FR") and ">6<" in figures(html, "FR")
    assert ">120<" in figures(html, "UK") and ">18<" not in figures(html, "UK")
    # Blocks in order: Amazon UK, Amazon France, then our stock (storage, transit, production).
    assert html.index('data-market-block="UK"') < html.index('data-market-block="FR"') < html.index("data-shared-block")


# ---------------------------------------------------------------- Returns


def test_returns_keep_the_order_id_centre_and_licence_plate_but_no_buyer_details():
    rows = returns.parse_fba_returns(FBA_REPORT, TZ)
    assert [(r.order_id, r.fulfillment_center, r.license_plate) for r in rows] == [
        ("203-1234567-1234567", "LTN1", "LPN123"), ("203-7654321-7654321", "LTN1", "LPN124")]
    [fbm] = returns.parse_fbm_returns(FBM_REPORT, TZ)
    assert fbm.order_id == "205-1112223-3334445" and "Jane Doe" not in str(vars(fbm)) and "1Z999" not in str(vars(fbm))


def test_returns_filter_uk_by_default_then_france_then_both(logged_in, db):
    today = local_today()
    uk_sku, fr_sku = amazon_sku(db, "RUG-UK", "B0UK000001"), amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001")
    sale(db, uk_sku, "UK", 10)
    sale(db, fr_sku, "FR", 4)
    db.add_all([AmazonReturn(marketplace="UK", channel="fba", return_date=today, sku_id=uk_sku.id, seller_sku="RUG-UK", quantity=1,
                             reason="DEFECTIVE", disposition="CUSTOMER_DAMAGED", status="Unit returned to inventory",
                             order_id="203-0000000-0000001", fulfillment_center="BHX4", license_plate="LPN900", comment="Torn"),
                AmazonReturn(marketplace="FR", channel="fba", return_date=today, sku_id=fr_sku.id, seller_sku="FBA-FRF-BLK-01-FR",
                             quantity=2, reason="UNWANTED_ITEM", disposition="SELLABLE", order_id="403-0000000-0000002",
                             fulfillment_center="ORY1", license_plate="LPN901")])
    db.commit()
    html = unescape(logged_in.get("/returns").text)
    market = html.split("data-market-filter")[1].split("</select>")[0]
    assert [o.split(">", 1)[1].split("<")[0] for o in market.split("<option")[1:]] == ["Amazon UK", "Amazon France", "Amazon UK + France"]
    assert 'value="UK" selected' in market  # the default
    # The summary cards follow the marketplace filter too (Amazon UK by default).
    assert 'data-returns-card="UK"' in html and 'data-returns-card="FR"' not in html
    both = logged_in.get("/returns", params={"market": "ALL"}).text
    assert 'data-returns-card="UK"' in both and 'data-returns-card="FR"' in both
    body = html.split('id="returns-body"')[1]
    assert "RUG-UK" in body and "FBA-FRF-BLK-01-FR" not in body
    row = body.split("data-return-row")[1]
    for text in ("203-0000000-0000001", "BHX4", "LPN900", "Defective", "Damaged by customer", "Unit returned to inventory", "Torn", "10.0%"):
        assert text in row, text  # 1 returned of 10 sold in the UK
    body = unescape(logged_in.get("/returns", params={"market": "FR"}).text).split('id="returns-body"')[1]
    assert "FBA-FRF-BLK-01-FR" in body and "RUG-UK" not in body and "50.0%" in body  # 2 of 4 French sales
    top = body.split('id="top-returned"')[1].split("</section>")[0]
    assert "FBA-FRF-BLK-01-FR" in top and "RUG-UK" not in top  # the most returned SKUs follow the filter
    body = unescape(logged_in.get("/returns", params={"market": "ALL"}).text).split('id="returns-body"')[1]
    assert "FBA-FRF-BLK-01-FR" in body and "RUG-UK" in body


# ---------------------------------------------------------------- Products -> Amazon products


def test_amazon_products_all_mapping_states_and_the_marketplace_filter(logged_in, db):
    p = product(db, "RUG-BLK")
    confirmed = link(db, amazon_sku(db, "RUG-BLK", "B0UK000001"), p)
    listing(db, amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0FR000001"), "FR")  # unmapped, France
    old = c.upsert_listing(db, dict(provider="amazon", region="UNKNOWN", seller_account=c.AMAZON_ACCOUNT,
                                    marketplace_sku="OLD-SKU", listing_identifier="B0OLD00001", title="Old"))
    db.commit()

    def shown(**params):
        html = logged_in.get("/catalogue", params={"view": "review", **params}).text
        return {code for code in ("RUG-BLK", "FBA-FRF-BLK-01-FR", "OLD-SKU") if f">{code} <" in html or f">{code}<" in html}

    # "All mapping states" is a value of its own ("all"): every listing, whatever its state.
    html = logged_in.get("/catalogue", params={"view": "review"}).text
    assert '<option value="all"' in html.split('name="mapping_status"')[1].split("</select>")[0]
    assert shown(mapping_status="all") == {"RUG-BLK", "FBA-FRF-BLK-01-FR", "OLD-SKU"}
    assert shown() == {"FBA-FRF-BLK-01-FR", "OLD-SKU"}  # the default: unmapped
    assert shown(mapping_status="confirmed") == {"RUG-BLK"}
    # Marketplace: Amazon UK / Amazon France / All Amazon (and the old ones without one).
    market = html.split('name="marketplace"')[1].split("</select>")[0]
    assert [o.split(">", 1)[1].split("<")[0] for o in market.split("<option")[1:]] == ["All Amazon", "Amazon UK", "Amazon France", "Marketplace unknown"]
    assert shown(mapping_status="all", marketplace="FR") == {"FBA-FRF-BLK-01-FR"}
    assert shown(mapping_status="all", marketplace="UK") == {"RUG-BLK"}
    assert shown(mapping_status="all", marketplace="UNKNOWN") == {"OLD-SKU"}
    assert confirmed.region == "UK" and old.region == "UNKNOWN"
    # Assigned by hand: Amazon France.
    assert "data-assign-region" in logged_in.get("/catalogue", params={"view": "review", "marketplace": "UNKNOWN", "mapping_status": "all"}).text
    logged_in.post(f"/catalogue/listings/{old.id}/region", data={"region": "FR"})
    db.expire_all()
    assert db.get(MarketplaceListing, old.id).region == "FR"
    assert shown(mapping_status="all", marketplace="FR") == {"FBA-FRF-BLK-01-FR", "OLD-SKU"}


def test_listings_without_a_marketplace_get_one_from_their_sales_or_are_listed(db):
    def unknown(code, asin):
        sku = amazon_sku(db, code, asin)
        row = c.upsert_listing(db, dict(provider="amazon", region="UNKNOWN", seller_account=c.AMAZON_ACCOUNT,
                                        marketplace_sku=code, listing_identifier=asin, title=code))
        row.source_sku = sku
        db.commit()
        return row, sku
    uk_row, uk_sku = unknown("SOLD-UK", "B0X0000001")
    sale(db, uk_sku, "UK", 2)
    fr_row, fr_sku = unknown("SOLD-FR", "B0X0000002")
    sale(db, fr_sku, "FR", 1)
    both_row, both_sku = unknown("SOLD-BOTH", "B0X0000003")
    sale(db, both_sku, "UK", 1)
    sale(db, both_sku, "FR", 1)
    none_row, _ = unknown("NEVER-SOLD", "B0X0000004")
    report = fr_links.resolve_unknown(db.connection(), apply=False)
    assert db.get(MarketplaceListing, uk_row.id).region == "UNKNOWN"  # a report first
    report = fr_links.resolve_unknown(db.connection())
    db.commit()
    db.expire_all()
    assert [db.get(MarketplaceListing, r.id).region for r in (uk_row, fr_row, both_row, none_row)] == ["UK", "FR", "UNKNOWN", "UNKNOWN"]
    lines = report.lines()
    assert lines[0].startswith("Amazon listings without a marketplace: 2 got their marketplace, 2 to assign by hand")
    assert any("SOLD-BOTH: sales, stock or returns in both" in l for l in lines) and any("NEVER-SOLD: no sales" in l for l in lines)


def test_frf_is_a_product_code_not_france_and_wrong_moves_go_back(db):
    assert fr_links.france_name("FBA-FRF-BLK-01-FR") and fr_links.france_name("RUG FR")
    for code in ("FBM-FRF-BLK-01-UK", "FRF-03-WG-MS-BK", "FBA-FRF-BLK-01-GB", "FRFRAME-1"):
        assert not fr_links.france_name(code), code
    p = product(db, "FRF-BLK-01-UK")
    uk = link(db, amazon_sku(db, "FBM-FRF-BLK-01-UK", "B0DXM68B7W"), p)
    assert fr_links.move(db.connection()).moved == []  # not France: stays under the UK
    # One moved by the old rule (by name, no France evidence) goes back; a real one stays.
    real = link(db, amazon_sku(db, "FBA-FRF-BLK-01-FR", "B0DXM68B7W"), p)
    for row in (uk, real):
        db.execute(select(MarketplaceListing).where(MarketplaceListing.id == row.id))
        row.region = "FR"
        db.add(ProductMappingHistory(variant_id=p.id, listing_id=row.id, action="listing_region_moved",
                                     previous='{"region": "UK"}', current='{"region": "FR"}', reason="old rule", user_name="Automatic"))
    db.commit()
    found = fr_links.undo_wrong_moves(db.connection())
    db.commit()
    db.expire_all()
    assert found == ["FBM-FRF-BLK-01-UK: back under UK"]
    assert db.get(MarketplaceListing, uk.id).region == "UK" and db.get(MarketplaceListing, real.id).region == "FR"
