"""Private dry-run checks over replayed synthetic inputs. No runner or certificate required."""
from copy import deepcopy
import unittest

import performance_budget as policy
from performance_certification import configuration
from performance_evaluator import gate_pair
from performance_measurements import read_rss, read_ticks, window
from performance_reference import build_budget
from performance_replay import read_json, replay_evaluation
import test_private_reference as private
from test_performance_reference import CANDIDATE, IMAGE, RUNNER
from test_statistical_policy import write_json

HOST = "Apple M-series"
PINS = dict(runner=RUNNER, image=IMAGE, candidate=CANDIDATE,
            reference_controller=private.CONTROLLER, host_cpu=HOST)


class PrivatePreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        archives = private.PrivateReferenceTests()
        archives.setUp()
        cls.addClassCleanup(archives.doCleanups)
        first = archives.arm_guest("first", "a" * 40, "101")
        second = archives.arm_guest("second", "c" * 40, "102", noisy=True)
        sources = [archives.capture(*case, host_cpu=HOST) for case in (first, second)]
        cls.budget = build_budget(sources, RUNNER, IMAGE, candidate=CANDIDATE,
                                  controller_sha=private.CONTROLLER, approved_host_cpu=HOST)
        cls.folder = archives.arm_guest("candidate", CANDIDATE, "103")[0]
        cls.env = read_json(cls.folder / "environment.json")
        cls.replay = replay_evaluation(cls.folder, CANDIDATE)
        cls.fixture = archives.fixture
        cls.public = build_budget(cls.fixture.sources(), RUNNER, IMAGE, candidate=CANDIDATE)

    def test_full_private_replay_matches_public_formulas_without_changing_the_inputs(self):
        original = deepcopy((self.replay, self.env, self.budget))
        self.assertEqual(policy.private_preflight(self.budget, **PINS), self.budget)
        result = policy.apply_private_budget(self.replay, self.env, self.budget, **PINS)
        self.assertTrue(gate_pair(result, require_calibrated=True))
        equivalent, _ = self.fixture.prepare("equivalent", CANDIDATE, "103")
        expected = replay_evaluation(equivalent, CANDIDATE, self.public)
        expected["statistical"]["runner_identity"] = self.budget["profiles"][0]["identity"]
        self.assertEqual(result, expected)
        self.assertEqual(original, (self.replay, self.env, self.budget))
        self.assertEqual(result["statistical"]["historical_runs"], [101, 102])
        self.assertEqual(result["statistical"]["runner_identity"]["lscpu_cpu_model"], "-")
        self.assertFalse((self.folder / "certificate.json").exists())

    def test_preflight_has_no_public_fallback_and_cannot_enable_public_certification(self):
        with self.assertRaises(ValueError):
            policy.private_preflight(self.public, **{**PINS, "host_cpu": None})
        path = self.folder.parent / "review.json"
        write_json(path, self.budget)
        with self.assertRaises(RuntimeError):
            configuration(path, RUNNER, candidate=CANDIDATE, approved_image=IMAGE)
        self.assertEqual(replay_evaluation(self.folder, CANDIDATE, self.budget)["statistical"]["status"],
                         "invalid")
        for field, values in (("runner", ["", "other"]), ("image", ["unknown", "other"]),
                              ("candidate", [None, "ABC", "a" * 40, "c" * 40, private.CONTROLLER]),
                              ("reference_controller", [None, "", "D" * 40, "e" * 40]),
                              ("host_cpu", [None, "-", "other"])):
            for value in values:
                pins = {**PINS, field: value}
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        policy.private_preflight(self.budget, **pins)
                    result = policy.apply_private_budget(self.replay, self.env, self.budget, **pins)
                    self.assertEqual(result["statistical"]["status"], "invalid")
                    self.assertFalse(gate_pair(result))

    def test_duplicate_missing_or_changed_reference_cannot_enter_either_step(self):
        for change in ("missing", "duplicate", "changed", "public", "metric", "sample", "identity", "digest"):
            draft = deepcopy(self.budget)
            profile = draft["profiles"][0]
            refs = profile["references"]
            if change == "missing":
                refs.pop()
            elif change == "duplicate":
                refs[0] = refs[1]
            elif change == "changed":
                refs[0]["source"]["sha"] = CANDIDATE
            elif change == "public":
                refs[0] = self.public["profiles"][0]["references"][0]
            elif change == "metric":
                refs[0]["metrics"]["startup_ready_ms"]["baseline"][0] += 1
            elif change == "sample":
                refs[0]["evidence_sha256"] = refs[1]["evidence_sha256"]
            elif change == "identity":
                profile["identity"]["fixture_sha256"] = "e" * 64
            else:
                del refs[0]["reference_sha256"]
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    policy.private_preflight(draft, **PINS)
                result = policy.apply_private_budget(self.replay, self.env, draft, **PINS)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["operational"], self.replay["operational"])
                self.assertFalse(gate_pair(result))

    def test_reported_cpu_needs_no_override_and_private_receipts_still_cannot_certify(self):
        archives = private.PrivateReferenceTests()
        archives.setUp()
        self.addCleanup(archives.doCleanups)
        first = archives.prepare("one")
        second = archives.prepare("two", "c" * 40, "102", noisy=True)
        sources = [archives.capture(*case) for case in (first, second)]
        budget = build_budget(sources, RUNNER, IMAGE, candidate=CANDIDATE, controller_sha=private.CONTROLLER)
        folder, _ = archives.fixture.prepare("candidate", CANDIDATE, "103")
        pins = {**PINS, "host_cpu": None}
        raw = replay_evaluation(folder, CANDIDATE)
        env = read_json(folder / "environment.json")
        self.assertEqual(policy.apply_private_budget(raw, env, budget, **pins),
                         replay_evaluation(folder, CANDIDATE, self.public))
        self.assertEqual(policy.apply_budget(raw, env, budget)["status"], "invalid")
        with self.assertRaises(ValueError):
            policy.private_preflight(budget, **PINS)
        with self.assertRaises(ValueError):
            policy.private_preflight(self.public, **{**pins, "reference_controller": None})

    def test_invalid_operational_replay_keeps_its_original_diagnostics(self):
        folder, _ = self.fixture.prepare("invalid", CANDIDATE, "106")
        env = {**self.env, "run_id": "106", "trials": 2}
        write_json(folder / "environment.json", env)
        raw = replay_evaluation(folder, CANDIDATE)
        self.assertEqual(raw["operational"]["status"], "invalid")
        self.assertEqual(policy.apply_private_budget(raw, env, self.budget, **PINS), raw)

    def test_candidate_binding_and_uncalibrated_replay_are_mandatory(self):
        for key, value in (("run_id", "101"), ("run_id", 102), ("run_attempt", "0"),
                           ("checkout", "e" * 40), ("candidate", "e" * 40), ("concurrency", 2)):
            with self.subTest(key=key):
                result = policy.apply_private_budget(self.replay, {**self.env, key: value}, self.budget, **PINS)
                self.assertEqual(result["statistical"]["status"], "invalid")
                self.assertFalse(gate_pair(result))
        for key, value in (("candidate", "e" * 40), ("statistical", {"status": "pass"}),
                           ("statistical", {"status": "uncalibrated", "reason": "Legacy lifetime RSS budget"}),
                           ("status", "failed"), ("paired", {}), ("harness", {"status": "fail"})):
            with self.subTest(key=key):
                raw = {**self.replay, key: value}
                self.assertFalse(gate_pair(policy.apply_private_budget(raw, self.env, self.budget, **PINS)))

    def test_approved_host_model_cannot_mask_a_reported_cpu_or_a_changed_design(self):
        for key, value in (("cpu", self.env["cpu"].replace("-", HOST)), ("cpu", self.env["cpu"] + "\nModel name: -"),
                           ("runner_arch", "X64"), ("runner_environment", "github-hosted"),
                           ("memory", "MemTotal: 16000001 kB"), ("fixture_sha256", "d" * 64),
                           ("java", "Temurin-25.2+3"), ("rss_sample_seconds", 1.0)):
            with self.subTest(key=key):
                result = policy.apply_private_budget(self.replay, {**self.env, key: value}, self.budget, **PINS)
                self.assertEqual(result["statistical"]["status"], "uncalibrated")
                self.assertFalse(gate_pair(result, require_calibrated=True))

    def test_checked_in_noise_and_regression_decisions_survive_private_replay(self):
        for status in ("regression", "noisy"):
            folder, _ = self.fixture.prepare(status, CANDIDATE, "104",
                                            regression=status == "regression", noisy=status == "noisy")
            if status == "noisy":
                raw = folder / "pair-1-baseline-rss.tsv"
                raw.write_text(raw.read_text().replace("\t2001\n", "\t2003\n"))
                trials = read_json(folder / "trials.json")
                trials[0]["common_peak_rss_kib"] = 2003
                write_json(folder / "trials.json", trials)
            expected = replay_evaluation(folder, CANDIDATE, self.public)
            expected["statistical"]["runner_identity"] = self.budget["profiles"][0]["identity"]
            env = {**self.env, "run_id": "104"}
            write_json(folder / "environment.json", env)
            result = policy.apply_private_budget(replay_evaluation(folder, CANDIDATE), env, self.budget, **PINS)
            with self.subTest(status=status):
                self.assertEqual(result, expected)
                self.assertTrue(gate_pair(result))
                self.assertFalse(gate_pair(result, require_calibrated=True))
                self.assertEqual(result["statistical"]["status"], status)

    def test_saturated_baseline_remains_an_operational_failure(self):
        folder, _ = self.fixture.prepare("saturated", CANDIDATE, "105")
        env = {**self.env, "run_id": "105"}
        write_json(folder / "environment.json", env)
        trials = read_json(folder / "trials.json")
        for row in trials:
            if row["enabled"]:
                continue
            start, end = row["windows"]["steady"]["tick_bounds_ms"]
            ticks = folder / (row["trial"] + "-ticks.tsv")
            series = read_ticks(ticks)
            ticks.write_text("".join(f"{t}\t{i}\t{50 if start <= t <= end else ms}\t{heap}\t{queue}\n"
                                     for t, i, ms, heap, queue in series))
            rss = read_rss(folder / (row["trial"] + "-rss.tsv"))
            row["windows"]["steady"] = window(read_ticks(ticks), rss, start, end)
        write_json(folder / "trials.json", trials)
        raw = replay_evaluation(folder, CANDIDATE)
        result = policy.apply_private_budget(raw, env, self.budget, **PINS)
        self.assertEqual(result["operational"]["status"], "fail")
        self.assertEqual(result["statistical"]["status"], "noisy")
        self.assertFalse(gate_pair(result))


if __name__ == "__main__":
    unittest.main()
