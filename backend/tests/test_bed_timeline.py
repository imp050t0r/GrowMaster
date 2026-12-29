import csv
import io

from app.models import Harvest
from test_succession import day, setup  # noqa: F401  (pytest fixture)


def get(client):
    response = client.get("/api/planning/bed-timeline")
    assert response.status_code == 200
    return response.json()


def bed_of(report, bed):
    return next(row for row in report["beds"] if row["id"] == bed.id)


def test_current_next_and_empty_beds(setup):
    db, beds, _, planting, plan, client = setup
    current = planting()
    later, soon = plan(start=90), plan(start=60)
    db.commit()
    report = get(client)
    row = bed_of(report, beds[0])
    assert row["current"]["id"] == current.id
    assert row["current"]["days_to_harvest"] == (current.expected_harvest_date - day(0)).days
    assert row["next"]["id"] == soon.id
    assert [r["id"] for r in row["rows"] if r["source"] == "plan"] == [soon.id, later.id]
    empty = bed_of(report, beds[1])
    assert empty["current"] is None and empty["next"] is None and empty["rows"] == []
    assert not db.dirty and not db.new


def test_activated_plan_is_shown_once_with_its_transplant_date(setup):
    db, beds, _, planting, plan, client = setup
    active, source = planting(), plan(nursery=7)
    source.status, source.planting_id = "activated", active.id
    db.commit()
    rows = bed_of(get(client), beds[0])["rows"]
    assert [(r["source"], r["id"]) for r in rows] == [("planting", active.id)]
    assert rows[0]["transplant_date"] == rows[0]["field_start"] == str(source.transplant_date)


def test_overdue_harvest_until_first_picking(setup):
    db, beds, _, planting, _, client = setup
    active = planting()
    active.sowing_date, active.expected_harvest_date, active.predicted_harvest_end = day(-40), day(-4), day(-1)
    db.commit()
    row = bed_of(get(client), beds[0])["current"]
    assert row["days_to_harvest"] == -4 and row["first_harvest_on"] is None
    assert row["free_from"] is None  # still growing, so the old estimate is not a release date
    db.add(Harvest(farm_id=1, bed_id=beds[0].id, planting_id=active.id, harvest_date=day(-2), quantity_kg=1, quality="good"))
    db.commit()
    assert bed_of(get(client), beds[0])["current"]["first_harvest_on"] == str(day(-2))


def test_repeated_harvest_without_duration_has_no_free_date(setup):
    db, beds, variety, planting, _, client = setup
    planting()
    variety.harvest_methods = "outer_leaves"
    db.commit()
    assert bed_of(get(client), beds[0])["current"]["free_from"] is None


def test_clash_with_the_growing_crop_is_flagged(setup):
    db, beds, _, planting, plan, client = setup
    active = planting()
    active.expected_bed_release_date = day(50)
    plan(start=20)
    db.commit()
    assert bed_of(get(client), beds[0])["next"]["clash"] is True


def test_other_farm_and_cancelled_records_are_hidden(setup):
    db, beds, _, planting, plan, client = setup
    planting().farm_id = 2
    plan().status = "cancelled"
    db.commit()
    assert bed_of(get(client), beds[0])["rows"] == []


def test_csv_filters_by_bed_and_escapes_formulas(setup):
    db, beds, _, planting, plan, client = setup
    planting(); plan(start=60)
    beds[0].name = "=1+1"
    db.commit()
    response = client.get(f"/api/planning/bed-timeline.csv?bed_id={beds[0].id}")
    assert response.status_code == 200 and response.text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))
    assert len(rows) == 3 and all(len(r) == len(rows[0]) for r in rows)
    assert rows[1][0] == "'=1+1"
    other = client.get(f"/api/planning/bed-timeline.csv?bed_id={beds[1].id}")
    assert len(other.text.strip().splitlines()) == 1
    assert client.get("/api/planning/bed-timeline.csv?bed_id=999").status_code == 404
