"""Reject phase journals with impossible timing even when all metric summaries agree."""
from pathlib import Path
import tempfile
import unittest

from performance_evaluator import gate_pair, load_pair
from performance_replay import read_json, replay_evaluation
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import fixture_budget, write_json


class ReplayOrderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.candidate = "b" * 40
        environment = write_fixture(self.root, {"candidate": self.candidate, "checkout": self.candidate})
        self.budget = fixture_budget(environment)
        write_json(self.root / "evaluation.json", load_pair(self.root, self.candidate, self.budget))
        self.journal = self.root / "phases.json"
        self.records = read_json(self.journal)

    def phase(self, name, **details):
        return next(row for row in self.records if row["phase"] == name
                    and all(row.get(key) == value for key, value in details.items()))

    def rejected(self, reason):
        write_json(self.journal, self.records)
        with self.assertRaisesRegex(ValueError, reason):
            replay_evaluation(self.root, self.candidate, self.budget)

    def test_driver_observation_requires_completed_launches(self):
        wave = self.phase("client-launch-wave")
        wave["completed"]["perf-PerfBeta"]["observed_ms"] = wave["started_ms"]
        self.rejected("Client observation before launch polling")

    def test_send_waits_for_cooldown_even_if_phase_order_looks_valid(self):
        cooldown = self.phase("transfer-cooldown", wave="single")
        waiting = self.phase("transfer-wait", wave="single")
        complete = waiting["completed"]["perf-PerfAlpha"]["complete_ms"]
        cooldown["ended_ms"] = complete + 110
        waiting["started_ms"] = cooldown["ended_ms"]
        waiting["completed"]["perf-PerfAlpha"]["observed_ms"] = complete + 120
        self.rejected("Transfer sent before cooldown ended")

    def test_startup_marker_must_exist_when_wait_finishes(self):
        wait = self.phase("wait-log", actor="pair-1-baseline", pattern=r"PERF STARTUP (\d+) ([^\n]+)")
        wait.update(started_ms=100500, ended_ms=100505)
        self.rejected("Log marker after wait ended")

    def test_paper_start_marker_cannot_predate_trial(self):
        self.phase("trial", trial="pair-1-baseline")["started_ms"] += 1
        self.rejected("Process start outside launch owner")

    def test_warmup_process_cannot_predate_warmup_phase(self):
        self.phase("world-warmup")["started_ms"] += 2
        self.rejected("Process start outside launch owner")

    def test_collection_cannot_start_before_paper_launch_returns(self):
        launch = self.phase("paper-launch", actor="pair-1-baseline")
        startup = self.phase("paper-startup", trial="pair-1-baseline")
        launch["ended_ms"] = startup["started_ms"] = 100101
        self.rejected("Raw sample predates Paper launch")

    def test_reload_wait_cannot_start_before_command(self):
        self.phase("reload", trial="pair-1-baseline")["started_ms"] = 122550
        wait = self.phase("wait-log", actor="pair-1-baseline", pattern=r"PERF RELOAD (\d+)")
        wait["started_ms"] = 122550
        self.rejected("Reload wait started before the command")

    def test_reload_event_cannot_follow_its_log_wait(self):
        wait = self.phase("wait-log", actor="pair-1-baseline", pattern=r"PERF RELOAD (\d+)")
        wait.update(started_ms=122650, ended_ms=122660)
        self.rejected("Log marker after wait ended")

    def test_reload_publication_cannot_follow_its_log_wait(self):
        wait = self.phase("wait-log", actor="pair-1-enabled", started_ms=222760,
                          pattern=r"PERF SNAPSHOT_READY (\d+)")
        wait.update(started_ms=222725, ended_ms=222735)
        snapshot_wait = self.phase("wait-log", actor="pair-1-enabled", started_ms=222750)
        snapshot_wait.update(started_ms=222710, ended_ms=222720)
        self.rejected("Log marker after wait ended")

    def test_preexisting_log_marker_and_early_transfer_are_valid(self):
        startup_wait = self.phase("wait-log", actor="pair-1-baseline", pattern=r"PERF STARTUP (\d+) ([^\n]+)")
        startup_wait.update(started_ms=101001, ended_ms=101010)
        wait = self.phase("transfer-wait", wave="single")
        complete = wait["completed"]["perf-PerfAlpha"]["complete_ms"]
        wait["started_ms"] = complete + 1
        write_json(self.journal, self.records)
        self.assertTrue(gate_pair(replay_evaluation(self.root, self.candidate, self.budget),
                                  require_calibrated=True))


if __name__ == "__main__":
    unittest.main()
