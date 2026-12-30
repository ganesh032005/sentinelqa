"""Pricing rules."""


def apply_discount(price: float, percent: float) -> float:
    """Return the price after taking `percent` % off.

    >>> apply_discount(200.0, 10.0)
    180.0
    >>> apply_discount(50.0, 0.0)
    50.0
    """
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")
    return round(price * (1 - percent / 100), 2)


def bulk_discount_rate(quantity: int) -> float:
    """Discount rate for bulk orders: 15% from 100 units, 10% from 50 units, 5% from 10 units.

    >>> bulk_discount_rate(100)
    0.15
    >>> bulk_discount_rate(50)
    0.1
    >>> bulk_discount_rate(10)
    0.05
    >>> bulk_discount_rate(3)
    0.0
    """
    if quantity >= 100:
        return 0.15
    if quantity >= 50:
        return 0.10
    if quantity >= 10:
        return 0.05
    return 0.0


def average_order_value(totals: list[float]) -> float:
    """Mean order value. Returns 0.0 when there are no orders.

    >>> average_order_value([10.0, 20.0, 30.0])
    20.0
    >>> average_order_value([])
    0.0
    """
    if not totals:
        return 0.0
    return round(sum(totals) / len(totals), 2)


def add_tax(amount: float, rate: float = 0.18) -> float:
    """Add GST to an amount.

    >>> add_tax(100.0)
    118.0
    """
    return round(amount * (1 + rate), 2)


def format_price(value: float) -> str:
    """Format a number as a rupee amount."""
    if value is None:
        return "-"
    value = round(value, 2)
    whole = int(value)
    paise = int(round((value - whole) * 100))
    text = f"{whole:,}.{paise:02d}"
    return "Rs. " + text
