"""The Expenses connector for Claude (app/expenses/connector): its own sign-in under
/connectors/expenses that a super admin approves, apart from the Carrier claims connector (/mcp);
the tools (no delete, archive, export or email); the approver's permissions; revoking; limits."""
import base64
import datetime as dt
import hashlib
import json
import secrets
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.expenses.connector import server
from app.expenses.models import ExpenseCard, ExpenseLog, ExpenseOAuthToken, ExpenseSubscription
from app.models import RolePermission, User
from app.org_models import Department
from app.services import permissions

from .conftest import PASSWORD, make_user

BASE = "https://inventory.example.com"
ISSUER = f"{BASE}/connectors/expenses"
RESOURCE = f"{ISSUER}/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture(autouse=True)
def fresh_limits():
    for limiter in server.LIMITS:
        limiter.reset()
    yield
    for limiter in server.LIMITS:
        limiter.reset()


@pytest.fixture
def web(db):
    from app.main import app

    db.add(Department(name="Advertising", active=True, position=0))
    db.commit()
    with TestClient(app, base_url=BASE) as c:
        yield c


def log_in(db, web, email="owner@example.com", role="super_admin"):
    make_user(db, email, role=role, name="Olivia Owner")
    assert web.post("/login", data={"email": email, "password": PASSWORD}, follow_redirects=False).status_code == 303


def register(web, redirect=CALLBACK):
    return web.post("/connectors/expenses/register", json={
        "redirect_uris": [redirect], "client_name": "Claude", "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def start(web, client_id, challenge, **extra):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK, "code_challenge": challenge,
              "code_challenge_method": "S256", "state": "st4te", "scope": "expenses", "resource": RESOURCE, **extra}
    return web.get("/connectors/expenses/authorize", params=params, follow_redirects=False)


def connect(db, web, log_in_first=True) -> dict:
    if log_in_first:
        log_in(db, web)
    client_id = register(web).json()["client_id"]
    verifier, challenge = pkce()
    approve_url = start(web, client_id, challenge).headers["location"]
    assert approve_url.startswith(f"{BASE}/expenses/connector/approve?request=")
    request_id = parse_qs(urlparse(approve_url).query)["request"][0]
    back = web.post("/expenses/connector/approve", data={"request_id": request_id, "action": "approve"},
                    follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"].startswith(CALLBACK)
    code = parse_qs(urlparse(back.headers["location"]).query)["code"][0]
    token = web.post("/connectors/expenses/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK, "client_id": client_id,
        "code_verifier": verifier, "resource": RESOURCE})
    assert token.status_code == 200, token.text
    return {**token.json(), "client_id": client_id}


def rpc(web, token, method, params=None, raw=False, path="/connectors/expenses/mcp"):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    headers = MCP_HEADERS | ({"Authorization": f"Bearer {token}"} if token else {})
    r = web.post(path, content=json.dumps(body), headers=headers)
    return r if raw else r.json()


def call(web, token, tool, **arguments):
    result = rpc(web, token, "tools/call", {"name": tool, "arguments": arguments})["result"]
    text = result["content"][0]["text"] if result.get("content") else ""
    if result.get("isError"):
        return True, text
    return False, result.get("structuredContent") or json.loads(text)


# ---------------------------------------------------------------- discovery and sign-in


def test_metadata_points_claude_at_its_own_sign_in(web):
    resource = web.get("/.well-known/oauth-protected-resource/connectors/expenses/mcp").json()
    assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [ISSUER]
    assert resource["scopes_supported"] == ["expenses"]
    meta = web.get("/.well-known/oauth-authorization-server/connectors/expenses").json()
    assert meta["issuer"] == ISSUER and meta["authorization_endpoint"] == f"{ISSUER}/authorize"
    assert meta["token_endpoint"] == f"{ISSUER}/token" and meta["registration_endpoint"] == f"{ISSUER}/register"
    # Carrier claims' connector is untouched.
    assert web.get("/.well-known/oauth-authorization-server").json()["issuer"] == BASE


def test_without_a_token_it_says_401_and_where_to_sign_in(web):
    r = rpc(web, None, "tools/list", raw=True)
    assert r.status_code == 401
    assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/connectors/expenses/mcp"' in r.headers["www-authenticate"]


def test_only_claudes_callback_may_register(web):
    assert register(web).status_code == 201
    assert register(web, "https://evil.example.com/callback").status_code == 400


def test_a_super_admin_must_allow_it(db, web):
    client_id = register(web).json()["client_id"]
    _, challenge = pkce()
    approve_url = start(web, client_id, challenge).headers["location"]
    page = web.get(approve_url, follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"].startswith("/login")  # log in first
    log_in(db, web, "admin@example.com", "admin")
    assert web.get(approve_url).status_code == 403  # an admin may not


def test_tokens_from_one_connector_dont_open_the_other(db, web):
    token = connect(db, web)["access_token"]
    assert rpc(web, token, "tools/list", raw=True, path="/mcp").status_code == 401  # Carrier claims refuses it
    assert rpc(web, token, "tools/list", raw=True).status_code == 200


def test_refresh_and_revoke(db, web):
    tokens = connect(db, web)
    refreshed = web.post("/connectors/expenses/token", data={
        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": tokens["client_id"]})
    assert refreshed.status_code == 200, refreshed.text
    new = refreshed.json()["access_token"]
    assert rpc(web, new, "tools/list", raw=True).status_code == 200
    html = web.get("/settings").text
    assert "Expenses connector" in html and RESOURCE in html and "data-expense-connector-grant" in html
    grant = db.query(ExpenseOAuthToken).first().grant_id
    web.post("/expenses/connector/revoke", data={"grant_id": grant})
    assert rpc(web, new, "tools/list", raw=True).status_code == 401


def test_settings_shows_both_connectors_together(db, web):
    log_in(db, web)
    html = web.get("/settings").text
    section = html.split("data-claude-connectors", 1)[1]
    assert "Claude connectors" in html
    assert "Homiely Carrier claims" in section and "Homiely Expenses" in section
    assert RESOURCE in section and section.count("data-copy=") >= 2


# ---------------------------------------------------------------- the tools


def test_the_tools_and_nothing_destructive(db, web):
    token = connect(db, web)["access_token"]
    names = {t["name"] for t in rpc(web, token, "tools/list")["result"]["tools"]}
    assert names == {"expense_options", "list_expenses", "get_expense", "add_expense", "update_expense",
                     "add_contractor_payment", "add_loan_repayment", "monthly_totals"}


def test_add_list_get_update_and_the_log(db, web):
    token = connect(db, web)["access_token"]
    db.add(ExpenseCard(lender="Amex", last4="1005", kind="business", currency="GBP"))
    db.commit()
    error, options = call(web, token, "expense_options")
    assert not error and "Advertising" in options["departments"] and options["cards"] == ["Amex ···· 1005"]
    error, sub = call(web, token, "add_expense", kind="subscriptions", fields={
        "name": "Claude", "amount": 18, "currency": "USD", "period": "monthly", "department": "Advertising",
        "card": "1005", "renewal_date": "2026-12-20"})
    assert not error, sub
    assert sub["department"] == "Advertising" and sub["card"] == "Amex ···· 1005" and sub["amount"] == "18.00"
    error, listed = call(web, token, "list_expenses", kind="subscriptions")
    assert listed["count"] == 1 and listed["items"][0]["name"] == "Claude"
    error, updated = call(web, token, "update_expense", kind="subscriptions", id=sub["id"], fields={"amount": "20"})
    assert updated["amount"] == "20.00" and updated["changed"] == ["Amount"]
    assert db.get(ExpenseSubscription, sub["id"]).currency == "USD"  # the rest unchanged
    error, full = call(web, token, "get_expense", kind="subscriptions", id=sub["id"])
    assert [h["who"] for h in full["history"]] == ["Claude connector", "Claude connector"]
    assert db.query(ExpenseLog).filter_by(action="added").one().who == "Claude connector"
    connector = db.query(User).filter(User.email.like("%.invalid")).filter_by(name="Claude connector").one()
    assert not connector.is_active and connector.password_hash is None and connector.mail_blocked


def test_payments_repayments_and_monthly_totals(db, web):
    token = connect(db, web)["access_token"]
    _, contractor = call(web, token, "add_expense", kind="contractors", fields={"name": "Ali", "currency": "USD"})
    _, after = call(web, token, "add_contractor_payment", contractor_id=contractor["id"], date="2026-12-01", amount="150")
    assert after["payments"][0]["amount"] == "150.00" and after["payments"][0]["currency"] == "USD"
    _, loan = call(web, token, "add_expense", kind="loans", fields={
        "lender": "A. Khan", "lender_kind": "person", "amount": "5000", "currency": "GBP", "received_date": "2026-06-01"})
    _, repaid = call(web, token, "add_loan_repayment", loan_id=loan["id"], date="2026-11-01", amount="1000")
    assert repaid["outstanding"] == "£4,000.00"
    error, too_much = call(web, token, "add_loan_repayment", loan_id=loan["id"], date="2026-11-02", amount="9999")
    assert error and "more than is outstanding" in too_much
    _, totals = call(web, token, "monthly_totals", months=3)
    assert totals["loans_outstanding"] == {"GBP": "4000.00"}


def test_card_numbers_unknown_fields_and_missing_items_are_tool_errors(db, web):
    token = connect(db, web)["access_token"]
    error, text = call(web, token, "add_expense", kind="cards", fields={
        "lender": "Barclaycard", "last4": "4111 1111 1111 1111", "kind": "business", "currency": "GBP"})
    assert error and "4 digits" in text
    error, text = call(web, token, "add_expense", kind="purchases", fields={"colour": "red"})
    assert error and "Unknown field" in text
    error, text = call(web, token, "get_expense", kind="loans", id=999)
    assert error and "No loan with id 999" in text
    error, text = call(web, token, "add_expense", kind="subscriptions", fields={
        "name": "x", "amount": 1, "department": "Nope"})
    assert error and "No department called" in text


def test_the_approvers_permissions_apply(db, web):
    token = connect(db, web)["access_token"]
    owner = db.query(User).filter_by(email="owner@example.com").one()
    owner.role = "admin"  # no longer a super admin: the connector stops
    db.commit()
    permissions.invalidate()
    assert rpc(web, token, "tools/list", raw=True).status_code == 401


def test_a_role_given_the_connector_but_not_loans(db, web):
    for name in ("expenses.connector", "expenses.view", "expenses.purchases.view"):
        db.add(RolePermission(role="admin", permission=name, granted=True))
    db.commit()
    permissions.invalidate()
    try:
        log_in(db, web, "admin2@example.com", "admin")
        token = connect(db, web, log_in_first=False)["access_token"]
        error, text = call(web, token, "list_expenses", kind="loans")
        assert error and "may not view Loans" in text
        assert not call(web, token, "list_expenses", kind="purchases")[0]
        error, text = call(web, token, "add_expense", kind="purchases", fields={"description": "x"})
        assert error and "may not edit Purchases" in text
        _, options = call(web, token, "expense_options")
        assert list(options["kinds"]) == ["purchases"]
    finally:  # the permissions matrix test reads these from the database
        db.query(RolePermission).delete()
        db.commit()
        permissions.invalidate()


def test_each_connection_is_limited_to_60_calls_a_minute(db, web):
    token = connect(db, web)["access_token"]
    for _ in range(60):
        assert not call(web, token, "expense_options")[0]
    error, text = call(web, token, "expense_options")
    assert error and "60 a minute" in text


def test_dev_copies_drop_the_approvals(db, web, monkeypatch):
    from app.config import get_settings
    from scripts.sanitize_copy import sanitize

    connect(db, web)
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    sanitize()
    db.expire_all()
    assert db.query(ExpenseOAuthToken).count() == 0


def test_loans_amount_owed_shows_in_the_loan(db, web):
    token = connect(db, web)["access_token"]
    _, loan = call(web, token, "add_expense", kind="loans", fields={
        "lender": "B Ltd", "lender_kind": "company", "amount": "100", "currency": "EUR",
        "received_date": dt.date(2026, 1, 5).isoformat(), "notes": "Interest-free"})
    _, full = call(web, token, "get_expense", kind="loans", id=loan["id"])
    assert full["notes"] == "Interest-free" and full["outstanding"] == "€100.00" and full["repayments"] == []
    assert Decimal(full["amount"]) == Decimal("100")


def test_devs_password_lets_claude_reach_the_machine_paths_only():
    from pathlib import Path

    line = next(l for l in Path("deploy/edge/sites/dev.caddy").read_text(encoding="utf-8").splitlines()
                if "@connector path" in l)
    paths = set(line.split()[2:])
    for path in ("/connectors/expenses/mcp", "/connectors/expenses/token", "/connectors/expenses/register",
                 "/connectors/expenses/revoke", "/.well-known/oauth-authorization-server/connectors/expenses",
                 "/.well-known/oauth-protected-resource/connectors/expenses/mcp"):
        assert path in paths and server.inner_path(path) is not None, path
    assert "/connectors/expenses/authorize" not in paths  # opens in your browser, behind the password
