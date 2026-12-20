import re
import tempfile
import unittest
from pathlib import Path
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


class ReleaseGateTests(unittest.TestCase):
    def test_release_condition(self):
        # Exercise the actual workflow guard with the documented default
        # success() check, including the intentionally skipped docs ancestor.
        root = Path(__file__).resolve().parents[1] / ".github/workflows"
        self.assertNotIn("\n  release:\n", (root / "ci.yml").read_text())
        workflow = (root / "performance-certification.yml").read_text()
        job = workflow.split("\n  release:\n", 1)[1]
        match = re.search(r"(?m)^    if: (.+)((?:\n      [^\n]+)*)", job)
        condition = match.group(1)
        if condition == ">-":
            condition = " ".join(match.group(2).split())
        if condition.startswith("${{") and condition.endswith("}}"):
            condition = condition[3:-2].strip()
        terms = [term.strip() for term in condition.split("&&")]
        dependencies = ("preflight", "build", "prepare-runtime", "integration-happy-path",
                        "integration-failure-recovery", "operational", "certification")
        self.assertIn("needs: [" + ", ".join(dependencies) + "]", job)

        def eligible(event, ref, results, cancelled, publish="true", private_preflight=False):
            context = {"github.event_name": event, "github.ref": ref,
                       "github.event.inputs.publish": publish,
                       **{f"needs.{key}.result": value for key, value in results.items()}}
            # In full-scope CI, docs is skipped, so implicit success() is false.
            if "!cancelled()" not in terms:
                return False
            for term in terms:
                if term == "!cancelled()":
                    if cancelled:
                        return False
                elif term == "!inputs.private_preflight":
                    if private_preflight:
                        return False
                else:
                    equality = re.fullmatch(r"([\w.-]+) == '([^']+)'", term)
                    self.assertIsNotNone(equality, term)
                    if context[equality.group(1)] != equality.group(2):
                        return False
            return True

        good = dict.fromkeys(dependencies, "success")
        self.assertTrue(eligible("workflow_dispatch", "refs/heads/main", good, False))
        self.assertFalse(eligible("push", "refs/heads/main", good, False))
        self.assertFalse(eligible("pull_request", "refs/heads/main", good, False))
        self.assertFalse(eligible("workflow_dispatch", "refs/heads/other", good, False))
        self.assertFalse(eligible("workflow_dispatch", "refs/heads/main", good, True))
        self.assertFalse(eligible("workflow_dispatch", "refs/heads/main", good, False, "false"))
        self.assertFalse(eligible("workflow_dispatch", "refs/heads/main", good, False, private_preflight=True))
        for dependency in good:
            for status in ("failure", "cancelled", "skipped"):
                with self.subTest(dependency=dependency, status=status):
                    self.assertFalse(eligible("workflow_dispatch", "refs/heads/main",
                                              {**good, dependency: status}, False))


if __name__ == "__main__":
    unittest.main()
