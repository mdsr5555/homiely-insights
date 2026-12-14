"""FastAPI app: middleware, routes and the health check."""
from pathlib import Path
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import auth
from app.config import get_settings
from app.db import get_engine
from app.expenses import routes as expense_routes
from app.expenses.connector import routes as expense_connector_routes
from app.expenses.connector import server as expense_connector
from app.hr import directory as hr_directory
from app.hr import routes as hr_routes
from app.support import public_routes as support_public_routes
from app.support import routes as support_routes
from app.support.connector import routes as connector_routes
from app.support.connector import server as connector
from app.routes import (
    amazon_ads,
    connected,
    amazon_shipments,
    access,
    coming_soon,
    doc_templates,
    reports,
    logo,
    notifications,
    orders,
    overview,
    products,
    product_cost,
    product_images,
    catalogue,
    help,
    ebay,
    returns,
    settings,
    shipments,
    skus,
    stock,
    suppliers,
    tags,
    users,
)
from app.templating import templates

_session_secret = get_settings().session_secret.get_secret_value()
if len(_session_secret) < 32:
    raise RuntimeError("SESSION_SECRET must be set to at least 32 random characters (see README)")

@contextlib.asynccontextmanager
async def lifespan(_app):
    async with connector.running(), expense_connector.running():  # the Claude connectors' MCP servers
        yield


app = FastAPI(title="Homiely Insights", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

class OAuthAccessLogFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args)==5 and '/ebay/callback' in str(record.args[2]):
            values=list(record.args);values[2]=str(values[2]).split('?')[0];record.args=tuple(values)
        return True

logging.getLogger('uvicorn.access').addFilter(OAuthAccessLogFilter())
app.add_middleware(
    SessionMiddleware,
    secret_key=_session_secret,
    session_cookie="homiely_session",
    max_age=30 * 24 * 3600,
    same_site="lax",
    https_only=True,  # browsers still accept this on http://localhost
)
# The Claude connector: /mcp and its OAuth paths go to its MCP server (app/support/connector).
app.add_middleware(connector.Middleware)
# The Expenses connector: /connectors/expenses/… to its own MCP server (app/expenses/connector).
app.add_middleware(expense_connector.Middleware)


@app.exception_handler(StarletteHTTPException)
async def friendly_errors(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "not_found.html", {}, status_code=404)
    if exc.status_code == 403:
        return templates.TemplateResponse(request, "forbidden.html", {}, status_code=403)
    return await http_exception_handler(request, exc)


app.include_router(auth.router)
app.include_router(logo.router)
app.include_router(product_images.router)
app.include_router(overview.router)
app.include_router(stock.router)
app.include_router(products.router)
app.include_router(product_cost.router)
app.include_router(catalogue.router)
app.include_router(help.router)
app.include_router(ebay.router)
app.include_router(coming_soon.router)
app.include_router(skus.router)
app.include_router(settings.router)
app.include_router(doc_templates.router)
app.include_router(reports.router)
app.include_router(amazon_ads.router)  # Amazon Ads connection (Connected accounts → Amazon)
app.include_router(connected.router)  # Connected accounts (account menu)
app.include_router(hr_routes.router)  # HR Management (app/hr), its own module
app.include_router(hr_directory.router)  # HR Management → Departments and Accountants
app.include_router(expense_connector_routes.router)  # the Expenses connector's approval and Revoke
app.include_router(expense_routes.router)  # Reports → Expenses (app/expenses), its own module
app.include_router(connector_routes.router)  # the Claude connector's approval and Revoke
app.include_router(support_routes.router)  # Support (app/support), its own module
app.include_router(support_public_routes.router)  # eBay's account deletion notifications (no login)
app.include_router(users.router)
app.include_router(access.router)
app.include_router(notifications.router)
app.include_router(amazon_shipments.router)  # /shipments/amazon, before /shipments/{id}
app.include_router(shipments.router)
app.include_router(returns.router)
app.include_router(orders.router)
app.include_router(suppliers.router)
app.include_router(tags.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    logging.getLogger(__name__).error('Unhandled server error on %s (%s)',request.url.path,type(exc).__name__,exc_info=True)
    return templates.TemplateResponse(request,'server_error.html',{},status_code=500)


@app.get("/health")
def health() -> dict[str, str]:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}
