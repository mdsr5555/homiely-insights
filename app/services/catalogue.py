"""Marketplace-independent identities and auditable, explicit reconciliation."""
import csv
import io
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from sqlalchemy import func, or_, select
from app.models import ProductVariant, ProductIdentifier, MarketplaceListing, ProductMappingHistory, ProductGroup, Sku
from app.services.orders import _decimal, OrderError

STATUSES = ("active", "inactive", "archived")
AMAZON_ACCOUNT = "configured-amazon"
MEASURES = ("weight", "length", "width", "height", "packaging_weight", "packaging_length", "packaging_width", "packaging_height")
UNITS = {"weight_unit":("g","kg","lb","oz"), "dimension_unit":("mm","cm","m","in"),
    "packaging_weight_unit":("g","kg","lb","oz"), "packaging_dimension_unit":("mm","cm","m","in")}


class CatalogueError(ValueError):
    pass


def text(values, key, limit=200, required=False):
    value = str(values.get(key) or "").strip()
    if len(value)>limit or (required and not value):
        raise CatalogueError(f"Enter {key.replace('_',' ')} (maximum {limit} characters).")
    return value


def gtin(value):
    value = str(value or "").strip()
    if not re.fullmatch(r"(?:[0-9]{8}|[0-9]{12}|[0-9]{13}|[0-9]{14})",value) or set(value)=={"0"}:
        raise CatalogueError("GTIN must contain 8, 12, 13 or 14 digits; preserve leading zeros.")
    total=sum(int(digit)*(3 if i%2==0 else 1) for i,digit in enumerate(reversed(value[:-1])))
    if (10-total%10)%10 != int(value[-1]):
        raise CatalogueError("GTIN check digit is invalid.")
    return value, value.zfill(14)


def audit(db, action, user=None, variant=None, listing=None, before=None, after=None, reason=None):
    db.add(ProductMappingHistory(variant_id=variant.id if variant else None,listing_id=listing.id if listing else None,
        action=action,previous=json.dumps(before or {},default=str,sort_keys=True),current=json.dumps(after or {},default=str,sort_keys=True),
        reason=reason or None,user_id=user.id if user else None,user_name=user.display_name if user else "Automatic"))


def snapshot(variant):
    keys=("master_sku","name","family_id","colour","size","material","pack_qty","status","identifier_reason","images","attributes","group_id","show_in_stock",*MEASURES,*UNITS)
    return {**{k:getattr(variant,k) for k in keys},"gtin":variant.gtin}


def save_variant(db, values, user, variant=None):
    before=snapshot(variant) if variant else {}
    if variant and str(values.get("version",""))!=str(variant.version):
        raise CatalogueError("This product changed since you opened it. Reload before saving.")
    code=text(values,"master_sku",100,True).upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 ._/-]*",code):
        raise CatalogueError("Master SKU must use letters, numbers, spaces, dots, underscores, slashes or hyphens.")
    conflict=db.scalar(select(ProductVariant).where(ProductVariant.master_sku==code))
    if conflict and (not variant or conflict.id!=variant.id):
        raise CatalogueError("That Master SKU is already assigned.")
    name=text(values,"name",200,True)
    status=text(values,"status",10) or "active"
    if status not in STATUSES:raise CatalogueError("Choose a valid product status.")
    pack=text(values,"pack_qty",9) or str(variant.pack_qty if variant else 1)
    if not pack.isdigit() or not 1<=int(pack)<=1000000:raise CatalogueError("Pack quantity must be between 1 and 1,000,000.")
    identifier=text(values,"gtin",20)
    original,canonical=gtin(identifier) if identifier else ("","")
    reason=text(values,"identifier_reason",500) or (variant.identifier_reason if variant else None) or "Barcode not provided"
    correction=text(values,"correction_reason",500)
    if variant and variant.gtin!=original and variant.gtin and not correction:
        raise CatalogueError("Explain the GTIN correction or removal for the audit history.")
    if canonical:
        duplicate=db.scalar(select(ProductIdentifier).where(ProductIdentifier.kind=="GTIN",ProductIdentifier.namespace=="",ProductIdentifier.canonical==canonical))
        if duplicate and (not variant or duplicate.variant_id!=variant.id):raise CatalogueError("That GTIN is already assigned to another product.")
    numeric={}
    try:
        for key in MEASURES:
            raw=values.get(key) if key in values else getattr(variant,key,None)
            numeric[key]=_decimal(str(raw) if raw is not None else '',key.replace('_',' '))
    except OrderError as exc:raise CatalogueError(str(exc)) from exc
    units={key:text(values,key,4) or (getattr(variant,key,None) if variant else None) or allowed[1] for key,allowed in UNITS.items()}
    if any(units[key] not in allowed for key,allowed in UNITS.items()):raise CatalogueError("Choose valid weight and dimension units.")
    images=[line.strip() for line in str(values.get("images") or "").splitlines() if line.strip()]
    if variant and ("images" not in values or (variant.image_urls and images==variant.image_urls[:1])):images=variant.image_urls
    if len(images)>20:raise CatalogueError("Use at most 20 product images.")
    for image in images:
        try: url=urlsplit(image)
        except ValueError as exc: raise CatalogueError("Images must use valid http/https URLs.") from exc
        if len(image)>2000 or url.scheme not in {"http","https"} or not url.hostname or url.username or url.password:
            raise CatalogueError("Images must use valid http/https URLs without credentials.")
    try:attributes=json.loads(values.get("attributes") or (variant.attributes if variant else "{}"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (ValueError,TypeError) as exc:raise CatalogueError("Additional attributes must be a JSON object.") from exc
    if not isinstance(attributes,dict) or len(json.dumps(attributes))>20000:raise CatalogueError("Additional attributes must be a JSON object up to 20,000 characters.")
    family=variant.family if variant else None
    details={key:(text(values,key,200 if key=='material' else 100) or None) if key in values else getattr(variant,key,None) for key in ('colour','size','material')}
    group_id=text(values,'group_id',20)
    group=db.get(ProductGroup,int(group_id)) if group_id.isdigit() else None
    if variant and 'group_id' not in values and 'new_group' not in values:
        group=variant.group
    if group_id and group is None:raise CatalogueError('Choose a valid Product Group.')
    new_group=text(values,'new_group',100)
    if group_id and new_group:raise CatalogueError('Select a group or create one, not both.')
    if len(new_group.casefold())>100:raise CatalogueError('Product Group name is too long after normalisation.')
    if new_group:
        group=db.scalar(select(ProductGroup).where(ProductGroup.normalised_name==new_group.casefold()))
        if group is None:group=ProductGroup(name=new_group,normalised_name=new_group.casefold());db.add(group);db.flush()
    if variant is None:
        variant=ProductVariant();db.add(variant)
    variant.family=family
    variant.group=group;variant.show_in_stock=str(values.get("show_in_stock",variant.show_in_stock if before else True)).lower() in {"true","yes","1","on"}
    variant.barcode=original or None;variant.barcode_canonical=canonical or None
    variant.master_sku=code;variant.name=name;variant.status=status;variant.pack_qty=int(pack)
    variant.identifier_reason=reason or None;variant.images=json.dumps(images);variant.attributes=json.dumps(attributes)
    for key,value in {**numeric,**units,**details}.items():setattr(variant,key,value)
    variant.version=(variant.version or 0)+1
    existing=next((i for i in variant.identifiers if i.kind=="GTIN"),None)
    if original:
        if existing:existing.value=original;existing.canonical=canonical
        else:variant.identifiers.append(ProductIdentifier(kind="GTIN",namespace="",value=original,canonical=canonical))
    elif existing:variant.identifiers.remove(existing)
    db.flush()
    after=snapshot(variant)
    if before!=after:audit(db,"product_edited" if before else "product_created",user,variant,before=before,after=after,reason=correction)
    ensure_order_sku(db,variant)
    return variant


def listing_values(values):
    provider=text(values,"provider",30,True).lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]*",provider):raise CatalogueError("Use a valid marketplace provider name.")
    region=text(values,"region",30,True).upper();account=text(values,"seller_account",100,True)
    sku=text(values,"marketplace_sku",100);identifier=text(values,"listing_identifier",100)
    variation=text(values,"variation_identifier",100)
    if provider=="amazon" and not sku:raise CatalogueError("An Amazon listing requires its seller SKU.")
    if provider=="ebay" and not identifier:raise CatalogueError("An eBay listing requires its Item ID.")
    if provider=="ebay" and not re.fullmatch(r"[0-9]{1,20}",identifier):raise CatalogueError("eBay Item ID must contain digits only (up to 20).")
    if not sku and not identifier:raise CatalogueError("Enter a marketplace SKU or listing identifier.")
    key=sku if provider=="amazon" else json.dumps([identifier,variation or sku],separators=(',',':'),ensure_ascii=False)
    try:price=_decimal(str(values.get("price") or ""),"Listing price")
    except OrderError as exc:raise CatalogueError(str(exc)) from exc
    currency=text(values,"currency",3).upper()
    if currency and not re.fullmatch(r"[A-Z]{3}",currency):raise CatalogueError("Currency must be a three-letter code.")
    if price is not None and not currency:raise CatalogueError("Enter the listing currency with its price.")
    observed=text(values,"observed_gtin",20)
    if observed:gtin(observed)
    return dict(provider=provider,region=region,seller_account=account,listing_key=key,marketplace_sku=sku,
        listing_identifier=identifier or None,variation_identifier=variation,parent_identifier=text(values,"parent_identifier",100) or None,
        title=text(values,"title",500) or None,price=price,currency=currency or None,
        listing_status=text(values,"listing_status",30) or None,observed_gtin=observed or None)


def listing_snapshot(listing):
    return {key:getattr(listing,key) for key in ("provider","region","seller_account","listing_key","marketplace_sku","listing_identifier","variation_identifier","title","price","currency","listing_status","observed_gtin","variant_id","mapping_status")}


def upsert_listing(db, values, user=None, observed=False):
    checked=listing_values(values)
    identity={key:checked[key] for key in ("provider","region","seller_account","listing_key")}
    listing=db.scalar(select(MarketplaceListing).filter_by(**identity).with_for_update())
    before=listing_snapshot(listing) if listing else {}
    if listing is None:listing=MarketplaceListing(mapping_status="unmapped",**checked);db.add(listing)
    else:
        for key,value in checked.items():
            # Unknown report fields cannot erase locally captured price/currency/GTIN.
            if observed and value is None:continue
            setattr(listing,key,value)
    db.flush()
    after=listing_snapshot(listing)
    if before!=after:audit(db,"listing_updated" if before else "listing_created",user,listing=listing,before=before,after=after)
    return listing


def connect(db, listing, variant, user, reason="", expected=None):
    reason=str(reason or "").strip()
    if len(reason)>500:raise CatalogueError("Mapping reason is too long.")
    if expected is not None and str(listing.variant_id or "")!=str(expected):raise CatalogueError("This mapping changed. Reload before confirming.")
    if listing.variant_id==variant.id and listing.mapping_status=="confirmed":return False
    if variant.status=="archived":raise CatalogueError("Restore the archived product before adding a mapping.")
    sku=listing.source_sku
    if sku:
        pool=select(Sku).where(Sku.fnsku==sku.fnsku) if sku.fnsku else select(Sku).where(Sku.id==sku.id)
        list(db.scalars(pool.order_by(Sku.id).with_for_update()))
    if sku and sku.catalogue_only:raise CatalogueError("A local product reference is not a marketplace listing.")
    if sku and sku.is_parent:raise CatalogueError("Amazon parents are not sellable products.")
    if listing.variant_id is not None and not reason:raise CatalogueError("Explain the mapping change.")
    observed=listing.observed_gtin or (sku.gtin if sku else None)
    if observed and variant.gtin:
        try:conflict=gtin(observed)[1]!=gtin(variant.gtin)[1]
        except CatalogueError:conflict=False
        if conflict and not reason:raise CatalogueError("The listing GTIN conflicts with this product. Confirm an override reason.")
    if sku and sku.fnsku:
        conflicting=db.scalar(select(Sku.id).where(Sku.fnsku==sku.fnsku,Sku.is_parent.is_(False),Sku.master_variant_id.is_not(None),Sku.master_variant_id!=variant.id,Sku.id!=sku.id))
        if conflicting:raise CatalogueError('This Amazon stock pool is linked to another Master SKU. Resolve that mapping first.')
    if sku:
        others=db.scalars(select(MarketplaceListing).where(MarketplaceListing.source_sku_id==sku.id,MarketplaceListing.id!=listing.id,MarketplaceListing.variant_id.is_not(None))).all()
        if any(other.variant_id!=variant.id for other in others):raise CatalogueError("This legacy SKU has a confirmed mapping to a different product. Resolve it first.")
    warnings=mapping_warnings(db,listing,variant)
    if warnings and not reason:raise CatalogueError(' '.join(warnings)+' Review the identifiers and enter an override reason to confirm.')
    before=listing_snapshot(listing)
    listing.variant=variant;listing.variant_id=variant.id;listing.mapping_status="confirmed"
    if sku:sku.master_variant_id=variant.id
    audit(db,"mapping_changed" if before["variant_id"] else "mapping_created",user,variant,listing,before,listing_snapshot(listing),reason)
    return True


def disconnect(db, listing, user, reason="", rejected=False, expected=None):
    if expected is not None and str(listing.variant_id or "")!=str(expected):raise CatalogueError("This mapping changed. Reload before saving.")
    state="rejected" if rejected else "unmapped"
    if listing.variant_id is None and listing.mapping_status==state:return False
    if not str(reason or "").strip():raise CatalogueError("Explain why this mapping or suggestion is removed.")
    if len(reason)>500:raise CatalogueError("Mapping reason is too long.")
    if listing.source_sku_id: db.scalar(select(Sku).where(Sku.id==listing.source_sku_id).with_for_update())
    before=listing_snapshot(listing);variant=listing.variant
    listing.variant=None;listing.variant_id=None;listing.mapping_status=state
    db.flush()
    if listing.source_sku and not db.scalar(select(MarketplaceListing.id).where(MarketplaceListing.source_sku_id==listing.source_sku_id,MarketplaceListing.variant_id.is_not(None))):
        listing.source_sku.master_variant_id=None
    audit(db,"mapping_rejected" if rejected else "mapping_removed",user,variant,listing,before,listing_snapshot(listing),reason)
    return True


def suggestions(db, listing):
    if listing.mapping_status in {"confirmed","rejected"}:return []
    ranked={}
    def add(variant, rank, explanation):
        if variant and variant.status!="archived" and (variant.id not in ranked or rank<ranked[variant.id][1]):ranked[variant.id]=(variant,rank,explanation)
    sku=listing.source_sku
    if sku and sku.master_variant_id:add(db.get(ProductVariant,sku.master_variant_id),0,"Existing confirmed SKU mapping")
    observed=listing.observed_gtin or (sku.gtin if sku else None)
    try:canonical=gtin(observed)[1] if observed else None
    except CatalogueError:canonical=None
    if canonical:
        item=db.scalar(select(ProductIdentifier).where(ProductIdentifier.kind=="GTIN",ProductIdentifier.canonical==canonical,ProductIdentifier.namespace==""))
        if item:add(item.variant,1,"Exact validated GTIN")
    if listing.provider=='amazon' and listing.listing_identifier:
        related=db.scalars(select(MarketplaceListing).where(MarketplaceListing.provider=='amazon',MarketplaceListing.region==listing.region,MarketplaceListing.seller_account==listing.seller_account,MarketplaceListing.listing_identifier==listing.listing_identifier,MarketplaceListing.mapping_status=='confirmed')).all()
        for related_listing in related:add(related_listing.variant,2,'ASIN matches a confirmed listing in this account/marketplace; check SKU, fulfilment and attributes')
    if listing.marketplace_sku:add(db.scalar(select(ProductVariant).where(ProductVariant.master_sku==listing.marketplace_sku.upper())),3,"Exact SKU")
    if listing.provider=='amazon' and listing.marketplace_sku.upper().startswith('FBA-'):
        add(db.scalar(select(ProductVariant).where(ProductVariant.master_sku==listing.marketplace_sku[4:].upper())),4,'SKU without FBA- prefix; confirm manually')
    if listing.title:
        candidates=db.scalars(select(ProductVariant).where(func.lower(ProductVariant.name)==listing.title.lower())).all()
        for variant in candidates:
            if sku and any(getattr(sku,k) and getattr(variant,k) and getattr(sku,k).casefold()!=getattr(variant,k).casefold() for k in ("colour","size","material")):continue
            add(variant,5,"Matching name/attributes; confirm manually")
    return sorted(ranked.values(),key=lambda x:(x[1],x[0].master_sku))[:10]


def mapping_warnings(db,listing,product):
    """Evidence requiring explicit review; ASIN alone never establishes identity."""
    warnings=[]
    sku=listing.source_sku
    observed=listing.observed_gtin or (sku.gtin if sku else None)
    if observed and product.gtin:
        try:
            if gtin(observed)[1]!=gtin(product.gtin)[1]:warnings.append('GTIN conflicts with this Master Product.')
        except CatalogueError: warnings.append('The marketplace barcode is not a validated GTIN.')
    if listing.provider=='amazon' and listing.listing_identifier:
        if sku and sku.asin and sku.asin!=listing.listing_identifier:
            warnings.append('ASIN differs from the source Amazon record.')
        related=db.scalars(select(MarketplaceListing).where(MarketplaceListing.provider=='amazon',MarketplaceListing.region==listing.region,MarketplaceListing.seller_account==listing.seller_account,MarketplaceListing.mapping_status=='confirmed',MarketplaceListing.id!=listing.id,or_(MarketplaceListing.listing_identifier==listing.listing_identifier,MarketplaceListing.variant_id==product.id))).all()
        if any(l.listing_identifier==listing.listing_identifier and l.variant_id!=product.id for l in related):
            warnings.append('This ASIN is linked to another Master Product in this account and marketplace; check SKU and fulfilment context.')
        if any(l.variant_id==product.id and l.listing_identifier and l.listing_identifier!=listing.listing_identifier for l in related):
            warnings.append('ASIN differs from this product\'s existing connection in this account and marketplace.')
    if sku and any(getattr(sku,k) and getattr(product,k) and getattr(sku,k).casefold()!=getattr(product,k).casefold() for k in ('colour','size','material')):
        warnings.append('Product attributes differ from the marketplace record.')
    return warnings


def mirror_amazon(db, rows, region):
    now=datetime.now(UTC)
    skus={s.seller_sku:s for s in db.scalars(select(Sku).where(Sku.seller_sku.in_([r['seller_sku'] for r in rows])))}
    for row in rows:
        sku=skus.get(row['seller_sku'])
        if not sku or sku.is_parent:continue
        # Only valid observed GTINs enter the trusted mirror; the raw legacy SKU is unchanged.
        try:barcode=gtin(sku.gtin)[0] if sku.gtin else None
        except CatalogueError:barcode=None
        listing=upsert_listing(db,dict(provider="amazon",region=region,seller_account=AMAZON_ACCOUNT,
            marketplace_sku=sku.seller_sku,listing_identifier=row.get('asin') or sku.asin,title=(row.get('title') or sku.title or '')[:500],
            listing_status=row.get('status') or row.get('listing_status'),parent_identifier=sku.parent_asin,observed_gtin=barcode),observed=True)
        listing.source_sku_id=sku.id;listing.fulfillment=row.get('fulfillment_channel') or sku.fulfillment_channel;listing.last_synced_at=now


def import_listings(db, data, user):
    if len(data)>2*1024*1024:raise CatalogueError("CSV must be at most 2 MB.")
    try:reader=csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    except UnicodeDecodeError as exc:raise CatalogueError("Use a UTF-8 CSV file.") from exc
    if not reader.fieldnames or not {'provider','region','seller_account','marketplace_sku','listing_identifier'}.issubset(reader.fieldnames):
        raise CatalogueError("CSV needs provider, region, seller_account, marketplace_sku and listing_identifier headers.")
    try:rows=list(reader)
    except csv.Error as exc:raise CatalogueError("CSV contains malformed or oversized fields.") from exc
    if len(rows)>1000:raise CatalogueError("Import at most 1,000 listings at a time.")
    for n,row in enumerate(rows,2):
        try:
            if (row.get('provider') or '').lower()=='amazon':raise CatalogueError("Amazon imports use the existing sync; add only manual marketplace listings here.")
            listing=upsert_listing(db,row,user)
            if row.get('master_sku'):
                variant=db.scalar(select(ProductVariant).where(ProductVariant.master_sku==row['master_sku'].strip().upper()))
                if not variant:raise CatalogueError("The Master SKU does not exist.")
                if listing.variant_id and listing.variant_id!=variant.id:raise CatalogueError("CSV cannot change a confirmed mapping; use reconciliation with a reason.")
                connect(db,listing,variant,user)
        except CatalogueError as exc:raise CatalogueError(f"CSV row {n}: {exc}") from exc
    return len(rows)


def listingless_skus(db):
    """Amazon SKUs that no marketplace listing record points at, so they'd otherwise show
    nowhere in the catalogue: chiefly Amazon's own "Stickered.MSKU.…" inventory aliases,
    which only the FBA inventory report contains (never the listings report)."""
    referenced = select(MarketplaceListing.source_sku_id).where(MarketplaceListing.source_sku_id.is_not(None))
    named = select(MarketplaceListing.marketplace_sku).where(MarketplaceListing.provider == "amazon")
    return list(db.scalars(select(Sku).where(
        Sku.is_parent.is_(False), Sku.catalogue_only.is_(False), Sku.master_variant_id.is_(None),
        Sku.id.not_in(referenced), Sku.seller_sku.not_in(named),
    ).order_by(Sku.seller_sku)))


def ignore_sku(db, sku, user, reason=""):
    """Record a listing-less Amazon SKU as an ignored listing (with the reason, audited), so
    it moves to the Ignored list instead of being hidden. Nothing is deleted."""
    reason = str(reason or "").strip()
    if not reason:
        raise CatalogueError("Explain why this SKU is ignored.")
    if len(reason) > 500:
        raise CatalogueError("The reason is too long (500 characters at most).")
    if sku.is_parent or sku.catalogue_only or sku.master_variant_id is not None:
        raise CatalogueError("Only unlinked Amazon SKUs can be ignored here.")
    listing = upsert_listing(db, dict(provider="amazon", region="UNKNOWN", seller_account=AMAZON_ACCOUNT,
                                      marketplace_sku=sku.seller_sku, listing_identifier=sku.asin or "",
                                      title=(sku.title or "")[:500]), user, observed=True)
    listing.source_sku_id = sku.id
    before = listing_snapshot(listing)
    listing.mapping_status = "rejected"
    db.flush()
    audit(db, "listing_ignored", user, listing=listing, before=before, after=listing_snapshot(listing), reason=reason)
    return listing


def ensure_order_sku(db,product):
    """One local operational reference reuses existing order/stock-movement machinery.

    It is not an Amazon/eBay listing and never enters marketplace sync or mappings.
    """
    from uuid import uuid4
    db.flush()
    db.scalar(select(ProductVariant).where(ProductVariant.id==product.id).with_for_update())
    sku=db.scalar(select(Sku).where(Sku.catalogue_only.is_(True),Sku.master_variant_id==product.id))
    if sku is None:
        sku=Sku(seller_sku=f'~homiely:{product.id}:{uuid4().hex}',catalogue_only=True,master_variant_id=product.id)
        db.add(sku)
    sku.title=product.name;sku.colour=product.colour;sku.gtin=product.gtin or None
    sku.image_url=product.image_urls[0] if product.image_urls and len(product.image_urls[0])<=500 else None
    sku.size=product.size;sku.material=product.material;sku.pack_qty=product.pack_qty
    sku.archived=product.status=='archived';sku.active=product.status=='active'
    return sku


def resolve_marketplace_product(db,provider,region,seller_account,marketplace_sku='',listing_identifier='',variation_identifier=''):
    """Resolve a customer-order identity through confirmed scoped links, with no writes.

    eBay Item ID plus variation/SKU disambiguates multi-variation listings. An unknown or
    conflicting match returns None for review rather than creating an inbound purchase order.
    """
    if not marketplace_sku and not listing_identifier:return None
    statement=select(MarketplaceListing.variant_id).where(MarketplaceListing.provider==provider.lower(),
        MarketplaceListing.region==region.upper(),MarketplaceListing.seller_account==seller_account,
        MarketplaceListing.mapping_status=='confirmed')
    if marketplace_sku:statement=statement.where(MarketplaceListing.marketplace_sku==marketplace_sku)
    if provider.lower()!='amazon' and listing_identifier:statement=statement.where(MarketplaceListing.listing_identifier==listing_identifier)
    if variation_identifier:statement=statement.where(MarketplaceListing.variation_identifier==variation_identifier)
    matches=list(db.scalars(statement.distinct().limit(2)))
    return db.get(ProductVariant,matches[0]) if len(matches)==1 else None
