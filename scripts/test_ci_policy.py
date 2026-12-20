import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

from ci_policy import GAME_JOBS, UNIT_TESTS, classify, determine, gate_failures, validate_docs


def entry(path, status="M", mode="100644"):
    return f":100644 {mode} {'a'*40} {'b'*40} {status}\0{path}\0".encode()


class ScopeTests(unittest.TestCase):
    def test_docs(self):
        self.assertEqual(classify(entry("README.md") + entry("CHANGELOG.md"))[:2], ("docs", False))

    def test_known_unit_only(self):
        self.assertEqual(classify(entry(sorted(UNIT_TESTS)[0]))[:2], ("ordinary", False))

    def test_conservative(self):
        for raw in (b"", b"invalid", entry("README.md", "D"), entry("README.md", "R100") + b"CHANGELOG.md\0",
                    entry("README.md", "C100") + b"CHANGELOG.md\0", entry("README.md", mode="120000"),
                    entry("README.md", mode="100755"), entry("docs/ci.md"), entry("AGENTS.md"),
                    entry("scripts/shared.py"), entry("native/build.gradle"), entry("unknown"),
                    entry("README.md") + entry(sorted(UNIT_TESTS)[0]), entry("README.md\nfoo"),
                    entry("README.md") + entry("README.md"), entry("README.md")[:-1]):
            with self.subTest(raw=raw):
                self.assertEqual(classify(raw)[:2], ("full", True))

    def test_main_and_merge_identity(self):
        sha, base, head = "a"*40, "b"*40, "c"*40
        with patch("ci_policy.git", side_effect=[sha.encode()]):
            self.assertEqual(determine("push", sha, "", "")["scope"], "full")
        with patch("ci_policy.git", side_effect=[sha.encode(), f"{base} {head}".encode(), entry("README.md"), base.encode(), b"# Old", b"# New"]) as git:
            self.assertEqual(determine("pull_request", sha, head, base)["scope"], "docs")
            self.assertEqual(git.call_args_list[2].args[-1], base + "..." + head)
        with patch("ci_policy.git", side_effect=[sha.encode(), head.encode()]):
            with self.assertRaises(RuntimeError):
                determine("pull_request", sha, head, base)


class GateTests(unittest.TestCase):
    def test_valid_and_invalid_results(self):
        for scope in ("docs", "ordinary", "full"):
            required = "true" if scope == "full" else "false"
            results = {"changes": "success", "docs": "success" if scope == "docs" else "skipped",
                       **{job: "skipped" if scope == "docs" else "success" for job in GAME_JOBS},
                       "performance": "success" if scope == "full" else "skipped"}
            self.assertEqual(gate_failures(scope, required, results), [])
            for job in results:
                for status in ("failure", "cancelled", "skipped", "success", None):
                    if status == results[job]:
                        continue
                    invalid = dict(results)
                    if status is None:
                        invalid.pop(job)
                    else:
                        invalid[job] = status
                    self.assertTrue(gate_failures(scope, required, invalid), (scope, job, status))
        self.assertTrue(gate_failures("", "", {}))
        self.assertTrue(gate_failures("full", "false", {}))

    def test_docs_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "LICENSE").write_text("license")
            (root / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
            doc = root / "README.md"
            doc.write_text("# Project\n[license](LICENSE)\n[site](https://example.org)")
            validate_docs(root, ["README.md"])
            doc.write_text("[missing](missing.md)")
            with self.assertRaises(RuntimeError):
                validate_docs(root, ["README.md"])
            with self.assertRaises(RuntimeError):
                validate_docs(root, ["AGENTS.md"])

    def test_docs_links_resolve_headings_in_the_same_and_adjacent_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CHANGELOG.md").write_text("## Выпуск\n## Выпуск\n", encoding="utf-8")
            doc = root / "README.md"
            doc.write_text("# Project\n[self](#project) [news](CHANGELOG.md#выпуск-1)\n"
                           "`[ignored](missing.md)`\n~~~md\n[ignored](missing.md)\n~~~\n",
                           encoding="utf-8")
            validate_docs(root, ["README.md"])

    def test_docs_rejects_missing_heading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CHANGELOG.md").write_text("## News\n", encoding="utf-8")
            for destination in ("#missing", "CHANGELOG.md#missing"):
                with self.subTest(destination=destination):
                    (root / "README.md").write_text(f"# Project\n[missing]({destination})\n", encoding="utf-8")
                    with self.assertRaisesRegex(RuntimeError, f"missing heading {destination}"):
                        validate_docs(root, ["README.md"])

    def test_docs_rejects_broken_incoming_link_from_unchanged_guide(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs/guide.md").write_text("[Install](../README.md#install)\n", encoding="utf-8")
            readme = root / "README.md"
            readme.write_text("# Install\n", encoding="utf-8")
            validate_docs(root, ["README.md"])

            readme.write_text("# Setup\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, r"docs/guide\.md:1 missing heading \.\./README\.md#install"):
                validate_docs(root, ["README.md"])


class StatisticalPolicyTests(unittest.TestCase):
    def test_operational_and_statistical_status_matrix(self):
        import performance_evaluator
        gate = getattr(performance_evaluator, "gate_pair", None)
        self.assertTrue(callable(gate), "Separate operational/statistical gate is required")
        for operational in ("pass", "fail", "invalid"):
            for statistical in ("pass", "noisy", "uncalibrated", "regression", "invalid"):
                with self.subTest(operational=operational, statistical=statistical):
                    result = {"operational": {"status": operational},
                              "statistical": {"status": statistical}}
                    self.assertEqual(gate(result), operational == "pass" and statistical != "invalid")
                    self.assertEqual(gate(result, require_calibrated=True),
                                     operational == statistical == "pass")
        self.assertFalse(gate({}))
        self.assertFalse(gate({"operational": {"status": "pass"}}))


class PrivateHandoffWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        workflow = (self.workflows / "performance-certification.yml").read_text()
        header, jobs = workflow.split("\njobs:\n", 1)
        self.header = header
        self.jobs = dict(re.findall(r"(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", jobs))

    def test_only_manual_handoff_inputs_are_available(self):
        triggers = self.header.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"(?m)^  ([\w-]+):", triggers), ["workflow_dispatch"])
        inputs = dict(re.findall(r"(?ms)^      ([\w-]+):\n(.*?)(?=^      [\w-]+:\n|\Z)", triggers))
        self.assertEqual(set(inputs), {"candidate_sha", "private_budget_sha256", "private_preflight", "publish"})
        for key, default in (("private_preflight", "true"), ("publish", "false")):
            with self.subTest(key=key):
                self.assertIn(f"        default: {default}\n", inputs[key])
                self.assertIn("        type: boolean\n", inputs[key])

    def test_handoff_requires_the_closed_controller_job_inventory(self):
        self.assertEqual(set(self.jobs), {"preflight", "build", "prepare-runtime", "integration-happy-path",
                                          "integration-failure-recovery", "operational", "private-handoff",
                                          "certification", "release"})
        dependencies = ("preflight", "build", "prepare-runtime", "integration-happy-path",
                        "integration-failure-recovery", "operational")
        for job, source in (("build", "build"), ("prepare-runtime", "runtime")):
            self.assertIn("    needs: preflight\n", self.jobs[job])
            self.assertIn(f"    uses: ./.github/workflows/{source}.yml\n", self.jobs[job])

        for job, scenario in (("integration-happy-path", "happy-path"),
                              ("integration-failure-recovery", "failure-recovery")):
            self.assertIn("    needs: [build, prepare-runtime]\n", self.jobs[job])
            self.assertIn("    uses: ./.github/workflows/integration.yml\n", self.jobs[job])
            self.assertIn(f"      scenario: {scenario}\n", self.jobs[job])
        integration = (self.workflows / "integration.yml").read_text()
        self.assertIn("""'["happy-path","transport"]'""", integration)
        self.assertIn("    needs: [build, prepare-runtime]\n", self.jobs["operational"])
        self.assertIn("    uses: ./.github/workflows/performance-run.yml\n", self.jobs["operational"])

        handoff = self.jobs["private-handoff"]
        self.assertIn("    needs: [" + ", ".join(dependencies) + "]\n", handoff)
        self.assertIn("    if: ${{ inputs.private_preflight && !inputs.publish && success() }}\n", handoff)
        self.assertIn("HANDOFF_NEEDS: ${{ toJSON(needs) }}", handoff)
        self.assertIn('scripts/performance_handoff.py ready --candidate "$CANDIDATE_SHA"', handoff)
        self.assertIn("name: private-handoff", handoff)
        self.assertIn("if-no-files-found: error", handoff)

    def test_preflight_validates_the_trusted_dispatch_before_build(self):
        preflight = self.jobs["preflight"]
        guard = preflight.split("      - uses: actions/checkout@", 1)[0].split("        run: |\n", 1)[1]
        env = dict(CANDIDATE_SHA="a"*40, GITHUB_SHA="a"*40, SELECTED_REF="refs/heads/main",
                   PRIVATE_PREFLIGHT="true", PUBLISH="false", GITHUB_REPOSITORY_ID="1482597314",
                   GITHUB_ACTOR="yevgmaksimovvv", GITHUB_TRIGGERING_ACTOR="yevgmaksimovvv",
                   GITHUB_REF_PROTECTED="true", GITHUB_RUN_ATTEMPT="1")

        def run(**overrides):
            return subprocess.run(["bash", "-c", dedent(guard)], capture_output=True, text=True,
                                  env=env | overrides, timeout=5)

        self.assertEqual(run().returncode, 0)
        for key, value in (("PRIVATE_PREFLIGHT", "false"), ("PUBLISH", "true")):
            with self.subTest(input=key):
                rejected = run(**{key: value})
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(key.lower(), rejected.stdout + rejected.stderr)
        for key in env.keys() - {"PRIVATE_PREFLIGHT", "PUBLISH"}:
            with self.subTest(identity=key):
                self.assertNotEqual(run(**{key: "unexpected"}).returncode, 0)
        self.assertIn("scripts/validate_pins.py", preflight)
        self.assertIn('scripts/performance_handoff.py preflight --candidate "$CANDIDATE_SHA"', preflight)

    def test_disabled_modes_fail_without_artifacts_or_token_permissions(self):
        for job, condition, guidance in (
            ("certification", "!inputs.private_preflight", "private_preflight"),
            ("release", "inputs.publish", "publish"),
        ):
            with self.subTest(job=job):
                body = self.jobs[job]
                self.assertIn("    if: ${{ " + condition + " }}\n", body)
                self.assertIn("    permissions: {}\n", body)
                self.assertNotRegex(body, r"(?m)^    (name|needs|continue-on-error|environment):")
                self.assertNotIn("uses:", body)
                script = dedent(body.split("        run: |\n", 1)[1])
                refused = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=5)
                self.assertEqual(refused.returncode, 1)
                self.assertIn(guidance, refused.stdout + refused.stderr)


if __name__ == "__main__":
    unittest.main()
