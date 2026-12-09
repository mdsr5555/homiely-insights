"""The Claude connector for Carrier claims (app/support/connector): the OAuth sign-in a super admin
approves, the five tools, refused duplicates and personal details, revoking, and the limits."""
import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.support.connector import oauth, server
from app.support.connector.tools import CONNECTOR_EMAIL
from app.models import User
from app.support.models import CarrierClaim, CarrierClaimEvent, OAuthToken

from .conftest import PASSWORD, make_user

BASE = "https://inventory.example.com"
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
    """The app with its lifespan running (the MCP server), on the app's own address."""
    from app.main import app

    with TestClient(app, base_url=BASE) as c:
        yield c


def owner(db, web, email="owner@example.com", role="super_admin"):
    make_user(db, email, role=role, name="Olivia Owner")
    r = web.post("/login", data={"email": email, "password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303


def register(web, redirect=CALLBACK):
    return web.post("/register", json={"redirect_uris": [redirect], "client_name": "Claude",
                                        "token_endpoint_auth_method": "none",
                                        "grant_types": ["authorization_code", "refresh_token"],
                                        "response_types": ["code"]})


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def start(web, client_id, challenge, **extra):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK, "code_challenge": challenge,
              "code_challenge_method": "S256", "state": "st4te", "scope": "claims", "resource": f"{BASE}/mcp", **extra}
    return web.get("/authorize", params=params, follow_redirects=False)


def connect(db, web, log_in=True) -> dict:
    """The whole sign-in, as Claude does it: register, authorize, a super admin allows, token."""
    if log_in:
        owner(db, web)
    client_id = register(web).json()["client_id"]
    verifier, challenge = pkce()
    approve_url = start(web, client_id, challenge).headers["location"]
    request_id = parse_qs(urlparse(approve_url).query)["request"][0]
    back = web.post("/support/connector/approve", data={"request_id": request_id, "action": "approve"},
                    follow_redirects=False)
    assert back.status_code == 303 and back.headers["location"].startswith(CALLBACK)
    query = parse_qs(urlparse(back.headers["location"]).query)
    assert query["state"] == ["st4te"]
    token = web.post("/token", data={"grant_type": "authorization_code", "code": query["code"][0],
                                     "redirect_uri": CALLBACK, "client_id": client_id, "code_verifier": verifier,
                                     "resource": f"{BASE}/mcp"})
    assert token.status_code == 200, token.text
    return {**token.json(), "client_id": client_id, "code": query["code"][0], "verifier": verifier}


def rpc(web, token, method, params=None, raw=False):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    headers = MCP_HEADERS | ({"Authorization": f"Bearer {token}"} if token else {})
    r = web.post("/mcp", content=json.dumps(body), headers=headers)
    return r if raw else r.json()


def call(web, token, tool, **arguments):
    result = rpc(web, token, "tools/call", {"name": tool, "arguments": arguments})["result"]
    text = result["content"][0]["text"] if result.get("content") else ""
    return result.get("isError", False), (result.get("structuredContent") or (json.loads(text) if not result.get("isError") else text))


# ---------------------------------------------------------------- discovery and sign-in


def test_metadata_points_claude_at_this_server(web):
    resource = web.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == f"{BASE}/mcp" and resource["authorization_servers"] == [BASE]
    assert resource["scopes_supported"] == ["claims"]
    meta = web.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == BASE
    assert meta["authorization_endpoint"] == f"{BASE}/authorize" and meta["token_endpoint"] == f"{BASE}/token"
    assert meta["registration_endpoint"] == f"{BASE}/register" and meta["code_challenge_methods_supported"] == ["S256"]


def test_without_a_token_mcp_says_401_and_where_to_sign_in(web):
    r = rpc(web, None, "tools/list", raw=True)
    assert r.status_code == 401
    assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    bad = rpc(web, "not-a-token", "tools/list", raw=True)
    assert bad.status_code == 401


def test_only_claudes_callback_may_register(web):
    assert register(web).status_code == 201
    assert register(web, "https://evil.example.com/callback").status_code == 400
    # Localhost (the MCP Inspector) only outside production; the tests behave like production.
    assert register(web, "http://localhost:6274/oauth/callback").status_code == 400


def test_a_super_admin_must_allow_it_after_logging_in(db, web):
    client_id = register(web).json()["client_id"]
    _, challenge = pkce()
    approve_url = start(web, client_id, challenge).headers["location"]
    assert approve_url.startswith(f"{BASE}/support/connector/approve?request=")
    path = approve_url.removeprefix(BASE)
    first = web.get(path, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"] == "/login"
    make_user(db, "owner@example.com", role="super_admin", name="Olivia Owner")
    login = web.post("/login", data={"email": "owner@example.com", "password": PASSWORD}, follow_redirects=False)
    assert login.headers["location"] == path  # back to the approval page
    page = web.get(path).text
    assert "data-connector-approve" in page and "data-connector-allow" in page and "can't delete" in page


def test_an_admin_cannot_allow_it(db, web):
    owner(db, web, "admin@example.com", role="admin")
    client_id = register(web).json()["client_id"]
    _, challenge = pkce()
    approve_url = start(web, client_id, challenge).headers["location"]
    assert web.get(approve_url.removeprefix(BASE)).status_code == 403
    request_id = parse_qs(urlparse(approve_url).query)["request"][0]
    assert web.post("/support/connector/approve", data={"request_id": request_id, "action": "approve"},
                    follow_redirects=False).status_code == 403


def test_deny_sends_claude_access_denied(db, web):
    owner(db, web)
    client_id = register(web).json()["client_id"]
    _, challenge = pkce()
    request_id = parse_qs(urlparse(start(web, client_id, challenge).headers["location"]).query)["request"][0]
    back = web.post("/support/connector/approve", data={"request_id": request_id, "action": "deny"},
                    follow_redirects=False)
    assert back.headers["location"].startswith(CALLBACK) and "error=access_denied" in back.headers["location"]


def test_wrong_resource_or_scope_is_refused(db, web):
    client_id = register(web).json()["client_id"]
    _, challenge = pkce()
    other = start(web, client_id, challenge, resource="https://elsewhere.example.com/mcp")
    assert "invalid_target" in other.headers["location"]
    scope = start(web, client_id, challenge, scope="everything")
    assert "error=invalid_scope" in scope.headers["location"]


def test_tokens_codes_and_refresh(db, web):
    tokens = connect(db, web)
    assert tokens["token_type"].lower() == "bearer" and tokens["expires_in"] == 3600 and tokens["scope"] == "claims"
    # Only hashes are stored.
    stored = db.scalars(select(OAuthToken.token_hash)).all()
    assert tokens["access_token"] not in stored and oauth.digest(tokens["access_token"]) in stored
    # A code works once; a wrong PKCE verifier never.
    again = web.post("/token", data={"grant_type": "authorization_code", "code": tokens["code"], "redirect_uri": CALLBACK,
                                     "client_id": tokens["client_id"], "code_verifier": tokens["verifier"]})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    # Refresh: a new pair, and the old refresh token and access token stop working.
    new = web.post("/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                   "client_id": tokens["client_id"]})
    assert new.status_code == 200 and new.json()["refresh_token"] != tokens["refresh_token"]
    reused = web.post("/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                      "client_id": tokens["client_id"]})
    assert reused.status_code == 400 and reused.json()["error"] == "invalid_grant"
    assert rpc(web, tokens["access_token"], "tools/list", raw=True).status_code == 401
    assert rpc(web, new.json()["access_token"], "tools/list", raw=True).status_code == 200


def test_revoking_in_settings_stops_it_at_once(db, web):
    tokens = connect(db, web)
    settings = web.get("/settings").text
    assert "data-claude-connector" in settings and "data-connector-grant" in settings and f"{BASE}/mcp" in settings
    grant = oauth.grants(db)[0]["grant_id"]
    web.post("/support/connector/revoke", data={"grant_id": grant})
    assert rpc(web, tokens["access_token"], "tools/list", raw=True).status_code == 401
    assert "data-connector-none" in web.get("/settings").text


def test_disabling_the_approver_stops_it(db, web):
    tokens = connect(db, web)
    user = db.scalar(select(User).where(User.email == "owner@example.com"))
    user.is_active = False
    db.commit()
    assert rpc(web, tokens["access_token"], "tools/list", raw=True).status_code == 401


# ---------------------------------------------------------------- the tools


def test_the_five_tools_and_no_delete(db, web):
    token = connect(db, web)["access_token"]
    names = {t["name"] for t in rpc(web, token, "tools/list")["result"]["tools"]}
    assert names == {"list_claims", "get_claim", "create_claim", "add_claim_update", "edit_claim"}
    listed = {t["name"]: t for t in rpc(web, token, "tools/list")["result"]["tools"]}
    carrier = listed["create_claim"]["inputSchema"]["properties"]["carrier"]
    assert set(carrier["enum"]) == {"evri", "royal_mail", "yodel", "other"}


def test_create_list_get_update_and_edit(db, web):
    token = connect(db, web)["access_token"]
    error, made = call(web, token, "create_claim", carrier="evri", tracking_number="h01abc 0012345678",
                       platform="ebay", order_id="12-34567-89012", reason="lost", amount_claimed=12.5,
                       shipped_on="2026-12-01", notes="Buyer says not received")
    assert not error and made["created"] and made["claim"]["tracking_number"] == "H01ABC0012345678"
    claim_id = made["claim"]["id"]
    assert made["claim"]["amount_claimed"] == "12.50" and made["claim"]["history"][0]["by"] == "Claude connector"

    _, listed = call(web, token, "list_claims", carrier="evri")
    assert listed["count"] == 1 and listed["claims"][0]["id"] == claim_id
    _, searched = call(web, token, "list_claims", search="0012345")
    assert searched["count"] == 1
    _, none = call(web, token, "list_claims", status="paid")
    assert none["count"] == 0

    _, updated = call(web, token, "add_claim_update", claim_id=claim_id, status="submitted",
                      note="Claim made on Evri's site", date="08/12/2026")
    assert updated["claim"]["status"] == "submitted"
    assert updated["claim"]["history"][0]["note"] == "On 08/12/2026: Claim made on Evri's site"

    _, edited = call(web, token, "edit_claim", claim_id=claim_id, claim_reference="EV-998877", sku="LAMP-01")
    assert edited["claim"]["claim_reference"] == "EV-998877" and edited["claim"]["status"] == "submitted"
    assert edited["claim"]["history"][0]["note"] == "Details edited: sku, claim reference"

    _, got = call(web, token, "get_claim", claim_id=claim_id)
    assert got["order_url"] and got["tracking_url"] and len(got["history"]) == 3
    connector = db.scalar(select(User).where(User.email == CONNECTOR_EMAIL))
    assert connector.name == "Claude connector" and not connector.is_active and connector.password_hash is None
    assert {e.user_id for e in db.scalars(select(CarrierClaimEvent))} == {connector.id}


def test_a_second_claim_for_the_same_parcel_returns_the_first(db, web):
    token = connect(db, web)["access_token"]
    _, first = call(web, token, "create_claim", carrier="royal_mail", tracking_number="AB123456789GB")
    _, again = call(web, token, "create_claim", carrier="royal_mail", tracking_number="ab 123456789 gb")
    assert again["created"] is False and again["duplicate"] is True and again["claim"]["id"] == first["claim"]["id"]
    assert len(db.scalars(select(CarrierClaim)).all()) == 1
    _, other = call(web, token, "create_claim", carrier="evri", tracking_number="AB123456789GB")
    assert other["created"]  # another carrier is another claim


def test_errors_come_back_as_tool_errors(db, web):
    token = connect(db, web)["access_token"]
    error, text = call(web, token, "get_claim", claim_id=999)
    assert error and "no claim 999" in text
    error, text = call(web, token, "create_claim", carrier="other", tracking_number="X1234")
    assert error and "carrier's name" in text
    error, _ = call(web, token, "create_claim", carrier="dhl", tracking_number="X1234")
    assert error  # not one of the carriers


@pytest.mark.parametrize("note, what", [("Buyer is jo@example.com", "an email address"),
                                        ("Call her on 07700 900123", "a phone number"),
                                        ("Left at SW1A 1AA", "a postcode")])
def test_personal_details_are_refused(db, web, note, what):
    token = connect(db, web)["access_token"]
    error, text = call(web, token, "create_claim", carrier="evri", tracking_number="H01X", notes=note)
    assert error and what in text
    _, made = call(web, token, "create_claim", carrier="evri", tracking_number="H01Y")
    error, text = call(web, token, "add_claim_update", claim_id=made["claim"]["id"], note=note)
    assert error and what in text


def test_the_web_form_refuses_personal_details_too(logged_in):
    r = logged_in.post("/support/claims/new", data={"carrier": "evri", "tracking_number": "H01Z", "platform": "ebay",
                                                    "reason": "lost", "status": "not_started",
                                                    "notes": "Buyer jo@example.com", "form_token": "t1"})
    assert "seems to hold an email address" in r.text


def test_each_connection_is_limited_to_60_calls_a_minute(db, web):
    token = connect(db, web)["access_token"]
    grant = oauth.grants(db)[0]["grant_id"]
    for _ in range(60):
        server.CALLS_BY_CONNECTION.hit(grant)
    error, text = call(web, token, "list_claims")
    assert error and "60 a minute" in text


def test_sign_in_endpoints_are_limited_per_address(web):
    for _ in range(20):
        server.SIGN_IN_BY_IP.hit("testclient")
    assert register(web).status_code == 429
