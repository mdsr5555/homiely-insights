"""Overview: a placeholder for future charts (stock and sales moved to the Stock tab)."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.models import SyncRun
from app.templating import templates

router = APIRouter(dependencies=[Depends(current_user)])


def last_sync(db: Session, job: str = "sync_inventory") -> dict[str, SyncRun | None]:
    newest = db.scalar(select(SyncRun).where(SyncRun.job == job).order_by(SyncRun.id.desc()))
    success = db.scalar(
        select(SyncRun)
        .where(SyncRun.job == job, SyncRun.status == "success")
        .order_by(SyncRun.id.desc())
    )
    return {"newest": newest, "success": success}


@router.get("/")
def overview(request: Request):
    return templates.TemplateResponse(request, "overview.html", {})
