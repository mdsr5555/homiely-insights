"""Countries and currencies for HR: where someone works, what they're paid in, and when that
country's tax year starts (for year-to-date figures and the payroll retention period).

The tax-year start for each country can be changed on the Payroll page (hr.country_settings);
these are the defaults. UK employees also get the UK-only fields (NI, tax code, student loan,
pension, right to work) and payslip lines (PAYE, NI); everyone else gets generic ones.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

UK = "GB"


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    currency: str
    tax_year_start: tuple[int, int]  # (month, day)


COUNTRIES = {c.code: c for c in (
    Country("GB", "United Kingdom", "GBP", (4, 6)),
    Country("PK", "Pakistan", "PKR", (7, 1)),
    Country("IN", "India", "INR", (4, 1)),
    Country("BD", "Bangladesh", "BDT", (7, 1)),
    Country("AE", "United Arab Emirates", "AED", (1, 1)),
    Country("CN", "China", "CNY", (1, 1)),
    Country("IE", "Ireland", "EUR", (1, 1)),
    Country("FR", "France", "EUR", (1, 1)),
    Country("DE", "Germany", "EUR", (1, 1)),
    Country("ES", "Spain", "EUR", (1, 1)),
    Country("IT", "Italy", "EUR", (1, 1)),
    Country("NL", "Netherlands", "EUR", (1, 1)),
    Country("PL", "Poland", "PLN", (1, 1)),
    Country("US", "United States", "USD", (1, 1)),
    Country("CA", "Canada", "CAD", (1, 1)),
    Country("AU", "Australia", "AUD", (7, 1)),
    Country("PH", "Philippines", "PHP", (1, 1)),
)}
CURRENCIES = {"GBP": "£", "EUR": "€", "USD": "$", "PKR": "PKR", "INR": "₹", "BDT": "BDT", "AED": "AED",
              "CNY": "CNY", "PLN": "PLN", "CAD": "CAD", "AUD": "AUD", "PHP": "PHP"}
ENGAGEMENT_TYPES = {"employee": "Employee", "contractor": "Contractor"}
PAYMENT_METHODS = {"bank_transfer": "Bank transfer", "wise": "Wise", "other": "Other"}
COUNTRY_CHOICES = {code: c.name for code, c in sorted(COUNTRIES.items(), key=lambda item: (item[0] != UK, item[1].name))}
CURRENCY_CHOICES = {code: code for code in CURRENCIES}


def money(currency: str | None, amount) -> str:
    """£1,234.56, €1,234.56, $1,234.56, or PKR 150,000.00 (a minus sign in front when negative)."""
    if amount is None:
        return "–"
    value = Decimal(amount)
    symbol = CURRENCIES.get(currency or "GBP", currency or "")
    sign = "−" if value < 0 else ""
    number = f"{abs(value):,.2f}"
    return f"{sign}{symbol}{number}" if len(symbol) == 1 else f"{sign}{symbol} {number}"


def name(code: str | None) -> str:
    return COUNTRIES[code].name if code in COUNTRIES else (code or "")


def tax_year_start(db: Session | None, country: str | None) -> tuple[int, int]:
    """(month, day) the tax year starts in `country`: the Payroll page's setting, or the default."""
    from app.hr.models import CountrySetting

    country = country or UK
    if db is not None:
        row = db.scalar(select(CountrySetting).where(CountrySetting.country == country))
        if row is not None:
            return row.tax_year_start_month, row.tax_year_start_day
    return COUNTRIES[country].tax_year_start if country in COUNTRIES else (1, 1)


def tax_year(day: date, start: tuple[int, int]) -> tuple[date, date]:
    """The tax year containing `day`, for a year starting on `start` (month, day)."""
    month, first_day = start
    begins = date(day.year if day >= date(day.year, month, first_day) else day.year - 1, month, first_day)
    nxt = date(begins.year + 1, month, first_day)
    return begins, date.fromordinal(nxt.toordinal() - 1)


def tax_year_label(day: date, start: tuple[int, int]) -> str:
    begins, ends = tax_year(day, start)
    return str(begins.year) if begins.year == ends.year else f"{begins.year}/{str(ends.year)[-2:]}"
