"""The Support menu's channels, and links to an order or a parcel on any platform or carrier."""
from dataclasses import dataclass
from urllib.parse import quote


@dataclass(frozen=True)
class Channel:
    key: str
    label: str
    live: bool  # False: shown as "coming later"


# The Support menu, in order. Only eBay is being built now (docs/support-agent-spec.md).
CHANNELS = (
    Channel("ebay", "eBay customer support", True),
    Channel("amazon", "Amazon customer support", False),
    Channel("tiktok", "TikTok Shop customer support", False),
    Channel("website", "Website customer support", False),
    Channel("temu", "Temu customer support", False),
)
BY_KEY = {c.key: c for c in CHANNELS}

# The seller's own order page ({} = the order ID, URL-encoded). Website and Temu orders have no
# fixed address: a claim keeps its own link for those.
ORDER_URLS = {
    "ebay": "https://www.ebay.co.uk/sh/ord/details?orderid={}",
    "amazon": "https://sellercentral.amazon.co.uk/orders-v3/order/{}",
    "tiktok": "https://seller-uk.tiktok.com/order/detail?order_no={}",
}

# The carrier's public tracking page ({} = the tracking number, URL-encoded).
TRACKING_URLS = {
    "evri": "https://www.evri.com/track/parcel/{}",
    "royal_mail": "https://www.royalmail.com/track-your-item#/tracking-results/{}",
    "yodel": "https://www.yodel.co.uk/tracking/{}",
}


def order_url(platform: str, order_id: str | None, own_url: str | None = None) -> str | None:
    """Where to open this order: the link typed on the claim, else the platform's own page."""
    if own_url:
        return own_url
    template = ORDER_URLS.get(platform)
    return template.format(quote(order_id.strip(), safe="")) if template and order_id and order_id.strip() else None


def tracking_url(carrier: str, number: str | None) -> str | None:
    template = TRACKING_URLS.get(carrier)
    return template.format(quote(number.strip(), safe="")) if template and number and number.strip() else None


def carrier_from_tracking(number: str | None) -> str | None:
    """The carrier a tracking number belongs to (the playbook's rule): C00HHA… Evri, 87RK… Yodel,
    …GB Royal Mail. None when it can't tell."""
    n = (number or "").strip().upper()
    if n.startswith("C00HHA"):
        return "evri"
    if n.startswith("87RK"):
        return "yodel"
    if n.endswith("GB") and len(n) >= 9:
        return "royal_mail"
    return None
