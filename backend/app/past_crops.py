"""Crops grown before GrowMaster was used. They inform rotation only.

Kept apart from plantings so an approximate memory never becomes a sowing
record, a yield, a DTM learning sample or a line in the organic export.
"""
from calendar import monthrange
from datetime import date
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Bed, BedPastCrop, Crop

router = APIRouter()
FARM_ID = 1


def load_past_crops(db: Session, bed_id: int | None = None) -> list:
    """Planting-like rows accepted by planting_families_by_year."""
    query = select(BedPastCrop).where(BedPastCrop.farm_id == FARM_ID).options(joinedload(BedPastCrop.crop))
    if bed_id is not None:
        query = query.where(BedPastCrop.bed_id == bed_id)
    return [SimpleNamespace(id=row.id, bed_id=row.bed_id, status="completed", crop=row.crop,
                            variety=SimpleNamespace(name=None), sowing_date=row.ended_on, completed_on=row.ended_on)
            for row in db.scalars(query.order_by(BedPastCrop.ended_on.desc(), BedPastCrop.id.desc()))]


def serialize_past_crops(db: Session, bed_id: int) -> list[dict]:
    return [{"id": row.id, "crop_id": row.crop.id, "crop": row.crop.name, "family": row.crop.family,
             "year": row.completed_on.year, "month": row.completed_on.month} for row in load_past_crops(db, bed_id)]


class PastCropInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bed_ids: list[int] = Field(min_length=1, max_length=500)
    crop_id: int = Field(gt=0)
    year: int = Field(ge=2000, le=2100)
    month: int = Field(default=10, ge=1, le=12)


@router.post("/api/past-crops", status_code=201)
def add_past_crops(payload: PastCropInput, db: Session = Depends(get_db)) -> dict:
    crop = db.get(Crop, payload.crop_id)
    beds = db.scalars(select(Bed).where(Bed.farm_id == FARM_ID, Bed.id.in_(payload.bed_ids))).all()
    if crop is None or len(beds) != len(set(payload.bed_ids)):
        raise HTTPException(404, "Kultura ali gredica ne obstaja.")
    today = date.today()
    if (payload.year, payload.month) > (today.year, today.month):
        raise HTTPException(422, "Pretekla kultura ne more biti v prihodnosti.")
    ended_on = min(today, date(payload.year, payload.month, monthrange(payload.year, payload.month)[1]))
    existing = {(row.bed_id, row.ended_on.year, row.ended_on.month) for row in db.scalars(
        select(BedPastCrop).where(BedPastCrop.farm_id == FARM_ID, BedPastCrop.crop_id == crop.id))}
    added = [bed for bed in beds if (bed.id, payload.year, payload.month) not in existing]
    db.add_all(BedPastCrop(farm_id=FARM_ID, bed_id=bed.id, crop_id=crop.id, ended_on=ended_on) for bed in added)
    db.commit()
    skipped = len(beds) - len(added)
    return {"added": len(added), "skipped": skipped,
            "message": f"{crop.name} {payload.year}: vpisano, število gredic: {len(added)}."
                       + (f" Že vpisano: {skipped}." if skipped else "")}


@router.delete("/api/past-crops/{entry_id}")
def delete_past_crop(entry_id: int, db: Session = Depends(get_db)) -> dict:
    row = db.scalar(select(BedPastCrop).where(BedPastCrop.id == entry_id, BedPastCrop.farm_id == FARM_ID))
    if row is None:
        raise HTTPException(404, "Vnos ne obstaja.")
    db.delete(row)
    db.commit()
    return {"message": "Pretekla kultura je odstranjena."}
