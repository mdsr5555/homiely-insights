import pytest

from app.config import Settings, parse_marketplaces


def test_parse_marketplaces():
    assert parse_marketplaces("UK") == ("UK",)
    assert parse_marketplaces(" fr, uk ") == ("UK", "FR")  # standard order
    with pytest.raises(ValueError):
        parse_marketplaces("UK,DE")
    with pytest.raises(ValueError):
        parse_marketplaces(" , ")


def test_default_is_uk_only(monkeypatch):
    monkeypatch.delenv("ENABLED_MARKETPLACES", raising=False)
    assert Settings(database_url="sqlite://", _env_file=None).marketplaces == ("UK",)


def test_bad_setting_is_rejected_at_startup(monkeypatch):
    monkeypatch.setenv("ENABLED_MARKETPLACES", "UK,XX")
    with pytest.raises(ValueError):
        Settings(database_url="sqlite://", _env_file=None)
