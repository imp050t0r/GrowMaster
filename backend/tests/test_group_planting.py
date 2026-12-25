"""One entry sows several independent beds, or none of them."""
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select

from app.main import create_group_planting, create_planting, finish_planting
from app.models import Bed, IrrigationValveBed, IrrigationValveZone, Planting, Task
from app.schemas import GroupPlantingCreate, PlantingCreate
from test_rotation_and_season import SOWING, add_crop
from test_succession import setup


@pytest.fixture
def farm(setup):
    db, *_ = setup
    crop = add_crop(db, "Rukola G", "Brassicaceae", outdoor="3,4,5,6", protected="3,4,5,6", days=28)
    beds = [Bed(farm_id=1, name=f"G{i}", width_m=1, length_m=10, status="empty") for i in range(1, 6)]
    db.add_all(beds); db.commit()
    return db, crop, beds


def sow(db, crop, beds, **values):
    return create_group_planting(GroupPlantingCreate(crop_id=crop.id, variety_id=crop.varieties[0].id,
        bed_ids=[bed.id for bed in beds], sowing_date=SOWING, **values), db)


def count(db, beds):
    return db.scalar(select(func.count(Planting.id)).where(Planting.bed_id.in_([bed.id for bed in beds])))


def test_five_beds_get_their_own_planting_and_tasks(farm):
    db, crop, beds = farm
    result = sow(db, crop, beds)
    assert [item["bed"] for item in result["plantings"]] == ["G1", "G2", "G3", "G4", "G5"]
    ids = [item["id"] for item in result["plantings"]]
    assert all(bed.status == "growing" for bed in beds)
    assert db.scalar(select(func.count(Task.id)).where(Task.planting_id.in_(ids))) == 15
    finish_planting(ids[0], db)  # One bed is harvested; the other four keep growing.
    assert [bed.status for bed in beds] == ["empty"] + ["growing"] * 4


def test_one_occupied_bed_stops_the_whole_entry(farm):
    db, crop, beds = farm
    create_planting(PlantingCreate(crop_id=crop.id, variety_id=crop.varieties[0].id, bed_id=beds[2].id, sowing_date=SOWING), db)
    with pytest.raises(HTTPException) as error:
        sow(db, crop, beds, override_rotation=True)
    assert "G3" in error.value.detail["message"] and count(db, beds) == 1


def test_rotation_warning_names_beds_and_needs_confirmation(farm):
    db, crop, beds = farm
    beds[1].last_crop_family = "Brassicaceae"; db.commit()
    with pytest.raises(HTTPException) as error:
        sow(db, crop, beds)
    assert error.value.detail["code"] == "ROTATION_WARNING" and error.value.detail["beds"] == ["G2"]
    assert count(db, beds) == 0
    sow(db, crop, beds, override_rotation=True)
    rows = db.scalars(select(Planting).where(Planting.bed_id.in_([b.id for b in beds])).order_by(Planting.bed_id)).all()
    assert [row.rotation_override for row in rows] == [False, True, False, False, False]


def test_shared_valve_must_be_selected_whole(farm):
    db, crop, beds = farm
    zone = IrrigationValveZone(farm_id=1, controller_id="opensprinkler-1", station_number=0, name="Skupni")
    db.add(zone); db.flush()
    db.add_all([IrrigationValveBed(zone_id=zone.id, bed_id=bed.id) for bed in beds[:2]]); db.commit()
    with pytest.raises(HTTPException):
        sow(db, crop, beds[1:])
    assert count(db, beds) == 0
    assert len(sow(db, crop, beds)["plantings"]) == 5


def test_repeated_or_missing_beds_are_refused(farm):
    db, crop, beds = farm
    for selection in ([], [beds[0], beds[0]]):
        with pytest.raises(ValidationError):
            sow(db, crop, selection)
