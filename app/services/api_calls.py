"""Counting the API calls a sync makes (Amazon SP-API, eBay), for the manual Sync buttons.

    with counting() as calls:
        jobs.sync_sales()
    calls  # {"amazon": 14}

Every Amazon call goes through amazon.with_backoff and every eBay call through ebay.Client.request
or ebay.token_grant; each attempt (retries included) counts once. Outside counting() nothing is
recorded.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_calls: ContextVar[dict | None] = ContextVar("api_calls", default=None)


def count(provider: str) -> None:
    calls = _calls.get()
    if calls is not None:
        calls[provider] = calls.get(provider, 0) + 1


@contextmanager
def counting() -> Iterator[dict]:
    calls: dict = {}
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)
