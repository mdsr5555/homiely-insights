import pytest
from app.models import Shipment
from app.routes.shipments import pickup_suggestion, signed_agreement_path
from .test_shipments import big_order
from .test_refined_forms import refined_form, save


@pytest.mark.parametrize("term,free,expected", [("EXW",True,"no"),("EXW",False,"yes"),("EXW",None,""),("FOB",None,"no"),("DDP",None,""),(None,None,"")])
def test_order_pickup_suggestions(logged_in,db,term,free,expected):
    order,sku,_=big_order(db)
    order.incoterm=term;order.free_delivery_to_forwarder=free;db.commit()
    assert pickup_suggestion(order)==expected
    page=logged_in.get(f"/shipments/new?order_id={order.id}").text
    import re
    selected=re.findall(r'name="pickup_required" required value="(yes|no)" checked',page)
    assert selected==([expected] if expected else [])
    assert page.count('Shipment Cost Summary')==1
    assert 'data-summary-subtotal' not in page


def test_pickup_override_preserved_and_unknown_requires_choice(logged_in,db):
    order,sku,_=big_order(db)
    order.incoterm='EXW';order.free_delivery_to_forwarder=True;db.commit()
    data=refined_form(order,sku,pickup_required='yes',origin_address='Collection address')
    sid=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,sid)
    assert s.pickup_required and s.pickup_fee==0
    page=logged_in.get(f'/shipments/{sid}/edit').text
    assert 'value="yes" checked' in page
    missing=refined_form(order,sku);missing.pop('pickup_required')
    assert logged_in.post('/shipments/new',data=missing).status_code==400


def test_signed_upload_validation_download_and_replacement(logged_in,client,db):
    order,sku,_=big_order(db);sid=save(logged_in,refined_form(order,sku))
    url=f'/shipments/{sid}/signed-agreement'
    assert logged_in.get(url).status_code==404
    for name,data in [('fake.pdf',b'not pdf'),('unsafe.exe',b'%PDF-1.4'),('large.pdf',b'%PDF-'+b'x'*(10*1024*1024))]:
        assert logged_in.post(url,files={'document':(name,data,'application/pdf')}).status_code==400
    response=logged_in.post(url,files={'document':('signed.pdf',b'%PDF-1.4 signed','application/pdf')})
    assert response.status_code==200 and 'Signed Agreement Uploaded' in response.text
    db.expire_all();s=db.get(Shipment,sid);record=s.signed_agreement
    old_name=record.stored_name;old_path=signed_agreement_path(record)
    assert old_path.is_file() and record.uploaded_by and record.created_at
    download=logged_in.get(url)
    assert download.content==b'%PDF-1.4 signed' and download.headers['cache-control']=='private, no-store'
    from .conftest import new_client
    assert new_client().get(url,follow_redirects=False).status_code==303
    assert logged_in.get(f'/shipments/{sid+999}/signed-agreement').status_code==404
    replacement={'document':('replacement.pdf',b'%PDF-1.4 replacement','application/pdf')}
    assert logged_in.post(url,files=replacement).status_code==409
    assert logged_in.post(url,files=replacement,data={'replace_document':'yes','previous_file':'stale'}).status_code==409
    assert logged_in.post(url,files=replacement,data={'replace_document':'yes','previous_file':old_name}).status_code==200
    assert not old_path.exists() and logged_in.get(url).content==b'%PDF-1.4 replacement'
    assert logged_in.post(url,files=replacement,data={'replace_document':'yes','previous_file':old_name}).status_code==409
    details=logged_in.get(f'/shipments/{sid}').text
    assert 'Download PDF' in details and 'Download Word' in details and 'Download draft' not in details
    assert details.index(f'id="leg-{s.legs[0].id}"')<details.index('id="freight"')
    listing=logged_in.get('/shipments').text
    assert '<dt class="sr-only">ETA</dt>' not in listing and 'ETA ' in listing
