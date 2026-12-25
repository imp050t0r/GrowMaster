"""Exercise valuation through the purchasing and usage handlers."""
from datetime import date

from app import main
from app.models import Supplier, SupplyItem
from app.schemas import (
    PurchaseOrderCreate, PurchaseOrderReceive, SupplyUsageCreate,
)
from test_succession import setup


def test_replenishment_after_depletion_uses_new_cost(setup):
    db, beds, *_ = setup
    supplier = Supplier(farm_id=1, name="Valuation supplier")
    material = SupplyItem(farm_id=1, name="Seed", category="seed", unit="kg", stock_quantity=0)
    db.add_all([supplier, material])
    db.commit()

    def receive(day, price):
        order = main.create_purchase_order(PurchaseOrderCreate(
            supplier_id=supplier.id, order_date=date(2026, 10, day), payment_method="bank_transfer",
            items=[{"supply_item_id": material.id, "quantity": 10, "unit_price_eur": price}],
        ), db)
        main.receive_purchase_order(order["id"], PurchaseOrderReceive(received_on=date(2026, 10, day)), db)

    def use(day, quantity, **kwargs):
        return main.create_supply_usage(SupplyUsageCreate(
            supply_item_id=material.id, bed_id=beds[0].id,
            usage_date=date(2026, 10, day), quantity=quantity, **kwargs,
        ), db)

    receive(1, 1)
    old_usage = use(2, 10)
    assert old_usage["unit_cost_eur"] == 1
    assert material.stock_quantity == 0
    receive(3, 3)
    new_usage = use(4, 5)
    assert new_usage["unit_cost_eur"] == 3
    assert new_usage["total_cost_eur"] == 15
    assert material.stock_quantity == 5
    assert main.average_received_unit_cost(db, material.id) == 3
    assert old_usage["unit_cost_eur"] == 1
