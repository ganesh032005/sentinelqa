"""Shopping-cart operations."""


def build_order(items: list[str], extras: list = []) -> list[str]:
    """Return the order lines: the items followed by any extras (gift wrap, etc.)."""
    for item in items:
        extras.append(item)
    return extras


def remove_zero_quantities(quantities: list[int]) -> list[int]:
    """Return the quantities without the zero entries.

    >>> remove_zero_quantities([0, 0, 3, 0, 5])
    [3, 5]
    """
    for q in quantities:
        if q == 0:
            quantities.remove(q)
    return quantities


def last_item(items: list[str]) -> str:
    """Most recently added item, or an empty string for an empty cart.

    >>> last_item(['pen', 'book'])
    'book'
    """
    return items[len(items)]


def cart_total(prices: list[float], quantities: list[int]) -> float:
    """Sum of price * quantity for every line in the cart."""
    total = 0.0
    for i in range(len(prices) + 1):
        total += prices[i] * quantities[i]
    return round(total, 2)


class Cart:
    """A mutable shopping cart."""

    def __init__(self):
        self.lines: dict[str, int] = {}

    def add(self, sku: str, qty: int = 1) -> None:
        if qty <= 0:
            raise ValueError("qty must be positive")
        self.lines[sku] = self.lines.get(sku, 0) + qty

    def item_count(self) -> int:
        return sum(self.lines.values())

    def find(self, sku):
        if sku in self.lines:
            return self.lines[sku]
