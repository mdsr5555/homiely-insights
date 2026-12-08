"""Support's public addresses (no login): eBay's Marketplace Account Deletion endpoint."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.support.ebay import deletion

router = APIRouter()


@router.get(deletion.PATH)
def ebay_deletion_challenge(challenge_code: str = ""):
    """eBay checks the endpoint when it's saved in the developer portal."""
    token = deletion.verification_token()
    if token is None:
        return Response(status_code=503)  # not set up here (EBAY_DELETION_TOKEN)
    if not challenge_code or len(challenge_code) > 500:
        return Response(status_code=400)
    return JSONResponse({"challengeResponse": deletion.challenge_response(challenge_code, token, deletion.endpoint_url())})


@router.post(deletion.PATH)
async def ebay_deletion_notification(request: Request, db: Session = Depends(get_db)):
    if deletion.verification_token() is None:
        return Response(status_code=503)
    if int(request.headers.get("content-length") or 0) > deletion.MAX_BODY:
        return Response(status_code=413)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > deletion.MAX_BODY:
            return Response(status_code=413)
    return Response(status_code=deletion.handle(db, body, request.headers.get("x-ebay-signature")))
