from shopcart.shipping import shipping_cost


def test_standard_shipping():
    assert shipping_cost(2.0) == 70.0
