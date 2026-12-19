"""Prices for the shop."""

MAX_ITEMS = 10


def total(prices, tax_rate):
    """Sum of the prices with tax added, rounded to cents."""
    return round(sum(prices) * (1 + tax_rate), 2)


def apply_discount(price, percent):
    """Price after a percent discount; never below zero."""
    return round(max(price - price * percent / 100, 0.0), 2)


def add_item(cart, item):
    """A new cart with the item added; a cart holds at most MAX_ITEMS."""
    if len(cart) >= MAX_ITEMS:
        raise ValueError("cart is full")
    return cart + [item]
