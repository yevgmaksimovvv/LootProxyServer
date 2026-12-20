"""Keep public workflows on GitHub-hosted runners with read-only tokens."""
from pathlib import Path
import re
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


class RunnerProbeTests(unittest.TestCase):
    def test_no_public_runner_probe_or_controlled_runner_route(self):
        self.assertFalse((WORKFLOWS / "runner-probe.yml").exists())
        for path in WORKFLOWS.glob("*.yml"):
            with self.subTest(workflow=path.name):
                workflow = path.read_text()
                for token in ("runner-probe.yml", "self-hosted", "LOOTPROXY_CERTIFICATION_RUNNER",
                              "LOOTPROXY_CERTIFICATION_IMAGE"):
                    self.assertNotIn(token, workflow)
                for label in re.findall(r"(?m)^    runs-on:[ \t]*(.*)$", workflow):
                    self.assertEqual(label, "ubuntu-26.04", "Public jobs must use a static hosted label")

    def test_no_workflow_can_publish_releases(self):
        for path in WORKFLOWS.glob("*.yml"):
            with self.subTest(workflow=path.name):
                workflow = path.read_text()
                self.assertIn("\npermissions:\n  contents: read\n", workflow)
                self.assertNotRegex(workflow, r"(?m)^\s*[\w-]+:[ \t]*(?:write|write-all)\b")
                for token in ("publication_mode", "performance-release", "release_candidate.py", "gh release"):
                    self.assertNotIn(token, workflow)
