"""The Claude connector's MCP server: https://<this app>/mcp (Streamable HTTP), its OAuth endpoints
(/authorize, /token, /register, /revoke and the /.well-known metadata), and the limits in front.

The app's middleware (Middleware below) sends those few paths here and everything else to the
app; main.py's lifespan starts it (start()). Limits: the sign-in endpoints 20 a minute per IP
address, /mcp 120 a minute per IP address, and each connection 60 tool calls a minute.
"""
import contextlib
from typing import Annotated, Literal
from urllib.parse import urlparse

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.responses import JSONResponse

from app.config import get_settings
from app.db import session_scope
from app.services.ratelimit import RateLimiter
from app.support.connector import oauth, tools

OAUTH_PATHS = frozenset({"/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server"})
PATHS = OAUTH_PATHS | {"/mcp", "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"}
SIGN_IN_BY_IP = RateLimiter(20, 60)
MCP_BY_IP = RateLimiter(120, 60)
CALLS_BY_CONNECTION = RateLimiter(60, 60)
LIMITS = (SIGN_IN_BY_IP, MCP_BY_IP, CALLS_BY_CONNECTION)

INSTRUCTIONS = """Homiely's Carrier claims: claims made with Evri, Royal Mail, Yodel or another carrier for a
lost, damaged or late parcel. Use list_claims to find claims, get_claim for one claim's details and history,
create_claim to add one (it refuses a second claim for the same tracking number and carrier and returns the
existing one), add_claim_update for a status change or a note, edit_claim to correct details. Claims can't
be deleted. Keep to references: never put a buyer's name, address, email or phone number in a claim."""

Carrier = Literal["evri", "royal_mail", "yodel", "other"]
Platform = Literal["ebay", "amazon", "tiktok", "website", "temu", "other"]
Reason = Literal["lost", "damaged", "late", "wrong_address", "other"]
Status = Literal["not_started", "submitted", "waiting", "info_requested", "approved", "paid", "rejected"]
View = Literal["open", "follow_up", "closed", "all"]
Day = Annotated[str | None, Field(description="A date, 25/12/2026 or 2026-12-25")]
Money = Annotated[float | None, Field(description="Pounds, e.g. 12.50", ge=0)]

_state: dict = {"server": None, "app": None, "running": False}


def _call(fn, *args, **kwargs):
    """One tool call: within this connection's limit, in its own database transaction."""
    token = get_access_token()
    key = (token.claims or {}).get("grant_id") if token else None
    key = key or "unknown"
    if CALLS_BY_CONNECTION.blocked(key):
        raise ToolError("Too many requests from this connection: at most 60 a minute. Please wait a minute.")
    CALLS_BY_CONNECTION.hit(key)
    try:
        with session_scope() as db:
            return fn(db, *args, **kwargs)
    except tools.ToolProblem as exc:
        raise ToolError(str(exc)) from exc


def build() -> MCPServer:
    base = oauth.base_url()
    server = MCPServer(
        name="Homiely Carrier claims", instructions=INSTRUCTIONS,
        auth_server_provider=oauth.Provider(),
        auth=AuthSettings(
            issuer_url=base, resource_server_url=oauth.resource_url(), validate_token_resource=True,
            required_scopes=[oauth.SCOPE], revocation_options=RevocationOptions(enabled=True),
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[oauth.SCOPE],
                                                                  default_scopes=[oauth.SCOPE])),
    )
    read_only = {"readOnlyHint": True, "destructiveHint": False}
    writes = {"readOnlyHint": False, "destructiveHint": False}

    @server.tool(annotations=read_only)
    def list_claims(carrier: Carrier | None = None, status: Status | None = None, view: View = "open",
                    search: Annotated[str, Field(description="Part of a tracking number, order ID, claim reference or SKU")] = "",
                    limit: Annotated[int, Field(ge=1, le=200)] = 50) -> dict:
        """List carrier claims, follow-ups due first. view: open (default), follow_up (follow-up date
        reached), closed (paid or rejected) or all."""
        return _call(tools.list_claims, carrier, status, view, search, limit)

    @server.tool(annotations=read_only)
    def get_claim(claim_id: int) -> dict:
        """One claim's details, links and full history."""
        return _call(tools.get_claim, claim_id)

    @server.tool(annotations=writes | {"idempotentHint": True})
    def create_claim(carrier: Carrier, tracking_number: str, platform: Platform = "ebay", reason: Reason = "lost",
                     status: Status = "not_started", order_id: str | None = None, sku: str | None = None,
                     carrier_name: Annotated[str | None, Field(description="Only for carrier 'other'")] = None,
                     claim_reference: Annotated[str | None, Field(description="The carrier's own claim number")] = None,
                     order_url: Annotated[str | None, Field(description="https:// link, only when the platform has none")] = None,
                     item_value: Money = None, amount_claimed: Money = None, shipped_on: Day = None,
                     submitted_on: Day = None, follow_up_on: Day = None, notes: str | None = None) -> dict:
        """Add a claim. If this carrier already has a claim for the tracking number, nothing is added and
        the existing claim is returned (duplicate: true)."""
        values = dict(carrier=carrier, tracking_number=tracking_number, platform=platform, reason=reason,
                      status=status, order_id=order_id, sku=sku, carrier_name=carrier_name,
                      claim_reference=claim_reference, order_url=order_url, item_value=item_value,
                      amount_claimed=amount_claimed, shipped_on=shipped_on, submitted_on=submitted_on,
                      follow_up_on=follow_up_on, notes=notes)
        return _call(tools.create_claim, values)

    @server.tool(annotations=writes)
    def add_claim_update(claim_id: int, status: Status | None = None, note: str | None = None,
                         date: Annotated[str | None, Field(description="When it happened (goes before the note)")] = None) -> dict:
        """Add to a claim's history: a new status, a note, or both. Paid or rejected closes the claim."""
        return _call(tools.add_claim_update, claim_id, status, note, date)

    @server.tool(annotations=writes | {"idempotentHint": True})
    def edit_claim(claim_id: int, carrier: Carrier | None = None, carrier_name: str | None = None,
                   tracking_number: str | None = None, platform: Platform | None = None, order_id: str | None = None,
                   order_url: str | None = None, sku: str | None = None, reason: Reason | None = None,
                   claim_reference: str | None = None, item_value: Money = None, amount_claimed: Money = None,
                   amount_paid: Money = None, shipped_on: Day = None, submitted_on: Day = None,
                   follow_up_on: Day = None, resolved_on: Day = None, notes: str | None = None) -> dict:
        """Correct a claim's details: only what's given changes. Use add_claim_update to change the status."""
        changes = {k: v for k, v in locals().items() if k in tools.EDITABLE}
        return _call(tools.edit_claim, claim_id, changes)

    return server


def _security() -> TransportSecuritySettings:
    host = urlparse(oauth.base_url()).netloc
    hosts, origins = [host], [oauth.base_url(), "https://claude.ai", "https://claude.com"]
    if not get_settings().is_prod:
        hosts += ["localhost:*", "127.0.0.1:*"]
        origins += ["http://localhost:*", "http://127.0.0.1:*"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def _make() -> None:
    server = build()
    _state["server"] = server
    _state["app"] = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=_security())
    _state["running"] = False


@contextlib.asynccontextmanager
async def running():
    """main.py's lifespan: a fresh server each time the app starts (tests start it many times)."""
    _make()
    async with _state["server"].session_manager.run():
        _state["running"] = True
        try:
            yield
        finally:
            _state["running"] = False


def _ip(scope) -> str:
    client = scope.get("client")
    return client[0] if client else "unknown"


class Middleware:
    """Sends the connector's paths to the MCP server, with the limits; everything else to the app."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path not in PATHS:
            return await self.app(scope, receive, send)
        if get_settings().is_prod and scope.get("scheme") != "https":
            return await JSONResponse({"error": "invalid_request", "error_description": "HTTPS only"}, 403)(scope, receive, send)
        limiter = SIGN_IN_BY_IP if path in OAUTH_PATHS else MCP_BY_IP
        ip = _ip(scope)
        if limiter.blocked(ip):
            return await JSONResponse({"error": "too_many_requests", "error_description": "Please wait a minute."},
                                      429, headers={"Retry-After": "60"})(scope, receive, send)
        limiter.hit(ip)
        if _state["app"] is None:
            _make()
        if path == "/mcp" and not _state["running"]:
            return await JSONResponse({"error": "starting"}, 503)(scope, receive, send)
        return await _state["app"](scope, receive, send)
