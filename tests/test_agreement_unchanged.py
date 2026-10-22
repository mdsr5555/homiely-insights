"""The EXW and FOB Supplier Agreements come out exactly as they did before the DDP agreement
was added (it shares their generator): the document's data, its printable page and the Word
file's body are compared with snapshots taken before the change (tests/golden/).

To refresh the snapshots after a deliberate change to these agreements:
    UPDATE_GOLDEN=1 python -m pytest tests/test_agreement_unchanged.py
"""
import dataclasses
import io
import json
import os
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models import CompanyProfile
from app.services import agreement, template_samples

from .test_supplier_agreement import bread_baskets

GOLDEN = Path(__file__).parent / "golden"


def _plain(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def snapshot(doc: agreement.Agreement) -> dict:
    page = agreement.html(doc).replace(agreement.FONTS.as_uri(), "FONTS")
    with zipfile.ZipFile(io.BytesIO(agreement.docx(doc))) as word:
        body = word.read("word/document.xml").decode()
        footer = "".join(word.read(n).decode() for n in sorted(word.namelist()) if n.startswith("word/footer"))
    return {"data": _plain(dataclasses.asdict(doc)), "html": page, "docx": body, "footer": footer}


def check(name: str, doc: agreement.Agreement) -> None:
    path = GOLDEN / f"{name}.json"
    now = snapshot(doc)
    if os.environ.get("UPDATE_GOLDEN") or not path.exists():
        GOLDEN.mkdir(exist_ok=True)
        path.write_text(json.dumps(now, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        if not os.environ.get("UPDATE_GOLDEN"):
            pytest.fail(f"Wrote the missing snapshot {path.name}: run again")
    before = json.loads(path.read_text(encoding="utf-8"))
    for part in ("data", "html", "docx", "footer"):
        assert now[part] == before[part], f"{name}: the {part} changed"


@pytest.mark.parametrize("incoterm, free", [("EXW", True), ("EXW", False), ("FOB", None)])
def test_exw_and_fob_agreements_are_unchanged(db, incoterm, free):
    fields = {"port_of_loading": "Ningbo"} if incoterm == "FOB" else {"free_delivery_to_forwarder": free}
    order = bread_baskets(db, incoterm=incoterm, **fields)
    doc = agreement.build(order, db.get(CompanyProfile, 1), agreement.default_terms())
    check(f"agreement_{incoterm.lower()}{'_free' if free else ''}", doc)


def test_the_template_sample_is_unchanged():
    check("agreement_sample", template_samples.supplier_agreement(None, agreement.default_terms()))
