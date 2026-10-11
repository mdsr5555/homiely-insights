"""eBay Marketplace Account Deletion endpoint: public (eBay calls it), see
app/services/ebay_deletion.py."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.services import ebay_deletion

router = APIRouter(prefix="/ebay/account-deletion")


@router.get("")
def challenge(challenge_code: str = ""):
    """eBay's endpoint check when the URL is saved in the developer portal."""
    if not get_settings().ebay_deletion_ready:
        return JSONResponse({"error": "Not set up"}, status_code=503)
    if not challenge_code or len(challenge_code) > 512:
        return JSONResponse({"error": "challenge_code is required"}, status_code=400)
    return JSONResponse({"challengeResponse": ebay_deletion.challenge_response(challenge_code)})


@router.post("")
async def notice(request: Request, db: Session = Depends(get_db)):
    if not get_settings().ebay_deletion_ready:
        return Response(status_code=503)
    body = await request.body()
    if len(body) > 65536:
        return Response(status_code=413)
    try:
        ebay_deletion.handle(db, body, request.headers.get("x-ebay-signature"))
    except ebay_deletion.NoticeError:
        db.rollback()
        return Response(status_code=412)  # eBay retries
    return Response(status_code=204)
