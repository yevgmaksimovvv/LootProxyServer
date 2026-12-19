"""Reject phase journals with impossible timing even when all metric summaries agree."""
from pathlib import Path
import tempfile
import unittest

from performance_evaluator import gate_pair, load_pair
from performance_measurements import validate_transfer_schedule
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

    def test_steady_warmup_cannot_be_removed(self):
        steady = self.phase("steady", trial="pair-1-baseline")
        steady["started_ms"] = steady["tick_bounds_ms"][0]
        self.rejected("Steady warm-up")

    def test_reload_settle_cannot_be_shortened(self):
        gc = self.phase("post-gc", trial="pair-1-baseline")
        gc["started_ms"] -= 1
        self.rejected("Post-reload settling")

    def test_short_post_gc_is_invalid_even_when_rss_and_summaries_agree(self):
        label = "pair-1-baseline"
        gc = self.phase("post-gc", trial=label)
        gc["ended_ms"] = gc["gc_start_ms"] + 101
        path = self.root / "trials.json"
        trials = read_json(path)
        first = trials[0]
        common_start, _ = first["common_rss_bounds_ms"]
        first["common_rss_bounds_ms"][1] = first["post_gc_bounds_ms"][1] = gc["ended_ms"]
        rss = (self.root / (label + "-rss.tsv")).read_text(encoding="utf-8").splitlines()
        first["common_rss_samples"] = sum(common_start <= int(row.split("\t")[0]) < gc["ended_ms"] for row in rss)
        write_json(path, trials)
        self.rejected("Post-GC sampling")

    def test_same_player_cannot_request_again_before_server_cooldown(self):
        write_fixture(self.root, {"candidate": self.candidate, "checkout": self.candidate}, short_request_gap=True)
        self.records = read_json(self.journal)
        self.rejected("Transfer cooldown ended before clients were ready")
        single_receipt = self.phase("transfer-wait", wave="single")["ready_monotonic_ns"]["perf-PerfAlpha"]
        claimed_ready = single_receipt + 12_000_000_000
        self.phase("transfer-cooldown", wave="overlap")["ready_monotonic_ns"] = claimed_ready
        overlap = self.phase("transfer-wait", wave="overlap")
        overlap["ready_monotonic_ns"] = dict.fromkeys(overlap["completed"], claimed_ready + 1_000_000_000)
        self.rejected("Requests for the same player are too close")

    def test_scheduled_send_lead_cannot_be_shortened(self):
        waiting = self.phase("transfer-wait", wave="single")
        waiting["scheduled_send_ms"] -= 1
        self.rejected("Explicit transfer did not respect the scheduled send lead")

    def test_overlap_requires_all_clients_armed_before_release(self):
        wait = self.phase("transfer-wait", wave="overlap")
        original = dict(wait)
        alpha, beta = "perf-PerfAlpha", "perf-PerfBeta"
        started = wait["started_ms"]
        token, armed, release = (wait[field] for field in ("arm_token", "armed_ms", "release_ms"))
        changes = (
            ("missing arm token", {"arm_token": None}),
            ("arm predates wait", {"arm_token": started - 1}),
            ("boolean arm token", {"arm_token": True}),
            ("client armed before command", {"armed_ms": {**armed, alpha: token - 1}}),
            ("client armed after release", {"armed_ms": {**armed, beta: release + 1}}),
            ("boolean readiness", {"armed_ms": {**armed, beta: True}}),
            ("missing readiness map", {"armed_ms": None}),
            ("missing client", {"armed_ms": {alpha: armed[alpha]}}),
            ("unexpected client", {"armed_ms": {**armed, "perf-other": release}}),
            ("wrong client", {"armed_ms": {alpha: armed[alpha], "perf-other": release}}),
            ("boolean release timestamp", {"release_ms": True}),
            ("release lead too short", {"release_ms": release + 1}),
            ("release lead too long", {"release_ms": release - 1}),
        )
        for case, update in changes:
            with self.subTest(case=case):
                wait.update(original)
                wait.update(update)
                self.rejected("Invalid synchronized overlap schedule")

    def test_old_paired_schema_is_incompatible(self):
        path = self.root / "environment.json"
        environment = read_json(path)
        environment["paired_evidence_schema"] = 1
        write_json(path, environment)
        with self.assertRaisesRegex(ValueError, "Incompatible paired evidence schema"):
            replay_evaluation(self.root, self.candidate, self.budget)

    def test_overlap_requires_arm_elapsed_strictly_inside_monotonic_deadline(self):
        wait = self.phase("transfer-wait", wave="overlap")
        for elapsed in (None, True, 0.0, -1, 15_000_000_000, 15_000_000_001):
            with self.subTest(elapsed=elapsed):
                wait["arm_elapsed_ns"] = elapsed
                self.rejected("Invalid synchronized overlap schedule")

    def test_wall_clock_alone_does_not_prove_a_sleep(self):
        gc = self.phase("post-gc", trial="pair-1-baseline")
        gc["sampling_elapsed_ns"] -= 1
        self.rejected("Post-GC sampling")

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


class TransferScheduleDeadlineTests(unittest.TestCase):
    def test_overlap_deadlines_bound_each_stage(self):
        alpha, beta = "perf-PerfAlpha", "perf-PerfBeta"
        cooldown = {"ended_ms": 99_900, "ready_monotonic_ns": 12_000_002_000}
        ready_since = {alpha: 1000, beta: 2000}
        cases = (
            ("release exactly at deadline", 115_000, 117_510, 14_999_999_999, True),
            ("release beyond deadline", 115_001, 117_511, 14_999_999_999, False),
            ("last client sends exactly at deadline", 100_100, 120_080, 0, True),
            ("last client sends beyond deadline", 100_100, 120_081, 0, False),
        )
        for case, released, beta_send, elapsed, accepted in cases:
            with self.subTest(case=case):
                waiting = {
                    "wave": "overlap", "started_ms": 99_950, "arm_token": 100_000,
                    "armed_ms": {alpha: 100_020, beta: 100_080}, "release_ms": released,
                    "scheduled_send_ms": released + 2500, "arm_elapsed_ns": elapsed,
                    "ready_monotonic_ns": {alpha: 30_000_000_000, beta: 32_000_000_000},
                }
                clients = [{"client": alpha, "first_send_ms": released + 2505},
                           {"client": beta, "first_send_ms": beta_send}]
                if accepted:
                    validate_transfer_schedule(cooldown, waiting, clients, ready_since)
                else:
                    with self.assertRaisesRegex(ValueError, "Invalid synchronized overlap schedule"):
                        validate_transfer_schedule(cooldown, waiting, clients, ready_since)


if __name__ == "__main__":
    unittest.main()
