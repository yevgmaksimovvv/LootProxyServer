import unittest

from performance_evaluator import evaluate


class EvaluatorTests(unittest.TestCase):
    def evidence(self):
        dist = {"n": 300, "median": 1, "p95": 2, "p99": 3, "max": 4}
        trials = []
        for i in range(1, 4):
            for enabled in ([False, True] if i % 2 else [True, False]):
                end = 20600 if enabled else 20500
                clients = i == 3 and enabled

                def window(start, end, padding=0, queue=0):
                    samples = dict(dist, n=min((end-start)//50+1, 300))
                    return {"mspt": dict(samples), "heap_used_bytes": dict(samples),
                            "rss_kib": dict(dist), "observed_tps": 20, "max_active_transfers": queue,
                            "tick_span_ms": (samples["n"]-1)*50,
                            "tick_bounds_ms": [start, end], "rss_bounds_ms": [start-padding, end+padding]}

                windows = {"steady": window(4000, 19000), "reload": window(20000, end, 200)}
                if clients:
                    windows.update(two_client_idle=window(60000, 75000),
                                   single_transfer=window(100000, 101000, 200, 1),
                                   two_transfers=window(120000, 121010, 200, 2))
                trials.append({"trial": f"pair-{i}-{'enabled' if enabled else 'baseline'}",
                               "enabled": enabled, "paper": "26.3-272", "measurement_schema": 2,
                               "startup_ready_ms": 1000 + 100 * enabled,
                               "reload_ready_ms": end - 20000,
                               "reload": {"command_ms": 20000, "event_ms": 20400,
                                          "first_tick_ms": 20500, "end_ms": end,
                                          "publication_ms": end if enabled else None,
                                          "rebuild_ms": 2 if enabled else None, "worst_tick_ms": 4},
                               "post_gc_used_heap_bytes": 10000, "post_gc_rss_kib": 1000,
                               "common_rss_bounds_ms": [1000, 24000], "post_gc_bounds_ms": [22000, 24000],
                               "common_rss_samples": 115, "common_last_rss_kib": 1000,
                               "client_rss_bounds_ms": [24000, 130000] if clients else None,
                               "client_rss_kib": dict(dist) if clients else None,
                               "common_peak_rss_kib": 2000, "process_peak_rss_kib": 3000,
                               "snapshot_startup_bytes_chunks_ms": [100, 1, 2] if enabled else None,
                               "snapshot_reload_bytes_chunks_ms": [100, 1, 2] if enabled else None,
                               "reload_event_ms": 400, "reload_first_tick_ms": 500, "windows": windows})
        client = {"client": "perf-PerfAlpha", "sha256": "a"*64, "bytes": 100, "decoded_loot_entries": 1,
                  "first_send_ms": 100000, "last_send_ms": 100000, "complete_ms": 101000, "data_observed_ms": 101100,
                  "sends": [["100000", "1"]], "completion_seconds": 1.0, "attempts": 1}
        network = {"single": {"clients": [dict(client)], "server_requests": [["PerfAlpha", "100050"]]},
                   "overlap": {"clients": [dict(client, first_send_ms=120000, last_send_ms=120000,
                                                complete_ms=121000, data_observed_ms=121100, sends=[["120000", "1"]]),
                                           dict(client, client="perf-PerfBeta", first_send_ms=120010,
                                                last_send_ms=120010, complete_ms=121010, data_observed_ms=121110, sends=[["120010", "1"]])],
                               "server_requests": [["PerfAlpha", "120050"], ["PerfBeta", "120060"]]}}
        env = {"measurement_schema": 2, "candidate": "b"*40, "checkout": "b"*40, "trials": 3, "paper_build": 272,
               "fixture_sha256": "c"*64}
        paper = {"build": 272}
        return trials, network, env, paper, "b"*40

    def test_valid_evidence_explicitly_uncalibrated(self):
        result = evaluate(*self.evidence())
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("calibration deferred", result["reason"])

    def test_process_peak_is_diagnostic_and_schema_is_mandatory(self):
        args = self.evidence()
        args[0][-1]["process_peak_rss_kib"] = 1000000
        result = evaluate(*args)
        self.assertEqual(result["paired"]["common_peak_rss_kib"]["median_delta"], 0)
        for key in ("measurement_schema", "common_peak_rss_kib", "post_gc_bounds_ms", "common_rss_samples"):
            args = self.evidence()
            del args[0][-1][key]
            self.assertEqual(evaluate(*args)["status"], "invalid")
        for field, value in (("common_peak_rss_kib", 3001), ("common_rss_samples", 0),
                             ("post_gc_bounds_ms", [25000, 24000]), ("client_rss_bounds_ms", [23000, 130000])):
            args = self.evidence()
            args[0][-1][field] = value
            self.assertEqual(evaluate(*args)["status"], "invalid")

    def test_delayed_explicit_observation_does_not_change_completion(self):
        args = self.evidence()
        args[1]["single"]["clients"][0]["data_observed_ms"] = 135000
        result = evaluate(*args)
        self.assertEqual(result["operational"]["status"], "pass")
        self.assertEqual(result["transfers"][0]["data_observed_ms"], 135000)
        self.assertEqual(result["transfers"][0]["complete_ms"], 101000)
        args[1]["single"]["clients"][0]["data_observed_ms"] = 100000
        self.assertEqual(evaluate(*args)["status"], "invalid")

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
        args[1]["single"]["clients"][0].update(completion_seconds=30, complete_ms=130000, data_observed_ms=130001)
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
        client.update(last_send_ms=130000, complete_ms=131000, data_observed_ms=131100, attempts=2,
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
