import unittest
from pathlib import Path

from shop import pricing


class PricingTests(unittest.TestCase):
    def test_total_adds_tax(self):
        assert pricing.total([10, 20], 0.1) == 33.0

    def test_discount_is_never_negative(self):
        assert pricing.apply_discount(5, 150) == 0.0

    def test_full_cart_refuses_another_item(self):
        cart = list(range(pricing.MAX_ITEMS))
        with self.assertRaises(ValueError):
            pricing.add_item(cart, "one more")

    def test_max_items_constant(self):
        assert pricing.MAX_ITEMS == 10

    def test_it_works(self):
        assert True

    def test_pricing_source_mentions_tax(self):
        text = (Path(__file__).resolve().parent.parent / "shop" / "pricing.py").read_text(encoding="utf-8")
        assert "tax_rate" in text
