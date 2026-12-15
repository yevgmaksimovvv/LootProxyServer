"""Exercise certification against real temporary manifests and paired evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from ci_artifact import create_manifest, PINNED_UPSTREAM_REVISION
from performance_certification import configuration, verify_certificate, write_certificate
from performance_evaluator import load_pair
import test_ci_artifact as artifact_fixtures
import test_performance_evaluator as paired_fixtures
from test_statistical_policy import complete_harness, fixture_budget, paired_environment, write_json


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
        env = paired_environment(env)
        for name, value in (("trials.json", trials), ("network.json", network),
                            ("environment.json", env), ("paper-build.json", paper)):
            write_json(self.evidence / name, value)
        complete_harness(self.evidence)
        self.config = fixture_budget(env, self.runner)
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

    def test_hosted_cli_passes_noisy_evidence_and_strict_cli_rejects_it(self):
        import os
        import subprocess
        import sys
        trials = json.loads((self.evidence / "trials.json").read_text())
        trials[0]["process_peak_rss_kib"] += 1
        write_json(self.evidence / "trials.json", trials)
        command = [sys.executable, str(Path(__file__).with_name("performance_evaluator.py")),
                   "--results", str(self.evidence), "--candidate-sha", self.candidate,
                   "--budget", str(self.budget)]
        for strict in (False, True):
            with self.subTest(strict=strict):
                run = subprocess.run(command + (["--require-calibrated"] if strict else []),
                                     capture_output=True, text=True,
                                     env={**os.environ, "GITHUB_STEP_SUMMARY": ""})
                self.assertEqual(run.returncode, 1 if strict else 0, run.stdout + run.stderr)
                result = json.loads((self.evidence / "evaluation.json").read_text())
                self.assertEqual(result["operational"]["status"], "pass")
                self.assertEqual(result["statistical"]["status"], "noisy")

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
