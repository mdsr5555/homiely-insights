"""The enhanced uploader shares server validation and permissions with normal uploads."""
from sqlalchemy import select

from app.models import PurchaseOrderAttachment
from .test_orders import PNG
from .test_supplier_agreement import bread_baskets

XHR = {"X-Requested-With": "XMLHttpRequest"}


def test_async_upload_metadata_and_download(logged_in, as_manager, db):
    order = bread_baskets(db)
    url = f"/orders/{order.id}/attachments"
    response = logged_in.post(url, headers=XHR, files=[("attachments", ("label.png", PNG, "image/png"))])
    assert response.status_code == 200 and response.json() == {"uploaded": 1}
    db.expire_all()
    attachment = db.scalar(select(PurchaseOrderAttachment))
    assert attachment.uploader.name == "Olivia Owner" and attachment.created_at
    html = logged_in.get(f"/orders/{order.id}").text
    for content in ("Drag files here or", "Choose files", 'id="upload-list"', 'id="upload-progress"',
                    "Olivia Owner", 'download="label.png"'):
        assert content in html
    assert as_manager.post(url + f"/{attachment.id}/delete").status_code == 403
    assert as_manager.get(url + f"/{attachment.id}").content == PNG


def test_async_upload_rejects_entire_batch_and_returns_error(logged_in, db):
    order = bread_baskets(db)
    response = logged_in.post(f"/orders/{order.id}/attachments", headers=XHR,
                             files=[("attachments", ("label.png", PNG, "image/png")),
                                    ("attachments", ("fake.pdf", b"not a pdf", "application/pdf"))])
    assert response.status_code == 400 and "isn't a PDF, JPG or PNG" in response.json()["error"]
    assert db.scalar(select(PurchaseOrderAttachment)) is None
    response = logged_in.post(f"/orders/{order.id}/attachments", headers=XHR)
    assert response.status_code == 400 and "Choose a file" in response.json()["error"]
