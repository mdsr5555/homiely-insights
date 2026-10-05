import pytest

from app.models import ForecastSettings
from app.services.forecast import get_forecast_settings, history_from_form, history_to_form


def test_history_shown_in_months_when_it_divides_evenly():
    assert history_to_form(180) == (6, "months")
    assert history_to_form(30) == (1, "months")
    assert history_to_form(45) == (45, "days")
    assert history_to_form(14) == (14, "days")


def test_history_stored_as_days():
    assert history_from_form(6, "months") == 180
    assert history_from_form(90, "days") == 90
    with pytest.raises(ValueError):
        history_from_form(3, "years")


def test_forecast_settings_row_is_created_with_defaults(db):
    assert db.get(ForecastSettings, 1) is None
    s = get_forecast_settings(db)
    assert (s.lead_time_days, s.safety_days, s.target_cover_days, s.history_days) == (60, 14, 90, 180)
    assert get_forecast_settings(db) is s  # one row only
