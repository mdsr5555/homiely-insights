"""Templates (account menu): the two agreement templates, their history and sample previews."""
import re
from html import unescape

from app.services import agreement, freight_terms


def test_menu_and_access_by_role(logged_in, as_admin, as_manager, db):
    assert 'href="/templates"' in logged_in.get("/stock").text
    assert 'href="/templates"' in as_admin.get("/stock").text
    assert 'href="/templates"' not in as_manager.get("/stock").text
    assert as_manager.get("/templates").status_code == 403
    page = as_admin.get("/templates").text
    assert 'id="supplier"' in page and 'id="freight"' in page
    assert "Save as a new version" not in page and "Preview (sample PDF)" in page  # admins view and preview
    assert 'name="pricing"' in page and 'name="ff_price_guarantee"' in page
    assert as_admin.post("/templates/freight", data={"ff_disputes": "x"}).status_code == 403


def test_settings_no_longer_has_agreement_terms(logged_in):
    page = logged_in.get("/settings").text
    assert 'name="pricing"' not in page and 'action="/settings/agreement-terms"' not in page
    assert 'location.replace("/templates")' in page  # old /settings#agreement-terms links
    old = logged_in.get("/settings/agreement-terms", follow_redirects=False)
    assert old.status_code == 303 and old.headers["location"] == "/templates"


def test_each_template_saves_alone_and_keeps_its_history(logged_in, db):
    freight = {key: text for key, (_, text) in freight_terms.TERMS.items()}
    freight["ff_disputes"] = "Disputes go to arbitration in London."
    assert logged_in.post("/templates/freight", data=freight, follow_redirects=False).status_code == 303
    supplier = {key: text for key, (_, text) in agreement.TERMS.items()}
    supplier["defects"] = "Replace or refund defective units."
    logged_in.post("/templates/supplier", data=supplier)
    terms = agreement.current_terms(db)
    assert terms.version == 2 and terms.clauses["ff_disputes"].endswith("in London.")
    assert terms.clauses["defects"] == "Replace or refund defective units."

    freight_history = agreement.history(db, freight_terms.TERMS)
    supplier_history = agreement.history(db, agreement.TERMS)
    assert [(c.version, [t for t, _, _ in c.clauses]) for c in freight_history] == [(1, ["Dispute resolution"])]
    assert [(c.version, [t for t, _, _ in c.clauses]) for c in supplier_history] == [(2, ["Defects"])]
    assert freight_history[0].created_by == "Olivia Owner"
    page = unescape(logged_in.get("/templates").text)
    freight_part = page.split('id="freight"')[1]
    assert "Version 1</strong> · Olivia Owner" in freight_part and "Changed: Dispute resolution" in freight_part
    assert "Disputes go to arbitration in London." in freight_part  # the after text
    supplier_part = page.split('id="supplier"')[1].split('id="ddp"')[0]
    assert "Changed: Defects" in supplier_part and "Dispute resolution" not in supplier_part.split("Version history")[1]


def test_preview_renders_a_sample_from_unsaved_text(logged_in, as_admin, db):
    form = {key: text for key, (_, text) in freight_terms.TERMS.items()}
    form["ff_disputes"] = "Unsaved wording for the preview."
    response = as_admin.post("/templates/freight/preview?format=html", data=form)
    html = unescape(response.text)
    assert response.status_code == 200 and "Freight Forwarder Agreement" in html
    assert "Unsaved wording for the preview." in html and "SAMPLE-SH" in html
    assert '<p class="role">Customer</p>' in html and '<p class="role">Freight Forwarder</p>' in html
    assert agreement.current_terms(db).version == 0  # nothing saved
    supplier = unescape(logged_in.post("/templates/supplier/preview?format=html",
                                       data={k: t for k, (_, t) in agreement.TERMS.items()}).text)
    assert "Supplier Agreement" in supplier and "SAMPLE-PO" in supplier
    bad = logged_in.post("/templates/freight/preview?format=html", data={**form, "ff_scope": "From {place}."})
    assert bad.status_code == 400 and "unknown" in bad.text
    # Without ?format=html it's a PDF where WeasyPrint can run, else the printable page.
    pdf = logged_in.post("/templates/freight/preview", data=form)
    assert pdf.status_code == 200 and (pdf.content.startswith(b"%PDF") or b"SAMPLE-SH" in pdf.content)


def test_templates_are_collapsed_panels_grouped_with_last_edit(logged_in, db):
    page = logged_in.get("/templates").text
    agreements = page.split('data-group="agreements"', 1)[1].split('data-group="hr-letters"', 1)[0]
    letters_part = page.split('data-group="hr-letters"', 1)[1]
    assert '<details id="supplier"' in agreements and '<details id="ddp"' in agreements and '<details id="freight"' in agreements
    for key in ("employment", "salary", "reference", "leaver"):
        assert f'<details id="letter-{key}"' in letters_part
    assert re.findall(r'<details id="[\w-]+" class="group[^"]*"[^>]*?\sopen\b', page) == []  # all collapsed
    assert page.count("Standard wording, not edited yet") == 7  # 3 agreements, 4 HR letters
    supplier = {key: text for key, (_, text) in agreement.TERMS.items()}
    supplier["defects"] = "Replace or refund defective units."
    response = logged_in.post("/templates/supplier", data=supplier, follow_redirects=False)
    assert response.headers["location"] == "/templates#supplier"
    page = logged_in.get("/templates").text
    header = page.split('<details id="supplier"', 1)[1].split("</summary>", 1)[0]
    assert "Last edited" in header and "by Olivia Owner" in header and "version 1" in header
    freight = page.split('<details id="freight"', 1)[1].split("</summary>", 1)[0]
    assert "Standard wording, not edited yet" in freight  # only the supplier clauses changed
