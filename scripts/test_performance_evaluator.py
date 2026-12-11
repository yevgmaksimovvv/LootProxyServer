import unittest

from performance_evaluator import METRICS, evaluate, environment_identity


class EvaluatorTests(unittest.TestCase):
    def evidence(self):
        dist = {"n": 300, "median": 1, "p95": 2, "p99": 3, "max": 4}
        trials = []
        for i in range(1, 4):
            for enabled in ([False, True] if i % 2 else [True, False]):
                trials.append({"trial": f"pair-{i}-{'enabled' if enabled else 'baseline'}",
                               "enabled": enabled, "paper": "26.3-272",
                               "startup_ready_ms": 1000 + 100 * enabled,
                               "reload_ready_ms": 500 + 100 * enabled,
                               "post_gc_used_heap_bytes": 10000, "post_gc_rss_kib": 1000,
                               "process_peak_rss_kib": 2000, "snapshot_reload_bytes_chunks_ms": [100, 1, 2],
                               "windows": {"steady": {"mspt": dict(dist), "heap_used_bytes": dict(dist),
                                                      "rss_kib": dict(dist), "observed_tps": 20},
                                           "two_transfers": {"max_active_transfers": 2}}})
        client = {"client": "a", "sha256": "a"*64, "bytes": 100, "decoded_loot_entries": 1,
                  "completion_seconds": 1.0, "attempts": 1}
        network = {"single": {"clients": [dict(client)], "server_requests": [["a", 0]]},
                   "overlap": {"clients": [dict(client), dict(client, client="b")],
                               "server_requests": [["a", 0], ["b", 0]]}}
        env = {"candidate": "b"*40, "checkout": "b"*40, "trials": 3, "paper_build": 272,
               "fixture_sha256": "c"*64}
        paper = {"build": 272}
        budget = {"paper_build": 272, "fixture_sha256": env["fixture_sha256"], "environment": environment_identity(env),
                  "metrics": {name: {"max_baseline_range": 100, "max_median_delta": 100} for name in METRICS}}
        return trials, network, env, paper, "b"*40, budget

    def test_good_boundary_and_regression(self):
        args = self.evidence()
        self.assertEqual(evaluate(*args)["status"], "pass")
        args[-1]["metrics"]["startup_ready_ms"]["max_median_delta"] = 99
        self.assertEqual(evaluate(*args)["status"], "regression")

    def test_missing_and_invalid(self):
        args = self.evidence()
        args[0].pop()
        self.assertEqual(evaluate(*args)["status"], "invalid")
        args = self.evidence()
        args[0][0]["startup_ready_ms"] = float("nan")
        self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_noise_and_uncalibrated(self):
        args = self.evidence()
        self.assertEqual(evaluate(*args[:-1])["status"], "inconclusive")
        args[0][0]["startup_ready_ms"] = 1500
        self.assertEqual(evaluate(*args)["status"], "inconclusive")

    def test_severe_tick_regression_and_incompatible_host(self):
        args = self.evidence()
        args[-1]["environment"]["runner_image"] = "different"
        self.assertEqual(evaluate(*args)["status"], "inconclusive")
        args = self.evidence()
        for row in args[0]:
            if row["enabled"]:
                row["windows"]["steady"]["mspt"].update(p95=50, p99=51, max=52)
        self.assertEqual(evaluate(*args)["status"], "regression")

    def test_transfer_timeout_boundary_and_hash(self):
        args = self.evidence()
        args[1]["single"]["clients"][0]["completion_seconds"] = 30
        self.assertEqual(evaluate(*args)["status"], "regression")
        args = self.evidence()
        args[1]["overlap"]["clients"][0]["sha256"] = "d"*64
        self.assertEqual(evaluate(*args)["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
