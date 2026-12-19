"""Protect the separate, read-only path for collecting historical evidence."""
from pathlib import Path
import subprocess
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


class ReferenceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.runner = (WORKFLOWS / "performance-run.yml").read_text()
        self.reference = (WORKFLOWS / "performance-reference.yml").read_text()

    def test_reference_has_no_publication_or_certificate_input(self):
        self.assertIn("workflow_dispatch:", self.reference)
        self.assertIn("contents: read", self.reference)
        self.assertIn("reference: true", self.reference)
        self.assertIn("candidate_sha: ${{ github.sha }}", self.reference)
        self.assertIn("cache_disabled: true", self.reference)
        for token in ("workflow_call", "pull_request", "certify:", "publish:", "write", "secrets.",
                      "release_candidate", "performance_certification"):
            self.assertNotIn(token, self.reference)

    def test_scope_and_caller_are_checked_before_routing(self):
        gate = self.runner.split("  benchmark:\n", 1)[1].split("    runs-on:", 1)[0]
        for rule in ("github.event_name == 'workflow_dispatch'", "github.ref_protected",
                     "github.repository_id == '1482597314'", "github.ref == 'refs/heads/main'",
                     "inputs.candidate_sha == github.sha", "inputs.certify != inputs.reference",
                     "inputs.cache_disabled", "!inputs.cache_write",
                     "vars.LOOTPROXY_CERTIFICATION_RUNNER != ''", "vars.LOOTPROXY_CERTIFICATION_IMAGE != ''"):
            self.assertIn(rule, gate)
        for mode, caller in (("reference", "reference"), ("certify", "certification")):
            self.assertIn("inputs." + mode + " && github.workflow_ref == format('{0}/.github/workflows/"
                          "performance-" + caller + ".yml@refs/heads/main', github.repository)", gate)
        self.assertIn("if: inputs.reference\n", self.runner)
        self.assertIn("if: inputs.certify\n", self.runner)
        self.assertIn("!inputs.certify && !inputs.reference && !cancelled()", self.runner)

    def test_controlled_worker_must_match_before_checkout(self):
        before = self.runner.split("      - uses: actions/checkout@", 1)[0]
        script = before.split("        run: |\n")[-1]
        env = dict(APPROVED_RUNNER="runner-1", ACTUAL_RUNNER="runner-1", RUNNER_ENVIRONMENT="self-hosted",
                   RUNNER_OS="Linux", APPROVED_IMAGE="image-1", ImageVersion="image-1")
        import tempfile
        with tempfile.TemporaryDirectory() as work:
            for field in [None, *env]:
                with self.subTest(field=field):
                    actual = env if field is None else {**env, field: "unexpected"}
                    result = subprocess.run(["bash", "-c", script], env=actual, cwd=work, capture_output=True)
                    self.assertEqual(result.returncode == 0, field is None)
            (Path(work) / ".leftover").touch()
            self.assertNotEqual(subprocess.run(["bash", "-c", script], env=env, cwd=work,
                                               capture_output=True).returncode, 0)
