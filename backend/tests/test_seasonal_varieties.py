from datetime import date
from types import SimpleNamespace as NS

import pytest

from app.models import Crop
from app.planting_advisor import best_variety, season_varieties
from app.seed_inventory_service import create_lot, stocked_varieties
from test_succession import setup

DAYS = lambda variety, day: variety.days


def cultivar(number, name, months, heat="srednja", cold="srednja", days=40):
    return NS(id=number, name=name, outdoor_months=months, protected_months=months, heat_tolerance=heat, cold_tolerance=cold, days=days)


def crop(*varieties):
    return NS(name="Solata", category="Y", family="Asteraceae", varieties=list(varieties))


@pytest.fixture(autouse=True)
def inventory(tmp_path, monkeypatch):
    monkeypatch.setenv("GROWMASTER_SEED_INVENTORY_FILE", str(tmp_path / "seed.json"))


def test_summer_prefers_heat_tolerance_over_speed():
    fast, heat = cultivar(1, "Hitra", "4,7", days=40), cultivar(2, "Poletna", "4,7", heat="visoka", days=45)
    assert best_variety(crop(fast, heat), date(2030, 7, 10), DAYS) is heat
    assert best_variety(crop(fast, heat), date(2030, 4, 10), DAYS) is fast


def test_seed_on_hand_wins_but_never_out_of_season():
    heat, stocked = cultivar(1, "Poletna", "7", heat="visoka"), cultivar(2, "Domača", "7")
    spring = cultivar(3, "Pomladna", "4")
    seed = {("solata", "domača"), ("solata", "pomladna")}
    assert best_variety(crop(heat, stocked, spring), date(2030, 7, 10), DAYS, "outdoor", seed) is stocked


def test_season_list_orders_by_months_then_climate_and_leaves_gaps_empty():
    rows = season_varieties(crop(
        cultivar(1, "Avgustovska", "8", heat="visoka", days=20), cultivar(2, "Vse poletje", "6,7,8", days=50),
        cultivar(3, "Vroča", "6,7,8", heat="visoka", days=60)), (6, 7, 8), DAYS)
    assert [row["variety"] for row in rows] == ["Vroča", "Vse poletje", "Avgustovska"]
    assert rows[0]["months"] == [6, 7, 8] and rows[0]["reasons"] == ["dobro prenaša vročino"]
    assert season_varieties(crop(cultivar(1, "Pomladna", "4")), (6, 7, 8), DAYS) == []


def test_stock_reads_only_lots_with_seed(tmp_path):
    assert stocked_varieties() == frozenset()
    create_lot({"crop": "Rukola", "variety": "Coltivata", "unit": "g", "quantity": 50})
    create_lot({"crop": "Rukola", "variety": "Astro", "unit": "g", "quantity": 0})
    create_lot({"crop": "Rukola", "unit": "g", "quantity": 5})
    assert stocked_varieties() == {("rukola", "coltivata")}
    (tmp_path / "seed.json").write_text("{")
    assert stocked_varieties() == frozenset()


def test_endpoint_reports_seasons_and_monthly_choice(setup):
    db, *_, client = setup
    db.query(Crop).one().varieties[0].outdoor_months = "4,5,9"
    db.commit()
    data = client.get("/api/planning/seasonal-varieties").json()
    row = data["crops"][0]
    assert [season["label"] for season in data["seasons"]] == ["Pomlad", "Poletje", "Jesen"]
    assert row["seasons"]["spring"][0]["months"] == [4, 5] and row["seasons"]["summer"] == []
    assert set(row["by_month"]) == {"4", "5", "9"} and row["wanted"] is False
    assert client.get("/api/planning/seasonal-varieties?location=x").status_code == 422
