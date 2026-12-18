#!/usr/bin/env python3
"""Runs every test of the danger reviewer: the test_dc_*.py files in tests/ (Python 3.9+, standard library only).

Run:  python test_danger_classify.py            (all tests)
      python test_danger_classify.py -v         (one line per test)
One file alone:  python tests/test_dc_git.py
The tests use an inline demo adapter and the shipped example adapter; they read and write nothing outside a
temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent / "tests"

if __name__ == "__main__":
    sys.argv[1:1] = ["discover", "-s", str(TESTS), "-p", "test_dc_*.py"]
    unittest.main(module=None)
