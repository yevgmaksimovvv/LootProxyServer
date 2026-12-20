"""Ensure historical reference collection has no public workflow entry point."""
from pathlib import Path
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


class ReferenceWorkflowTests(unittest.TestCase):
    def test_reference_has_no_public_dispatch_or_reusable_input(self):
        self.assertFalse((WORKFLOWS / "performance-reference.yml").exists())
        for path in WORKFLOWS.glob("*.yml"):
            with self.subTest(workflow=path.name):
                self.assertNotIn("performance-reference.yml", path.read_text())

        runner = (WORKFLOWS / "performance-run.yml").read_text()
        for token in ("inputs.reference", "inputs.certify", "      reference:", "      certify:",
                      "performance_reference.py", "performance_certification.py",
                      "--require-calibrated", "statistical-certificate", "certificate.json"):
            with self.subTest(token=token):
                self.assertNotIn(token, runner)
