import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import signal
import subprocess

import performance


class Alive:
    returncode = None

    def poll(self):
        return self.returncode


class WaveTests(unittest.TestCase):
    def test_overlap_waits_for_both_current_render_ticks_before_release(self):
        # Replay the two different tick delays from a failed simultaneous send.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clients = []
            waits = []
            for name in ("perf-PerfAlpha", "perf-PerfBeta"):
                project = root / name
                (project / "run").mkdir(parents=True)
                log = project / "client.log"
                log.write_text("PERF ARMED 10000 10000\n")
                clients.append((Alive(), log, project))
                waits.append((name, clients[-1][0], log, log.stat().st_size))
            record = {"wave": "overlap"}
            clock = [10000]
            def acknowledge(path, command):
                if command.startswith("arm "):
                    self.assertEqual(command, "arm 10000")
                    project = path.parent.parent
                    clock[0] = 12178 if project.name.endswith("Alpha") else 15795
                    with (project / "client.log").open("a") as stream:
                        stream.write(f"PERF ARMED 10000 {clock[0]}\n")
                else:
                    self.assertEqual(clock[0], 15795)
                    performance_signal(path, command)

            performance_signal = performance.signal_file
            with patch.object(performance, "signal_file", side_effect=acknowledge), \
                    patch.object(performance, "now", side_effect=lambda: clock[0]):
                performance.schedule_transfers(clients, waits, record, performance.time.monotonic() + 110)
            self.assertEqual(record["armed_ms"], {"perf-PerfAlpha": 12178, "perf-PerfBeta": 15795})
            self.assertEqual(record["release_ms"], 15795)
            self.assertEqual(record["scheduled_send_ms"], 18295)
            for _, _, project in clients:
                self.assertEqual((project / "run/performance-request.txt").read_text(), "go 10000 18295")

    def test_stale_or_missing_arm_cannot_release_either_client(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clients = []
            waits = []
            for index in range(2):
                project = root / str(index)
                (project / "run").mkdir(parents=True)
                log = project / "client.log"
                log.write_text(f"PERF ARMED {10000 - index} 10001\n")
                proc = Alive()
                if index:
                    proc.returncode = 1
                clients.append((proc, log, project))
                waits.append((project.name, proc, log, 0))
            record = {"wave": "overlap"}
            with patch.object(performance, "now", return_value=10000), self.assertRaises(performance.WaveFailure):
                performance.schedule_transfers(clients, waits, record, performance.time.monotonic() + 110)
            self.assertNotIn("release_ms", record)
            for _, _, project in clients:
                self.assertEqual((project / "run/performance-request.txt").read_text(), "arm 10000")

    def test_client_exit_after_arming_blocks_release(self):
        with tempfile.TemporaryDirectory() as directory:
            clients = []
            waits = []
            for name in ("perf-PerfAlpha", "perf-PerfBeta"):
                project = Path(directory) / name
                (project / "run").mkdir(parents=True)
                log = project / "client.log"
                log.write_text("PERF ARMED 10000 10000\n")
                proc = Alive()
                clients.append((proc, log, project))
                waits.append((name, proc, log, 0))
            clients[0][0].returncode = 1
            with patch.object(performance, "now", return_value=10000), self.assertRaisesRegex(RuntimeError, "exited"):
                performance.schedule_transfers(clients, waits, {"wave": "overlap"}, performance.time.monotonic() + 110)
            for _, _, project in clients:
                self.assertEqual((project / "run/performance-request.txt").read_text(), "arm 10000")

    def test_arming_timeout_cannot_be_extended_by_delayed_release(self):
        projects = [Path("perf-PerfAlpha"), Path("perf-PerfBeta")]
        clients = [(Alive(), None, path) for path in projects]
        waits = [(path.name, process, log, 0) for process, log, path in clients]
        def stalled(waits, pattern, seconds, *, on_complete, deadline):
            for name, *_ in waits:
                on_complete(name, (None, "10001"), "")

        with patch.object(performance, "signal_file") as send, \
                patch.object(performance, "wait_wave", side_effect=stalled), \
                patch.object(performance, "now", return_value=10001), \
                patch.object(performance.time, "monotonic_ns", side_effect=[10_000_000_000, 25_000_000_000]), \
                self.assertRaisesRegex(RuntimeError, "arming deadline"):
            performance.schedule_transfers(clients, waits, {"wave": "overlap"}, 120)
        self.assertEqual(send.call_count, 2)

    def test_other_waves_keep_the_numeric_request(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "run").mkdir()
            for wave in ("single", "ordinary", "expanded"):
                record = {"wave": wave}
                with patch.object(performance, "now", return_value=10000):
                    performance.schedule_transfers([(Alive(), None, project)], [], record, 100)
                self.assertEqual((project / "run/performance-request.txt").read_text(), "12500")
                self.assertEqual(record, {"wave": wave, "scheduled_send_ms": 12500})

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


    def test_completion_at_or_after_deadline_is_rejected(self):
        for observed_at in (2.0, 2.1):
            with self.subTest(observed_at=observed_at), tempfile.TemporaryDirectory() as directory:
                log = Path(directory) / "alpha"
                log.write_text("PERF COMPLETE 123\n")
                clock = [0.0]
                class Delayed(Alive):
                    def poll(self):
                        clock[0] = observed_at
                        return None
                with self.assertRaisesRegex(RuntimeError, "alpha"):
                    performance.wait_wave([("alpha", Delayed(), log, 0)], r"PERF COMPLETE (\d+)",
                                          2.0, clock=lambda: clock[0])

    def test_callback_crossing_deadline_cannot_return_success(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "alpha"
            log.write_text("PERF COMPLETE 123\n")
            clock = [0.0]
            with self.assertRaisesRegex(RuntimeError, "alpha"):
                performance.wait_wave([("alpha", Alive(), log, 0)], r"PERF COMPLETE (\d+)", 2.0,
                                      on_complete=lambda *args: clock.__setitem__(0, 2.0),
                                      clock=lambda: clock[0])

    def test_completion_before_deadline_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "alpha"
            log.write_text("PERF COMPLETE 123\n")
            clock = [0.0]
            class Timely(Alive):
                def poll(self):
                    clock[0] = 1.99
                    return None
            result = performance.wait_wave([("alpha", Timely(), log, 0)], r"PERF COMPLETE (\d+)",
                                           2.0, clock=lambda: clock[0])
            self.assertEqual(result["alpha"][1], "123")

    def test_expired_absolute_deadline_cannot_get_new_allowance(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "alpha"
            log.write_text("PERF COMPLETE 123\n")
            with self.assertRaisesRegex(RuntimeError, "alpha"):
                performance.wait_wave([("alpha", Alive(), log, 0)], r"PERF COMPLETE (\d+)", 240,
                                      deadline=10.0, clock=lambda: 10.0)

    def test_cleanup_signals_every_client_before_waiting(self):
        self.assertTrue(hasattr(performance, "stop_groups"))
        import signal
        clock = [0.0]
        events = []
        class Process:
            def __init__(self, pid):
                self.pid = pid
                self.stopped = False
            def poll(self):
                return 0 if self.stopped else None
        a, b = Process(10), Process(20)
        def kill(pid, sig):
            process = a if pid == 10 else b
            if sig == 0:
                if process.stopped:
                    raise ProcessLookupError(pid)
                return
            events.append((pid, sig, clock[0]))
            if sig == signal.SIGKILL:
                process.stopped = True
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] >= 0.5:
                a.stopped = True
        with self.assertRaisesRegex(RuntimeError, "beta"):
            performance.stop_groups([("alpha", a), ("beta", b)], 1, 1,
                                    clock=lambda: clock[0], sleep=sleep, signal_group=kill)
        self.assertEqual(events[:2], [(10, signal.SIGTERM, 0), (20, signal.SIGTERM, 0)])
        self.assertEqual(events[2], (20, signal.SIGKILL, 1))
        self.assertLessEqual(clock[0], 2)


    def test_exited_wrapper_does_not_hide_live_group_members(self):
        class Wrapper(Alive):
            pid = 10
            returncode = 0

        clock = [0.0]
        signals = []
        active = {10}

        def kill(pid, sig):
            if pid not in active:
                raise ProcessLookupError(pid)
            if sig:
                signals.append(sig)
            if sig == signal.SIGKILL:
                active.remove(pid)

        with self.assertRaisesRegex(RuntimeError, "wrapper"):
            performance.stop_groups([("wrapper", Wrapper())], 1, 1,
                                    clock=lambda: clock[0],
                                    sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
                                    signal_group=kill)
        self.assertEqual(signals, [signal.SIGTERM, signal.SIGKILL])
        self.assertFalse(active)

    def test_final_cleanup_signals_all_groups_despite_stalled_child_and_signal_error(self):
        class Process(Alive):
            def __init__(self, pid):
                self.pid = pid

            def wait(self, timeout):
                raise subprocess.TimeoutExpired("child", timeout)

        stalled, denied, paper, wrapper = (Process(pid) for pid in (10, 20, 30, 40))
        wrapper.returncode = 0
        registered = {wrapper: "wrapper", paper: "Paper", denied: "denied", stalled: "stalled"}
        active = {p.pid: p for p in registered}
        events = []
        clock = [0.0]

        def kill(pid, sig):
            if pid not in active:
                raise ProcessLookupError(pid)
            if sig == 0:
                return
            events.append((pid, sig, clock[0]))
            if pid == 20:
                raise PermissionError("signal denied")
            if pid in (30, 40):
                active.pop(pid).returncode = -sig

        with patch.object(performance, "children", registered):
            with self.assertRaises(RuntimeError) as error:
                performance.stop_owned_groups(kill_only=True, kill_seconds=1,
                                              clock=lambda: clock[0],
                                              sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
                                              signal_group=kill)
            self.assertEqual(set(registered), {stalled, denied})
        self.assertEqual(events, [(pid, signal.SIGKILL, 0.0) for pid in (10, 20, 30, 40)])
        self.assertEqual(clock[0], 1)
        self.assertIn("stalled", str(error.exception))
        self.assertIn("denied", str(error.exception))
        self.assertIn("signal denied", str(error.exception))
        self.assertNotIn("Paper", str(error.exception))
        self.assertNotIn("wrapper", str(error.exception))

    def test_poll_error_does_not_prevent_other_groups_being_killed(self):
        class Broken(Alive):
            pid = 10

            def poll(self):
                raise OSError("poll failed")

        class Paper(Alive):
            pid = 20

        paper = Paper()
        signals = []
        clock = [0.0]

        def kill(pid, sig):
            if pid == 20 and paper.returncode is not None:
                raise ProcessLookupError(pid)
            if sig:
                signals.append((pid, sig))
                if pid == 20:
                    paper.returncode = -sig

        with self.assertRaisesRegex(RuntimeError, "poll failed"):
            performance.stop_groups([("broken", Broken()), ("Paper", paper)], kill_only=True,
                                    kill_seconds=1, clock=lambda: clock[0],
                                    sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
                                    signal_group=kill)
        self.assertEqual(signals, [(10, signal.SIGKILL), (20, signal.SIGKILL)])
        self.assertEqual(paper.returncode, -signal.SIGKILL)
        self.assertEqual(clock[0], 1)

    def test_raw_ticks_are_preserved_when_cleanup_raises(self):
        import threading
        with tempfile.TemporaryDirectory() as directory:
            source, destination = (Path(directory) / name for name in ("ticks", "evidence"))
            source.write_bytes(b"123\t1\t2.0\t3\t0\n")
            event = threading.Event()
            monitor = threading.Thread(target=event.wait, daemon=True)
            monitor.start()
            with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                with performance.measurement_evidence(event, monitor, source, destination):
                    raise RuntimeError("cleanup failed")
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertFalse(monitor.is_alive())


if __name__ == "__main__":
    unittest.main()
