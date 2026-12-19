import unittest

from app import inventory


class InventoryTests(unittest.TestCase):
    def test_count(self):
        assert inventory.count([1, 2]) == 2
