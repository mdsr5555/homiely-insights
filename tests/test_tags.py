"""Shared tags (Tags page; goods suppliers and freight forwarders) and the supplier picker on
the Move to production form."""
from sqlalchemy import create_engine, select

from app.models import Activity, Supplier, Tag, TagLink
from app.services.tags import chip_class, picker_options

from .test_legs_activity import load_migration
from .test_orders import add_supplier, seed, start_order


def supplier(db, name):
    db.expire_all()
    return db.scalar(select(Supplier).where(Supplier.name == name))


def tag(db, name):
    return db.scalar(select(Tag).where(Tag.name == name))


def listed(html):
    """Supplier names shown in the list, in order (the filters are left out)."""
    rows = html.split('id="supplier-list"')[1]
    shown = [n for n in ["Delhi Rugs", "Fast Freight", "Ningbo Bags"] if f">{n}</a>" in rows]
    return sorted(shown, key=lambda n: rows.index(f">{n}</a>"))


def three_suppliers(client):
    client.post("/suppliers/new", data={"type": "goods", "name": "Ningbo Bags", "tags": ["Rugs", "Bags"]})
    client.post("/suppliers/new", data={"type": "goods", "name": "Delhi Rugs", "tags": ["rugs ", "Cushions"]})
    client.post("/suppliers/new", data={"type": "forwarder", "name": "Fast Freight", "tags": ["Rugs", "Sea freight"]})


def test_one_tag_list_for_goods_suppliers_and_forwarders(as_manager, db):
    three_suppliers(as_manager)
    assert sorted(t.name for t in db.scalars(select(Tag))) == ["Bags", "Cushions", "Rugs", "Sea freight"]
    assert [t.name for t in supplier(db, "Ningbo Bags").tags] == ["Bags", "Rugs"]
    assert [t.name for t in supplier(db, "Delhi Rugs").tags] == ["Cushions", "Rugs"]  # "rugs " is the same tag
    assert [t.name for t in supplier(db, "Fast Freight").tags] == ["Rugs", "Sea freight"]  # forwarders too
    rugs = tag(db, "Rugs")
    links = db.scalars(select(TagLink).where(TagLink.tag_id == rugs.id)).all()
    assert {(link.entity_type, link.entity_id) for link in links} == {
        ("supplier", supplier(db, n).id) for n in ("Ningbo Bags", "Delhi Rugs", "Fast Freight")}

    html = as_manager.get("/suppliers").text
    assert html.count("data-supplier-tags") == 3 and 'id="tag-filter"' in html
    form = as_manager.get(f"/suppliers/{supplier(db, 'Fast Freight').id}/edit").text
    assert 'id="tags-field"' in form and "hidden" not in form.split('id="tags-field"')[1].split(">")[0]
    assert 'name="tags" value="Sea freight"' in form


def test_tag_filter_matches_any_chosen_tag_for_both_types_and_sorting(as_manager, db):
    three_suppliers(as_manager)
    bags, cushions, rugs = tag(db, "Bags").id, tag(db, "Cushions").id, tag(db, "Rugs").id
    assert listed(as_manager.get(f"/suppliers?tag={bags}").text) == ["Ningbo Bags"]
    assert listed(as_manager.get(f"/suppliers?tag={rugs}").text) == ["Delhi Rugs", "Fast Freight", "Ningbo Bags"]
    assert listed(as_manager.get(f"/suppliers?tag={rugs}&type=forwarder").text) == ["Fast Freight"]
    assert listed(as_manager.get(f"/suppliers?tag={bags}&tag={cushions}").text) == ["Delhi Rugs", "Ningbo Bags"]
    assert listed(as_manager.get("/suppliers?sort=name").text) == ["Delhi Rugs", "Fast Freight", "Ningbo Bags"]
    assert listed(as_manager.get("/suppliers?sort=recent").text) == ["Fast Freight", "Delhi Rugs", "Ningbo Bags"]


def test_tags_page_lists_colour_and_usage_per_type(as_manager, db):
    three_suppliers(as_manager)
    rugs = tag(db, "Rugs")
    html = as_manager.get("/tags").text
    row = html.split(f'data-tag-row="{rugs.id}"')[1].split("</li>")[0]
    assert "2 goods suppliers" in row and "1 freight forwarder" in row and chip_class("emerald") in row
    assert f"/suppliers?type=forwarder&amp;show=all&amp;tag={rugs.id}" in row
    assert 'action="/tags"' in html  # managers can add tags
    assert "/delete" not in html  # ...but not delete them


def test_create_rename_and_recolour_tags(as_manager, db):
    three_suppliers(as_manager)
    assert as_manager.post("/tags", data={"name": " Doormats ", "colour": "sky"}, follow_redirects=False).status_code == 303
    assert tag(db, "Doormats").colour == "sky"
    as_manager.post("/tags", data={"name": "doormats", "colour": "red"})  # already there (ignoring case)
    assert db.scalar(select(Tag).where(Tag.name.ilike("doormats"))).colour == "sky"
    as_manager.post("/tags", data={"name": "Other", "colour": "not-a-colour"})
    assert tag(db, "Other") is None

    rugs = tag(db, "Rugs")
    as_manager.post(f"/tags/{rugs.id}", data={"name": "Rugs & Mats", "colour": "amber"})
    db.expire_all()
    assert (rugs.name, rugs.colour) == ("Rugs & Mats", "amber")
    assert [t.name for t in supplier(db, "Delhi Rugs").tags] == ["Cushions", "Rugs & Mats"]
    message = "Tag Rugs: renamed Rugs → Rugs & Mats, colour Emerald → Amber"
    assert len(db.scalars(select(Activity).where(Activity.message == message)).all()) == 3  # each supplier with it
    as_manager.post(f"/tags/{rugs.id}", data={"name": "bags", "colour": "amber"})  # another tag's name
    db.expire_all()
    assert rugs.name == "Rugs & Mats"


def test_tagging_is_logged_on_the_supplier(as_manager, db):
    three_suppliers(as_manager)
    forwarder = supplier(db, "Fast Freight")
    as_manager.post(f"/suppliers/{forwarder.id}/edit",
                    data={"type": "forwarder", "name": "Fast Freight", "tags": ["Air freight", "Rugs"]})
    messages = [a.message for a in db.scalars(select(Activity).where(Activity.supplier_id == forwarder.id))]
    assert messages == ["Tags: Rugs, Sea freight → Air freight, Rugs"]
    assert "Tags: Rugs, Sea freight → Air freight, Rugs" in as_manager.get(f"/suppliers/{forwarder.id}/edit").text


def test_only_super_admins_delete_tags_and_the_items_stay(logged_in, as_admin, as_manager, db):
    three_suppliers(logged_in)
    rugs = tag(db, "Rugs")
    rugs_id = rugs.id  # (the object is gone once the tag is deleted)
    assert as_manager.post(f"/tags/{rugs.id}/delete").status_code == 403
    assert as_admin.post(f"/tags/{rugs.id}/delete").status_code == 403
    html = logged_in.get("/tags").text
    assert f'action="/tags/{rugs.id}/delete"' in html and "3 items use it" in html

    assert logged_in.post(f"/tags/{rugs.id}/delete", follow_redirects=False).status_code == 303
    db.expire_all()
    assert tag(db, "Rugs") is None and not db.scalars(select(TagLink).where(TagLink.tag_id == rugs_id)).all()
    assert [t.name for t in supplier(db, "Ningbo Bags").tags] == ["Bags"]
    assert [t.name for t in supplier(db, "Fast Freight").tags] == ["Sea freight"]
    deleted = db.scalars(select(Activity).where(Activity.message == "Tag removed: Rugs (the tag was deleted)")).all()
    assert len(deleted) == 3


def test_deleting_a_supplier_removes_its_tag_links(logged_in, db):
    three_suppliers(logged_in)
    ningbo = supplier(db, "Ningbo Bags")
    logged_in.post(f"/suppliers/{ningbo.id}/delete")
    assert not db.scalars(select(TagLink).where(TagLink.entity_type == "supplier", TagLink.entity_id == ningbo.id)).all()
    assert tag(db, "Bags") is not None  # the tag stays


def test_migration_copies_supplier_tags_into_the_shared_tables():
    migration = load_migration("0021_shared_tags.py")
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE supplier_tags (id INTEGER PRIMARY KEY, name TEXT, created_at TEXT)")
        conn.exec_driver_sql("CREATE TABLE supplier_tag_links (supplier_id INTEGER, tag_id INTEGER)")
        conn.exec_driver_sql("CREATE TABLE suppliers (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT, colour TEXT, created_at TEXT)")
        conn.exec_driver_sql("CREATE TABLE tag_links (tag_id INTEGER, entity_type TEXT, entity_id INTEGER)")
        conn.exec_driver_sql("INSERT INTO suppliers VALUES (1), (2)")
        conn.exec_driver_sql("INSERT INTO supplier_tags VALUES (5, 'Rugs', '2026-10-01'), (6, 'Bags', '2026-10-02')")
        conn.exec_driver_sql("INSERT INTO supplier_tag_links VALUES (1, 5), (2, 5), (1, 6)")
        for statement in migration.copy_statements():
            conn.exec_driver_sql(statement)
        assert list(conn.exec_driver_sql("SELECT id, name, colour FROM tags ORDER BY id")) == [
            (5, "Rugs", "emerald"), (6, "Bags", "emerald")]
        assert sorted(conn.exec_driver_sql("SELECT tag_id, entity_type, entity_id FROM tag_links")) == [
            (5, "supplier", 1), (5, "supplier", 2), (6, "supplier", 1)]
        # And back again (downgrade), with a tag made since.
        conn.exec_driver_sql("INSERT INTO tags VALUES (7, 'Mats', 'sky', '2026-10-08')")
        conn.exec_driver_sql("INSERT INTO tag_links VALUES (7, 'supplier', 2)")
        for statement in migration.copy_back_statements():
            conn.exec_driver_sql(statement)
        assert [r[0] for r in conn.exec_driver_sql("SELECT name FROM supplier_tags ORDER BY id")] == ["Rugs", "Bags", "Mats"]
        assert sorted(conn.exec_driver_sql("SELECT supplier_id, tag_id FROM supplier_tag_links")) == [
            (1, 5), (1, 6), (2, 5), (2, 7)]


def test_picker_lists_active_goods_suppliers_filtered_by_tag_and_search(logged_in, db):
    three_suppliers(logged_in)
    add_supplier(db, "Old Rugs Ltd", company="Retired Co", active=False)
    add_supplier(db, "Guangzhou Pots", company="Delhi Imports", city="Guangzhou", country="China")
    rugs = tag(db, "Rugs").id

    def names(**params):
        body = logged_in.get("/orders/supplier-options", params=params).json()
        return [o["name"] for o in body["options"]], body["total"]

    # Only active goods suppliers: no forwarders (even tagged ones), nothing deactivated.
    assert names() == (["Delhi Rugs", "Guangzhou Pots", "Ningbo Bags"], 3)
    assert names(tag=rugs) == (["Delhi Rugs", "Ningbo Bags"], 2)
    assert names(q="delhi") == (["Delhi Rugs", "Guangzhou Pots"], 2)  # name or company
    assert names(q="delhi", tag=rugs) == (["Delhi Rugs"], 1)
    assert names(q="old") == ([], 0)
    first = logged_in.get("/orders/supplier-options", params={"q": "Ningbo"}).json()["options"][0]
    assert first["tags"] == [{"name": "Bags", "colour": "emerald"}, {"name": "Rugs", "colour": "emerald"}]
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
