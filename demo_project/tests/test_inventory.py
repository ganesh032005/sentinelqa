from shopcart.inventory import add_product, connect, find_product, restock


def test_find_product_with_apostrophe():
    conn = connect()
    add_product(conn, "O'Reilly Mug", 4)
    assert find_product(conn, "O'Reilly Mug") == ("O'Reilly Mug", 4)


def test_restock_existing():
    assert restock({"pen": 1}, "pen", 2) == {"pen": 3}


def test_restock_new_sku():
    assert restock({}, "ink", 5) == {"ink": 5}
