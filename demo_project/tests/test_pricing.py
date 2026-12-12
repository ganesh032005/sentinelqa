from shopcart.pricing import add_tax, apply_discount, bulk_discount_rate


def test_add_tax():
    assert add_tax(200.0) == 236.0


def test_discount_quarter():
    assert apply_discount(80.0, 25.0) == 60.0


def test_bulk_tier_boundaries():
    assert bulk_discount_rate(49) == 0.05
    assert bulk_discount_rate(50) == 0.10
