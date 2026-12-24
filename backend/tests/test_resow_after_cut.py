"""One cut, then the bed is sown again: planning, harvest entry and crop water use."""
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import irrigation_routes
from app.main import create_crop_plan, create_harvest, planning_calendar
from app.models import CropPlan, Harvest, Planting
from app.planting_advisor import is_leaf_cut, repeated_harvest
from app.schemas import CropPlanCreate, HarvestCreate
from app.succession import next_sowing_estimate, release_estimate
from test_irrigation import BP, irrigation
from test_production_planner import END, START, prepare, request
from test_rotation_and_season import SOWING, add_crop
from test_succession import setup
from types import SimpleNamespace as NS


@pytest.mark.parametrize("methods,duration,repeated,leaf", [
    ("baby_leaf,cut_and_regrow", None, False, True), ("leaf", None, False, True), ("full_size", None, False, False),
    ("green_fruit", 60, True, False), ("pods", 21, True, False), ("outer_leaves", None, True, False), (None, None, False, False)])
def test_leaf_crops_are_cut_once_and_fruit_crops_keep_the_bed(methods, duration, repeated, leaf):
    variety = NS(harvest_methods=methods, harvest_duration_days=duration, max_regrowth_cuts=3)
    assert repeated_harvest(variety) is repeated and is_leaf_cut(variety) is leaf


def leaf_crop(db):
    crop = add_crop(db, "Rukola T", "Brassicaceae", outdoor="3,4,5,6", protected="3,4,5,6", days=28)
    crop.varieties[0].harvest_methods = "baby_leaf,cut_and_regrow"
    crop.varieties[0].planting_method = "direct"; crop.varieties[0].max_regrowth_cuts = 3
    db.commit()
    return crop


def plan(db, bed, crop, **values):
    return create_crop_plan(CropPlanCreate(bed_id=bed.id, crop_id=crop.id, variety_id=crop.varieties[0].id,
        sowing_date=SOWING, expected_yield_kg=5, **values), db)


def test_each_plan_starts_the_day_after_the_previous_cut(setup):
    db, beds, *_ = setup
    result = plan(db, beds[0], leaf_crop(db), succession_count=3, resow_after_harvest=True)
    rows = db.scalars(select(CropPlan).where(CropPlan.series_id == result["series_id"]).order_by(CropPlan.sowing_date)).all()
    assert [r.sowing_date for r in rows] == [SOWING + timedelta(days=29 * n) for n in range(3)]
    assert all(release_estimate(r) == (r.expected_harvest_date, "manual") for r in rows)
    assert len(result["warnings"]) == 1 and "ni predvidena" in result["warnings"][0]  # The third sowing is in July.


def test_later_release_moves_the_next_sowing(setup):
    db, beds, *_ = setup
    crop = leaf_crop(db); first = SOWING + timedelta(days=30)
    rows = plan(db, beds[0], crop, succession_count=2, resow_after_harvest=True, expected_harvest_date=first,
                expected_bed_release_date=first + timedelta(days=5))["plans"]
    assert rows[1]["sowing_date"] == first + timedelta(days=6)
    assert rows[1]["expected_harvest_date"] == rows[1]["sowing_date"] + timedelta(days=30)
    with pytest.raises(HTTPException):
        plan(db, beds[0], crop, expected_harvest_date=first, expected_bed_release_date=first - timedelta(days=1))


def test_last_cut_frees_the_bed_on_the_harvest_date(setup):
    db, beds, variety, planting, *_ = setup
    current = planting(); db.commit()
    entry = dict(planting_id=current.id, quantity_kg=3, quality="A", finish_planting=True)
    with pytest.raises(HTTPException):
        create_harvest(HarvestCreate(**entry, harvest_date=date.today() + timedelta(days=1)), db)
    yesterday = date.today() - timedelta(days=1)
    assert create_harvest(HarvestCreate(**entry, harvest_date=yesterday), db)["bed_freed"]
    assert current.status == "completed" and current.completed_on == yesterday and current.bed.status == "empty"
    with pytest.raises(HTTPException):
        create_harvest(HarvestCreate(**entry, harvest_date=yesterday), db)
    assert len(db.scalars(select(Harvest).where(Harvest.planting_id == current.id)).all()) == 1


def test_planner_proposes_leaf_crop_with_resowings(setup):
    db, beds, _, _, new_plan, client = prepare(setup)
    crop = leaf_crop(db)
    report = request(client, [crop.id]).json()
    row = next(p for p in report["proposals"] if p["bed_id"] == beds[0].id)
    assert row["resowings"]
    dates = [date.fromisoformat(r["sowing_date"]) for r in row["resowings"]]
    assert dates == sorted(set(dates)) and dates[0] > date.fromisoformat(row["sowing_date"]) and dates[-1] <= END


def test_only_zones_without_any_planting_are_empty(irrigation):
    db, client, _ = irrigation
    assert client.put("/api/irrigation/beds/1", json={**BP, "smart_irrigation_entity": "sensor.smart_irrigation_a1"}).status_code == 200
    assert irrigation_routes.empty_zones(db) == {"sensor.smart_irrigation_a1": [1]}
    from app.models import Variety
    db.add(Variety(id=1, crop_id=1, name="T", days_to_harvest=40, days_spring=40, days_summer=40, days_autumn=40, days_winter=40))
    db.add(Planting(farm_id=1, bed_id=1, crop_id=1, variety_id=1, sowing_date=date.today(),
                    expected_harvest_date=date.today() + timedelta(days=40), status="active")); db.commit()
    assert irrigation_routes.empty_zones(db) == {}


def test_kc_sync_sets_planted_beds_and_zeroes_empty_ones(irrigation, monkeypatch):
    db, client, _ = irrigation
    from datetime import datetime
    from app.models import Bed, Variety
    db.add(Bed(id=3, farm_id=1, name="A2", width_m=1, length_m=10, status="empty"))
    db.add(Variety(id=1, crop_id=1, name="T", days_to_harvest=40, days_spring=40, days_summer=40, days_autumn=40, days_winter=40))
    db.add(Planting(farm_id=1, bed_id=1, crop_id=1, variety_id=1, sowing_date=date.today(),
                    expected_harvest_date=date.today() + timedelta(days=40), status="active")); db.commit()
    for bed, zone in ((1, "a1"), (3, "a2")):
        assert client.put(f"/api/irrigation/beds/{bed}", json={**BP, "smart_irrigation_entity": f"sensor.smart_irrigation_{zone}"}).status_code == 200
    sent = []

    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get(self, url, headers): return NS(status_code=200, json=lambda: {"attributes": {"multiplier": 1.0}})
        def post(self, url, headers, json): sent.append((url.rsplit("/", 1)[1], json)); return NS(status_code=200)

    monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: ("http://ha", "t"))
    monkeypatch.setattr(irrigation_routes.httpx, "Client", Client)
    assert irrigation_routes._sync_kc_only({}, datetime.now(), db)["updated_zones"] == 2
    assert sent == [("set_multiplier", {"entity_id": "sensor.smart_irrigation_a1", "new_multiplier_value": 0.5}),
                    ("set_multiplier", {"entity_id": "sensor.smart_irrigation_a2", "new_multiplier_value": 0})]


def cycle(methods, duration=None, release=None, today_offset=0):
    return NS(expected_bed_release_date=release, expected_harvest_date=SOWING, dynamic_dtm_explanation=None,
              crop=NS(name="X", category="Y"),
              variety=NS(harvest_methods=methods, harvest_duration_days=duration, outdoor_months="5", protected_months="5"))


@pytest.mark.parametrize("record,expected,in_season", [
    (cycle("baby_leaf,cut_and_regrow"), SOWING + timedelta(days=1), True),
    (cycle("green_fruit", 60), SOWING + timedelta(days=61), False),
    (cycle("baby_leaf", release=SOWING + timedelta(days=4)), SOWING + timedelta(days=5), True)])
def test_next_sowing_follows_the_harvest(record, expected, in_season):
    result = next_sowing_estimate(record, "outdoor", today=SOWING - timedelta(days=20))
    assert result["date"] == expected and result["same_crop_in_season"] is in_season and not result["overdue"]
    late = next_sowing_estimate(record, "outdoor", today=SOWING + timedelta(days=90))
    assert late["overdue"] and late["date"] == SOWING + timedelta(days=90)
    assert next_sowing_estimate(cycle("outer_leaves"), today=SOWING) is None


def test_calendar_shows_next_sowing_until_the_bed_has_a_plan(setup):
    db, beds, variety, planting, new_plan, _ = setup
    current = planting(); db.commit()
    events = lambda: [e for e in planning_calendar(start=date.today(), end=date.today() + timedelta(days=200), db=db)["events"]
                      if e["type"] == "next_sowing"]
    row, = events()
    assert row["bed"] == current.bed.name and row["date"] > current.expected_harvest_date
    new_plan(); db.commit()
    assert not events()
