"""Exercise certification against real temporary manifests and paired evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from ci_artifact import create_manifest, PINNED_UPSTREAM_REVISION
from performance_budget import identity
from performance_certification import configuration, verify_certificate, write_certificate
from performance_evaluator import load_pair
import test_ci_artifact as artifact_fixtures
import test_concurrency_evaluator as capacity_fixtures
import test_performance_evaluator as paired_fixtures
from test_statistical_policy import complete_harness, write_json


class CertificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        self.budget = self.root / "budget.json"
        self.candidate = "b"*40
        self.runner = "controlled-test"
        self.run_id = "1234"
        properties = self.root / "native/gradle.properties"
        properties.parent.mkdir(parents=True)
        properties.write_text("releaseVersion=0.2.0-rc.2\n")
        for relative in artifact_fixtures.EXPECTED_ARTIFACTS:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
        create_manifest(self.root, self.candidate, PINNED_UPSTREAM_REVISION)
        trials, network, env, paper, _ = paired_fixtures.EvaluatorTests().evidence()
        env.update(capacity_fixtures.ConcurrencyEvidenceTests().evidence()[1],
                   concurrency=None, fixture_sha256="c"*64, runner_image="controlled-image-1")
        for name, value in (("trials.json", trials), ("network.json", network),
                            ("environment.json", env), ("paper-build.json", paper)):
            write_json(self.evidence / name, value)
        complete_harness(self.evidence)
        # Literal reference series for this synthetic, constant-noise fixture.
        metrics = {name: {"baseline": [base]*3, "enabled": [enabled]*3}
                   for name, base, enabled in (
                       ("startup_ready_ms", 1000, 1100), ("reload_ready_ms", 500, 600),
                       ("steady_p95_mspt", 2, 2), ("steady_tps_loss", -20, -20),
                       ("post_gc_heap_bytes", 10000, 10000), ("post_gc_rss_kib", 1000, 1000),
                       ("peak_rss_kib", 2000, 2000))}
        self.config = {"schema": 1, "runner_name": self.runner, "profiles": [
            {"identity": identity(env), "references": [
                {"run_id": 1, "candidate": "a"*40, "metrics": metrics},
                {"run_id": 2, "candidate": "c"*40, "metrics": metrics}]}]}
        write_json(self.budget, self.config)
        write_json(self.evidence / "evaluation.json", load_pair(self.evidence, self.candidate, self.config))

    def issue(self, runner_environment="self-hosted", runner_name=None):
        return write_certificate(self.root, self.evidence, self.budget, self.candidate, self.run_id,
                                 self.runner, runner_name or self.runner, runner_environment)

    def verify(self, candidate=None, run_id=None, runner=None):
        return verify_certificate(self.root, self.evidence, self.budget,
                                  candidate or self.candidate, run_id or self.run_id, runner or self.runner)

    def test_exact_candidate_build_and_controlled_runner_certify(self):
        certificate = self.issue()
        self.assertEqual(certificate["statistical"], "pass")
        self.assertEqual(self.verify(), certificate)
        for kwargs in ({"candidate": "f"*40}, {"run_id": "5678"}, {"runner": "other"}):
            with self.subTest(kwargs=kwargs), self.assertRaises((RuntimeError, ValueError)):
                self.verify(**kwargs)

    def test_missing_certificate_or_modified_artifact_cannot_publish(self):
        with self.assertRaises(OSError):
            self.verify()
        self.issue()
        (self.root / artifact_fixtures.EXPECTED_ARTIFACTS[0]).write_bytes(b"modified")
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            self.verify()

    def test_hosted_or_wrong_runner_cannot_certify(self):
        for env, name in (("github-hosted", self.runner), ("self-hosted", "other")):
            with self.subTest(env=env, name=name), self.assertRaises(RuntimeError):
                self.issue(env, name)

    def test_noisy_regression_uncalibrated_and_failed_cleanup_cannot_certify(self):
        trials = json.loads((self.evidence / "trials.json").read_text())
        for case in ("noisy", "regression", "uncalibrated", "cleanup"):
            with self.subTest(case=case):
                import copy
                current = copy.deepcopy(trials)
                env = json.loads((self.evidence / "environment.json").read_text())
                original_env = dict(env)
                if case == "noisy":
                    current[0]["process_peak_rss_kib"] += 1
                elif case == "regression":
                    for row in current:
                        if row["enabled"]:
                            row["startup_ready_ms"] += 1
                elif case == "uncalibrated":
                    env["runner_image"] = "different"
                else:
                    write_json(self.evidence / "phases.json", [{"phase": "final-cleanup", "status": "failed"}])
                write_json(self.evidence / "trials.json", current)
                write_json(self.evidence / "environment.json", env)
                write_json(self.evidence / "evaluation.json", load_pair(self.evidence, self.candidate, self.config))
                with self.assertRaisesRegex(RuntimeError, "No valid calibrated PASS"):
                    self.issue()
                write_json(self.evidence / "environment.json", original_env)
                complete_harness(self.evidence)

    def test_no_approved_controlled_budget_blocks_preflight(self):
        write_json(self.budget, {"schema": 1, "runner_name": None, "profiles": []})
        with self.assertRaisesRegex(RuntimeError, "Certification unavailable"):
            configuration(self.budget, self.runner)

    def test_tampered_evaluation_or_budget_is_rejected(self):
        self.issue()
        evaluation = json.loads((self.evidence / "evaluation.json").read_text())
        evaluation["statistical"]["reason"] = "modified"
        write_json(self.evidence / "evaluation.json", evaluation)
        with self.assertRaisesRegex(RuntimeError, "differs from recomputed evidence"):
            self.verify()
        write_json(self.evidence / "evaluation.json", load_pair(self.evidence, self.candidate, self.config))
        self.budget.write_text(self.budget.read_text() + "\n")
        with self.assertRaisesRegex(RuntimeError, "Certificate does not match"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
