from datetime import date

import pytest

from app.supply_valuation import remaining_unit_cost


def day(value):
    return date(2026, 10, value)


def test_consumed_old_batch_does_not_reduce_new_batch_cost():
    assert remaining_unit_cost(
        10, [(day(1), 1, 10, 1), (day(3), 2, 10, 3)],
        [(day(2), 1, 10, 1)],
    ) == 3


def test_partial_consumption_weights_only_remaining_units():
    assert remaining_unit_cost(
        15, [(day(1), 1, 10, 1), (day(3), 2, 10, 3)],
        [(day(2), 1, 5, 1)],
    ) == pytest.approx(2.3333)


def test_usage_after_receipts_preserves_moving_average():
    assert remaining_unit_cost(
        10, [(day(1), 1, 10, 1), (day(2), 2, 10, 3)],
        [(day(3), 1, 10, 2)],
    ) == 2


def test_opening_stock_preserves_first_receipt_price_convention():
    assert remaining_unit_cost(4, [(day(1), 1, 3, 4.5)], []) == 4.5


def test_manual_opening_stock_price_can_be_reused():
    assert remaining_unit_cost(5, [], [(day(1), 1, 5, 2.5)]) == 2.5


def test_manual_usage_cost_does_not_revalue_remaining_inventory():
    assert remaining_unit_cost(
        5, [(day(1), 1, 10, 3)], [(day(2), 1, 5, 7)],
    ) == 3


def test_unvalued_and_empty_stock_have_no_invented_price():
    assert remaining_unit_cost(10, [], []) is None
    assert remaining_unit_cost(0, [(day(1), 1, 10, 3)], [(day(2), 1, 10, 3)]) is None


def test_zero_cost_opening_stock_remains_zero():
    assert remaining_unit_cost(5, [], [(day(1), 1, 5, 0)]) == 0



def test_backdated_consumption_requires_explicit_cost_when_history_is_inconsistent():
    assert remaining_unit_cost(
        5, [(day(3), 1, 10, 3)], [(day(1), 1, 5, 3)],
    ) is None


def test_same_day_receipts_are_applied_before_usages():
    assert remaining_unit_cost(
        10, [(day(1), 1, 10, 1), (day(1), 2, 10, 3)],
        [(day(1), 1, 10, 2)],
    ) == 2
