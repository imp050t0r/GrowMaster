"""Till pickups and till returns must reach every money total exactly once."""
from datetime import date

import pytest

from app import main
from app.models import Harvest, Order
from app.schemas import CustomerCreate, OrderCreate, PosPickupCreate, RetailReturnCreate, RetailSaleCreate
from test_succession import setup

TODAY = date.today()


@pytest.fixture
def farm(setup):
    db, planting = setup[0], setup[3]()
    harvest = Harvest(farm_id=1, bed_id=planting.bed_id, planting_id=planting.id, harvest_date=TODAY,
                      quantity_kg=100, quality="A")
    db.add(harvest)
    db.commit()
    return db, harvest


def test_pickup_at_the_till_counts_once_and_leaves_no_debt(farm):
    db, harvest = farm
    customer = main.create_customer(CustomerCreate(
        name="Gostilna", customer_type="business", tax_number="12345678", address="Ulica 1"), db)
    order = main.create_order(OrderCreate(
        customer_id=customer["id"], order_date=TODAY, delivery_date=TODAY,
        items=[{"harvest_id": harvest.id, "quantity_kg": 10, "price_per_kg_eur": 5}]), db)
    main.pos_fulfill_order(order["id"], PosPickupCreate(client_event_id="pickup"), db)

    def check():
        db.expire_all()
        assert main.build_sales_report(db, TODAY, TODAY)["summary"]["total_eur"] == 50
        assert main.build_cash_flow(db, TODAY, TODAY)["summary"]["inflow_eur"] == 50
        assert main.list_receivables(TODAY, True, db)["items"] == []
        shown = main.list_orders(db)[0]
        assert (shown["status"], shown["payment_status"], shown["outstanding_eur"]) == ("picked_up", "paid", 0)

    check()
    # Pickups saved by older versions, or restored from an old backup, are corrected at startup.
    db.get(Order, order["id"]).status = "fulfilled"
    db.commit()
    assert main.build_sales_report(db, TODAY, TODAY)["summary"]["total_eur"] == 100
    main.mark_till_pickups(db)
    check()


def test_ordinary_delivery_is_not_treated_as_a_pickup(farm):
    db, harvest = farm
    customer = main.create_customer(CustomerCreate(name="Kupec"), db)
    order = main.create_order(OrderCreate(
        customer_id=customer["id"], order_date=TODAY, delivery_date=TODAY,
        items=[{"harvest_id": harvest.id, "quantity_kg": 10, "price_per_kg_eur": 5}]), db)
    main.update_order_status(order["id"], main.OrderStatusUpdate(status="fulfilled"), db)
    main.mark_till_pickups(db)
    assert db.get(Order, order["id"]).status == "fulfilled"


def test_till_return_lowers_revenue_in_every_profit_view(farm):
    db, harvest = farm
    sale = main.create_retail_sale(RetailSaleCreate(
        sale_date=TODAY, items=[{"harvest_id": harvest.id, "quantity_kg": 10, "price_per_kg_eur": 4}]), db)
    main.create_retail_return(RetailReturnCreate(
        return_date=TODAY,
        items=[{"retail_sale_item_id": sale["items"][0]["id"], "quantity_kg": 4, "return_to_stock": False}]), db)
    report = main.build_profitability_report(db, TODAY, TODAY)
    for row in (report["summary"], report["by_bed"][0], report["by_crop"][0]):
        assert (row["sold_kg"], row["net_revenue_eur"], row["profit_eur"]) == (6, 24, 24)
    bed = next(row for row in main.economics_by_bed(db) if row["bed_id"] == harvest.bed_id)
    assert (bed["revenue_eur"], bed["profit_eur"]) == (24, 24)
