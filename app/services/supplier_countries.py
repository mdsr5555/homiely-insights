"""Supplier countries (the Suppliers form's dropdown) and what the Supplier Agreement needs from
a supplier in each: the business registration details differ by country.

To add a country: add it to COUNTRIES (its fields, in the order shown) and, if people type it in
other ways, to ALIASES. Fields not listed for a country are hidden on the form and left out of
its agreement (anything already saved in them is kept).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str  # the Supplier column
    label: str  # on the form and in the agreement
    hint: str = ""
    required: bool = True  # for the Supplier Agreement (the form itself saves without it)


REPRESENTATIVE = Field("representative_name", "Authorised representative", "Who signs for them.")
DESIGNATION = Field("representative_title", "Designation", "e.g. Director, Sales Manager.", required=False)

COUNTRIES: dict[str, list[Field]] = {
    "China": [
        Field("registration_number", "USCC (business registration number)", "统一社会信用代码, 18 characters."),
        REPRESENTATIVE, DESIGNATION,
    ],
    "Pakistan": [
        Field("registration_number", "SECP company registration number (CUIN)", "From the SECP certificate of incorporation."),
        Field("ntn", "NTN (National Tax Number)", "From FBR."),
        Field("strn", "STRN (sales tax registration)", "Optional.", required=False),
        REPRESENTATIVE, DESIGNATION,
    ],
    "United Kingdom": [
        Field("registered_name", "Companies House registered name", "Exactly as on Companies House."),
        Field("registration_number", "Company registration number (CRN)", "8 characters, e.g. 12345678 or SC123456."),
        Field("vat_number", "VAT number", "Optional, e.g. GB123456789.", required=False),
        REPRESENTATIVE, DESIGNATION,
    ],
}
# Any other country (a supplier saved before the dropdown, not yet changed): as before.
OTHER: list[Field] = [Field("registration_number", "Business registration number"), REPRESENTATIVE, DESIGNATION]
# Every country-specific column (kept even when the chosen country doesn't use it).
DETAIL_FIELDS = ("registered_name", "registration_number", "vat_number", "ntn", "strn", "representative_name", "representative_title")
MAX_LENGTHS = {"registered_name": 200, "registration_number": 50, "vat_number": 30, "ntn": 30, "strn": 30,
               "representative_name": 200, "representative_title": 200}

# How people have typed the countries (lower case, spaces and dots squeezed out): matched to the list.
ALIASES = {
    "china": "China", "cn": "China", "prc": "China", "peoplesrepublicofchina": "China", "mainlandchina": "China",
    "中国": "China", "chinamainland": "China",
    "pakistan": "Pakistan", "pk": "Pakistan", "islamicrepublicofpakistan": "Pakistan",
    "unitedkingdom": "United Kingdom", "uk": "United Kingdom", "gb": "United Kingdom", "greatbritain": "United Kingdom",
    "england": "United Kingdom", "scotland": "United Kingdom", "wales": "United Kingdom", "northernireland": "United Kingdom",
    "britain": "United Kingdom", "unitedkingdomofgreatbritainandnorthernireland": "United Kingdom",
}

USCC_LENGTH = 18
CRN = re.compile(r"^(\d{8}|[A-Z]{2}\d{6})$")


def match(text: str | None) -> str | None:
    """The list's name for a country as typed (None: not in the list)."""
    key = re.sub(r"[\s.'’,()-]", "", (text or "")).lower()
    if not key:
        return None
    for name in COUNTRIES:
        if key == re.sub(r"\s", "", name).lower():
            return name
    return ALIASES.get(key)


def fields(country: str | None) -> list[Field]:
    return COUNTRIES.get(country or "", OTHER)


def warnings(country: str | None, values) -> list[str]:
    """Format checks: only warnings, the supplier still saves (shown so they can be fixed)."""
    get = (lambda name: (values.get(name) or "").strip()) if isinstance(values, dict) else (lambda name: (getattr(values, name) or "").strip())
    found = []
    reg = get("registration_number")
    if country == "China" and reg and len(reg) != USCC_LENGTH:
        found.append(f"The USCC has {len(reg)} characters; a Chinese USCC has {USCC_LENGTH}.")
    if country == "United Kingdom":
        if reg and not CRN.match(reg.upper().replace(" ", "")):
            found.append("The company registration number (CRN) should be 8 characters, e.g. 12345678 or SC123456.")
        vat = get("vat_number").upper().replace(" ", "")
        if vat and not re.fullmatch(r"GB(\d{9}|\d{12}|GD\d{3}|HA\d{3})", vat):
            found.append("The VAT number should look like GB123456789.")
    return found


def agreement_rows(supplier) -> list[tuple[str, str]]:
    """The supplier's registration details as the agreement shows them (filled-in fields only)."""
    return [(f.label, (getattr(supplier, f.name) or "").strip()) for f in fields(supplier.country)
            if f.name not in ("representative_name", "representative_title", "registered_name")
            and (getattr(supplier, f.name) or "").strip()]


def missing(supplier) -> list[Field]:
    """What the Supplier Agreement still needs from this supplier (per its country)."""
    return [f for f in fields(supplier.country) if f.required and not (getattr(supplier, f.name) or "").strip()]
