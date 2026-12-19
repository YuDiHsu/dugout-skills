import unittest

from shop import pricing


class DiscountTests(unittest.TestCase):
    def test_percent_is_taken_off_the_price(self):
        assert pricing.apply_discount(80.0, 25) == 60.0

    def test_discount_never_goes_below_zero(self):
        assert pricing.apply_discount(10.0, 150) == 0.0

    def test_no_discount_keeps_the_price(self):
        assert pricing.apply_discount(19.99, 0) == 19.99
