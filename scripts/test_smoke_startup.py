"""Verify independent startup orchestration, not the real game assertions."""
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import smoke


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
