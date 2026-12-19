import unittest

from app import greet


class GreetTests(unittest.TestCase):
    def test_greet(self):
        assert greet.greet("Ana") == "hello Ana"
