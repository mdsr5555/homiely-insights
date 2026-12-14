"""The Expenses connector's sign-in (OAuth 2.1, as the MCP spec asks), its own and apart from
Support's Carrier claims connector: the MCP library serves authorize, token, register, revoke and
the metadata under /connectors/expenses; this keeps their data (expense_oauth_*) and adds the one
step that matters, a logged-in super admin approving the connection (/expenses/connector/approve).

Only hashes of request ids, codes and tokens are stored. Access tokens last an hour, refresh
tokens 30 days and are replaced at each use. Apps may register only with Claude's own callback
address (and, outside production, a localhost one for the MCP Inspector). A token stops working
as soon as its approval is revoked in Settings → Claude connectors → Expenses, or the super admin who approved it is disabled or
loses the permission.
"""
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta

import anyio.to_thread
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken,
                                      RegistrationError, TokenError, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import User
from app.services.accounts import can
from app.expenses.models import (ExpenseOAuthClient as OAuthClient, ExpenseOAuthCode as OAuthCode,
                                 ExpenseOAuthToken as TokenRow)

SCOPE = "expenses"
PERMISSION = "expenses.connector"
PREFIX = "/connectors/expenses"
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=5)
REQUEST_TTL = timedelta(minutes=10)
MAX_CLIENTS = 20
CLAUDE_CALLBACKS = ("https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback")
LOCALHOST = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?/")
APPROVE_PATH = "/expenses/connector/approve"


def base_url() -> str:
    return get_settings().base_url


def issuer_url() -> str:
    """Its own sign-in server's address (the endpoints are under it)."""
    return base_url() + PREFIX


def resource_url() -> str:
    """The connector's address, the "resource" every token is for."""
    return issuer_url() + "/mcp"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)


def aware(value: datetime) -> datetime:
    """SQLite gives dates back without a time zone; they're all UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def redirect_allowed(uri: str) -> bool:
    if uri in CLAUDE_CALLBACKS:
        return True
    return not get_settings().is_prod and bool(LOCALHOST.match(uri))


def _approver_ok(user: User | None) -> bool:
    return bool(user and user.is_active and user.password_hash and can(user, PERMISSION))


# ---------------------------------------------------------------- the approval step (web pages)


def pending(db: Session, request_id: str) -> tuple[OAuthClient, dict] | None:
    """A sign-in waiting for approval: the app and what it asked for, or None if gone or expired."""
    row = db.get(OAuthCode, digest(request_id or ""))
    if row is None or row.kind != "request" or aware(row.expires_at) < now():
        return None
    return db.get(OAuthClient, row.client_id), json.loads(row.data)


def approve(db: Session, request_id: str, user: User) -> str:
    """A super admin approved: a one-time code for the app, and where to send the browser."""
    found = pending(db, request_id)
    if found is None or not _approver_ok(user):
        raise ValueError("This sign-in has expired. Please start again from Claude.")
    client, data = found
    db.execute(delete(OAuthCode).where(OAuthCode.code_hash == digest(request_id)))
    code = secrets.token_urlsafe(32)
    db.add(OAuthCode(code_hash=digest(code), kind="code", client_id=client.client_id, data=json.dumps(data),
                     user_id=user.id, expires_at=now() + CODE_TTL))
    return construct_redirect_uri(data["redirect_uri"], code=code, state=data.get("state"), iss=issuer_url())


def deny(db: Session, request_id: str) -> str | None:
    found = pending(db, request_id)
    if found is None:
        return None
    db.execute(delete(OAuthCode).where(OAuthCode.code_hash == digest(request_id)))
    return construct_redirect_uri(found[1]["redirect_uri"], error="access_denied", state=found[1].get("state"))


# ---------------------------------------------------------------- approvals (Settings → Claude connectors → Expenses)


def grants(db: Session) -> list[dict]:
    """Each approval still in use: the app, who approved it and when, when it was last renewed."""
    out: dict[str, dict] = {}
    rows = db.scalars(select(TokenRow).where(TokenRow.kind == "refresh").order_by(TokenRow.created_at.desc()))
    for t in rows:
        if aware(t.expires_at) < now() or t.grant_id in out:
            continue
        out[t.grant_id] = {"grant_id": t.grant_id, "app": (t.client.client_name if t.client else None) or "Claude",
                           "approved_by": (t.user.name or t.user.email) if t.user else "a removed user",
                           "approved_at": aware(t.approved_at), "renewed_at": aware(t.created_at),
                           "expires_at": aware(t.expires_at)}
    return list(out.values())


def revoke(db: Session, grant_id: str | None = None) -> int:
    """Revoke one approval (or all of them): its tokens stop working at once."""
    stmt = delete(TokenRow)
    if grant_id is not None:
        stmt = stmt.where(TokenRow.grant_id == grant_id)
    return db.execute(stmt).rowcount or 0


def tidy(db: Session) -> None:
    """Remove expired codes and tokens, and apps that registered but never connected (after a day)."""
    db.execute(delete(OAuthCode).where(OAuthCode.expires_at < now()))
    db.execute(delete(TokenRow).where(TokenRow.expires_at < now()))
    used = select(TokenRow.client_id)
    db.execute(delete(OAuthClient).where(OAuthClient.client_id.not_in(used),
                                         OAuthClient.created_at < now() - timedelta(days=1)))


# ---------------------------------------------------------------- tokens


def _issue(db: Session, client_id: str, grant_id: str, scopes: list[str], resource: str | None, user_id: int | None,
           approved_at: datetime) -> OAuthToken:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    common = dict(grant_id=grant_id, client_id=client_id, scopes=" ".join(scopes), resource=resource, user_id=user_id,
                  approved_at=approved_at)
    db.add(TokenRow(token_hash=digest(access), kind="access", expires_at=now() + ACCESS_TTL, **common))
    db.add(TokenRow(token_hash=digest(refresh), kind="refresh", expires_at=now() + REFRESH_TTL, **common))
    return OAuthToken(access_token=access, token_type="Bearer", expires_in=int(ACCESS_TTL.total_seconds()),
                      refresh_token=refresh, scope=" ".join(scopes))


def access_token(db: Session, token: str) -> AccessToken | None:
    row = db.get(TokenRow, digest(token or ""))
    if row is None or row.kind != "access" or aware(row.expires_at) < now() or not _approver_ok(row.user):
        return None
    return AccessToken(token=token, client_id=row.client_id, scopes=row.scopes.split(),
                       expires_at=int(aware(row.expires_at).timestamp()), resource=row.resource,
                       subject=str(row.user_id), claims={"grant_id": row.grant_id})


class Provider:
    """The MCP library's OAuthAuthorizationServerProvider, kept in the expense_oauth_* tables."""

    @staticmethod
    async def _run(fn, *args):
        def work():
            with session_scope() as db:
                return fn(db, *args)
        return await anyio.to_thread.run_sync(work)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        def load(db: Session):
            row = db.get(OAuthClient, client_id)
            return OAuthClientInformationFull.model_validate_json(row.info) if row else None
        return await self._run(load)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or not all(redirect_allowed(u) for u in uris):
            raise RegistrationError("invalid_redirect_uri", "Only Claude's connector can register here.")

        def save(db: Session):
            tidy(db)
            if (db.scalar(select(func.count()).select_from(OAuthClient)) or 0) >= MAX_CLIENTS:
                raise RegistrationError("invalid_client_metadata", "Too many apps registered; try again tomorrow.")
            db.add(OAuthClient(client_id=client_info.client_id, client_name=(client_info.client_name or "")[:200] or None,
                               info=client_info.model_dump_json()))
        await self._run(save)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") != resource_url():
            raise AuthorizeError("invalid_target", "This server only gives access to its own /mcp.")
        scopes = params.scopes or [SCOPE]
        if any(s != SCOPE for s in scopes):
            raise AuthorizeError("invalid_scope", f"The only scope is {SCOPE!r}.")
        request_id = secrets.token_urlsafe(32)
        data = {"redirect_uri": str(params.redirect_uri), "explicit": params.redirect_uri_provided_explicitly,
                "challenge": params.code_challenge, "state": params.state, "scopes": scopes,
                "resource": resource_url()}

        def save(db: Session):
            db.add(OAuthCode(code_hash=digest(request_id), kind="request", client_id=client.client_id,
                             data=json.dumps(data), expires_at=now() + REQUEST_TTL))
        await self._run(save)
        return f"{base_url()}{APPROVE_PATH}?request={request_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        def load(db: Session):
            row = db.get(OAuthCode, digest(authorization_code or ""))
            if row is None or row.kind != "code" or row.client_id != client.client_id:
                return None
            data = json.loads(row.data)
            return AuthorizationCode(code=authorization_code, scopes=data["scopes"],
                                     expires_at=aware(row.expires_at).timestamp(), client_id=row.client_id,
                                     code_challenge=data["challenge"], redirect_uri=data["redirect_uri"],
                                     redirect_uri_provided_explicitly=data["explicit"], resource=data["resource"],
                                     subject=str(row.user_id))
        return await self._run(load)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code) -> OAuthToken:
        def exchange(db: Session):
            row = db.get(OAuthCode, digest(authorization_code.code))
            if row is None or row.kind != "code":
                raise TokenError("invalid_grant", "The code was already used.")
            user_id = row.user_id
            db.delete(row)
            db.flush()
            if not _approver_ok(db.get(User, user_id)):
                raise TokenError("invalid_grant", "The approval is no longer valid.")
            return _issue(db, client.client_id, secrets.token_hex(16), authorization_code.scopes,
                          authorization_code.resource, user_id, now())
        return await self._run(exchange)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str):
        def load(db: Session):
            row = db.get(TokenRow, digest(refresh_token or ""))
            if row is None or row.kind != "refresh" or row.client_id != client.client_id \
                    or aware(row.expires_at) < now() or not _approver_ok(row.user):
                return None
            return RefreshToken(token=refresh_token, client_id=row.client_id, scopes=row.scopes.split(),
                                expires_at=int(aware(row.expires_at).timestamp()), resource=row.resource,
                                subject=str(row.user_id))
        return await self._run(load)

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token, scopes: list[str]) -> OAuthToken:
        def exchange(db: Session):
            row = db.get(TokenRow, digest(refresh_token.token))
            if row is None or row.kind != "refresh":
                raise TokenError("invalid_grant", "The refresh token was already used.")
            grant_id, user_id, approved_at, resource = row.grant_id, row.user_id, aware(row.approved_at), row.resource
            db.execute(delete(TokenRow).where(TokenRow.grant_id == grant_id))  # the old pair goes
            return _issue(db, client.client_id, grant_id, scopes or refresh_token.scopes, resource, user_id, approved_at)
        return await self._run(exchange)

    async def load_access_token(self, token: str) -> AccessToken | None:
        return await self._run(access_token, token)

    async def revoke_token(self, token) -> None:
        def drop(db: Session):
            row = db.get(TokenRow, digest(token.token))
            if row is not None:
                revoke(db, row.grant_id)
        await self._run(drop)
