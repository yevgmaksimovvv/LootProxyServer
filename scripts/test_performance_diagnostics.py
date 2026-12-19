"""Reproduce a stalled client using the real benchmark deadline and teardown."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import performance
from performance_diagnostics import Diagnostics


def stalled_wave(directory, seconds):
    performance.OUT = directory
    command = [sys.executable, "-u", "-c"]
    ready_marker = "SMOKE: initialized explicit client driver"

    def run():
        with performance.journal.phase("client-launch-wave", deadline_seconds=240) as record:
            ready = performance.launch(
                [*command, f"import time; print({ready_marker!r}); time.sleep(120)"],
                directory, directory / "Perf01.log", actor="Perf01", kind="client")
            stalled = performance.launch(
                [*command, "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                 "print('SMOKE: tick 200, phase , screen none, connected false'); "
                 "print('accessToken=synthetic-secret-sentinel'); time.sleep(120)"],
                directory, directory / "Perf02.log", actor="Perf02", kind="client")
            performance.await_clients(
                record, [("Perf01", ready, directory / "Perf01.log", 0),
                         ("Perf02", stalled, directory / "Perf02.log", 0)],
                ready_marker, 240)

    return performance.run_guarded(run, time.monotonic() + seconds, performance.diagnostic_metadata("synthetic"))


def verify(directory, returncode):
    checks = unittest.TestCase()
    checks.assertEqual(returncode, 124)
    summary = json.loads((directory / "diagnostics.json").read_text())
    checks.assertEqual(summary["outcome"], "deadline")
    checks.assertEqual(summary["last_work_phase"], "client-launch-wave")
    checks.assertEqual(summary["missing_clients"], ["Perf02"])
    checks.assertEqual(summary["cleanup"], "complete")
    stalled = summary["processes"]["Perf02"]
    checks.assertEqual(stalled["returncode"], -9)
    checks.assertEqual(stalled["last_progress"]["stage"], "client-tick")
    if Path("/proc/self/stat").is_file():
        checks.assertGreater(stalled["resources"]["members"], 0)
        checks.assertGreater(stalled["resources"]["rss_kib"], 0)
        checks.assertGreaterEqual(stalled["resources"]["cpu_ticks"], 0)
    for name in ("diagnostics.json", "phases.json"):
        checks.assertNotIn("synthetic-secret-sentinel", (directory / name).read_text())
    checks.assertFalse((directory / "concurrency.json").exists())


class DeadlineTests(unittest.TestCase):
    def test_expired_budget_preserves_evidence_without_launching_work(self):
        with tempfile.TemporaryDirectory() as path, patch.object(performance, "OUT", Path(path)):
            result = performance.run_guarded(
                lambda: self.fail("An expired budget must not launch work"),
                time.monotonic() - 1, {"scenario": "synthetic"})
            self.assertEqual(result, 124)
            phases = json.loads((Path(path) / "phases.json").read_text())
            self.assertEqual([(phase["phase"], phase["status"]) for phase in phases],
                             [("benchmark", "failed"), ("final-cleanup", "success")])

    def test_stalled_client_is_killed_and_partial_evidence_is_safe(self):
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            started = time.monotonic()
            result = subprocess.run([sys.executable, __file__, "--stall", path],
                                    timeout=8, capture_output=True, text=True)
            self.assertLess(time.monotonic() - started, 7)
            self.assertEqual(result.returncode, 124, result.stderr)
            verify(directory, result.returncode)
            self.assertNotIn("synthetic-secret-sentinel", result.stdout + result.stderr)


    def test_sampler_write_failure_fails_run_and_preserves_cleanup(self):
        failed = threading.Event()

        def fail_write(path, data):
            failed.set()
            raise OSError("private-sampler-error")

        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            processes = []

            def work():
                processes.append(performance.launch(
                    [sys.executable, "-c", "import time; time.sleep(120)"], directory,
                    directory / "client.log", actor="Perf01", kind="client"))
                self.addCleanup(processes[-1].stdin.close)
                self.assertTrue(failed.wait(5))

            console = StringIO()
            with (patch.object(performance, "OUT", directory),
                  patch("performance_diagnostics.write_json", side_effect=fail_write),
                  redirect_stdout(console), redirect_stderr(console)):
                result = performance.run_guarded(work, time.monotonic() + 8, {"scenario": "synthetic"})
            self.assertEqual(result, 1)
            summary = json.loads((directory / "diagnostics.json").read_text())
            self.assertEqual(summary["outcome"], "failed")
            self.assertEqual(summary["sampler"]["status"], "failed")
            self.assertEqual(summary["cleanup"], "complete")
            self.assertEqual(processes[0].returncode, -9)
            self.assertNotIn("private-sampler-error", console.getvalue())
            self.assertNotIn("private-sampler-error", json.dumps(summary))

    def test_sampler_join_timeout_fails_run_and_preserves_cleanup(self):
        entered, release, exited = threading.Event(), threading.Event(), threading.Event()

        def stalled_sample(_, stop_event):
            entered.set()
            release.wait(10)
            exited.set()

        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            processes = []

            def work():
                self.assertTrue(entered.wait(2))
                processes.append(performance.launch(
                    [sys.executable, "-c", "import time; time.sleep(120)"], directory,
                    directory / "client.log", actor="Perf01", kind="client"))
                self.addCleanup(processes[-1].stdin.close)

            try:
                with (patch.object(performance, "OUT", directory),
                      patch.object(Diagnostics, "sample", stalled_sample)):
                    result = performance.run_guarded(work, time.monotonic() + 5, {"scenario": "synthetic"})
            finally:
                release.set()
                self.assertTrue(exited.wait(2))
            self.assertEqual(result, 1)
            summary = json.loads((directory / "diagnostics.json").read_text())
            self.assertEqual(summary["outcome"], "failed")
            self.assertEqual(summary["sampler"]["status"], "join-timeout")
            self.assertEqual(summary["cleanup"], "complete")
            self.assertEqual(processes[0].returncode, -9)


class ProcessEvidenceTests(unittest.TestCase):
    def test_runner_shutdown_breadcrumb_is_numeric_and_excludes_child_text(self):
        from performance_diagnostics import heartbeat
        rows = {"secret": {"returncode": None, "resources": {"rss_kib": 86, "cpu_ticks": 7},
                           "last_progress": {"stage": "::danger::"}},
                "finished": {"returncode": 0, "resources": {"rss_kib": 42, "cpu_ticks": 8}},
                "other": {"returncode": None, "resources": None}}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "meminfo"
            path.write_text("MemAvailable:  137 kB\nSwapFree: 2 kB\nPrivate: secret\n")
            self.assertEqual(heartbeat(rows, path),
                             {"running": 2, "observed": 1, "rss_kib": 86, "cpu_ticks": 7,
                              "MemAvailable": 137, "SwapFree": 2})
            path.unlink()
            self.assertNotIn("MemAvailable", heartbeat(rows, path))

    def test_runner_heartbeat_preserves_absolute_host_counters_and_explicit_zero(self):
        from performance_diagnostics import heartbeat

        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            (proc / "pressure").mkdir()
            (proc / "pressure/memory").write_text(
                "some avg10=2.75 avg60=4.00 avg300=0.05 total=1402500\n"
                "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
            (proc / "vmstat").write_text("oom_kill 4\npswpin 0\npswpout 101\nnr_free_pages 99\n")
            result = heartbeat({}, proc / "meminfo")
            self.assertEqual(result.get("memory_psi"), {
                "some_avg10": 2.75, "some_total_us": 1402500, "full_avg10": 0.0, "full_total_us": 0})
            self.assertEqual(result.get("vmstat"), {"oom_kill": 4, "pswpin": 0, "pswpout": 101})
            self.assertIsNone(result["rss_kib"])
            self.assertIsNone(result["cpu_ticks"])

    def test_runner_heartbeat_omits_unavailable_or_malformed_host_fields(self):
        from performance_diagnostics import heartbeat

        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            missing = heartbeat({}, proc / "meminfo")
            for key in ("MemAvailable", "SwapFree", "memory_psi", "vmstat", "threads", "server"):
                self.assertNotIn(key, missing)
            self.assertIsNone(missing["rss_kib"])
            (proc / "pressure").mkdir()
            (proc / "pressure/memory").write_text(
                "some avg10=123.00 avg60=0.00 avg300=0.00 total=9\n"
                "full avg10=NaN avg60=0.00 avg300=0.00 total=secret\n")
            (proc / "vmstat").write_text("oom_kill -1\npswpin 12\npswpout secret\n")
            malformed = heartbeat({}, proc / "meminfo")
            self.assertEqual(malformed["memory_psi"], {"some_total_us": 9})
            self.assertEqual(malformed["vmstat"], {"pswpin": 12})

    def test_runner_heartbeat_keeps_only_live_allowlisted_client_stages_and_server_tick(self):
        from performance_diagnostics import heartbeat

        def client(stage, returncode=None):
            return {"kind": "client", "returncode": returncode, "resources": None,
                    "last_progress": {"stage": stage, "log_clock": "private-clock"}}

        def server(tick, active_transfers, timestamp_ms, returncode=None):
            return {"kind": "server", "returncode": returncode,
                    "resources": {"rss_kib": 122, "cpu_ticks": 7, "threads": 8},
                    "queue": {"tick": tick, "active_transfers": active_transfers,
                              "timestamp_ms": timestamp_ms, "private-key": "private-value"}}

        rows = {"future-secret": client("private-stage"), "clientA": client("jei-ready"),
                "clientB": client("jei-ready"), "clientC": client("transfer-send"),
                "old-client": client("transfer-complete", returncode=0),
                "serverA": server(50, 0, 100), "serverB": server(80, 2, 200),
                "stopped-server": server(90, 4, 300, returncode=0)}
        with tempfile.TemporaryDirectory() as temp:
            result = heartbeat(rows, Path(temp) / "meminfo")
        self.assertEqual(result.get("client_stages"), {"jei-ready": 2, "transfer-send": 1})
        self.assertEqual(result.get("server"), {"tick": 80, "active_transfers": 2, "timestamp_ms": 200})
        self.assertEqual(result.get("threads"), 16)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("future-secret", json.dumps(result))

    def test_process_group_stat_reports_threads_only_for_readable_members(self):
        from performance_diagnostics import group_resources

        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            processes = {
                "17": "17 (worker (name)) S 1 77 77 0 -1 0 0 0 0 0 6 9 0 0 20 0 7 0 100 2048 4",
                "18": "18 (worker) S 1 77 77 0 -1 0 0 0 0 0 0 0 0 0 20 0 2 0 100 2048 0",
                "19": "19 (bad stat) S 1 77",
                "20": "20 (outside group) S 1 88 88 0 -1 0 0 0 0 0 6 9 0 0 20 0 44 0 100 2048 4",
            }
            for pid, row in processes.items():
                (proc / pid).mkdir()
                (proc / pid / "stat").write_text(row + "\n")
            result = group_resources({77}, proc)
        self.assertEqual(result, {77: {"members": 2, "rss_kib": 4 * (os.sysconf("SC_PAGE_SIZE") // 1024),
                                       "cpu_ticks": 15, "threads": 9}})

    def test_runner_heartbeat_excludes_stale_resource_samples_from_totals(self):
        from performance_diagnostics import heartbeat

        rows = {"fresh": {"returncode": None, "resources": {"sampled_ms": 200, "rss_kib": 0,
                                                          "cpu_ticks": 0, "threads": 2}},
                "stale": {"returncode": None, "resources": {"sampled_ms": 100, "rss_kib": 86,
                                                          "cpu_ticks": 7, "threads": 3}}}
        with tempfile.TemporaryDirectory() as temp:
            result = heartbeat(rows, Path(temp) / "meminfo", sampled_ms=200)
        self.assertEqual(result, {"running": 2, "observed": 1, "rss_kib": 0, "cpu_ticks": 0, "threads": 2})

    def test_archived_queue_stays_with_its_trial_after_work_path_reused(self):
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            capture = Diagnostics(directory, {})
            ticks = directory / "performance-ticks.tsv"
            with subprocess.Popen([sys.executable, "-c", "pass"]) as previous:
                previous.wait()
                capture.track(previous, "pair-1-baseline", "server", directory / "previous.log", ticks)
                event = threading.Event()
                monitor = threading.Thread(target=event.wait, daemon=True)
                monitor.start()
                with performance.measurement_evidence(event, monitor, ticks,
                                                      directory / "pair-1-baseline-ticks.tsv"):
                    ticks.write_text("100\t3\t1.5\t42\t0\n")
                ticks.write_text("200\t11\t2.0\t42\t2\n")
                actors = capture.snapshot()
            self.assertEqual(actors["pair-1-baseline"]["queue"],
                             {"timestamp_ms": 100, "tick": 3, "active_transfers": 0})

    def test_version_probes_keep_only_identity_fields(self):
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            for name, line in (
                    ("java", "OpenJDK Runtime Environment Temurin-25.0.2+10 (build 25.0.2+10)"),
                    ("gradle", "Gradle 9.7.1")):
                script = directory / name
                script.write_text(
                    '#!/bin/sh\ntest -z "$JAVA_TOOL_OPTIONS" || exit 78\n'
                    'printf "%s\\n" "Picked up JAVA_TOOL_OPTIONS: private-marker" >&2\n'
                    f"printf '%s\\n' '{line}' 'unrelated process output'\n")
                script.chmod(0o700)
            console = StringIO()
            with (patch.dict(os.environ, {"PATH": path, "JAVA_TOOL_OPTIONS": "-Dkey=private-marker"}),
                  redirect_stdout(console), redirect_stderr(console)):
                versions = performance.tool_versions()
            self.assertEqual(versions, {"java": "Temurin-25.0.2+10", "gradle": "Gradle 9.7.1"})
            self.assertEqual(console.getvalue(), "")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stall", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--status", type=int)
    args = parser.parse_args()
    if args.stall:
        sys.exit(stalled_wave(args.stall, 1.5))
    if args.verify:
        verify(args.verify, args.status)
    else:
        unittest.main()
