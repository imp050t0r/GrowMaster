"""Overlapping changes must not lose seed stock or sell the same crate twice."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import re
import time

from fastapi import HTTPException
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app import main, seed_inventory_service as seeds
from app.agronomy_admin_routes import LearningApply
from app.models import Harvest, Supplier
from app.schemas import (
    CustomerCreate, InventoryAdjustmentCreate, InventoryWriteOffCreate, OrderCreate, OrderStatusUpdate,
    PosPickupCreate, PurchaseOrderReceive, RetailReturnCreate, RetailSaleCreate, SaleCreate,
)
from app.seed_purchase_routes import (
    SeedPurchaseCreate, SeedPurchaseReceive, create_seed_purchase_order, receive_seed_purchase_order,
)
from test_succession import setup

TODAY = date.today()


@pytest.fixture
def seed_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GROWMASTER_SEED_INVENTORY_FILE", str(tmp_path / "seed.json"))


@pytest.fixture
def farm(setup):
    db, planting = setup[0], setup[3]()
    harvest = Harvest(farm_id=1, bed_id=planting.bed_id, planting_id=planting.id, harvest_date=TODAY,
                      quantity_kg=10, quality="A")
    db.add(harvest)
    db.commit()
    return db, harvest


def order(db, harvest):
    customer = main.create_customer(CustomerCreate(name=f"Kupec {time.time_ns()}"), db)
    return main.create_order(OrderCreate(
        customer_id=customer["id"], order_date=TODAY, delivery_date=TODAY,
        items=[{"harvest_id": harvest.id, "quantity_kg": 1, "price_per_kg_eur": 5}]), db)["id"]


def test_parallel_seed_lots_are_all_saved(seed_file, monkeypatch):
    load = seeds.load_inventory

    def slow_load():
        payload = load()
        time.sleep(0.02)
        return payload

    monkeypatch.setattr(seeds, "load_inventory", slow_load)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: seeds.create_lot({"crop": f"K{i}", "unit": "g", "quantity": 1}), range(16)))
    lots = load()["lots"]
    assert len(lots) == len({lot["id"] for lot in lots}) == 16


@pytest.mark.parametrize("action", ["sale", "order", "deliver", "pickup", "till sale", "write-off", "stocktake"])
def test_stock_is_locked_before_it_is_counted(farm, monkeypatch, action):
    """SQLite ignores row locks, so check the PostgreSQL statements and their order."""
    db, harvest = farm
    order_id = order(db, harvest) if action in {"deliver", "pickup"} else None
    line = {"harvest_id": harvest.id, "quantity_kg": 1}
    priced = {**line, "price_per_kg_eur": 5}
    seen = []
    execute = Session.execute

    def record(self, statement, *args, **kwargs):
        seen.append(str(statement.compile(dialect=postgresql.dialect())))
        return execute(self, statement, *args, **kwargs)

    scalar = Session.scalar

    def record_scalar(self, statement, *args, **kwargs):
        seen.append(str(statement.compile(dialect=postgresql.dialect())))
        return scalar(self, statement, *args, **kwargs)

    if action == "order":
        customer = main.create_customer(CustomerCreate(name="Kupec"), db)
    monkeypatch.setattr(Session, "execute", record)
    monkeypatch.setattr(Session, "scalar", record_scalar)
    {
        "sale": lambda: main.create_sale(SaleCreate(sale_date=TODAY, **priced), db),
        "order": lambda: main.create_order(OrderCreate(
            customer_id=customer["id"], order_date=TODAY, delivery_date=TODAY, items=[priced]), db),
        "deliver": lambda: main.update_order_status(order_id, OrderStatusUpdate(status="fulfilled"), db),
        "pickup": lambda: main.pos_fulfill_order(order_id, PosPickupCreate(client_event_id="p"), db),
        "till sale": lambda: main.create_retail_sale(RetailSaleCreate(sale_date=TODAY, items=[priced]), db),
        "write-off": lambda: main.create_inventory_write_off(InventoryWriteOffCreate(
            write_off_date=TODAY, reason="spoiled", items=[line]), db),
        "stocktake": lambda: main.create_inventory_adjustment(InventoryAdjustmentCreate(
            harvest_id=harvest.id, adjustment_date=TODAY, counted_kg=9, reason="stocktake"), db),
    }[action]()
    locks = [i for i, sql in enumerate(seen) if "FROM harvests" in sql and "FOR UPDATE" in sql]
    counts = [i for i, sql in enumerate(seen) if "sum(sales.quantity_kg)" in sql]
    assert locks and all(locks[0] < i for i in counts)
    if action in {"deliver", "pickup"}:
        assert any("FROM orders" in sql and "FOR UPDATE" in sql for sql in seen[:locks[0]])


def test_repeated_till_events_are_recognised_after_the_day_is_closed(farm):
    db, harvest = farm
    sale = main.create_retail_sale(RetailSaleCreate(
        sale_date=TODAY, items=[{"harvest_id": harvest.id, "quantity_kg": 5, "price_per_kg_eur": 4}]), db)
    write_off = InventoryWriteOffCreate(write_off_date=TODAY, reason="spoiled", client_event_id="w",
                                        items=[{"harvest_id": harvest.id, "quantity_kg": 1}])
    returned = RetailReturnCreate(return_date=TODAY, client_event_id="r",
                                  items=[{"retail_sale_item_id": sale["items"][0]["id"], "quantity_kg": 1}])
    main.create_inventory_write_off(write_off, db)
    main.create_retail_return(returned, db)
    main.close_business_day(main.DayCloseCreate(business_date=TODAY, opening_cash_eur=0, counted_cash_eur=0), db)
    assert main.create_inventory_write_off(write_off, db)["already_recorded"]
    assert main.create_retail_return(returned, db)["already_recorded"]
    with pytest.raises(HTTPException) as refused:
        main.create_inventory_write_off(write_off.model_copy(update={"client_event_id": "new"}), db)
    assert refused.value.status_code == 409


def test_seed_orders_are_received_only_where_a_lot_is_created(setup, seed_file):
    db = setup[0]
    supplier = Supplier(farm_id=1, name="Semena")
    db.add(supplier)
    db.commit()
    order_id = create_seed_purchase_order(SeedPurchaseCreate(
        supplier_id=supplier.id, crop="Rukola", variety="Astro", quantity=100, unit="g", unit_price_eur=0.1), db)["purchase_order_id"]
    with pytest.raises(HTTPException) as refused:
        main.receive_purchase_order(order_id, PurchaseOrderReceive(received_on=TODAY), db)
    assert refused.value.status_code == 409 and "PREVZEM SEMENA" in refused.value.detail
    db.rollback()
    receive_seed_purchase_order(order_id, SeedPurchaseReceive(received_on=TODAY), db)
    assert [lot["quantity"] for lot in seeds.list_lots()] == [100]


def test_learning_buttons_send_the_names_the_server_reads():
    source = (Path(__file__).resolve().parents[2] / "frontend/src/seedCenter.js").read_text(encoding="utf-8")
    fields = re.search(r'const field = useRate \? "(\w+)" : "(\w+)";', source).groups()
    assert {f"new_{field}" for field in fields} <= set(LearningApply.model_fields)
    assert "[`new_${field}`]: value" in source
