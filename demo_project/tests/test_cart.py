from shopcart.cart import Cart, build_order, cart_total


def test_cart_add_and_count():
    c = Cart()
    c.add("pen", 2)
    c.add("pen")
    assert c.item_count() == 3


def test_cart_total():
    assert cart_total([10.0, 2.5], [1, 4]) == 20.0


def test_build_order_twice_is_independent():
    assert build_order(["pen"]) == ["pen"]
    assert build_order(["book"]) == ["book"]
