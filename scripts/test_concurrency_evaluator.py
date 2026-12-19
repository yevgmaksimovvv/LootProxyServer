import copy
import unittest

import performance


def set_bounds(row):
    initial = row["initial"]
    explicit = row["explicit"]
    for wave, start, end in (
            ("initial", min(int(t) for _, t in initial["server_requests"]) - 1000,
             max(c["jei_ready_ms"] for c in initial["clients"])),
            ("explicit", min(c["first_send_ms"] for c in explicit["clients"]),
             max(c["complete_ms"] for c in explicit["clients"]))):
        row["windows"][wave].update(tick_bounds_ms=[start, end], rss_bounds_ms=[start-200, end+200])


class ConcurrencyEvidenceTests(unittest.TestCase):
    def evidence(self):
        candidate = "b" * 40
        distribution = {"n": 10, "median": 1, "p95": 2, "p99": 3, "max": 4}
        window = {"mspt": distribution, "heap_used_bytes": distribution,
                  "rss_kib": distribution, "observed_tps": 20, "tick_span_ms": 450, "max_active_transfers": 2}
        report = {"measurement_schema": 2, "candidate": candidate, "count": 2, "status": "complete",
                  "vanilla": None, "fixtures": {}, "peak_heap_bytes": 1000, "peak_rss_kib": 1000}
        for phase, size, digest in (("ordinary", 30000, "a" * 64), ("expanded", 60000, "c" * 64)):
            initial, explicit = {"clients": [], "server_requests": []}, {"clients": [], "server_requests": []}
            first, send = (10000, 20000) if phase == "ordinary" else (100000, 200000)
            for i, name in enumerate(("Perf01", "Perf02")):
                initial["clients"].append({"client": name, "bytes": size, "sha256": digest,
                                           "aci_complete_ms": first + 500 + i,
                                           "data_observed_ms": first + 600 + i, "jei_ready_ms": first + 1000 + i,
                                           "upstream_attempts": 1, "upstream_timeouts": 0})
                initial["server_requests"].append([name, str(first + i)])
                explicit["clients"].append({"client": "perf-" + name, "bytes": size, "sha256": digest,
                                            "decoded_loot_entries": 100, "first_send_ms": send + i,
                                            "last_send_ms": send + i, "complete_ms": send + 500 + i,
                                            "data_observed_ms": send + 510 + i,
                                            "attempts": 1, "sends": [[str(send + i), "1"]],
                                            "completion_seconds": 0.5})
                explicit["server_requests"].append([name, str(send + 10 + i)])
            report["fixtures"][phase] = {"fixture_sha256": digest, "snapshot": [size, (size + 24575)//24576, 100],
                                          "initial": initial, "explicit": explicit,
                                          "windows": {"initial": copy.deepcopy(window), "explicit": copy.deepcopy(window)}}
            set_bounds(report["fixtures"][phase])
        expanded = report["fixtures"]["expanded"]
        expanded["reload"] = {"command_ms": 90000, "event_ms": 91000, "publication_ms": 92345,
                              "rebuild_ms": 100, "first_tick_ms": 92346, "end_ms": 92346, "worst_tick_ms": 4}
        expanded["windows"]["reload"] = dict(window, tick_bounds_ms=[90000, 92346],
                                             rss_bounds_ms=[89800, 92546], max_active_transfers=0)
        environment = {"measurement_schema": 2, "candidate": candidate, "checkout": candidate, "concurrency": 2,
                       "fixture_sha256": "a" * 64, "paper_build": 272,
                       "upstream": "c8818b43eb006f68c342e40096ff1efa3e120fd9",
                       "cpu": "Architecture: x86_64\nCPU(s): 4\nModel name: AMD",
                       "memory": "MemTotal: 16000000 kB",
                       "java": "OpenJDK Runtime Environment Temurin-25.0.5.1+2",
                       "gradle": "Gradle 9.7.1", "runner_image": "20261129.15.1",
                       "java_flags": ["-Xms1g", "-Xmx3g", "-Dlootproxy.benchmark=true", "-Ddisable.watchdog=true"],
                       "steady_seconds": 15, "extra_tables": 1536, "trials": 3}
        return report, environment, {"build": 272}, candidate, 2

    def evaluate(self, args):
        self.assertTrue(hasattr(performance, "evaluate_concurrency"))
        return performance.evaluate_concurrency(*args)

    def test_complete_real_client_evidence(self):
        result = self.evaluate(self.evidence())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["timeout_margin_seconds"], 29.5)
        self.assertEqual(result["runner_identity"], {
            "measurement_schema": 2, "cpu_model": "AMD", "cpu_count": 4, "architecture": "x86_64",
            "runner_image": "20261129.15.1", "ram_gib_rounded": 15,
            "java_version": "Temurin-25.0.5.1+2", "gradle_version": "9.7.1",
            "upstream": "c8818b43eb006f68c342e40096ff1efa3e120fd9",
            "fixture_sha256": "a" * 64, "paper_build": 272,
            "java_flags": ["-Xms1g", "-Xmx3g", "-Dlootproxy.benchmark=true", "-Ddisable.watchdog=true"],
            "steady_seconds": 15, "extra_tables": 1536, "trials": 3})
        self.assertEqual(result["fixtures"]["ordinary"]["snapshot_sha256"], "a" * 64)
        initial = result["fixtures"]["expanded"]["initial"]["clients"][0]
        self.assertEqual((initial["attempts"], initial["retries"], initial["upstream_timeouts"]), (1, 0, 0))
        explicit = result["fixtures"]["expanded"]["explicit"]["clients"][0]
        self.assertEqual((explicit["attempts"], explicit["retries"], explicit["upstream_timeouts"]), (1, 0, 0))



    def test_late_client_tick_is_distinct_from_aci_completion_and_jei_readiness(self):
        args = self.evidence()
        row = args[0]["fixtures"]["expanded"]
        client = row["initial"]["clients"][0]
        client.update(aci_complete_ms=129999, data_observed_ms=131000, jei_ready_ms=131500)
        set_bounds(row)
        result = self.evaluate(args)
        self.assertEqual(result["status"], "pass")
        detail = result["fixtures"]["expanded"]["initial"]["clients"][0]
        self.assertEqual(detail["seconds"], 29.999)
        self.assertEqual(detail["complete_ms"], 129999)
        self.assertEqual(detail["data_observed_ms"], 131000)
        self.assertEqual(detail["jei_ready_ms"], 131500)
        self.assertEqual(detail["upstream_timeouts"], 0)
        client.update(aci_complete_ms=None)
        result = self.evaluate(args)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("deadline", result["reason"])
        client.update(data_observed_ms=125000)
        result = self.evaluate(args)
        self.assertEqual(result["status"], "pass")
        phase = result["fixtures"]["expanded"]["initial"]
        self.assertIsNone(phase["clients"][0]["complete_ms"])
        self.assertIsNone(phase["clients"][0]["seconds"])
        self.assertIsNone(phase["completion_spread_ms"])
        self.assertIsNone(result["timeout_margin_seconds"])

    def test_invalid_reload_bounds_bad_schema_or_missing_jei_cannot_pass(self):
        for case in ("schema", "reload", "overlap", "rss", "jei", "order", "missing"):
            with self.subTest(case=case):
                args = self.evidence()
                row = args[0]["fixtures"]["expanded"]
                if case == "schema":
                    del args[1]["measurement_schema"]
                elif case == "reload":
                    row.pop("reload")
                elif case == "overlap":
                    row["windows"]["initial"]["tick_bounds_ms"][0] = 92346
                    row["windows"]["initial"]["rss_bounds_ms"][0] = 92146
                elif case == "rss":
                    row["windows"]["initial"]["rss_bounds_ms"][0] -= 200
                elif case == "jei":
                    row["initial"]["clients"][0].pop("jei_ready_ms")
                elif case == "order":
                    row["initial"]["clients"][0]["aci_complete_ms"] = 100601
                else:
                    row["initial"]["clients"][0].pop("aci_complete_ms")
                self.assertEqual(self.evaluate(args)["status"], "invalid")

    def test_single_tick_window_and_reload_alert_are_diagnostic(self):
        args = self.evidence()
        row = args[0]["fixtures"]["expanded"]
        row["reload"]["worst_tick_ms"] = 2000
        row["windows"]["reload"]["mspt"] = {"n": 1, "median": 2000, "p95": 2000, "p99": 2000, "max": 2000}
        row["windows"]["reload"]["heap_used_bytes"] = {"n": 1, "median": 2, "p95": 2, "p99": 2, "max": 2}
        row["windows"]["reload"].update(observed_tps=None, tick_span_ms=0)
        result = self.evaluate(args)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reload_check"]["exceeded"], ["expanded"])

    def test_explicit_retries_are_reported_as_upstream_timeouts(self):
        args = self.evidence()
        explicit = args[0]["fixtures"]["expanded"]["explicit"]
        client = explicit["clients"][0]
        client.update(first_send_ms=200000, last_send_ms=230000, complete_ms=230500, data_observed_ms=230600,
                      attempts=2, sends=[["200000", "1"], ["230000", "2"]],
                      completion_seconds=30.5)
        explicit["server_requests"].append(["Perf01", "230010"])
        set_bounds(args[0]["fixtures"]["expanded"])
        result = self.evaluate(args)
        self.assertEqual(result["status"], "regression")
        measured = next(row for row in result["fixtures"]["expanded"]["explicit"]["clients"]
                        if row["client"] == "Perf01")
        self.assertEqual((measured["attempts"], measured["retries"], measured["upstream_timeouts"]),
                         (2, 1, 1))

    def test_incomplete_runner_identity_fails_closed(self):
        args = self.evidence()
        args[1]["cpu"] = "Model name: AMD"
        self.assertEqual(self.evaluate(args)["status"], "invalid")

    def test_missing_client_wrong_hash_and_unwitnessed_overlap_fail_closed(self):
        for mutation in ("client", "hash", "overlap", "candidate", "fixture", "count"):
            with self.subTest(mutation=mutation):
                args = self.evidence()
                report = args[0]
                expanded = report["fixtures"]["expanded"]
                if mutation == "client":
                    expanded["initial"]["clients"].pop()
                elif mutation == "hash":
                    expanded["explicit"]["clients"][0]["sha256"] = "d" * 64
                elif mutation == "overlap":
                    expanded["windows"]["explicit"]["max_active_transfers"] = 1
                elif mutation == "candidate":
                    report["candidate"] = "e" * 40
                elif mutation == "fixture":
                    expanded["fixture_sha256"] = report["fixtures"]["ordinary"]["fixture_sha256"]
                else:
                    report["count"] = 5
                self.assertEqual(self.evaluate(args)["status"], "invalid")

    def test_timeout_and_retry_are_operational_regressions(self):
        for mutation in ("timeout", "retry"):
            with self.subTest(mutation=mutation):
                args = self.evidence()
                initial = args[0]["fixtures"]["expanded"]["initial"]
                client = initial["clients"][0]
                if mutation == "timeout":
                    client.update(aci_complete_ms=130000, data_observed_ms=130000, jei_ready_ms=131000)
                else:
                    client.update(aci_complete_ms=130500, data_observed_ms=130500, jei_ready_ms=131000, upstream_timeouts=1,
                                  upstream_attempts=2)
                    initial["server_requests"].append(["Perf01", "130000"])
                set_bounds(args[0]["fixtures"]["expanded"])
                result = self.evaluate(args)
                self.assertEqual(result["status"], "regression")
                if mutation == "retry":
                    client = next(row for row in result["fixtures"]["expanded"]["initial"]["clients"]
                                  if row["client"] == "Perf01")
                    self.assertEqual((client["attempts"], client["retries"], client["upstream_timeouts"]),
                                     (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
