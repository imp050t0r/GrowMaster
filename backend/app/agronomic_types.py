"""Agronomic type (what the grower plans) of known commercial cultivars."""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Crop, Variety

OAKLEAF_GREEN = "Hrastov list zelen"
OAKLEAF_RED = "Hrastov list rdeč"

LETTUCE_TYPES = {
    "green saladbowl": OAKLEAF_GREEN,
    "salad bowl": OAKLEAF_GREEN,
    "oaking": OAKLEAF_GREEN,
    "piro": OAKLEAF_GREEN,
    "panisse": OAKLEAF_GREEN,
    "green oakleaf": OAKLEAF_GREEN,
    "red saladbowl": OAKLEAF_RED,
    "red salad bowl": OAKLEAF_RED,
    "digitale": OAKLEAF_RED,
    "oscarde": OAKLEAF_RED,
    "red oakleaf": OAKLEAF_RED,
}


def agronomic_type_for(crop: str, variety: str | None) -> str | None:
    """Known type of a lettuce cultivar; the same name under another crop has none."""
    crop_name = crop.casefold()
    if "solata" not in crop_name and "hrastov list" not in crop_name:
        return None
    return LETTUCE_TYPES.get((variety or "").strip().casefold())


def agronomic_type_lookup(db: Session) -> Callable[[str, str | None], str | None]:
    """Type for seed records that store crop and cultivar as text instead of a variety id."""
    rows = db.execute(
        select(Crop.name, Variety.name, Variety.agronomic_type)
        .join(Variety.crop)
        .where(Variety.agronomic_type.is_not(None))
    )
    known = {(crop.casefold(), variety.casefold()): kind for crop, variety, kind in rows}
    return lambda crop, variety: (
        known.get((crop.casefold(), (variety or "").casefold())) or agronomic_type_for(crop, variety)
    )
