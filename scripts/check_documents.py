"""Read-only document diagnostic: python -m scripts.check_documents inside the web container."""
from importlib.metadata import version

from app.services import agreement, documents


def main():
    for name in ("weasyprint", "python-docx"):
        print(f"{name}: {version(name)}")
    doc = agreement.Agreement("DIAGNOSTIC", "Diagnostic only", 0,
        [agreement.Section("Diagnostic", "No customer or order information.")],
        [agreement.Signatory("Buyer", "Diagnostic", "", ""), agreement.Signatory("Supplier", "Diagnostic", "", "")], "USD", {})
    failed = False
    for kind, renderer in [("pdf", agreement.pdf), ("docx", agreement.docx)]:
        try:
            content = renderer(doc)
            assert content.startswith(b"%PDF" if kind == "pdf" else b"PK")
        except Exception as exc:
            failed = True
            print(f"{kind}: FAILED ({type(exc).__name__})")
            print(documents.failure(exc, kind, "diagnostic"))
        else:
            print(f"{kind}: OK ({len(content)} bytes, in memory)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
