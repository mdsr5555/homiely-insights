"""Independent products, optional groups and compatible operational references.

Old family/identifier tables and metadata remain as deprecated data, not deleted.
"""
from alembic import op
import sqlalchemy as sa
import json
import re

revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('product_groups',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('name',sa.String(100),nullable=False),
        sa.Column('normalised_name',sa.String(100),nullable=False,unique=True))
    with op.batch_alter_table('product_variants') as batch:
        batch.alter_column('family_id',existing_type=sa.Integer(),nullable=True)
        batch.add_column(sa.Column('group_id',sa.Integer(),nullable=True))
        batch.create_foreign_key('fk_variant_group','product_groups',['group_id'],['id'])
        batch.create_index('ix_product_variants_group_id',['group_id'])
        batch.add_column(sa.Column('barcode',sa.String(20),nullable=True))
        batch.add_column(sa.Column('barcode_canonical',sa.String(14),nullable=True))
        batch.create_unique_constraint('uq_product_barcode_canonical',['barcode_canonical'])
        batch.add_column(sa.Column('show_in_stock',sa.Boolean(),nullable=False,server_default=sa.true()))
    with op.batch_alter_table('skus') as batch:
        batch.add_column(sa.Column('catalogue_only',sa.Boolean(),nullable=False,server_default=sa.false()))
    op.create_index('uq_local_master_sku','skus',['master_variant_id'],unique=True,sqlite_where=sa.text('catalogue_only=true'),postgresql_where=sa.text('catalogue_only=true'))
    for table in ('purchase_order_lines','daily_sales'):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column('master_variant_id',sa.Integer(),nullable=True))
            batch.create_foreign_key('fk_'+table+'_master_product','product_variants',['master_variant_id'],['id'])
            batch.create_index('ix_'+table+'_master_variant_id',['master_variant_id'])
    # SQL trim/lower keeps names stable on SQLite and PostgreSQL; no records are merged.
    op.execute("""INSERT INTO product_groups(name,normalised_name)
        SELECT MIN(substr(trim(name),1,100)),lower(substr(trim(name),1,100))
        FROM master_products WHERE trim(name)!='' AND name!='__HOMIELY_COMPAT_0031__'
        GROUP BY lower(substr(trim(name),1,100))""")
    op.execute("""UPDATE product_variants SET group_id=(SELECT g.id FROM product_groups g
        JOIN master_products f ON g.normalised_name=lower(substr(trim(f.name),1,100))
        WHERE f.id=product_variants.family_id),
        barcode=(SELECT value FROM product_identifiers i WHERE i.variant_id=product_variants.id AND i.kind='GTIN' AND i.namespace=''),
        barcode_canonical=(SELECT canonical FROM product_identifiers i WHERE i.variant_id=product_variants.id AND i.kind='GTIN' AND i.namespace='')""")
    # Existing watched products stay watched. Unlinked products remain eligible by default.
    op.execute("""UPDATE product_variants SET show_in_stock=false
        WHERE EXISTS(SELECT 1 FROM skus s WHERE s.master_variant_id=product_variants.id)
        AND NOT EXISTS(SELECT 1 FROM skus s WHERE s.master_variant_id=product_variants.id AND s.show_in_overview=true)""")

    # Stable internal references let master-only products use existing order/shipment
    # machinery without inventing Amazon listings or rewriting marketplace SKUs.
    from uuid import uuid4
    bind=op.get_bind()
    for product in bind.execute(sa.text('SELECT id,name,colour,size,material,pack_qty,barcode,status FROM product_variants')).mappings():
        retained=bind.execute(sa.text('SELECT id,seller_sku FROM skus WHERE master_variant_id=:id AND listing_status IS NULL AND asin IS NULL'),dict(id=product['id'])).mappings().all()
        operational=next((row for row in retained if re.fullmatch(rf"~homiely:{product['id']}:[0-9a-f]{{32}}",row['seller_sku'])),None)
        if operational:
            bind.execute(sa.text('UPDATE skus SET catalogue_only=true WHERE id=:id'),dict(id=operational['id']))
            continue
        bind.execute(sa.text("""INSERT INTO skus(seller_sku,title,colour,size,material,pack_qty,gtin,
            master_variant_id,catalogue_only,archived,active,is_parent,show_in_overview)
            VALUES (:sku,:name,:colour,:size,:material,:pack,:barcode,:id,true,:archived,:active,false,false)"""),
            dict(sku=f"~homiely:{product['id']}:{uuid4().hex}",name=product['name'],colour=product['colour'],size=product['size'],material=product['material'],pack=product['pack_qty'],barcode=product['barcode'],id=product['id'],archived=product['status']=='archived',active=product['status']=='active'))
    # Restore feature settings retained by a prior downgrade, without replacing legacy
    # attribute keys. No extra backup table or new business hierarchy is needed.
    for row in bind.execute(sa.text('SELECT id,attributes FROM product_variants')).mappings():
        attributes=json.loads(row['attributes'])
        backup=attributes.pop('_catalogue_rollback_0031',None)
        if not backup:continue
        group_id=None
        if backup['group']:
            name=backup['group'];key=name.casefold()
            group_id=bind.scalar(sa.text('SELECT id FROM product_groups WHERE normalised_name=:key'),dict(key=key))
            if group_id is None:
                group_id=bind.scalar(sa.text('INSERT INTO product_groups(name,normalised_name) VALUES(:name,:key) RETURNING id'),dict(name=name,key=key))
        bind.execute(sa.text('UPDATE product_variants SET group_id=:group_id,show_in_stock=:show,attributes=:attributes WHERE id=:id'),dict(group_id=group_id,show=backup['show_in_stock'],attributes=json.dumps(attributes),id=row['id']))


def downgrade():
    bind=op.get_bind()
    for row in bind.execute(sa.text('SELECT p.id,p.attributes,p.show_in_stock,g.name AS group_name FROM product_variants p LEFT JOIN product_groups g ON p.group_id=g.id')).mappings():
        attributes=json.loads(row['attributes'])
        attributes['_catalogue_rollback_0031']=dict(group=row['group_name'],show_in_stock=bool(row['show_in_stock']))
        bind.execute(sa.text('UPDATE product_variants SET attributes=:attributes WHERE id=:id'),dict(attributes=json.dumps(attributes),id=row['id']))
    # New independent products may have no family. A compatibility family preserves them
    # for the previous application's NOT NULL schema; no product/SKU/order data is deleted.
    op.execute("""INSERT INTO master_products(name) SELECT '__HOMIELY_COMPAT_0031__'
        WHERE EXISTS(SELECT 1 FROM product_variants WHERE family_id IS NULL)""")
    op.execute("""UPDATE product_variants SET family_id=(SELECT MAX(id) FROM master_products
        WHERE name='__HOMIELY_COMPAT_0031__') WHERE family_id IS NULL""")
    for table in ('daily_sales','purchase_order_lines'):
        with op.batch_alter_table(table) as batch:
            batch.drop_index('ix_'+table+'_master_variant_id')
            batch.drop_constraint('fk_'+table+'_master_product',type_='foreignkey')
            batch.drop_column('master_variant_id')
    op.drop_index('uq_local_master_sku',table_name='skus')
    with op.batch_alter_table('skus') as batch:
        batch.drop_column('catalogue_only')
    with op.batch_alter_table('product_variants') as batch:
        batch.drop_index('ix_product_variants_group_id')
        batch.drop_constraint('fk_variant_group',type_='foreignkey')
        batch.drop_constraint('uq_product_barcode_canonical',type_='unique')
        for column in ('group_id','barcode','barcode_canonical','show_in_stock'):
            batch.drop_column(column)
        batch.alter_column('family_id',existing_type=sa.Integer(),nullable=False)
    op.drop_table('product_groups')
