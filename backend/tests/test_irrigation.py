import hashlib
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.backups import create_backup_bytes, parse_backup, canonical_json, restore_parsed_backup
from app.database import Base, get_db
from app import irrigation_routes
from app.irrigation_routes import router
from app.migrations import add_irrigation_schema
from app.models import Bed, Crop, Farm, IrrigationDailyReport, Planting, Variety

CP={"kc_initial":0.5,"kc_mid":1,"kc_late":0.8,"root_depth_m":0.3,"depletion_fraction":0.3,"source":"Testni profil"}
BP={"field_capacity_pct":30,"wilting_point_pct":15,"efficiency_pct":80,"flow_l_min":2,
    "max_application_mm":30,"sensor_dry_pct":25,"sensor_wet_pct":65,"source":"Umerjena testna tla"}

@pytest.fixture
def irrigation():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine,expire_on_commit=False) as db:
        db.add_all([Farm(id=1,name="Namakanje"),Farm(id=2,name="Tuja"),Crop(id=1,name="Solata",family="A",category="B")]);db.flush()
        db.add_all([Bed(id=1,farm_id=1,name="A1",width_m=1,length_m=10,status="empty"),Bed(id=2,farm_id=2,name="B",width_m=1,length_m=5,status="empty")]);db.commit()
        app=FastAPI();app.include_router(router);app.dependency_overrides[get_db]=lambda:db
        with TestClient(app) as client:
            assert client.put("/api/irrigation/crops/1",json=CP).status_code==200
            assert client.put("/api/irrigation/beds/1",json=BP).status_code==200
            yield db,client,engine
    engine.dispose()

def payload(**changes):
    return {"bed_id":1,"crop_id":1,"day":str(date.today()),"stage":"mid","initial_depletion_mm":10,
            "eto_mm":5,"effective_rain_mm":0,"applied_irrigation_mm":0,"weather_source":"Ročni ET0",**changes}

def calc(client,**changes):
    return client.post("/api/irrigation/calculate",json=payload(**changes))

def test_balance_volume_time_and_no_preview_writes(irrigation):
    db,client,_=irrigation;r=calc(client).json()
    assert (r["taw_mm"],r["raw_mm"],r["depletion_mm"])==(45,13.5,15)
    assert (r["gross_mm"],r["litres"],r["minutes"])==(18.75,187.5,93.75)
    assert r["status"]=="irrigate" and r["remaining_depletion_mm"]==0
    assert not r["automatic_execution"] and r["confidence"]=="low"
    assert not db.dirty and not db.new and not db.scalar(select(IrrigationDailyReport))

def test_rain_and_applied_water_are_not_double_counted(irrigation):
    _,c,_=irrigation;r=calc(c,effective_rain_mm=2,applied_irrigation_mm=5).json()
    assert r["depletion_mm"]==9 and r["status"]=="hold" and r["litres"]==0
    assert calc(c,effective_rain_mm=100).json()["depletion_mm"]==0

def test_cap_preserves_remaining_deficit(irrigation):
    _,c,_=irrigation;c.put("/api/irrigation/beds/1",json={**BP,"max_application_mm":10})
    r=calc(c).json();assert r["gross_mm"]==10 and r["remaining_depletion_mm"]==7 and r["litres"]==100

def test_stage_and_no_flow(irrigation):
    _,c,_=irrigation;c.put("/api/irrigation/beds/1",json={**BP,"flow_l_min":None})
    assert calc(c,stage="initial").json()["etc_mm"]==2.5
    assert calc(c).json()["minutes"] is None

def test_dripline_specs_calculate_total_bed_flow(irrigation):
    _,client,_=irrigation
    response=client.put("/api/irrigation/beds/1",json={**BP,"flow_l_min":1,
        "dripline_total_length_m":40,"emitter_spacing_cm":20,"emitter_flow_l_h":2})
    assert response.status_code==200
    profile=client.get("/api/irrigation/profiles").json()["beds"][0]
    assert profile["flow_l_min"]==pytest.approx(6.6666667)
    assert profile["dripline_total_length_m"]==40

def test_dripline_specs_must_be_complete(irrigation):
    _,client,_=irrigation
    response=client.put("/api/irrigation/beds/1",json={**BP,"dripline_total_length_m":40})
    assert response.status_code==422

def test_missing_et0_is_not_zero(irrigation):
    _,c,_=irrigation;r=calc(c,eto_mm=None).json()
    assert r["status"]=="missing_data" and r["litres"] is None
    assert calc(c,eto_mm=0,initial_depletion_mm=0).json()["status"]=="hold"


def weather_input(**changes):
    now = datetime.now(timezone.utc)
    return {"source": "ha_smart_irrigation_ws90", "day": str(date.today()),
            "eto_mm": 5, "unit": "mm", "observed_at": (now - timedelta(minutes=10)).isoformat(),
            "calculated_at": (now - timedelta(minutes=5)).isoformat(), **changes}


def test_weather_et0_uses_growmaster_kc_and_never_calls_hardware(irrigation, monkeypatch):
    _, client, _ = irrigation
    def no_network(*args, **kwargs):
        pytest.fail("Weather input calculation must not contact HA or hardware")
    monkeypatch.setattr(irrigation_routes.httpx, "Client", no_network)
    response = calc(client, eto_mm=None, stage="initial", weather=weather_input())
    assert response.status_code == 200
    report = response.json()
    assert report["etc_mm"] == 2.5
    assert report["inputs"]["eto_mm"] == 5
    assert report["inputs"]["weather_source"] == "ha_smart_irrigation_ws90"
    assert report["automatic_execution"] is False
    assert "action" not in report


def test_zero_weather_et0_is_valid_and_preserved_in_daily_report(irrigation):
    _, client, _ = irrigation
    weather = weather_input(eto_mm=0)
    response = client.put("/api/irrigation/daily", json=payload(
        eto_mm=None, initial_depletion_mm=0, weather=weather))
    assert response.status_code == 200
    assert response.json()["status"] == "hold"
    stored = client.get(f"/api/irrigation/daily?day={date.today()}").json()["rows"][0]
    assert stored["inputs"]["weather"]["eto_mm"] == 0
    assert stored["inputs"]["weather"]["observed_at"]
    assert stored["automatic_execution"] is False


@pytest.mark.parametrize("changes", [
    {"eto_mm": None}, {"eto_mm": True}, {"eto_mm": "unavailable"},
    {"eto_mm": "NaN"}, {"eto_mm": "Infinity"}, {"eto_mm": -1}, {"eto_mm": 31},
    {"unit": "seconds"}, {"unit": "mm/h"}, {"source": "unknown"},
    {"run_seconds": 60}, {"observed_at": "2026-10-25T10:00:00"},
    {"calculated_at": "2026-10-25T10:00:00"},
])
def test_invalid_normalized_weather_is_rejected(irrigation, changes):
    _, client, _ = irrigation
    assert calc(client, eto_mm=None, weather=weather_input(**changes)).status_code == 422


@pytest.mark.parametrize("field", ["observed_at", "calculated_at"])
@pytest.mark.parametrize("age_hours", [-1, 7])
def test_stale_or_future_weather_does_not_overwrite_daily_report(irrigation, field, age_hours):
    _, client, _ = irrigation
    assert client.put("/api/irrigation/daily", json=payload()).status_code == 200
    before = client.get(f"/api/irrigation/daily?day={date.today()}").json()
    timestamp = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
    response = client.put("/api/irrigation/daily", json=payload(
        eto_mm=None, weather=weather_input(**{field: timestamp})))
    assert response.status_code == 422
    assert client.get(f"/api/irrigation/daily?day={date.today()}").json() == before


def test_weather_day_and_manual_et0_must_match(irrigation):
    _, client, _ = irrigation
    assert calc(client, weather=weather_input(eto_mm=4)).status_code == 422
    assert calc(client, weather=weather_input(day=str(date.today() - timedelta(days=1)))).status_code == 422
    assert calc(client, weather=weather_input()).status_code == 200


def test_weather_freshness_rechecked_when_parsed_payload_is_reused(irrigation, monkeypatch):
    db, _, _ = irrigation
    parsed = irrigation_routes.DayInput.model_validate(payload(weather=weather_input()))
    later = datetime.now(timezone.utc) + timedelta(hours=7)
    class LaterDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return later
    monkeypatch.setattr(irrigation_routes, "datetime", LaterDatetime)
    with pytest.raises(irrigation_routes.HTTPException) as exc:
        irrigation_routes.report_for(db, parsed)
    assert exc.value.status_code == 422


@pytest.mark.parametrize("age_seconds,expected", [(0, 200), (21600, 200), (21601, 422), (-1, 422)])
def test_weather_freshness_boundaries_with_timezone_offset(irrigation, monkeypatch, age_seconds, expected):
    _, client, _ = irrigation
    now = datetime.now(timezone.utc)
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(irrigation_routes, "datetime", FixedDatetime)
    timestamp = (now - timedelta(seconds=age_seconds)).astimezone(timezone(timedelta(hours=2))).isoformat()
    response = calc(client, weather=weather_input(observed_at=timestamp, calculated_at=timestamp))
    assert response.status_code == expected


@pytest.mark.parametrize("field", ["eto_mm", "day", "source", "unit", "observed_at", "calculated_at"])
def test_weather_metadata_is_required(irrigation, field):
    _, client, _ = irrigation
    weather = weather_input()
    del weather[field]
    assert calc(client, eto_mm=None, weather=weather).status_code == 422

def test_daily_readiness_lists_active_beds_and_missing_inputs(irrigation):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    assert result["active_beds"]==1 and result["ready_beds"]==0 and result["needs_attention"]==1
    assert result["rows"][0]["crop"]=="Solata" and not result["rows"][0]["ready"]
    assert result["rows"][0]["days_after_sowing"]==10 and result["rows"][0]["suggested_stage"]=="mid"
    assert result["rows"][0]["stage_progress_pct"]==25
    assert result["rows"][0]["stage_requires_confirmation"] is False
    assert any("ni shranjenega izračuna" in reason for reason in result["rows"][0]["reasons"])
    assert not result["automatic_execution"]

def test_daily_readiness_without_soil_sensor_uses_smart_irrigation_mode(irrigation):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation","smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    c.put("/api/irrigation/daily",json=payload())
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    assert result["rows"][0]["mode"]=="smart_irrigation"
    assert not any("senzor" in reason for reason in result["rows"][0]["reasons"])

def test_daily_readiness_with_soil_sensor_requires_fresh_sensor_read(irrigation,monkeypatch):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 1","entity_id":"sensor.wh51_group_1"})
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"soil_sensor","wh51_group":1,"smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    c.put("/api/irrigation/daily",json=payload(soil_moisture_pct=32,sensor_observed_at=datetime.now(timezone.utc).isoformat()))
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False);monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    assert result["rows"][0]["mode"]=="soil_sensor" and not result["rows"][0]["ready"]
    assert any("Povezava Home Assistant" in reason for reason in result["rows"][0]["reasons"])

def test_wh51_daily_readiness_prepares_action_for_the_bed_valve(irrigation,monkeypatch):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 1","entity_id":"sensor.wh51_group_1"})
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"soil_sensor","wh51_group":1,"irrigation_zone":"zone_1",
        "smart_irrigation_entity":"sensor.smart_irrigation_a1","opensprinkler_station_entity":"switch.bed_1_valve",
        "max_run_seconds":10000})
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123");monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def json(self):return {"state":"32","attributes":{"unit_of_measurement":"%"},"last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):assert url.endswith("sensor.wh51_group_1");return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    c.put("/api/irrigation/daily",json=payload(soil_moisture_pct=32,sensor_observed_at=datetime.now(timezone.utc).isoformat()))
    row=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()["rows"][0]
    assert row["ready"]
    assert row["action"]=={"action":"opensprinkler.run","data":{"entity_id":"switch.bed_1_valve","run_seconds":5625}}
    assert row["planting_id"] and row["crop"]=="Solata"

@pytest.mark.parametrize("seconds,expected",[(300,"draft"),(0,"blocked")])
def test_shared_valve_requires_every_active_bed_to_request_water(irrigation,monkeypatch,seconds,expected):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,days_summer=35,days_autumn=45,days_winter=55))
    db.add_all([Bed(id=3,farm_id=1,name="A2",width_m=1,length_m=10,status="empty"),
                Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),expected_harvest_date=date.today()+timedelta(days=30),status="active"),
                Planting(farm_id=1,bed_id=3,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),expected_harvest_date=date.today()+timedelta(days=30),status="active")])
    db.commit()
    for bed_id in (1,3):
        c.put(f"/api/irrigation/beds/{bed_id}",json={**BP,"mode":"smart_irrigation","valve_mode":"shared",
            "smart_irrigation_entity":f"sensor.smart_irrigation_bed_{bed_id}","opensprinkler_station_entity":"switch.shared_valve"})
        assert c.put("/api/irrigation/daily",json=payload(bed_id=bed_id)).status_code==200
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123");monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def __init__(self,value):self.value=value
        def json(self):return {"state":str(self.value),"attributes":{"unit_of_measurement":"seconds","last_calculated":datetime.now(timezone.utc).isoformat(),"multiplier":1.0},"last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):return Response(seconds if url.endswith("bed_1") else (240 if seconds else 0))
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    group=result["valve_groups"][0]
    assert group["status"]==expected
    if expected=="draft":
        assert group["run_seconds"]==300 and group["bed_ids"]==[1,3]
        assert group["estimated_litres"]==20
        assert group["bed_water_estimates"]==[{"bed_id":1,"litres":10},{"bed_id":3,"litres":10}]
        assert group["action"]["data"]["entity_id"]=="switch.shared_valve"
    else:
        assert group["action"] is None and any(not row["ready"] for row in result["rows"])

def test_wh51_groups_limit_to_16_sensor_entities(irrigation):
    _,c,_=irrigation
    for group in range(1,17):
        assert c.put(f"/api/irrigation/sensor-groups/{group}",json={"name":f"WH51 {group}","entity_id":f"sensor.wh51_{group}"}).status_code==200
    assert c.put("/api/irrigation/sensor-groups/17",json={"name":"WH51 17","entity_id":"sensor.wh51_17"}).status_code==422

def test_multiple_beds_can_be_manually_assigned_to_same_wh51_group(irrigation):
    db,c,_=irrigation
    db.add(Bed(id=3,farm_id=1,name="A2",width_m=1,length_m=5,status="active"))
    db.commit()
    group=c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 pri solati","entity_id":"sensor.wh51_1"})
    assert group.status_code==200
    assert c.put("/api/irrigation/beds/1",json={**BP,"mode":"soil_sensor","wh51_group":1}).status_code==200
    assert c.put("/api/irrigation/beds/3",json={**BP,"mode":"soil_sensor","wh51_group":1}).status_code==200
    saved=c.get("/api/irrigation/profiles").json()
    assert len([profile for profile in saved["beds"] if profile.get("wh51_group")==1])==2
    assert saved["sensor_groups"]==[{"group_number":1,"name":"WH51 pri solati","entity_id":"sensor.wh51_1"}]

def test_readiness_shares_one_group_reading_across_assigned_beds(irrigation,monkeypatch):
    db,c,_=irrigation
    db.add_all([
        Bed(id=3,farm_id=1,name="A2",width_m=1,length_m=5,status="active"),
        Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,days_summer=35,days_autumn=45,days_winter=55),
    ])
    db.flush()
    for bed_id in (1,3):
        db.add(Planting(farm_id=1,bed_id=bed_id,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                        expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123");monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 skupina","entity_id":"sensor.wh51_1"})
    class Response:
        status_code=200
        def json(self):return {"state":"32","attributes":{"unit_of_measurement":"%"},"last_updated":datetime.now(timezone.utc).isoformat()}
    calls=[]
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):calls.append(url);return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    for bed_id in (1,3):
        c.put(f"/api/irrigation/beds/{bed_id}",json={**BP,"mode":"soil_sensor","wh51_group":1})
        c.put("/api/irrigation/daily",json=payload(bed_id=bed_id))
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    assert len(calls)==3  # daily saves read independently; shared beds use one readiness read
    assert all(row["wh51_group"]==1 and row["sensor_group_beds"]==2 for row in result["rows"])

def test_calculate_reads_wh51_group_and_saves_sensor_measurement(irrigation,monkeypatch):
    _,c,_=irrigation
    c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 skupina","entity_id":"sensor.wh51_1"})
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"soil_sensor","wh51_group":1,"smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123");monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def json(self):return {"state":"32","attributes":{"unit_of_measurement":"%"},"last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):assert url.endswith("/api/states/sensor.wh51_1");return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.put("/api/irrigation/daily",json=payload()).json()
    assert result["inputs"]["soil_moisture_pct"]==32
    assert result["wh51"]["group_number"]==1 and result["wh51"]["entity_id"]=="sensor.wh51_1"

def test_smart_irrigation_mode_calculates_without_wh51_or_ha(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False);monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation","wh51_group":None,
        "smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    result=c.put("/api/irrigation/daily",json=payload()).json()
    assert result["status"]=="irrigate"
    assert "wh51" not in result and result["inputs"]["soil_moisture_pct"] is None

@pytest.mark.parametrize("seconds,decision,run_seconds,estimated_litres",[(0,"hold",None,0),(125.2,"irrigate",126,4.17)])
def test_smart_irrigation_daily_plan_reads_seconds_and_prepares_manual_station_draft(irrigation,monkeypatch,seconds,decision,run_seconds,estimated_litres):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation","smart_irrigation_entity":"sensor.smart_irrigation_a1",
        "opensprinkler_station_entity":"switch.station_a1"})
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123");monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def json(self):return {"state":str(seconds),"attributes":{"unit_of_measurement":"seconds","last_calculated":datetime.now(timezone.utc).isoformat(),"multiplier":1.0},"last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):assert url.endswith("sensor.smart_irrigation_a1");return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()["rows"][0]
    assert result["decision"]==decision and result["smart_irrigation_seconds"]==seconds
    assert result["estimated_litres"]==estimated_litres
    if run_seconds is None:
        assert result["action"] is None
    else:
        assert result["action"]["data"]["run_seconds"]==run_seconds
        assert result["action"]["action"]=="opensprinkler.run"

def test_daily_readiness_blocks_when_smart_irrigation_kc_is_stale(irrigation,monkeypatch):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,
                    sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation",
        "smart_irrigation_entity":"sensor.smart_irrigation_a1","opensprinkler_station_entity":"switch.station_a1"})
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","token")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs:[(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def json(self):return {"state":"125.2","attributes":{"unit_of_measurement":"seconds",
            "last_calculated":datetime.now(timezone.utc).isoformat(),"multiplier":0.5},
            "last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)

    row=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()["rows"][0]

    assert row["kc_sync_status"]=="needs_update"
    assert row["smart_irrigation_multiplier"]==0.5 and row["kc_expected"]==1
    assert row["decision"]=="review" and not row["ready"] and row["action"] is None
    assert any("posodobi Kc" in reason for reason in row["reasons"])

def test_daily_readiness_blocks_if_saved_crop_differs_from_active_crop(irrigation):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                    expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    c.put("/api/irrigation/daily",json=payload())
    db.query(Planting).filter(Planting.bed_id==1).update({Planting.status:"completed"})
    db.commit()
    db.add(Crop(id=2,name="Koriander",family="C",category="B"))
    db.add(Variety(id=2,crop_id=2,name="Nova",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.flush()
    db.add(Planting(farm_id=1,bed_id=1,crop_id=2,variety_id=2,sowing_date=date.today(),
                    expected_harvest_date=date.today()+timedelta(days=40),status="active"))
    db.commit()
    result=c.get(f"/api/irrigation/daily-readiness?day={date.today()}").json()
    assert not result["rows"][0]["ready"]
    assert any("ne ustreza" in reason for reason in result["rows"][0]["reasons"])

def test_smart_irrigation_kc_draft_uses_active_crop_without_saved_daily_report(irrigation):
    db,client,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,
                    sowing_date=date.today()-timedelta(days=25),
                    expected_harvest_date=date.today()+timedelta(days=15),status="active"))
    db.commit()
    client.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation",
        "smart_irrigation_entity":"sensor.smart_irrigation_a1"})

    response=client.get(f"/api/irrigation/smart-irrigation?day={date.today()}")

    result=response.json()
    assert result["automatic_execution"] is False
    assert len(result["rows"])==1
    row=result["rows"][0]
    assert row["crop"]=="Solata" and row["stage"]=="mid"
    assert row["stage_requires_confirmation"] is False
    assert row["stage_progress_pct"]==62.5
    assert row["stage_source"]=="expected_harvest_date"
    assert row["status"]=="draft" and row["multiplier"]==1
    assert row["action"]["target"]["entity_id"]=="sensor.smart_irrigation_a1"
    assert "new_multiplier_value: 1" in row["yaml"]
    assert "shrani" not in row["yaml"]
    assert not db.scalar(select(IrrigationDailyReport))

@pytest.mark.parametrize("elapsed,expected_stage,expected_kc",[(4,"initial",0.5),(20,"mid",1),(34,"late",0.8)])
def test_smart_irrigation_growth_stage_uses_planting_cycle(irrigation,elapsed,expected_stage,expected_kc):
    db,client,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Solata",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,
                    sowing_date=date.today()-timedelta(days=elapsed),
                    expected_harvest_date=date.today()+timedelta(days=40-elapsed),status="active"))
    db.commit()
    client.put("/api/irrigation/beds/1",json={**BP,"mode":"smart_irrigation",
        "smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    row=client.get(f"/api/irrigation/smart-irrigation?day={date.today()}").json()["rows"][0]
    assert row["stage"]==expected_stage
    assert row["multiplier"]==expected_kc
    assert row["stage_progress_pct"]==pytest.approx(elapsed/40*100)

def test_water_ledger_carries_depletion_between_days_and_validates_sequence(irrigation):
    _,c,_=irrigation
    day1=date.today()-timedelta(days=1)
    c.put("/api/irrigation/daily",json=payload(day=str(day1)))
    saved=c.put("/api/irrigation/water-ledger",json={"bed_id":1,"day":str(day1),
        "opening_depletion_mm":10,"etc_mm":5,"effective_rain_mm":1,"applied_irrigation_mm":2,"source":"Ročni pregled"})
    assert saved.status_code==200 and saved.json()["closing_depletion_mm"]==12.4
    c.put("/api/irrigation/daily",json=payload())
    mismatch=c.put("/api/irrigation/water-ledger",json={"bed_id":1,"day":str(date.today()),
        "opening_depletion_mm":12.4,"etc_mm":0,"effective_rain_mm":0,"applied_irrigation_mm":0,"source":"Ročni pregled"})
    assert mismatch.status_code==409
    bad=c.put("/api/irrigation/water-ledger",json={"bed_id":1,"day":str(date.today()),
        "opening_depletion_mm":10,"etc_mm":5,"effective_rain_mm":0,"applied_irrigation_mm":0,"source":"Ročni pregled"})
    assert bad.status_code==409
    good=c.put("/api/irrigation/water-ledger",json={"bed_id":1,"day":str(date.today()),
        "opening_depletion_mm":12.4,"etc_mm":5,"effective_rain_mm":0,"applied_irrigation_mm":0,"source":"Ročni pregled"})
    assert good.status_code==200 and good.json()["closing_depletion_mm"]==17.4
    assert len(c.get(f"/api/irrigation/water-ledger?bed_id=1&through={date.today()}").json()["rows"])==2

@pytest.mark.parametrize("changes",[{"soil_moisture_pct":80},{"soil_moisture_pct":10,"initial_depletion_mm":0,"eto_mm":0}])
def test_sensor_disagreement_blocks_quantity(irrigation,changes):
    _,c,_=irrigation;r=calc(c,sensor_observed_at=datetime.now(timezone.utc).isoformat(),**changes).json()
    assert r["status"]=="review" and r["litres"] is None

@pytest.mark.parametrize("hours",[-1,7])
def test_future_and_stale_sensor_block(irrigation,hours):
    _,c,_=irrigation;r=calc(c,soil_moisture_pct=30,sensor_observed_at=(datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()).json()
    assert r["status"]=="review" and r["gross_mm"] is None

def test_uncalibrated_sensor_and_historical_sensor_review(irrigation):
    _,c,_=irrigation;c.put("/api/irrigation/beds/1",json={**BP,"sensor_dry_pct":None,"sensor_wet_pct":None})
    r=calc(c,soil_moisture_pct=30,sensor_observed_at=datetime.now(timezone.utc).isoformat()).json()
    assert r["status"]=="review"
    r=calc(c,day=str(date.today()-timedelta(days=1)),soil_moisture_pct=30,sensor_observed_at=datetime.now(timezone.utc).isoformat()).json()
    assert r["status"]=="review"

@pytest.mark.parametrize("change",[{"eto_mm":-1},{"eto_mm":31},{"eto_mm":"NaN"},{"stage":"unknown"},
    {"initial_depletion_mm":46},{"day":str(date.today()+timedelta(days=1))},{"soil_moisture_pct":10},
    {"sensor_observed_at":"2026-01-01T12:00:00"},{"weather_source":" "},{"unknown":1}])
def test_invalid_daily_inputs(irrigation,change):
    _,c,_=irrigation;assert calc(c,**change).status_code==422

@pytest.mark.parametrize("change",[{"wilting_point_pct":30},{"efficiency_pct":0},{"flow_l_min":0},
    {"sensor_dry_pct":70},{"sensor_wet_pct":None},{"source":""}])
def test_invalid_bed_profile(irrigation,change):
    _,c,_=irrigation;assert c.put("/api/irrigation/beds/1",json={**BP,**change}).status_code==422

def test_invalid_smart_irrigation_entity_is_rejected(irrigation):
    _,c,_=irrigation
    assert c.put("/api/irrigation/beds/1",json={**BP,"smart_irrigation_entity":"switch.zone_1"}).status_code==422

def test_smart_irrigation_draft_uses_current_crop_and_does_not_run_valves(irrigation):
    db,c,_=irrigation
    db.add(Variety(id=1,crop_id=1,name="Testna sorta",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=5),
                    expected_harvest_date=date.today()+timedelta(days=35),status="active"))
    db.commit()
    assert c.put("/api/irrigation/beds/1",json={**BP,"smart_irrigation_entity":"sensor.smart_irrigation_a1"}).status_code==200
    c.put("/api/irrigation/daily",json=payload(stage="initial"))
    result=c.get(f"/api/irrigation/smart-irrigation?day={date.today()}").json()
    row=result["rows"][0]
    assert row["status"]=="draft"
    assert row["action"]=={"action":"smart_irrigation.set_multiplier",
                           "target":{"entity_id":"sensor.smart_irrigation_a1"},
                           "data":{"new_multiplier_value":0.5}}
    assert not result["automatic_execution"] and result["requires_manual_review"]
    assert "opensprinkler.run_station" not in row["yaml"]

def test_smart_irrigation_kc_preview_ignores_beds_without_active_crop(irrigation):
    _,c,_=irrigation
    c.put("/api/irrigation/beds/1",json={**BP,"smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    c.put("/api/irrigation/daily",json=payload())
    result=c.get(f"/api/irrigation/smart-irrigation?day={date.today()}").json()
    assert result["rows"]==[] and result["requires_manual_review"]

@pytest.mark.parametrize("second_crop,second_age,kc", [
    (1, 10, 0.5),    # Same crop and sowing date.
    (1, 20, 1.0),    # Ten days apart: the highest Kc applies to both.
    (1, 30, None),   # Too far apart.
    (2, 20, None),   # Different crop with a different Kc.
    (2, 10, 0.5),    # Different crop, but equal Kc today.
])
def test_beds_sharing_a_smart_irrigation_zone_need_one_kc(irrigation, monkeypatch, second_crop, second_age, kc):
    db,c,_=irrigation
    if db.get(Crop,2) is None: db.add(Crop(id=2,name="Druga kultura",family="Test",category="Test"))
    for n in (1,2):
        db.add(Variety(id=n,crop_id=n,name=f"Sorta {n}",days_to_harvest=40,days_spring=40,days_summer=35,days_autumn=45,days_winter=55))
        c.put(f"/api/irrigation/crops/{n}",json={**CP,"kc_initial":0.5,"kc_mid":1.0})
    db.add(Bed(id=3,farm_id=1,name="A2",width_m=1,length_m=10,status="active"))
    today=date.today()
    db.add_all([Planting(farm_id=1,bed_id=bed,crop_id=crop,variety_id=crop,sowing_date=today-timedelta(days=age),
                         expected_harvest_date=today+timedelta(days=60-age),status="active")
                for bed,crop,age in ((1,1,10),(3,second_crop,second_age))])
    db.commit()
    zone="sensor.smart_irrigation_shared"
    for bed in (1,3):
        assert c.put(f"/api/irrigation/beds/{bed}",json={**BP,"smart_irrigation_entity":zone}).status_code==200
    rows=c.get(f"/api/irrigation/smart-irrigation?day={today}").json()["rows"]
    assert len(rows)==2
    if kc is None:
        assert all(r["status"]=="blocked" and any("več gredic" in x for x in r["reasons"]) for r in rows)
    else:
        assert [r["multiplier"] for r in rows]==[kc,kc] and all("Skupna cona" in r["notes"][0] for r in rows)
        assert len(irrigation_routes.one_kc_per_zone(rows))==1
    # GrowMaster's own valve runs never use a shared zone.
    monkeypatch.setattr(irrigation_routes,"_read_automatic_state",lambda:{"enabled":True,"executor":"growmaster"})
    ready=c.get(f"/api/irrigation/daily-readiness?day={today}").json()["rows"]
    assert all(not r["ready"] and any("ne zaliva sam" in x for x in r["reasons"]) for r in ready)

def test_home_assistant_status_does_not_expose_credentials(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    result=c.get("/api/irrigation/home-assistant/status").json()
    assert result["configured"] and "secret-value" not in json.dumps(result)

def test_home_assistant_app_config_is_encrypted_and_never_returned(irrigation,monkeypatch,tmp_path):
    _,c,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False)
    monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    response=c.put("/api/irrigation/home-assistant/config",json={"url":"http://ha.local:8123/","token":"very-secret-ha-token"})
    assert response.status_code==200
    assert response.json()["configured"] and "very-secret-ha-token" not in response.text
    status=c.get("/api/irrigation/home-assistant/status")
    assert status.status_code==200
    assert status.json()=={"configured":True,"url":"http://ha.local:8123","token_configured":True,
                           "source":"application","automatic_execution":False,
                           "note":"Žeton je shranjen šifrirano na strežniku GrowMaster; API ga nikoli ne vrne."}
    config_file=tmp_path/"secrets"/"home-assistant.json"
    key_file=tmp_path/"secrets"/"home-assistant.key"
    assert config_file.exists() and key_file.exists()
    assert "very-secret-ha-token" not in config_file.read_text()
    assert irrigation_routes.read_stored_home_assistant_config()["token"]=="very-secret-ha-token"
    cleared=c.delete("/api/irrigation/home-assistant/config")
    assert cleared.status_code==200 and not cleared.json()["configured"]
    assert not config_file.exists()

def test_home_assistant_config_requires_token_on_first_save(irrigation,monkeypatch,tmp_path):
    _,c,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False)
    monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    response=c.put("/api/irrigation/home-assistant/config",json={"url":"http://192.168.1.10:8123","token":""})
    assert response.status_code==422 and not (tmp_path/"secrets"/"home-assistant.json").exists()

def test_home_assistant_config_does_not_echo_oversized_token(irrigation,monkeypatch,tmp_path):
    _,c,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False)
    monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    secret="x"*8193
    response=c.put("/api/irrigation/home-assistant/config",json={"url":"http://192.168.1.10:8123","token":secret})
    assert response.status_code==422 and secret not in response.text

def test_home_assistant_config_rejects_embedded_credentials_and_query(irrigation,monkeypatch,tmp_path):
    _,c,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    for url in ("http://user:pass@ha.local:8123","http://ha.local:8123/?token=secret","ftp://ha.local"):
        response=c.put("/api/irrigation/home-assistant/config",json={"url":url,"token":"secret-value"})
        assert response.status_code==422

def test_home_assistant_not_configured_is_reported_without_network(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.delenv("HOME_ASSISTANT_URL",raising=False)
    monkeypatch.delenv("HOME_ASSISTANT_TOKEN",raising=False)
    assert c.get("/api/irrigation/home-assistant/status").json()["configured"] is False
    assert c.post("/api/irrigation/home-assistant/test").status_code==503

def test_home_assistant_local_name_requires_resolution_from_backend(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://homeassistant.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: (_ for _ in ()).throw(irrigation_routes.socket.gaierror()))
    assert c.get("/api/irrigation/home-assistant/status").json()["configured"]
    response=c.post("/api/irrigation/home-assistant/test")
    assert response.status_code==503 and "LAN IP" in response.json()["detail"]

def test_home_assistant_test_checks_api_only(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def json(self): return {"message":"API running."}
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def get(self,url,headers):
            assert url=="http://ha.local:8123/api/" and headers["Authorization"]=="Bearer secret-value"
            return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.post("/api/irrigation/home-assistant/test").json()
    assert result["connected"] and not result["automatic_execution"]

def test_home_assistant_reads_only_explicit_sensor_entities(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setenv("HOME_ASSISTANT_WEATHER_ENTITIES","sensor.outdoor_temperature,sensor.rain_today")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    c.put("/api/irrigation/sensor-groups/1",json={"name":"WH51 1","entity_id":"sensor.wh51_group_1"})
    c.put("/api/irrigation/beds/1",json={**BP,"mode":"soil_sensor","wh51_group":1})
    seen=[]
    class Response:
        status_code=200
        def __init__(self,entity_id): self.entity_id=entity_id
        def json(self): return {"entity_id":self.entity_id,"state":"22.5","attributes":{"unit_of_measurement":"%"},"last_updated":datetime.now(timezone.utc).isoformat()}
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def get(self,url,headers):
            entity_id=url.rsplit("/",1)[-1];seen.append(entity_id);return Response(entity_id)
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.get("/api/irrigation/home-assistant/states").json()
    assert seen==["sensor.outdoor_temperature","sensor.rain_today","sensor.wh51_group_1"]
    assert all(item["available"] for item in result["entities"])
    assert not result["automatic_execution"]

def test_home_assistant_sensor_read_validates_numeric_and_freshness(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setenv("HOME_ASSISTANT_WEATHER_ENTITIES","sensor.fresh,sensor.stale,sensor.text")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    class Response:
        status_code=200
        def __init__(self,entity_id):self.entity_id=entity_id
        def json(self):
            value={"state":"unavailable","last_updated":datetime.now(timezone.utc).isoformat(),"attributes":{"unit_of_measurement":"mm"}}
            if self.entity_id.endswith("fresh"):value.update(state="3.2")
            if self.entity_id.endswith("stale"):value.update(state="1.0",last_updated=(datetime.now(timezone.utc)-timedelta(hours=7)).isoformat())
            if self.entity_id.endswith("text"):value.update(state="raining")
            return value
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,headers):return Response(url.rsplit("/",1)[-1])
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.get("/api/irrigation/home-assistant/states").json()
    by_entity={item["entity_id"]:item for item in result["entities"]}
    assert by_entity["sensor.fresh"]["available"] and by_entity["sensor.fresh"]["numeric_value"]==3.2
    assert not by_entity["sensor.stale"]["available"] and not by_entity["sensor.stale"]["fresh"]
    assert not by_entity["sensor.text"]["available"] and by_entity["sensor.text"]["numeric_value"] is None
    assert result["numeric_summary_by_unit"]["mm"]["count"]==2

def test_home_assistant_sensor_read_blocks_invalid_weather_entity(irrigation,monkeypatch):
    _,c,_=irrigation
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setenv("HOME_ASSISTANT_WEATHER_ENTITIES","switch.rain")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    assert c.get("/api/irrigation/home-assistant/states").status_code==503

def test_home_assistant_sends_only_safe_smart_irrigation_kc(irrigation,monkeypatch,tmp_path):
    db,c,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    db.add(Variety(id=1,crop_id=1,name="Testna sorta",days_to_harvest=40,days_spring=40,
                   days_summer=35,days_autumn=45,days_winter=55))
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=5),
                    expected_harvest_date=date.today()+timedelta(days=35),status="active"))
    db.commit()
    monkeypatch.setenv("HOME_ASSISTANT_URL","http://ha.local:8123")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN","secret-value")
    monkeypatch.setattr(irrigation_routes.socket,"getaddrinfo",lambda *args,**kwargs: [(None,None,None,None,("192.168.1.10",8123))])
    c.put("/api/irrigation/beds/1",json={**BP,"smart_irrigation_entity":"sensor.smart_irrigation_a1"})
    c.put("/api/irrigation/automatic-irrigation",json={"enabled":True,"run_after_local_time":"00:00"})
    c.put("/api/irrigation/daily",json=payload(stage="initial"))
    calls=[]
    class Response:
        status_code=200
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,headers,json):
            calls.append((url,json))
            assert headers["Authorization"]=="Bearer secret-value"
            return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    result=c.post(f"/api/irrigation/home-assistant/smart-irrigation?day={date.today()}").json()
    assert calls==[("http://ha.local:8123/api/services/smart_irrigation/set_multiplier",
                    {"entity_id":"sensor.smart_irrigation_a1","new_multiplier_value":0.5})]
    assert len(result["sent"])==1 and not result["automatic_execution"]
    pending=irrigation_routes._read_automatic_state()["kc_pending"]["sensor.smart_irrigation_a1"]
    assert pending["value"]==0.5 and pending["sent_at"]
    assert "Ventili niso bili zagnani" in result["note"]

def test_farm_scope_and_unknown_crop(irrigation):
    _,c,_=irrigation;assert calc(c,bed_id=2).status_code==404
    assert c.put("/api/irrigation/beds/2",json=BP).status_code==404
    assert calc(c,crop_id=999).status_code==404

def test_daily_upsert_and_profile_snapshot(irrigation):
    db,c,_=irrigation;c.put("/api/irrigation/daily",json=payload())
    c.put("/api/irrigation/daily",json=payload(eto_mm=6))
    assert len(list(db.scalars(select(IrrigationDailyReport))))==1
    c.put("/api/irrigation/crops/1",json={**CP,"kc_mid":0.5})
    rows=c.get(f"/api/irrigation/daily?day={date.today()}").json()["rows"]
    assert rows[0]["kc"]==1 and rows[0]["etc_mm"]==6

def test_backup_roundtrip_and_old_backup_without_new_tables(irrigation):
    db,c,_=irrigation;c.put("/api/irrigation/daily",json=payload())
    content,_=create_backup_bytes(db);parsed=parse_backup(content)
    assert len(parsed.rows_by_table["irrigation_daily_reports"])==1
    restore_parsed_backup(db,parsed)
    doc=json.loads(content)
    for name in ("irrigation_crop_profiles","irrigation_bed_profiles","irrigation_daily_reports"):
        doc["payload"]["tables"].pop(name)
    doc["payload"]["table_count"]-=3
    doc["payload"]["record_count"]-=3
    doc["checksum_sha256"]=hashlib.sha256(canonical_json(doc["payload"])).hexdigest()
    old=parse_backup(json.dumps(doc).encode())
    assert old.rows_by_table["irrigation_daily_reports"]==[]
    restore_parsed_backup(db,old)
    assert not db.scalar(select(IrrigationDailyReport))

def test_additive_migration_is_repeatable_and_preserves_beds(irrigation):
    _,_,engine=irrigation
    with engine.begin() as conn:
        for name in ("irrigation_daily_reports","irrigation_bed_profiles","irrigation_crop_profiles"):
            conn.execute(text("DROP TABLE "+name))
        add_irrigation_schema(conn);add_irrigation_schema(conn)
        assert conn.execute(text("SELECT count(*) FROM beds")).scalar()==2

def test_water_ledger_migration_is_repeatable(irrigation):
    _,_,engine=irrigation
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE irrigation_water_ledger"))
        from app.migrations import add_irrigation_water_ledger
        add_irrigation_water_ledger(conn);add_irrigation_water_ledger(conn)
        assert "closing_depletion_mm" in {col["name"] for col in __import__("sqlalchemy").inspect(conn).get_columns("irrigation_water_ledger")}


def test_automatic_irrigation_is_off_by_default_and_persisted(irrigation,monkeypatch,tmp_path):
    _,client,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    initial=client.get("/api/irrigation/automatic-irrigation").json()
    assert initial["enabled"] is False and initial["run_after_local_time"]=="05:00"
    saved=client.put("/api/irrigation/automatic-irrigation",
                     json={"enabled":True,"run_after_local_time":"06:45"})
    assert saved.status_code==200 and saved.json()["enabled"] is True
    assert client.get("/api/irrigation/automatic-irrigation").json()["run_after_local_time"]=="06:45"
    disabled=client.put("/api/irrigation/automatic-irrigation",
                        json={"enabled":False,"run_after_local_time":"06:45"})
    assert disabled.status_code==200 and disabled.json()["enabled"] is False


def test_automatic_irrigation_time_must_be_valid(irrigation):
    _,client,_=irrigation
    assert client.put("/api/irrigation/automatic-irrigation",
                      json={"enabled":True,"run_after_local_time":"25:70"}).status_code==422


def test_automatic_tick_never_runs_when_disabled(irrigation,monkeypatch,tmp_path):
    db,_,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    monkeypatch.setattr(irrigation_routes,"daily_readiness",lambda *args: pytest.fail("disabled automation must not inspect or execute a plan"))
    result=irrigation_routes.automatic_irrigation_tick(db)
    assert result["status"]=="disabled_or_not_due" and result["started"]==0


def test_automatic_irrigation_runs_ready_station_once_per_day(irrigation,monkeypatch,tmp_path):
    db,client,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    client.put("/api/irrigation/automatic-irrigation",
               json={"enabled":True,"executor":"growmaster","run_after_local_time":"00:00"})
    enabled_at=datetime.fromisoformat(irrigation_routes._read_automatic_state()["enabled_at"])
    fresh_calculation=(enabled_at+timedelta(seconds=1)).isoformat()
    monkeypatch.setattr(irrigation_routes,"home_assistant_config",lambda:("http://ha.local:8123","test-token"))
    monkeypatch.setattr(irrigation_routes,"daily_readiness",lambda *args:{
        "rows":[{"mode":"smart_irrigation","ready":True,"decision":"irrigate",
                 "kc_sync_status":"matched","zone_entity":"sensor.smart_irrigation_a1",
                 "smart_irrigation_calculated_at":fresh_calculation,
                 "action":{"target":{"entity_id":"switch.opensprinkler_station_1"},
                           "data":{"run_seconds":123,"queue_option":"append"}}}],
        "valve_groups":[]})
    calls=[]
    class Response:
        status_code=200
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,headers,json):
            calls.append((url,headers,json))
            return Response()
    monkeypatch.setattr(irrigation_routes.httpx,"Client",Client)
    first=irrigation_routes.automatic_irrigation_tick(db)
    second=irrigation_routes.automatic_irrigation_tick(db)
    assert first["started"]==1 and second["started"]==0
    assert len(calls)==1
    assert calls[0][0]=="http://ha.local:8123/api/services/opensprinkler/run_station"
    assert calls[0][1]["Authorization"]=="Bearer test-token"
    assert calls[0][2]=={"entity_id":"switch.opensprinkler_station_1",
                         "run_seconds":123,"queue_option":"append"}


def test_automatic_irrigation_waits_for_post_kc_recalculation(irrigation,monkeypatch,tmp_path):
    db,client,_=irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT",str(tmp_path))
    client.put("/api/irrigation/automatic-irrigation",
               json={"enabled":True,"run_after_local_time":"00:00"})
    zone="sensor.smart_irrigation_a1"
    sent_at=datetime.now(timezone.utc)-timedelta(minutes=2)
    irrigation_routes._write_automatic_state({
        "enabled":True,"run_after_local_time":"00:00","runs":{},
        "kc_pending":{zone:{"value":1.0,"sent_at":sent_at.isoformat()}}})
    monkeypatch.setattr(irrigation_routes,"home_assistant_config",lambda:("http://ha.local:8123","test-token"))
    monkeypatch.setattr(irrigation_routes,"daily_readiness",lambda *args:{
        "rows":[{"mode":"smart_irrigation","ready":True,"decision":"irrigate",
                 "kc_sync_status":"matched","zone_entity":zone,
                 "smart_irrigation_calculated_at":(sent_at-timedelta(minutes=1)).isoformat(),
                 "action":{"target":{"entity_id":"switch.opensprinkler_station_1"},
                           "data":{"run_seconds":123,"queue_option":"append"}}}],
        "valve_groups":[]})
    result=irrigation_routes.automatic_irrigation_tick(db)
    assert result["status"]=="kc_updated_waiting_for_recalculation"
    assert result["started"]==0


@pytest.fixture
def ha_weather(irrigation, monkeypatch):
    from types import SimpleNamespace
    _, client, _ = irrigation
    now = datetime.now(timezone.utc)
    reply = SimpleNamespace(status_code=200, body={
        "entity_id": "sensor.growmaster_et0", "state": "3.2",
        "last_updated": now.isoformat(),
        "attributes": {"unit_of_measurement": "mm",
                       "growmaster_source": "ha_smart_irrigation_ws90",
                       "growmaster_day": str(date.today()),
                       "growmaster_observed_at": (now - timedelta(minutes=10)).isoformat(),
                       "growmaster_calculated_at": (now - timedelta(minutes=5)).isoformat()},
    }, error=None, calls=[])
    monkeypatch.setenv("HOME_ASSISTANT_WEATHER_ENTITIES", " sensor.growmaster_et0 ,sensor.other")
    monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: ("http://ha:8123", "test-secret"))
    class Client:
        def __init__(self, **kwargs):
            assert kwargs == {"timeout": 8.0, "follow_redirects": False}
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, headers):
            reply.calls.append((url, headers))
            if reply.error:
                raise reply.error
            return self
        @property
        def status_code(self): return reply.status_code
        def json(self):
            if isinstance(reply.body, Exception):
                raise reply.body
            return reply.body
    monkeypatch.setattr(irrigation_routes.httpx, "Client", Client)
    return client, reply


def fetch_weather(client, **changes):
    return client.get("/api/irrigation/home-assistant/weather", params={
        "entity_id": "sensor.growmaster_et0", "day": str(date.today()), **changes})


@pytest.mark.parametrize("state", ["0", "3.2", "30"])
def test_ha_weather_reads_only_and_feeds_existing_calculation(ha_weather, state):
    client, reply = ha_weather
    reply.body["state"] = state
    before = client.get(f"/api/irrigation/daily?day={date.today()}").json()
    response = fetch_weather(client)
    assert response.status_code == 200
    data = response.json()
    assert data["weather"]["eto_mm"] == float(state)
    assert data["automatic_execution"] is False
    assert reply.calls == [("http://ha:8123/api/states/sensor.growmaster_et0",
                            irrigation_routes.ha_headers("test-secret"))]
    report = calc(client, eto_mm=None, stage="initial", weather=data["weather"])
    assert report.status_code == 200
    assert report.json()["etc_mm"] == float(state) * 0.5
    assert report.json()["automatic_execution"] is False
    assert client.get(f"/api/irrigation/daily?day={date.today()}").json() == before
    assert len(reply.calls) == 1


@pytest.mark.parametrize("entity", ["sensor.not_allowed", "switch.pump", "sensor.x/../../services", "https://other/", "sensor." + "x" * 150])
def test_ha_weather_rejects_unapproved_entities_without_network(ha_weather, entity):
    client, reply = ha_weather
    assert fetch_weather(client, entity_id=entity).status_code == 422
    assert reply.calls == []


def test_ha_weather_requires_config_and_nonfuture_day(ha_weather, monkeypatch):
    client, reply = ha_weather
    assert fetch_weather(client, day=str(date.today() + timedelta(days=1))).status_code == 422
    monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: (None, None))
    assert fetch_weather(client).status_code == 503
    assert reply.calls == []


@pytest.mark.parametrize("state", ["unknown", "unavailable", "nan", "inf", "-1", "31", True, None, [], {}])
def test_ha_weather_rejects_invalid_et0(ha_weather, state):
    client, reply = ha_weather
    reply.body["state"] = state
    assert fetch_weather(client).status_code == 502


@pytest.mark.parametrize("attribute", ["unit_of_measurement", "growmaster_source", "growmaster_day", "growmaster_observed_at", "growmaster_calculated_at"])
def test_ha_weather_requires_metadata_despite_fresh_ha_update(ha_weather, attribute):
    client, reply = ha_weather
    del reply.body["attributes"][attribute]
    assert fetch_weather(client).status_code == 502


@pytest.mark.parametrize("attribute,value", [
    ("unit_of_measurement", "seconds"), ("unit_of_measurement", "mm/h"),
    ("growmaster_source", "other"), ("growmaster_day", "2000-01-01"),
    ("growmaster_observed_at", "2026-10-25T10:00:00"),
    ("growmaster_calculated_at", "2026-10-25T10:00:00"),
])
def test_ha_weather_rejects_wrong_metadata(ha_weather, attribute, value):
    client, reply = ha_weather
    reply.body["attributes"][attribute] = value
    assert fetch_weather(client).status_code == 502


@pytest.mark.parametrize("age_seconds,expected", [(0, 200), (21600, 200), (21601, 502), (-1, 502)])
def test_ha_weather_checks_source_freshness_not_fetch_time(ha_weather, monkeypatch, age_seconds, expected):
    client, reply = ha_weather
    now = datetime.now(timezone.utc)
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None): return now
    monkeypatch.setattr(irrigation_routes, "datetime", FixedDatetime)
    timestamp = (now - timedelta(seconds=age_seconds)).isoformat()
    reply.body["attributes"].update(growmaster_observed_at=timestamp, growmaster_calculated_at=timestamp)
    assert fetch_weather(client).status_code == expected


@pytest.mark.parametrize("body", [[], None, {}, {"entity_id": "sensor.other"},
                                  {"entity_id": "sensor.growmaster_et0", "state": "1", "attributes": []},
                                  ValueError("test-secret upstream body")])
def test_ha_weather_handles_malformed_response_without_leaking_details(ha_weather, body):
    client, reply = ha_weather
    reply.body = body
    response = fetch_weather(client)
    assert response.status_code == 502
    assert "test-secret" not in response.text


@pytest.mark.parametrize("status", [301, 401, 404, 500])
def test_ha_weather_handles_upstream_http_failures(ha_weather, status):
    client, reply = ha_weather
    reply.status_code = status
    assert fetch_weather(client).status_code == 502


def test_ha_weather_handles_timeout(ha_weather):
    client, reply = ha_weather
    reply.error = irrigation_routes.httpx.ReadTimeout("test-secret")
    response = fetch_weather(client)
    assert response.status_code == 502
    assert "test-secret" not in response.text


@pytest.fixture
def sequence_mapping(irrigation, monkeypatch):
    from app.models import IrrigationValveBed, IrrigationValveZone
    db, client, _ = irrigation
    db.add(Bed(id=3, farm_id=1, name="A2", width_m=1, length_m=10, status="empty"))
    db.add_all([
        IrrigationValveZone(id=1, farm_id=1, name="A1", controller_id="opensprinkler-1", station_number=0, enabled=False),
        IrrigationValveZone(id=2, farm_id=1, name="A2", controller_id="opensprinkler-2", station_number=71, enabled=False),
    ])
    db.flush()
    db.add_all([IrrigationValveBed(zone_id=1, bed_id=1), IrrigationValveBed(zone_id=2, bed_id=3)])
    db.commit()
    def forbidden(*args, **kwargs):
        pytest.fail("Sequence preview must not contact hardware or change automation state")
    monkeypatch.setattr(irrigation_routes.httpx, "Client", forbidden)
    monkeypatch.setattr(irrigation_routes, "_write_automatic_state", forbidden)
    return db, client


def sequence_request(client, runs):
    return client.post("/api/irrigation/sequence-preview", json={"runs": runs})


def test_sequence_api_resolves_disabled_valves_preserves_order_and_has_no_side_effects(sequence_mapping):
    from app.models import IrrigationValveZone
    db, client = sequence_mapping
    response = sequence_request(client, [{"bed_id": 3, "run_seconds": 10}, {"bed_id": 1, "run_seconds": 20}])
    assert response.status_code == 200
    result = response.json()
    assert result["simulation_only"] is True
    assert result["automatic_execution"] is False
    assert result["total_seconds"] == 45
    assert [r["bed_id"] for r in result["runs"]] == [3, 1]
    assert all(r["valve_enabled"] is False for r in result["runs"])
    assert [(e["at_seconds"], e["action"], e["controller_id"], e["station_number"]) for e in result["events"]] == [
        (0, "valve_open", "opensprinkler-2", 71), (5, "pump_on", None, None),
        (15, "valve_open", "opensprinkler-1", 0), (20, "valve_close", "opensprinkler-2", 71),
        (40, "pump_off", None, None), (45, "valve_close", "opensprinkler-1", 0),
    ]
    assert list(db.scalars(select(IrrigationValveZone.enabled))) == [False, False]
    assert list(db.scalars(select(IrrigationDailyReport))) == []
    assert not db.new and not db.dirty and not db.deleted


def test_sequence_api_empty_plan_has_no_pump_events(sequence_mapping):
    _, client = sequence_mapping
    result = sequence_request(client, []).json()
    assert result["events"] == [] and result["runs"] == []
    assert result["total_seconds"] == 0
    assert result["automatic_execution"] is False


@pytest.mark.parametrize("run", [
    {"bed_id": True, "run_seconds": 10}, {"bed_id": "1", "run_seconds": 10},
    {"bed_id": 0, "run_seconds": 10}, {"bed_id": 1, "run_seconds": 0},
    {"bed_id": 1, "run_seconds": 86401}, {"bed_id": 1, "run_seconds": True},
    {"bed_id": 1, "run_seconds": 1.5}, {"bed_id": 1, "run_seconds": "10"},
    {"bed_id": 1, "run_seconds": 10, "controller_id": "opensprinkler-2"},
    {"bed_id": 1, "run_seconds": 10, "station_number": 5},
])
def test_sequence_api_rejects_invalid_or_injected_inputs(sequence_mapping, run):
    _, client = sequence_mapping
    assert sequence_request(client, [run]).status_code == 422


def test_sequence_api_rejects_duplicate_beds_and_oversized_plan(sequence_mapping):
    _, client = sequence_mapping
    run = {"bed_id": 1, "run_seconds": 10}
    assert sequence_request(client, [run, run]).status_code == 422
    assert sequence_request(client, [run] * 145).status_code == 422
    assert client.post("/api/irrigation/sequence-preview", json={"runs": [run], "execute": True}).status_code == 422


@pytest.mark.parametrize("bed_id", [2, 999])
def test_sequence_api_rejects_foreign_or_missing_beds(sequence_mapping, bed_id):
    _, client = sequence_mapping
    assert sequence_request(client, [{"bed_id": bed_id, "run_seconds": 10}]).status_code == 409


@pytest.mark.parametrize("fault", ["missing", "foreign_zone", "shared", "bad_controller", "bad_station"])
def test_sequence_api_rejects_incomplete_or_unsupported_mapping(sequence_mapping, fault):
    from app.models import IrrigationValveBed, IrrigationValveZone
    db, client = sequence_mapping
    zone = db.get(IrrigationValveZone, 1)
    if fault == "missing":
        db.delete(db.scalar(select(IrrigationValveBed).where(IrrigationValveBed.bed_id == 1)))
    elif fault == "foreign_zone":
        zone.farm_id = 2
    elif fault == "shared":
        db.add(Bed(id=4, farm_id=1, name="A3", width_m=1, length_m=10, status="empty"))
        db.flush()
        db.add(IrrigationValveBed(zone_id=1, bed_id=4))
    elif fault == "bad_controller":
        zone.controller_id = "opensprinkler-3"
    else:
        zone.station_number = 72
    db.commit()
    assert sequence_request(client, [{"bed_id": 1, "run_seconds": 10}]).status_code == 409


@pytest.fixture
def daily_sequence(sequence_mapping):
    db, client = sequence_mapping
    today = date.today()
    db.add(Variety(id=1, crop_id=1, name="Test", days_to_harvest=40,
                   days_spring=40, days_summer=40, days_autumn=40, days_winter=40))
    db.flush()
    for bed_id in (1, 3):
        db.add(Planting(farm_id=1, bed_id=bed_id, crop_id=1, variety_id=1,
                       sowing_date=today-timedelta(days=10), expected_harvest_date=today+timedelta(days=30), status="active"))
    db.commit()
    for bed_id in (1, 3):
        assert client.put(f"/api/irrigation/beds/{bed_id}", json={**BP, "flow_l_min":20}).status_code == 200
        assert client.put("/api/irrigation/daily", json=payload(bed_id=bed_id, weather=weather_input())).status_code == 200
    return db, client


def daily_sequence_request(client):
    return client.get("/api/irrigation/daily-sequence-preview", params={"day":str(date.today())})


def test_daily_sequence_uses_growmaster_demand_and_accounts_for_overlap(daily_sequence):
    db, client = daily_sequence
    before = client.get(f"/api/irrigation/daily?day={date.today()}").json()
    result = daily_sequence_request(client).json()
    assert result["status"] == "draft"
    assert result["simulation_only"] and not result["automatic_execution"] and result["requires_manual_review"]
    assert [(r["bed_id"],r["run_seconds"]) for r in result["runs"]] == [(1,557),(3,557)]
    assert all(r["pump_active_seconds"] == 562 for r in result["rows"])
    assert all(r["valve_open_seconds"] == 567 for r in result["rows"])
    assert all(r["estimated_litres"] <= r["requested_litres"] for r in result["rows"])
    assert result["total_seconds"] == 1129
    assert not any(r["valve_enabled"] for r in result["runs"])
    assert client.get(f"/api/irrigation/daily?day={date.today()}").json() == before
    assert not db.dirty and not db.new


def test_daily_sequence_hold_bed_is_excluded_and_single_run_has_no_overlap(daily_sequence):
    _, client = daily_sequence
    client.put("/api/irrigation/daily", json=payload(bed_id=3, initial_depletion_mm=0,
               eto_mm=0, weather=weather_input(eto_mm=0)))
    result = daily_sequence_request(client).json()
    assert result["status"] == "draft"
    assert [r["run_seconds"] for r in result["runs"]] == [562]
    assert result["rows"][1]["status"] == "hold"
    assert result["total_seconds"] == 572


def test_daily_sequence_no_demand_has_no_pump_events(daily_sequence):
    _, client = daily_sequence
    for bed_id in (1,3):
        client.put("/api/irrigation/daily", json=payload(bed_id=bed_id, initial_depletion_mm=0,
                   eto_mm=0, weather=weather_input(eto_mm=0)))
    result = daily_sequence_request(client).json()
    assert result["status"] == "no_irrigation" and result["events"] == []


@pytest.mark.parametrize("fault", ["missing", "manual", "stale", "future", "naive", "weather_stale", "malformed", "wrong_bed", "wrong_crop", "stage", "profile", "area", "multiple", "no_flow", "soil_mode", "too_long", "too_short", "mapping"])
def test_daily_sequence_blocks_whole_plan_when_one_bed_is_unsafe(daily_sequence, fault):
    from app.models import IrrigationBedProfile, IrrigationValveZone
    db, client = daily_sequence
    row = db.scalar(select(IrrigationDailyReport).where(IrrigationDailyReport.bed_id == 1))
    saved = json.loads(row.report)
    if fault == "missing": db.delete(row)
    elif fault == "malformed": row.report = '[]'
    elif fault in ("manual", "weather_stale", "wrong_bed", "wrong_crop", "stage"):
        if fault == "manual": saved["inputs"]["weather"] = None
        elif fault == "weather_stale": saved["inputs"]["weather"]["observed_at"] = (datetime.now(timezone.utc)-timedelta(hours=7)).isoformat()
        elif fault == "wrong_bed": saved["inputs"]["bed_id"] = 3
        elif fault == "wrong_crop": saved["inputs"]["crop_id"] = 999
        else: saved["inputs"]["stage"] = "late"
        row.report = json.dumps(saved)
    elif fault in ("stale", "future", "naive"):
        stamp = datetime.now(timezone.utc) + timedelta(hours=1 if fault == "future" else -7)
        saved["calculated_at"] = (stamp.replace(tzinfo=None) if fault == "naive" else stamp).isoformat()
        row.report = json.dumps(saved)
    elif fault == "area": db.get(Bed,1).length_m = 20
    elif fault == "multiple":
        db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                       expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    elif fault == "mapping": db.get(IrrigationValveZone,1).controller_id = "invalid"
    else:
        profile = {**BP, "flow_l_min":20}
        if fault == "profile": profile["efficiency_pct"] = 90
        elif fault == "no_flow": profile["flow_l_min"] = None
        elif fault == "soil_mode": profile["mode"] = "soil_sensor"
        elif fault == "too_long": profile["max_run_seconds"] = 566
        else: profile["flow_l_min"] = 10000
        client.put("/api/irrigation/beds/1",json=profile)
        if fault != "profile":
            # Keep report/profile snapshots aligned to isolate the relevant guard.
            saved["bed_profile"] = irrigation_routes.BedProfile.model_validate(profile).model_dump()
            row.report = json.dumps(saved)
    db.commit()
    result = daily_sequence_request(client).json()
    assert result["status"] == "blocked"
    assert result["events"] == [] and result["runs"] == []
    assert result["reasons"] or any(r["reasons"] for r in result["rows"])


def test_daily_sequence_does_not_trust_saved_duration_or_include_foreign_farm(daily_sequence):
    db, client = daily_sequence
    row = db.scalar(select(IrrigationDailyReport).where(IrrigationDailyReport.bed_id == 1))
    saved = json.loads(row.report)
    saved.update(minutes=99999, litres=999999, estimated_run_seconds=999999)
    row.report = json.dumps(saved)
    db.add(Planting(farm_id=2,bed_id=2,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                   expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    result = daily_sequence_request(client).json()
    assert result["status"] == "draft"
    assert [r["bed_id"] for r in result["rows"]] == [1,3]
    assert result["runs"][0]["run_seconds"] == 557


def test_daily_sequence_only_today(irrigation):
    _, client, _ = irrigation
    for offset in (-1,1):
        assert client.get("/api/irrigation/daily-sequence-preview",params={"day":str(date.today()+timedelta(days=offset))}).status_code == 422


def test_daily_sequence_blocks_replanting_same_crop(daily_sequence):
    db, client = daily_sequence
    old = db.scalar(select(Planting).where(Planting.bed_id == 1))
    old.status = "finished"
    db.add(Planting(farm_id=1,bed_id=1,crop_id=1,variety_id=1,sowing_date=old.sowing_date,
                   expected_harvest_date=old.expected_harvest_date,status="active"))
    db.commit()
    result = daily_sequence_request(client).json()
    assert result["status"] == "blocked" and result["events"] == []
    client.put("/api/irrigation/daily",json=payload(weather=weather_input()))
    assert daily_sequence_request(client).json()["status"] == "draft"


def test_daily_sequence_middle_valve_accounts_for_both_overlaps(daily_sequence):
    from app.models import IrrigationValveBed, IrrigationValveZone
    db, client = daily_sequence
    db.add(Bed(id=4,farm_id=1,name="A3",width_m=1,length_m=10,status="empty"))
    db.add(IrrigationValveZone(id=3,farm_id=1,name="A3",controller_id="opensprinkler-2",station_number=70))
    db.flush()
    db.add(IrrigationValveBed(zone_id=3,bed_id=4))
    db.add(Planting(farm_id=1,bed_id=4,crop_id=1,variety_id=1,sowing_date=date.today()-timedelta(days=10),
                   expected_harvest_date=date.today()+timedelta(days=30),status="active"))
    db.commit()
    client.put("/api/irrigation/beds/4",json={**BP,"flow_l_min":20})
    client.put("/api/irrigation/daily",json=payload(bed_id=4,weather=weather_input()))
    result = daily_sequence_request(client).json()
    assert result["status"] == "draft"
    assert [r["run_seconds"] for r in result["runs"]] == [557,552,557]
    assert [r["pump_active_seconds"] for r in result["rows"]] == [562,562,562]


@pytest.mark.parametrize("grouped", [False, True])
def test_confirmed_ha_run_format_is_never_sent_by_legacy_automation(irrigation, monkeypatch, tmp_path, grouped):
    db, client, _ = irrigation
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    client.put("/api/irrigation/automatic-irrigation", json={"enabled":True,"executor":"growmaster","run_after_local_time":"00:00"})
    action = {"action":"opensprinkler.run", "data":{
        "entity_id":"switch.opensprinkler_s01_station_enabled", "run_seconds":10}}
    monkeypatch.setattr(irrigation_routes, "daily_readiness", lambda *args: {
        "rows": [] if grouped else [{"ready":True,"action":action}],
        "valve_groups": [{"status":"draft","action":action}] if grouped else []})
    def forbidden(*args, **kwargs):
        pytest.fail("Review-only HA run draft must never reach transport or record execution")
    monkeypatch.setattr(irrigation_routes.httpx, "Client", forbidden)
    monkeypatch.setattr(irrigation_routes, "_write_automatic_state", forbidden)
    result = irrigation_routes.automatic_irrigation_tick(db)
    assert result["status"] == "blocked" and result["started"] == 0
    assert "opensprinkler.run" in result["reason"]


def test_station_mapping_without_soil_profile_is_not_calculable(irrigation):
    db, client, _ = irrigation
    row = db.scalar(select(irrigation_routes.IrrigationBedProfile))
    db.delete(row); db.commit()
    station = {"opensprinkler_station_entity": "switch.opensprinkler_s01_station_enabled"}
    assert client.put("/api/irrigation/beds/1/station", json=station).status_code == 200
    profiles = client.get("/api/irrigation/profiles").json()
    assert profiles["beds"] == []
    assert profiles["station_mappings"] == [{"bed_id": 1, **station}]
    content, _ = create_backup_bytes(db)
    parsed = parse_backup(content)
    assert parsed.rows_by_table["irrigation_station_mappings"][0]["station_entity"] == station["opensprinkler_station_entity"]
    restore_parsed_backup(db, parsed)
    assert calc(client).json()["status"] == "missing_data"
    assert client.put("/api/irrigation/beds/1", json=station).status_code == 422
    assert client.put("/api/irrigation/beds/1", json={**BP, **station}).status_code == 200
    profiles = client.get("/api/irrigation/profiles").json()
    assert profiles["station_mappings"] == []
    assert profiles["beds"][0]["opensprinkler_station_entity"] == station["opensprinkler_station_entity"]


def test_station_mapping_preserves_profile_and_validates_scope(irrigation):
    _, client, _ = irrigation
    station = {"opensprinkler_station_entity": "switch.opensprinkler_s01_station_enabled"}
    assert client.put("/api/irrigation/beds/2/station", json=station).status_code == 404
    assert client.put("/api/irrigation/beds/999/station", json=station).status_code == 404
    assert client.put("/api/irrigation/beds/1/station", json={"opensprinkler_station_entity": "bad"}).status_code == 422
    assert client.put("/api/irrigation/beds/1/station", json=station).status_code == 200
    profiles = client.get("/api/irrigation/profiles").json()
    assert profiles["station_mappings"] == []
    assert all(profiles["beds"][0][key] == value for key, value in BP.items())
    assert profiles["beds"][0]["opensprinkler_station_entity"] == station["opensprinkler_station_entity"]


def test_separate_pump_relay_leaves_both_s01_outputs_available(irrigation):
    from app.main import create_irrigation_valve_group, irrigation_controller_capacity
    db, _, _ = irrigation
    capacity = irrigation_controller_capacity(db)
    assert capacity["free"] == capacity["total_capacity"] == 144
    assert [row["next_free_station"] for row in capacity["controllers"]] == [0, 0]
    result = create_irrigation_valve_group({
        "name": "A1", "controller_id": "opensprinkler-1", "station_number": 0, "bed_ids": [1]
    }, db)
    assert result["enabled"] is False
    assert irrigation_controller_capacity(db)["free"] == 143


@pytest.mark.parametrize("target,value", [
    ({}, 1), ({"entity_id": ""}, 1), ({"entity_id": "all"}, 1),
    ({"entity_id": []}, 1), ({"area_id": "garden"}, 1),
    ({"entity_id": "sensor.smart_irrigation_a1", "area_id": "garden"}, 1),
    ({"entity_id": "switch.opensprinkler_s01_station_enabled"}, 1),
    ({"entity_id": "sensor.smart_irrigation_a1"}, True),
    ({"entity_id": "sensor.smart_irrigation_a1"}, float("nan")),
    ({"entity_id": "sensor.smart_irrigation_a1"}, 3),
])
def test_kc_batch_rejects_unscoped_or_invalid_update_before_any_io(irrigation, monkeypatch, target, value):
    _, client, _ = irrigation
    monkeypatch.setattr(irrigation_routes, "home_assistant_config", lambda: ("http://ha.local", "test"))
    valid = {"status": "draft", "action": {"action": "smart_irrigation.set_multiplier",
             "target": {"entity_id": "sensor.smart_irrigation_a1"}, "data": {"new_multiplier_value": 0.5}}}
    invalid = {"status": "draft", "action": {"action": "smart_irrigation.set_multiplier",
               "target": target, "data": {"new_multiplier_value": value}}}
    monkeypatch.setattr(irrigation_routes, "smart_irrigation_preview", lambda *args: {"rows": [valid, invalid]})
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid batch must not contact HA or touch automation state")
    monkeypatch.setattr(irrigation_routes.httpx, "Client", forbidden)
    monkeypatch.setattr(irrigation_routes, "_read_automatic_state", forbidden)
    monkeypatch.setattr(irrigation_routes, "_write_automatic_state", forbidden)
    response = client.post(f"/api/irrigation/home-assistant/smart-irrigation?day={date.today()}")
    assert response.status_code == 409


def test_kc_action_cannot_be_replaced_with_watering_command():
    with pytest.raises(ValueError):
        irrigation_routes.validated_kc_action({"action": "smart_irrigation.water_zone",
            "target": {"entity_id": "sensor.smart_irrigation_a1"}, "data": {"new_multiplier_value": 1}})

def test_smart_mapping_without_soil_roundtrips_and_remains_incomplete(irrigation, monkeypatch):
    db, client, _ = irrigation
    db.delete(db.scalar(select(irrigation_routes.IrrigationBedProfile)))
    db.commit()
    def forbidden(*args, **kwargs):
        raise AssertionError('Mapping must not contact hardware or change automation')
    monkeypatch.setattr(irrigation_routes.httpx, 'Client', forbidden)
    monkeypatch.setattr(irrigation_routes, '_write_automatic_state', forbidden)
    payload = {'smart_irrigation_entity': 'sensor.smart_irrigation_a1'}
    response = client.put('/api/irrigation/beds/1/smart-irrigation', json=payload)
    assert response.status_code == 200
    assert response.json()['automatic_execution'] is False
    profiles = client.get('/api/irrigation/profiles').json()
    assert profiles['beds'] == []
    assert profiles['smart_mappings'] == [{'bed_id': 1, **payload}]
    content, _ = create_backup_bytes(db)
    parsed = parse_backup(content)
    assert parsed.rows_by_table['irrigation_smart_mappings'][0]['sensor_entity'] == payload['smart_irrigation_entity']
    restore_parsed_backup(db, parsed)
    assert calc(client).json()['status'] == 'missing_data'
    assert client.put('/api/irrigation/beds/1', json=payload).status_code == 422
    assert client.put('/api/irrigation/beds/1', json=BP).status_code == 200
    profiles = client.get('/api/irrigation/profiles').json()
    assert profiles['smart_mappings'] == []
    assert profiles['beds'][0]['smart_irrigation_entity'] == payload['smart_irrigation_entity']


def test_smart_mapping_preserves_profile_and_rejects_wrong_scope(irrigation):
    _, client, _ = irrigation
    payload = {'smart_irrigation_entity': 'sensor.smart_irrigation_a1'}
    before = client.get('/api/irrigation/profiles').json()['beds'][0]
    for bed_id in (2, 999):
        assert client.put(f'/api/irrigation/beds/{bed_id}/smart-irrigation', json=payload).status_code == 404
    for value in ('', 'all', 'valve.smart_irrigation_a1', 'sensor.other', 'sensor.smart_irrigation_a1/other'):
        assert client.put('/api/irrigation/beds/1/smart-irrigation', json={'smart_irrigation_entity': value}).status_code == 422
    assert client.put('/api/irrigation/beds/1/smart-irrigation', json=payload).status_code == 200
    profiles = client.get('/api/irrigation/profiles').json()
    assert profiles['smart_mappings'] == []
    assert profiles['beds'][0] == {**before, **payload}
