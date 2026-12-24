"""Explainable local production proposals; never writes plans or invents yield."""
from datetime import date, timedelta

from app.dynamic_dtm import predict
from app.planting_advisor import NOT_BED_CROP_FAMILIES, climate_fit, families_by_year, has_seed, is_leaf_cut, last_growing_day, picking_days, repeated_harvest, rotation_families, rotation_years, same_season_families, score_candidate, variety_seasonal_assessment
from app.south_asian_market import apply_market
from app.succession import field_start, release_estimate
from app.production_irrigation import irrigation_conflict, proposal_record


def _candidate(bed, crop, variety, plans, history, start, end, today, market=None):
    if crop.family in NOT_BED_CROP_FAMILIES:
        return None
    methods = set((variety.cultivation_methods or variety.planting_method or "").split(","))
    method = variety.planting_method if variety.planting_method in methods else (
        "direct" if "direct" in methods else "transplant" if "transplant" in methods else None)
    if method is None:
        return None
    nursery = variety.nursery_days if method == "transplant" else 0
    if nursery is None or nursery < 0 or nursery > (end-start).days:
        return None
    picking = timedelta(days=picking_days(variety))
    if repeated_harvest(variety) and not picking:
        # First harvest cannot establish the release without a known picking period.
        return None
    field_date = start + timedelta(days=nursery)
    ordered = sorted(plans, key=lambda p: (field_start(p), p.id))
    for plan in ordered:
        occupied_end, _ = release_estimate(plan)
        occupied_end = occupied_end if occupied_end and occupied_end >= field_start(plan) else date.max
        prediction = predict(variety, field_date, reference_kind="transplant" if method == "transplant" else "sowing")
        candidate_end = date.fromisoformat(prediction["predicted_harvest_end"]) + picking
        if field_date <= occupied_end and candidate_end >= field_start(plan):
            if occupied_end == date.max:
                return None
            field_date = occupied_end + timedelta(days=1)
    if field_date > end:
        return None
    prediction = predict(variety, field_date, reference_kind="transplant" if method == "transplant" else "sowing")
    candidate_end = date.fromisoformat(prediction["predicted_harvest_end"]) + picking
    if candidate_end > end:
        return None
    families = rotation_families(crop.name, crop.family, variety.name)
    preceding = [(last_growing_day(p), rotation_families(p.crop.name, p.crop.family, p.variety.name))
                 for p in history if p.sowing_date <= today]
    preceding.extend((field_start(p), rotation_families(p.crop.name, p.crop.family, p.variety.name))
                     for p in ordered if field_start(p) < field_date)
    recent = families_by_year(preceding, field_date, bed.last_crop_family)
    following = [rotation_families(p.crop.name, p.crop.family, p.variety.name)
                 for p in ordered if field_start(p).year != field_date.year and candidate_end < field_start(p) <= candidate_end + timedelta(days=366 * rotation_years())]
    if any(families & previous for previous in recent + following):
        return None
    seasonal_score, seasonal_reason, warning = variety_seasonal_assessment(crop, variety, field_date, bed.location)
    if seasonal_score <= -60:
        return None
    result = score_candidate(families, recent, prediction["dynamic_dtm_days"], seasonal_score, False, None,
                             same_season_families(preceding, field_date))
    result["reasons"].insert(0, seasonal_reason)
    apply_market(result, market, crop.name, bed.location)
    if picking:
        result["reasons"].append(f"Upoštevanih je približno {picking.days} dni pobiranja po prvi žetvi.")
    result["reasons"].append("Celotno ocenjeno okno prve žetve se prilega obdobju brez prekrivanja z obstoječimi načrti.")
    if warning:
        result["warnings"].append(warning)
    if not recent:
        result["warnings"].append("Ni zgodovine kolobarja; pred shranjevanjem preveri pretekle kulture.")
    result["warnings"].append("DTM uporablja sezonsko oceno; vreme in učenje iz zgodovine nista samodejno uporabljena.")
    return {"bed_id": bed.id, "bed": bed.name, "crop_id": crop.id, "crop": crop.name,
            "variety_id": variety.id, "variety": variety.name,
            "sowing_date": field_date-timedelta(days=nursery),
            "transplant_date": field_date if method == "transplant" else None,
            "expected_harvest_date": prediction["predicted_harvest_date"],
            "predicted_harvest_start": prediction["predicted_harvest_start"],
            "predicted_harvest_end": prediction["predicted_harvest_end"],
            "occupied_until": candidate_end.isoformat(),
            "dynamic_dtm_days": prediction["dynamic_dtm_days"], "confidence": prediction["confidence"],
            "expected_yield_kg": None, "_climate_fit": climate_fit(variety, field_date.month), **result}


def _resowings(candidate, bed, variety, plans, end):
    """Later sowings of the same crop on the bed, each the day after the previous cut."""
    rows = []
    start = date.fromisoformat(candidate["expected_harvest_date"]) + timedelta(days=1)
    starts = [field_start(plan) for plan in plans if field_start(plan) >= start]
    limit = min([end, *(value - timedelta(days=1) for value in starts)])
    while len(rows) < 19 and variety_seasonal_assessment(variety.crop, variety, start, bed.location)[0] > -60:
        prediction = predict(variety, start, reference_kind="sowing")
        cut = date.fromisoformat(prediction["predicted_harvest_date"])
        if date.fromisoformat(prediction["predicted_harvest_end"]) > limit or cut <= start:
            break
        rows.append({"sowing_date": start, "expected_harvest_date": cut})
        start = cut + timedelta(days=1)
    return rows


def production_proposals(beds, crops, plans, plantings, start, end, max_beds, *, today=None, irrigation=None, market=None, stocked=frozenset()):
    today = today or date.today()
    active_beds = {p.bed_id for p in plantings if p.status == "active"}
    proposals, skipped, counts = [], [], {}
    irrigation_peers = [p for p in plans if p.status == "planned"] + [p for p in plantings if p.status == "active"]
    for bed in sorted(beds, key=lambda b: b.id):
        if len(proposals) >= max_beds:
            break
        if bed.status != "empty" or bed.id in active_beds:
            skipped.append({"bed_id": bed.id, "bed": bed.name, "reason": "Gredica ni potrjeno prosta; aktivne zasaditve niso samodejno zaključene."})
            continue
        bed_plans = [p for p in plans if p.bed_id == bed.id and p.status == "planned"]
        history = [p for p in plantings if p.bed_id == bed.id and p.status == "completed"
                   and (not p.completed_on or p.completed_on <= today)]
        candidates = []
        irrigation_reasons = []
        for crop in crops:
            for variety in sorted(crop.varieties, key=lambda v: v.id):
                try:
                    candidate = _candidate(bed, crop, variety, bed_plans, history, start, end, today, market)
                except (OverflowError, TypeError, ValueError):
                    candidate = None
                if candidate:
                    candidate["_no_seed"] = not has_seed(crop, variety, stocked)
                    conflict = irrigation_conflict(candidate, irrigation_peers, irrigation, today)
                    if conflict:
                        irrigation_reasons.append(conflict)
                    else:
                        candidates.append(candidate)
        if not candidates:
            skipped.append({"bed_id": bed.id, "bed": bed.name, "reason": " ".join(dict.fromkeys(irrigation_reasons)) if irrigation_reasons else "Ni ustreznega predloga po kolobarju ali podatkih; svojo izbiro lahko vedno načrtuješ ali poseješ ročno. Preveri kolobar, prosto obdobje, sezono, način vzgoje in podatke sorte. Večkratno pobiranje ni samodejno razporejeno."})
            continue
        candidates.sort(key=lambda c: (counts.get(c["crop_id"], 0), -c["score"], c["sowing_date"], c["crop_id"], c["_no_seed"], -c["_climate_fit"], c["variety_id"]))
        chosen = candidates[0]
        chosen.pop("_no_seed"); chosen.pop("_climate_fit")
        variety = next(v for c in crops if c.id == chosen["crop_id"] for v in c.varieties if v.id == chosen["variety_id"])
        chosen["resowings"] = (_resowings(chosen, bed, variety, bed_plans, end)
                               if is_leaf_cut(variety) and not chosen["transplant_date"]
                               and not chosen.get("shared_irrigation") else [])
        proposals.append(chosen)
        irrigation_peers.append(proposal_record(chosen))
        counts[chosen["crop_id"]] = counts.get(chosen["crop_id"], 0)+1
    return {"start": start, "end": end, "as_of": today, "method": "local_rules",
            "proposals": proposals, "skipped_beds": skipped,
            "unassigned_crops": [{"crop_id": c.id, "crop": c.name} for c in crops if c.id not in counts],
            "note": "Začetni lokalni predlog po pravilih: največ ena nova kultura na gredico, izbrane kulture so razporejene čim bolj enakomerno. Ni globalna optimizacija, napoved količin ali zagotovilo dovolj časa in semena. Prenos v obrazec še ne shrani načrta."}
