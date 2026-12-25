"""Pump capacity, pipe flow and the test mode that never sends a command."""
import math
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import irrigation_hydraulics as hydraulics
from app import irrigation_hydraulics_routes as water
from app import irrigation_routes as routes
from app.backups import create_backup_bytes, parse_backup
from app.database import get_db
from app.models import Bed, IrrigationBedProfile
from test_irrigation import irrigation
from test_smart_irrigation_live_format import LOCAL, linked_bed

PIPE = {"id": "trak", "name": "Trak", "emitter_spacing_cm": 20, "emitter_flow_l_h": 1, "rated_pressure_bar": 1}


def settings(**changes):
    return {"pump_flow_m3_h": 4.5, "pressure_bar": 2, "reserve_pct": 10, "max_open_valves": 4,
            "pipes": [PIPE], "beds": {"1": {"pipe_id": "trak", "lines": 4, "length_m": 10}}, **changes}


def flow(**pipe):
    return hydraulics.bed_flow(hydraulics.Hydraulics.model_validate(settings(pipes=[{**PIPE, **pipe}])), 1)


def test_flow_depends_on_pressure_pipe_and_regulator():
    assert hydraulics.Hydraulics.model_validate(settings()).available_l_min == pytest.approx(67.5)
    # 4 x 10 m / 0.2 m = 200 emitters x 1 l/h, at twice the rated pressure.
    assert flow()[0] == pytest.approx(200 / 60 * math.sqrt(2))
    assert flow(pressure_compensating=True)[0] == pytest.approx(200 / 60)
    assert flow(regulator_bar=1)[0] == pytest.approx(200 / 60)
    value, problem = flow(max_pressure_bar=1)
    assert value is None and "regulator" in problem
    assert flow(max_pressure_bar=1, regulator_bar=1)[0] == pytest.approx(200 / 60)


@pytest.mark.parametrize("limit,max_open", [(67.5, 4), (67.5, 2), (30, 72)])
def test_schedule_never_exceeds_water_or_valves(limit, max_open):
    runs = [hydraulics.Run(str(i), 60 * (1 + i * 7 % 11), 5 + i * 3 % 25) for i in range(30)]
    placed, steps, total = hydraulics.schedule(runs, limit, max_open)
    assert sorted(run.key for run, _, _ in placed) == sorted(run.key for run in runs)
    assert all(end - start == run.seconds for run, start, end in placed)
    for step in steps:
        active = [run for run, start, end in placed if start <= step["start"] < end]
        assert {run.key for run in active} == set(step["keys"])
        assert sum(run.flow_l_min for run in active) <= limit + 1e-6 and len(active) <= max_open
    assert steps[-1]["end"] == total <= sum(run.seconds for run in runs)


def test_schedule_refuses_a_valve_that_cannot_fit():
    with pytest.raises(ValueError):
        hydraulics.schedule([hydraulics.Run("a", 60, 80)], 67.5, 4)


@pytest.fixture
def api(linked_bed):
    db, _, transport, posts = linked_bed
    transport.multiplier = 1.0
    app = FastAPI(); app.include_router(water.router); app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        yield db, client, transport, posts


def test_smart_irrigation_plan_is_only_read(api):
    db, client, transport, posts = api
    saved = client.put("/api/irrigation/hydraulics", json=settings()).json()
    assert saved["available_l_min"] == 67.5 and saved["beds"][0]["flow_l_min"] == 4.71
    plan = client.get("/api/irrigation/hydraulics/test-plan").json()
    row = plan["rows"][0]
    assert row["status"] == "run", row["reasons"]
    assert row["seconds"] == 600 and row["litres"] == 47.1 and row["readings"][0]["seconds"] == 600
    assert plan["steps"][0]["clock"] == "05:00:00" and plan["steps"][0]["clock_end"] == "05:10:00"
    assert plan["commands_sent"] == 0 and posts == []
    # The same pipe flow is used by the existing daily review.
    assert routes.daily_readiness(datetime.now(LOCAL).date(), db)["rows"][0]["estimated_litres"] == 47.14


def test_different_flow_in_smart_irrigation_is_reported(api, monkeypatch):
    _, client, _, _ = api
    client.put("/api/irrigation/hydraulics", json=settings())
    original = water.read_smart_irrigation
    for throughput, warned in ((8.0, True), (4.7, False), (None, False)):
        monkeypatch.setattr(water, "read_smart_irrigation", lambda entities, value=throughput: {
            entity: {**reading, "throughput_l_min": value} for entity, reading in original(entities).items()})
        row = client.get("/api/irrigation/hydraulics/test-plan").json()["rows"][0]
        assert any("Smart Irrigation računa" in text for text in row["warnings"]) is warned


def test_equal_minutes_work_before_anything_is_planted(irrigation, monkeypatch, tmp_path):
    db, _, _ = irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(routes.httpx, "Client", lambda **_: pytest.fail("No network in this test"))
    db.query(IrrigationBedProfile).delete()
    db.add_all([Bed(id=i, farm_id=1, name=f"C{i}", width_m=1, length_m=30, status="empty") for i in range(10, 15)])
    db.commit()
    app = FastAPI(); app.include_router(water.router); app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        beds = {str(i): {"pipe_id": "trak", "lines": 6, "length_m": 30} for i in range(10, 15)}
        assert client.put("/api/irrigation/hydraulics", json=settings(beds={"2": beds["10"]})).status_code == 422
        assert client.put("/api/irrigation/hydraulics", json=settings(pipes=[], beds=beds)).status_code == 422
        assert client.put("/api/irrigation/hydraulics", json=settings(beds=beds)).status_code == 200
        plan = client.get("/api/irrigation/hydraulics/test-plan?source=equal&minutes=10").json()
        # 21.2 l/min per bed: three fit into 67.5 l/min, so five beds need two rounds.
        assert [len(step["keys"]) for step in plan["steps"]] == [3, 2]
        assert plan["total_seconds"] == 1200 and plan["one_by_one_seconds"] == 3000
        assert next(row for row in plan["rows"] if row["beds"] == ["A1"])["status"] == "blocked"
        client.put("/api/irrigation/hydraulics", json=settings(beds=beds, pump_flow_m3_h=1))
        plan = client.get("/api/irrigation/hydraulics/test-plan?source=equal").json()
        assert plan["steps"] == [] and all(row["status"] == "blocked" for row in plan["rows"])


def test_daily_record_is_saved_once_and_only_when_chosen(api):
    db, client, _, posts = api
    client.put("/api/irrigation/hydraulics", json=settings())
    morning = datetime.now(LOCAL).replace(hour=5, minute=1)
    assert water.record_daily_test(db, morning) is None
    client.put("/api/irrigation/hydraulics", json=settings(daily_test=True))
    assert water.record_daily_test(db, morning.replace(hour=4)) is None
    assert water.record_daily_test(db, morning)["rows"][0]["seconds"] == 600
    assert water.record_daily_test(db, morning) is None
    assert len(client.get("/api/irrigation/hydraulics/test-log").json()["plans"]) == 1
    assert posts == []


def test_settings_are_in_the_backup(api):
    db, client, _, _ = api
    client.put("/api/irrigation/hydraulics", json=settings())
    assert parse_backup(create_backup_bytes(db)[0]).rows_by_table["irrigation_hydraulics"][0]["farm_id"] == 1
