"""Shipping calculations."""


def shipping_cost(weight_kg: float, express: bool = False) -> float:
    """Rs. 40 base + Rs. 15 per kg; express doubles the cost."""
    # TODO: implement the new tariff
    raise NotImplementedError


def estimate_delivery_days(distance_km: float) -> int:
    """One day per 500 km, minimum 1."""
    pass


def format_amount(amount: float) -> str:
    """Format an amount in rupees."""
    if amount is None:
        return "-"
    amount = round(amount, 2)
    rupees = int(amount)
    paise = int(round((amount - rupees) * 100))
    s = f"{rupees:,}.{paise:02d}"
    return "Rs. " + s


def classify_customer(orders, total_spent, returns, member_years, region, newsletter):
    if orders > 50:
        if total_spent > 100000:
            if returns < 3:
                return "platinum"
            elif returns < 10:
                return "gold"
            else:
                return "watch"
        elif total_spent > 50000:
            if member_years > 3 and newsletter:
                return "gold"
            return "silver"
        else:
            return "silver"
    elif orders > 10:
        if region == "metro" and total_spent > 20000:
            return "silver"
        elif region == "metro" or newsletter:
            return "bronze"
        else:
            if member_years > 5:
                return "bronze"
            return "standard"
    else:
        if returns > orders:
            return "watch"
        if newsletter and member_years > 1:
            return "standard"
        return "new"
