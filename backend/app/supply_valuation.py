"""Moving weighted-average valuation without rewriting historical usage costs."""
from datetime import date
from decimal import Decimal


def remaining_unit_cost(
    stock_quantity: float,
    receipts: list[tuple[date, int, float, float]],
    usages: list[tuple[date, int, float, float]],
) -> float | None:
    """Replay dated receipts and usage quantities, valuing only remaining stock.

    Opening stock has no price field in older backups. Preserve the existing
    convention of using the first received price, or the first manual usage
    price when there are no receipts. Receipts precede usages on the same day
    because the schema does not record a receipt time.
    """
    if stock_quantity <= 0:
        return None
    receipts = sorted(receipts)
    usages = sorted(usages)
    if not receipts and not usages:
        return None
    def number(value):
        return Decimal(str(value))
    opening = number(stock_quantity) + sum(
        (number(row[2]) for row in usages), Decimal(0)
    ) - sum((number(row[2]) for row in receipts), Decimal(0))
    # Three-decimal stock rounding can leave a tiny reconstruction residual.
    quantity = max(Decimal(0), opening)
    initial_price = receipts[0][3] if receipts else usages[0][3]
    value = quantity * number(initial_price)
    events = [(day, 0, key, amount, price) for day, key, amount, price in receipts]
    events += [(day, 1, key, amount, price) for day, key, amount, price in usages]
    for _, kind, _, amount, price in sorted(events):
        amount = number(amount)
        if kind == 0:
            quantity += amount
            value += amount * number(price)
        else:
            # Backdated entries may place consumption before its receipt.
            # Require an explicit cost rather than silently inventing stock.
            if amount > quantity + Decimal("0.0005"):
                return None
            remaining = max(Decimal(0), quantity - amount)
            if quantity > 0:
                value = value * remaining / quantity
            quantity = remaining
    if quantity <= 0:
        return None
    return round(float(value / quantity), 4)
