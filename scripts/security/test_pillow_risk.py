import unittest
from datetime import timedelta
from unittest.mock import patch

import pillow_risk as risk


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.issue = dict(id=risk.CVE, aliases=[risk.GHSA], fix_versions=[])
        self.package = dict(name="pillow", version="13.0.0", vulns=[self.issue])
        self.report = dict(dependencies=[self.package], fixes=[])
        self.advisory = dict(ghsa_id=risk.GHSA, cve_id=risk.CVE, severity="medium",
                             withdrawn_at=None, vulnerabilities=[dict(
                                 package=dict(ecosystem="pip", name="pillow"),
                                 first_patched_version=None)])
        self.pypi = {"info": {"version": "13.0.0"}}
        self.now = risk.END - timedelta(seconds=1)

    def state(self, code=1):
        return risk.audit_state(self.report, code, "pillow==13.0.0")

    def test_exact(self):
        self.assertEqual(self.state(), "review")
        self.assertTrue(risk.current(self.advisory, self.pypi, self.now))

    def test_clean_and_scanner_failure(self):
        self.package["vulns"] = []
        self.assertEqual(self.state(0), "clean")
        self.assertEqual(self.state(), "block")
        self.assertEqual(self.state(2), "block")

    def test_second_issue(self):
        self.report["dependencies"].append(dict(name="other", version="1", vulns=[self.issue]))
        self.assertEqual(self.state(), "block")

    def test_scope(self):
        for key, value in (("name", "another"), ("version", "12.0.0"), ("skip_reason", "failed")):
            with patch.dict(self.package, {key: value}):
                self.assertEqual(self.state(), "block")
        for key, value in (("id", "other"), ("aliases", []), ("fix_versions", ["13.1.0"])):
            with patch.dict(self.issue, {key: value}):
                self.assertEqual(self.state(), "block")

    def test_expiry_and_release(self):
        self.assertFalse(risk.current(self.advisory, self.pypi, risk.END))
        self.pypi["info"]["version"] = "13.0.1"
        self.assertFalse(risk.current(self.advisory, self.pypi, self.now))

    def test_advisory_changes(self):
        for key, value in (("severity", "high"), ("withdrawn_at", "today"), ("ghsa_id", "other")):
            with patch.dict(self.advisory, {key: value}):
                self.assertFalse(risk.current(self.advisory, self.pypi, self.now))
        self.advisory["vulnerabilities"][0]["first_patched_version"] = "13.1.0"
        self.assertFalse(risk.current(self.advisory, self.pypi, self.now))

    def test_missing_direct_pin(self):
        self.assertEqual(risk.audit_state(self.report, 1, "pillow==13.0.0\nsetuptools==84.2.1"), "block")


if __name__ == "__main__":
    unittest.main()
