import json
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.agronomic_types import agronomic_type_for
from app.database import Base, get_db
from app.master_data_service import serialize_master_data, synchronize_master_data
from app.migrations import add_variety_agronomic_type
from app.models import Bed, Crop, CropPlan, Farm, Harvest, Planting, Supplier, Variety
from app.seed import seed_database
from app.seed_forecast_routes import _allocate_lots, router as forecast_router
from app.seed_inventory_routes import router as inventory_router
from app.seed_ops_routes import router as ops_router
from app.seed_purchase_routes import router as purchase_router

RED = "Hrastov list rdeč"
GREEN = "Hrastov list zelen"


def variety(name, **values):
    return Variety(name=name, days_to_harvest=50, days_spring=50, days_summer=45,
                   days_autumn=60, days_winter=80, **values)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture
def farm(db):
    lettuce = Crop(name="Solata", family="Asteraceae", category="Listnata")
    lettuce.varieties = [variety("Red Saladbowl", agronomic_type=RED, seed_rate_g_m2=2)]
    bed = Bed(farm_id=1, name="A1", width_m=1, length_m=10)
    db.add_all([Farm(id=1, name="Kmetija"), lettuce, bed, Supplier(farm_id=1, name="Amarant")])
    db.flush()
    return lettuce, lettuce.varieties[0], bed


def test_only_lettuce_cultivars_are_recognized():
    assert agronomic_type_for("Solata", " RED Saladbowl ") == RED
    assert agronomic_type_for("Baby leaf hrastov list", "Oaking") == GREEN
    assert agronomic_type_for("Paradižnik", "Piro") is None
    assert agronomic_type_for("Solata", None) is None


def test_upgrade_types_existing_records_without_replacing_them(db, farm):
    lettuce, red, bed = farm
    lettuce.varieties += [variety("Green Saladbowl"), variety("Moja solata")]
    db.flush()
    db.add(CropPlan(farm_id=1, series_id="s1", bed_id=bed.id, crop_id=lettuce.id, variety_id=red.id,
                    sowing_date=date.today(), expected_harvest_date=date.today() + timedelta(days=50),
                    expected_yield_kg=1, status="planned"))
    db.commit()
    before = {item.name: item.id for item in lettuce.varieties}
    db.execute(text("ALTER TABLE varieties DROP COLUMN agronomic_type"))
    db.commit()

    add_variety_agronomic_type(db.connection())
    add_variety_agronomic_type(db.connection())
    db.commit()
    db.expire_all()
    seed_database(db)

    rows = {item.name: item for item in db.scalars(select(Variety).where(Variety.crop_id == lettuce.id))}
    assert rows["Red Saladbowl"].agronomic_type == RED
    assert rows["Green Saladbowl"].agronomic_type == GREEN
    assert rows["Moja solata"].agronomic_type is None
    assert {name: rows[name].id for name in before} == before
    assert db.scalar(select(CropPlan)).variety_id == before["Red Saladbowl"]


def test_plant_db_carries_the_type_and_old_files_keep_it(db, farm):
    _, red, _ = farm
    db.commit()
    payload = serialize_master_data(db)
    exported = payload["crops"][0]["varieties"][0]
    assert exported["agronomic_type"] == RED

    exported.pop("agronomic_type")
    synchronize_master_data(db, payload)
    assert red.agronomic_type == RED

    exported["agronomic_type"] = "Hrastov list bordo"
    payload["crops"][0]["varieties"].append({**exported, "name": "Green Saladbowl", "agronomic_type": None})
    synchronize_master_data(db, payload)
    assert red.agronomic_type == "Hrastov list bordo"
    assert {item.name: item.agronomic_type for item in red.crop.varieties}["Green Saladbowl"] == GREEN


def test_every_seed_view_returns_the_type_and_leaves_lots_alone(db, farm, tmp_path, monkeypatch):
    lettuce, red, bed = farm
    lettuce.name = "Baby leaf hrastov list"  # has a sowing rate in the seeding profiles
    red.agronomic_type = "Hrastov list bordo"
    today = date.today()
    db.add(CropPlan(farm_id=1, series_id="s1", bed_id=bed.id, crop_id=lettuce.id, variety_id=red.id,
                    sowing_date=today + timedelta(days=5), expected_harvest_date=today + timedelta(days=55),
                    expected_yield_kg=1, status="planned"))
    for _ in range(2):
        planting = Planting(farm_id=1, bed_id=bed.id, crop_id=lettuce.id, variety_id=red.id,
                            sowing_date=today - timedelta(days=60), expected_harvest_date=today, status="completed")
        planting.harvests = [Harvest(farm_id=1, bed_id=bed.id, harvest_date=today, quantity_kg=5, quality="A")]
        db.add(planting)
    db.commit()

    inventory = tmp_path / "seed.json"
    lots = [{"id": 1, "crop": "baby leaf hrastov list", "variety": "red saladbowl", "unit": "g", "quantity": 0, "supplier": "Amarant", "package_size": 5},
            {"id": 2, "crop": "Solata", "variety": "Red Salad Bowl", "unit": "g", "quantity": 3},
            {"id": 3, "crop": "Rukola", "variety": None, "unit": "g", "quantity": 3}]
    inventory.write_text(json.dumps({"schema_version": 1, "next_id": 4, "lots": lots, "transactions": []}), encoding="utf-8")
    original = inventory.read_bytes()
    monkeypatch.setenv("GROWMASTER_SEED_INVENTORY_FILE", str(inventory))

    app = FastAPI()
    for router in (forecast_router, inventory_router, ops_router, purchase_router):
        app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    def get(path):
        response = client.get(path)
        assert response.status_code == 200, response.text
        return response.json()

    # The catalogue wins over the built-in list; lots typed by hand still get the known type.
    assert [lot["agronomic_type"] for lot in get("/api/seed-inventory")["lots"]] == ["Hrastov list bordo", RED, None]
    for path, key in (("/api/seed-inventory/forecast", "items"), ("/api/seed-inventory/reservations", "items"),
                      ("/api/seed-inventory/purchase-drafts", "drafts"), ("/api/master-data/quality", "items"),
                      ("/api/agronomy/learning", "suggestions")):
        rows = get(path)[key]
        assert [(row["variety"], row["agronomic_type"]) for row in rows] == [("Red Saladbowl", "Hrastov list bordo")], path

    order = client.post("/api/seed-inventory/purchase-orders", json={
        "supplier_id": db.scalar(select(Supplier.id)), "crop": "Baby leaf hrastov list", "variety": "Red Saladbowl",
        "quantity": 5, "unit": "g", "unit_price_eur": 1})
    assert order.status_code == 201, order.text
    assert get("/api/seed-inventory/purchase-orders/open")["orders"][0]["agronomic_type"] == "Hrastov list bordo"
    assert inventory.read_bytes() == original


def test_reservations_and_drafts_match_the_forecast(db, farm, tmp_path, monkeypatch):
    lettuce, red, bed = farm
    today = date.today()

    def plan(days, transplant=None):
        db.add(CropPlan(farm_id=1, series_id=f"s{days}", bed_id=bed.id, crop_id=lettuce.id, variety_id=red.id,
                        sowing_date=today + timedelta(days=days), transplant_date=transplant,
                        expected_harvest_date=today + timedelta(days=days + 50), expected_yield_kg=1, status="planned"))

    plan(5)
    plan(20)
    plan(6, transplant=today + timedelta(days=30))
    db.commit()
    # Good for the first sowing only, so the second one (2 g/m2 x 10 m2 + 5 %) needs an order.
    lots = [{"id": 1, "crop": "Solata", "variety": "Red Saladbowl", "unit": "g", "quantity": 500, "package_size": 5,
             "expiry_date": str(today + timedelta(days=10))}]
    inventory = tmp_path / "seed.json"
    inventory.write_text(json.dumps({"schema_version": 1, "next_id": 2, "lots": lots}), encoding="utf-8")
    monkeypatch.setenv("GROWMASTER_SEED_INVENTORY_FILE", str(inventory))

    app = FastAPI()
    app.include_router(forecast_router)
    app.include_router(ops_router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    forecast = client.get("/api/seed-inventory/forecast").json()["items"]
    reserved = client.get("/api/seed-inventory/reservations").json()["items"]
    drafts = client.get("/api/seed-inventory/purchase-drafts").json()["drafts"]
    fields = ("shortage", "package_size", "packages_to_order", "order_quantity")
    for rows in (forecast, reserved, drafts):
        assert [[row[field] for field in fields] for row in rows] == [[21, 5, 5, 25]]
    assert (forecast[0]["required_quantity"], forecast[0]["status"]) == (42, "ORDER")
    assert (reserved[0]["reserved_quantity"], reserved[0]["status"]) == (42, "ORDER")
    assert (reserved[0]["physical_quantity"], reserved[0]["free_quantity"]) == (500, -21)


def test_stock_that_exactly_covers_the_need_has_no_shortage():
    sowings = [{"sowing_date": date(2027, 3, day), "required_quantity": 12.6} for day in (1, 2, 3)]
    assert _allocate_lots([{"id": 1, "unit": "g", "quantity": 37.8}], sowings, "g")["shortage"] == 0
