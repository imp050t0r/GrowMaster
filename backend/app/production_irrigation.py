"""Conservative, read-only shared-valve checks for production proposals.

Equal modelled demand is required: no arbitrary agronomic tolerance is assumed.
This is a planning estimate, never permission to operate a valve.
"""
import json
import math
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.models import (IrrigationBedProfile, IrrigationCropProfile,
                        IrrigationStationMapping, IrrigationValveBed, IrrigationValveZone)
from app.succession import field_start, release_estimate


def load_irrigation(db, beds, farm_id):
    groups = {bed.id: {bed.id} for bed in beds}

    def join(ids):
        members = set().union(*(groups[i] for i in ids if i in groups))
        for member in members:
            groups[member] = members

    valves = {}
    for zone_id, bed_id in db.execute(select(IrrigationValveBed.zone_id, IrrigationValveBed.bed_id)
            .join(IrrigationValveZone).where(IrrigationValveZone.farm_id == farm_id)):
        valves.setdefault(zone_id, []).append(bed_id)
    stations = {}
    for row in db.scalars(select(IrrigationStationMapping).where(IrrigationStationMapping.farm_id == farm_id)):
        stations.setdefault(row.station_entity, []).append(row.bed_id)
    for members in [*valves.values(), *stations.values()]:
        join(members)

    def profiles(model, key):
        result = {}
        for row in db.scalars(select(model).where(model.farm_id == farm_id)):
            try:
                result[getattr(row, key)] = json.loads(row.parameters)
            except (ValueError, TypeError):
                result[getattr(row, key)] = None
        return result

    return {"groups": groups, "beds": {b.id: b for b in beds},
            "crop_profiles": profiles(IrrigationCropProfile, "crop_id"),
            "bed_profiles": profiles(IrrigationBedProfile, "bed_id")}


def proposal_record(candidate):
    return SimpleNamespace(**{**candidate,
        "predicted_harvest_start": date.fromisoformat(candidate["predicted_harvest_start"]),
        "predicted_harvest_end": date.fromisoformat(candidate["predicted_harvest_end"]),
        "expected_harvest_date": date.fromisoformat(candidate["expected_harvest_date"])})


def requirements(record, day, context):
    # Reuse the validated profiles and the exact stage model used by daily irrigation.
    from app.irrigation_routes import BedProfile, CropProfile, planting_growth_stage
    crop = CropProfile.model_validate(context["crop_profiles"].get(record.crop_id))
    soil = BedProfile.model_validate(context["bed_profiles"].get(record.bed_id))
    bed = context["beds"][record.bed_id]
    stage, _, _ = planting_growth_stage(record, day)
    if stage is None or not soil.flow_l_min:
        raise ValueError("Missing cycle or flow")
    kc = getattr(crop, "kc_" + stage)
    area = bed.width_m * bed.length_m
    if not math.isfinite(area) or area <= 0 or kc <= 0:
        raise ValueError("Unknown water demand")
    available = (soil.field_capacity_pct - soil.wilting_point_pct) * 10 * crop.root_depth_m * crop.depletion_fraction
    # Minutes per mm ET0; allowable interval per mm/day ET0; maximum pulse minutes.
    net_rate = soil.flow_l_min / area * soil.efficiency_pct / 100
    return (kc / net_rate, available / kc,
            min(soil.max_application_mm / net_rate, soil.max_run_seconds / 60))


def irrigation_conflict(candidate, peers, context, today):
    if not context:
        return None
    members = context["groups"].get(candidate["bed_id"], {candidate["bed_id"]})
    if len(members) < 2:
        return None
    record = proposal_record(candidate)
    first, last = field_start(record), date.fromisoformat(record.occupied_until)
    try:
        requirements(record, first, context)
    except (ValueError, TypeError, KeyError, AttributeError):
        return "Skupni ventil: manjkajo veljavni podatki o kulturi, tleh, pretoku ali rastnem ciklu. Dopolni profile."
    for peer in peers:
        if peer.bed_id == record.bed_id or peer.bed_id not in members:
            continue
        peer_end, _ = release_estimate(peer, active=peer.status == "active", today=today) if hasattr(peer, "status") else (date.fromisoformat(peer.occupied_until), None)
        start = max(first, field_start(peer))
        end = min(last, peer_end or date.max)
        if start > end:
            continue
        if peer_end is None or peer_end < field_start(peer):
            return "Skupni ventil: druga zasaditev nima znanega konca zasedenosti. Najprej določi datum sprostitve."
        day = start
        while day <= end:
            try:
                own, other = requirements(record, day, context), requirements(peer, day, context)
            except (ValueError, TypeError, KeyError, AttributeError):
                return "Skupni ventil: podatki druge kulture ali gredice ne zadoščajo za preverjanje zalivanja."
            if any(not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-8) for a, b in zip(own, other)):
                return (f"Skupni ventil: zalivanje ni potrjeno združljivo z gredico {context['beds'][peer.bed_id].name} "
                        f"na dan {day.isoformat()} (odmerek, pogostost ali omejitev trajanja). Izberi drug termin ali ločen ventil.")
            day += timedelta(days=1)
    candidate["shared_irrigation"] = True
    candidate["reasons"].append("Skupni ventil: preverjeni so shranjeni vodni profili in rastne faze v prekrivajočih se terminih.")
    candidate["warnings"].append("Združljivost je konservativna ocena iz profilov, ne meritev. Preveri tudi enakomernost omočenja in primernost pršenja za kulturo. Skupinsko shranjevanje trenutno podpira enako kulturo; mešan predlog je samo za pregled.")
    return None
