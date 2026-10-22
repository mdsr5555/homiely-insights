"""Our company profile (Settings -> Company profile): the buyer on purchase agreements."""
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models import CompanyProfile

FIELDS = {
    "legal_name": ("Legal company name", 200),
    "trading_name": ("Trading name", 200),
    "company_number": ("Company number", 50),
    "vat_number": ("VAT number", 50),
    "eori_number": ("EORI number (DDP orders where we import)", 30),
    "address": ("Registered address", 1000),
    "city": ("City", 100),
    "postcode": ("Postcode", 20),
    "country": ("Country", 100),
    "email": ("Email", 320),
    "phone": ("Phone", 100),
    "website": ("Website", 500),
    "signatory_name": ("Authorised signatory name", 200),
    "signatory_title": ("Signatory job title", 200),
}


def get_profile(session: Session) -> CompanyProfile:
    """The profile (row 1), or an empty unsaved one if it hasn't been filled in yet."""
    return session.get(CompanyProfile, 1) or CompanyProfile(id=1)


def missing_labels(profile: CompanyProfile) -> list[str]:
    return [FIELDS[name][0] for name in profile.missing]


def save_profile(session: Session, values: dict[str, str]) -> CompanyProfile:
    """Check lengths and store the profile. Raises ValueError with a message."""
    for name, (label, limit) in FIELDS.items():
        if len((values.get(name) or "").strip()) > limit:
            raise ValueError(f"The {label.lower()} is too long.")
    website = (values.get("website") or "").strip()
    if website and not website.lower().startswith(("http://", "https://")):
        raise ValueError("The website must start with https:// (or http://).")
    profile = get_profile(session)
    for name in FIELDS:
        setattr(profile, name, (values.get(name) or "").strip() or None)
    if values.get("vat_form") == "1":  # the VAT settings for reports (only when the form has them)
        profile.vat_registered = values.get("vat_registered") == "yes"
        for name, label in (("vat_rate_uk", "UK VAT rate"), ("vat_rate_fr", "FR VAT rate")):
            try:
                rate = Decimal((values.get(name) or "20").strip())
            except InvalidOperation:
                raise ValueError(f"The {label} must be a number, like 20.") from None
            if not 0 <= rate <= 50:
                raise ValueError(f"The {label} must be between 0 and 50%.")
            setattr(profile, name, rate)
    session.add(profile)
    return profile
