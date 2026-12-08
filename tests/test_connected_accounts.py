"""Connected accounts (account menu, v0.10.0): eBay, Amazon (Seller Central, Amazon Ads), Support AI
and Other in one place for super admins; the data pages only say whether each is connected, and
the server's settings are shown without any secret."""
from pydantic import SecretStr

from app.config import get_settings

from .test_ebay import account, configured  # noqa: F401


def test_in_the_account_menu_for_super_admins_only(logged_in, as_admin):
    assert 'href="/accounts"' in logged_in.get("/").text and "Connected accounts" in logged_in.get("/").text
    assert 'href="/accounts"' not in as_admin.get("/").text
    assert logged_in.get("/accounts", follow_redirects=False).headers["location"] == "/accounts/ebay"
    for tab in ("ebay", "amazon", "support", "other"):
        page = logged_in.get(f"/accounts/{tab}")
        assert page.status_code == 200 and 'aria-current=page' in page.text, tab
        assert as_admin.get(f"/accounts/{tab}").status_code == 403
    assert logged_in.get("/accounts/nothing").status_code == 404


def test_ebay_products_shows_one_line_and_the_controls_are_on_connected_accounts(logged_in, db, configured):
    a = account(db)
    db.commit()
    page = logged_in.get("/ebay").text
    assert "data-ebay-status" in page and 'href="/accounts/ebay"' in page and "✓ Connected" in page
    assert "Sync Listings" not in page and f'action="/ebay/{a.id}/disconnect"' not in page
    accounts = logged_in.get("/accounts/ebay").text
    assert "Sync Listings" in accounts and f'action="/ebay/{a.id}/disconnect"' in accounts and "data-ebay-schedule" in accounts
    response = logged_in.post(f"/ebay/{a.id}/label", data={"display_name": "Homiely Store", "form_token": "x1"},
                              follow_redirects=False)
    assert response.headers["location"] == "/accounts/ebay"  # back to where the controls are


def test_amazon_tab_lists_every_sync_with_its_schedule(logged_in, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "prod")
    monkeypatch.setattr(settings, "sync_enabled", None)
    page = logged_in.get("/accounts/amazon").text
    for job in ("sync_inventory", "sync_sales", "sync_listings", "sync_returns", "sync_finances", "sync_settlements",
                "sync_amazon_shipments", "sync_fee_estimates"):
        assert f'data-job="{job}"' in page, job
    assert 'data-sync-now="sync_fee_estimates"' not in page  # follows the listings: no button
    assert "Daily 07:20" in page and "data-seller-central" in page and 'id="ads"' in page
    monkeypatch.setattr(settings, "app_env", "dev")
    assert "Not scheduled in this copy" in logged_in.get("/accounts/amazon").text


def test_support_tab_shows_the_assistant_spend_and_the_deletion_endpoint(logged_in):
    page = logged_in.get("/accounts/support").text
    assert "data-ai-spend" in page and "$0.00 of $20.00" in page and "/api/support/ebay-deletion" in page
    assert 'href="/support/ebay"' in page and "Check now" in page  # Check now stays in the inbox


def test_other_tab_shows_server_settings_but_never_a_secret(logged_in, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "sp_refresh_token", SecretStr("Atzr|very-secret-refresh"))
    monkeypatch.setattr(settings, "anthropic_api_key", SecretStr("sk-ant-very-secret"))
    monkeypatch.setattr(settings, "asana_pat", SecretStr("asana-very-secret"))
    page = logged_in.get("/accounts/other").text
    assert "very-secret" not in page
    assert "data-server-settings" in page and "Amazon Seller Central keys (SP-API)" in page and "data-background-jobs" in page
    assert settings.base_url in page


def test_old_settings_links_go_to_connected_accounts(logged_in):
    page = logged_in.get("/settings").text
    assert 'location.replace("/accounts/other#backups")' in page and 'location.replace("/accounts/amazon")' in page
    assert "data-manual-syncs" not in page and 'id="sync"' not in page
    from app.services.email import build_message  # the "backup failed" email links to the new place

    msg = build_message("owner@example.com", "Backup problem", "backup_failed", {"env": "prod", "problem": "disk full"})
    assert msg.as_string().count("/accounts/other#backups") >= 2 and "/settings#backups" not in msg.as_string()
