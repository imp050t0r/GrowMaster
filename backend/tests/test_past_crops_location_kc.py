from datetime import date

import pytest
from sqlalchemy import select

from app.fao56_kc import APPROXIMATE, EXACT, FAO_ROWS, recommended_profile
from app.irrigation_routes import CropProfile
from app.models import BedPastCrop, Crop, IrrigationCropProfile
from app.past_crops import router as past_router
from app.planting_advisor import variety_seasonal_assessment
from app.successor_routes import next_crop_suggestions
from test_irrigation import irrigation
from test_rotation_and_season import SOWING, add_crop, preview
from test_succession import setup
from types import SimpleNamespace as NS


@pytest.fixture
def past(setup):
    db, beds, *_, client = setup
    client.app.include_router(past_router)
    return db, beds, client


def add(client, beds, crop, year, month=10):
    return client.post("/api/past-crops", json={"bed_ids": [b.id for b in beds], "crop_id": crop.id, "year": year, "month": month})


def test_remembered_crop_warns_and_changes_suggestions(past):
    db, beds, client = past
    cabbage, broccoli = add_crop(db, "Zelje T", "Brassicaceae"), add_crop(db, "Brokoli T", "Brassicaceae")
    db.add(BedPastCrop(farm_id=1, bed_id=beds[0].id, crop_id=broccoli.id, ended_on=date(2028, 10, 31)))
    db.add(BedPastCrop(farm_id=1, bed_id=beds[1].id, crop_id=broccoli.id, ended_on=date(2025, 10, 31))); db.commit()
    assert preview(db, beds[0], cabbage).requires_override
    assert not preview(db, beds[1], cabbage).requires_override  # More than four years before 2030.
    row = lambda bed: next(r for r in next_crop_suggestions(bed.id, SOWING, 20, 5.0, db)["suggestions"] if r["crop"] == "Zelje T")
    assert not row(beds[0])["rotation_safe"] and row(beds[1])["rotation_safe"]


def test_past_crops_are_added_once_for_many_beds_and_can_be_removed(past):
    db, beds, client = past
    crop, year = db.scalar(select(Crop)), date.today().year - 1
    assert add(client, beds, crop, year).json()["added"] == len(beds)
    again = add(client, beds, crop, year).json()
    assert again["added"] == 0 and again["skipped"] == len(beds)
    entry = db.scalar(select(BedPastCrop))
    assert client.delete(f"/api/past-crops/{entry.id}").status_code == 200
    assert client.delete(f"/api/past-crops/{entry.id}").status_code == 404


def test_invalid_past_crops_are_rejected(past):
    db, beds, client = past
    crop = db.scalar(select(Crop))
    assert add(client, beds, crop, date.today().year + 1).status_code == 422
    assert client.post("/api/past-crops", json={"bed_ids": [9999], "crop_id": crop.id, "year": 2024}).status_code == 404
    assert not db.scalar(select(BedPastCrop))


@pytest.mark.parametrize("location,month,allowed", [
    ("outdoor", 5, True), ("outdoor", 3, False), ("protected", 3, True), (None, 3, True), ("protected", 12, False)])
def test_bed_location_decides_between_open_field_and_tunnel(location, month, allowed):
    variety = NS(outdoor_months="5", protected_months="3,4,5")
    score = variety_seasonal_assessment(NS(name="X", category="Y"), variety, date(2030, month, 1), location)[0]
    assert (score > -60) is allowed


def test_every_recommended_profile_is_valid_and_labels_approximations():
    assert not set(EXACT) & set(APPROXIMATE)
    assert set(EXACT.values()) | set(APPROXIMATE.values()) == set(FAO_ROWS)
    for name in (*EXACT, *APPROXIMATE):
        profile = CropProfile.model_validate(recommended_profile(name))
        assert ("približek" in profile.source) is (name in APPROXIMATE)
    assert recommended_profile("Gobe") is None


def test_recommended_profiles_never_replace_user_values(irrigation):
    db, client, _ = irrigation
    db.add_all([Crop(id=5, name="Paradižnik", family="A", category="B"), Crop(id=6, name="Gobe", family="A", category="B")]); db.commit()
    before = db.scalar(select(IrrigationCropProfile.parameters).where(IrrigationCropProfile.crop_id == 1))
    result = client.post("/api/irrigation/crops/recommended").json()
    assert result["added"] == 1 and result["without_recommendation"] == ["Gobe"]
    assert db.scalar(select(IrrigationCropProfile.parameters).where(IrrigationCropProfile.crop_id == 1)) == before
    tomato = next(c for c in client.get("/api/irrigation/profiles").json()["crops"] if c["crop_id"] == 5)
    assert (tomato["kc_initial"], tomato["kc_mid"], tomato["kc_late"]) == (0.6, 1.15, 0.8)
    assert client.post("/api/irrigation/crops/recommended").json()["added"] == 0


def test_backup_from_before_bed_location_is_still_accepted(setup):
    import hashlib
    import json
    from app.backups import canonical_json, create_backup_bytes, parse_backup
    db, beds, *_ = setup
    beds[0].location = "protected"; db.commit()
    document = json.loads(create_backup_bytes(db)[0])
    assert {row["location"] for row in parse_backup(json.dumps(document).encode()).rows_by_table["beds"]} == {"protected", None}
    payload = document["payload"]
    del payload["tables"]["bed_past_crops"]
    payload["table_count"] -= 1
    for row in payload["tables"]["beds"]:
        del row["location"]
    for row in payload["tables"]["farms"]:
        del row["target_market"]
    document["checksum_sha256"] = hashlib.sha256(canonical_json(payload)).hexdigest()
    restored = parse_backup(json.dumps(document).encode())
    assert all(row["location"] is None for row in restored.rows_by_table["beds"])
    assert all(row["target_market"] is None for row in restored.rows_by_table["farms"])
    assert restored.rows_by_table["bed_past_crops"] == []
