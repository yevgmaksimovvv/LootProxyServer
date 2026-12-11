import tempfile
from pathlib import Path
import unittest

import performance


class Alive:
    returncode = None

    def poll(self):
        return self.returncode


class WaveTests(unittest.TestCase):
    def test_completed_client_is_observed_before_stalled_client_deadline(self):
        self.assertTrue(hasattr(performance, "wait_wave"))
        with tempfile.TemporaryDirectory() as directory:
            alpha, beta = (Path(directory) / name for name in ("alpha", "beta"))
            alpha.write_text("PERF SEND 100 1\n")
            beta.write_text("PERF SEND 100 1\nPERF COMPLETE 123\n")
            time = [0.0]
            complete = []
            with self.assertRaisesRegex(RuntimeError, "alpha") as error:
                performance.wait_wave([("alpha", Alive(), alpha, 0), ("beta", Alive(), beta, 0)],
                                      r"PERF COMPLETE (\d+)", 2.0,
                                      on_complete=lambda name, match, data: complete.append((name, match[1])),
                                      clock=lambda: time[0],
                                      sleep=lambda seconds: time.__setitem__(0, time[0] + seconds))
            self.assertEqual(complete, [("beta", "123")])
            self.assertLessEqual(time[0], 2.01)
            self.assertIn("PERF SEND", str(error.exception))

    def test_all_unfinished_clients_reported_on_early_exit(self):
        self.assertTrue(hasattr(performance, "wait_wave"))
        with tempfile.TemporaryDirectory() as directory:
            a, b = (Path(directory) / name for name in ("alpha", "beta"))
            a.write_text("fatal process\n")
            b.write_text("PERF SEND 100 2\n")
            failed = Alive()
            failed.returncode = 1
            with self.assertRaises(RuntimeError) as error:
                performance.wait_wave([("alpha", failed, a, 0), ("beta", Alive(), b, 0)],
                                      r"PERF COMPLETE (\d+)", 2.0, clock=lambda: 0.0)
            for detail in ("alpha", "beta", "fatal process", "PERF SEND"):
                self.assertIn(detail, str(error.exception))


if __name__ == "__main__":
    unittest.main()
