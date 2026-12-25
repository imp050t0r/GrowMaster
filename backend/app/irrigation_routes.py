"""Irrigation planning, Home Assistant integration, and guarded optional automation."""
import json
from dataclasses import asdict
import math
import os
import re
import socket
from datetime import date, datetime, timezone, timedelta
import asyncio
import logging
from functools import wraps
from threading import RLock
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app import invertech
from app.irrigation_safety_simulator import all_scenarios
from app.irrigation_local_lease import offline_demo
from app.irrigation_hydraulics import bed_flow, load_hydraulics
from app.invertech_package import ha_package as invertech_package
from app.irrigation_sequence import DELAY_SECONDS, ValveRun, preview_sequence, audit_sequence
from app.ha_credentials import delete_config as delete_home_assistant_config, read_config as read_stored_home_assistant_config, write_config as write_home_assistant_config
from app.models import IrrigationSmartMapping, IrrigationStationMapping, Bed, Crop, IrrigationBedProfile, IrrigationCropProfile, IrrigationDailyReport, IrrigationSensorGroup, IrrigationWaterLedger, IrrigationValveBed, IrrigationValveZone, Planting, Variety

router = APIRouter(prefix="/api/irrigation")
logger = logging.getLogger(__name__)
FARM_ID = 1
_automation_lock = RLock()


def _serialized_automation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _automation_lock:
            return function(*args, **kwargs)
    return wrapped


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


def smart_irrigation_calculated_at(state):
    """Zone calculation time. SI shows it as a local HA time without an offset."""
    from zoneinfo import ZoneInfo
    raw = state.get("attributes", {}).get("last_calculated") or state["last_updated"]
    value = datetime.fromisoformat(raw)
    return (value if value.utcoffset() is not None else value.replace(tzinfo=ZoneInfo("Europe/Ljubljana"))).astimezone(timezone.utc)


def smart_irrigation_is_fresh(calculated_at, now):
    """Valid for the local day of the calculation, or six hours across midnight."""
    from zoneinfo import ZoneInfo
    local = ZoneInfo("Europe/Ljubljana")
    age = now - calculated_at
    return timedelta(0) <= age and (
        age <= timedelta(hours=6) or calculated_at.astimezone(local).date() == now.astimezone(local).date())


class SmartIrrigationKcPayload(Input):
    # SI 2026.11 treats an omitted target as all zones. Never emit one.
    entity_id: str = Field(pattern=r"^sensor\.smart_irrigation_[a-z0-9_]+$", max_length=150)
    new_multiplier_value: float = Field(ge=0, le=2, strict=True)


def validated_kc_action(action):
    if (not isinstance(action, dict) or action.get("action") != "smart_irrigation.set_multiplier"
            or not isinstance(action.get("target"), dict) or set(action["target"]) != {"entity_id"}
            or not isinstance(action.get("data"), dict) or set(action["data"]) != {"new_multiplier_value"}):
        raise ValueError("Posodobitev Kc mora določati eno Smart Irrigation cono.")
    return SmartIrrigationKcPayload.model_validate({**action["target"], **action["data"]}).model_dump()


class SequenceRunInput(Input):
    bed_id: int = Field(gt=0, strict=True)
    run_seconds: int = Field(ge=1, le=86400, strict=True)


class SequencePreviewInput(Input):
    runs: list[SequenceRunInput] = Field(max_length=144)


class CropProfile(Input):
    kc_initial: float = Field(ge=0, le=2)
    kc_mid: float = Field(ge=0, le=2)
    kc_late: float = Field(ge=0, le=2)
    root_depth_m: float = Field(gt=0, le=3)
    depletion_fraction: float = Field(gt=0, lt=1)
    source: str = Field(min_length=1, max_length=500)


class SmartMappingInput(Input):
    smart_irrigation_entity: str = Field(pattern=r"^sensor\.smart_irrigation_[a-z0-9_]+$", max_length=150)


class StationMappingInput(Input):
    opensprinkler_station_entity: str = Field(pattern=r"^switch\.[a-z0-9_]+$", max_length=150)


class BedProfile(Input):
    mode: Literal["soil_sensor", "smart_irrigation"] = "smart_irrigation"
    valve_mode: Literal["individual", "shared"] = "individual"
    irrigation_zone: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,40}$")
    wh51_group: int | None = Field(default=None, ge=1, le=16)
    # Parse profiles saved by older GrowMaster versions; new assignments use wh51_group.
    soil_moisture_entity: str | None = Field(default=None, pattern=r"^sensor\.[a-z0-9_]+$", max_length=150, exclude=True)
    field_capacity_pct: float = Field(gt=0, le=70)
    wilting_point_pct: float = Field(ge=0, lt=70)
    efficiency_pct: float = Field(gt=0, le=100)
    flow_l_min: float | None = Field(default=None, gt=0, le=10000)
    dripline_total_length_m: float | None = Field(default=None, gt=0, le=100000)
    emitter_spacing_cm: float | None = Field(default=None, gt=0, le=500)
    emitter_flow_l_h: float | None = Field(default=None, gt=0, le=100)
    max_application_mm: float = Field(gt=0, le=100)
    sensor_dry_pct: float | None = Field(default=None, ge=0, le=100)
    sensor_wet_pct: float | None = Field(default=None, ge=0, le=100)
    source: str = Field(min_length=1, max_length=500)
    opensprinkler_station_entity: str | None = Field(default=None, pattern=r"^switch\.[a-z0-9_]+$", max_length=150)
    smart_irrigation_entity: str | None = Field(default=None, pattern=r"^sensor\.smart_irrigation_[a-z0-9_]+$", max_length=150)
    max_run_seconds: int = Field(default=3600, ge=1, le=86400)

    @model_validator(mode="after")
    def ordered(self):
        if self.wilting_point_pct >= self.field_capacity_pct:
            raise ValueError("Točka venenja mora biti manjša od poljske kapacitete.")
        if (self.sensor_dry_pct is None) != (self.sensor_wet_pct is None):
            raise ValueError("Vnesi oba umerjena praga WH51 ali nobenega.")
        if self.sensor_dry_pct is not None and self.sensor_dry_pct >= self.sensor_wet_pct:
            raise ValueError("Suhi prag WH51 mora biti manjši od mokrega.")
        dripline_inputs = (self.dripline_total_length_m, self.emitter_spacing_cm, self.emitter_flow_l_h)
        if any(value is not None for value in dripline_inputs):
            if any(value is None for value in dripline_inputs):
                raise ValueError("Za izračun pretoka vnesi skupno dolžino cevi, razmik in pretok kapljača.")
            # Input length is the sum of all dripline laterals on this bed.
            emitter_count = self.dripline_total_length_m / (self.emitter_spacing_cm / 100)
            calculated_flow = emitter_count * self.emitter_flow_l_h / 60
            if not math.isfinite(calculated_flow) or calculated_flow <= 0 or calculated_flow > 10000:
                raise ValueError("Izračunani skupni pretok je zunaj dovoljenega območja.")
            self.flow_l_min = calculated_flow
        return self


class WeatherInput(Input):
    """Normalized ET0 input; never accept Smart Irrigation valve durations."""
    source: Literal["ha_smart_irrigation_ws90"]
    day: date
    eto_mm: float = Field(ge=0, le=30, strict=True)
    unit: Literal["mm"]
    calculated_at: datetime
    observed_at: datetime

    @model_validator(mode="after")
    def timestamps(self):
        if self.calculated_at.utcoffset() is None or self.observed_at.utcoffset() is None:
            raise ValueError("Vremenska časovna žiga morata vsebovati časovni pas.")
        if self.observed_at > self.calculated_at:
            raise ValueError("ET0 ne more biti izračunan pred uporabljeno meritvijo WS90.")
        return self

    def require_fresh(self, now: datetime) -> None:
        if any(not timedelta(0) <= now - timestamp <= timedelta(hours=6)
               for timestamp in (self.observed_at, self.calculated_at)):
            raise ValueError("WS90 meritev in izračun ET0 morata biti sveža (največ 6 ur) in ne v prihodnosti.")


class DayInput(Input):
    bed_id: int = Field(gt=0)
    crop_id: int = Field(gt=0)
    day: date
    stage: Literal["initial", "mid", "late"]
    initial_depletion_mm: float = Field(ge=0, le=2100)
    eto_mm: float | None = Field(default=None, ge=0, le=30)
    effective_rain_mm: float = Field(ge=0, le=500)
    applied_irrigation_mm: float = Field(ge=0, le=100)
    weather_source: str = Field(min_length=1, max_length=500)
    weather: WeatherInput | None = None
    soil_moisture_pct: float | None = Field(default=None, ge=0, le=100)
    sensor_observed_at: datetime | None = None

    @model_validator(mode="after")
    def dates(self):
        if self.day > date.today():
            raise ValueError("Dnevna bilanca zahteva današnji ali pretekli datum.")
        if (self.soil_moisture_pct is None) != (self.sensor_observed_at is None):
            raise ValueError("Meritev vlage v tleh zahteva tudi čas meritve.")
        if self.sensor_observed_at is not None and self.sensor_observed_at.utcoffset() is None:
            raise ValueError("Čas meritve mora vsebovati časovni pas.")
        if self.weather is not None:
            if self.weather.day != self.day:
                raise ValueError("Vremenski podatki morajo pripadati dnevu bilance.")
            if self.eto_mm is not None and self.eto_mm != self.weather.eto_mm:
                raise ValueError("Ročni ET0 se ne ujema z vremenskim vhodom.")
            self.eto_mm = self.weather.eto_mm
            self.weather_source = self.weather.source
        return self


class WaterLedgerInput(Input):
    bed_id: int = Field(gt=0)
    day: date
    opening_depletion_mm: float = Field(ge=0, le=2100)
    etc_mm: float = Field(ge=0, le=30)
    effective_rain_mm: float = Field(ge=0, le=500)
    applied_irrigation_mm: float = Field(ge=0, le=100)
    source: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def day_not_future(self):
        if self.day > date.today():
            raise ValueError("Vodna bilanca ne more biti v prihodnosti.")
        return self


class SensorGroupInput(Input):
    name: str = Field(min_length=1, max_length=80)
    entity_id: str | None = Field(default=None, pattern=r"^sensor\.[a-z0-9_]+$", max_length=150)


class AutomaticIrrigationConfig(Input):
    enabled: bool
    # home_assistant: SI and its OpenSprinkler automations water and credit the
    # balance; GrowMaster only keeps Kc in sync and never opens a valve.
    executor: Literal["home_assistant", "growmaster"] | None = None
    run_after_local_time: str = Field(default="05:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _automatic_state_path():
    return os.path.join(os.environ.get("GROWMASTER_DATA_ROOT", "/data"), "secrets", "irrigation-automation-state.json")


def _read_automatic_state():
    path = _automatic_state_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
        if not isinstance(value, dict):
            raise ValueError("Invalid automation state.")
        return value
    except FileNotFoundError:
        return {"enabled": False, "executor": "home_assistant", "run_after_local_time": "05:00", "runs": {}}
    except (OSError, ValueError, TypeError):
        raise HTTPException(503, "Shranjeno stanje avtomatskega namakanja je poškodovano; preveri varnostno kopijo.")


def _write_automatic_state(value):
    path = _automatic_state_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temp, 0o600)
    os.replace(temp, path)
    os.chmod(path, 0o600)


def automatic_executor(state):
    # Installations that already had automation enabled keep their previous mode.
    return state.get("executor") or ("growmaster" if state.get("enabled") else "home_assistant")


@router.get("/automatic-irrigation")
def automatic_irrigation_status():
    state = _read_automatic_state()
    return {"enabled": bool(state.get("enabled")), "executor": automatic_executor(state),
            "run_after_local_time": state.get("run_after_local_time", "05:00"),
            "last_runs": [run for day in sorted(state.get("runs", {})) for run in state["runs"][day].values()][-20:],
            "note": "Samodejno zalivanje se privzeto ne izvaja. V načinu Home Assistant GrowMaster usklajuje samo Kc in ne odpira ventilov."}


@router.put("/automatic-irrigation")
@_serialized_automation
def configure_automatic_irrigation(payload: AutomaticIrrigationConfig):
    state = _read_automatic_state()
    if payload.enabled and state.get("manual", {}).get("active"):
        raise HTTPException(409, "Najprej zaključi ročni način; avtomatika se ne obnovi sama.")
    state["executor"] = payload.executor or automatic_executor(state)
    if payload.enabled and not state.get("enabled"):
        state["enabled_at"] = datetime.now(timezone.utc).isoformat()
    state["enabled"] = payload.enabled
    state["run_after_local_time"] = payload.run_after_local_time
    _write_automatic_state(state)
    message = "Samodejno zalivanje je izključeno."
    if state["enabled"]:
        message = ("Samodejno usklajevanje Kc je vključeno; ventile odpira Home Assistant."
                   if state["executor"] == "home_assistant" else "Samodejno zalivanje je vključeno.")
    return {"enabled": state["enabled"], "executor": state["executor"],
            "run_after_local_time": state["run_after_local_time"], "message": message}


class InvertechGatewayInput(Input):
    """Network-only setup; must never issue Modbus writes or arm the pump."""
    gateway_host: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.:-]{0,252}$")
    gateway_port: int = Field(default=502, ge=1, le=65535)
    transport: Literal["tcp", "rtuovertcp"] = "tcp"
    slave: int = Field(default=1, ge=1, le=247)


@router.get("/invertech/local-lease-simulation")
def invertech_local_lease_simulation():
    """Pure spec model for future site-local lease protocol. No network I/O."""
    return offline_demo()


@router.get("/invertech/safety-simulation")
def invertech_safety_simulation():
    """Offline deterministic review only. Never contacts HA or the garden."""
    return all_scenarios()


@router.get("/invertech/gateway")
def get_invertech_gateway():
    """Saved transport settings, not a successful live connection test."""
    return _read_automatic_state().get("invertech_gateway")


@router.put("/invertech/gateway")
@_serialized_automation
def configure_invertech_gateway(payload: InvertechGatewayInput):
    state = _read_automatic_state()
    if state.get("manual", {}).get("active") or (state.get("invertech") or {}).get("enabled"):
        raise HTTPException(409, "Omrežnih nastavitev ni dovoljeno spreminjati med aktivnim krmiljenjem.")
    state["invertech_gateway"] = payload.model_dump()
    _write_automatic_state(state)
    return state["invertech_gateway"]


@router.get("/invertech/config")
def get_invertech_config():
    return _read_automatic_state().get("invertech")


@router.put("/invertech/config")
@_serialized_automation
def configure_invertech(payload: invertech.Config):
    state = _read_automatic_state()
    if state.get("manual", {}).get("active"):
        raise HTTPException(409, "Pred spremembo nastavitev zaključi ročni način.")
    state["invertech"] = payload.model_dump()
    _write_automatic_state(state)
    return state["invertech"]


@router.get("/invertech/ha-package")
def export_invertech_package():
    value = get_invertech_config()
    if not value:
        raise HTTPException(409, "Najprej shrani nastavitve Invertech.")
    # JSON is a YAML subset and can be saved as an HA packages/*.yaml file.
    return invertech_package(invertech.Config.model_validate(value))


@router.get("/invertech/status")
def invertech_status():
    base_url, token = home_assistant_config()
    if not base_url:
        raise HTTPException(409, "Home Assistant ni povezan.")
    try:
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            measured = invertech.telemetry(invertech.fetch_states(client, base_url, ha_headers(token)))
        return {"telemetry": measured, "automatic_execution": False}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
        raise HTTPException(503, "Meritve Invertech niso dosegljive, veljavne ali sveže.")


@_serialized_automation
def _invertech_heartbeat_safely():
    try:
        state = _read_automatic_state()
        manual = state.get("manual", {})
        manual_lease = manual.get("active") and manual.get("expires_at", 0) > datetime.now(timezone.utc).timestamp()
        if not (state.get("enabled") or manual_lease) or not state.get("invertech"):
            return
        config = invertech.Config.model_validate(state["invertech"])
        if not config.enabled:
            return
        base_url, token = home_assistant_config()
        if not base_url:
            return
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            response = client.get(f"{base_url}/api/states/sensor.growmaster_invertech_configuration", headers=ha_headers(token))
            response.raise_for_status()
            if response.json().get("state") != invertech.fingerprint(config):
                return
            response = client.post(f"{base_url}/api/services/input_datetime/set_datetime", headers=ha_headers(token),
                json={"entity_id": "input_datetime.growmaster_invertech_heartbeat", "timestamp": datetime.now(timezone.utc).timestamp()})
            response.raise_for_status()
    except Exception:
        logger.exception("Invertech heartbeat failed; local lease will expire.")


class ManualIrrigationInput(Input):
    station: invertech.Switch
    pressure_bar: float = Field(gt=0, le=999.9, multiple_of=0.1, strict=True)
    run_seconds: int = Field(ge=30, le=86400, strict=True)


@router.get("/manual-irrigation")
def manual_irrigation_status():
    state = _read_automatic_state()
    return {"session": state.get("manual"), "history": state.get("manual_history", [])[-20:],
            "config": state.get("invertech"), "automatic": automatic_irrigation_status()}


@router.post("/manual-irrigation/start")
@_serialized_automation
def start_manual_irrigation(payload: ManualIrrigationInput):
    state = _read_automatic_state()
    if state.get("manual", {}).get("active"):
        raise HTTPException(409, "Ročni način je že odprt. Ne ponavljaj negotovega zagona.")
    if not state.get("invertech"):
        raise HTTPException(409, "Najprej nastavi in lokalno preizkusi Invertech.")
    if state["invertech"].get("executor_topology") != "garden_local_ha":
        raise HTTPException(409, "Ročni zagon je blokiran: zahtevana je dejanska lokalna HA izvedba na vrtu z neodvisno varnostno verigo.")
    config = invertech.Config.model_validate(state["invertech"])
    station = config.stations.get(payload.station)
    if not config.enabled or not config.commissioned or station is None:
        raise HTTPException(409, "Invertech ali izbrani ventil ni omogočen.")
    if payload.pressure_bar > min(station.pressure_bar, config.max_pressure_bar) or payload.run_seconds > station.max_run_seconds:
        raise HTTPException(422, "Tlak ali čas presega shranjeno omejitev ventila.")
    base_url, token = home_assistant_config()
    if not base_url or not token:
        raise HTTPException(409, "Home Assistant ni povezan.")
    now = datetime.now(timezone.utc)
    # Persist the exclusion before any network call. No automatic replay on restart.
    state["enabled"] = False
    session = state["manual"] = {"active": True, "started_at": now.isoformat(),
        "expires_at": now.timestamp() + payload.run_seconds, "release_after": now.timestamp() + payload.run_seconds + 32, "status": "pending", "runs": {}}
    _write_automatic_state(state)
    _invertech_heartbeat_safely()
    readiness = {"rows": [{"ready": True, "decision": "irrigate", "action": {
        "action": "opensprinkler.run_station", "data": {"entity_id": payload.station, "run_seconds": payload.run_seconds}}}]}
    try:
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            result = invertech.submit_one(config, readiness, session["runs"], lambda: _write_automatic_state(state),
                client, base_url, ha_headers(token), now, pressure_bar=payload.pressure_bar)
        session["status"] = result["status"]
        session["note"] = result.get("reason") or result.get("note")
        if result["status"] not in ("submitted", "uncertain"):
            session["expires_at"] = 0
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
        session["status"] = "uncertain"
        session["expires_at"] = 0
        session["note"] = "Povezave ali meritev ni mogoče potrditi. Zagon se ne ponovi samodejno."
    _write_automatic_state(state)
    return manual_irrigation_status()


@router.post("/manual-irrigation/stop")
@_serialized_automation
def stop_manual_irrigation():
    state = _read_automatic_state()
    session = state.get("manual", {})
    if not session.get("active"):
        raise HTTPException(409, "Ročni način ni odprt.")
    session.update(expires_at=0, status="stop_requested", release_after=datetime.now(timezone.utc).timestamp() + 32)
    state["enabled"] = False
    _write_automatic_state(state)  # Stop lease even when HA cannot be reached.
    base_url, token = home_assistant_config()
    try:
        if not base_url or not token:
            raise ValueError("Missing HA")
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            response = client.post(f"{base_url}/api/services/script/turn_on", headers=ha_headers(token),
                json={"entity_id": "script.growmaster_invertech_abort"})
            response.raise_for_status()
        session["note"] = "Ustavitev je zahtevana; preveri mirovanje. Lokalna blokada ostane vključena."
    except (httpx.HTTPError, ValueError):
        session["status"] = "stop_uncertain"
        session["note"] = "Ustavitev ni potrjena. Lokalno dovoljenje poteče najpozneje v 32 sekundah, nato sledi ustavljanje."
    _write_automatic_state(state)
    return manual_irrigation_status()


@router.post("/manual-irrigation/finish")
@_serialized_automation
def finish_manual_irrigation():
    state = _read_automatic_state()
    session = state.get("manual", {})
    if not session.get("active"):
        raise HTTPException(409, "Ročni način ni odprt.")
    if datetime.now(timezone.utc).timestamp() <= session.get("release_after", float("inf")):
        raise HTTPException(409, "Počakaj na potek lokalnega dovoljenja (do 32 sekund po ustavitvi) in mirovanje.")
    config = invertech.Config.model_validate(state["invertech"])
    base_url, token = home_assistant_config()
    try:
        if not base_url or not token:
            raise ValueError("Missing HA")
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            states = invertech.fetch_states(client, base_url, ha_headers(token))
        now = datetime.now(timezone.utc)
        measured = invertech.telemetry(states, now)
        by_id = {e["entity_id"]: e for e in states}
        required = [config.pump_enable_entity, *(v.running_entity for v in config.stations.values())]
        if measured["frequency_hz"] != 0 or any(by_id[e]["state"] != "off" or not invertech.fresh(by_id[e], now) for e in required):
            raise ValueError("Not stopped")
        if any(by_id.get(e, {}).get("state") != "off" for e in ("script.growmaster_invertech_run", "script.growmaster_invertech_stop", "script.growmaster_invertech_abort")):
            raise ValueError("Executor busy")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
        raise HTTPException(409, "Mirovanje črpalke in vseh ventilov še ni sveže potrjeno. Najprej ustavi in preveri lokalno stanje.")
    session.update(active=False, expires_at=0, finished_at=now.isoformat())
    state.setdefault("manual_history", []).append(dict(session))
    state["manual_history"] = state["manual_history"][-100:]
    state["enabled"] = False
    _write_automatic_state(state)
    return manual_irrigation_status()


async def _invertech_heartbeat_worker(stop_event):
    while not stop_event.is_set():
        await asyncio.to_thread(_invertech_heartbeat_safely)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10)
        except TimeoutError:
            pass


def _sync_kc_only(state, local_now, db):
    """Send changed crop coefficients at any hour; never create a watering action."""
    base_url, token = home_assistant_config()
    if not base_url or not token:
        return {"status": "blocked", "reason": "Home Assistant ni povezan.", "started": 0}
    sent = 0
    rows = [row for row in smart_irrigation_preview(local_now.date(), db)["rows"] if row["status"] == "draft"]
    try:
        for row in rows:
            validated_kc_action(row["action"])
        payloads = [validated_kc_action(row["action"]) for row in one_kc_per_zone(rows)]
        # A harvested bed must not keep using water like the crop that left it.
        payloads += [SmartIrrigationKcPayload(entity_id=zone, new_multiplier_value=0).model_dump()
                     for zone in empty_zones(db)]
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            for payload in payloads:
                response = client.get(f"{base_url}/api/states/{payload['entity_id']}", headers=ha_headers(token))
                if response.status_code != 200:
                    continue
                current = response.json().get("attributes", {}).get("multiplier")
                if current is None or math.isclose(float(current), payload["new_multiplier_value"], rel_tol=0, abs_tol=0.001):
                    continue
                response = client.post(f"{base_url}/api/services/smart_irrigation/set_multiplier",
                                       headers=ha_headers(token), json=payload)
                if response.status_code not in {200, 201}:
                    return {"status": "blocked", "reason": "Home Assistant ni sprejel posodobitve Kc.", "started": 0}
                sent += 1
    except (httpx.HTTPError, ValueError, TypeError):
        return {"status": "blocked", "reason": "Kc ni bilo mogoče varno uskladiti s Home Assistantom.", "started": 0}
    return {"status": "kc_synchronized", "updated_zones": sent, "started": 0}


@_serialized_automation
def automatic_irrigation_tick(db: Session):
    """Execute only fresh, ready Smart Irrigation plans, once per local day and valve."""
    from zoneinfo import ZoneInfo
    local_now = datetime.now(ZoneInfo("Europe/Ljubljana"))
    state = _read_automatic_state()
    if state.get("manual", {}).get("active"):
        return {"status": "manual_mode", "started": 0}
    if state.get("enabled") and automatic_executor(state) == "home_assistant":
        return _sync_kc_only(state, local_now, db)
    if not state.get("enabled") or local_now.strftime("%H:%M") < state.get("run_after_local_time", "05:00"):
        return {"status": "disabled_or_not_due", "started": 0}
    raw_invertech = state.get("invertech")
    if raw_invertech and raw_invertech.get("enabled") and raw_invertech.get("executor_topology") != "garden_local_ha":
        # Legacy configurations may have been enabled before topology was introduced.
        # Fail before any readiness/HA calls; never issue a pump command over home WAN.
        return {"status": "blocked", "reason": "Invertech nima potrjenega lokalnega HA izvajalnika na vrtu.", "started": 0}
    today = local_now.date()
    day_key = today.isoformat()
    runs = state.setdefault("runs", {})
    day_runs = runs.setdefault(day_key, {})
    readiness = daily_readiness(today, db)
    pump_config = invertech.Config.model_validate(state["invertech"]) if state.get("invertech") else None
    # New HA run drafts are review-only until the local shared-pump executor is validated.
    preview_actions = [row.get("action") for row in readiness["rows"]]
    preview_actions += [group.get("action") for group in readiness.get("valve_groups", [])]
    if not (pump_config and pump_config.enabled) and any(action and action.get("action") == "opensprinkler.run" for action in preview_actions):
        return {"status": "blocked", "reason": "Osnutki opensprinkler.run so samo za pregled; lokalno krmiljenje črpalke še ni potrjeno.", "started": 0}
    base_url, token = home_assistant_config()
    if not base_url or not token:
        return {"status": "blocked", "reason": "Home Assistant ni povezan.", "started": 0}

    # Synchronize changed crop Kc first. Never water in the same pass as a Kc change.
    kc_updates = {}
    zone_counts = {}
    waiting_for_kc = False
    for row in readiness["rows"]:
        zone = row.get("zone_entity")
        if zone and row.get("mode") == "smart_irrigation":
            zone_counts[zone] = zone_counts.get(zone, 0) + 1
        if row.get("mode") == "smart_irrigation" and row.get("kc_sync_status") == "matched" and zone:
            enabled_at_value = state.get("enabled_at")
            if enabled_at_value:
                try:
                    enabled_at = datetime.fromisoformat(enabled_at_value)
                    calculated_at = datetime.fromisoformat(row.get("smart_irrigation_calculated_at") or "")
                    if calculated_at <= enabled_at:
                        waiting_for_kc = True
                        continue
                except (TypeError, ValueError):
                    waiting_for_kc = True
                    continue
            pending = state.setdefault("kc_pending", {}).get(zone)
            if pending:
                try:
                    sent_at = datetime.fromisoformat(pending["sent_at"])
                    calculated_at = datetime.fromisoformat(row.get("smart_irrigation_calculated_at") or "")
                    if calculated_at <= sent_at:
                        waiting_for_kc = True
                        continue
                except (KeyError, TypeError, ValueError):
                    waiting_for_kc = True
                    continue
                state["kc_pending"].pop(zone, None)
    for row in readiness["rows"]:
        if row.get("mode") == "smart_irrigation" and row.get("kc_sync_status") == "needs_update":
            zone = row.get("zone_entity")
            expected = row.get("kc_expected")
            if zone and expected is not None and zone_counts.get(zone) == 1:
                pending = state.setdefault("kc_pending", {}).get(zone)
                try:
                    pending_age = (local_now - datetime.fromisoformat(pending["sent_at"])).total_seconds() if pending else None
                except (KeyError, TypeError, ValueError):
                    pending_age = None
                if pending and pending.get("value") == expected and pending_age is not None and 0 <= pending_age < 6 * 3600:
                    waiting_for_kc = True
                else:
                    kc_updates[zone] = expected
    if kc_updates:
        try:
            kc_payloads = [SmartIrrigationKcPayload(entity_id=zone, new_multiplier_value=value).model_dump()
                           for zone, value in kc_updates.items()]
        except ValueError:
            return {"status": "blocked", "reason": "Neveljavna cona ali Kc; posodobitve niso poslane.", "started": 0}
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            for kc_payload in kc_payloads:
                zone, multiplier = kc_payload["entity_id"], kc_payload["new_multiplier_value"]
                response = client.post(f"{base_url}/api/services/smart_irrigation/set_multiplier",
                    headers=ha_headers(token), json=kc_payload)
                if response.status_code < 200 or response.status_code >= 300:
                    return {"status": "blocked", "reason": "Home Assistant ni sprejel posodobitve Kc.", "started": 0}
                state.setdefault("kc_pending", {})[zone] = {"value": multiplier, "sent_at": local_now.isoformat()}
                _write_automatic_state(state)
        return {"status": "kc_updated_waiting_for_recalculation", "updated_zones": len(kc_updates), "started": 0}
    if waiting_for_kc:
        return {"status": "kc_updated_waiting_for_recalculation", "updated_zones": 0, "started": 0}

    if pump_config and pump_config.enabled:
        try:
            with httpx.Client(timeout=5.0, follow_redirects=False) as client:
                return invertech.submit_one(pump_config, readiness, day_runs, lambda: _write_automatic_state(state),
                    client, base_url, ha_headers(token), datetime.now(timezone.utc))
        except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
            return {"status": "blocked", "reason": "Lokalni Invertech nadzor ali sveže meritve niso dosegljive.", "started": 0}

    actions = {}
    for row in readiness["rows"]:
        if row.get("mode") != "smart_irrigation" or not row.get("ready") or row.get("decision") != "irrigate":
            continue
        action = row.get("action")
        if action:
            actions[action["target"]["entity_id"]] = action["data"]
    for group in readiness.get("valve_groups", []):
        if group.get("status") == "draft" and group.get("action"):
            actions[group["action"]["target"]["entity_id"]] = group["action"]["data"]

    started = 0
    with httpx.Client(timeout=15.0, follow_redirects=False) as client:
        for station, action_data in actions.items():
            if station in day_runs:
                continue
            # Persist the intent before the network call. If the result is ambiguous, do not retry:
            # this avoids accidentally opening the same valve twice after a timeout or restart.
            day_runs[station] = {"day": day_key, "station": station, "status": "pending",
                                 "started_at": local_now.isoformat(), "run_seconds": action_data.get("run_seconds")}
            _write_automatic_state(state)
            payload = {"entity_id": station, **action_data}
            try:
                response = client.post(f"{base_url}/api/services/opensprinkler/run_station",
                                       headers=ha_headers(token), json=payload)
                if response.status_code < 200 or response.status_code >= 300:
                    day_runs[station]["status"] = "failed"
                    day_runs[station]["detail"] = f"Home Assistant HTTP {response.status_code}"
                else:
                    day_runs[station]["status"] = "submitted"
                    started += 1
            except httpx.RequestError:
                day_runs[station]["status"] = "uncertain"
                day_runs[station]["detail"] = "HA odgovor ni dosegljiv; preveri ventil pred ročnim ponovnim zagonom."
            day_runs[station]["finished_at"] = datetime.now(ZoneInfo("Europe/Ljubljana")).isoformat()
            _write_automatic_state(state)
    return {"status": "completed", "started": started, "considered": len(actions)}


def _record_daily_test_safely():
    from app.irrigation_hydraulics_routes import record_daily_test
    try:
        with SessionLocal() as db:
            record_daily_test(db)
    except Exception:
        logger.exception("Daily irrigation test plan failed.")


def _automatic_irrigation_tick_safely():
    _record_daily_test_safely()
    try:
        with SessionLocal() as db:
            return automatic_irrigation_tick(db)
    except Exception:
        logger.exception("Automatic irrigation pass failed.")
        return None


async def automatic_irrigation_worker(stop_event: asyncio.Event):
    heartbeat = asyncio.create_task(_invertech_heartbeat_worker(stop_event))
    try:
        await _automatic_irrigation_schedule(stop_event)
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)


async def _automatic_irrigation_schedule(stop_event: asyncio.Event):
    while not stop_event.is_set():
        await asyncio.to_thread(_automatic_irrigation_tick_safely)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5 * 60)
        except TimeoutError:
            pass


class HomeAssistantConfigInput(Input):
    url: str = Field(min_length=8, max_length=2048)
    token: SecretStr | None = None

    @model_validator(mode="after")
    def valid_url(self):
        parsed = urlparse(self.url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Vnesi veljaven http(s) URL Home Assistanta brez prijavnih podatkov, poizvedbe ali fragmenta.")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("URL Home Assistanta vsebuje neveljavna vrata.") from exc
        return self


def entity(db, model, identifier):
    stmt = select(model).where(model.id == identifier)
    if model is Bed:
        stmt = stmt.where(Bed.farm_id == FARM_ID)
    row = db.scalar(stmt)
    if row is None:
        raise HTTPException(404, "Kultura ali gredica ne obstaja.")
    return row


def profile_row(db, model, key, identifier):
    return db.scalar(select(model).where(model.farm_id == FARM_ID, getattr(model, key) == identifier))


@router.get("/profiles")
def profiles(db: Session = Depends(get_db)):
    return {"station_mappings": [{"bed_id": r.bed_id, "opensprinkler_station_entity": r.station_entity}
                                 for r in db.scalars(select(IrrigationStationMapping).where(IrrigationStationMapping.farm_id == FARM_ID))],
            "smart_mappings": [{"bed_id": r.bed_id, "smart_irrigation_entity": r.sensor_entity}
                               for r in db.scalars(select(IrrigationSmartMapping).where(IrrigationSmartMapping.farm_id == FARM_ID))],
            "crops": [{"crop_id": r.crop_id, **json.loads(r.parameters)} for r in
                      db.scalars(select(IrrigationCropProfile).where(IrrigationCropProfile.farm_id == FARM_ID))],
            "beds": [{"bed_id": r.bed_id, **BedProfile.model_validate_json(r.parameters).model_dump()} for r in
                     db.scalars(select(IrrigationBedProfile).where(IrrigationBedProfile.farm_id == FARM_ID))],
            "sensor_groups": [{"group_number": row.group_number, "name": row.name, "entity_id": row.entity_id}
                              for row in db.scalars(select(IrrigationSensorGroup).where(IrrigationSensorGroup.farm_id == FARM_ID).order_by(IrrigationSensorGroup.group_number))]}


@router.put("/sensor-groups/{group_number}")
def save_sensor_group(group_number: int, payload: SensorGroupInput, db: Session = Depends(get_db)):
    if not 1 <= group_number <= 16:
        raise HTTPException(422, "WH51 skupina mora biti med 1 in 16.")
    row = db.scalar(select(IrrigationSensorGroup).where(IrrigationSensorGroup.farm_id == FARM_ID,
                                                         IrrigationSensorGroup.group_number == group_number))
    if row is None:
        row = IrrigationSensorGroup(farm_id=FARM_ID, group_number=group_number)
        db.add(row)
    row.name, row.entity_id = payload.name, payload.entity_id
    db.commit()
    return {"group_number": group_number, **payload.model_dump()}


def save_profile(db, model, key, identifier, payload):
    row = profile_row(db, model, key, identifier)
    if row is None:
        row = model(farm_id=FARM_ID, **{key: identifier})
        db.add(row)
    row.parameters = payload.model_dump_json()
    db.commit()
    return {key: identifier, **payload.model_dump()}


@router.post("/crops/recommended")
def add_recommended_crop_profiles(db: Session = Depends(get_db)):
    """Fill only missing crop profiles; a profile entered by the user always stays."""
    from app.fao56_kc import recommended_profile
    existing = set(db.scalars(select(IrrigationCropProfile.crop_id).where(IrrigationCropProfile.farm_id == FARM_ID)))
    added, unavailable = [], []
    for crop in db.scalars(select(Crop).order_by(Crop.name)):
        if crop.id in existing:
            continue
        values = recommended_profile(crop.name)
        if values is None:
            unavailable.append(crop.name)
            continue
        db.add(IrrigationCropProfile(farm_id=FARM_ID, crop_id=crop.id,
                                     parameters=CropProfile.model_validate(values).model_dump_json()))
        added.append(crop.name)
    db.commit()
    return {"added": len(added), "kept": len(existing), "without_recommendation": unavailable,
            "message": f"Dodanih je {len(added)} izhodiščnih profilov FAO-56. Tvojih {len(existing)} profilov je ostalo nespremenjenih."
                       + (f" Brez priporočila: {', '.join(unavailable)}." if unavailable else "")}


@router.put("/crops/{crop_id}")
def save_crop(crop_id: int, payload: CropProfile, db: Session = Depends(get_db)):
    entity(db, Crop, crop_id)
    return save_profile(db, IrrigationCropProfile, "crop_id", crop_id, payload)


@router.put("/beds/{bed_id}/station")
def save_station_mapping(bed_id: int, payload: StationMappingInput, db: Session = Depends(get_db)):
    entity(db, Bed, bed_id)
    profile = profile_row(db, IrrigationBedProfile, "bed_id", bed_id)
    if profile is not None:
        parameters = json.loads(profile.parameters)
        parameters["opensprinkler_station_entity"] = payload.opensprinkler_station_entity
        profile.parameters = BedProfile.model_validate(parameters).model_dump_json()
    else:
        row = db.get(IrrigationStationMapping, bed_id)
        if row is None:
            row = IrrigationStationMapping(bed_id=bed_id, farm_id=FARM_ID)
            db.add(row)
        row.station_entity = payload.opensprinkler_station_entity
    db.commit()
    return {"bed_id": bed_id, **payload.model_dump()}


@router.put("/beds/{bed_id}/smart-irrigation")
def save_smart_mapping(bed_id: int, payload: SmartMappingInput, db: Session = Depends(get_db)):
    entity(db, Bed, bed_id)
    profile = profile_row(db, IrrigationBedProfile, "bed_id", bed_id)
    if profile is not None:
        parameters = json.loads(profile.parameters)
        parameters["smart_irrigation_entity"] = payload.smart_irrigation_entity
        profile.parameters = BedProfile.model_validate(parameters).model_dump_json()
    else:
        row = db.get(IrrigationSmartMapping, bed_id)
        if row is None:
            row = IrrigationSmartMapping(bed_id=bed_id, farm_id=FARM_ID)
            db.add(row)
        row.sensor_entity = payload.smart_irrigation_entity
    db.commit()
    return {"bed_id": bed_id, **payload.model_dump(), "automatic_execution": False}


@router.put("/beds/{bed_id}")
def save_bed(bed_id: int, payload: BedProfile, db: Session = Depends(get_db)):
    entity(db, Bed, bed_id)
    mapping = db.get(IrrigationStationMapping, bed_id)
    if mapping is not None:
        db.delete(mapping)
    smart_mapping = db.get(IrrigationSmartMapping, bed_id)
    if smart_mapping is not None:
        if "smart_irrigation_entity" not in payload.model_fields_set:
            payload.smart_irrigation_entity = smart_mapping.sensor_entity
        db.delete(smart_mapping)
    return save_profile(db, IrrigationBedProfile, "bed_id", bed_id, payload)


def bed_profiles_with_mappings(db):
    """Full profiles, plus beds that only have their Smart Irrigation zone linked."""
    result = {row.bed_id: BedProfile.model_validate_json(row.parameters) for row in
              db.scalars(select(IrrigationBedProfile).where(IrrigationBedProfile.farm_id == FARM_ID))}
    stations = {row.bed_id: row.station_entity for row in
                db.scalars(select(IrrigationStationMapping).where(IrrigationStationMapping.farm_id == FARM_ID))}
    for row in db.scalars(select(IrrigationSmartMapping).where(IrrigationSmartMapping.farm_id == FARM_ID)):
        # Soil data is not needed here: SI owns this zone's balance and duration.
        result.setdefault(row.bed_id, BedProfile.model_construct(
            mode="smart_irrigation", smart_irrigation_entity=row.sensor_entity,
            opensprinkler_station_entity=stations.get(row.bed_id)))
    hydraulics = load_hydraulics(db, FARM_ID)
    for bed_id, profile in result.items():
        flow, _ = bed_flow(hydraulics, bed_id)
        if flow is not None:
            result[bed_id] = profile.model_copy(update={"flow_l_min": flow})
    return result


def calculate(payload: DayInput, bed: Bed, cp: CropProfile | None, bp: BedProfile | None):
    # Check freshness at calculation time: a previously parsed
    # payload must not make an old observation fresh again when reused.
    if payload.weather is not None:
        try:
            payload.weather.require_fresh(datetime.now(timezone.utc))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    result = {"bed_id": bed.id, "bed": bed.name, "crop_id": payload.crop_id,
              "day": str(payload.day), "inputs": payload.model_dump(mode="json"),
              "status": "missing_data", "confidence": "low", "automatic_execution": False,
              "gross_mm": None, "litres": None, "minutes": None, "warnings": [],
              "note": "Ročna dnevna ocena za eno gredico; ni ukaz za ventil ali skupno cono. "
                      "Začetni primanjkljaj potrdi za vsak dan; shranjeni izračuni ga ne prenašajo samodejno. "
                      "Priporočeno zalivanje ni evidentirano kot izvedeno."}
    missing = [name for name, value in (("profil kulture", cp), ("profil grede", bp), ("ET₀", payload.eto_mm)) if value is None]
    if missing:
        result["warnings"].append("Manjka: " + ", ".join(missing))
        return result
    result["crop_profile"] = cp.model_dump()
    result["bed_profile"] = bp.model_dump()
    capacity = 1000 * (bp.field_capacity_pct - bp.wilting_point_pct) / 100 * cp.root_depth_m
    if payload.initial_depletion_mm > capacity:
        raise HTTPException(422, "Začetni primanjkljaj presega razpoložljivo vodo v koreninah.")
    kc = getattr(cp, "kc_" + payload.stage)
    etc = payload.eto_mm * kc
    # Fixed user-selected p, no automatic growth, capillary rise or runoff model.
    threshold = capacity * cp.depletion_fraction
    raw_balance = payload.initial_depletion_mm + etc - payload.effective_rain_mm - payload.applied_irrigation_mm * bp.efficiency_pct / 100
    deficit = min(capacity, max(0, raw_balance))
    required = deficit >= threshold
    result.update(taw_mm=round(capacity, 3), raw_mm=round(threshold, 3), kc=kc,
                  etc_mm=round(etc, 3), depletion_mm=round(deficit, 3), area_m2=bed.area_m2,
                  status="irrigate" if required else "hold", confidence="low")
    if payload.weather is None:
        result["warnings"].append("Ročni ET₀, faza rasti in začetna bilanca; profili zahtevajo lokalno preverjanje. WH52 ne predstavlja cele grede.")
    else:
        result["warnings"].append("ET₀ iz normaliziranega vhoda HA/WS90; faza rasti, začetna bilanca in efektivni dež so ročni. Izvor podatkov ni neodvisno preverjen.")
    if raw_balance > capacity:
        result["warnings"].append("Ocenjeno izsuševanje presega kapaciteto; možen vodni stres. ETc ni popravljena za stres.")
    if payload.soil_moisture_pct is not None:
        now = datetime.now(timezone.utc)
        if payload.day != date.today() or not timedelta(0) <= now - payload.sensor_observed_at <= timedelta(hours=6):
            result["status"] = "review"
            result["warnings"].append("WH52: meritev ni današnja sveža meritev (največ 6 ur) ali je v prihodnosti.")
        elif bp.sensor_dry_pct is None:
            result["status"] = "review"
            result["warnings"].append("WH52 nima umerjenih suhih in mokrih pragov.")
        elif (required and payload.soil_moisture_pct >= bp.sensor_wet_pct) or (not required and payload.soil_moisture_pct <= bp.sensor_dry_pct):
            result["status"] = "review"
            result["warnings"].append("WH52 in vodna bilanca se ne ujemata; preveri tla in začetni primanjkljaj.")
    else:
        result["warnings"].append("Brez preverjanja z WH52; izračun je samo ocena vodne bilance.")
    if bed.area_m2 <= 0:
        result["status"] = "review"
        result["warnings"].append("Površina grede ni veljavna.")
    if result["status"] == "review":
        return result
    uncapped = deficit / (bp.efficiency_pct / 100) if required else 0
    gross = min(bp.max_application_mm, uncapped)
    if uncapped > gross:
        result["warnings"].append("Količina je omejena z največjim enkratnim odmerkom; po zalivanju ponovno preveri tla.")
    litres = gross * bed.area_m2
    result.update(gross_mm=round(gross, 3), litres=round(litres, 2),
                  minutes=round(litres / bp.flow_l_min, 2) if bp.flow_l_min else None,
                  estimated_run_seconds=math.floor(litres / bp.flow_l_min * 60) if bp.flow_l_min else None,
                  remaining_depletion_mm=round(max(0, deficit - gross * bp.efficiency_pct / 100), 3))
    if bp.flow_l_min is None:
        result["warnings"].append("Pretok ni določen; časa zalivanja ni mogoče oceniti.")
    return result


def report_for(db, payload):
    bed = entity(db, Bed, payload.bed_id)
    crop = entity(db, Crop, payload.crop_id)
    cr = profile_row(db, IrrigationCropProfile, "crop_id", crop.id)
    br = profile_row(db, IrrigationBedProfile, "bed_id", bed.id)
    result = calculate(payload, bed, CropProfile.model_validate_json(cr.parameters) if cr else None,
                       BedProfile.model_validate_json(br.parameters) if br else None)
    result["crop"] = crop.name
    return result


def apply_wh51_reading(db, payload: DayInput, report: dict):
    """Use the configured group sensor as the soil reading for this bed."""
    bed_profile_row = profile_row(db, IrrigationBedProfile, "bed_id", payload.bed_id)
    if not bed_profile_row:
        return report
    bed_profile = BedProfile.model_validate_json(bed_profile_row.parameters)
    if bed_profile.mode != "soil_sensor":
        return report
    if not bed_profile.wh51_group:
        report.update(status="review", confidence="low")
        report["warnings"].append("Gredici ni dodeljena WH51 skupina.")
        return report
    group = db.scalar(select(IrrigationSensorGroup).where(
        IrrigationSensorGroup.farm_id == FARM_ID, IrrigationSensorGroup.group_number == bed_profile.wh51_group))
    if not group or not group.entity_id:
        report.update(status="review", confidence="low")
        report["warnings"].append("Izbrani WH51 skupini manjka entity ID.")
        return report
    base_url, token = home_assistant_config()
    if not base_url:
        report.update(status="review", confidence="low")
        report["warnings"].append("Home Assistant ni nastavljen; meritve WH51 ni mogoče prebrati.")
        return report
    try:
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            response = client.get(f"{base_url}/api/states/{group.entity_id}", headers=ha_headers(token))
        if response.status_code != 200:
            raise ValueError("WH51 entity ni dosegljiv.")
        data = response.json()
        value = float(data["state"])
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError("WH51 vrednost ni v območju 0–100 %.")
        if data.get("attributes", {}).get("unit_of_measurement") != "%":
            raise ValueError("WH51 entity nima enote %.")
        observed_at = datetime.fromisoformat(data["last_updated"])
        age = (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds()
        if not 0 <= age <= 6 * 3600:
            raise ValueError("WH51 meritev ni sveža (največ 6 ur).")
        report.setdefault("inputs", {})["soil_moisture_pct"] = value
        report["inputs"]["sensor_observed_at"] = observed_at.isoformat()
        report["wh51"] = {"group_number": group.group_number, "group_name": group.name,
                          "entity_id": group.entity_id, "value_pct": value,
                          "observed_at": observed_at.isoformat(), "age_seconds": round(age)}
        if bed_profile.sensor_dry_pct is None or bed_profile.sensor_wet_pct is None:
            report.update(status="review", confidence="low")
            report["warnings"].append("WH51 pragova suho/mokro še nisi umeril za to gredico.")
        else:
            should_irrigate = report.get("status") == "irrigate"
            if (should_irrigate and value >= bed_profile.sensor_wet_pct) or (not should_irrigate and value <= bed_profile.sensor_dry_pct):
                report.update(status="review", confidence="low")
                report["warnings"].append("WH51 in vodna bilanca se ne ujemata; preveri stanje grede.")
            else:
                report["warnings"].append("Bilanca preverjena s skupno meritvijo WH51; senzor predstavlja več gredic v skupini.")
    except (httpx.RequestError, ValueError, KeyError, TypeError) as exc:
        report.update(status="review", confidence="low")
        report["warnings"].append(f"Meritve WH51 ni mogoče varno uporabiti: {exc}")
    return report


@router.post("/sequence-preview")
def sequence_preview(payload: SequencePreviewInput, db: Session = Depends(get_db)):
    """Simulate caller-supplied dwell times using stored, farm-scoped mappings."""
    bed_ids = [run.bed_id for run in payload.runs]
    if len(bed_ids) != len(set(bed_ids)):
        raise HTTPException(422, "Gredica se lahko v predogledu pojavi samo enkrat.")
    rows = db.execute(select(Bed.id, IrrigationValveZone).join(
        IrrigationValveBed, IrrigationValveBed.bed_id == Bed.id).join(
        IrrigationValveZone, IrrigationValveZone.id == IrrigationValveBed.zone_id).where(
        Bed.farm_id == FARM_ID, IrrigationValveZone.farm_id == FARM_ID,
        Bed.id.in_(bed_ids))).all()
    zones = {bed_id: zone for bed_id, zone in rows}
    if len(zones) != len(bed_ids):
        raise HTTPException(409, "Vsaka izbrana gredica mora imeti ventil na tej kmetiji.")
    zone_ids = [zone.id for zone in zones.values()]
    shared = db.scalar(select(IrrigationValveBed.zone_id).where(
        IrrigationValveBed.zone_id.in_(zone_ids)).group_by(
        IrrigationValveBed.zone_id).having(func.count(IrrigationValveBed.id) != 1).limit(1))
    if shared is not None:
        raise HTTPException(409, "Predogled zahteva eno gredico na ventil; skupni ventili niso podprti.")
    runs = [ValveRun(run.bed_id, zones[run.bed_id].controller_id,
                    zones[run.bed_id].station_number, run.run_seconds) for run in payload.runs]
    try:
        events = preview_sequence(runs)
    except ValueError as exc:
        raise HTTPException(409, "Shranjena preslikava ventilov ni veljavna za predogled.") from exc
    return {"simulation_only": True, "automatic_execution": False,
            "safety_audit": audit_sequence(events),
            "runs": [{**asdict(run), "valve_enabled": zones[run.bed_id].enabled} for run in runs],
            "events": [asdict(event) for event in events],
            "total_seconds": events[-1].at_seconds if events else 0,
            "note": "Simulacija z ročno podanimi časi; ni odobritev zalivanja. "
                    "Podana trajanja ne vključujejo dodatnega prekrivanja in zakasnitve zapiranja. "
                    "Predpostavlja izključeno črpalko in zaprte ventile; strojna oprema ni preverjena."}


@router.post("/calculate")
def preview(payload: DayInput, db: Session = Depends(get_db)):
    return apply_wh51_reading(db, payload, report_for(db, payload))


@router.put("/daily")
def save_daily(payload: DayInput, db: Session = Depends(get_db)):
    report = apply_wh51_reading(db, payload, report_for(db, payload))
    active_ids = list(db.scalars(select(Planting.id).where(
        Planting.farm_id == FARM_ID, Planting.bed_id == payload.bed_id,
        Planting.status == "active").limit(2)))
    report["active_planting_id"] = active_ids[0] if len(active_ids) == 1 else None
    row = db.scalar(select(IrrigationDailyReport).where(IrrigationDailyReport.farm_id == FARM_ID,
                    IrrigationDailyReport.bed_id == payload.bed_id, IrrigationDailyReport.day == payload.day))
    if row is None:
        row = IrrigationDailyReport(farm_id=FARM_ID, bed_id=payload.bed_id, day=payload.day)
        db.add(row)
    report["calculated_at"] = datetime.now(timezone.utc).isoformat()
    row.report = json.dumps(report, ensure_ascii=False, allow_nan=False)
    db.commit()
    return report


@router.get("/daily")
def daily(day: date, db: Session = Depends(get_db)):
    return {"day": str(day), "automatic_execution": False, "rows": [json.loads(r.report) for r in
            db.scalars(select(IrrigationDailyReport).where(IrrigationDailyReport.farm_id == FARM_ID,
                        IrrigationDailyReport.day == day).order_by(IrrigationDailyReport.bed_id))]}


@router.get("/water-ledger")
def water_ledger(bed_id: int, through: date, db: Session = Depends(get_db)):
    entity(db, Bed, bed_id)
    entries = db.scalars(select(IrrigationWaterLedger).where(
        IrrigationWaterLedger.farm_id == FARM_ID, IrrigationWaterLedger.bed_id == bed_id,
        IrrigationWaterLedger.day <= through).order_by(IrrigationWaterLedger.day.desc()).limit(30))
    rows = [{"day": str(row.day), "opening_depletion_mm": row.opening_depletion_mm,
             "etc_mm": row.etc_mm, "effective_rain_mm": row.effective_rain_mm,
             "applied_irrigation_mm": row.applied_irrigation_mm,
             "closing_depletion_mm": row.closing_depletion_mm, "source": row.source}
            for row in entries]
    return {"bed_id": bed_id, "through": str(through), "rows": list(reversed(rows))}


@router.put("/water-ledger")
def save_water_ledger(payload: WaterLedgerInput, db: Session = Depends(get_db)):
    entity(db, Bed, payload.bed_id)
    previous = db.scalar(select(IrrigationWaterLedger).where(
        IrrigationWaterLedger.farm_id == FARM_ID, IrrigationWaterLedger.bed_id == payload.bed_id,
        IrrigationWaterLedger.day < payload.day).order_by(IrrigationWaterLedger.day.desc()).limit(1))
    existing = db.scalar(select(IrrigationWaterLedger).where(
        IrrigationWaterLedger.farm_id == FARM_ID, IrrigationWaterLedger.bed_id == payload.bed_id,
        IrrigationWaterLedger.day == payload.day))
    if previous and payload.opening_depletion_mm != previous.closing_depletion_mm:
        raise HTTPException(409, "Začetni primanjkljaj se ne ujema s končnim stanjem zadnjega shranjenega dne.")
    if existing and db.scalar(select(IrrigationWaterLedger.id).where(
        IrrigationWaterLedger.farm_id == FARM_ID, IrrigationWaterLedger.bed_id == payload.bed_id,
        IrrigationWaterLedger.day > payload.day).limit(1)):
        raise HTTPException(409, "Popravek starejšega dne bi spremenil poznejšo bilanco; najprej popravi naslednje dni po vrsti.")
    current_report = db.scalar(select(IrrigationDailyReport).where(
        IrrigationDailyReport.farm_id == FARM_ID, IrrigationDailyReport.bed_id == payload.bed_id,
        IrrigationDailyReport.day == payload.day))
    if not current_report:
        raise HTTPException(409, "Najprej izračunaj in shrani dnevno bilanco za to gredico.")
    report = json.loads(current_report.report)
    if report.get("etc_mm") is None:
        raise HTTPException(409, "Dnevni izračun nima ETc.")
    if not math.isclose(payload.etc_mm, float(report["etc_mm"]), rel_tol=0, abs_tol=0.001):
        raise HTTPException(409, "ETc se ne ujema s shranjenim dnevnim izračunom; ponovno izračunaj dan.")
    profile = profile_row(db, IrrigationBedProfile, "bed_id", payload.bed_id)
    if not profile:
        raise HTTPException(409, "Manjka profil grede.")
    bed_profile = BedProfile.model_validate_json(profile.parameters)
    raw_closing = payload.opening_depletion_mm + float(report["etc_mm"]) - payload.effective_rain_mm - payload.applied_irrigation_mm * bed_profile.efficiency_pct / 100
    capacity = report.get("taw_mm")
    if capacity is None:
        raise HTTPException(409, "Dnevni izračun nima veljavne kapacitete korenin.")
    closing = round(min(capacity, max(0, raw_closing)), 3)
    row = existing or IrrigationWaterLedger(farm_id=FARM_ID, bed_id=payload.bed_id, day=payload.day)
    row.opening_depletion_mm = payload.opening_depletion_mm
    row.etc_mm = payload.etc_mm
    row.effective_rain_mm = payload.effective_rain_mm
    row.applied_irrigation_mm = payload.applied_irrigation_mm
    row.closing_depletion_mm = closing
    row.source = payload.source
    db.add(row)
    db.commit()
    return {"bed_id": payload.bed_id, "day": str(payload.day),
            "opening_depletion_mm": payload.opening_depletion_mm, "closing_depletion_mm": closing,
            "capacity_mm": capacity, "saved": True,
            "warning": "To potrdiš samo po preverbi dejanskega dežja in izvedenega zalivanja."}


def planting_growth_stage(planting, day: date):
    """Estimate crop coefficient stage from this planting’s recorded growth cycle."""
    harvest_target = planting.predicted_harvest_start or planting.expected_harvest_date
    cycle_days = (harvest_target - planting.sowing_date).days
    if cycle_days <= 0:
        return None, None, None
    elapsed_days = (day - planting.sowing_date).days
    progress = max(0.0, min(1.0, elapsed_days / cycle_days))
    stage = "initial" if progress < 0.2 else "mid" if progress < 0.8 else "late"
    source = "predicted_harvest_start" if planting.predicted_harvest_start else "expected_harvest_date"
    return stage, round(progress * 100, 1), source

@router.get("/daily-sequence-preview")
def daily_sequence_preview(day: date, db: Session = Depends(get_db)):
    """Build an all-or-nothing advisory sequence from GrowMaster water balances."""
    from zoneinfo import ZoneInfo
    now = datetime.now(timezone.utc)
    if day != now.astimezone(ZoneInfo("Europe/Ljubljana")).date():
        raise HTTPException(422, "Dnevni predogled je na voljo samo za današnji dan.")
    active = db.execute(select(Bed, Planting).join(Planting, Planting.bed_id == Bed.id).where(
        Bed.farm_id == FARM_ID, Planting.farm_id == FARM_ID, Planting.status == "active"
    ).order_by(Bed.id, Planting.id)).all()
    plantings = {}
    for bed, planting in active:
        plantings.setdefault(bed.id, []).append((bed, planting))
    reports = {row.bed_id: row for row in db.scalars(select(IrrigationDailyReport).where(
        IrrigationDailyReport.farm_id == FARM_ID, IrrigationDailyReport.day == day))}
    rows, candidates = [], []
    for bed_id, entries in plantings.items():
        bed, planting = entries[0]
        item = {"bed_id": bed_id, "bed": bed.name, "status": "blocked", "reasons": []}
        rows.append(item)
        try:
            if len(entries) != 1 or planting.sowing_date > day:
                raise HTTPException(409, "Gredica nima ene nedvoumne aktivne zasaditve.")
            if bed_id not in reports:
                raise HTTPException(409, "Manjka shranjena dnevna bilanca.")
            saved = json.loads(reports[bed_id].report)
            if not isinstance(saved, dict):
                raise ValueError("Invalid report")
            if saved.get("active_planting_id") != planting.id:
                raise HTTPException(409, "Bilanca ne pripada trenutni zasaditvi; ponovno shrani dan.")
            stamp = datetime.fromisoformat(saved["calculated_at"])
            if stamp.utcoffset() is None or not timedelta(0) <= now - stamp <= timedelta(hours=6):
                raise HTTPException(409, "Dnevna bilanca ni sveža (največ 6 ur).")
            payload = DayInput.model_validate(saved["inputs"])
            if payload.bed_id != bed_id or payload.day != day or payload.crop_id != planting.crop_id:
                raise HTTPException(409, "Bilanca se ne ujema z gredico, dnevom ali aktivno kulturo.")
            stage, _, _ = planting_growth_stage(planting, day)
            if stage is None or payload.stage != stage:
                raise HTTPException(409, "Faza kulture se je spremenila; ponovno shrani dnevno bilanco.")
            if payload.weather is None:
                raise HTTPException(409, "Manjka preverljiv vremenski vhod ET0/WS90.")
            payload.weather.require_fresh(now)
            current = report_for(db, payload)
            bp = BedProfile.model_validate(current.get("bed_profile", {}))
            cp = CropProfile.model_validate(current.get("crop_profile", {}))
            if (bp != BedProfile.model_validate(saved.get("bed_profile", {}))
                    or cp != CropProfile.model_validate(saved.get("crop_profile", {}))
                    or current["area_m2"] != saved.get("area_m2")):
                raise HTTPException(409, "Profil ali površina se je spremenila; ponovno shrani dnevno bilanco.")
            if bp.mode == "soil_sensor":
                raise HTTPException(409, "Dnevno zaporedje še ne podpira preverjanja načina s senzorjem tal.")
            if saved.get("status") != current["status"] or current["status"] not in {"hold", "irrigate"}:
                raise HTTPException(409, "Bilanca zahteva ponoven pregled.")
            item.update(status=current["status"], crop_id=planting.crop_id, stage=stage,
                        gross_mm=current["gross_mm"], requested_litres=current["litres"])
            if current["status"] == "irrigate":
                if bp.flow_l_min is None:
                    raise HTTPException(409, "Manjka ocenjeni pretok kapljačev.")
                # Calculated from unrounded demand, not display litres/minutes.
                powered_seconds = current["estimated_run_seconds"]
                candidates.append((item, bp, powered_seconds))
        except HTTPException as exc:
            item.update(status="blocked", reasons=[exc.detail])
        except (ValueError, KeyError, TypeError, OverflowError):
            item.update(status="blocked", reasons=["Bilanca, profil ali vremenski podatki niso veljavni oziroma sveži."])
    runs = []
    for index, (item, bp, powered_seconds) in enumerate(candidates):
        overlap = DELAY_SECONDS * ((index > 0) + (index < len(candidates) - 1))
        dwell = powered_seconds - overlap
        if dwell < 1 or dwell + 2 * DELAY_SECONDS > bp.max_run_seconds or dwell > 86400:
            item.update(status="blocked", reasons=["Odmerek ne dopušča prekrivanja ali čas odprtega ventila presega omejitev."])
        else:
            runs.append(SequenceRunInput(bed_id=item["bed_id"], run_seconds=dwell))
            item.update(run_seconds=dwell, pump_active_seconds=powered_seconds,
                        valve_open_seconds=dwell + 2 * DELAY_SECONDS,
                        estimated_litres=round(powered_seconds * bp.flow_l_min / 60, 3))
    result = {"day": str(day), "status": "blocked", "simulation_only": True,
              "automatic_execution": False, "requires_manual_review": True,
              "rows": rows, "reasons": [], "runs": [], "events": [], "total_seconds": 0,
              "note": "GrowMasterjev dnevni osnutek, brez ukazov strojni opremi. Količine so ocenjene; "
                      "prekrivanje je vključeno, voda med ustavljanjem črpalke pa ni izmerjena. "
                      "Predogled ni evidenca izvedbe in ne preprečuje ponovnega zalivanja."}
    if any(row["status"] == "blocked" for row in rows):
        return result
    try:
        sequence = sequence_preview(SequencePreviewInput(runs=runs), db)
    except (HTTPException, ValueError) as exc:
        result["reasons"] = [exc.detail if isinstance(exc, HTTPException) else "Preveč gredic za dnevno zaporedje."]
        return result
    result.update(status="draft" if runs else "no_irrigation", runs=sequence["runs"],
                  events=sequence["events"], total_seconds=sequence["total_seconds"])
    return result


@router.get("/daily-readiness")
def daily_readiness(day: date, db: Session = Depends(get_db)):
    """Summarize every active bed and identify missing data before any HA write."""
    beds = list(db.scalars(select(Bed).where(Bed.farm_id == FARM_ID).order_by(Bed.name)))
    crop_profiles = {row.crop_id: CropProfile.model_validate_json(row.parameters) for row in
                     db.scalars(select(IrrigationCropProfile).where(IrrigationCropProfile.farm_id == FARM_ID))}
    bed_profiles = bed_profiles_with_mappings(db)
    station_beds = {}
    for bed_id, bed_profile in bed_profiles.items():
        if bed_profile.opensprinkler_station_entity:
            station_beds.setdefault(bed_profile.opensprinkler_station_entity, []).append((bed_id, bed_profile))
    sensor_groups = {row.group_number: row for row in db.scalars(select(IrrigationSensorGroup).where(IrrigationSensorGroup.farm_id == FARM_ID))}
    used_groups = {profile.wh51_group for profile in bed_profiles.values()
                   if profile.mode == "soil_sensor" and profile.wh51_group is not None}
    reports = {row.bed_id: json.loads(row.report) for row in db.scalars(
        select(IrrigationDailyReport).where(IrrigationDailyReport.farm_id == FARM_ID, IrrigationDailyReport.day == day))}
    rows = []
    active = db.scalars(select(Planting).where(Planting.farm_id == FARM_ID, Planting.status == "active")
                        .order_by(Planting.created_at.desc())).all()
    latest_by_bed = {}
    for planting in active:
        latest_by_bed.setdefault(planting.bed_id, planting)
    ha_state_cache = {}
    zone_sizes = {}
    for bed_profile in bed_profiles.values():
        if bed_profile.smart_irrigation_entity:
            zone_sizes[bed_profile.smart_irrigation_entity] = zone_sizes.get(bed_profile.smart_irrigation_entity, 0) + 1
    shared_kc = {}
    if any(size > 1 for size in zone_sizes.values()):
        shared_kc = {row["bed_id"]: row["multiplier"] for row in smart_irrigation_preview(day, db)["rows"]
                     if row["status"] == "draft"
                     and zone_sizes.get(row["action"]["target"]["entity_id"], 0) > 1}
    for bed in beds:
        planting = latest_by_bed.get(bed.id)
        if planting is None:
            continue
        profile = bed_profiles.get(bed.id)
        report = reports.get(bed.id)
        reasons = []
        if planting.crop_id not in crop_profiles:
            reasons.append("Manjka profil trenutne kulture.")
        if profile is None:
            reasons.append("Manjka profil grede.")
        if profile and profile.mode == "smart_irrigation" and not profile.smart_irrigation_entity:
            reasons.append("Manjka Smart Irrigation cona.")
        if profile and profile.mode == "smart_irrigation" and profile.smart_irrigation_entity:
            other_beds = [other_id for other_id, other in bed_profiles.items()
                          if other_id != bed.id and other.mode == "smart_irrigation"
                          and other.smart_irrigation_entity == profile.smart_irrigation_entity]
            if other_beds and planting.crop_id in crop_profiles and bed.id not in shared_kc:
                reasons.append("Ista Smart Irrigation cona je dodeljena več gredicam, vendar skupnega Kc zanje ni mogoče določiti.")
            if other_beds and automatic_executor(_read_automatic_state()) == "growmaster":
                reasons.append("GrowMaster skupne Smart Irrigation cone ne zaliva sam; za izvedbo izberi Home Assistant.")
        if profile and profile.mode == "soil_sensor" and not profile.irrigation_zone:
            reasons.append("Izbran je način s senzorjem vlage, vendar namakalna cona ni nastavljena.")
        sensor_group = sensor_groups.get(profile.wh51_group) if profile and profile.wh51_group else None
        if profile and profile.mode == "soil_sensor" and not profile.wh51_group:
            reasons.append("Gredici še ni ročno dodeljena WH51 skupina.")
        if profile and profile.mode == "soil_sensor" and profile.wh51_group and (not sensor_group or not sensor_group.entity_id):
            reasons.append("Izbrani WH51 skupini manjka Home Assistant entity ID.")
        if profile and profile.mode == "soil_sensor" and not profile.smart_irrigation_entity:
            reasons.append("Za način s senzorjem vlage še vedno manjka Smart Irrigation cona za upravljanje urnika.")
        if report is None:
            if profile is None or profile.mode != "smart_irrigation" or not profile.smart_irrigation_entity:
                reasons.append("Za izbrani dan še ni shranjenega izračuna.")
            report_status = "missing_data"
            calculated_at = None
        else:
            report_status = report.get("status", "missing_data")
            calculated_at = report.get("calculated_at")
            if report_status in {"review", "missing_data"}:
                reasons.append("Dnevni izračun zahteva podatke ali pregled.")
            try:
                stamp = datetime.fromisoformat(calculated_at)
                if day != date.today() or stamp.utcoffset() is None or not timedelta(0) <= datetime.now(timezone.utc) - stamp <= timedelta(hours=6):
                    reasons.append("Dnevni izračun ni današnji ali je starejši od šestih ur.")
            except (TypeError, ValueError):
                reasons.append("Čas dnevnega izračuna manjka ali ni veljaven.")
            if report.get("crop_id") != planting.crop_id:
                reasons.append("Izračun ne ustreza trenutni aktivni kulturi na gredici.")
        if profile and profile.mode == "soil_sensor" and sensor_group and sensor_group.entity_id:
            sensor_state = None
            base_url, token = home_assistant_config()
            if not base_url:
                reasons.append("Povezava Home Assistant ni nastavljena za preverjanje senzorja vlage.")
            else:
                try:
                    if sensor_group.entity_id not in ha_state_cache:
                        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
                            sensor_response = client.get(f"{base_url}/api/states/{sensor_group.entity_id}", headers=ha_headers(token))
                        ha_state_cache[sensor_group.entity_id] = (sensor_response.status_code, sensor_response.json() if sensor_response.status_code == 200 else None)
                    sensor_status, sensor_data = ha_state_cache[sensor_group.entity_id]
                    if sensor_status == 200:
                        sensor_state = sensor_data.get("state")
                        sensor_time = datetime.fromisoformat(sensor_data["last_updated"])
                        if sensor_state in {None, "unknown", "unavailable"} or not 0 <= (datetime.now(timezone.utc) - sensor_time.astimezone(timezone.utc)).total_seconds() <= 6 * 3600:
                            reasons.append("Senzor vlage je nedosegljiv ali starejši od šestih ur.")
                        elif sensor_data.get("attributes", {}).get("unit_of_measurement") != "%":
                            reasons.append("WH51 entity nima pričakovane enote %.")
                        elif profile.sensor_dry_pct is None or profile.sensor_wet_pct is None:
                            reasons.append("Za to gredico nista umerjena suhi in mokri prag WH51.")
                        elif report:
                            try:
                                moisture = float(sensor_state)
                                expected_irrigation = report.get("status") == "irrigate"
                                disagreement = ((expected_irrigation and moisture >= profile.sensor_wet_pct) or
                                                (not expected_irrigation and moisture <= profile.sensor_dry_pct))
                                if disagreement:
                                    reasons.append("Sveži WH51 in shranjena vodna bilanca se ne ujemata.")
                            except (TypeError, ValueError):
                                reasons.append("WH51 stanje ni številski odstotek vlage.")
                    else:
                        reasons.append("Senzor vlage ni bil najden ali HA ni vrnil meritve.")
                except (httpx.RequestError, ValueError, KeyError, TypeError):
                    reasons.append("Senzor vlage trenutno ni preverljiv prek Home Assistanta.")
            if report and report.get("inputs", {}).get("soil_moisture_pct") is None:
                reasons.append("Dnevni izračun v načinu s senzorjem nima shranjene meritve vlage.")
        smart_irrigation_seconds = None
        smart_irrigation_multiplier_current = None
        si_calculated_at = None
        smart_action = None
        if profile and profile.mode == "smart_irrigation" and profile.smart_irrigation_entity:
            base_url, token = home_assistant_config()
            if not base_url:
                reasons.append("Home Assistant ni nastavljen za branje trajanja Smart Irrigation cone.")
            else:
                try:
                    if profile.smart_irrigation_entity not in ha_state_cache:
                        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
                            si_response = client.get(f"{base_url}/api/states/{profile.smart_irrigation_entity}", headers=ha_headers(token))
                        ha_state_cache[profile.smart_irrigation_entity] = (si_response.status_code, si_response.json() if si_response.status_code == 200 else None)
                    si_status, si_data = ha_state_cache[profile.smart_irrigation_entity]
                    if si_status != 200:
                        reasons.append("Smart Irrigation entity ni dosegljiv v Home Assistantu.")
                    else:
                        smart_irrigation_seconds = float(si_data.get("state"))
                        raw_multiplier = si_data.get("attributes", {}).get("multiplier")
                        if raw_multiplier is not None:
                            smart_irrigation_multiplier_current = float(raw_multiplier)
                            if not math.isfinite(smart_irrigation_multiplier_current) or not 0 <= smart_irrigation_multiplier_current <= 2:
                                raise ValueError("Smart Irrigation Kc ni veljaven.")
                        si_updated = smart_irrigation_calculated_at(si_data)
                        si_calculated_at = si_updated.isoformat()
                        if not math.isfinite(smart_irrigation_seconds) or smart_irrigation_seconds < 0:
                            raise ValueError("Trajanje ni veljavno nenegativno število.")
                        if si_data.get("attributes", {}).get("unit_of_measurement") not in {"s", "seconds"}:
                            raise ValueError("Smart Irrigation trajanje ni v sekundah.")
                        if not smart_irrigation_is_fresh(si_updated, datetime.now(timezone.utc)):
                            reasons.append("Smart Irrigation izračun ni današnji in je starejši od šestih ur.")
                except (httpx.RequestError, ValueError, KeyError, TypeError):
                    smart_irrigation_seconds = None
                    reasons.append("Trajanja Smart Irrigation ni mogoče varno prebrati.")
        # The valve belongs permanently to the bed. A crop change affects its
        # water calculation, never the bed-to-valve mapping.
        if profile and profile.mode == "smart_irrigation" and smart_irrigation_seconds is not None and smart_irrigation_seconds > 0:
            station = profile.opensprinkler_station_entity
            if not station:
                reasons.append("Zalivanje je priporočeno, vendar gredica nima povezane OpenSprinkler postaje.")
            elif len(station_beds.get(station, [])) > 1 and (profile.valve_mode != "shared" or any(peer.valve_mode != "shared" for _, peer in station_beds[station])):
                reasons.append("Isti ventil je na več gredicah označen kot individualen; izberi skupni ventil za vse te gredice.")
            elif smart_irrigation_seconds > profile.max_run_seconds:
                reasons.append("Smart Irrigation trajanje presega omejitev postaje.")
            else:
                smart_action = {"action": "opensprinkler.run", "data": {"entity_id": station, "run_seconds": math.ceil(smart_irrigation_seconds)}}
        elif profile and profile.mode == "soil_sensor" and report and report_status == "irrigate":
            station = profile.opensprinkler_station_entity
            if not station:
                reasons.append("Zalivanje je priporočeno, vendar gredica nima povezane OpenSprinkler postaje.")
            elif len(station_beds.get(station, [])) > 1 and (profile.valve_mode != "shared" or any(peer.valve_mode != "shared" for _, peer in station_beds[station])):
                reasons.append("Isti ventil je na več gredicah označen kot individualen; izberi skupni ventil za vse te gredice.")
            elif profile.flow_l_min is None:
                reasons.append("Manjka izmerjeni pretok te gredice za izračun trajanja ventila.")
            else:
                litres = report.get("litres")
                if litres is None or not math.isfinite(float(litres)) or float(litres) <= 0:
                    reasons.append("Izračun ne vsebuje veljavnega pozitivnega odmerka vode.")
                else:
                    run_seconds = math.ceil(float(litres) / profile.flow_l_min * 60)
                    if run_seconds > profile.max_run_seconds:
                        reasons.append("Izračunano trajanje presega omejitev ventila.")
                    else:
                        smart_action = {"action": "opensprinkler.run", "data": {"entity_id": station, "run_seconds": run_seconds}}
        if reasons:
            smart_action = None
        smart_irrigation_litres = (
            round(profile.flow_l_min * smart_irrigation_seconds / 60, 2)
            if profile and profile.flow_l_min is not None and smart_irrigation_seconds is not None
            else None
        )
        days_after_sowing = (day - planting.sowing_date).days
        suggested_stage, stage_progress_pct, stage_source = planting_growth_stage(planting, day)
        if suggested_stage is None:
            reasons.append("Datum setve in napoved pobiranja ne določata veljavnega rastnega cikla.")
        crop_profile = crop_profiles.get(planting.crop_id)
        kc_expected = getattr(crop_profile, "kc_" + suggested_stage) if crop_profile and suggested_stage else None
        kc_expected = shared_kc.get(bed.id, kc_expected)
        kc_sync_status = "not_applicable"
        if profile and profile.mode == "smart_irrigation":
            if kc_expected is None or smart_irrigation_multiplier_current is None:
                kc_sync_status = "unknown"
                reasons.append("Usklajenosti Kc ni mogoče preveriti; manjka profil Kc ali atribut multiplier v Smart Irrigation.")
            elif math.isclose(smart_irrigation_multiplier_current, kc_expected, rel_tol=0, abs_tol=0.001):
                kc_sync_status = "matched"
            else:
                kc_sync_status = "needs_update"
                reasons.append(f"Kc v Smart Irrigation je {smart_irrigation_multiplier_current:g}, za aktivno kulturo in fazo pa GrowMaster izračuna {kc_expected:g}; posodobi Kc in počakaj na nov izračun cone.")
                smart_action = None
        row_data = {"bed_id": bed.id, "bed": bed.name, "area_m2": bed.area_m2,
                     "crop_id": planting.crop_id, "crop": planting.crop.name,
                     "variety": planting.variety.name if planting.variety else None,
                     "sowing_date": str(planting.sowing_date), "days_after_sowing": days_after_sowing,
                     "suggested_stage": suggested_stage, "stage_progress_pct": stage_progress_pct,
                     "stage_source": stage_source, "stage_requires_confirmation": False,
                     "planting_id": planting.id, "zone_entity": profile.smart_irrigation_entity if profile else None,
                     "mode": profile.mode if profile else None,
                     "wh51_group": profile.wh51_group if profile else None,
                     "wh51_group_name": sensor_group.name if sensor_group else None,
                     "sensor_group_beds": sum(1 for other in bed_profiles.values() if other.mode == "soil_sensor" and other.wh51_group == (profile.wh51_group if profile else None)) if profile and profile.wh51_group else 0,
                     "smart_irrigation_seconds": smart_irrigation_seconds,
                     "smart_irrigation_multiplier": smart_irrigation_multiplier_current,
                     "smart_irrigation_calculated_at": si_calculated_at,
                     "kc_expected": kc_expected, "kc_sync_status": kc_sync_status,
                     "estimated_litres": smart_irrigation_litres,
                     "action": smart_action,
                     "decision": (("irrigate" if report_status == "irrigate" else "hold" if report_status == "hold" else "review")
                                  if profile and profile.mode == "soil_sensor" else
                                  "review" if kc_sync_status in {"needs_update", "unknown"} else
                                  "irrigate" if smart_irrigation_seconds and smart_irrigation_seconds > 0 else
                                  "hold" if smart_irrigation_seconds == 0 else "review"),
                     "irrigation_zone": profile.irrigation_zone if profile else None,
                     "report_status": report_status, "calculated_at": calculated_at,
                     "ready": not reasons, "reasons": reasons}
        if profile and profile.opensprinkler_station_entity and profile.valve_mode == "shared" and len(station_beds.get(profile.opensprinkler_station_entity, [])) > 1:
            row_data["_shared_candidate"] = smart_action
        rows.append(row_data)
    valve_groups = []
    for station, members in station_beds.items():
        if len(members) < 2 or not all(member.valve_mode == "shared" for _, member in members):
            continue
        bed_ids = sorted(member_id for member_id, _ in members)
        group_rows = [row for row in rows if row["bed_id"] in bed_ids]
        reasons = []
        if len(group_rows) != len(bed_ids):
            reasons.append("Vse gredice, priključene na skupni ventil, morajo imeti aktivno zasaditev.")
        if any(not row["ready"] or row["decision"] != "irrigate" or not row.get("_shared_candidate") for row in group_rows):
            reasons.append("Vsaka gredica na skupnem ventilu mora imeti svež izračun, ki priporoča zalivanje.")
        safe_limits = []
        group_flows = []
        for member_id, member in members:
            report = reports.get(member_id)
            bed = next((item for item in beds if item.id == member_id), None)
            if report is None or bed is None or member.flow_l_min is None:
                reasons.append("Za vsako gredico skupine sta potrebna današnji izračun in izmerjeni pretok.")
                continue
            depletion = report.get("depletion_mm")
            if depletion is None or not math.isfinite(float(depletion)):
                reasons.append("Vodna bilanca skupne gredice nima veljavnega primanjkljaja.")
                continue
            # Bound the shared run by the least water any member can safely accept.
            safe_depth = min(member.max_application_mm, float(depletion) / (member.efficiency_pct / 100))
            safe_limits.append(min(member.max_run_seconds, math.floor(safe_depth * bed.area_m2 / member.flow_l_min * 60)))
            group_flows.append((member_id, member.flow_l_min))
        requested = [row["_shared_candidate"]["data"]["run_seconds"] for row in group_rows if row.get("_shared_candidate")]
        run_seconds = max(requested) if requested else 0
        if safe_limits and run_seconds > min(safe_limits):
            reasons.append("Skupni čas bi presegel varen odmerek vsaj za eno gredico.")
        action = None
        if not reasons and run_seconds > 0:
            action = {"action": "opensprinkler.run", "data": {"entity_id": station, "run_seconds": run_seconds}}
        bed_water_estimates = ([{"bed_id": member_id, "litres": round(flow_l_min * run_seconds / 60, 1)}
                                for member_id, flow_l_min in group_flows] if action else [])
        estimated_litres = round(sum(item["litres"] for item in bed_water_estimates), 1) if action else None
        for row in group_rows:
            row.pop("_shared_candidate", None)
            row["action"] = None
            if reasons:
                row["ready"] = False
                row["reasons"].extend(reason for reason in reasons if reason not in row["reasons"])
        valve_groups.append({"station": station, "bed_ids": bed_ids, "status": "draft" if action else "blocked",
                             "action": action, "run_seconds": run_seconds if action else None,
                             "estimated_litres": estimated_litres, "bed_water_estimates": bed_water_estimates,
                             "reasons": reasons})
    for row in rows:
        row.pop("_shared_candidate", None)
    return {"day": str(day), "active_beds": len(rows), "ready_beds": sum(row["ready"] for row in rows),
            "needs_attention": sum(not row["ready"] for row in rows), "automatic_execution": False,
            "rows": rows, "valve_groups": valve_groups,
            "note": "Pregled vseh aktivnih gredic. Ne izračuna ET₀, ne pošlje podatkov v Home Assistant in ne zažene ventilov."}


@router.get("/opensprinkler")
def opensprinkler_preview(day: date, db: Session = Depends(get_db)):
    """Produce manual HA action drafts; never call HA or mark watering as executed."""
    now = datetime.now(timezone.utc)
    mappings = {}
    for row in db.scalars(select(IrrigationBedProfile).where(IrrigationBedProfile.farm_id == FARM_ID)):
        bp = BedProfile.model_validate_json(row.parameters)
        if bp.opensprinkler_station_entity:
            mappings.setdefault(bp.opensprinkler_station_entity, []).append(row.bed_id)
    rows = []
    for row in db.scalars(select(IrrigationDailyReport).where(IrrigationDailyReport.farm_id == FARM_ID,
                          IrrigationDailyReport.day == day).order_by(IrrigationDailyReport.bed_id)):
        saved = json.loads(row.report)
        item = {"bed_id": row.bed_id, "bed": saved.get("bed"), "status": "blocked",
                "reasons": [], "action": None, "yaml": None}
        reasons = item["reasons"]
        if day != date.today():
            reasons.append("Akcija je lahko pripravljena samo za današnji dan.")
        try:
            stamp = datetime.fromisoformat(saved["calculated_at"])
            if stamp.utcoffset() is None or not timedelta(0) <= now - stamp <= timedelta(hours=6):
                reasons.append("Dnevni izračun ni svež (največ 6 ur) ali ima neveljaven čas.")
            payload = DayInput.model_validate(saved["inputs"])
            if payload.bed_id != row.bed_id or payload.day != row.day:
                raise ValueError("Posnetek se ne ujema z dnevnim zapisom.")
            current = report_for(db, payload)
            bp = BedProfile.model_validate(current.get("bed_profile", {}))
            old_bp = BedProfile.model_validate(saved.get("bed_profile", {}))
            cp = CropProfile.model_validate(current.get("crop_profile", {}))
            old_cp = CropProfile.model_validate(saved.get("crop_profile", {}))
            if bp != old_bp or cp != old_cp or current["area_m2"] != saved.get("area_m2"):
                reasons.append("Profil ali površina grede se je spremenila; ponovno izračunaj in shrani dan.")
            if current["status"] != "irrigate":
                reasons.append("Bilanca ne priporoča zalivanja ali zahteva pregled meritev.")
            station = bp.opensprinkler_station_entity
            if not station:
                reasons.append("Gredica nima povezane postaje OpenSprinkler.")
            elif len(mappings[station]) > 1:
                reasons.append("Ista postaja je povezana z več gredicami; skupne cone še niso podprte.")
            if bp.flow_l_min is None:
                reasons.append("Manjka izmerjeni pretok za to gredico.")
            seconds = math.ceil(current["litres"] / bp.flow_l_min * 60) if current["litres"] and bp.flow_l_min else 0
            if seconds <= 0:
                reasons.append("Trajanje zalivanja ni pozitivno.")
            elif seconds > bp.max_run_seconds:
                reasons.append("Trajanje presega največji čas postaje; preveri odmerek in pretok.")
            if not reasons:
                action = {"action": "opensprinkler.run", "data": {"entity_id": station, "run_seconds": seconds}}
                item.update(status="draft", action=action, run_seconds=seconds, litres=current["litres"],
                            calculated_at=saved["calculated_at"], warnings=current["warnings"],
                            yaml=f"action: opensprinkler.run\ndata:\n  entity_id: {station}\n  run_seconds: {seconds}\n")
        except (ValueError, KeyError, TypeError, HTTPException):
            reasons.append("Izračun ali profil ni več veljaven; ponovno preveri podatke in shrani dan.")
        rows.append(item)
    return {"day": str(day), "automatic_execution": False, "requires_manual_review": True,
            "rows": rows, "note": "Osnutki akcij za ročni pregled v Home Assistantu. "
            "GrowMaster ne preverja obstoja ali stanja HA postaj in ne pošilja ukazov. "
            "Pred zagonom preveri dež, tla, izbrano postajo in že izvedeno zalivanje. "
            "Akcije ne ponavljaj samodejno: ni evidence izvedbe ali zaščite pred ponovnim zagonom."}


SHARED_ZONE_SOWING_SPREAD_DAYS = 14


def apply_shared_zone_kc(rows, bed_ids, beds):
    """Agree on one Kc for beds that share a Smart Irrigation zone.

    Equal Kc values are always compatible. Otherwise only one crop sown within
    two weeks may share a zone, and the highest Kc applies so no bed runs dry.
    """
    if not rows:
        return
    if any(row["reasons"] for row in rows):
        for row in rows:
            if not row["reasons"]:
                row["reasons"].append("Druga gredica v isti Smart Irrigation coni še nima vseh podatkov za Kc.")
        return
    values = [row["bed_multiplier"] for row in rows]
    sowings = [date.fromisoformat(row["sowing_date"]) for row in rows]
    equal = max(values) - min(values) <= 0.001
    similar = (len({row["crop_id"] for row in rows}) == 1
               and (max(sowings) - min(sowings)).days <= SHARED_ZONE_SOWING_SPREAD_DAYS)
    if not equal and not similar:
        for row in rows:
            row["reasons"].append(
                "Ista Smart Irrigation cona je povezana z več gredicami z različnimi potrebami po vodi; "
                f"skupna cona zahteva isto kulturo, posejano v največ {SHARED_ZONE_SOWING_SPREAD_DAYS} dneh, ali enak Kc.")
        return
    empty = sorted(beds[bed_id].name for bed_id in bed_ids
                   if bed_id in beds and bed_id not in {row["bed_id"] for row in rows})
    for row in rows:
        row["zone_multiplier"] = max(values)
        row["notes"].append(f"Skupna cona za {len(bed_ids)} gredic." + (
            "" if equal else " Uporabljen je najvišji Kc med njimi."))
        if empty:
            row["notes"].append(f"Brez aktivne zasaditve v tej coni: {', '.join(empty)}; zalije se skupaj z ostalimi.")


def empty_zones(db):
    """Linked zones whose beds have no active planting at all: their crop water use is zero."""
    zones = {}
    for bed_id, profile in bed_profiles_with_mappings(db).items():
        if profile.smart_irrigation_entity:
            zones.setdefault(profile.smart_irrigation_entity, []).append(bed_id)
    planted = set(db.scalars(select(Planting.bed_id).where(Planting.farm_id == FARM_ID, Planting.status == "active")))
    return {zone: bed_ids for zone, bed_ids in zones.items() if not planted.intersection(bed_ids)}


def one_kc_per_zone(rows):
    """Beds in a shared zone carry the same action; send it once."""
    return list({row["action"]["target"]["entity_id"]: row for row in reversed(rows)}.values())[::-1]


@router.get("/smart-irrigation")
def smart_irrigation_preview(day: date, db: Session = Depends(get_db)):
    """Draft current-crop Kc updates; never calculate or start a run."""
    beds = {bed.id: bed for bed in db.scalars(select(Bed).where(Bed.farm_id == FARM_ID))}
    crop_profiles = {row.crop_id: CropProfile.model_validate_json(row.parameters) for row in
                     db.scalars(select(IrrigationCropProfile).where(IrrigationCropProfile.farm_id == FARM_ID))}
    bed_profiles = bed_profiles_with_mappings(db)
    mapped_zones = {}
    for bed_id, profile in bed_profiles.items():
        if profile.smart_irrigation_entity:
            mapped_zones.setdefault(profile.smart_irrigation_entity, []).append(bed_id)

    active_plantings = db.scalars(
        select(Planting).where(Planting.farm_id == FARM_ID, Planting.status == "active")
        .order_by(Planting.created_at.desc())
    ).all()
    latest_by_bed = {}
    for planting in active_plantings:
        latest_by_bed.setdefault(planting.bed_id, planting)

    rows = []
    for bed_id, planting in latest_by_bed.items():
        bed = beds.get(bed_id)
        profile = bed_profiles.get(bed_id)
        crop_profile = crop_profiles.get(planting.crop_id)
        item = {
            "bed_id": bed_id, "bed": bed.name if bed else None,
            "crop_id": planting.crop_id, "crop": planting.crop.name,
            "variety": planting.variety.name if planting.variety else None,
            "sowing_date": str(planting.sowing_date), "status": "blocked",
            "stage": None, "stage_requires_confirmation": False,
            "stage_source": None, "stage_progress_pct": None,
            "multiplier": None, "action": None, "yaml": None, "reasons": [], "notes": [],
        }
        reasons = item["reasons"]
        days_after_sowing = (day - planting.sowing_date).days
        item["days_after_sowing"] = days_after_sowing
        stage, stage_progress_pct, stage_source = planting_growth_stage(planting, day)
        item["stage_progress_pct"] = stage_progress_pct
        item["stage_source"] = stage_source
        if stage is None:
            reasons.append("Datum setve in napoved pobiranja ne določata veljavnega rastnega cikla.")
        item["stage"] = stage
        if day != date.today():
            reasons.append("Kc lahko pripraviš samo za današnji pregled.")
        if days_after_sowing < 0:
            reasons.append("Datum setve je po izbranem dnevu; preveri zasaditev.")
        if bed is None or profile is None or crop_profile is None:
            reasons.append("Manjka gredica, profil grede ali profil aktivne kulture.")
        zone_entity = profile.smart_irrigation_entity if profile else None
        if profile and profile.mode != "smart_irrigation":
            reasons.append("Gredica je nastavljena na način s talnim senzorjem.")
        if not zone_entity:
            reasons.append("Gredica nima povezane Smart Irrigation cone.")
        multiplier = getattr(crop_profile, "kc_" + stage) if crop_profile and stage else None
        if multiplier is None or not math.isfinite(multiplier) or not 0 <= multiplier <= 2:
            reasons.append("Koeficient Kc ni veljaven.")
        item["bed_multiplier"] = multiplier
        item["_zone"] = zone_entity
        rows.append(item)

    for zone_entity, bed_ids in mapped_zones.items():
        if len(bed_ids) > 1:
            apply_shared_zone_kc([row for row in rows if row["_zone"] == zone_entity], bed_ids, beds)
    for item in rows:
        zone_entity, multiplier = item.pop("_zone"), item.pop("bed_multiplier")
        if item["reasons"]:
            continue
        multiplier = item.pop("zone_multiplier", multiplier)
        item.update(
            status="draft", multiplier=multiplier,
            action={
                "action": "smart_irrigation.set_multiplier",
                "target": {"entity_id": zone_entity},
                "data": {"new_multiplier_value": multiplier},
            },
            yaml=("action: smart_irrigation.set_multiplier\n"
                  f"target:\n  entity_id: {zone_entity}\n"
                  f"data:\n  new_multiplier_value: {multiplier}\n"),
        )

    return {
        "day": str(day), "automatic_execution": False, "requires_manual_review": True,
        "rows": rows,
        "empty_beds": sorted(beds[bed_id].name for bed_ids in empty_zones(db).values() for bed_id in bed_ids if bed_id in beds),
        "note": "Osnutki Kc izhajajo iz aktivne kulture in profila kulture, ne iz shranjenega dnevnega izračuna. "
                "Fazo GrowMaster samodejno oceni iz datuma setve in pričakovanega pobiranja; uporabi dinamični datum pobiranja, če je na voljo. "
                "Pred pošiljanjem preveri kulturo, Kc in HA cono. Pošlje se samo Kc; GrowMaster ne sproži namakanja.",
    }

def home_assistant_config():
    """Read the encrypted per-installation setting, with environment fallback."""
    try:
        stored = read_stored_home_assistant_config()
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    base_url = (stored["url"] if stored else os.environ.get("HOME_ASSISTANT_URL", "")).strip().rstrip("/")
    token = (stored["token"] if stored else os.environ.get("HOME_ASSISTANT_TOKEN", "")).strip()
    parsed = urlparse(base_url)
    if not base_url or not token:
        return None, None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise HTTPException(503, "HOME_ASSISTANT_URL mora biti veljaven http(s) naslov brez uporabniškega imena ali gesla.")
    if parsed.hostname and parsed.hostname.lower().endswith(".local"):
        try:
            socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        except socket.gaierror as exc:
            raise HTTPException(503, "Ime Home Assistanta .local ni razrešljivo iz GrowMaster backend vsebnika; uporabi LAN IP naslov.") from exc
    return base_url, token


def ha_headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@router.get("/home-assistant/status")
def home_assistant_status():
    """Expose the non-secret URL and credential state, never the token."""
    try:
        stored = read_stored_home_assistant_config()
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    base_url = (stored["url"] if stored else os.environ.get("HOME_ASSISTANT_URL", "")).strip().rstrip("/")
    token = (stored["token"] if stored else os.environ.get("HOME_ASSISTANT_TOKEN", "")).strip()
    return {"configured": bool(base_url and token), "url": base_url or "", "token_configured": bool(token),
            "source": "application" if stored else "environment", "automatic_execution": False,
            "note": "Žeton je shranjen šifrirano na strežniku GrowMaster; API ga nikoli ne vrne."}


@router.put("/home-assistant/config")
def save_home_assistant_config(payload: HomeAssistantConfigInput):
    """Save Home Assistant credentials encrypted in the persistent data volume."""
    try:
        current = read_stored_home_assistant_config()
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    submitted_token = payload.token.get_secret_value().strip() if payload.token else ""
    if len(submitted_token) > 8192:
        raise HTTPException(422, "Dolgoročni žeton je predolg.")
    token = submitted_token or (
        current["token"] if current else os.environ.get("HOME_ASSISTANT_TOKEN", "").strip()
    )
    if not token:
        raise HTTPException(422, "Vnesi dolgoročni dostopni žeton Home Assistanta.")
    url = payload.url.strip().rstrip("/")
    try:
        write_home_assistant_config(url, token)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(503, "Nastavitve Home Assistanta ni mogoče varno shraniti na podatkovni disk GrowMasterja.") from exc
    return {"configured": True, "url": url, "token_configured": True, "source": "application",
            "message": "Povezava Home Assistanta je shranjena. Žeton ni prikazan."}


@router.delete("/home-assistant/config")
def clear_home_assistant_config():
    """Remove the app-managed credential file; never return a secret."""
    try:
        deleted = delete_home_assistant_config()
    except OSError as exc:
        raise HTTPException(503, "Nastavitve Home Assistanta ni mogoče izbrisati.") from exc
    status = home_assistant_status()
    base_url = status["url"] if status["configured"] else ""
    return {"deleted": deleted, "configured": bool(base_url), "url": base_url or "",
            "token_configured": bool(base_url), "source": "environment" if base_url else None,
            "message": "Nastavitev iz aplikacije je izbrisana."}


@router.post("/home-assistant/test")
def home_assistant_test():
    """Check the HA API without changing entities or starting irrigation."""
    base_url, token = home_assistant_config()
    if not base_url:
        raise HTTPException(503, "Nastavi HOME_ASSISTANT_URL in HOME_ASSISTANT_TOKEN na strežniku GrowMaster.")
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            response = client.get(f"{base_url}/api/", headers=ha_headers(token))
    except httpx.RequestError as exc:
        raise HTTPException(502, "Home Assistant ni dosegljiv iz strežnika GrowMaster.") from exc
    if response.status_code == 401:
        raise HTTPException(502, "Home Assistant je dosegljiv, vendar žeton ni veljaven.")
    if response.status_code != 200:
        raise HTTPException(502, f"Home Assistant API je vrnil HTTP {response.status_code}.")
    try:
        info = response.json()
    except ValueError as exc:
        raise HTTPException(502, "Home Assistant API ni vrnil veljavnega odgovora.") from exc
    return {"connected": True, "message": info.get("message", "API dosegljiv"), "automatic_execution": False}


@router.get("/home-assistant/weather")
def home_assistant_weather(
    day: date,
    entity_id: str = Query(pattern=r"^sensor\.[a-z0-9_]+$", max_length=150),
):
    """Read one explicitly normalized ET0 sensor; no service calls or persistence."""
    if day > date.today():
        raise HTTPException(422, "Vremenski vhod zahteva današnji ali pretekli dan.")
    allowed = {item.strip() for item in os.environ.get("HOME_ASSISTANT_WEATHER_ENTITIES", "").split(",") if item.strip()}
    if entity_id not in allowed:
        raise HTTPException(422, "Entiteta ni dovoljena v HOME_ASSISTANT_WEATHER_ENTITIES.")
    base_url, token = home_assistant_config()
    if not base_url:
        raise HTTPException(503, "Home Assistant ni nastavljen.")
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            response = client.get(f"{base_url}/api/states/{entity_id}", headers=ha_headers(token))
        if response.status_code != 200:
            raise HTTPException(502, "Home Assistant ni vrnil vremenske entitete.")
        data = response.json()
        if not isinstance(data, dict) or data.get("entity_id") != entity_id:
            raise ValueError("Unexpected entity response")
        attributes = data.get("attributes")
        if not isinstance(attributes, dict) or type(data.get("state")) not in (str, int, float):
            raise ValueError("Invalid sensor state")
        # These are GrowMaster adapter attributes, not assumed native Smart
        # Irrigation attributes. Never fall back to last_updated or a duration.
        weather = WeatherInput.model_validate({
            "source": attributes.get("growmaster_source"),
            "day": attributes.get("growmaster_day"),
            "eto_mm": float(data["state"]),
            "unit": attributes.get("unit_of_measurement"),
            "observed_at": attributes.get("growmaster_observed_at"),
            "calculated_at": attributes.get("growmaster_calculated_at"),
        })
        if weather.day != day:
            raise ValueError("Weather period does not match requested day")
        weather.require_fresh(datetime.now(timezone.utc))
    except httpx.RequestError as exc:
        raise HTTPException(502, "Home Assistant ni dosegljiv.") from exc
    except (ValueError, TypeError, OverflowError) as exc:
        # Do not expose upstream bodies, URLs or credentials in API errors.
        raise HTTPException(502, "Vremenski vhod HA ni veljaven za zahtevani dan; preveri ET0, enoto, izvor in časovna žiga.") from exc
    return {"entity_id": entity_id, "weather": weather.model_dump(mode="json"),
            "automatic_execution": False}


@router.get("/home-assistant/states")
def home_assistant_states(db: Session = Depends(get_db)):
    """Read configured weather and soil sensor states without triggering actions."""
    base_url, token = home_assistant_config()
    if not base_url:
        raise HTTPException(503, "Nastavi HOME_ASSISTANT_URL in HOME_ASSISTANT_TOKEN na strežniku GrowMaster.")
    entities = {row.sensor_entity for row in db.scalars(
        select(IrrigationSmartMapping).where(IrrigationSmartMapping.farm_id == FARM_ID))}
    for row in db.scalars(select(IrrigationBedProfile).where(IrrigationBedProfile.farm_id == FARM_ID)):
        sensor = BedProfile.model_validate_json(row.parameters).smart_irrigation_entity
        if sensor:
            entities.add(sensor)
    groups = list(db.scalars(select(IrrigationSensorGroup).where(IrrigationSensorGroup.farm_id == FARM_ID)))
    for group in groups:
        if group.entity_id:
            entities.add(group.entity_id)
    # Weather sensor entities are provided explicitly through the environment so no
    # assumptions are made about Ecowitt naming or sensor models.
    weather_entities = [item.strip() for item in os.environ.get("HOME_ASSISTANT_WEATHER_ENTITIES", "").split(",") if item.strip()]
    for entity_id in weather_entities:
        if not re.fullmatch(r"sensor\.[a-z0-9_]+", entity_id):
            raise HTTPException(503, "HOME_ASSISTANT_WEATHER_ENTITIES vsebuje neveljaven sensor entity ID.")
        entities.add(entity_id)
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            result = []
            for entity_id in sorted(entities):
                response = client.get(f"{base_url}/api/states/{entity_id}", headers=ha_headers(token))
                if response.status_code == 401:
                    raise HTTPException(502, "Home Assistant je zavrnil žeton.")
                if response.status_code == 404:
                    result.append({"entity_id": entity_id, "available": False, "error": "Entity ni najden."})
                    continue
                if response.status_code != 200:
                    raise HTTPException(502, f"Home Assistant je vrnil HTTP {response.status_code} pri branju entity-ja.")
                data = response.json()
                state = data.get("state")
                attributes = data.get("attributes", {})
                try:
                    numeric_state = float(state)
                    numeric_valid = math.isfinite(numeric_state)
                except (ValueError, TypeError):
                    numeric_state, numeric_valid = None, False
                updated = data.get("last_updated")
                try:
                    updated_at = datetime.fromisoformat(updated)
                    age_seconds = (datetime.now(timezone.utc) - updated_at.astimezone(timezone.utc)).total_seconds()
                    fresh = 0 <= age_seconds <= 6 * 3600
                except (ValueError, TypeError, AttributeError):
                    age_seconds, fresh = None, False
                issue = None
                if state in {None, "unknown", "unavailable"}:
                    issue = "Entity nima dosegljive vrednosti."
                elif not numeric_valid:
                    issue = "Vrednost ni končno število."
                elif not fresh:
                    issue = "Vrednost ni sveža (največ 6 ur) ali nima veljavnega časa."
                result.append({"entity_id": entity_id, "available": issue is None,
                               "numeric_value": numeric_state, "state": state,
                               "unit": attributes.get("unit_of_measurement"), "attributes": attributes,
                               "last_changed": data.get("last_changed"), "last_updated": updated,
                               "age_seconds": round(age_seconds) if age_seconds is not None else None,
                               "fresh": fresh, "issue": issue})
    except httpx.RequestError as exc:
        raise HTTPException(502, "Home Assistant ni dosegljiv iz GrowMaster backend vsebnika.") from exc
    summary = {}
    for unit in {item.get("unit") for item in result if item.get("numeric_value") is not None}:
        group = [item["numeric_value"] for item in result if item.get("unit") == unit and item.get("numeric_value") is not None]
        summary[str(unit or "brez enote")] = {"count": len(group), "mean": round(sum(group) / len(group), 3),
                                             "minimum": min(group), "maximum": max(group)}
    group_rows = []
    for group in groups:
        assigned = sum(1 for row in db.scalars(select(IrrigationBedProfile).where(IrrigationBedProfile.farm_id == FARM_ID))
                       if (profile := BedProfile.model_validate_json(row.parameters)).mode == "soil_sensor" and profile.wh51_group == group.group_number)
        group_rows.append({"group_number": group.group_number, "name": group.name, "entity_id": group.entity_id,
                           "assigned_beds": assigned})
    return {"entities": result, "sensor_groups": group_rows, "numeric_summary_by_unit": summary,
            "configured_wh51_count": sum(1 for group in groups if group.entity_id),
            "maximum_wh51_count": 16, "automatic_execution": False,
            "note": "Prebrane so samo vrednosti entity-jev. GrowMaster jih še ne uporablja za izračun in ne odpira ventilov."}


@router.post("/home-assistant/smart-irrigation")
@_serialized_automation
def send_smart_irrigation(day: date, db: Session = Depends(get_db)):
    """Send only validated Kc multipliers; never call an irrigation controller."""
    base_url, token = home_assistant_config()
    if not base_url:
        raise HTTPException(503, "Najprej nastavi HOME_ASSISTANT_URL in HOME_ASSISTANT_TOKEN na strežniku GrowMaster.")
    preview = smart_irrigation_preview(day, db)
    ready = [row for row in preview["rows"] if row["status"] == "draft"]
    if not ready:
        raise HTTPException(409, "Ni veljavnih Kc posodobitev. Preveri aktivno kulturo, profil kulture in Smart Irrigation cono.")
    try:
        for row in ready:
            validated_kc_action(row.get("action"))
        ready = one_kc_per_zone(ready)
        kc_payloads = [validated_kc_action(row["action"]) for row in ready]
    except ValueError as exc:
        raise HTTPException(409, "Neveljavna cona ali Kc; nobena posodobitev ni bila poslana.") from exc
    sent = []
    blocked = [row for row in preview["rows"] if row["status"] != "draft"]
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            for row, kc_payload in zip(ready, kc_payloads):
                action = row["action"]
                automation_state = _read_automatic_state()
                if automation_state.get("enabled"):
                    zone = action["target"]["entity_id"]
                    automation_state.setdefault("kc_pending", {})[zone] = {
                        "value": row["multiplier"], "sent_at": datetime.now(timezone.utc).isoformat()}
                    _write_automatic_state(automation_state)
                response = client.post(
                    f"{base_url}/api/services/smart_irrigation/set_multiplier",
                    headers=ha_headers(token),
                    json=kc_payload,
                )
                if response.status_code == 401:
                    raise HTTPException(502, "Home Assistant je zavrnil žeton; posodobitev ni potrjena.")
                if response.status_code not in {200, 201}:
                    raise HTTPException(502, f"Home Assistant je zavrnil posodobitev cone (HTTP {response.status_code}).")
                sent.append({"bed_id": row["bed_id"], "bed": row["bed"], **action["target"],
                             "multiplier": row["multiplier"], "status": "sent"})
    except httpx.RequestError as exc:
        raise HTTPException(502, "Prekinjena je bila povezava s Home Assistantom; preveri stanje con pred ponovitvijo.") from exc
    return {"day": preview["day"], "sent": sent,
            "blocked": [{"bed_id": row["bed_id"], "bed": row["bed"], "reasons": row["reasons"]} for row in blocked],
            "automatic_execution": False,
            "note": "Posodobljeni so samo Kc multiplikatorji Smart Irrigation. Ventili niso bili zagnani."}
