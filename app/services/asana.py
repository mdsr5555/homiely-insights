"""Asana: a "Source: …" task for whoever is finding the supplier for a new order.

Configured with ASANA_PAT, ASANA_WORKSPACE_GID and ASANA_PROJECT_GID. Asana never blocks
an order: if it isn't set up or a call fails, the order is saved anyway and the problem is
stored on it (`asana_error`), with a "Retry Asana" button on the order page.
"""
import logging
from typing import Any

import requests

from app.config import get_settings
from app.models import PurchaseOrder

log = logging.getLogger(__name__)

API = "https://app.asana.com/api/1.0"
TIMEOUT_SECONDS = 15


class AsanaError(RuntimeError):
    """A problem talking to Asana; the message is shown on the order page."""


def configured() -> bool:
    return get_settings().asana_configured


def _request(method: str, path: str, data: dict[str, Any] | None = None, params: dict | None = None) -> dict:
    """One Asana API call; returns its "data". Tests replace this function."""
    token = get_settings().asana_pat.get_secret_value().strip()
    try:
        response = requests.request(
            method,
            API + path,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            json={"data": data} if data is not None else None,
            params=params,
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        raise AsanaError(f"Couldn't reach Asana ({type(exc).__name__}).") from exc
    if response.status_code >= 400:
        try:
            message = response.json()["errors"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            message = response.reason or "unknown error"
        raise AsanaError(f"Asana said {response.status_code}: {message}"[:300])
    try:
        return response.json().get("data") or {}
    except ValueError as exc:
        raise AsanaError("Asana sent back something unexpected.") from exc


def _sku_list(order: PurchaseOrder) -> str:
    return ", ".join(f"{line.sku.seller_sku} × {line.units:,}" for line in order.lines)


def task_name(order: PurchaseOrder) -> str:
    """Source: PO-2026-004 – BPB-2P-R × 200 (every SKU when there are several)."""
    return f"Source: {order.po_number} – {_sku_list(order)}"[:250]


def task_notes(order: PurchaseOrder, link: str) -> str:
    lines = [f"Find a supplier for {order.po_number}.", "", "SKUs:"]
    lines += [f"- {line.sku.seller_sku} × {line.units:,}" + (f" ({line.sku.title})" if line.sku.title else "")
              for line in order.lines]
    targets = []
    if order.target_unit_price is not None:
        targets.append(f"Target unit price: {order.target_unit_price.normalize():f}")
    if order.target_date:
        targets.append(f"Target date: {order.target_date:%d %b %Y}")
    if targets:
        lines += ["", *targets]
    if order.notes:
        lines += ["", "Notes:", order.notes]
    lines += ["", f"Order: {link}"]
    return "\n".join(lines)


def _assignee_gid(email: str) -> str | None:
    """The Asana user with this email, or None if they aren't in Asana."""
    try:
        return _request("GET", f"/users/{email}", params={"workspace": get_settings().asana_workspace_gid})["gid"]
    except (AsanaError, KeyError):
        return None


def create_task(order: PurchaseOrder) -> str | None:
    """Make the task and store it on the order. Never raises: problems go into
    `order.asana_error`, which is returned (None when all went well)."""
    settings = get_settings()
    if not settings.asana_configured:
        order.asana_error = "Asana isn't set up (ASANA_PAT, ASANA_WORKSPACE_GID and ASANA_PROJECT_GID in .env)."
        return order.asana_error
    link = f"{settings.base_url}/orders/{order.id}"
    data: dict[str, Any] = {
        "name": task_name(order),
        "notes": task_notes(order, link),
        "workspace": settings.asana_workspace_gid,
        "projects": [settings.asana_project_gid],
    }
    if order.target_date:
        data["due_on"] = order.target_date.isoformat()
    unassigned = None
    if order.assignee is not None:
        gid = _assignee_gid(order.assignee.email)
        if gid:
            data["assignee"] = gid
        else:
            unassigned = f"The task was made, but {order.assignee.email} isn't in Asana, so it has no assignee."
    try:
        task = _request("POST", "/tasks", data, params={"opt_fields": "permalink_url"})
    except AsanaError as exc:
        log.warning("Asana task for %s failed: %s", order.po_number, exc)
        order.asana_error = str(exc)
        return order.asana_error
    order.asana_task_gid = str(task.get("gid") or "") or None
    order.asana_task_url = task.get("permalink_url") or (
        f"https://app.asana.com/0/{settings.asana_project_gid}/{order.asana_task_gid}" if order.asana_task_gid else None
    )
    order.asana_error = unassigned
    return unassigned


def complete_task(order: PurchaseOrder, by: str) -> str | None:
    """Comment that the order moved to production, and tick the task off. Returns a warning
    if that failed (the order still moves on)."""
    if not order.asana_task_gid or not configured():
        return None
    supplier = order.supplier.name if order.supplier else "a supplier"
    text = f"{order.po_number} moved to production by {by}, with {supplier}."
    if order.expected_ready_date:
        text += f" Expected ready {order.expected_ready_date:%d %b %Y}."
    try:
        _request("POST", f"/tasks/{order.asana_task_gid}/stories", {"text": text})
        _request("PUT", f"/tasks/{order.asana_task_gid}", {"completed": True})
    except AsanaError as exc:
        log.warning("Asana update for %s failed: %s", order.po_number, exc)
        return f"The order moved to production, but the Asana task wasn't updated: {exc}"
    return None


def delete_task(order: PurchaseOrder) -> str | None:
    """Delete the order's Asana task (when the order is deleted). Returns a warning, with
    the task's link, if that didn't work; the order is deleted either way."""
    if not order.asana_task_gid:
        return None
    link = order.asana_task_url or f"task {order.asana_task_gid}"
    if not configured():
        return f"Asana isn't set up, so its task wasn't deleted. Delete it yourself: {link}"
    try:
        _request("DELETE", f"/tasks/{order.asana_task_gid}")
    except AsanaError as exc:
        log.warning("Deleting the Asana task for %s failed: %s", order.po_number, exc)
        return f"The Asana task wasn't deleted ({exc}). Delete it yourself: {link}"
    return None
