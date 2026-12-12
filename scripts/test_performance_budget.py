import copy
import json
from pathlib import Path
import unittest

from performance_budget import apply_budget, identity, limits

BUDGET = json.loads((Path(__file__).resolve().parents[1] / "docs/performance-budget.json").read_text())


class BudgetTests(unittest.TestCase):
    def evidence(self, profile=None):
        profile = profile or BUDGET["profiles"][0]
        env = dict(profile["identity"])
        env.update(cpu=f"Architecture: {profile['identity']['architecture']}\nCPU(s): {profile['identity']['cpu_count']}\nModel name: {profile['identity']['cpu_model']}",
                   java="OpenJDK Runtime Environment Temurin-25.0.5.1+2",
                   gradle="Gradle 9.7.1", memory=f"MemTotal: {profile['identity']['ram_gib_rounded'] * 1048576} kB\n")
        paired = {}
        for name, row in profile["references"][0]["metrics"].items():
            baseline, enabled = row["baseline"], row["enabled"]
            deltas = [e-b for b,e in zip(baseline, enabled)]
            paired[name] = {"baseline": baseline, "enabled": enabled, "deltas": deltas,
                            "median_delta": sorted(deltas)[1], "baseline_range": max(baseline)-min(baseline)}
        return {"status": "inconclusive", "reason": "Operational limits satisfied", "paired": paired}, env

    def test_reference_passes(self):
        report, env = self.evidence()
        self.assertEqual(identity(env), BUDGET["profiles"][0]["identity"])
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "pass")


    def test_9v45_historical_profile_passes(self):
        profile = next(p for p in BUDGET["profiles"]
                       if p["identity"]["cpu_model"] == "AMD EPYC 9V45 96-Core Processor")
        report, env = self.evidence(profile)
        self.assertEqual(identity(env), profile["identity"])
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "pass")


    def test_8573c_historical_profile_passes(self):
        profile = next(p for p in BUDGET["profiles"]
                       if p["identity"]["cpu_model"] == "INTEL(R) XEON(R) PLATINUM 8573C")
        report, env = self.evidence(profile)
        self.assertEqual(identity(env), profile["identity"])
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "pass")

    def test_unknown_runner_uncalibrated(self):
        report, env = self.evidence()
        env["runner_image"] = "different"
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "uncalibrated")

    def test_noisy_and_regression_are_distinct(self):
        report, env = self.evidence()
        report["paired"]["startup_ready_ms"]["baseline_range"] = 100000
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "noisy")
        report, env = self.evidence()
        report["paired"]["startup_ready_ms"]["median_delta"] = 100000
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "regression")

    def test_ram_identity_must_match(self):
        report, env = self.evidence()
        env["memory"] = "MemTotal: 8388608 kB\n"
        self.assertEqual(apply_budget(report, env, BUDGET)["status"], "uncalibrated")

    def test_invalid_budget_cannot_pass(self):
        report, env = self.evidence()
        budget = copy.deepcopy(BUDGET)
        budget["profiles"][0]["references"] = budget["profiles"][0]["references"][:1]
        self.assertEqual(apply_budget(report, env, budget)["status"], "invalid")
        self.assertEqual(apply_budget({"status": "invalid"}, env, BUDGET)["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
