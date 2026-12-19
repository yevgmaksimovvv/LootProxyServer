"""Deterministic policy fixtures; historical logs are not raw artifact replays."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import performance_evaluator as evaluator
from concurrency_evaluator import aggregate
from performance_budget import controlled_identity, provenance, receipt_bytes, reference_limits
from performance_measurements import reload_check
from performance_replay import PAIRED_FILES, PAIRED_TRIALS
import test_concurrency_evaluator as capacity_fixtures
import test_performance_evaluator as paired_fixtures
import test_performance_budget as historical


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def complete_harness(folder):
    (folder / "harness-exit-code.txt").write_text("0\n")
    write_json(folder / "phases.json", [{"phase": "final-cleanup", "status": "success"}])


def fixture_budget(env, runner_name="controlled-test"):
    # Independent literal reference series for the constant-noise test fixture.
    metrics = {name: {"baseline": [base]*3, "enabled": [enabled]*3}
               for name, base, enabled in (
                   ("startup_ready_ms", 1000, 1100), ("reload_ready_ms", 500, 600),
                   ("steady_p95_mspt", 2, 2), ("steady_tps_loss", -20, -20),
                   ("post_gc_heap_bytes", 10000, 10000), ("post_gc_rss_kib", 1000, 1000),
                   ("common_peak_rss_kib", 2000, 2000))}
    machine = controlled_identity(env)
    references = []
    for run, char in ((1, "a"), (2, "c")):
        ref = {"run_id": run, "run_attempt": 1, "repository": "example/LootProxyServer",
               **provenance("example/LootProxyServer", run, 1),
               "candidate": char*40, "metrics": metrics,
               "build_manifest_sha256": char*64, "evidence_sha256": {name: char*64 for name in PAIRED_FILES},
               "reload_check": reload_check({trial: 4 for trial in PAIRED_TRIALS})}
        references.append({**ref, "reference_sha256": hashlib.sha256(receipt_bytes(machine, ref)).hexdigest()})
    return {"schema": 1, "runner_name": runner_name, "profiles": [{"identity": machine, "references": references}]}


def paired_environment(env):
    return {**capacity_fixtures.ConcurrencyEvidenceTests().evidence()[1],
            "runner_name": "controlled-test", "runner_environment": "self-hosted",
            "runner_arch": "X64", "java": "Temurin-25.0.5.1+2", "paired_evidence_schema": 2,
            "seed": 10, "tick_target": 20, "rss_sample_seconds": 0.2, "client_heap": "512m/2g",
            "client_launch_mode": "prepared-java", "ali": "2.7.0", "aci": "1.7.0", "jei": "31.24.0.132",
            "mezz_config": "0.7.1", "fabric_loader": "0.19.5", "fabric_api": "0.168.0+26.3",
            "jrei_proxy": "26.3.1", **env, "concurrency": None, "runner_image": "controlled-image-1"}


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
                    args[1]["single"]["clients"][0].update(completion_seconds=30, complete_ms=130000, data_observed_ms=130001)
                elif case == "wrong-sha":
                    args[2]["checkout"] = "e"*40
                else:
                    args[0].pop()
                result = evaluator.evaluate_pair(*args)
                self.assertIn(result["operational"]["status"], ("fail", "invalid"))
                self.assertFalse(evaluator.gate_pair(result))
                self.assertFalse(evaluator.gate_pair(result, require_calibrated=True))

    def test_saturated_baseline_with_timeout_is_not_attributable_regression(self):
        trials, network, env, paper, candidate = paired_fixtures.EvaluatorTests().evidence()
        env = paired_environment(env)
        budget = fixture_budget(env)
        for row in trials:
            p95 = 60 if row["enabled"] else 50
            row["windows"]["steady"]["mspt"].update(p95=p95, p99=p95+1, max=p95+2)
        network["single"]["clients"][0].update(completion_seconds=30, complete_ms=130000, data_observed_ms=130001)
        result = evaluator.evaluate_pair(trials, network, env, paper, candidate, budget)
        self.assertEqual(result["operational"]["status"], "fail")
        self.assertIn("Transfer exhausted", result["operational"]["reason"])
        self.assertIn("Baseline exhausted", result["operational"]["reason"])
        self.assertEqual(result["statistical"]["status"], "noisy")
        self.assertIn("steady_p95_mspt", result["statistical"]["regression_metrics"])
        self.assertFalse(evaluator.gate_pair(result))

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
                # Reproduce the historical noise classification using its original
                # reference shape only. It cannot certify a schema-2 measurement.
                ceiling = reference_limits(profile, set(raw["paired"]))[metric]
                self.assertGreater(raw["paired"][metric]["baseline_range"], ceiling["baseline_range_limit"])
                self.assertLessEqual(raw["paired"][metric]["median_delta"], ceiling["median_delta_limit"])
                archived = evaluator.split_evaluation(raw, env, historical.BUDGET)
                self.assertEqual(archived["statistical"]["status"], "uncalibrated")
                self.assertTrue(evaluator.gate_pair(archived))
                self.assertFalse(evaluator.gate_pair(archived, require_calibrated=True))

    def test_calibration_pass_regression_noise_and_unknown_runner(self):
        args = paired_fixtures.EvaluatorTests().evidence()
        raw = evaluator.evaluate(*args)
        env = paired_environment(args[2])
        budget = fixture_budget(env)
        passed = evaluator.split_evaluation(raw, env, budget)
        self.assertTrue(evaluator.gate_pair(passed, require_calibrated=True))
        raw["paired"]["startup_ready_ms"]["median_delta"] = 1000000
        regression = evaluator.split_evaluation(raw, env, budget)
        self.assertEqual(regression["statistical"]["status"], "regression")
        self.assertTrue(evaluator.gate_pair(regression))
        self.assertFalse(evaluator.gate_pair(regression, require_calibrated=True))
        raw["paired"]["common_peak_rss_kib"]["baseline_range"] = 1000000
        noisy = evaluator.split_evaluation(raw, env, budget)
        self.assertEqual(noisy["statistical"]["status"], "noisy")
        self.assertIn("common_peak_rss_kib", noisy["statistical"]["noisy_metrics"])
        self.assertIn("startup_ready_ms", noisy["statistical"]["regression_metrics"])
        for field, value in (("runner_image", "unknown"), ("memory", "MemTotal: 8388608 kB"),
                             ("measurement_schema", 1), ("candidate", "a" * 40)):
            unknown = evaluator.split_evaluation(raw, {**env, field: value}, budget)
            self.assertEqual(unknown["statistical"]["status"], "uncalibrated")
            self.assertTrue(evaluator.gate_pair(unknown))
            self.assertFalse(evaluator.gate_pair(unknown, require_calibrated=True))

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
                capacity_fixtures.set_bounds(row)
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

    def test_all_statistical_outcomes_keep_complete_operational_matrix_green(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = self.matrix(root)
            paired = root / "paired"
            env = paired_environment(json.loads((paired / "environment.json").read_text()))
            budget = fixture_budget(env)
            original = json.loads((paired / "trials.json").read_text())
            for expected in ("pass", "noisy", "regression", "uncalibrated"):
                with self.subTest(statistical=expected):
                    trials = copy.deepcopy(original)
                    runner = dict(env)
                    if expected == "noisy":
                        trials[0]["common_peak_rss_kib"] += 1
                    elif expected == "regression":
                        for row in trials:
                            if row["enabled"]:
                                row["startup_ready_ms"] += 1
                    elif expected == "uncalibrated":
                        runner["runner_image"] = "unmatched"
                    write_json(paired / "trials.json", trials)
                    write_json(paired / "environment.json", runner)
                    result = aggregate(root, candidate, budget, matrix_status="success")
                    self.assertEqual(result["status"], "operational-pass")
                    self.assertEqual(result["operational"]["status"], "pass")
                    self.assertEqual(result["statistical"]["status"], expected)
                    strict = aggregate(root, candidate, budget, require_calibrated=True,
                                       matrix_status="success")
                    self.assertEqual(strict["status"], "pass" if expected == "pass" else "failed")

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
