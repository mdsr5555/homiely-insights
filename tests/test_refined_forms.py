"""Refined order attributes, fee bases, automatic weights and later carton tracking."""
from decimal import Decimal as D

from app.models import CompanyProfile, Shipment, PurchaseOrder
from app.services import agreement, freight, freight_agreement

from .test_orders import new_order_form, owner
from .test_shipments import big_order, shipment_form, add_forwarder
from .test_supplier_agreement import company
from .test_web import seed


def refined_form(order, sku, **fields):
    data=shipment_form(order,{sku:10},cartons=[(2,60,40,50,10),(3,20,20,20,30)])
    data.update(refined_form='1',transport_mode='sea',pickup_required='no',payment_choice='before_shipment',
        pickup_fee_type='fixed',pickup_fee_value='0',platform_fee_type='fixed',platform_fee_value='0',platform_fee_base='freight')
    data.update({'leg-0-rate_per_kg':'5','leg-0-weight_manual':'no'})
    data.update(fields)
    return data


def save(client,data):
    response=client.post('/shipments/new',data=data,follow_redirects=False)
    assert response.status_code==303, response.status_code
    return int(response.headers['location'].rsplit('/',1)[1])


def test_specs_optional_during_planning_and_required_in_production(logged_in,db):
    from .test_orders import add_supplier, order_form
    sku,*_=seed(db)
    data=new_order_form(owner(db),[(sku,10)])
    for key in ['line_name','line_material','line_colour','line_size']:
        data.pop(key,None)
    response=logged_in.post('/orders/new',data=data,follow_redirects=False)
    assert response.status_code==303
    order=db.get(PurchaseOrder,int(response.headers['location'].rsplit('/',1)[1]))
    assert order.lines[0].material is None
    assert 'id="attachments"' not in logged_in.get(f'/orders/{order.id}').text
    supplier=add_supplier(db)
    data=order_form(supplier,[(sku,10,2)])
    data['line_material']=['']
    response=logged_in.post(f'/orders/{order.id}/submit',data=data)
    assert response.status_code==400 and 'material before moving to Production' in response.text
    sku.material='Rattan';sku.colour='Brown';sku.size='Large';db.commit()
    page=logged_in.get(f'/orders/{order.id}/submit').text
    assert 'value="Rattan"' in page and 'value="Large"' in page
    for key in ['line_name','line_material','line_colour','line_size']:
        data.pop(key,None)
    response=logged_in.post(f'/orders/{order.id}/submit',data=data,follow_redirects=False)
    assert response.status_code==303
    db.expire_all();assert db.get(PurchaseOrder,order.id).lines[0].material=='Rattan'
    assert 'id="attachments"' in logged_in.get(f'/orders/{order.id}').text


def test_pickup_validation_custom_terms_and_percentages(logged_in,db):
    order,sku,_=big_order(db)
    forwarder=add_forwarder(db)
    data=refined_form(order,sku,pickup_required='yes',pickup_fee_type='percent',pickup_fee_value='10',
        platform_fee_type='percent',platform_fee_value='3',forwarder_id=str(forwarder.id))
    response=logged_in.post('/shipments/new',data=data)
    assert response.status_code==400 and 'Collection Address is required' in response.text
    data['origin_address']='Supplier warehouse, Ningbo, China'
    data['payment_choice']='other'
    response=logged_in.post('/shipments/new',data=data)
    assert response.status_code==400 and 'custom payment terms' in response.text
    data['payment_other']='30 days after delivery'
    shipment_id=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,shipment_id)
    costs=freight.summary(s)
    # Sea ÷ 6000: 0.264 m³ = 44 kg volumetric, less than the 110 kg gross.
    assert costs['legs'][0][1].calculated==110 and costs['legs'][0][1].cbm==D('0.264')
    assert costs['freight']==D('550.00')
    assert costs['pickup']==D('55.00') and costs['platform']==D('16.50') and costs['total']==D('621.50')
    assert s.pickup_fee==D('55.00') and s.pickup_required is True
    assert s.payment_terms=='30 days after delivery'
    assert s.legs[0].agreed_chargeable_weight is None and s.legs[0].volumetric_divisor==6000
    company(db);db.commit()
    # The agreement waits for the forwarder's details and the destination's address and FC code
    # (the full document is covered in test_freight_agreement).
    checks=freight_agreement.checklist(s,db.get(CompanyProfile,1))
    assert not agreement.ready(checks) and 'Destination 1 (Amazon UK)' in [c.label for c in checks if not c.ok]
    assert not s.legs[0].tracking


def test_pickup_no_and_manual_weight_survive_edit(logged_in,db):
    order,sku,_=big_order(db)
    data=refined_form(order,sku,origin_address='Not needed')
    data['leg-0-weight_manual']='yes';data['leg-0-agreed_chargeable_weight']='125'
    shipment_id=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,shipment_id)
    assert s.origin_address is None and s.legs[0].shipping_cost==D('625.00')
    s.notes='Historical note';s.freight_terms='Historical agreement clause';db.commit()
    data['leg-0-id']=str(s.legs[0].id)
    data['leg-0-carton-weight']=['20','40']
    response=logged_in.post(f'/shipments/{shipment_id}/edit',data=data,follow_redirects=False)
    assert response.status_code==303
    db.expire_all();s=db.get(Shipment,shipment_id)
    assert s.legs[0].agreed_chargeable_weight==125 and s.legs[0].shipping_cost==D('625.00')
    assert s.notes=='Historical note' and s.freight_terms=='Historical agreement clause'
    # Clearing a destination override inherits Sea and restores its automatic divisor.
    s.legs[0].shipping_method='air';s.legs[0].volumetric_divisor=5000;db.commit()
    data['leg-0-shipping_method']=''
    assert logged_in.post(f'/shipments/{shipment_id}/edit',data=data,follow_redirects=False).status_code==303
    db.expire_all();s=db.get(Shipment,shipment_id)
    assert s.legs[0].shipping_method is None and s.legs[0].volumetric_divisor==6000


def test_carton_tracking_added_later_and_preserved_on_edit(logged_in,db):
    order,sku,_=big_order(db)
    data=refined_form(order,sku)
    shipment_id=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,shipment_id);leg=s.legs[0]
    url=f'/shipments/{s.id}/legs/{leg.id}/tracking'
    page=logged_in.get(url)
    assert page.status_code==200 and page.text.count('Tracking missing')==5
    result=logged_in.post(url,data={'carton-1':'TRACK001','carton-3':'TRACK003'})
    assert result.status_code==200 and 'Tracked' in result.text
    db.expire_all();s=db.get(Shipment,shipment_id)
    assert [(t.carton_number,t.number) for t in s.legs[0].tracking]==[(1,'TRACK001'),(3,'TRACK003')]
    data['leg-0-id']=str(s.legs[0].id)
    assert logged_in.post(f'/shipments/{s.id}/edit',data=data,follow_redirects=False).status_code==303

    db.expire_all();assert len(db.get(Shipment,shipment_id).legs[0].tracking)==2
    bad=logged_in.post(url,data={'carton-6':'TRACK006'})
    assert "isn&#39;t on this destination" in bad.text or "isn't on this destination" in bad.text
    data['leg-0-carton-count']=['1','3']
    assert logged_in.post(f'/shipments/{s.id}/edit',data=data).status_code==400
    logged_in.post(url,data={'carton-1':'','carton-3':''})
    assert logged_in.post(f'/shipments/{s.id}/edit',data=data,follow_redirects=False).status_code==303


def test_tracking_pagination_and_permissions(logged_in,as_manager,db):
    order,sku,_=big_order(db)
    data=refined_form(order,sku)
    for key,value in {'count':['101'],'length':['60'],'width':['40'],'height':['50'],'weight':['10']}.items():
        data[f'leg-0-carton-{key}']=value
    shipment_id=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,shipment_id);leg=s.legs[0]
    url=f'/shipments/{shipment_id}/legs/{leg.id}/tracking'
    page=logged_in.get(url+'?page=3&per_page=50')  # the shared pager: 25 a page unless you choose more
    assert 'Carton 101' in page.text and 'page 3 of 3' in page.text
    assert as_manager.post(url,data={'carton-101':'TRACK101'}).status_code==200
    # A carton or leg from another shipment cannot be updated through this route.
    assert logged_in.post(url.replace(f'legs/{leg.id}',f'legs/{leg.id+999}'),data={'carton-1':'WRONG'}).status_code==404


def test_refinement_migration_preserves_historical_billing_and_tracking(tmp_path,monkeypatch):
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec=importlib.util.spec_from_file_location('refined_migration','migrations/versions/0027_refined_shipment_forms.py')
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    engine=sa.create_engine('sqlite:///'+str(tmp_path/'refined.db'))
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE shipments (id INTEGER PRIMARY KEY, pickup_fee NUMERIC, platform_fee_type TEXT)'))
        conn.execute(sa.text('CREATE TABLE shipment_legs (id INTEGER PRIMARY KEY, shipping_cost NUMERIC)'))
        conn.execute(sa.text('CREATE TABLE shipment_tracking (id INTEGER PRIMARY KEY, leg_id INTEGER, number TEXT)'))
        conn.execute(sa.text("INSERT INTO shipments VALUES (1,100,'percent')"))
        conn.execute(sa.text("INSERT INTO shipment_legs VALUES (1,550)"))
        conn.execute(sa.text("INSERT INTO shipment_tracking VALUES (1,1,'OLD-TRACKING')"))
        monkeypatch.setattr(migration,'op',Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        assert conn.execute(sa.text('SELECT pickup_fee,platform_fee_base,pickup_fee_value FROM shipments')).one()==(100,None,None)
        assert conn.execute(sa.text('SELECT number,carton_number FROM shipment_tracking')).one()==('OLD-TRACKING',None)
        assert conn.execute(sa.text('SELECT shipping_cost,chargeable_basis FROM shipment_legs')).one()==(550,None)
        conn.execute(sa.text("INSERT INTO shipment_tracking VALUES (2,1,'NEW-TRACKING',1)"))
        migration.downgrade()
        assert conn.execute(sa.text('SELECT number FROM shipment_tracking WHERE id=1')).scalar()=='OLD-TRACKING'
        migration.upgrade()
