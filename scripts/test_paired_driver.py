"""Exercise the Java file barrier with one render-tick call per process."""
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from integration_fixture import signal_file


PACKAGE = "io.github.yevgmaksimovvv.lootproxy.test"
SOURCES = Path(__file__).resolve().parents[1] / "integration/client/src/main/java"
DRIVER = """
package io.github.yevgmaksimovvv.lootproxy.test;

import java.nio.file.*;

class Tick {
    public static void main(String[] args) throws Exception {
        Path request = Path.of("performance-request.txt");
        Thread render = Thread.currentThread();
        boolean send = RequestSignal.consume(request, Long.parseLong(args[0]), token -> {
            if (Files.exists(request) || Thread.currentThread() != render) throw new AssertionError();
            System.out.println("ARMED " + token);
        });
        System.out.println((send ? "SEND " : "IDLE ") + System.currentTimeMillis());
    }
}
"""


class PairedDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classes = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        driver = cls.classes / "Tick.java"
        driver.write_text(DRIVER)
        signal = SOURCES.joinpath(*PACKAGE.split("."), "RequestSignal.java")
        subprocess.run(["javac", "-d", cls.classes, signal, driver], check=True)

    def tick(self, command, timeout_ms=5000):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        request = directory / "performance-request.txt"
        if command is not None:
            signal_file(request, command)
        log = directory / "tick.log"
        with log.open("w") as out, log.with_suffix(".err").open("w") as err:
            proc = self.enterContext(subprocess.Popen(
                ["java", "-cp", self.classes, PACKAGE + ".Tick", str(timeout_ms)],
                cwd=directory, stdout=out, stderr=err))
        self.addCleanup(proc.kill)
        return proc, request, log

    def arm(self, timeout_ms=5000):
        proc, request, log = self.tick("arm 123", timeout_ms)
        deadline = time.monotonic() + 4
        while not log.read_text() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(log.read_text().splitlines(), ["ARMED 123"], log.with_suffix(".err").read_text())
        self.assertFalse(request.exists())
        return proc, request, log

    def test_late_second_tick_needs_no_more_ticks_after_both_arm(self):
        first = self.arm()
        time.sleep(.2)
        second = self.arm()
        self.assertIsNone(first[0].poll())
        target = time.time_ns() // 1_000_000 + 500
        for _, request, _ in (first, second):
            signal_file(request, f"go 123 {target}")
        for proc, request, log in (first, second):
            self.assertEqual(proc.wait(timeout=4), 0, log.with_suffix(".err").read_text())
            armed, sent = log.read_text().splitlines()
            self.assertEqual(armed, "ARMED 123")
            self.assertTrue(sent.startswith("SEND "))
            self.assertGreaterEqual(int(sent.split()[1]), target)
            self.assertFalse(request.exists())

    def test_numeric_commands_keep_nonblocking_tick_semantics(self):
        for command, result in ((None, "IDLE"), ("9223372036854775807", "IDLE"), ("1", "SEND")):
            with self.subTest(command=command):
                proc, request, log = self.tick(command)
                self.assertEqual(proc.wait(timeout=4), 0, log.with_suffix(".err").read_text())
                self.assertEqual(log.read_text().split()[0], result)
                self.assertEqual(request.exists(), command is not None and result == "IDLE")

    def test_invalid_arm_or_unsolicited_go_cannot_authorize_send(self):
        for command in ("arm 0", "arm -1", "arm +1", "arm 12 3", "go 123 456"):
            with self.subTest(command=command):
                proc, _, log = self.tick(command)
                self.assertNotEqual(proc.wait(timeout=4), 0)
                self.assertNotIn("ARMED", log.read_text())
                self.assertNotIn("SEND", log.read_text())

    def test_release_requires_matching_token_and_future_target(self):
        for command in ("go 124 {}", "go 123 0", "go 123 1", "go 123 {} extra", "go 123", "{}", "arm 123"):
            with self.subTest(command=command):
                proc, request, log = self.arm()
                signal_file(request, command.format(time.time_ns() // 1_000_000 + 500))
                self.assertNotEqual(proc.wait(timeout=4), 0)
                self.assertNotIn("SEND", log.read_text())

    def test_expiry_covers_missing_release_and_target_wait(self):
        for command in (None, "go 123 9223372036854775807"):
            with self.subTest(command=command):
                proc, request, log = self.arm(timeout_ms=500)
                if command:
                    signal_file(request, command)
                self.assertNotEqual(proc.wait(timeout=4), 0)
                self.assertIn("TimeoutException", log.with_suffix(".err").read_text())
                self.assertNotIn("SEND", log.read_text())

    def test_release_does_not_restart_the_timeout(self):
        proc, request, log = self.arm(timeout_ms=1000)
        time.sleep(.5)
        self.assertIsNone(proc.poll())
        signal_file(request, f"go 123 {time.time_ns() // 1_000_000 + 750}")
        self.assertNotEqual(proc.wait(timeout=4), 0)
        self.assertIn("TimeoutException", log.with_suffix(".err").read_text())
        self.assertNotIn("SEND", log.read_text())
