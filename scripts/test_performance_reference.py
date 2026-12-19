"""Offline-only checks using temporary synthetic paired archives and no runner access."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ci_artifact import PINNED_UPSTREAM_REVISION, create_manifest, sha256
from performance_budget import limits
from performance_certification import configuration
from performance_evaluator import load_pair
from performance_replay import PAIRED_FILES, replay_evaluation
from test_ci_artifact import EXPECTED_ARTIFACTS
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import write_json

REFERENCE = Path(__file__).with_name("performance_reference.py")
CERTIFICATION = Path(__file__).with_name("performance_certification.py")
RUNNER = "controlled-test"
IMAGE = "controlled-image-1"
CANDIDATE = "b" * 40


def dispatch(candidate, run, attempt="1"):
    return {"GITHUB_REPOSITORY": "example/LootProxyServer", "GITHUB_REPOSITORY_ID": "1482597314",
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_PROTECTED": "true", "GITHUB_SHA": candidate,
            "GITHUB_WORKFLOW_REF": "example/LootProxyServer/.github/workflows/performance-reference.yml@refs/heads/main",
            "GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": attempt, "RUNNER_NAME": RUNNER, "RUNNER_OS": "Linux",
            "RUNNER_ENVIRONMENT": "self-hosted", "ImageVersion": IMAGE,
            "LOOTPROXY_CACHE_MODE": "disabled"}


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.budget = self.root / "review.json"

    def prepare(self, name, candidate, run, attempt="1", *, noisy=False, regression=False):
        root = self.root / name
        props = root / "native/gradle.properties"
        props.parent.mkdir(parents=True)
        props.write_text("releaseVersion=0.2.0-rc.2\n")
        for relative in EXPECTED_ARTIFACTS:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
        manifest = create_manifest(root, candidate, PINNED_UPSTREAM_REVISION)
        binding = {"candidate": candidate, "checkout": candidate, "upstream": PINNED_UPSTREAM_REVISION,
                   "build_manifest_sha256": sha256(manifest), "run_id": run, "run_attempt": attempt,
                   "runner_name": RUNNER, "runner_environment": "self-hosted"}
        folder = root / "performance-results"
        folder.mkdir()
        write_fixture(folder, binding, noisy=noisy, regression=regression)
        write_json(folder / "evaluation.json", load_pair(folder, candidate))
        return folder, dispatch(candidate, run, attempt)

    def collect(self, folder, context):
        from performance_reference import collect
        with patch.dict(os.environ, context, clear=True):
            digest = collect(folder.parent, folder, context["GITHUB_SHA"], RUNNER, IMAGE)
        self.assertEqual(digest, sha256(folder / "reference.json"))
        self.assertEqual({p.name for p in folder.iterdir()}, {*PAIRED_FILES, "reference.json"})
        return folder, digest

    def sources(self):
        return [self.collect(*self.prepare("one", "a" * 40, "101")),
                self.collect(*self.prepare("two", "c" * 40, "102", "2", noisy=True))]

    def test_cli_build_and_preflight_require_reviewed_independent_evidence(self):
        args = ["--approved-runner", RUNNER, "--approved-image", IMAGE]
        sources = []
        for i, sha in enumerate(("a" * 40, "c" * 40), 1):
            folder, context = self.prepare(str(i), sha, str(i), noisy=i == 2)
            result = subprocess.run([sys.executable, str(REFERENCE), "collect", "--candidate", sha, *args],
                                    env={**os.environ, **context}, cwd=folder.parent, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            digest = sha256(folder / "reference.json")
            self.assertIn(digest, result.stdout)
            self.assertFalse((folder / "certificate.json").exists())
            sources.extend(["--reference", str(folder), digest])
        result = subprocess.run([sys.executable, str(REFERENCE), "build", *args, *sources],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.budget.write_text(result.stdout)
        profile = json.loads(result.stdout)["profiles"][0]
        self.assertEqual([r["run_id"] for r in profile["references"]], [1, 2])
        self.assertEqual(limits(profile)["common_peak_rss_kib"], {"baseline_range_limit": 2, "median_delta_limit": 1})
        self.assertEqual(limits(profile)["reload_ready_ms"]["median_delta_limit"], 50)
        for sha, code in ((CANDIDATE, 0), ("c" * 40, 1)):
            preflight = subprocess.run([sys.executable, str(CERTIFICATION), "preflight", *args,
                                        "--budget", str(self.budget), "--candidate", sha],
                                       capture_output=True, text=True)
            self.assertEqual(preflight.returncode, code, preflight.stderr)

    def test_wrong_event_runner_build_or_failed_operational_trial_cannot_collect(self):
        from performance_reference import collect
        folder, context = self.prepare("one", "a" * 40, "101")
        for key in context:
            with self.subTest(key=key), patch.dict(os.environ, {**context, key: "wrong"}, clear=True):
                with self.assertRaises((ValueError, RuntimeError)):
                    collect(folder.parent, folder, context["GITHUB_SHA"], RUNNER, IMAGE)
                self.assertFalse((folder / "reference.json").exists())
        with patch.dict(os.environ, context, clear=True):
            (folder / "harness-exit-code.txt").write_text("1")
            with self.assertRaises((ValueError, RuntimeError)):
                collect(folder.parent, folder, context["GITHUB_SHA"], RUNNER, IMAGE)
            (folder / "harness-exit-code.txt").write_text("0")
            (folder.parent / EXPECTED_ARTIFACTS[0]).write_bytes(b"edited")
            with self.assertRaises(RuntimeError):
                collect(folder.parent, folder, context["GITHUB_SHA"], RUNNER, IMAGE)

    def test_missing_duplicate_or_tampered_archives_do_not_build(self):
        from performance_reference import build_budget
        first, second = self.sources()
        for sources in ([first], [first, first], [first, (second[0], "1" * 64)],
                        [first, self.collect(*self.prepare("retry", "d" * 40, "101", "3", noisy=True))],
                        [first, self.collect(*self.prepare("repeat", "a" * 40, "103", noisy=True))],
                        [first, self.collect(*self.prepare("copied", "d" * 40, "104"))]):
            with self.subTest(sources=sources), self.assertRaises((ValueError, RuntimeError)):
                build_budget(sources, RUNNER, IMAGE)
        (second[0] / "extra.txt").touch()
        with self.assertRaises(ValueError):
            build_budget([first, second], RUNNER, IMAGE)
        (second[0] / "extra.txt").unlink()
        # A late sample outside the common window still belongs to the reviewed archive.
        raw = second[0] / "pair-1-baseline-rss.tsv"
        rows = raw.read_text().splitlines()
        rows[-1] = rows[-1].replace("\t1000\t", "\t1001\t")
        raw.write_text("\n".join(rows) + "\n")
        with self.assertRaises(ValueError):
            build_budget([first, second], RUNNER, IMAGE)

    def test_hardware_design_and_fixture_must_match_between_archives_and_candidate(self):
        from performance_reference import build_budget
        first, second = self.sources()
        budget = build_budget([second, first], RUNNER, IMAGE)
        self.assertEqual(budget, build_budget([first, second], RUNNER, IMAGE))
        folder, _ = self.prepare("candidate", CANDIDATE, "103")
        self.assertEqual(replay_evaluation(folder, CANDIDATE, budget)["statistical"]["status"], "pass")
        env = json.loads((folder / "environment.json").read_text())
        changes = {"cpu": env["cpu"].replace("AMD", "other"), "memory": "MemTotal: 16000001 kB",
                   "runner_environment": "github-hosted", "runner_name": "wrong", "runner_image": "wrong",
                   "java": "Temurin-25.1+3", "gradle": "Gradle 9.7.2", "fixture_sha256": "a" * 64,
                   "seed": 12, "paper_build": 271, "upstream": "e" * 40, "trials": 2, "extra_tables": 2,
                   "steady_seconds": 13, "measurement_schema": 1, "paired_evidence_schema": 2,
                   "java_flags": ["-Xmx9g"], "client_heap": "2g/4g", "tick_target": 19,
                   "rss_sample_seconds": 0.1, "jei": "other", "run_id": "101"}
        for field, value in changes.items():
            write_json(folder / "environment.json", {**env, field: value})
            with self.subTest(field=field):
                self.assertIn(load_pair(folder, CANDIDATE, budget)["statistical"]["status"],
                              {"uncalibrated", "invalid"})
        write_json(folder / "environment.json", {**env, "memory": "MemTotal: 16000001 kB"})
        changed = self.collect(folder, dispatch(CANDIDATE, "103"))
        with self.assertRaises(ValueError):
            build_budget([second, changed], RUNNER, IMAGE)

    def test_preflight_validates_profile_receipts_and_rejects_candidate_reuse(self):
        from performance_reference import build_budget
        budget = build_budget(self.sources(), RUNNER, IMAGE)
        write_json(self.budget, budget)
        for runner, image, candidate in ((RUNNER, "wrong", CANDIDATE), ("wrong", IMAGE, CANDIDATE),
                                         (RUNNER, IMAGE, "a" * 40), (RUNNER, IMAGE, "c" * 40),
                                         (RUNNER, "unknown", CANDIDATE), (RUNNER, "", CANDIDATE)):
            with self.subTest(runner=runner, image=image, candidate=candidate), self.assertRaises((ValueError, RuntimeError)):
                configuration(self.budget, runner, candidate=candidate, approved_image=image)
        for field, value in (("fixture_sha256", "d"*64), ("cpu_count", 8), ("runner_image", "local"),
                             ("java_flags", []), ("measurement_schema", 3), ("steady_seconds", True)):
            changed = copy.deepcopy(budget)
            changed["profiles"][0]["identity"][field] = value
            write_json(self.budget, changed)
            with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                configuration(self.budget, RUNNER, candidate=CANDIDATE, approved_image=IMAGE)
        for field, value in (("run_id", 0), ("run_attempt", True), ("run_id", "102"), ("candidate", "c"*40),
                             ("reference_sha256", "a"*64), ("metrics", {}), ("evidence_sha256", {})):
            changed = copy.deepcopy(budget)
            changed["profiles"][0]["references"][0][field] = value
            write_json(self.budget, changed)
            with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                configuration(self.budget, RUNNER, candidate=CANDIDATE, approved_image=IMAGE)

    def test_invalid_series_never_produce_a_threshold(self):
        from performance_reference import build_budget
        profile = build_budget(self.sources(), RUNNER, IMAGE)["profiles"][0]
        for metric, series in (("steady_tps_loss", [20, 20, 20]),
                               ("common_peak_rss_kib", [100, 100, -1]),
                               ("post_gc_rss_kib", [0, 1e308, 0]),
                               ("startup_ready_ms", [0, True, 0]), ("steady_p95_mspt", [1, 2])):
            invalid = copy.deepcopy(profile)
            invalid["references"][0]["metrics"][metric]["baseline"] = series
            with self.subTest(metric=metric), self.assertRaises(ValueError):
                limits(invalid)

    def test_ambiguous_machine_labels_cannot_enter_review(self):
        from performance_reference import collect
        folder, context = self.prepare("one", "a" * 40, "101")
        path = folder / "environment.json"
        env = json.loads(path.read_text())
        for field, suffix in (("cpu", "\nModel name: Unknown"), ("cpu", "\nCPU(s): 4"),
                              ("memory", "\nMemTotal: 10000000 kB")):
            (folder / "reference.json").unlink(missing_ok=True)
            write_json(path, {**env, field: env[field] + suffix})
            with self.subTest(field=field), patch.dict(os.environ, context, clear=True):
                with self.assertRaises(ValueError):
                    collect(folder.parent, folder, context["GITHUB_SHA"], RUNNER, IMAGE)
                self.assertFalse((folder / "reference.json").exists())

    def test_replayed_noisy_regression_and_invalid_cases(self):
        from performance_reference import build_budget
        first, second = self.sources()
        budget = build_budget([first, second], RUNNER, IMAGE)
        folder, _ = self.prepare("regression", CANDIDATE, "103", regression=True)
        self.assertEqual(replay_evaluation(folder, CANDIDATE, budget)["statistical"]["status"], "regression")
        folder, _ = self.prepare("noisy", CANDIDATE, "104", noisy=True)
        raw = folder / "pair-1-baseline-rss.tsv"
        raw.write_text(raw.read_text().replace("\t2001\n", "\t2003\n"))
        trials = json.loads((folder / "trials.json").read_text())
        trials[0]["common_peak_rss_kib"] = 2003
        write_json(folder / "trials.json", trials)
        self.assertEqual(replay_evaluation(folder, CANDIDATE, budget)["statistical"]["status"], "noisy")
        budget["profiles"][0]["references"].pop()
        self.assertEqual(replay_evaluation(folder, CANDIDATE, budget)["statistical"]["status"], "invalid")
