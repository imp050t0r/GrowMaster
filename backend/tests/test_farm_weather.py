"""Farm weather is read-only, unit-safe and never fails the dashboard."""
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

import app.main as main
from app import farm_weather, irrigation_routes
from app.models import Bed, Task
from test_succession import setup


class Reply:
    def __init__(self, value, status_code=200):
        self.value, self.status_code = value, status_code

    def json(self):
        return self.value


class FakeHome:
    def __init__(self, states, forecast=None, status_code=200):
        self.states, self.forecast, self.status_code = states, forecast, status_code
        self.posts, self.gets = [], 0

    def __call__(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, headers=None):
        self.gets += 1
        return Reply(self.states, self.status_code)

    def post(self, url, headers=None, json=None):
        self.posts.append((url, json))
        return Reply({"service_response": {json["entity_id"]: {"forecast": self.forecast}}})


@pytest.fixture
def home(monkeypatch):
    def install(*args, **kwargs):
        fake = FakeHome(*args, **kwargs)
        farm_weather._cache.update(key=None, expires=0.0, value=None)
        monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: ("http://ha:8123", "secret"))
        monkeypatch.setattr(farm_weather.httpx, "Client", fake)
        return fake
    monkeypatch.delenv("HOME_ASSISTANT_FORECAST_ENTITY", raising=False)
    monkeypatch.delenv("HOME_ASSISTANT_WEATHER_ENTITIES", raising=False)
    return install


def entity(name="weather.forecast_home", **attributes):
    return {"entity_id": name, "state": "sunny", "attributes": attributes}


def test_forecast_uses_local_days_and_flags_risks(home):
    # 23:00 UTC is already the next day in Slovenia.
    fake = home([entity(temperature_unit="°C", precipitation_unit="mm", wind_speed_unit="m/s")], [
        {"datetime": "2026-12-28T23:00:00+00:00", "temperature": 4, "templow": -2.5, "precipitation": 0, "wind_speed": 2},
        {"datetime": "2026-12-29T23:00:00+00:00", "temperature": 7, "templow": 2, "precipitation": 14.2, "wind_speed": 12},
    ])
    result = farm_weather.farm_weather()
    assert [day["date"] for day in result["days"]] == ["2026-12-29", "2026-12-30"]
    assert [[alert["type"] for alert in day["alerts"]] for day in result["days"]] == [["frost"], ["rain", "wind"]]
    assert result["days"][0]["alerts"][0]["text"] == "zmrzal, najnižja -2,5 °C"
    assert [url.split("/api/")[1] for url, _ in fake.posts] == ["services/weather/get_forecasts?return_response"]


def test_imperial_units_are_converted(home):
    home([entity(temperature_unit="°F", precipitation_unit="in", wind_speed_unit="mph")],
         [{"datetime": "2026-06-01T10:00:00+00:00", "temperature": 68, "templow": 41, "precipitation": 0.5, "wind_speed": 10}])
    day = farm_weather.farm_weather()["days"][0]
    assert (day["high_c"], day["low_c"], day["rain_mm"], day["wind_kmh"]) == (20.0, 5.0, 12.7, 16.1)


def test_only_fresh_configured_sensors_are_shown(home, monkeypatch):
    monkeypatch.setenv("HOME_ASSISTANT_WEATHER_ENTITIES", "sensor.ws90_temp,sensor.ws90_old,sensor.missing")
    now = datetime.now(timezone.utc)
    sensor = lambda name, updated: {"entity_id": name, "state": "3.4", "last_updated": updated.isoformat(),
                                    "attributes": {"friendly_name": "WS90", "unit_of_measurement": "°C"}}
    home([sensor("sensor.ws90_temp", now), sensor("sensor.ws90_old", now - timedelta(hours=7)), sensor("sensor.private", now)])
    result = farm_weather.farm_weather()
    assert [item["entity_id"] for item in result["sensors"]] == ["sensor.ws90_temp"]
    assert result["available"] is True and result["days"] == []


def test_failures_are_reported_without_details(home, monkeypatch):
    home([], status_code=401)
    assert farm_weather.farm_weather()["message"] == "Home Assistant je zavrnil žeton."
    fake = home([])
    def broken(url, headers=None):
        raise httpx.ConnectError("http://ha:8123 secret")
    fake.get = broken
    result = farm_weather.farm_weather()
    assert result["available"] is False and "secret" not in result["message"]


def test_result_is_cached_and_missing_connection_is_normal(home, monkeypatch):
    fake = home([entity()], [{"datetime": "2026-06-01T10:00:00+00:00", "templow": 9}])
    farm_weather.farm_weather()
    farm_weather.farm_weather()
    assert fake.gets == 1
    monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: (None, None))
    assert farm_weather.farm_weather()["configured"] is False


@pytest.mark.parametrize("review,expected", [
    (date(2026, 12, 28), date(2027, 1, 15)), (date(2026, 11, 1), date(2027, 1, 15)),
    (date(2027, 1, 14), date(2027, 1, 21)), (date(2026, 5, 4), date(2026, 5, 11))])
def test_empty_bed_planning_follows_the_season(review, expected):
    assert main.empty_bed_planning_date(review) == expected


def test_empty_beds_share_one_suggestion_until_it_is_done(setup):
    db = setup[0]
    db.add_all([Bed(farm_id=1, name=f"Z{i}", width_m=1, length_m=5, status="empty") for i in range(3)])
    db.commit()
    day = date(2026, 12, 28)
    planning = lambda when=day: [item for item in main.build_task_review(db, when, 7)["suggestions"]
                                 if item["task_type"] == "bed_planning"]
    assert len(planning()) == 1
    assert planning()[0]["bed_id"] is None and "Z0, Z1, Z2" in planning()[0]["title"]
    task = Task(farm_id=1, title="Načrt", task_type="bed_planning", due_date=date(2027, 1, 15))
    db.add(task)
    db.commit()
    assert planning() == []
    task.status = "completed"
    db.commit()
    assert planning() == []
    assert len(planning(date(2027, 2, 20))) == 1
