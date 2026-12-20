"""Verify independent startup orchestration, not the real game assertions."""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import smoke
from benchmark_wave import stop_groups


class SmokeShutdownTests(unittest.TestCase):
    def test_jrei_control_drains_a_group_after_wrapper_exits(self):
        warning = "Failed to encode REI display test"
        # Wait for the child to become observable before the wrapper exits.
        # A finite child lifetime bounds the test even if cleanup regresses.
        child = "import time; print('ready', flush=True); time.sleep(10)"
        wrapper = ("import subprocess, sys; "
                   "child = subprocess.Popen([sys.executable, '-c', sys.argv[1]], stdout=subprocess.PIPE); "
                   "assert child.stdout.readline() == b'ready\\n'")
        process = subprocess.Popen([sys.executable, "-c", wrapper, child], start_new_session=True)
        try:
            self.assertEqual(process.wait(timeout=5), 0)
            os.killpg(process.pid, 0)
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                log = root / "paper-jrei-control.log"
                log.write_text(f"26.3-272\nEnabling JReiProxyServer v26.3.1\nDone (\n[JReiProxyServer] {warning}\n")
                with patch.object(smoke, "root", root), \
                     patch.object(smoke, "prepare_fixture", return_value=SimpleNamespace(server=root)), \
                     patch.object(smoke, "launch_paper", return_value=process):
                    smoke.jrei_warning_control(Path("paper.jar"), {warning})
            with self.assertRaises(ProcessLookupError):
                os.killpg(process.pid, 0)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)

    def test_stubborn_process_is_killed_and_primary_failure_is_preserved(self):
        body = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); time.sleep(10)"
        with subprocess.Popen([sys.executable, "-c", body], stdout=subprocess.PIPE,
                              start_new_session=True) as process:
            self.assertEqual(process.stdout.readline(), b"ready\n")
            failure = RuntimeError("game assertion failed")
            with patch.object(smoke, "stop_groups", partial(stop_groups, term_seconds=.1, kill_seconds=2)):
                with self.assertRaises(RuntimeError) as raised:
                    with smoke.smoke_process_groups({"stubborn": process}):
                        raise failure
            self.assertIs(raised.exception, failure)
            self.assertTrue(any("escalated=['stubborn']" in note for note in failure.__notes__))
            self.assertEqual(process.returncode, -signal.SIGKILL)
            with self.assertRaises(ProcessLookupError):
                os.killpg(process.pid, 0)


class SmokeStartupTests(unittest.TestCase):
    def test_both_startups_are_required_and_overlap(self):
        started = threading.Event()
        client_ready = threading.Event()
        process = Mock()
        process.poll.return_value = None

        def wait_for_paper(*args):
            started.set()
            self.assertTrue(client_ready.wait(3))

        def prepare(project):
            self.assertTrue(started.wait(3))
            client_ready.set()

        with patch.object(smoke, "wait", side_effect=wait_for_paper), patch.object(smoke, "prepare_client", side_effect=prepare):
            smoke.prepare_with_paper_startup(process, Path("paper.log"), Path("client"))

    def test_client_failure_terminates_paper_and_propagates(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        stopped = threading.Event()
        def wait_for_paper(*args):
            self.assertTrue(stopped.wait(3))
        with patch.object(smoke, "wait", side_effect=wait_for_paper), \
             patch.object(smoke, "prepare_client", side_effect=subprocess.CalledProcessError(1, ["gradle"])), \
             patch.object(smoke.os, "killpg", side_effect=lambda *args: stopped.set()) as kill:
            with self.assertRaises(subprocess.CalledProcessError):
                smoke.prepare_with_paper_startup(process, Path("paper.log"), Path("client"))
            kill.assert_called_once_with(123, smoke.signal.SIGTERM)

    def test_server_readiness_failure_is_not_swallowed(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        with patch.object(smoke, "wait", side_effect=RuntimeError("not ready")), \
             patch.object(smoke, "prepare_client"), patch.object(smoke.os, "killpg"):
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                smoke.prepare_with_paper_startup(process, Path("paper.log"), Path("client"))


class PreviewTests(unittest.TestCase):
    def test_only_completed_jei_capture_is_accepted(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp)
            with self.assertRaises(RuntimeError):
                smoke.require_jei_preview(game)
            image = game / "screenshots" / "lootproxy-zombie.png"
            image.parent.mkdir()
            image.write_bytes(b"not an image")
            with self.assertRaises(RuntimeError):
                smoke.require_jei_preview(game)


class RetryCycleTests(unittest.TestCase):
    def test_recovery_requires_two_registrations_even_without_recipe_sync(self):
        self.assertEqual(smoke.unavailable_sessions("minimal"), (("unavailable", 1), ("unavailable-reconnect", 1)))
        self.assertEqual(smoke.unavailable_sessions("jrei"), (("unavailable", 2),))
        with self.assertRaises(ValueError):
            smoke.unavailable_sessions("other")

    def test_requires_two_complete_ordered_cycles(self):
        requests = [f"[ali] Data not ready. Requesting data from server (Attempt {n}/3)" for n in range(1, 4)]
        exhausted = "[ali] CRITICAL: Could not fetch data from server after 3 attempts."
        cycle = "\n".join([*requests, exhausted, ""])
        smoke.verify_retry_cycles(cycle * 2)
        with self.assertRaisesRegex(RuntimeError, "two complete ALI retry cycles"):
            smoke.verify_retry_cycles(cycle)
        with self.assertRaisesRegex(RuntimeError, "two complete ALI retry cycles"):
            smoke.verify_retry_cycles(cycle + "\n".join([requests[1], requests[0], requests[2], exhausted]))
        with self.assertRaisesRegex(RuntimeError, "served ALI data"):
            smoke.verify_retry_cycles(cycle * 2 + "[ali] Started receiving data")


if __name__ == "__main__":
    unittest.main()
