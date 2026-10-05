"""Serves the uploaded logo. Public, so it can show before login too."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.services.logo import MEDIA_TYPES, find_logo

router = APIRouter()


@router.get("/logo")
def logo():
    path = find_logo()
    if path is None:
        raise HTTPException(status_code=404, detail="No logo")
    return FileResponse(
        path,
        media_type=MEDIA_TYPES[path.suffix.lstrip(".")],
        # The URL changes on every upload (?v=...), so it's safe to cache for long.
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )
