"""Pump capacity, pipes per bed and the irrigation test mode.

Nothing here can open a valve: Home Assistant is only ever read with GET.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import irrigation_routes as irrigation
from app.database import get_db
from app.irrigation_hydraulics import Hydraulics, Run, bed_flow, load_hydraulics, save_hydraulics, schedule
from app.models import (Bed, IrrigationBedProfile, IrrigationStationMapping, IrrigationValveBed,
                        IrrigationValveZone)

router = APIRouter(prefix="/api/irrigation/hydraulics")
logger = logging.getLogger(__name__)
LOCAL = ZoneInfo("Europe/Ljubljana")
FARM_ID = irrigation.FARM_ID


def farm_beds(db):
    return list(db.scalars(select(Bed).where(Bed.farm_id == FARM_ID).order_by(Bed.name)))


def flow_for(settings, profiles, bed_id):
    """Chosen pipe first; otherwise the flow already saved in the bed profile."""
    flow, problem = bed_flow(settings, bed_id)
    if flow is not None:
        return flow, None, "pipe"
    if problem:
        return None, problem, "pipe"
    profile = profiles.get(bed_id)
    if profile is not None and profile.flow_l_min:
        return profile.flow_l_min, None, "profile"
    return None, "Gredica nima izbrane namakalne cevi.", None


def valves(db, beds, profiles):
    """Every bed belongs to one valve. Unlinked beds count as a valve of their own."""
    stations = {row.bed_id: row.station_entity for row in db.scalars(
        select(IrrigationStationMapping).where(IrrigationStationMapping.farm_id == FARM_ID))}
    stations.update({bed_id: profile.opensprinkler_station_entity for bed_id, profile in profiles.items()
                     if profile.opensprinkler_station_entity})
    physical = {bed_id: zone_id for bed_id, zone_id in db.execute(
        select(IrrigationValveBed.bed_id, IrrigationValveBed.zone_id).join(IrrigationValveZone)
        .where(IrrigationValveZone.farm_id == FARM_ID))}
    result = {}
    for bed in beds:
        station = stations.get(bed.id)
        key = station or (f"valve-{physical[bed.id]}" if bed.id in physical else f"bed-{bed.id}")
        result.setdefault(key, {"station": station, "beds": []})["beds"].append(bed)
    return result


def summary(db):
    settings, profiles, beds = load_hydraulics(db, FARM_ID), irrigation.bed_profiles_with_mappings(db), farm_beds(db)
    rows = []
    for bed in beds:
        flow, problem, source = flow_for(settings, profiles, bed.id)
        rows.append({"bed_id": bed.id, "bed": bed.name, "width_m": bed.width_m, "length_m": bed.length_m,
                     "flow_l_min": None if flow is None else round(flow, 2), "flow_source": source, "problem": problem})
    available = settings.available_l_min
    return {"settings": settings.model_dump(), "beds": rows,
            "available_l_min": None if available is None else round(available, 1),
            "total_flow_l_min": round(sum(row["flow_l_min"] or 0 for row in rows), 1)}


@router.get("")
def get_hydraulics(db: Session = Depends(get_db)):
    return summary(db)


@router.put("")
def put_hydraulics(payload: Hydraulics, db: Session = Depends(get_db)):
    known = {bed.id for bed in farm_beds(db)}
    if not set(payload.beds) <= known:
        raise HTTPException(422, "Izbrana gredica ne obstaja več. Osveži stran.")
    save_hydraulics(db, FARM_ID, payload)
    return summary(db)


def read_smart_irrigation(entities):
    """Read-only copy of each linked zone: duration, configured flow and time."""
    base_url, token = irrigation.home_assistant_config()
    if not base_url:
        return {entity: {"error": "Home Assistant ni povezan."} for entity in entities}
    result = {}
    with httpx.Client(timeout=5.0, follow_redirects=False) as client:
        for entity in entities:
            try:
                response = client.get(f"{base_url}/api/states/{entity}", headers=irrigation.ha_headers(token))
                if response.status_code != 200:
                    result[entity] = {"error": "Home Assistant te cone ne najde."}
                    continue
                state = response.json()
                attributes = state.get("attributes", {})
                seconds = float(state["state"])
                if not math.isfinite(seconds) or seconds < 0 or attributes.get("unit_of_measurement") not in {"s", "seconds"}:
                    raise ValueError("Invalid duration")
                throughput = attributes.get("throughput")
                unit = str(attributes.get("throughput_unit", "")).lower().replace(" ", "")
                usable = throughput is not None and unit in {"l/min", "l/minute", "lpm"}
                result[entity] = {"seconds": seconds, "throughput_l_min": float(throughput) if usable else None,
                                  "calculated_at": irrigation.smart_irrigation_calculated_at(state).isoformat()}
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                result[entity] = {"error": "Podatka ni mogoče prebrati."}
    return result


def test_plan(db, source="smart_irrigation", minutes=10, start_time="05:00"):
    """What would be sent and when. Never sends it."""
    today = datetime.now(LOCAL).date()
    settings, profiles, beds = load_hydraulics(db, FARM_ID), irrigation.bed_profiles_with_mappings(db), farm_beds(db)
    available, rows, runs, readings = settings.available_l_min, [], [], {}
    ready_rows, groups = {}, {}
    if source == "smart_irrigation":
        entities = sorted({profile.smart_irrigation_entity for profile in profiles.values() if profile.smart_irrigation_entity})
        readings = read_smart_irrigation(entities)
        readiness = irrigation.daily_readiness(today, db)
        ready_rows = {row["bed_id"]: row for row in readiness["rows"]}
        groups = {group["station"]: group for group in readiness["valve_groups"]}

    for key, valve in valves(db, beds, profiles).items():
        members, station = valve["beds"], valve["station"]
        reasons, warnings, seconds, flow = [], [], None, 0.0
        for bed in members:
            # Water leaves through every pipe on the valve, planted or not.
            value, problem, _ = flow_for(settings, profiles, bed.id)
            if value is None:
                reasons.append(f"{bed.name}: {problem}")
            else:
                flow += value
        flow_known = not reasons
        if source == "equal":
            seconds = minutes * 60
            if not station:
                warnings.append("Ventil OpenSprinkler še ni povezan.")
        elif len(members) > 1:
            group = groups.get(station)
            if group is None:
                reasons.append("Skupni ventil še ni v celoti nastavljen ali zasajen.")
            elif group["action"]:
                seconds = group["run_seconds"]
            elif group["reasons"]:
                reasons.extend(group["reasons"])
        else:
            row = ready_rows.get(members[0].id)
            if row is None:
                reasons.append("Na gredici ni posevka, zato se ne zaliva.")
            elif not row["ready"]:
                reasons.extend(row["reasons"])
            elif row["decision"] == "hold":
                seconds = 0
            elif row["action"]:
                seconds = row["action"]["data"]["run_seconds"]
            else:
                reasons.append("Za gredico ni pripravljenega trajanja.")

        zones = {}
        if source == "smart_irrigation":
            for bed in members:
                entity = profiles[bed.id].smart_irrigation_entity if bed.id in profiles else None
                if entity:
                    zones[entity] = readings.get(entity, {})
            for entity, reading in zones.items():
                peers = [bed_id for bed_id, profile in profiles.items() if profile.smart_irrigation_entity == entity]
                flows = [flow_for(settings, profiles, bed_id)[0] for bed_id in peers]
                expected = sum(flows) if flows and None not in flows else None
                configured = reading.get("throughput_l_min")
                if expected and configured is not None and abs(configured - expected) > 0.05 * expected:
                    warnings.append(f"Smart Irrigation računa s {configured:g} l/min, cevi pa dajo {expected:.1f} l/min. "
                                    f"V coni nastavi {expected:.1f} l/min, sicer čas zalivanja ni pravi.")
        if flow_known and available is not None and flow > available + 1e-9:
            reasons.append(f"Ventil potrebuje {flow:.1f} l/min, na voljo je {available:.1f} l/min. "
                           "Razdeli ga na dva ventila ali uporabi cev z manjšim pretokom.")
        status = "blocked" if reasons else "hold" if seconds == 0 else "run"
        item = {"key": key, "beds": [bed.name for bed in members], "station": station, "status": status,
                "seconds": seconds, "flow_l_min": round(flow, 1) if flow_known else None,
                "litres": round(flow * seconds / 60, 1) if status == "run" else None,
                "readings": [{"entity": entity, **reading} for entity, reading in zones.items()],
                "reasons": list(dict.fromkeys(reasons)), "warnings": warnings, "start": None, "end": None}
        rows.append(item)
        if status == "run":
            runs.append(Run(key, seconds, flow))

    reasons, steps, total = [], [], 0
    if available is None:
        reasons.append("Najprej vpiši pretok črpalke.")
    elif runs:
        placed, steps, total = schedule(runs, available, settings.max_open_valves)
        by_key = {row["key"]: row for row in rows}
        for run, start, end in placed:
            by_key[run.key].update(start=start, end=end)
    start_at = datetime.combine(today, datetime.strptime(start_time, "%H:%M").time(), LOCAL)
    for step in steps:
        step["clock"] = (start_at + timedelta(seconds=step["start"])).strftime("%H:%M:%S")
        step["clock_end"] = (start_at + timedelta(seconds=step["end"])).strftime("%H:%M:%S")
    rows.sort(key=lambda row: (row["start"] is None, row["start"] or 0, row["beds"]))
    return {"day": str(today), "created_at": datetime.now(timezone.utc).isoformat(), "source": source,
            "simulation_only": True, "commands_sent": 0, "start_time": start_time,
            "available_l_min": None if available is None else round(available, 1),
            "max_open_valves": settings.max_open_valves, "rows": rows, "steps": steps, "reasons": reasons,
            "total_seconds": total, "one_by_one_seconds": sum(run.seconds for run in runs),
            "all_at_once_l_min": round(sum(run.flow_l_min for run in runs), 1),
            "total_litres": round(sum(run.flow_l_min * run.seconds / 60 for run in runs), 1)}


def start_time():
    return irrigation._read_automatic_state().get("run_after_local_time", "05:00")


@router.get("/test-plan")
def get_test_plan(source: Literal["smart_irrigation", "equal"] = "smart_irrigation",
                  minutes: int = Query(default=10, ge=1, le=240), db: Session = Depends(get_db)):
    return test_plan(db, source, minutes, start_time())


@router.get("/test-log")
def get_test_log():
    saved = irrigation._read_automatic_state().get("test_plans", {})
    return {"plans": [saved[day] for day in sorted(saved, reverse=True)]}


@irrigation._serialized_automation
def record_daily_test(db, now=None):
    """Save one plan a day at the chosen time. Independent of who opens the valves."""
    if not load_hydraulics(db, FARM_ID).daily_test:
        return None
    now = now or datetime.now(LOCAL)
    state = irrigation._read_automatic_state()
    clock = state.get("run_after_local_time", "05:00")
    saved = state.setdefault("test_plans", {})
    day = now.date().isoformat()
    if day in saved or now.strftime("%H:%M") < clock:
        return None
    saved[day] = test_plan(db, "smart_irrigation", start_time=clock)
    for old in sorted(saved)[:-14]:
        del saved[old]
    irrigation._write_automatic_state(state)
    return saved[day]
