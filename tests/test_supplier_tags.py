"""Supplier tags (goods suppliers only) and the supplier picker on the Move to production form."""
from sqlalchemy import select

from app.models import Activity, Supplier, SupplierTag
from app.services.supplier_tags import picker_options

from .test_orders import add_supplier, seed, start_order


def supplier(db, name):
    db.expire_all()
    return db.scalar(select(Supplier).where(Supplier.name == name))


def tag(db, name):
    return db.scalar(select(SupplierTag).where(SupplierTag.name == name))


def listed(html):
    """Supplier names shown in the list, in order (the filters and Manage tags are left out)."""
    rows = html.split('id="supplier-list"')[1].split('id="tags"')[0]
    shown = [n for n in ["Delhi Rugs", "Fast Freight", "Ningbo Bags"] if f">{n}</a>" in rows]
    return sorted(shown, key=lambda n: rows.index(f">{n}</a>"))


def three_suppliers(client):
    client.post("/suppliers/new", data={"type": "goods", "name": "Ningbo Bags", "tags": ["Rugs", "Bags"]})
    client.post("/suppliers/new", data={"type": "goods", "name": "Delhi Rugs", "tags": ["rugs ", "Cushions"]})
    client.post("/suppliers/new", data={"type": "forwarder", "name": "Fast Freight", "tags": ["Rugs"]})


def test_tags_are_shared_between_suppliers_and_matched_ignoring_case(as_manager, db):
    three_suppliers(as_manager)
    assert sorted(t.name for t in db.scalars(select(SupplierTag))) == ["Bags", "Cushions", "Rugs"]
    assert [t.name for t in supplier(db, "Ningbo Bags").tags] == ["Bags", "Rugs"]
    assert [t.name for t in supplier(db, "Delhi Rugs").tags] == ["Cushions", "Rugs"]
    assert supplier(db, "Fast Freight").tags == []  # forwarders don't have tags
    assert sorted(s.name for s in tag(db, "Rugs").suppliers) == ["Delhi Rugs", "Ningbo Bags"]

    html = as_manager.get("/suppliers").text
    assert html.count("data-supplier-tags") == 2 and 'id="tag-filter"' in html
    # The form offers the existing tags; forwarders hide the field.
    form = as_manager.get(f"/suppliers/{supplier(db, 'Ningbo Bags').id}/edit").text
    assert 'id="tags-field"' in form and 'name="tags" value="Rugs"' in form


def test_tag_filter_matches_any_chosen_tag_and_sorting(as_manager, db):
    three_suppliers(as_manager)
    bags, cushions, rugs = tag(db, "Bags").id, tag(db, "Cushions").id, tag(db, "Rugs").id
    assert listed(as_manager.get(f"/suppliers?tag={bags}").text) == ["Ningbo Bags"]
    assert listed(as_manager.get(f"/suppliers?tag={rugs}").text) == ["Delhi Rugs", "Ningbo Bags"]
    assert listed(as_manager.get(f"/suppliers?tag={bags}&tag={cushions}").text) == ["Delhi Rugs", "Ningbo Bags"]
    assert listed(as_manager.get("/suppliers?sort=name").text) == ["Delhi Rugs", "Fast Freight", "Ningbo Bags"]
    assert listed(as_manager.get("/suppliers?sort=recent").text) == ["Fast Freight", "Delhi Rugs", "Ningbo Bags"]


def test_tag_changes_are_logged_on_the_supplier(as_manager, db):
    three_suppliers(as_manager)
    ningbo = supplier(db, "Ningbo Bags")
    as_manager.post(f"/suppliers/{ningbo.id}/edit", data={"type": "goods", "name": "Ningbo Bags", "tags": ["Rugs", "Totes"]})
    messages = [a.message for a in db.scalars(select(Activity).where(Activity.supplier_id == ningbo.id))]
    assert messages == ["Tags: Bags, Rugs → Rugs, Totes"]
    assert "Tags: Bags, Rugs → Rugs, Totes" in as_manager.get(f"/suppliers/{ningbo.id}/edit").text


def test_everyone_who_edits_suppliers_can_rename_a_tag(as_manager, db):
    three_suppliers(as_manager)
    rugs = tag(db, "Rugs")
    response = as_manager.post(f"/suppliers/tags/{rugs.id}/rename", data={"name": "Rugs & Mats"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/suppliers#tags"
    db.expire_all()
    assert rugs.name == "Rugs & Mats" and [t.name for t in supplier(db, "Delhi Rugs").tags] == ["Cushions", "Rugs & Mats"]
    assert db.scalar(select(Activity).where(Activity.message == "Tag renamed: Rugs → Rugs & Mats")) is not None
    # A name another tag already has is refused.
    as_manager.post(f"/suppliers/tags/{rugs.id}/rename", data={"name": "bags"})
    db.expire_all()
    assert rugs.name == "Rugs & Mats"


def test_only_super_admins_delete_tags_and_the_suppliers_stay(logged_in, as_admin, as_manager, db):
    three_suppliers(logged_in)
    rugs = tag(db, "Rugs")
    assert as_manager.post(f"/suppliers/tags/{rugs.id}/delete").status_code == 403
    assert as_admin.post(f"/suppliers/tags/{rugs.id}/delete").status_code == 403
    assert "Delete the tag" not in as_manager.get("/suppliers").text
    html = logged_in.get("/suppliers").text
    assert "Delete the tag" in html and "2 suppliers use it" in html

    response = logged_in.post(f"/suppliers/tags/{rugs.id}/delete", follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    assert tag(db, "Rugs") is None
    assert [t.name for t in supplier(db, "Ningbo Bags").tags] == ["Bags"]
    assert supplier(db, "Delhi Rugs") is not None and supplier(db, "Ningbo Bags") is not None
    assert db.scalar(select(Activity).where(Activity.message == "Tag removed: Rugs (the tag was deleted)")) is not None


def test_picker_lists_active_goods_suppliers_filtered_by_tag_and_search(logged_in, db):
    three_suppliers(logged_in)
    add_supplier(db, "Old Rugs Ltd", company="Retired Co", active=False)
    add_supplier(db, "Guangzhou Pots", company="Delhi Imports", city="Guangzhou", country="China")
    rugs = tag(db, "Rugs").id

    def names(**params):
        body = logged_in.get("/orders/supplier-options", params=params).json()
        return [o["name"] for o in body["options"]], body["total"]

    # Only active goods suppliers: no forwarders, nothing deactivated.
    assert names() == (["Delhi Rugs", "Guangzhou Pots", "Ningbo Bags"], 3)
    assert names(tag=rugs) == (["Delhi Rugs", "Ningbo Bags"], 2)
    assert names(q="delhi") == (["Delhi Rugs", "Guangzhou Pots"], 2)  # name or company
    assert names(q="delhi", tag=rugs) == (["Delhi Rugs"], 1)
    assert names(q="old") == ([], 0)
    first = logged_in.get("/orders/supplier-options", params={"q": "Guangzhou"}).json()["options"][0]
    assert first["company"] == "Delhi Imports" and first["place"] == "Guangzhou, China" and first["tags"] == []
    # Hundreds of suppliers: the first 50 and how many match.
    for i in range(60):
        db.add(Supplier(type="goods", name=f"Bulk {i:03}", active=True))
    db.commit()
    options, total = picker_options(db, "bulk")
    assert len(options) == 50 and total == 60


def test_move_to_production_has_the_picker_without_add_supplier(logged_in, db):
    orange, *_ = seed(db)
    order = start_order(logged_in, db, [(orange, 10)])
    html = logged_in.get(f"/orders/{order.id}/submit").text
    assert "data-supplier-picker" in html and 'id="supplier-search"' in html and 'id="supplier-tag"' in html
    assert 'id="add-supplier"' not in html
