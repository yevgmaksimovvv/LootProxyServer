"""Reproduce a stalled client using the real benchmark deadline and teardown."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import performance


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
        from unittest.mock import patch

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
