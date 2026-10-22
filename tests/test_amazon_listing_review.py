"""Products -> Amazon products: a refused link says exactly what differs (field and both values),
shows it on that listing's card with the choice and reason kept, the filters (search,
marketplace, mapping state, fulfilment, page) stay after every action, and FBA / FBM filter."""
from urllib.parse import urlencode
from sqlalchemy import select
from app.models import MarketplaceListing, Sku
from app.services import catalogue as c


def product(db, code="BPB-2P-R", **extra):
    row = c.save_variant(db, dict(master_sku=code, name="Bread Proofing Basket - Round", status="active", show_in_stock="yes"), None)
    for k, v in extra.items():
        setattr(row, k, v)
    db.commit()
    return row


def listing(db, seller_sku, region="FR", fulfilment="FBA", **sku_values):
    sku = Sku(seller_sku=seller_sku, asin="B0FPGJBVCR", title="Panier à pain rond", fulfillment_channel=fulfilment, **sku_values)
    db.add(sku)
    db.flush()
    row = c.upsert_listing(db, dict(provider="amazon", region=region, seller_account=c.AMAZON_ACCOUNT, marketplace_sku=seller_sku,
                                    listing_identifier="B0FPGJBVCR", title=sku.title))
    row.source_sku = sku
    db.commit()
    return row


def test_warnings_name_the_field_and_both_values(db):
    p = product(db, colour="Natural", size="22.9cm", material="Rattan")
    row = listing(db, "BPB-2P-R - Fr", colour="Naturel", size="22,9 cm", material="rattan")
    warnings = c.mapping_warnings(db, row, p)
    # A decimal comma, spaces and case aren't differences; a French colour is, and says so.
    assert warnings == ['Colour: the Amazon listing says "Naturel", BPB-2P-R says "Natural".']
    try:
        c.connect(db, row, p, None)
    except c.CatalogueError as exc:
        assert str(exc) == warnings[0] + " If it's still the same product, write why in the reason box and confirm again."
    else:
        raise AssertionError("refused without a reason")
    db.rollback()
    assert c.connect(db, row, p, None, "Same basket, French listing")


def test_a_refused_link_shows_on_its_card_and_keeps_the_filters(logged_in, db):
    p = product(db, colour="Natural")
    row = listing(db, "BPB-2P-R - Fr", colour="Naturel")
    back = "/catalogue?" + urlencode(dict(view="review", q="BPB", marketplace="FR", mapping_status="unmapped", fulfillment="FBA", page=1))
    page = logged_in.get(back).text
    assert f'name="back" value="{back.replace("&", "&amp;")}"' in page

    sent = logged_in.post(f"/catalogue/listings/{row.id}/connect", data={"variant_id": p.id, "reason": "", "back": back}, follow_redirects=False)
    assert sent.status_code == 303 and sent.headers["location"] == f"{back}#listing-{row.id}"
    page = logged_in.get(back).text
    card = page.split(f'id="listing-{row.id}"')[1].split("</section>")[0]
    assert "data-listing-problem" in card and 'Colour: the Amazon listing says &#34;Naturel&#34;, BPB-2P-R says &#34;Natural&#34;.' in card
    assert f'<option value="{p.id}" selected>' in card
    assert 'value="BPB"' in page and '<option value="FR" selected>' in page and '<option value="FBA" selected>' in page
    assert "Product attributes differ" not in page
    # Only once: reloading the page clears it.
    assert "data-listing-problem" not in logged_in.get(back).text

    sent = logged_in.post(f"/catalogue/listings/{row.id}/connect", data={"variant_id": p.id, "reason": "Same basket, French listing", "back": back}, follow_redirects=False)
    assert sent.headers["location"] == back
    db.expire_all()
    assert db.get(MarketplaceListing, row.id).variant_id == p.id


def test_ignore_keeps_the_filters_and_a_foreign_back_address_is_refused(logged_in, db):
    row = listing(db, "BPB-2P-R - Fr")
    back = "/catalogue?" + urlencode(dict(view="review", q="Fr", marketplace="FR", mapping_status="all", fulfillment="all", page=1))
    sent = logged_in.post(f"/catalogue/listings/{row.id}/reject", data={"reason": "Old listing", "back": back}, follow_redirects=False)
    assert sent.headers["location"] == back
    other = listing(db, "OTHER - Fr")
    sent = logged_in.post(f"/catalogue/listings/{other.id}/reject", data={"reason": "Old", "back": "https://example.com/"}, follow_redirects=False)
    assert sent.headers["location"] == "/catalogue?view=review&mapping_status=all"


def test_fulfilment_filter(logged_in, db):
    listing(db, "FBA-ONE - Fr", fulfilment="FBA")
    listing(db, "FBM-ONE - Fr", fulfilment="FBM")
    uk = listing(db, "FBA-UK", region="UK", fulfilment="FBA")
    def shown(**filters):
        page = logged_in.get("/catalogue?" + urlencode(dict(view="review", mapping_status="all", **filters))).text
        return {s for s in ("FBA-ONE - Fr", "FBM-ONE - Fr", "FBA-UK") if f"{s} <span" in page}
    assert shown(marketplace="FR", fulfillment="FBA") == {"FBA-ONE - Fr"}
    assert shown(marketplace="FR", fulfillment="FBM") == {"FBM-ONE - Fr"}
    assert shown(marketplace="FR") == {"FBA-ONE - Fr", "FBM-ONE - Fr"}
    assert shown(marketplace="UK", fulfillment="FBA") == {"FBA-UK"}
    # The listing's own fulfilment wins over its Amazon SKU record's.
    uk.fulfillment = "FBM"
    db.commit()
    assert shown(marketplace="all", fulfillment="FBM") == {"FBM-ONE - Fr", "FBA-UK"}
    page = logged_in.get("/catalogue?view=review").text
    assert 'aria-label="Fulfilment"' in page and "FBA and FBM" in page
