"""A master product's uploaded picture (super admin): shown instead of the Amazon / eBay one,
everywhere (ProductVariant.display_image), e.g. for an eBay-only product added by hand. Kept in
the uploads volume (UPLOAD_DIR/product-images, in the backups), never in git. Uploading and
removing are both logged in the product's history."""
import hashlib
import os
from pathlib import Path

from app.config import get_settings
from app.services.logo import MEDIA_TYPES, detect_image_type

MAX_BYTES = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


class ImageError(ValueError):
    pass


def directory() -> Path:
    return Path(get_settings().upload_dir) / "product-images"


def path_for(name: str) -> Path | None:
    """The stored file for a name we gave it (never a path from outside)."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    path = directory() / name
    return path if path.is_file() else None


def media_type(name: str) -> str:
    return MEDIA_TYPES.get(name.rsplit(".", 1)[-1], "application/octet-stream")


def override_url(product) -> str:
    # The file name holds a hash of the contents, so a new upload is a new URL (never cached).
    return f"/product-images/{product.image_override}"


def save_override(db, product, filename: str, data: bytes, user) -> str:
    from app.services.catalogue import audit
    if not data:
        raise ImageError("Choose an image file.")
    if len(data) > MAX_BYTES:
        raise ImageError("The image must be 5 MB or smaller.")
    kind = detect_image_type(data)
    if Path(filename or "").suffix.lower() not in ALLOWED_EXTENSIONS or kind is None:
        raise ImageError("The image must be a JPG, PNG or WebP file.")
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{product.id}-{hashlib.sha256(data).hexdigest()[:16]}.{kind}"
    temp = folder / f".upload-{name}"
    temp.write_bytes(data)
    os.replace(temp, folder / name)  # never a half-written picture
    before = {"image_override": product.image_override, "image": product.display_image}
    old = product.image_override
    product.image_override = name
    audit(db, "image_override_set", user, variant=product, before=before,
          after={"image_override": name, "file": filename, "bytes": len(data)},
          reason="Picture uploaded: shown instead of the Amazon / eBay one")
    db.flush()
    if old and old != name:
        (folder / old).unlink(missing_ok=True)
    return name


def remove_override(db, product, user) -> None:
    from app.services.catalogue import audit
    old = product.image_override
    if not old:
        return
    product.image_override = None
    db.flush()
    db.refresh(product)
    audit(db, "image_override_removed", user, variant=product, before={"image_override": old},
          after={"image_override": None, "image": product.display_image},
          reason="Uploaded picture removed: back to the Amazon / eBay picture")
    (directory() / old).unlink(missing_ok=True)
