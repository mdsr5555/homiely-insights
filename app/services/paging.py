"""One pager for every paginated list: "Show 25 / 50 / 100" (25 by default, remembered per user),
page numbers with the current one highlighted, Previous / Next (templates: _pager.html)."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlencode

SIZES = (25, 50, 100)
DEFAULT_SIZE = 25


def page_size(request, db=None) -> int:
    """The list size: ?per_page= when it's one of SIZES (then remembered for the signed-in user),
    otherwise the user's remembered size, otherwise 25."""
    viewer = getattr(request.state, "user", None)  # a plain copy (accounts.Viewer): load the user
    user = None
    if viewer is not None and db is not None:
        from app.models import User
        user = db.get(User, viewer.id)
    raw = request.query_params.get("per_page", "")
    if raw.isdigit() and int(raw) in SIZES:
        size = int(raw)
        if user is not None and db is not None and user.page_size != size:
            user.page_size = size
            db.commit()
        return size
    remembered = getattr(user, "page_size", None)
    return remembered if remembered in SIZES else DEFAULT_SIZE


@dataclass
class Pager:
    page: int
    pages: int
    per_page: int
    count: int
    base: str  # the list's path, e.g. /catalogue
    params: dict = field(default_factory=dict)  # the filters to keep (no page, no per_page)
    sizes: tuple = SIZES

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    def url(self, page: int | None = None, per_page: int | None = None) -> str:
        query = {k: v for k, v in self.params.items() if v not in (None, "")}
        if per_page is not None:
            query["per_page"] = per_page
        if page is not None and page > 1:
            query["page"] = page
        return self.base + ("?" + urlencode(query, doseq=True) if query else "")

    def numbers(self) -> list[int | None]:
        """The page numbers to show: the first, the last and two either side of the current one;
        None marks a gap (…)."""
        wanted = {1, self.pages, *range(self.page - 2, self.page + 3)}
        found: list[int | None] = []
        for number in sorted(n for n in wanted if 1 <= n <= self.pages):
            if found and found[-1] is not None and number - found[-1] > 1:
                found.append(None)
            found.append(number)
        return found


def paginate(count: int, page: int, per_page: int, base: str, **params) -> Pager:
    pages = max(1, (count + per_page - 1) // per_page)
    return Pager(min(max(page, 1), pages), pages, per_page, count, base, params)
