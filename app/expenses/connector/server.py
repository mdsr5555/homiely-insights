"""The Expenses connector's MCP server: https://<this app>/connectors/expenses/mcp (Streamable HTTP),
with its own OAuth sign-in under /connectors/expenses (authorize, token, register, revoke) and the
/.well-known metadata, apart from Support's Carrier claims connector (/mcp), so either module can
be removed alone.

The middleware (Middleware below) sends those paths here and everything else on; main.py's
lifespan starts it (running()). Limits: the sign-in endpoints 20 a minute per IP address, the
connector 120 a minute per IP address, and each connection 60 tool calls a minute.
"""
import contextlib
from typing import Annotated, Any, Literal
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
from app.expenses.connector import oauth, tools
from app.models import User
from app.services.ratelimit import RateLimiter

PREFIX = oauth.PREFIX
SIGN_IN = frozenset({"/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server"})
AS_METADATA = "/.well-known/oauth-authorization-server"
RESOURCE_METADATA = "/.well-known/oauth-protected-resource" + PREFIX + "/mcp"
SIGN_IN_BY_IP = RateLimiter(20, 60)
MCP_BY_IP = RateLimiter(120, 60)
CALLS_BY_CONNECTION = RateLimiter(60, 60)
LIMITS = (SIGN_IN_BY_IP, MCP_BY_IP, CALLS_BY_CONNECTION)

INSTRUCTIONS = """Homiely's Expenses (Reports → Expenses): subscriptions and memberships, purchases (from Amazon,
eBay or elsewhere), contractors and their payments, loans and their repayments, and credit cards (only
the last 4 digits; never a full card number, CVV or bank details). Start with expense_options for the
fields, departments and cards. list_expenses and get_expense read; add_expense and update_expense add or
correct (only the fields given change); add_contractor_payment and add_loan_repayment record money paid;
monthly_totals summarises. Amounts keep their own currency and are never converted. Nothing can be
deleted, archived, exported or emailed from here."""

Kind = Literal["subscriptions", "purchases", "contractors", "loans", "cards"]
Day = Annotated[str | None, Field(description="A date, 2026-12-25 or 25/12/2026")]
Fields = Annotated[dict[str, Any], Field(description="Field names and values, as expense_options lists them "
                                                     "(department by name, card by its last 4 digits)")]

_state: dict = {"server": None, "app": None, "running": False}


def _call(fn, *args, **kwargs):
    """One tool call: within this connection's limit, in its own transaction, as the approver allows."""
    token = get_access_token()
    key = ((token.claims or {}).get("grant_id") if token else None) or "unknown"
    if CALLS_BY_CONNECTION.blocked(key):
        raise ToolError("Too many requests from this connection: at most 60 a minute. Please wait a minute.")
    CALLS_BY_CONNECTION.hit(key)
    try:
        with session_scope() as db:
            approver = db.get(User, int(token.subject)) if token and str(token.subject or "").isdigit() else None
            return fn(db, approver, *args, **kwargs)
    except tools.ToolProblem as exc:
        raise ToolError(str(exc)) from exc


def build() -> MCPServer:
    server = MCPServer(
        name="Homiely Expenses", instructions=INSTRUCTIONS,
        auth_server_provider=oauth.Provider(),
        auth=AuthSettings(
            issuer_url=oauth.issuer_url(), resource_server_url=oauth.resource_url(), validate_token_resource=True,
            required_scopes=[oauth.SCOPE], revocation_options=RevocationOptions(enabled=True),
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[oauth.SCOPE],
                                                                  default_scopes=[oauth.SCOPE])),
    )
    read_only = {"readOnlyHint": True, "destructiveHint": False}
    writes = {"readOnlyHint": False, "destructiveHint": False}

    @server.tool(annotations=read_only)
    def expense_options() -> dict:
        """The fields of each kind (with their choices), the departments, the cards and the currencies."""
        return _call(tools.expense_options)

    @server.tool(annotations=read_only)
    def list_expenses(kind: Kind, search: Annotated[str, Field(description="Part of a name, seller, lender…")] = "",
                      archived: bool = False, department: str = "",
                      date_from: Annotated[Day, Field(description="Purchases only: bought on or after")] = None,
                      date_to: Annotated[Day, Field(description="Purchases only: bought on or before")] = None,
                      limit: Annotated[int, Field(ge=1, le=200)] = 50) -> dict:
        """List one kind of expense (current ones, or archived), with its computed columns (a month,
        next renewal, paid so far, outstanding…)."""
        return _call(tools.list_expenses, kind, search, archived, department, date_from, date_to, limit)

    @server.tool(annotations=read_only)
    def get_expense(kind: Kind, id: int) -> dict:
        """One expense in full: notes, a contractor's payments, a loan's repayments, and its history."""
        return _call(tools.get_expense, kind, id)

    @server.tool(annotations=writes)
    def add_expense(kind: Kind, fields: Fields) -> dict:
        """Add a subscription, purchase, contractor, loan or card (see expense_options for the fields)."""
        return _call(tools.add_expense, kind, fields)

    @server.tool(annotations=writes | {"idempotentHint": True})
    def update_expense(kind: Kind, id: int, fields: Fields) -> dict:
        """Correct an expense: only the fields given change."""
        return _call(tools.update_expense, kind, id, fields)

    @server.tool(annotations=writes)
    def add_contractor_payment(contractor_id: int, date: Day, amount: Annotated[str, Field(description="e.g. 150.00")],
                               currency: str | None = None, reference: str | None = None,
                               notes: str | None = None) -> dict:
        """Record a payment to a contractor (currency: the contractor's own unless given)."""
        return _call(tools.add_contractor_payment, contractor_id, date, amount, currency, reference, notes)

    @server.tool(annotations=writes)
    def add_loan_repayment(loan_id: int, date: Day, amount: Annotated[str, Field(description="e.g. 500.00")],
                           notes: str | None = None) -> dict:
        """Record a repayment of a loan (in the loan's currency; not more than is outstanding)."""
        return _call(tools.add_loan_repayment, loan_id, date, amount, notes)

    @server.tool(annotations=read_only)
    def monthly_totals(months: Annotated[int, Field(ge=1, le=24)] = 6) -> dict:
        """Purchases and contractor payments by month, subscriptions a month by department, renewals in the
        next 30 days, loans outstanding and card promotions ending, each per currency."""
        return _call(tools.monthly_totals, months)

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


def inner_path(path: str) -> str | None:
    """The MCP server's own path for one of ours (its routes have no prefix), or None if not ours."""
    if path.startswith(PREFIX + "/"):
        inner = path[len(PREFIX):]
        return inner if inner in SIGN_IN or inner == "/mcp" else None
    if path == AS_METADATA + PREFIX:  # RFC 8414: the issuer's path after the well-known part
        return AS_METADATA
    if path == RESOURCE_METADATA:
        return RESOURCE_METADATA
    return None


def _ip(scope) -> str:
    client = scope.get("client")
    return client[0] if client else "unknown"


class Middleware:
    """Sends the Expenses connector's paths to its MCP server, with the limits; the rest on."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        inner = inner_path(scope.get("path", "")) if scope["type"] == "http" else None
        if inner is None:
            return await self.app(scope, receive, send)
        if get_settings().is_prod and scope.get("scheme") != "https":
            return await JSONResponse({"error": "invalid_request", "error_description": "HTTPS only"}, 403)(scope, receive, send)
        limiter = SIGN_IN_BY_IP if inner in SIGN_IN else MCP_BY_IP
        ip = _ip(scope)
        if limiter.blocked(ip):
            return await JSONResponse({"error": "too_many_requests", "error_description": "Please wait a minute."},
                                      429, headers={"Retry-After": "60"})(scope, receive, send)
        limiter.hit(ip)
        if _state["app"] is None:
            _make()
        if inner == "/mcp" and not _state["running"]:
            return await JSONResponse({"error": "starting"}, 503)(scope, receive, send)
        scope = dict(scope, path=inner, raw_path=inner.encode())
        return await _state["app"](scope, receive, send)
