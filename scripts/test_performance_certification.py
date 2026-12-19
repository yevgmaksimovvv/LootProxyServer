"""Exercise certification and offline verification against deterministic raw evidence."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ci_artifact import create_manifest, PINNED_UPSTREAM_REVISION, sha256
from performance_certification import configuration, verify_certificate, write_certificate
from performance_evaluator import load_pair
from performance_replay import PAIRED_FILES, replay_evaluation
import test_ci_artifact as artifact_fixtures
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import fixture_budget, write_json


class CertificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        self.budget = self.root / "budget.json"
        self.candidate = "b" * 40
        self.runner = "controlled-test"
        image = patch.dict("os.environ", {"LOOTPROXY_CERTIFICATION_IMAGE": "controlled-image-1"})
        image.start()
        self.addCleanup(image.stop)
        self.run_id = "1234"
        self.run_attempt = "2"
        properties = self.root / "native/gradle.properties"
        properties.parent.mkdir(parents=True)
        properties.write_text("releaseVersion=0.2.0-rc.2\n")
        for relative in artifact_fixtures.EXPECTED_ARTIFACTS:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
        manifest = create_manifest(self.root, self.candidate, PINNED_UPSTREAM_REVISION)
        self.binding = {"candidate": self.candidate, "checkout": self.candidate,
                        "upstream": PINNED_UPSTREAM_REVISION, "build_manifest_sha256": sha256(manifest),
                        "run_id": self.run_id, "run_attempt": self.run_attempt,
                        "runner_name": self.runner, "runner_environment": "self-hosted"}
        env = write_fixture(self.evidence, self.binding)
        self.config = fixture_budget(env, self.runner)
        write_json(self.budget, self.config)
        self.evaluate()

    def evaluate(self):
        result = load_pair(self.evidence, self.candidate, self.config)
        write_json(self.evidence / "evaluation.json", result)
        return result

    def issue(self, runner_environment="self-hosted", runner_name=None):
        return write_certificate(self.root, self.evidence, self.budget, self.candidate, self.run_id,
                                 self.runner, runner_name or self.runner, runner_environment,
                                 run_attempt=self.run_attempt)

    def verify(self, candidate=None, run_id=None, runner=None, run_attempt=None):
        return verify_certificate(self.root, self.evidence, self.budget,
                                  candidate or self.candidate, run_id or self.run_id, runner or self.runner,
                                  run_attempt=run_attempt or self.run_attempt)

    def read(self, name):
        return json.loads((self.evidence / name).read_text(encoding="utf-8"))

    def test_exact_candidate_build_attempt_and_controlled_runner_certify(self):
        certificate = self.issue()
        self.assertEqual(certificate["statistical"], "pass")
        self.assertEqual(certificate["scenario"], "paired")
        self.assertEqual(set(certificate["evidence_sha256"]), set(PAIRED_FILES))
        self.assertEqual(len(certificate["evidence_sha256"]), 19)
        self.assertEqual(self.verify(), certificate)
        # release_candidate calls this interface with the current Actions attempt in the environment.
        with patch.dict("os.environ", {"GITHUB_RUN_ATTEMPT": self.run_attempt}):
            self.assertEqual(verify_certificate(self.root, self.evidence, self.budget, self.candidate,
                                                self.run_id, self.runner), certificate)
        for kwargs in ({"candidate": "f" * 40}, {"run_id": "5678"}, {"run_attempt": "1"}, {"runner": "other"}):
            with self.subTest(kwargs=kwargs), self.assertRaises((RuntimeError, ValueError)):
                self.verify(**kwargs)

    def test_non_publishing_cli_replays_the_collectors_full_fixture(self):
        result = replay_evaluation(self.evidence, self.candidate, self.config)
        self.assertEqual(result, self.read("evaluation.json"))
        self.assertEqual(result["paired"]["steady_p95_mspt"]["enabled"], [2, 2, 2])
        self.assertEqual(result["paired"]["reload_ready_ms"]["deltas"], [50, 50, 50])
        self.assertEqual(result["paired"]["common_peak_rss_kib"]["baseline"], [2000, 2000, 2000])
        self.assertEqual(result["transfers"][2]["seconds"], 0.98)
        reference = replay_evaluation(self.evidence, self.candidate)
        self.assertEqual(reference["paired"], result["paired"])
        self.assertEqual(reference["statistical"]["status"], "uncalibrated")
        self.assertFalse((self.evidence / "certificate.json").exists())
        self.issue()
        command = [sys.executable, str(Path(__file__).with_name("performance_certification.py")), "verify",
                   "--root", str(self.root), "--evidence", str(self.evidence), "--budget", str(self.budget),
                   "--candidate", self.candidate, "--run-id", self.run_id, "--run-attempt", self.run_attempt,
                   "--approved-runner", self.runner]
        run = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Verified controlled certification", run.stdout)
        (self.evidence / "pair-1-enabled-rss.tsv").unlink()
        run = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertIn("Missing or unexpected file", run.stderr)

    def test_summary_only_or_missing_raw_series_cannot_certify(self):
        path = self.evidence / "pair-1-baseline-ticks.tsv"
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Missing or invalid paired evidence file"):
            self.issue()
        for path in self.evidence.glob("*.tsv"):
            path.unlink()
        with self.assertRaisesRegex(ValueError, "Missing or invalid paired evidence file"):
            self.issue()

    def test_missing_duplicate_and_out_of_order_phases_fail(self):
        original = self.read("phases.json")
        steady = next(i for i, row in enumerate(original) if row["phase"] == "steady")
        for phases in (original[:steady] + original[steady + 1:], [original[-1]],
                       original[:steady] + [original[steady]] + original[steady:],
                       original[:steady] + [original[steady + 1], original[steady]] + original[steady + 2:]):
            with self.subTest(length=len(phases)), self.assertRaisesRegex(ValueError, "Missing or misplaced paired phase"):
                write_json(self.evidence / "phases.json", phases)
                self.issue()
        phases = copy.deepcopy(original)
        phases[steady]["started_ms"] -= 1
        write_json(self.evidence / "phases.json", phases)
        with self.assertRaisesRegex(ValueError, "Out-of-order paired phase interval"):
            self.issue()
        phases = copy.deepcopy(original)
        phases[-1]["status"] = "failed"
        write_json(self.evidence / "phases.json", phases)
        with self.assertRaisesRegex(ValueError, "Invalid paired phase: final-cleanup"):
            self.issue()

    def test_window_substitution_is_rejected(self):
        original = self.read("phases.json")
        phases = copy.deepcopy(original)
        steady = next(row for row in phases if row["phase"] == "steady")
        steady["tick_bounds_ms"][0] += 50
        steady["tick_bounds_ms"][1] += 50
        steady["ended_ms"] += 50
        write_json(self.evidence / "phases.json", phases)
        with self.assertRaisesRegex(ValueError, "Stored trials differs"):
            self.issue()
        write_json(self.evidence / "phases.json", original)
        trials = self.read("trials.json")
        trials[0]["windows"]["steady"]["tick_bounds_ms"][0] += 50
        write_json(self.evidence / "trials.json", trials)
        with self.assertRaisesRegex(ValueError, "Stored trials differs"):
            self.issue()

    def test_sample_modifications_and_duplicates_are_rejected(self):
        self.issue()
        ticks = self.evidence / "pair-1-baseline-ticks.tsv"
        rows = ticks.read_text().splitlines()
        fields = rows[200].split("\t")
        fields[2] = "99"
        altered = [*rows[:200], "\t".join(fields), *rows[201:]]
        for lines, reason in ((altered, "Stored trials differs"),
                              (rows[:200] + rows[201:], "unordered tick samples"),
                              (rows[:200] + [rows[199]] + rows[200:], "unordered tick samples")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                ticks.write_text("\n".join(lines) + "\n")
                self.verify()
        ticks.write_text("\n".join(rows) + "\n")
        rss = self.evidence / "pair-1-baseline-rss.tsv"
        rows = rss.read_text().splitlines()
        rss.write_text("\n".join(rows[:-1]) + "\n")
        with self.assertRaisesRegex(ValueError, "Raw sample counts"):
            self.verify()
        rss.write_text("\n".join(rows + [rows[-1]]) + "\n")
        with self.assertRaisesRegex(ValueError, "unordered RSS samples"):
            self.verify()
        # The last sample's current RSS is outside every reported window. Its checksum still binds it.
        time, current, peak = rows[-1].split("\t")
        rows[-1] = "\t".join((time, str(int(current) + 1), peak))
        rss.write_text("\n".join(rows) + "\n")
        with self.assertRaisesRegex(ValueError, "Stored certificate differs"):
            self.verify()

    def test_transfer_observations_and_exit_code_are_required(self):
        original = self.read("phases.json")
        for case in ("missing-client", "duplicate-request", "late-observation"):
            phases = copy.deepcopy(original)
            wave = next(row for row in phases if row["phase"] == "transfer-wait")
            if case == "missing-client":
                wave["completed"].clear()
            elif case == "duplicate-request":
                wave["server_requests"] *= 2
                network = self.read("network.json")
                network["single"]["server_requests"] *= 2
                write_json(self.evidence / "network.json", network)
            else:
                wave["completed"]["perf-PerfAlpha"]["observed_ms"] = wave["ended_ms"] + 1
            with self.subTest(case=case), self.assertRaises((ValueError, RuntimeError)):
                write_json(self.evidence / "phases.json", phases)
                self.issue()
        write_json(self.evidence / "phases.json", original)
        (self.evidence / "harness-exit-code.txt").write_text("124\n")
        with self.assertRaisesRegex(ValueError, "Harness exited 124"):
            self.issue()

    def test_missing_certificate_modified_artifact_and_substituted_manifest_fail(self):
        with self.assertRaisesRegex(ValueError, "Missing or invalid certificate file"):
            self.verify()
        self.issue()
        artifact = self.root / artifact_fixtures.EXPECTED_ARTIFACTS[0]
        artifact.write_bytes(b"modified")
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            self.verify()
        create_manifest(self.root, self.candidate, PINNED_UPSTREAM_REVISION)
        with self.assertRaisesRegex(RuntimeError, "does not match the candidate, workflow, approved runner or artifact"):
            self.verify()

    def test_symlink_extra_file_and_duplicate_json_fields_fail(self):
        self.issue()
        path = self.evidence / "pair-1-baseline-ticks.tsv"
        other = self.root / "ticks.tsv"
        other.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "Missing or invalid paired evidence file"):
            self.verify()
        path.unlink()
        path.write_bytes(other.read_bytes())
        (self.evidence / "unlisted.log").touch()
        with self.assertRaisesRegex(ValueError, "Missing or unexpected file"):
            self.verify()
        (self.evidence / "unlisted.log").unlink()
        environment = self.evidence / "environment.json"
        environment.write_text(environment.read_text().replace('"run_attempt": "2"',
                                                                 '"run_attempt": "2", "run_attempt": "2"'))
        with self.assertRaisesRegex(ValueError, "Duplicate JSON fields"):
            self.verify()

    def test_hosted_or_wrong_runner_cannot_certify(self):
        for env, name in (("github-hosted", self.runner), ("self-hosted", "other")):
            with self.subTest(env=env, name=name), self.assertRaises(RuntimeError):
                self.issue(env, name)

    def test_noisy_regression_and_unknown_image_cannot_certify(self):
        for case in ("noisy", "regression", "uncalibrated"):
            write_fixture(self.evidence, self.binding, noisy=case == "noisy", regression=case == "regression")
            if case == "uncalibrated":
                environment = self.read("environment.json")
                environment["runner_image"] = "different"
                write_json(self.evidence / "environment.json", environment)
            with self.subTest(case=case):
                self.assertEqual(self.evaluate()["statistical"]["status"], case)
                with self.assertRaisesRegex(RuntimeError, "No valid calibrated PASS"):
                    self.issue()

    def test_no_approved_controlled_budget_blocks_preflight(self):
        write_json(self.budget, {"schema": 1, "runner_name": None, "profiles": []})
        with self.assertRaisesRegex(RuntimeError, "Certification unavailable"):
            configuration(self.budget, self.runner, candidate=self.candidate)

    def test_hosted_cli_passes_noisy_evidence_and_strict_cli_rejects_it(self):
        write_fixture(self.evidence, self.binding, noisy=True)
        command = [sys.executable, str(Path(__file__).with_name("performance_evaluator.py")),
                   "--results", str(self.evidence), "--candidate-sha", self.candidate,
                   "--budget", str(self.budget)]
        for strict in (False, True):
            with self.subTest(strict=strict):
                run = subprocess.run(command + (["--require-calibrated"] if strict else []),
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, int(strict), run.stdout + run.stderr)
                result = self.read("evaluation.json")
                self.assertEqual(result["operational"]["status"], "pass")
                self.assertEqual(result["statistical"]["status"], "noisy")

    def test_tampered_evaluation_or_budget_is_rejected(self):
        self.issue()
        evaluation = self.read("evaluation.json")
        evaluation["statistical"]["reason"] = "modified"
        write_json(self.evidence / "evaluation.json", evaluation)
        with self.assertRaisesRegex(ValueError, "differs from recomputed evidence"):
            self.verify()
        self.evaluate()
        self.budget.write_text(self.budget.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "Stored certificate differs"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
