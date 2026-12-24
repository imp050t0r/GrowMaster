from datetime import date, timedelta

import pytest

from app.models import Farm
from app.fao56_kc import recommended_profile
from app.planting_advisor import repeated_harvest, picking_days
from app.south_asian_market import CROP_NAMES, SEASON_PRESETS, market_bonus
from app.south_asian_requested_crops import SOUTH_ASIAN_REQUESTED_CROPS
from app.succession import release_estimate
from app.successor_routes import next_crop_suggestions
from test_production_planner import END, START, prepare, request
from test_rotation_and_season import SOWING, add_crop, add_history
from test_succession import setup


def test_names_and_presets_are_complete():
    assert all(all(names.values()) and set(names) == {"en", "ne", "ne_latin", "hi", "hi_latin"} for names in CROP_NAMES.values())
    assert all(len(preset["crops"]) <= 10 for preset in SEASON_PRESETS)  # The planner accepts ten crops.
    for name in ("Methi", "Koriander", "Bamija", "Karela", "Lauki", "Redkev za liste", "Metlika"):
        assert "približek" in recommended_profile(name)["source"]
    added = {item["crop"] for item in SOUTH_ASIAN_REQUESTED_CROPS}
    assert {"Redkev za liste", "Metlika"} <= added


def test_demand_only_applies_to_the_chosen_market_and_respects_location():
    assert market_bonus(None, "Methi") == (0, None) and market_bonus("south_asian", "Brokoli") == (0, None)
    assert market_bonus("south_asian", "Methi")[0] == 15
    assert market_bonus("south_asian", "Karela", "outdoor")[0] < market_bonus("south_asian", "Karela", "protected")[0]


def test_market_setting_raises_demanded_crops_but_not_above_rotation(setup):
    db, beds, *_, client = setup
    methi, other = add_crop(db, "Methi", "Fabaceae"), add_crop(db, "Druga T", "Testaceae")
    score = lambda bed: {r["crop"]: r for r in next_crop_suggestions(bed.id, SOWING, 20, 5.0, db)["suggestions"]}
    before = score(beds[0])
    assert before["Methi"]["score"] == before["Druga T"]["score"]
    assert client.put("/api/planning/target-market", json={"target_market": "x"}).status_code == 422
    assert client.put("/api/planning/target-market", json={"target_market": "south_asian"}).json()["target_market"] == "south_asian"
    after = score(beds[0])
    assert after["Methi"]["score"] == after["Druga T"]["score"] + 15
    assert any("Raziskava trga" in reason for reason in after["Methi"]["reasons"])
    add_history(db, beds[1], methi, SOWING - timedelta(days=400))
    rows = score(beds[1])
    assert rows["Methi"]["score"] < rows["Druga T"]["score"] and not rows["Methi"]["rotation_safe"]
    client.put("/api/planning/target-market", json={"target_market": None})
    assert db.get(Farm, 1).target_market is None


def test_planner_proposes_fruit_crop_with_its_picking_period(setup):
    db, beds, _, _, new_plan, client = prepare(setup)
    crop = add_crop(db, "Karela", "Cucurbitaceae", outdoor="5,6", protected="5,6", days=50)
    variety = crop.varieties[0]
    variety.planting_method, variety.harvest_methods, variety.harvest_duration_days = "direct", "green_fruit", 40; db.commit()
    assert repeated_harvest(variety) and picking_days(variety) == 40
    row = request(client, [crop.id]).json()["proposals"][0]
    assert date.fromisoformat(row["occupied_until"]) == date.fromisoformat(row["predicted_harvest_end"]) + timedelta(days=40) <= END
    assert row["resowings"] == []
    assert not request(client, [crop.id], end=str(START + timedelta(days=70))).json()["proposals"]


def test_plan_release_includes_the_picking_period(setup):
    db, _, variety, _, new_plan, _ = setup
    row = new_plan(); db.commit()
    single, _ = release_estimate(row)
    variety.harvest_methods, variety.harvest_duration_days = "green_fruit", 30; db.commit()
    assert release_estimate(row) == (single + timedelta(days=30), "picking_period")


def test_fruit_crop_keeps_the_bed_even_when_a_variety_lists_only_the_first_harvest(setup):
    db, *_ = setup
    okra, cabbage = add_crop(db, "Bamija", "Malvaceae"), add_crop(db, "Zelje T", "Brassicaceae")
    for crop in (okra, cabbage):
        crop.varieties[0].harvest_methods = "full_size"
    db.commit()
    assert picking_days(okra.varieties[0]) == 60 and picking_days(cabbage.varieties[0]) == 0
    okra.varieties[0].harvest_duration_days = 25
    assert picking_days(okra.varieties[0]) == 25
