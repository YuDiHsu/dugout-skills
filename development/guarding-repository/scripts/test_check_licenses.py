#!/usr/bin/env python3
"""Tests for check_licenses.py (Python 3.9+, standard library only).

Run:  python test_check_licenses.py [-v]
Every test fabricates package metadata (`*.dist-info/METADATA`) in a temporary folder and puts it on PYTHONPATH of the
script's subprocess; the real installed packages are never consulted for the names used here.
Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check_licenses.py"


class LicensesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.site = self.dir / "site"
        self.site.mkdir()

    def package(self, name: str, *headers: str) -> None:
        info = self.site / f"{name.replace('-', '_')}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("\n".join(["Metadata-Version: 2.1", f"Name: {name}", "Version: 1.0", *headers]) + "\n", encoding="utf-8")

    def run_check(self, *extra: str):
        env = {**os.environ, "PYTHONPATH": str(self.site)}
        return subprocess.run([sys.executable, str(SCRIPT), *extra], cwd=str(self.dir), env=env, capture_output=True, text=True, encoding="utf-8")

    def requirements(self, *lines: str) -> str:
        f = self.dir / "requirements.txt"
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(f)

    def exceptions(self, mapping: dict) -> str:
        f = self.dir / "exceptions.json"
        f.write_text(json.dumps({"exceptions": mapping}), encoding="utf-8")
        return str(f)

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--requirements", r.stdout)

    def test_allowed_licences_pass(self) -> None:
        self.package("fake-okmit", "License-Expression: MIT")
        self.package("fake-okclass", "Classifier: License :: OSI Approved :: Apache Software License")
        self.package("fake-okraw", "License: BSD 3-Clause")
        r = self.run_check("--requirements", self.requirements("fake-okmit==1.0", "fake-okclass==1.0", "fake-okraw==1.0", "# comment", "-r other.txt"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("checked=3", r.stdout)
        self.assertIn("fail=0", r.stdout)

    def test_unlisted_licence_fails(self) -> None:
        self.package("fake-weird", "License-Expression: Proprietary")
        r = self.run_check("--package", "fake-weird")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL fake-weird: Proprietary", r.stdout)

    def test_deny_overrides_allow(self) -> None:
        self.package("fake-copyleft", "License-Expression: MIT OR GPL-3.0")
        r = self.run_check("--package", "fake-copyleft")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL fake-copyleft", r.stdout)

    def test_no_licence_metadata_fails(self) -> None:
        self.package("fake-nolicence")
        r = self.run_check("--package", "fake-nolicence")
        self.assertEqual(r.returncode, 1)
        self.assertIn("(no licence metadata)", r.stdout)

    def test_exception_is_reported_not_failed(self) -> None:
        self.package("fake-weird", "License-Expression: Proprietary")
        r = self.run_check("--package", "fake-weird", "--exceptions", self.exceptions({"Fake_Weird": "vendor approved"}))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("EXCEPTION fake-weird: Proprietary", r.stdout)
        self.assertIn("exceptions=1", r.stdout)

    def test_name_normalisation(self) -> None:
        self.package("fake-pkg", "License-Expression: MIT")
        r = self.run_check("--requirements", self.requirements("Fake_Pkg==1.0"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("checked=1", r.stdout)

    def test_not_installed_is_warned_not_failed(self) -> None:
        r = self.run_check("--package", "surely-not-installed-xyz")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("WARN not installed, not checked: surely-not-installed-xyz", r.stdout)
        self.assertIn("not_installed=1", r.stdout)

    def test_custom_allow_and_deny(self) -> None:
        self.package("fake-isc", "License-Expression: ISC")
        self.assertEqual(self.run_check("--package", "fake-isc").returncode, 1)
        self.assertEqual(self.run_check("--package", "fake-isc", "--allow", "ISC").returncode, 0)
        self.assertEqual(self.run_check("--package", "fake-isc", "--allow", "ISC", "--deny", "ISC").returncode, 1)

    def test_missing_requirements_file_does_not_pass(self) -> None:
        r = self.run_check("--requirements", str(self.dir / "absent.txt"))
        self.assertNotEqual(r.returncode, 0)

    def test_bad_option_exits_2(self) -> None:
        self.assertEqual(self.run_check("--bogus").returncode, 2)


if __name__ == "__main__":
    unittest.main()
