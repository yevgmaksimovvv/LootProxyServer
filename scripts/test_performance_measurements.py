"""Small numeric fixtures from main run 49568179736, plus boundary cases."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import performance
from performance_evaluator import evaluate
import test_performance_evaluator as paired_fixtures


class WindowTests(unittest.TestCase):
    def test_raw_ticks_accept_equal_times_reject_gaps_nonfinite_and_time_reversal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ticks.tsv"
            first = "1000\t1\t1.5\t200\t0\n"
            path.write_text(first + "1000\t2\t2.5\t210\t0\n")
            self.assertEqual(len(performance.read_ticks(path)), 2)
            for row in ("1001\t3\t2.5", "1001\t1\t2.5", "999\t2\t1", "1001\t2\tnan"):
                path.write_text(first + row + "\t210\t0\n")
                with self.subTest(row=row), self.assertRaises(ValueError):
                    performance.read_ticks(path)

    def test_reload_owns_early_tick_even_beyond_padding(self):
        for gap, stall in ((175, 3341.348277), (81, 2886.341205), (467, 12622.976588)):
            with self.subTest(gap=gap):
                ticks = [(20000-gap, 11, stall, 500, 0), (20000, 12, 4, 600, 0),
                         (20050, 13, 5, 550, 1)]
                rss = [(19500, 105, 110), (19900, 100, 110)]
                initial = performance.window(ticks, rss, 20000, 20050, rss_padding=200)
                reload, sample = performance.reload_metrics(ticks, rss, 5000, 10000, 19999-gap, 7000)
                self.assertEqual(initial["mspt"]["p99"], 5)
                self.assertEqual(sample["mspt"]["n"], 1)
                self.assertEqual(reload["worst_tick_ms"], stall)
                self.assertEqual(sample["tick_bounds_ms"], [5000, 20000-gap])

    def test_inclusive_tick_end_and_padded_sparse_rss_have_independent_counts(self):
        ticks = [(1000 + i, 100+i, i+1.0, 200, 1) for i in range(100)]
        ticks += [(1100, 200, 10000, 1000, 2)]
        rss = [(799, 900, 900), (800, 100, 900), (1299, 200, 900), (1300, 999, 999)]
        sample = performance.window(ticks, rss, 1000, 1099, rss_padding=200)
        self.assertEqual(sample["tick_bounds_ms"], [1000, 1099])
        self.assertEqual(sample["rss_bounds_ms"], [800, 1299])
        self.assertEqual(sample["mspt"], {"n": 100, "median": 50.5, "p95": 95, "p99": 99, "max": 100})
        self.assertEqual(sample["rss_kib"]["n"], 2)
        self.assertEqual(sample["rss_kib"]["max"], 200)
        self.assertEqual(sample["heap_used_bytes"]["n"], 100)
        self.assertEqual(sample["max_active_transfers"], 1)
        single = performance.window(ticks, rss, 1000, 1000, rss_padding=200)
        self.assertIsNone(single["observed_tps"])
        self.assertEqual(single["rss_kib"]["n"], 1)
        with self.assertRaises(ValueError):
            performance.window(ticks, rss, 1000, 1099)

    def test_paired_reload_summary_uses_within_pair_differences(self):
        trials, network, env, paper, candidate = paired_fixtures.EvaluatorTests().evidence()
        for row, ready in zip(trials, [969, 1916, 2279, 944, 1221, 1961], strict=True):
            row["reload_ready_ms"] = ready
            row["post_gc_bounds_ms"][0] = 23000
            reload = row["reload"]
            reload["end_ms"] = reload["command_ms"] + ready
            if row["enabled"]:
                reload["publication_ms"] = reload["end_ms"]
            else:
                reload["first_tick_ms"] = reload["end_ms"]
                row["reload_first_tick_ms"] = ready
            for field in ("tick_bounds_ms", "rss_bounds_ms"):
                row["windows"]["reload"][field][1] = reload["end_ms"] + (200 if field == "rss_bounds_ms" else 0)
        result = evaluate(trials, network, env, paper, candidate)
        self.assertEqual(result["paired"]["reload_ready_ms"]["deltas"], [947, 1335, 740])
        self.assertEqual(result["paired"]["reload_ready_ms"]["median_delta"], 947)
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                performance, results=trials, network=network, OUT=Path(directory)), \
                patch.dict("os.environ", GITHUB_STEP_SUMMARY=""), redirect_stdout(io.StringIO()):
            performance.report()
            report = (Path(directory) / "report.md").read_text()
            self.assertIn("+947 ms", report)
            self.assertIn("diagnostic", report)


class ProbeLogTests(unittest.TestCase):
    def test_driver_markers_keep_receipt_observation_and_jei_separate(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            root = Path(directory)
            log = root / "client.log"
            server = root / "paper.log"
            log.touch()
            server.touch()
            project = root / "perf-Perf01"
            clients = [(SimpleNamespace(poll=lambda: 0), log, project)]
            journal = performance.PhaseEvidence(root / "phases.json")
            digest = "a"*64

            def signal(path, phase):
                with log.open("a") as out, server.open("a") as requests:
                    if path.name == "lootproxy-phase.txt":
                        print("PERF REQUEST Perf01 1000", file=requests)
                        print("Data not ready. Requesting data from server (Attempt 1/3)", file=out)
                        print("Finished receiving data", file=out)
                        print(f"PERF INITIAL DATA {phase} 32000 100 {digest} aci_ms={receipt}", file=out)
                        print(f"PERF INITIAL READY {phase} 33000", file=out)
                        print(f"NATIVE SMOKE PASS: ALI JEI parity fixtures [{phase}]", file=out)
                    else:
                        scheduled = int(phase)
                        print(f"PERF REQUEST Perf01 {scheduled + 1}", file=requests)
                        print(f"PERF SEND {scheduled} 1", file=out)
                        print(f"PERF COMPLETE {scheduled} {scheduled + 100} 1 100 {digest} 8 "
                              f"observed_ms={scheduled + 32000}", file=out)

            with patch.multiple(performance, create=True, OUT=root, journal=journal, signal_file=signal, network={}):
                for receipt, expected in (("1099", 1099), ("unavailable", None)):
                    group = performance.initial_sync(clients, "perf-expanded-1", server)
                    client = group["clients"][0]
                    self.assertEqual(client["aci_complete_ms"], expected)
                    self.assertEqual(client["data_observed_ms"], 32000)
                    self.assertEqual(client["jei_ready_ms"], 33000)
                    self.assertEqual(group["server_requests"], [("Perf01", "1000")])
                send, complete = performance.transfers(clients, "expanded", server, {project.name: 0})
                self.assertEqual(complete - send, 100)
                data = performance.network["expanded"]["clients"][0]
                self.assertEqual(data["completion_seconds"], 0.1)
                self.assertEqual(data["data_observed_ms"] - send, 32000)


class MatchedMemoryTests(unittest.TestCase):
    def test_raw_rss_rejects_negative_or_missing_high_water_and_bad_time_order(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rss.tsv"
            for data in ("", "1000\t1\t-1", "1000\t2", "1000\t1\t2\n999\t2\t3"):
                path.write_text(data)
                with self.subTest(data=data), self.assertRaises(ValueError):
                    performance.read_rss(path)

    def test_six_high_water_series_use_common_stages_only(self):
        peaks = [(1442856, 1474128), (1436416, 1487608), (1441576, 1476984)]
        trials, network, env, paper, candidate = paired_fixtures.EvaluatorTests().evidence()
        for row in trials:
            peak = peaks[int(row["trial"][5])-1][int(row["enabled"])]
            clients = row["trial"] == "pair-3-enabled"
            rss = [(1100, 300, 500), (22000, 800, peak), (23000, 600, peak-1),
                   (24000, 500, 1570016 if clients else peak), (25000, 200, 1700000)]
            row.update(performance.memory_metrics(rss, 1000, 22000, 24000, 24000 if clients else None, 25000))
            self.assertEqual(row["common_peak_rss_kib"], peak)
            self.assertEqual(row["common_rss_samples"], 3)
            self.assertEqual(row["process_peak_rss_kib"], 1700000)
            self.assertEqual(row["post_gc_rss_kib"], 800)
            self.assertEqual(row["common_last_rss_kib"], 600)
            if clients:
                self.assertEqual(row["client_rss_kib"]["max"], 500)
        pair = evaluate(trials, network, env, paper, candidate)["paired"]["common_peak_rss_kib"]
        self.assertEqual(pair["deltas"], [31272, 51192, 35408])
        self.assertEqual(pair["median_delta"], 35408)

    def test_spike_before_cutoff_retained_late_spike_diagnostic_only(self):
        def peaks(at):
            rss = [(100, 1, 1), (199, 2, 2), (200, 2, 2), (201, 2, 2)]
            rss[at] = (rss[at][0], 50, 50)
            data = performance.memory_metrics(rss, 90, 150, 200, None, 201)
            return data["common_peak_rss_kib"], data["process_peak_rss_kib"]
        self.assertEqual(peaks(1), (50, 50))
        self.assertEqual(peaks(2), (2, 50))
        self.assertEqual(peaks(3), (2, 50))

    def test_bad_boundaries_and_missing_samples_rejected(self):
        rows = [(100, 1, 1), (180, 2, 2), (230, 3, 3)]
        for rss, start, gc, end, launch, cleanup in (
                ([], 90, 150, 200, None, 210), (rows[:1], 90, 150, 200, None, 210),
                (rows[2:], 90, 150, 200, None, 210), (rows, 90, 150, 200, 190, 210),
                (rows, 90, 150, 200, None, 190), (rows, 90, 150, 200, 200, 210),
                (rows, 90, 200, 150, None, 210), (rows[::-1], 90, 150, 200, None, 210)):
            with self.subTest(rss=rss, end=end, launch=launch, cleanup=cleanup), self.assertRaises(ValueError):
                performance.memory_metrics(rss, start, gc, end, launch, cleanup)
