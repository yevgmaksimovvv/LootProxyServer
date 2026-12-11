import unittest

from performance_evaluator import evaluate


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
        client = {"client": "perf-PerfAlpha", "sha256": "a"*64, "bytes": 100, "decoded_loot_entries": 1,
                  "first_send_ms": 100000, "last_send_ms": 100000, "complete_ms": 101000,
                  "sends": [["100000", "1"]], "completion_seconds": 1.0, "attempts": 1}
        network = {"single": {"clients": [dict(client)], "server_requests": [["PerfAlpha", "100050"]]},
                   "overlap": {"clients": [dict(client, first_send_ms=120000, last_send_ms=120000,
                                                complete_ms=121000, sends=[["120000", "1"]]),
                                           dict(client, client="perf-PerfBeta", first_send_ms=120010,
                                                last_send_ms=120010, complete_ms=121010, sends=[["120010", "1"]])],
                               "server_requests": [["PerfAlpha", "120050"], ["PerfBeta", "120060"]]}}
        env = {"candidate": "b"*40, "checkout": "b"*40, "trials": 3, "paper_build": 272,
               "fixture_sha256": "c"*64}
        paper = {"build": 272}
        return trials, network, env, paper, "b"*40

    def test_valid_evidence_explicitly_uncalibrated(self):
        result = evaluate(*self.evidence())
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("calibration deferred", result["reason"])

    def test_missing_and_invalid(self):
        args = self.evidence()
        args[0].pop()
        self.assertEqual(evaluate(*args)["status"], "invalid")
        args = self.evidence()
        args[0][0]["startup_ready_ms"] = float("nan")
        self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_saturated_baseline_and_severe_tick_regression(self):
        args = self.evidence()
        for row in args[0]:
            if not row["enabled"]:
                row["windows"]["steady"]["mspt"].update(p95=50, p99=51, max=52)
        self.assertEqual(evaluate(*args)["status"], "inconclusive")
        args = self.evidence()
        for row in args[0]:
            if row["enabled"]:
                row["windows"]["steady"]["mspt"].update(p95=50, p99=51, max=52)
        self.assertEqual(evaluate(*args)["status"], "regression")

    def test_transfer_timeout_boundary_and_hash(self):
        args = self.evidence()
        args[1]["single"]["clients"][0].update(completion_seconds=30, complete_ms=130000)
        self.assertEqual(evaluate(*args)["status"], "regression")
        args = self.evidence()
        args[1]["overlap"]["clients"][0]["sha256"] = "d"*64
        self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_overlap_count_must_be_exact_integer(self):
        for count in (float("nan"), float("inf"), 2.5, 2.0, True, 3):
            with self.subTest(count=count):
                args = self.evidence()
                args[0][5]["windows"]["two_transfers"]["max_active_transfers"] = count
                self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_server_requests_must_identify_the_measured_clients(self):
        for requests in ([["Other", "120050"], ["Unknown", "120060"]],
                         [["PerfAlpha", "120050"], ["Unknown", "120060"]],
                         [["PerfAlpha", "120050"], ["PerfAlpha", "120051"], ["PerfBeta", "120060"]]):
            with self.subTest(requests=requests):
                args = self.evidence()
                args[1]["overlap"]["server_requests"] = requests
                self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_duration_must_match_raw_timestamps(self):
        for changes in ({"complete_ms": 131000}, {"completion_seconds": 0.1},
                        {"first_send_ms": 100001}, {"last_send_ms": 100001},
                        {"complete_ms": 99999}, {"complete_ms": float("nan")},
                        {"complete_ms": 101000.5}, {"complete_ms": True},
                        {"sends": []}, {"sends": [["100001", "1"]]}):
            with self.subTest(changes=changes):
                args = self.evidence()
                args[1]["single"]["clients"][0].update(changes)
                self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_request_must_be_between_send_and_completion(self):
        for timestamp in ("99999", "101001", "nan", "100050.5"):
            with self.subTest(timestamp=timestamp):
                args = self.evidence()
                args[1]["single"]["server_requests"] = [["PerfAlpha", timestamp]]
                self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_integer_counts_are_not_fractional_or_boolean(self):
        for field in ("bytes", "decoded_loot_entries", "attempts"):
            for value in (True, 1.5, float("nan")):
                with self.subTest(field=field, value=value):
                    args = self.evidence()
                    args[1]["single"]["clients"][0][field] = value
                    self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_timeout_from_consistent_retry_evidence(self):
        args = self.evidence()
        client = args[1]["single"]["clients"][0]
        client.update(last_send_ms=130000, complete_ms=131000, attempts=2,
                      sends=[["100000", "1"], ["130000", "2"]], completion_seconds=31.0)
        args[1]["single"]["server_requests"].append(["PerfAlpha", "130050"])
        self.assertEqual(evaluate(*args)["status"], "regression")

    def test_cli_returns_nonzero_for_corrupt_evidence(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        args = self.evidence()
        args[0][5]["windows"]["two_transfers"]["max_active_transfers"] = float("nan")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, value in zip(("trials.json", "network.json", "environment.json", "paper-build.json"), args):
                (root / name).write_text(json.dumps(value))
            run = subprocess.run([sys.executable, str(Path(__file__).with_name("performance_evaluator.py")),
                                  "--results", directory, "--candidate-sha", args[4]],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertEqual(json.loads((root / "evaluation.json").read_text())["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
