from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest

from app.main import create_crop_plan, rotation_preview
from app.models import Crop, Planting, Variety
from app.planting_advisor import best_variety, families_by_year, rotation_families, variety_seasonal_assessment
from app.schemas import CropPlanCreate, PlantingCreate
from app.successor_routes import next_crop_suggestions
from test_succession import setup

SOWING = date(2030, 5, 10)


def add_history(db, bed, crop, sowing, completed=None):
    db.add(Planting(farm_id=1, bed_id=bed.id, crop_id=crop.id, variety_id=crop.varieties[0].id,
                    sowing_date=sowing, expected_harvest_date=sowing + timedelta(days=60),
                    completed_on=completed, status="completed"))
    db.commit()


def add_crop(db, name, family, outdoor=None, protected=None, days=40):
    crop = Crop(name=name, family=family, category="Test"); db.add(crop); db.flush()
    db.add(Variety(crop_id=crop.id, name=name + " A", days_to_harvest=days, days_spring=days, days_summer=days,
                   days_autumn=days, days_winter=days, outdoor_months=outdoor, protected_months=protected))
    db.commit(); db.refresh(crop)
    return crop


def preview(db, bed, crop):
    return rotation_preview(PlantingCreate(crop_id=crop.id, variety_id=crop.varieties[0].id,
                                           bed_id=bed.id, sowing_date=SOWING), db)


@pytest.mark.parametrize("sowing,completed,warns", [
    (date(2029, 6, 1), None, True),
    (date(2026, 5, 10), None, True),   # Exactly four years ago.
    (date(2026, 5, 9), None, False),
    (date(2026, 3, 1), date(2026, 8, 1), True),  # The crop left the bed within four years.
])
def test_sowing_checks_family_for_four_years(setup, sowing, completed, warns):
    db, beds, *_ = setup
    cabbage, broccoli = add_crop(db, "Zelje T", "Brassicaceae"), add_crop(db, "Brokoli T", "Brassicaceae")
    add_history(db, beds[0], broccoli, sowing, completed)
    assert preview(db, beds[0], cabbage).requires_override is warns


def test_older_family_is_found_behind_many_newer_cycles(setup):
    db, beds, *_ = setup
    cabbage, broccoli = add_crop(db, "Zelje T", "Brassicaceae"), add_crop(db, "Brokoli T", "Brassicaceae")
    lettuce = add_crop(db, "Solata T", "Asteraceae")
    add_history(db, beds[0], broccoli, date(2027, 6, 1))
    for month in range(3, 10):
        add_history(db, beds[0], lettuce, date(2029, month, 1))
    result = preview(db, beds[0], cabbage)
    assert result.requires_override and "Brassicaceae" in result.message
    rows = next_crop_suggestions(beds[0].id, SOWING, 20, 5.0, db)["suggestions"]
    assert not next(r for r in rows if r["crop"] == "Zelje T")["rotation_safe"]


def test_unknown_history_is_stated_and_legacy_family_still_warns(setup):
    db, beds, *_ = setup
    cabbage = add_crop(db, "Zelje T", "Brassicaceae")
    assert "še ni" in preview(db, beds[0], cabbage).message
    beds[0].last_crop_family = "Brassicaceae"; db.commit()
    assert preview(db, beds[0], cabbage).requires_override


def test_years_are_grouped_newest_first():
    groups = families_by_year([(date(2030, 1, 1), {"S"}), (date(2029, 12, 31), {"A"}), (date(2028, 1, 1), {"B"}), (date(2020, 1, 1), {"C"})], SOWING)
    assert groups == [{"A"}, set(), {"B"}, set()]


def test_repeated_sowing_in_one_season_is_one_rotation_year(setup):
    db, beds, *_ = setup
    lettuce, cabbage = add_crop(db, "Solata T", "Asteraceae"), add_crop(db, "Zelje T", "Brassicaceae")
    add_history(db, beds[0], lettuce, date(2030, 3, 1), date(2030, 5, 1))
    result = preview(db, beds[0], lettuce)
    assert not result.requires_override and "tej sezoni" in result.message
    rows = {r["crop"]: r for r in next_crop_suggestions(beds[0].id, SOWING, 20, 5.0, db)["suggestions"]}
    assert rows["Solata T"]["rotation_safe"] and rows["Solata T"]["score"] > rows["Zelje T"]["score"]
    # An earlier year still counts, even when the family was also grown this season.
    add_history(db, beds[0], lettuce, date(2029, 6, 1))
    assert preview(db, beds[0], lettuce).requires_override


def test_plan_is_saved_with_a_rotation_warning_and_the_grower_decides(setup):
    db, beds, *_ = setup
    lettuce = add_crop(db, "Solata T", "Asteraceae")
    add_history(db, beds[0], lettuce, date(2029, 6, 1))
    make = lambda bed, day: create_crop_plan(CropPlanCreate(
        bed_id=bed.id, crop_id=lettuce.id, variety_id=lettuce.varieties[0].id, sowing_date=day, expected_yield_kg=1,
        succession_count=2, succession_interval_days=50), db)
    result = make(beds[0], SOWING)
    assert len(result["plans"]) == 2 and sum("odločitev je tvoja" in w for w in result["warnings"]) == 2
    assert not make(beds[1], SOWING)["warnings"]  # Two sowings in one season.
    assert any("odločitev je tvoja" in w for w in make(beds[1], date(2031, 5, 10))["warnings"])  # Earlier plans count.


def test_unlisted_mixture_counts_as_common_leaf_families():
    assert "Brassicaceae" in rotation_families("Baby leaf mešanica", "Mešanica", "Professional Mild Leaf Mix")
    assert rotation_families("Baby leaf mešanica", "Mešanica", "Azijska mešanica") == {"Brassicaceae"}


@pytest.mark.parametrize("month,score", [(5, 15), (3, 0), (12, -60)])
def test_variety_calendar_decides_the_season(month, score):
    variety = NS(outdoor_months="4,5", protected_months="3,4,5")
    assert variety_seasonal_assessment(NS(name="X", category="Y"), variety, date(2030, month, 1))[0] == score


def test_best_variety_prefers_season_over_speed_and_skips_mushrooms():
    fast = NS(id=1, name="Hitra", outdoor_months="8", protected_months="8", days=20)
    fits = NS(id=2, name="Pomladna", outdoor_months="5", protected_months="5", days=50)
    maturity = lambda v, day: v.days
    assert best_variety(NS(name="X", category="Y", family="Z", varieties=[fast, fits]), SOWING, maturity) is fits
    assert best_variety(NS(name="X", category="Y", family="Z", varieties=[fast]), SOWING, maturity) is None
    assert best_variety(NS(name="Gobe", category="Y", family="Pleurotaceae", varieties=[fits]), SOWING, maturity) is None


def test_next_crop_never_offers_out_of_season_varieties(setup):
    db, beds, *_ = setup
    add_crop(db, "Zimska T", "Aaceae", outdoor="12", protected="12")
    add_crop(db, "Majska T", "Baceae", outdoor="5", protected="5")
    add_crop(db, "Tunelska T", "Caceae", outdoor="6", protected="5")
    rows = {r["crop"]: r for r in next_crop_suggestions(beds[0].id, SOWING, 20, 5.0, db)["suggestions"]}
    assert "Majska T" in rows and "Zimska T" not in rows
    assert rows["Majska T"]["rating"] == "recommended"
    assert rows["Tunelska T"]["rating"] != "recommended" and rows["Tunelska T"]["warnings"]
