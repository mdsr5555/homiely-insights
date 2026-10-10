"""One menu open at a time, app-wide (static/menus.js): every menu takes part."""
import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"
STATIC = TEMPLATES.parent / "static"


def test_every_page_loads_the_menu_script_before_the_pickers(logged_in):
    html = logged_in.get("/").text
    assert html.index('src="/static/menus.js?v=') < html.index('src="/static/picker.js?v=')
    script = logged_in.get("/static/menus.js")
    assert script.status_code == 200 and "window.homielyMenus" in script.text


def test_every_dropdown_details_is_a_managed_menu():
    """A <details> that drops a panel over the page (positioned "relative") is a menu; plain
    disclosure sections (Invite someone, packing details…) aren't."""
    unmanaged = []
    for path in TEMPLATES.rglob("*.html"):
        for tag in re.findall(r"<details\b[^>]*>", path.read_text(encoding="utf-8")):
            if re.search(r'class="[^"]*\brelative\b', tag) and "data-menu" not in tag:
                unmanaged.append(f"{path.name}: {tag}")
    assert unmanaged == []


def test_the_custom_popovers_register_and_close_the_others():
    script = (STATIC / "menus.js").read_text(encoding="utf-8")
    # Opening one closes the rest; outside click and Escape close them.
    for needed in ('addEventListener("toggle"', 'addEventListener("click"', 'e.key !== "Escape"', "closeOthers("):
        assert needed in script, needed
    for path in (STATIC / "picker.js", TEMPLATES / "order_form.html", TEMPLATES / "supplier_form.html", TEMPLATES / "base.html"):
        text = path.read_text(encoding="utf-8")
        assert "homielyMenus.register(" in text and "homielyMenus.opened(" in text, path.name


def test_menus_on_real_pages(logged_in, db):
    from .test_web import seed

    seed(db)
    for url, expected in [("/", 2), ("/settings", 1), ("/suppliers", 3)]:
        html = logged_in.get(url).text
        assert html.count("data-menu") >= expected, url
