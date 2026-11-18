"""Asana: one task per order, from Finding supplier to Completed.

The task ("Source: …") is made when an order is created, for whoever is finding the
supplier. The app comments on it at every stage: submitted (supplier, incoterm, lines, total,
ready date), ready for shipment, each shipment created or changed (with every destination),
each destination received, and completed (a summary). Its description keeps an up-to-date
"Shipments" section. If the project has sections named like the order statuses ("In
production", "Ready for shipment", …), the task moves to the matching one.

The task is ticked off, and moved to the project's Done section (ASANA_DONE_SECTION, or a
section called "Done" or "Completed", ignoring case), only when the order is really finished
(`task_done`): Completed, with every shipment / delivery received or a shortfall recorded.
Never at an earlier step, nor for a cancelled order or one forced to Completed for testing.

Configured with ASANA_PAT, ASANA_WORKSPACE_GID and ASANA_PROJECT_GID. Asana never blocks an
order: if it isn't set up or a call fails, the problem is stored on the order
(`asana_error`) with a "Retry Asana" button, and comments that didn't go are kept
(`asana_pending`) and sent on the retry.
"""
import json
import logging
from decimal import Decimal
from typing import Any

import requests

from app.config import get_settings
from app.models import CURRENCY_SYMBOLS, ORDER_STATUSES, PurchaseOrder, Shipment, ShipmentLeg

log = logging.getLogger(__name__)

API = "https://app.asana.com/api/1.0"
TIMEOUT_SECONDS = 15
# Section names that count as "Done" when ASANA_DONE_SECTION isn't set (ignoring case).
DONE_SECTIONS = ("done", "completed")


def task_done(order: PurchaseOrder) -> bool:
    """Should the order's task be ticked off? Once the order is Completed with every unit
    planned on shipments (DDP: delivery destinations), or completed with a recorded shortfall.
    Re-opened if the order moves back."""
    if order.status != "completed":
        return False
    if order.shortfall_reason:
        return True
    from app.services.completion import completion_problems  # avoid an import loop

    return not completion_problems(order)


class AsanaError(RuntimeError):
    """A problem talking to Asana; the message is shown on the order page."""


def configured() -> bool:
    return get_settings().asana_configured


def _request(method: str, path: str, data: dict[str, Any] | None = None, params: dict | None = None) -> Any:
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


# ---------------------------------------------------------------- what the task says


def _link(order: PurchaseOrder) -> str:
    return f"{get_settings().base_url}/orders/{order.id}"


def _money(order: PurchaseOrder, value: Decimal | None) -> str:
    return f"{CURRENCY_SYMBOLS.get(order.currency or '', '')}{(value or Decimal('0')):,.2f}"


def _price(order: PurchaseOrder, value: Decimal | None) -> str:
    if value is None:
        return "–"
    return f"{CURRENCY_SYMBOLS.get(order.currency or '', '')}{value:,.2f}"


def _date(value) -> str:
    return f"{value:%d/%m/%Y}" if value else "–"


def _sku_list(order: PurchaseOrder) -> str:
    return ", ".join(f"{line.display_sku} × {line.units:,}" for line in order.lines)


def task_name(order: PurchaseOrder) -> str:
    """Source: PO-2026-004 – BPB-2P-R × 200 (every SKU when there are several)."""
    return f"Source: {order.po_number} – {_sku_list(order)}"[:250]


def task_notes(order: PurchaseOrder, link: str) -> str:
    lines = [f"Find a supplier for {order.po_number}.", "", "SKUs:"]
    for line in order.lines:
        text = f"- {line.display_sku} × {line.units:,}" + (f" ({line.sku.title})" if line.sku.title else "")
        if line.target_unit_price is not None:
            text += f", target unit price ${line.target_unit_price:,.2f}"
        lines.append(text)
    targets = []
    if order.target_date:
        targets.append(f"Target date: {order.target_date:%d/%m/%Y}")
    if targets:
        lines += ["", *targets]
    if order.notes:
        lines += ["", "Notes:", order.notes]
    lines += ["", f"Order: {link}"]
    return "\n".join(lines)


def _units(lines) -> str:
    return ", ".join(f"{getattr(line, 'display_sku', line.sku.display_sku)} × {line.units:,}" for line in lines) or "no units"


def shipments_section(order: PurchaseOrder) -> str:
    """The description's up-to-date "Shipments" (or, for DDP, "Deliveries") section."""
    if order.is_ddp:
        rows = ["Deliveries (DDP, the supplier delivers):"]
        for d in order.ddp_destinations:
            state = "received" if d.received else "on the way"
            fba = f", {d.fba_shipment_id}" if d.fba_shipment_id else ""
            rows.append(f"- {d.destination_label}{fba} ({state}): {_units(d.lines)}")
        if len(rows) == 1:
            rows.append("- none yet")
        return "\n".join(rows)
    rows = ["Shipments:"]
    for shipment in order.shipments:
        legs = "; ".join(f"{leg.destination_label} {leg.total_units:,} units ({leg.status_label.lower()}, ETA {_date(leg.eta)})"
                         for leg in shipment.legs)
        rows.append(f"- {shipment.shipment_number} ({shipment.status_label}): {legs}")
    if len(rows) == 1:
        rows.append("- none yet")
    return "\n".join(rows)


def full_notes(order: PurchaseOrder) -> str:
    return task_notes(order, _link(order)) + "\n\n" + shipments_section(order)


def submitted_comment(order: PurchaseOrder, by: str) -> str:
    rows = [f"{order.po_number} submitted and now in production (by {by})."]
    rows.append(f"Supplier: {order.supplier.name if order.supplier else '–'}")
    rows.append(f"Incoterm: {order.incoterm or '–'}")
    rows.append("Lines:")
    for line in order.lines:
        text = f"- {line.display_sku} × {line.units:,} at {_price(order, line.unit_price)} = {_money(order, line.line_total)}"
        if line.target_unit_price is not None:
            text += f" (target ${line.target_unit_price:,.2f})"
        rows.append(text)
    if order.labelling_fee:
        rows.append(f"Labelling fee: {_money(order, order.labelling_fee_amount)}")
    if order.platform_fee_amount:
        percent = f" ({order.platform_fee.normalize():f}% of the goods)" if order.platform_fee_type == "percent" else ""
        rows.append(f"Platform fee: {_money(order, order.platform_fee_amount)}{percent}")
    if order.sample_cost:
        rows.append(f"Sample cost: {_money(order, order.sample_cost)}")
    rows += charge_rows(order)
    rows.append(f"Total: {_money(order, order.total_value)} ({order.currency})")
    if order.alibaba_url:
        rows.append(f"Alibaba order: {order.alibaba_url}")
    rows.append(f"Expected ready: {_date(order.expected_ready_date)}" + (" (estimated, deposit not yet paid)" if order.ready_is_estimate else ""))
    rows.append(f"Order: {_link(order)}")
    return "\n".join(rows)


def charge_rows(order: PurchaseOrder) -> list[str]:
    """The order's VAT and miscellaneous charges, only those it has."""
    rows = []
    if order.vat_enabled and order.vat_amount:
        rows.append(f"VAT: {_money(order, order.vat_amount)}")
    if order.misc_enabled and order.misc_amount:
        what = f" ({order.misc_description})" if order.misc_description else ""
        rows.append(f"Miscellaneous charges: {_money(order, order.misc_amount)}{what}")
    return rows


def total_comment(order: PurchaseOrder, before, by: str) -> str:
    """An edit changed the order total (fees, VAT, miscellaneous charges or prices)."""
    rows = [f"Order total now {_money(order, order.total_value)} ({order.currency}), was {_money(order, before)} (updated by {by})."]
    rows += charge_rows(order)
    rows.append(f"Deposit {_money(order, order.deposit_amount)} · Balance {_money(order, order.balance_amount)}")
    return "\n".join(rows)


def ready_comment(order: PurchaseOrder, by: str) -> str:
    text = f"{order.po_number} is ready for shipment (by {by})."
    if order.is_ddp:
        text += f" DDP: the supplier dispatches {_date(order.ddp_dispatch_date)}, ETA {_date(order.ddp_eta)}."
    return text


def _leg_rows(leg: ShipmentLeg, n: int) -> list[str]:
    rows = [f"Destination {n}: {leg.destination_label}"]
    if leg.address:
        rows.append("  Address: " + ", ".join(part.strip() for part in leg.address.splitlines() if part.strip()))
    if leg.is_amazon:
        rows.append(f"  FBA shipment ID: {leg.fba_shipment_id or 'missing'}")
    rows.append(f"  Units: {_units(leg.lines)}")
    if leg.cartons:
        rows.append(f"  Cartons: {leg.total_cartons:,} ({leg.total_weight:,.2f} kg, {leg.total_cbm:.3f} m³)")
        for c in leg.contents:
            rows.append(f"  - {c.cartons:,} × {c.carton_type.label} ({c.units:,} units)")
    if leg.misc_amount is not None:
        rows.append(f"  Miscellaneous charges: USD {leg.misc_amount:,.2f} ({leg.misc_description})")
    tracking = ", ".join(t.number for t in leg.tracking)
    rows.append(f"  Tracking: {tracking or '–'}" + (f" ({leg.courier_label})" if leg.courier_label else ""))
    rows.append(f"  ETA: {_date(leg.eta)}")
    return rows


def shipment_comment(shipment: Shipment, by: str, created: bool) -> str:
    rows = [f"Shipment {shipment.shipment_number} {'created' if created else 'updated'} (by {by})."]
    mode = shipment.transport_mode.title() if shipment.transport_mode else "–"
    vessel = " / ".join(x for x in (shipment.vessel, shipment.voyage) if x) or "–"
    rows.append(f"Mode: {mode} · Vessel: {vessel} · Dispatch: {_date(shipment.dispatch_date)}")
    if shipment.alibaba_url:
        rows.append(f"Alibaba: {shipment.alibaba_url}")
    if shipment.freight_paid:
        rows.append(f"Freight paid on {_date(shipment.freight_paid_on)}")
    for n, leg in enumerate(shipment.legs, 1):
        rows += _leg_rows(leg, n)
    return "\n".join(rows)


def received_comment(number: str, destination: str, received: int, units: int, shortfalls: list[str], by: str) -> str:
    text = f"{number} {destination} received (by {by}): {received:,} of {units:,} units."
    if shortfalls:
        text += " Shortfall: " + "; ".join(shortfalls) + "."
    return text


def completed_comment(order: PurchaseOrder, by: str) -> str:
    rows = [f"{order.po_number} completed (by {by})."]
    rows.append(f"Ordered {order.total_units:,} units, total {_money(order, order.total_value)} ({order.currency or '–'}).")
    if order.is_ddp:
        received = sum(d.total_received for d in order.ddp_destinations)
        rows.append(f"Delivered by the supplier (DDP): {received:,} units received.")
    else:
        active = [s for s in order.shipments if s.status != "cancelled"]
        received = sum(line.received_units or 0 for s in active for line in s.lines)
        rows.append(f"{len(active)} shipment(s), {order.shipped_units:,} units shipped, {received:,} received.")
    return "\n".join(rows)


def status_comment(order: PurchaseOrder, old: str | None, by: str) -> str:
    return f"{order.po_number}: {ORDER_STATUSES.get(old or '', old or '–')} → {order.status_label} (by {by})."


# ---------------------------------------------------------------- creating and updating the task


def _assignee_gid(email: str) -> str | None:
    """The Asana user with this email, or None if they aren't in Asana."""
    try:
        return _request("GET", f"/users/{email}", params={"workspace": get_settings().asana_workspace_gid})["gid"]
    except (AsanaError, KeyError, TypeError):
        return None


def _wanted_sections(order: PurchaseOrder) -> tuple[str, ...]:
    """Section names (lower case) the task belongs in now; empty: leave it where it is."""
    if task_done(order):
        configured = get_settings().asana_done_section.strip().lower()
        return (configured,) if configured else DONE_SECTIONS
    if order.status == "completed":
        return ()  # forced to Completed with units missing (testing): not "Done"
    return (order.status_label.strip().lower(),)


def _move_to_section(order: PurchaseOrder) -> None:
    """Put the task in the project section for the order's status, if there is one."""
    wanted = _wanted_sections(order)
    if not wanted:
        return
    sections = _request("GET", f"/projects/{get_settings().asana_project_gid}/sections", params={"opt_fields": "name"})
    for section in sections if isinstance(sections, list) else []:
        if (section.get("name") or "").strip().lower() in wanted:
            _request("POST", f"/sections/{section['gid']}/addTask", {"task": order.asana_task_gid})
            return


def create_task(order: PurchaseOrder) -> str | None:
    """Make the task and store it on the order. Never raises: problems go into
    `order.asana_error`, which is returned (None when all went well)."""
    settings = get_settings()
    if not settings.asana_configured:
        order.asana_error = "Asana isn't set up (ASANA_PAT, ASANA_WORKSPACE_GID and ASANA_PROJECT_GID in .env)."
        return order.asana_error
    data: dict[str, Any] = {
        "name": task_name(order),
        "notes": task_notes(order, _link(order)),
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
    try:
        _move_to_section(order)
    except AsanaError as exc:
        log.warning("Moving the Asana task for %s failed: %s", order.po_number, exc)
    return unassigned


def pending_comments(order: PurchaseOrder) -> list[str]:
    try:
        value = json.loads(order.asana_pending or "[]")
    except ValueError:
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def _set_pending(order: PurchaseOrder, comments: list[str]) -> None:
    order.asana_pending = json.dumps(comments) if comments else None


def update(order: PurchaseOrder, comment: str | None = None) -> str | None:
    """Comment on the order's task (with any comments that didn't go before), refresh its
    description, move it to its status's section, and tick it off (or re-open it) as
    `task_done` says. Never raises: returns a warning, also stored in `asana_error`, if Asana
    didn't take it; the comments are kept for Retry Asana."""
    if not configured():
        return None  # the order already says Asana isn't set up
    pending = pending_comments(order)
    if comment:
        pending.append(comment)
    if not order.asana_task_gid:
        _set_pending(order, pending)  # sent once Retry Asana has made the task
        return None
    gid = order.asana_task_gid
    try:
        while pending:
            _request("POST", f"/tasks/{gid}/stories", {"text": pending[0]})
            pending.pop(0)
        _request("PUT", f"/tasks/{gid}", {"notes": full_notes(order), "completed": task_done(order)})
        _move_to_section(order)
    except AsanaError as exc:
        log.warning("Asana update for %s failed: %s", order.po_number, exc)
        _set_pending(order, pending)
        order.asana_error = f"Asana wasn't updated: {exc}"
        return order.asana_error
    _set_pending(order, [])
    order.asana_error = None
    return None


def retry(order: PurchaseOrder) -> tuple[bool, str | None]:
    """Retry Asana: make the task if there isn't one, then send what's waiting and bring
    the task up to date. Returns (task made now, problem or None)."""
    made = False
    if not order.asana_task_gid:
        problem = create_task(order)
        if not order.asana_task_gid:
            return False, problem
        made = True
    problem = update(order)
    return made, problem


def reopen_tasks(gids) -> tuple[int, list[str]]:
    """Re-open these tasks (one-off, for tasks the old Submit ticked off). Returns how many
    were re-opened and the gids that failed."""
    reopened, failed = 0, []
    for gid in gids:
        try:
            _request("PUT", f"/tasks/{gid}", {"completed": False})
            reopened += 1
        except AsanaError as exc:
            log.warning("Re-opening Asana task %s failed: %s", gid, exc)
            failed.append(str(gid))
    return reopened, failed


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
