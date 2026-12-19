"""Exercise the actual identity probe guard and its first step without a runner."""
from pathlib import Path
import re
import subprocess
import unittest


class RunnerProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (Path(__file__).resolve().parents[1] /
                        ".github/workflows/runner-probe.yml").read_text()

    def test_only_the_protected_manual_main_route_is_allowed(self):
        workflow = self.workflow
        self.assertIn("permissions: {}", workflow)
        self.assertIn("group: lootproxy-performance", workflow)
        self.assertIn("labels: lootproxy-performance", workflow)
        for forbidden in ("pull_request", "workflow_call", "uses:", "checkout", "secrets.",
                          "contents: write", "release_candidate", "performance_certification"):
            self.assertNotIn(forbidden, workflow)
        guard = workflow.split("    if: >-\n", 1)[1].split("\n    runs-on:", 1)[0].strip()
        good = {"github.event_name": "workflow_dispatch", "github.repository_id": "1482597314",
                "github.ref": "refs/heads/main", "github.ref_protected": True,
                "github.workflow_ref": "owner/repo/.github/workflows/runner-probe.yml@refs/heads/main",
                "vars.LOOTPROXY_CERTIFICATION_RUNNER": "expected",
                "vars.LOOTPROXY_CERTIFICATION_IMAGE": "image-1"}

        def allows(context):
            for term in guard.split("&&"):
                term = term.strip().replace(
                    "format('{0}/.github/workflows/runner-probe.yml@refs/heads/main', github.repository)",
                    "'owner/repo/.github/workflows/runner-probe.yml@refs/heads/main'")
                if term == "github.ref_protected":
                    if not context[term]:
                        return False
                    continue
                match = re.fullmatch(r"([.\w]+) (==|!=) '([^']*)'", term)
                self.assertIsNotNone(match, term)
                if (context[match[1]] == match[3]) != (match[2] == "=="):
                    return False
            return True

        self.assertTrue(allows(good))
        for key in good:
            with self.subTest(key=key):
                self.assertFalse(allows({**good, key: False if key == "github.ref_protected" else ""}))
        for event in ("pull_request", "push", "workflow_call"):
            self.assertFalse(allows({**good, "github.event_name": event}))

    def test_mismatch_stops_before_tool_invocation(self):
        script = self.workflow.split("        run: |\n", 1)[1]
        guard = script.split("          # Identity accepted", 1)[0]
        self.assertNotEqual(script, guard)
        env = dict(APPROVED_RUNNER="r", RUNNER_NAME="r", RUNNER_KIND="self-hosted",
                   EXPECTED_IMAGE="ubuntu-1", ImageVersion="ubuntu-1", RUNNER_OS="Linux")
        for field in [None, *env]:
            case = env if field is None else {**env, field: "wrong"}
            result = subprocess.run(["bash", "-c", guard], env=case, capture_output=True)
            self.assertEqual(result.returncode == 0, field is None, field)
