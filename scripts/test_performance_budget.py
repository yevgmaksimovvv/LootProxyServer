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

    def test_all_archived_profiles_are_incompatible_with_common_peak(self):
        for profile in BUDGET["profiles"]:
            with self.subTest(cpu=profile["identity"]["cpu_model"]):
                report, env = self.evidence(profile)
                env["measurement_schema"] = 2
                self.assertEqual(identity(env), {**profile["identity"], "measurement_schema": 2})
                self.assertEqual(apply_budget(report, env, BUDGET)["status"], "uncalibrated")
                with self.assertRaises(ValueError):
                    limits(profile)

    def test_cannot_relabel_archived_lifetime_profile(self):
        report, env = self.evidence()
        env["measurement_schema"] = 2
        budget = copy.deepcopy(BUDGET)
        for profile in budget["profiles"]:
            profile["identity"]["measurement_schema"] = 2
        self.assertEqual(apply_budget(report, env, budget)["status"], "invalid")

    def test_invalid_budget_cannot_pass(self):
        report, env = self.evidence()
        budget = copy.deepcopy(BUDGET)
        budget["profiles"][0]["references"] = budget["profiles"][0]["references"][:1]
        self.assertEqual(apply_budget(report, env, budget)["status"], "invalid")
        self.assertEqual(apply_budget({"status": "invalid"}, env, BUDGET)["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
