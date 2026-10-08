import pytest
from app.models import Shipment
from app.routes.shipments import pickup_suggestion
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
