"""Uploaded product pictures (services/product_images.py), for anyone signed in: they show on
every page where the product does (Stock, Orders, Shipments…), not only Products."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.auth import current_user
from app.services import product_images

router = APIRouter(prefix="/product-images", dependencies=[Depends(current_user)])


@router.get("/{name}")
def picture(name: str):
    path = product_images.path_for(name)
    if path is None:
        raise HTTPException(status_code=404)
    # The name changes with the contents, so it can be cached for a long time.
    return FileResponse(path, media_type=product_images.media_type(name),
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})
