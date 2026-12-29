"""Read-only view of past, current and planned crops for every bed."""
import csv
import io
from datetime import timedelta

from app.succession import field_start, release_estimate

STATUS_LABELS = {"completed": "zaključeno", "active": "raste", "planned": "načrt"}


def _row(record, source, today, *, transplant=None, first_harvest=None, clash=False):
    if record.status == "completed":
        free_from = record.completed_on
    else:
        end, _ = release_estimate(record, active=record.status == "active", today=today)
        free_from = end + timedelta(days=1) if end else None
    return {
        "source": source, "id": record.id, "status": record.status,
        "crop": record.crop.name, "variety": record.variety.name,
        "sowing_date": record.sowing_date, "transplant_date": transplant,
        "field_start": transplant or field_start(record),
        "harvest_date": record.expected_harvest_date,
        "days_to_harvest": (record.expected_harvest_date - today).days,
        "first_harvest_on": first_harvest, "free_from": free_from, "clash": clash,
    }


def bed_timeline(state, transplants, first_harvests, today):
    beds, plans, plantings, review = state
    clashes = {row["plan_id"] for group in review["beds"] for row in group["plans"] if row["shift_days"]}
    result = []
    for bed in beds:
        grown = [_row(p, "planting", today, transplant=transplants.get(p.id), first_harvest=first_harvests.get(p.id))
                 for p in plantings if p.bed_id == bed.id]
        planned = [_row(p, "plan", today, transplant=p.transplant_date, clash=p.id in clashes)
                   for p in plans if p.bed_id == bed.id]
        planned.sort(key=lambda row: (row["field_start"], row["id"]))
        result.append({
            "id": bed.id, "name": bed.name, "area_m2": bed.area_m2, "location": bed.location,
            "current": next((row for row in grown if row["status"] == "active"), None),
            "next": planned[0] if planned else None,
            "rows": sorted(grown + planned, key=lambda row: (row["field_start"], row["id"])),
        })
    result.sort(key=lambda bed: bed["name"])
    return {"today": today, "beds": result}


def _safe(value):
    # Escape spreadsheet formulas in free-text fields.
    text = str(value or "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def timeline_csv(beds):
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Gredica", "Kultura", "Sorta", "Stanje", "Setev", "Presajanje",
                     "Predvidena žetev", "Dni do žetve", "Prva žetev", "Prosta od"])
    for bed in beds:
        for row in bed["rows"]:
            writer.writerow([
                _safe(bed["name"]), _safe(row["crop"]), _safe(row["variety"]), STATUS_LABELS[row["status"]],
                row["sowing_date"], row["transplant_date"], row["harvest_date"],
                "" if row["status"] == "completed" else row["days_to_harvest"],
                row["first_harvest_on"], row["free_from"]])
    return "\ufeff" + output.getvalue()
