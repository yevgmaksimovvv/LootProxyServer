"""Deterministic policy fixtures; historical logs are not raw artifact replays."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import performance_evaluator as evaluator
from concurrency_evaluator import aggregate
from performance_budget import identity
import test_concurrency_evaluator as capacity_fixtures
import test_performance_evaluator as paired_fixtures
import test_performance_budget as historical


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def complete_harness(folder):
    (folder / "harness-exit-code.txt").write_text("0\n")
    write_json(folder / "phases.json", [{"phase": "final-cleanup", "status": "success"}])


class PairedPolicyTests(unittest.TestCase):
    def test_operational_pass_without_calibration(self):
        args = paired_fixtures.EvaluatorTests().evidence()
        result = evaluator.evaluate_pair(*args)
        self.assertEqual(result["operational"]["status"], "pass")
        self.assertEqual(result["statistical"]["status"], "uncalibrated")
        self.assertTrue(evaluator.gate_pair(result))
        self.assertFalse(evaluator.gate_pair(result, require_calibrated=True))

    def test_hard_limits_and_invalid_sha_remain_mandatory(self):
        for case in ("saturated", "enabled", "timeout", "wrong-sha", "missing"):
            with self.subTest(case=case):
                args = paired_fixtures.EvaluatorTests().evidence()
                if case in ("saturated", "enabled"):
                    for row in args[0]:
                        if row["enabled"] == (case == "enabled"):
                            row["windows"]["steady"]["mspt"].update(p95=50, p99=51, max=52)
                elif case == "timeout":
                    args[1]["single"]["clients"][0].update(completion_seconds=30, complete_ms=130000)
                elif case == "wrong-sha":
                    args[2]["checkout"] = "e"*40
                else:
                    args[0].pop()
                result = evaluator.evaluate_pair(*args)
                self.assertIn(result["operational"]["status"], ("fail", "invalid"))
                self.assertFalse(evaluator.gate_pair(result))
                self.assertFalse(evaluator.gate_pair(result, require_calibrated=True))

    def test_reported_noise_cases_from_log_values(self):
        # The affected series are copied from attempts 1 and 2 job logs.
        # Other metrics use an independent historical fixture, not the archived artifacts.
        cases = [
            ("INTEL(R) XEON(R) PLATINUM 8573C", "peak_rss_kib",
             [1448528, 1452260, 1530668], [1639692, 1465344, 1561088]),
            ("AMD EPYC 9V45 96-Core Processor", "steady_p95_mspt",
             [0.569038, 0.554566, 0.286041], [0.535326, 0.29084, 0.443198]),
        ]
        for cpu, metric, baseline, enabled in cases:
            with self.subTest(cpu=cpu):
                profile = next(p for p in historical.BUDGET["profiles"]
                               if p["identity"]["cpu_model"] == cpu)
                raw, env = historical.BudgetTests().evidence(profile)
                raw["operational"] = {"status": "pass", "reason": "Fixture operational checks passed"}
                deltas = [e-b for b, e in zip(baseline, enabled)]
                raw["paired"][metric] = {"baseline": baseline, "enabled": enabled, "deltas": deltas,
                                         "median_delta": sorted(deltas)[1],
                                         "baseline_range": max(baseline)-min(baseline)}
                result = evaluator.split_evaluation(raw, env, historical.BUDGET)
                self.assertEqual(result["statistical"]["status"], "noisy")
                self.assertIn(metric, result["statistical"]["noisy_metrics"])
                self.assertEqual(result["statistical"]["regression_metrics"], [])
                self.assertTrue(evaluator.gate_pair(result))
                self.assertFalse(evaluator.gate_pair(result, require_calibrated=True))
                raw["paired"][metric]["median_delta"] = 10000000
                result = evaluator.split_evaluation(raw, env, historical.BUDGET)
                self.assertEqual(result["statistical"]["status"], "noisy")
                self.assertIn(metric, result["statistical"]["regression_metrics"])

    def test_real_calibration_pass_regression_and_unknown_runner(self):
        raw, env = historical.BudgetTests().evidence()
        raw["operational"] = {"status": "pass", "reason": "Fixture operational checks passed"}
        passed = evaluator.split_evaluation(raw, env, historical.BUDGET)
        self.assertTrue(evaluator.gate_pair(passed, require_calibrated=True))
        raw["paired"]["startup_ready_ms"]["median_delta"] = 1000000
        regression = evaluator.split_evaluation(raw, env, historical.BUDGET)
        self.assertEqual(regression["statistical"]["status"], "regression")
        self.assertTrue(evaluator.gate_pair(regression))
        self.assertFalse(evaluator.gate_pair(regression, require_calibrated=True))
        env["runner_image"] = "unknown"
        unknown = evaluator.split_evaluation(raw, env, historical.BUDGET)
        self.assertEqual(unknown["statistical"]["status"], "uncalibrated")
        self.assertTrue(evaluator.gate_pair(unknown))

    def test_harness_exit_and_cleanup_are_independent_hard_gates(self):
        args = paired_fixtures.EvaluatorTests().evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, value in zip(("trials.json", "network.json", "environment.json", "paper-build.json"), args):
                write_json(root / name, value)
            complete_harness(root)
            self.assertTrue(evaluator.gate_pair(evaluator.load_pair(root, args[4])))
            for exit_code, phase in (("1", "success"), ("0", "failed"), ("0", "running")):
                (root / "harness-exit-code.txt").write_text(exit_code)
                write_json(root / "phases.json", [{"phase": "final-cleanup", "status": phase}])
                self.assertFalse(evaluator.gate_pair(evaluator.load_pair(root, args[4])))
            (root / "phases.json").unlink()
            self.assertFalse(evaluator.gate_pair(evaluator.load_pair(root, args[4])))


class MatrixPolicyTests(unittest.TestCase):
    def matrix(self, root):
        args = paired_fixtures.EvaluatorTests().evidence()
        paired = root / "paired"
        paired.mkdir()
        for name, value in zip(("trials.json", "network.json", "environment.json", "paper-build.json"), args):
            write_json(paired / name, value)
        complete_harness(paired)
        for count in (1, 2, 5, 10):
            report, env, paper, candidate, _ = capacity_fixtures.ConcurrencyEvidenceTests().evidence()
            report["count"] = env["concurrency"] = count
            if count == 1:
                report["vanilla"] = [30000, 2, 1]
            for row in report["fixtures"].values():
                for wave in ("initial", "explicit"):
                    group = row[wave]
                    client = group["clients"][0]
                    template = group["server_requests"][0][1]
                    group["clients"] = [dict(client, client=("perf-" if wave == "explicit" else "") + f"Perf{i:02d}")
                                        for i in range(1, count+1)]
                    group["server_requests"] = [[f"Perf{i:02d}", template] for i in range(1, count+1)]
                    row["windows"][wave]["max_active_transfers"] = count
            folder = root / str(count)
            folder.mkdir()
            for name, value in (("environment.json", env), ("paper-build.json", paper), ("concurrency.json", report)):
                write_json(folder / name, value)
            complete_harness(folder)
        return args[4]

    def test_complete_operational_matrix_without_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = self.matrix(root)
            result = aggregate(root, candidate, matrix_status="success")
            self.assertEqual(result["status"], "operational-pass")
            self.assertEqual(result["paired"]["statistical"]["status"], "uncalibrated")
            self.assertEqual(set(result["concurrency"]), {1, 2, 5, 10})
            self.assertNotEqual(aggregate(root, candidate, require_calibrated=True,
                                          matrix_status="success")["status"], "operational-pass")

    def test_failed_cancelled_skipped_or_missing_leg_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = self.matrix(root)
            for status in ("failure", "cancelled", "skipped", ""):
                self.assertEqual(aggregate(root, candidate, matrix_status=status)["status"], "failed")
            (root / "10/environment.json").unlink()
            with self.assertRaises(ValueError):
                aggregate(root, candidate, matrix_status="success")


if __name__ == "__main__":
    unittest.main()
