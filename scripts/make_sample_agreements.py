"""Write sample PDFs of both agreements to docs/samples/, from the in-memory sample data used by
Templates → Preview (no real supplier, forwarder or company details; the standard wording).

    docker compose exec web python -m scripts.make_sample_agreements
"""
from pathlib import Path

from app.services import agreement, template_samples

OUT = Path(__file__).resolve().parent.parent / "docs" / "samples"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    terms = agreement.default_terms()
    for name, doc in (("supplier-agreement-sample.pdf", template_samples.supplier_agreement(None, terms)),
                      ("freight-forwarder-agreement-sample.pdf", template_samples.freight_forwarder_agreement(None, terms))):
        (OUT / name).write_bytes(agreement.pdf(doc))
        print(f"{name}: written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
