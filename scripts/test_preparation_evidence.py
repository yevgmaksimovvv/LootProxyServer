"""Preserve transport categories without shipping child output or changing retries."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from client_runtime import prepare_client
from performance_diagnostics import Diagnostics


class PreparationEvidenceTests(unittest.TestCase):
    def failed(self, reason, expected_attempts=1, *, info=False, timeout=False):
        output = "Could not resolve X. Could not GET 'https://maven.fabricmc.net/private?token=hidden'. " + reason
        if info:
            output = ("Could not resolve X. Failed to get resource: GET. [HTTP " + reason +
                      " Service Unavailable: https://maven.fabricmc.net/private?token=hidden]")
        output += "\n::warning::sensitive\n" + "." * 20000 + "\nBUILD FAILED in 1s\n"
        failure = subprocess.CompletedProcess([], 1, output)
        failure_type = subprocess.TimeoutExpired if timeout else subprocess.CalledProcessError
        effect = subprocess.TimeoutExpired(["gradle"], 240, output=output.encode()) if timeout else None
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            console = StringIO()
            with (redirect_stdout(console), patch("client_runtime.subprocess.run", return_value=failure, side_effect=effect) as run,
                  patch("client_runtime.time.sleep"), self.assertRaises(failure_type)):
                prepare_client(folder, benchmark=True)
            self.assertEqual(run.call_count, expected_attempts)
            log = folder / "client.log"
            log.write_text(console.getvalue())
            diagnostics = Diagnostics(folder, {})
            diagnostics.track(type("Process", (), {"pid": 42, "returncode": 1})(), "prepare", "runtime", log)
            row = diagnostics.snapshot()["prepare"]
            for secret in ("https", "hidden", "sensitive", "private", "maven.fabricmc.net", "::warning"):
                self.assertNotIn(secret, json.dumps(row))
            return set(row["milestones"])

    def test_terminal_failure_survives_long_log_and_preserves_retry_limits(self):
        for message, marker, attempts in [
            ("Received status code 429 from server", "http-429", 3),
            ("Received status code 503 from server", "http-503", 3),
            ("Read timed out", "timeout", 1),
            ("javax.net.ssl.SSLHandshakeException", "tls", 1),
            ("java.net.UnknownHostException", "dns", 1),
            ("Dependency verification failed", "integrity", 1),
            ("Undiagnosed error", "other", 1),
        ]:
            with self.subTest(message=message):
                stages = self.failed(message, attempts)
                self.assertIn("gradle-failure-" + marker, stages)
                self.assertIn("gradle-attempt-" + str(attempts), stages)
                self.assertIn("gradle-repository-fabric", stages)

    def test_info_responses_and_subprocess_timeouts_survive_a_long_log(self):
        for response in ("503", "HTTP/1.1 503"):
            with self.subTest(response=response):
                stages = self.failed(response, 3, info=True)
                self.assertIn("gradle-failure-http-503", stages)
                self.assertIn("gradle-repository-fabric", stages)
        self.assertIn("gradle-preparation-timeout", self.failed("Busy", timeout=True))

    def test_exact_preparation_labels_only_apply_to_runtime_output(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            log = folder / "client.log"
            log.write_text("PREPARE MARKER gradle-failure-dns\n"
                           "PREPARE MARKER gradle-failure-tls extra\n"
                           "PREPARE MARKER gradle-repository-private\n"
                           "SMOKE: initialized explicit client driver\n")
            diagnostics = Diagnostics(folder, {})
            for kind in ("runtime", "client", "server"):
                diagnostics.track(type("Process", (), {"pid": 42, "returncode": 1})(), kind, kind, log)
            results = diagnostics.snapshot()
            for kind, row in results.items():
                expected = {"client-driver-ready"}
                if kind == "runtime":
                    expected.add("gradle-failure-dns")
                self.assertEqual(set(row["milestones"]), expected, kind)
