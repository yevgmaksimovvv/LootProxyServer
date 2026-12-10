import subprocess
import unittest
from unittest.mock import patch

from gradle_preflight import run_gradle_preflight


RATE_LIMIT = ("Cause: org.gradle.internal.resolve.ArtifactResolveException: Could not download dependency.jar\n"
              "Caused by: org.gradle.internal.resource.transport.http.HttpErrorStatusCodeException: "
              "Could not GET 'https://repo.maven.apache.org/maven2/example/dependency.jar'. "
              "Received status code 429 from server: Too Many Requests\nBUILD FAILED")


class GradlePreflightTests(unittest.TestCase):
    command = ["gradle", "-p", "integration/server", "runServer", "--dry-run"]

    def result(self, code, output):
        return subprocess.CompletedProcess(self.command, code, output)

    @patch("gradle_preflight.time.sleep")
    @patch("gradle_preflight.subprocess.run")
    def test_retries_rate_limited_resolution_then_succeeds(self, run, sleep):
        run.side_effect = [self.result(1, RATE_LIMIT), self.result(1, RATE_LIMIT),
                           self.result(0, "BUILD SUCCESSFUL")]
        run_gradle_preflight(self.command)
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [15, 30])
        self.assertTrue(all(call.args[0] == self.command for call in run.call_args_list))

    @patch("gradle_preflight.time.sleep")
    @patch("gradle_preflight.subprocess.run")
    def test_persistent_rate_limit_fails_after_three_attempts(self, run, sleep):
        run.return_value = self.result(1, RATE_LIMIT)
        with self.assertRaises(subprocess.CalledProcessError):
            run_gradle_preflight(self.command)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("gradle_preflight.time.sleep")
    @patch("gradle_preflight.subprocess.run")
    def test_non_rate_limit_failure_is_not_retried(self, run, sleep):
        for output in ("SMOKE FIXTURE FAILURE", RATE_LIMIT.replace("429", "404"),
                       RATE_LIMIT.replace("repo.maven.apache.org", "other.example")):
            with self.subTest(output=output):
                run.reset_mock()
                run.return_value = self.result(1, output)
                with self.assertRaises(subprocess.CalledProcessError):
                    run_gradle_preflight(self.command)
                run.assert_called_once()
                sleep.assert_not_called()

    @patch("gradle_preflight.time.sleep")
    @patch("gradle_preflight.subprocess.run")
    def test_success_without_retry(self, run, sleep):
        run.return_value = self.result(0, "BUILD SUCCESSFUL")
        run_gradle_preflight(self.command)
        run.assert_called_once()
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
