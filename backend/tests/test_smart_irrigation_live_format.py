"""Formats returned by Smart Irrigation 2026.12.0: seconds as "s", local time without offset."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import irrigation_routes as routes
from app.models import IrrigationBedProfile, IrrigationSmartMapping, IrrigationStationMapping, Planting, Variety
from test_irrigation import irrigation

LOCAL = ZoneInfo("Europe/Ljubljana")


def test_local_time_without_offset_is_understood():
    winter = routes.smart_irrigation_calculated_at({"attributes": {"last_calculated": "2026-12-23 23:00:00"}})
    assert winter == datetime(2026, 12, 23, 22, tzinfo=timezone.utc)
    summer = routes.smart_irrigation_calculated_at({"attributes": {"last_calculated": "2026-07-01 04:00:00"}})
    assert summer == datetime(2026, 7, 1, 2, tzinfo=timezone.utc)


@pytest.mark.parametrize("calculated,now,fresh", [
    ((24, 4), (24, 5), True), ((24, 4), (24, 20), True), ((23, 23), (24, 4), True),
    ((23, 23), (24, 7), False), ((23, 4), (24, 5), False), ((24, 6), (24, 5), False)])
def test_calculation_is_fresh_for_its_own_day(calculated, now, fresh):
    make = lambda value: datetime(2026, 12, *value, tzinfo=LOCAL)
    assert routes.smart_irrigation_is_fresh(make(calculated), make(now)) is fresh


class HomeAssistant:
    """Minimal fake transport recording every service call."""
    multiplier = 0.5
    def __init__(self, posts):
        self.posts = posts
    def __call__(self, **kwargs):
        return self
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def get(self, url, headers=None):
        attributes = {"unit_of_measurement": "s", "multiplier": self.multiplier,
                      "last_calculated": datetime.now(LOCAL).strftime("%Y-%m-%d %H:%M:%S")}
        return Response({"state": "600", "attributes": attributes, "last_updated": datetime.now(timezone.utc).isoformat()})
    def post(self, url, headers=None, json=None):
        self.posts.append((url.rsplit("/api/services/", 1)[1], json))
        return Response([])


class Response:
    status_code = 200
    def __init__(self, value):
        self.value = value
    def json(self):
        return self.value


@pytest.fixture
def linked_bed(irrigation, monkeypatch, tmp_path):
    db, client, _ = irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(routes, "home_assistant_config", lambda: ("http://ha:8123", "token"))
    db.query(IrrigationBedProfile).delete()
    db.add(Variety(id=1, crop_id=1, name="Solata", days_to_harvest=40, days_spring=40, days_summer=40, days_autumn=40, days_winter=40))
    db.add(Planting(farm_id=1, bed_id=1, crop_id=1, variety_id=1, sowing_date=date.today() - timedelta(days=20),
                    expected_harvest_date=date.today() + timedelta(days=20), status="active"))
    db.add(IrrigationStationMapping(farm_id=1, bed_id=1, station_entity="switch.opensprinkler_s01_station_enabled"))
    db.add(IrrigationSmartMapping(farm_id=1, bed_id=1, sensor_entity="sensor.smart_irrigation_a1"))
    db.commit()
    posts = []
    transport = HomeAssistant(posts)
    monkeypatch.setattr(routes.httpx, "Client", transport)
    return db, client, transport, posts


def test_linked_zone_is_readable_without_a_soil_profile(linked_bed):
    db, _, transport, _ = linked_bed
    transport.multiplier = 1.0
    row = routes.daily_readiness(date.today(), db)["rows"][0]
    assert row["ready"], row["reasons"]
    assert row["action"]["data"] == {"entity_id": "switch.opensprinkler_s01_station_enabled", "run_seconds": 600}


def test_home_assistant_mode_only_synchronizes_kc(linked_bed):
    db, client, transport, posts = linked_bed
    saved = client.put("/api/irrigation/automatic-irrigation", json={"enabled": True}).json()
    assert saved["executor"] == "home_assistant" and saved["run_after_local_time"] == "05:00"
    result = routes.automatic_irrigation_tick(db)
    assert result == {"status": "kc_synchronized", "updated_zones": 1, "started": 0}
    assert posts == [("smart_irrigation/set_multiplier",
                      {"entity_id": "sensor.smart_irrigation_a1", "new_multiplier_value": 1.0})]
    transport.multiplier = 1.0
    routes.automatic_irrigation_tick(db)
    assert len(posts) == 1  # Nothing changed, and no valve service was ever called.


def test_previously_enabled_installation_keeps_its_executor():
    assert routes.automatic_executor({"enabled": True}) == "growmaster"
    assert routes.automatic_executor({"enabled": False}) == "home_assistant"
