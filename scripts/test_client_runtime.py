import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from client_runtime import prepare_client, retry_delay


class ClientPreparationTests(unittest.TestCase):
    def test_only_confirmed_transient_resolution_is_retried(self):
        transient = "Could not resolve X. Could not GET 'https://example.test/x'. Received status code 429 from server"
        self.assertEqual(retry_delay(transient, 0), 15)
        self.assertEqual(retry_delay(transient + "\nRetry-After: 3", 0), 3)
        self.assertIsNone(retry_delay(transient + "\nRetry-After: 90", 0))
        self.assertIsNone(retry_delay(transient + "\nDependency verification failed", 0))
        self.assertIsNone(retry_delay("Plugin [id: 'x'] was not found", 0))
        self.assertIsNone(retry_delay("Assertion failed: HTTP 429", 0))
        info = "Plugin [id: 'x'] was not found\nFailed to get resource: GET. [HTTP HTTP/1.1 503 Service Unavailable: https://example.test/x]"
        self.assertEqual(retry_delay(info, 0), 15)

    def test_persistent_rate_limit_and_success(self):
        failure = subprocess.CompletedProcess([], 1, "Could not resolve X. Could not GET 'https://example.test/x'. Received status code 429 from server")
        success = subprocess.CompletedProcess([], 0, "OK")
        with tempfile.TemporaryDirectory() as directory:
            with patch("client_runtime.subprocess.run", side_effect=[failure, success]) as run, patch("client_runtime.time.sleep") as sleep:
                prepare_client(Path(directory))
                self.assertEqual(run.call_count, 2)
                sleep.assert_called_once_with(15)
            with patch("client_runtime.subprocess.run", return_value=failure) as run, patch("client_runtime.time.sleep"):
                with self.assertRaises(subprocess.CalledProcessError):
                    prepare_client(Path(directory))
                self.assertEqual(run.call_count, 3)


if __name__ == "__main__":
    unittest.main()
