"""Held-out tests: what the ShopCart functions should do according to their docstrings and the answer key.

SentinelQA and the LLM never see this file. It is run against the repaired code afterwards, to find out whether a
"verified" fix is really correct or only satisfies the tests that were visible during repair.
Each test is named test_<function>__<case>, so results can be grouped by function.
"""
import pytest
from shopcart import auth, cart, inventory, pricing, shipping


# ---- defects from the answer key
def test_apply_discount__values():
    assert pricing.apply_discount(80.0, 25.0) == 60.0
    assert pricing.apply_discount(19.99, 15.0) == 16.99
    assert pricing.apply_discount(10.0, 100.0) == 0.0


def test_apply_discount__rejects_bad_percent():
    for bad in (-1, 101):
        with pytest.raises(ValueError):
            pricing.apply_discount(10.0, bad)


@pytest.mark.parametrize("qty, rate", [(0, 0.0), (9, 0.0), (10, 0.05), (49, 0.05), (50, 0.10), (99, 0.10), (100, 0.15)])
def test_bulk_discount_rate__tiers(qty, rate):
    assert pricing.bulk_discount_rate(qty) == rate


def test_average_order_value__empty_and_mean():
    assert pricing.average_order_value([]) == 0.0
    assert pricing.average_order_value([10.0, 25.0]) == 17.5


def test_build_order__no_shared_state():
    assert cart.build_order(["pen"]) == ["pen"]
    assert cart.build_order(["book"]) == ["book"]


def test_build_order__items_come_before_extras():
    assert cart.build_order(["pen", "book"], ["gift wrap"]) == ["pen", "book", "gift wrap"]


def test_build_order__does_not_change_extras():
    extras = ["gift wrap"]
    cart.build_order(["pen"], extras)
    assert extras == ["gift wrap"]


def test_remove_zero_quantities__adjacent_zeros():
    assert cart.remove_zero_quantities([0, 0, 0, 3, 0, 0, 5]) == [3, 5]


def test_remove_zero_quantities__does_not_change_input():
    q = [0, 1, 0]
    cart.remove_zero_quantities(q)
    assert q == [0, 1, 0]


def test_last_item__values():
    assert cart.last_item(["pen", "book", "ink"]) == "ink"
    assert cart.last_item([]) == ""


def test_cart_total__values():
    assert cart.cart_total([10.0, 2.5, 1.0], [1, 4, 3]) == 23.0
    assert cart.cart_total([5.0], [2]) == 10.0
    assert cart.cart_total([], []) == 0.0


def test_find_product__no_injection():
    conn = inventory.connect()
    inventory.add_product(conn, "O'Reilly Mug", 4)
    assert inventory.find_product(conn, "O'Reilly Mug") == ("O'Reilly Mug", 4)
    assert inventory.find_product(conn, "x' OR '1'='1") is None


def test_restock__new_and_existing_sku():
    assert inventory.restock({"pen": 1}, "ink", 5) == {"pen": 1, "ink": 5}
    assert inventory.restock({"pen": 1}, "pen", 2) == {"pen": 3}


def test_sync_inventory__does_not_hide_errors():
    conn = inventory.connect()
    with pytest.raises(Exception):  # noqa: B017 - any visible error is fine
        inventory.sync_inventory(conn, [("pen", 1), ("pen", 2)])


def test_load_settings__parses_literals_only():
    assert auth.load_settings("{'theme': 'dark'}") == {"theme": "dark"}
    with pytest.raises(Exception):  # noqa: B017
        auth.load_settings("__import__('os').getcwd()")


def test_shipping_cost__standard():
    assert shipping.shipping_cost(2.0) == 70.0
    assert shipping.shipping_cost(0.5) == 47.5


def test_shipping_cost__express_doubles():
    assert shipping.shipping_cost(2.0, express=True) == 140.0


def test_estimate_delivery_days__values():
    # Only exact multiples: the docstring does not say how to round.
    assert [shipping.estimate_delivery_days(d) for d in (0, 500, 1000, 1500)] == [1, 1, 2, 3]


# ---- behaviour that was already right and must stay right
def test_add_tax__unchanged():
    assert pricing.add_tax(100.0) == 118.0
    assert pricing.add_tax(100.0, 0.05) == 105.0


def test_format_price__unchanged():
    assert pricing.format_price(1234.5) == "Rs. 1,234.50"
    assert pricing.format_price(None) == "-"


def test_format_amount__unchanged():
    assert shipping.format_amount(1234.5) == "Rs. 1,234.50"


def test_cart__unchanged():
    c = cart.Cart()
    c.add("pen", 2)
    c.add("pen")
    assert (c.item_count(), c.find("pen"), c.find("ink")) == (3, 3, None)
    with pytest.raises(ValueError):
        c.add("pen", 0)


def test_is_low_stock__unchanged():
    assert [inventory.is_low_stock(q) for q in (0, 5, 6)] == [True, True, False]


def test_classify_customer__unchanged():
    f = shipping.classify_customer
    assert f(60, 200000, 0, 1, "metro", False) == "platinum"
    assert f(60, 60000, 0, 5, "rural", True) == "gold"
    assert f(20, 30000, 0, 1, "metro", False) == "silver"
    assert f(1, 0, 5, 0, "rural", False) == "watch"
    assert f(1, 0, 0, 0, "rural", False) == "new"
