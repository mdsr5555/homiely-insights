import io
import zipfile
import pytest
from sqlalchemy import select
from app.models import Shipment, ShipmentAttachment
from app.routes.shipments import attachment_path
from app.services.shipment_documents import check_document
from app.services.orders import OrderError
from .test_shipments import big_order, shipment_form
from .test_refined_forms import refined_form, save
from .conftest import make_user, log_in, new_client


def office(folder):
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as z:
        z.writestr('[Content_Types].xml','<Types/>')
        z.writestr(folder,'<document/>')
    return buffer.getvalue()


def test_manager_returns_denied_other_modules_unchanged(as_manager,as_admin,logged_in,db):
    assert as_manager.get('/returns').status_code==403
    assert as_manager.get('/returns?market=UK&days=7',headers={'Accept':'application/json'}).status_code==403
    for path in ['/stock','/orders','/shipments']:
        response=as_manager.get(path)
        assert response.status_code==200
        nav=response.text.split('aria-label="Main"')[1].split('</nav>')[0]
        assert 'href="/returns"' not in nav
    assert as_admin.get('/returns').status_code==200 and logged_in.get('/returns').status_code==200
    make_user(db,'reader@example.com',role='read_only')
    assert log_in(new_client(),'reader@example.com').get('/returns').status_code==403  # read-only: no Returns


def test_forwarder_required_and_legacy_without_forwarder_editable(logged_in,db):
    order,sku,_=big_order(db)
    data=refined_form(order,sku);data['forwarder_id']=''
    response=logged_in.post('/shipments/new',data=data)
    assert response.status_code==400 and 'Please select a freight forwarder.' in response.text
    data=refined_form(order,sku);sid=save(logged_in,data)
    db.expire_all();s=db.get(Shipment,sid)
    data['leg-0-id']=str(s.legs[0].id);data['forwarder_id']=''
    assert logged_in.post(f'/shipments/{sid}/edit',data=data).status_code==400
    s.forwarder_id=None;db.commit()
    assert logged_in.get(f'/shipments/{sid}').status_code==200
    assert logged_in.post(f'/shipments/{sid}/edit',data=data,follow_redirects=False).status_code==303


def test_multiple_documents_validation_ownership_and_permissions(logged_in,as_manager,db):
    order,sku,_=big_order(db);sid=save(logged_in,refined_form(order,sku))
    url=f'/shipments/{sid}/attachments'
    pdf=b'%PDF-1.4 signed'
    files=[('attachments',('signed.pdf',pdf,'application/pdf')),('attachments',('packing.docx',office('word/document.xml'),'application/octet-stream')),('attachments',('quote.xlsx',office('xl/workbook.xml'),'application/octet-stream'))]
    response=as_manager.post(url,files=files,data={'document_type':'Other'})
    assert response.status_code==200 and 'Upload Attachment' in response.text and 'Upload Signed Agreement' not in response.text
    assert 'Mia Manager' in response.text and 'packing.docx' in response.text and 'quote.xlsx' in response.text
    records=list(db.scalars(select(ShipmentAttachment).order_by(ShipmentAttachment.id)))
    assert len(records)==3
    first=records[0];path=attachment_path(first)
    first.document_type="Signed freight agreement";db.commit()
    assert logged_in.get(f"/shipments/{sid}/signed-agreement").content==pdf
    download=f'{url}/{first.id}'
    assert logged_in.get(download).content==pdf
    assert logged_in.get(download+'?view=true').headers['content-disposition'].startswith('inline')
    assert new_client().get(download,follow_redirects=False).status_code==303
    assert logged_in.get(f'/shipments/{sid+999}/attachments/{first.id}').status_code==404
    assert as_manager.post(download+'/delete').status_code==403 and path.is_file()
    make_user(db,'reader@example.com',role='read_only');reader=log_in(new_client(),'reader@example.com')
    assert reader.get(download).status_code==200
    assert reader.post(url,files=files).status_code==403
    for name,data in [('fake.pdf',b'bad'),('bad.exe',pdf),('fake.docx',pdf),('large.pdf',b'%PDF-'+b'x'*(10*1024*1024))]:
        assert logged_in.post(url,files={'attachments':(name,data)}).status_code==400
    # Invalid batches are atomic: a valid file preceding an invalid one is not stored.
    assert logged_in.post(url,files=[files[0],('attachments',('bad.xlsx',b'bad'))]).status_code==400
    assert db.query(ShipmentAttachment).count()==3
    assert logged_in.post(download+'/delete').status_code==200
    assert not path.exists() and logged_in.get(download).status_code==404
    assert db.query(ShipmentAttachment).count()==2


@pytest.mark.parametrize('name,data',[('document.doc',bytes.fromhex('D0CF11E0A1B11AE1')),('sheet.xls',bytes.fromhex('D0CF11E0A1B11AE1')),('image.gif',b'GIF89a'),('image.webp',b'RIFF1234WEBP'),('image.jpg',b'\xff\xd8\xff'),('image.png',b'\x89PNG\r\n\x1a\n')])
def test_supported_formats(name,data):
    assert check_document(name,data)[1]


def test_macro_office_rejected():
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        z.writestr('[Content_Types].xml','x');z.writestr('word/document.xml','x');z.writestr('word/vbaProject.bin','x')
    with pytest.raises(OrderError):check_document('file.docx',data.getvalue())


def test_signed_migration_preserves_existing_documents(tmp_path,monkeypatch):
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec=importlib.util.spec_from_file_location('attachments_migration','migrations/versions/0029_shipment_attachments.py')
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    engine=sa.create_engine('sqlite:///'+str(tmp_path/'documents.db'))
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE shipments (id INTEGER PRIMARY KEY)'))
        conn.execute(sa.text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        conn.execute(sa.text('CREATE TABLE shipment_signed_agreements (shipment_id INTEGER PRIMARY KEY,filename TEXT,stored_name TEXT,content_type TEXT,size_bytes INTEGER,uploaded_by INTEGER,created_at TEXT)'))
        conn.execute(sa.text("INSERT INTO shipment_signed_agreements VALUES (7,'signed.pdf','unchanged.pdf','application/pdf',100,3,'2026-10-08')"))
        monkeypatch.setattr(migration,'op',Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        assert conn.execute(sa.text('SELECT shipment_id,filename,stored_name,uploaded_by,document_type FROM shipment_attachments')).one()==(7,'signed.pdf','unchanged.pdf',3,'Signed freight agreement')
        migration.downgrade()
        assert conn.execute(sa.text('SELECT stored_name FROM shipment_signed_agreements')).scalar()=='unchanged.pdf'
        migration.upgrade()
