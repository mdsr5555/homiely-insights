"""Delivery addresses: DDP orders and shipment legs need a full address with a postcode."""
import re

from app.models import SHIPMENT_DESTINATIONS, CompanyProfile

UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}[0-9][A-Z0-9]?\s*[0-9][A-Z]{2}\b", re.IGNORECASE)
FR_POSTCODE = re.compile(r"\b[0-9]{5}\b")
MAX_ADDRESS = 1000


def address_problem(text: str | None, destination: str) -> str | None:
    """Why this address won't do for the destination, or None if it's fine."""
    label = SHIPMENT_DESTINATIONS.get(destination, destination)
    text = (text or "").strip()
    if not text:
        return f"Enter the full delivery address for {label}."
    if len(text) > MAX_ADDRESS:
        return f"The {label} address is too long."
    if destination == "other":
        return None  # Other may be outside the UK/France; do not require a UK postcode.
    pattern = FR_POSTCODE if destination == "amazon_fr" else UK_POSTCODE
    if not pattern.search(text):
        kind = "French postcode (5 digits)" if destination == "amazon_fr" else "UK postcode"
        return f"The {label} address needs a {kind}."
    return None


def company_address(profile: CompanyProfile | None) -> str:
    """Our registered address as a block (used to pre-fill Private UK deliveries)."""
    if profile is None:
        return ""
    lines = [profile.legal_name or profile.trading_name, profile.address, profile.city, profile.postcode, profile.country]
    return "\n".join(line.strip() for line in lines if line and line.strip())
