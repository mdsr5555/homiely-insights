"""Destination weights, shipment fees, independent documents and Amazon references."""
import io
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest
from docx import Document

from app.models import AmazonInboundShipment, CompanyProfile, Shipment, Sku
from app.routes.orders import _accepted_sku_ids, _orderable_skus
from app.services import agreement, amazon_reference, freight, freight_agreement
from app.services.skus import listed_skus

from .test_shipments import add_forwarder, big_order, shipment_form, STORE_ADDRESS
from .test_supplier_agreement import bread_baskets, company


def carton(n, l, w, h, kg):
    return NS(cartons=n, length_cm=D(l), width_cm=D(w), height_cm=D(h), weight_kg=D(kg))


def test_chargeable_weight_compares_each_carton_before_summing():
    leg = NS(cartons=[carton(2, '60', '40', '50', '10'), carton(3, '20', '20', '20', '30')],
             volumetric_divisor=None, agreed_chargeable_weight=None, rate_per_kg=D('3.5'))
    cost = freight.leg_cost(leg)
    assert cost.gross == 110
    assert cost.calculated == 130  # 2*20 + 3*30; max(total gross,total volume) would be wrong
    assert cost.cost == D('455.00')
    leg.agreed_chargeable_weight = D('125')
    assert freight.leg_cost(leg).cost == D('437.50')
    assert freight.leg_cost(leg).calculated == 130


def test_multiple_destinations_shared_fees_and_editing(logged_in, db):
    order, a, b = big_order(db)
    f = add_forwarder(db)
    second_forwarder = add_forwarder(db, 'Second Freight')
    data = shipment_form(order, legs=[
        {'destination':'amazon_uk', 'units':{a:60}, 'cartons':[(5,60,40,50,18)]},
        {'destination':'private_uk', 'units':{a:40,b:40}, 'cartons':[(10,60,40,50,12)]},
    ], forwarder_id=str(f.id), pickup_fee='100', platform_fee_type='percent', platform_fee_value='3',
        origin_address='Supplier warehouse, China', payment_terms='Before collection', freight_terms='Custom agreed draft terms')
    data.update({'leg-0-rate_per_kg':'5.50','leg-1-rate_per_kg':'5.50', 'leg-0-shipping_method':'sea',
                 'leg-1-shipping_method':'road', 'leg-0-amazon_reference_id':'AMZ-REF-123'})
    data['leg-1-forwarder_id'] = str(second_forwarder.id)
    response = logged_in.post('/shipments/new', data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    shipment_id = int(response.headers['location'].rsplit('/',1)[1])
    db.expire_all()
    s = db.get(Shipment, shipment_id)
    summary = freight.summary(s)
    assert summary['freight'] == D('1650.00')
    assert summary['pickup'] == D('100.00')
    assert summary['platform'] == D('52.50')
    assert summary['total'] == D('1802.50')
    assert s.legs[0].shipping_cost == D('550.00')
    assert s.legs[0].amazon_reference_id == 'AMZ-REF-123'
    from app.services.orders import supplier_used_anywhere
    assert supplier_used_anywhere(db,second_forwarder.id)
    assert '1802.50' in logged_in.get(f'/shipments/{s.id}').text
    assert 'name="freight_terms"' not in logged_in.get(f'/shipments/{s.id}/edit').text
    company(db)
    db.commit()
    doc = freight_agreement.build(s, db.get(CompanyProfile,1))
    assert len(doc.signatories)==3
    text = '\n'.join(p.text for p in Document(io.BytesIO(agreement.docx(doc))).paragraphs)
    assert 'Freight Forwarder Agreement' in text and 'Custom agreed draft terms' in text
    assert 'DRAFT' not in text and 'Freight Forwarder Agreement (Draft)' not in text
    html = agreement.html(doc)
    assert '1802.50' in html and 'AMZ-REF-123' in html and 'not been legally approved' in html
    assert 'Second Freight' in html
    assert agreement.pdf(doc).startswith(b'%PDF')
    for kind in ['pdf','docx']:
        result = logged_in.post(f'/shipments/{s.id}/agreement/{kind}', follow_redirects=False)
        assert result.status_code == 200 and 'attachment' in result.headers['content-disposition']
    for i, leg in enumerate(s.legs):
        data[f'leg-{i}-id'] = str(leg.id)
    data['leg-0-agreed_chargeable_weight'] = '90'
    response = logged_in.post(f'/shipments/{s.id}/edit',data=data,follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    assert freight.summary(db.get(Shipment,s.id))['total'] == D('1745.85')
    assert '1745.85' in agreement.html(freight_agreement.build(db.get(Shipment,s.id),db.get(CompanyProfile,1)))


@pytest.mark.parametrize('type_,value,expected',[('none','100','10.00'),('fixed','5','15.00'),('percent','3','10.30')])
def test_fee_types_do_not_compound(type_,value,expected):
    leg = NS(cartons=[carton(1,'10','10','10','1')],volumetric_divisor=None,agreed_chargeable_weight=None,rate_per_kg=D('5'))
    s=NS(legs=[leg],pickup_fee=D('5'),platform_fee_type=type_,platform_fee_value=D(value))
    assert freight.summary(s)['total']==D(expected)


def test_inactive_and_unlisted_skus_orderable_without_inventory_filter_change(db):
    inactive=Sku(seller_sku='RUG-FF-BR-L',listing_status='inactive')
    unlisted=Sku(seller_sku='LOCAL-SKU')
    parent=Sku(seller_sku='PARENT',listing_status='active',is_parent=True)
    archived=Sku(seller_sku='ARCHIVED',listing_status='active',archived=True)
    db.add_all([inactive,unlisted,parent,archived]);db.commit()
    # Pickers offer master products only; older orders' legacy SKUs still save.
    assert _orderable_skus(db)==[]
    assert _accepted_sku_ids(db)=={inactive.id,unlisted.id}
    assert {s.seller_sku for s in listed_skus(db)}=={'RUG-FF-BR-L'}


def test_supplier_word_download_independent_of_pdf_and_storage(logged_in,db,monkeypatch):
    order=bread_baskets(db)
    def fail(_):
        raise OSError('sensitive internal detail')
    monkeypatch.setattr(agreement,'pdf',fail)
    pdf=logged_in.post(f'/orders/{order.id}/agreement/pdf')
    assert 'PDF generation is unavailable' in pdf.text and 'sensitive internal detail' not in pdf.text
    word=logged_in.post(f'/orders/{order.id}/agreement/docx',follow_redirects=False)
    assert word.status_code==200 and word.content.startswith(b'PK')
    assert not order.attachments


def test_amazon_reference_refresh_matches_correct_confirmation(db,monkeypatch):
    from datetime import datetime, UTC
    cached=AmazonInboundShipment(fba_id='FBA15K2X9QZ1',marketplace='UK',source='2024-03-20',plan_id='plan',api_shipment_id='internal',checked_at=datetime.now(UTC))
    db.add(cached);db.commit()
    from app.services import amazon_inbound
    monkeypatch.setattr(amazon_inbound,'_client',lambda _:object())
    monkeypatch.setattr(amazon_inbound,'_get',lambda *_: NS(payload={'shipmentConfirmationId':cached.fba_id,'amazonReferenceId':'REAL-REF'}))
    assert amazon_reference.lookup(db,cached.fba_id,'UK')=='REAL-REF'
    assert amazon_reference.lookup(db,cached.fba_id,'FR') is None
    monkeypatch.setattr(amazon_inbound,'_get',lambda *_: NS(payload={'shipmentConfirmationId':'FBAOTHER','amazonReferenceId':'WRONG'}))
    assert amazon_reference.lookup(db,cached.fba_id,'UK') is None


def test_other_destination_and_invalid_divisor(logged_in,db):
    order,a,_=big_order(db)
    data=shipment_form(order,{a:10},destination='other',address='Buyer warehouse, Shanghai, China')
    data['leg-0-rate_per_kg']='2';data['leg-0-volumetric_divisor']='0'
    response=logged_in.post('/shipments/new',data=data)
    assert response.status_code==400 and 'divisor must be above zero' in response.text
    data['leg-0-volumetric_divisor']='5000'
    response=logged_in.post('/shipments/new',data=data,follow_redirects=False)
    assert response.status_code==303, response.text


def test_received_cost_edit_keeps_contents_and_zero_override(logged_in, db):
    from .test_shipments import create, receive
    order,a,_=big_order(db)
    shipment_id=create(logged_in,order,{a:10},destination='private_uk')
    s=db.get(Shipment,shipment_id)
    leg_id=s.legs[0].id
    receive(logged_in,db,shipment_id,[10])
    data=shipment_form(order,legs=[{'id':leg_id,'destination':'private_uk','units':{a:999}}],
                       pickup_required='no',pickup_fee='100')
    data.update({'leg-0-rate_per_kg':'5','leg-0-agreed_chargeable_weight':'0'})
    response=logged_in.post(f'/shipments/{shipment_id}/edit',data=data,follow_redirects=False)
    assert response.status_code==303, response.text
    db.expire_all();s=db.get(Shipment,shipment_id)
    assert s.legs[0].total_units==10 and s.legs[0].status=='received'
    assert s.legs[0].agreed_chargeable_weight==0 and s.legs[0].shipping_cost==0 and s.pickup_fee==0
    assert 'value="0.000"' in logged_in.get(f'/shipments/{shipment_id}/edit').text


def test_legacy_without_costs_remains_editable_and_draft_reports_missing_rates(logged_in,db):
    from .test_shipments import create
    order,a,_=big_order(db)
    shipment_id=create(logged_in,order,{a:10})
    s=db.get(Shipment,shipment_id)
    assert freight.summary(s)['total'] is None
    assert 'Grand total pending' in logged_in.get(f'/shipments/{shipment_id}').text
    with pytest.raises(agreement.AgreementError):
        freight_agreement.build(s,company(db))


def test_expand_migration_preserves_existing_rows(tmp_path,monkeypatch):
    import importlib.util
    from pathlib import Path
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path=Path('migrations/versions/0026_shipment_freight.py')
    spec=importlib.util.spec_from_file_location('freight_migration',path)
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    engine=sa.create_engine('sqlite:///'+str(tmp_path/'migration.db'))
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE suppliers (id INTEGER PRIMARY KEY)'))
        conn.execute(sa.text('CREATE TABLE shipments (id INTEGER PRIMARY KEY, status TEXT)'))
        conn.execute(sa.text("CREATE TABLE shipment_legs (id INTEGER PRIMARY KEY, destination TEXT, CONSTRAINT leg_destination_valid CHECK (destination IN ('amazon_uk','amazon_fr','private_uk')))"))
        conn.execute(sa.text('CREATE TABLE amazon_inbound_shipments (fba_id TEXT PRIMARY KEY)'))
        conn.execute(sa.text("INSERT INTO shipments VALUES (1,'received')"))
        conn.execute(sa.text("INSERT INTO shipment_legs VALUES (1,'private_uk')"))
        monkeypatch.setattr(migration,'op',Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        assert conn.execute(sa.text('SELECT status,pickup_fee FROM shipments')).one()==('received',None)
        assert conn.execute(sa.text('SELECT destination,rate_per_kg FROM shipment_legs')).one()==('private_uk',None)
        migration.downgrade()
        assert conn.execute(sa.text('SELECT status FROM shipments')).scalar()=='received'
        migration.upgrade()
        conn.execute(sa.text("INSERT INTO shipment_legs(id,destination) VALUES (2,'other')"))


def test_document_diagnostic_renders_both_formats(capsys):
    from scripts.check_documents import main
    assert main()==0
    output=capsys.readouterr().out
    assert 'pdf: OK' in output and 'docx: OK' in output


def test_amazon_sync_fills_blank_reference_but_never_replaces_manual(logged_in,db):
    from .test_shipments import create, FBA_ID
    from app.services.amazon_inbound import FbaShipment,store
    order,a,_=big_order(db)
    first=create(logged_in,order,{a:10})
    second=create(logged_in,order,{a:10})
    db.get(Shipment,second).legs[0].amazon_reference_id='MANUAL'
    db.commit()
    store(db,'UK',[FbaShipment(FBA_ID,'UK',amazon_reference_id='FROM-API')])
    db.commit();db.expire_all()
    assert db.get(Shipment,first).legs[0].amazon_reference_id=='FROM-API'
    assert db.get(Shipment,second).legs[0].amazon_reference_id=='MANUAL'
