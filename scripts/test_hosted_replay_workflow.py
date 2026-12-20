"""Exercise the hosted workflow's shell gates against deterministic benchmark files."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from textwrap import dedent
import unittest

from performance_replay import read_json
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import fixture_budget, write_json

REPOSITORY = Path(__file__).resolve().parents[1]
WORKFLOW = (REPOSITORY / ".github/workflows/performance-run.yml").read_text(encoding="utf-8")


def run_block(step):
    body = WORKFLOW.split(f"      - name: {step}\n", 1)[1].split("\n      - ", 1)[0]
    script = body.split("        run: ", 1)[1]
    return dedent(script.removeprefix("|\n"))


class HostedReplayWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.evidence = self.root / "performance-results"
        self.evidence.mkdir()
        (self.root / "scripts").symlink_to(REPOSITORY / "scripts")
        (self.root / "docs").mkdir()
        self.candidate = "b" * 40
        self.binding = {"candidate": self.candidate, "checkout": self.candidate}
        environment = write_fixture(self.evidence, self.binding)
        write_json(self.root / "docs/performance-budget.json", fixture_budget(environment))
        self.commands = self.root / "bin"
        self.commands.mkdir()
        self.env = {**os.environ, "CANDIDATE_SHA": self.candidate, "SCENARIO": "paired",
                    "GITHUB_STEP_SUMMARY": "",
                    "REAL_PYTHON": sys.executable, "PATH": f"{self.commands}{os.pathsep}{os.environ['PATH']}"}
        self.executable("python3", 'exec "$REAL_PYTHON" "$@"\n')

    def executable(self, name, body):
        path = self.commands / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o700)

    def shell(self, command, **env):
        return subprocess.run(["bash", "-e", "-c", command], cwd=self.root, capture_output=True,
                              text=True, env={**self.env, **env}, timeout=15)

    def evaluate(self):
        return self.shell(run_block("Evaluate operational and statistical evidence"))

    def test_all_hosted_scenarios_are_required_and_preserve_diagnostics(self):
        benchmark, aggregate = WORKFLOW.split("\n  aggregate:\n", 1)
        self.assertIn('        scenario: ["paired", "1", "2", "5", "10"]', benchmark)
        self.assertIn("      fail-fast: false", benchmark)
        self.assertNotRegex(benchmark, r"(?m)^    if:")
        self.assertNotIn("continue-on-error:", WORKFLOW)
        upload = benchmark.split("      - name: Upload performance evidence\n", 1)[1]
        self.assertIn("        if: ${{ always() }}", upload)
        for evidence in ("harness-exit-code.txt", "*-ticks.tsv", "*-rss.tsv", "return-code.txt",
                         "build-manifest.json",
                         "runtime-manifest.json", "lootproxy-diagnostics/runner.txt"):
            self.assertIn(evidence, upload)
        self.assertIn("    needs: benchmark", aggregate)
        self.assertIn("    if: ${{ !cancelled() }}", aggregate)
        self.assertIn("MATRIX_STATUS: ${{ needs.benchmark.result }}", aggregate)
        self.assertIn('--matrix-status "$MATRIX_STATUS"', aggregate)

    def test_completed_hosted_paired_replays_without_issuing_certificate(self):
        for status in ("pass", "noisy", "regression", "uncalibrated"):
            with self.subTest(status=status):
                write_fixture(self.evidence, self.binding, noisy=status == "noisy", regression=status == "regression")
                if status == "uncalibrated":
                    path = self.evidence / "environment.json"
                    environment = read_json(path)
                    environment["runner_image"] = "different-hosted-image"
                    write_json(path, environment)
                result = self.evaluate()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Hosted paired evaluation matches replayed raw evidence", result.stdout)
                self.assertEqual(read_json(self.evidence / "evaluation.json")["statistical"]["status"], status)
                self.assertFalse((self.evidence / "certificate.json").exists())

    def test_missing_or_changed_raw_evidence_blocks_operational_summary_pass(self):
        ticks = self.evidence / "pair-1-baseline-ticks.tsv"
        original = ticks.read_text(encoding="utf-8")
        for case in ("missing", "changed"):
            with self.subTest(case=case):
                if case == "missing":
                    ticks.unlink()
                else:
                    rows = original.splitlines()
                    fields = rows[200].split("\t")
                    fields[2] = "99"
                    rows[200] = "\t".join(fields)
                    ticks.write_text("\n".join(rows) + "\n", encoding="utf-8")
                result = self.evaluate()
                self.assertNotEqual(result.returncode, 0)
                expected = "Missing or invalid paired evidence file" if case == "missing" else "Stored trials differs"
                self.assertIn(expected, result.stderr)
                self.assertEqual(read_json(self.evidence / "evaluation.json")["operational"]["status"], "pass")

    def test_replay_compares_complete_evaluation(self):
        self.executable("python3", '''"$REAL_PYTHON" "$@" || exit "$?"
if [ "$1" = scripts/performance_evaluator.py ]; then
  "$REAL_PYTHON" - <<'PY'
import json
from pathlib import Path

path = Path("performance-results/evaluation.json")
result = json.loads(path.read_text(encoding="utf-8"))
result["statistical"]["reason"] = "substituted"
path.write_text(json.dumps(result), encoding="utf-8")
PY
fi
''')
        result = self.evaluate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Stored hosted evaluation differs", result.stderr)

    def test_failed_harness_still_blocks_hosted_paired(self):
        (self.evidence / "harness-exit-code.txt").write_text("124\n", encoding="utf-8")
        result = self.evaluate()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Harness exited 124", result.stdout)

    def test_runtime_acquisition_ignores_backward_wall_clock_between_steps(self):
        self.executable("date", 'printf "%s\\n" "$TEST_WALL_CLOCK"\n')
        diagnostics = self.root / "ci-diagnostics"
        diagnostics.mkdir()
        success = self.shell(run_block("Mark runtime artifact acquisition start"), TEST_WALL_CLOCK="200000")
        self.assertEqual(success.returncode, 0, success.stderr)
        end_marker = run_block("Verify runtime artifact").strip().splitlines()[-1]
        success = self.shell(end_marker, TEST_WALL_CLOCK="100000")
        self.assertEqual(success.returncode, 0, success.stderr)
        start = int((diagnostics / "runtime-acquisition-start-ms.txt").read_text(encoding="utf-8"))
        end = int((diagnostics / "runtime-acquisition-end-ms.txt").read_text(encoding="utf-8"))
        self.assertGreaterEqual(end, start)


if __name__ == "__main__":
    unittest.main()
