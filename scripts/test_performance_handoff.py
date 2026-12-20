"""Exercise the owner-only public handoff with local artifacts and controlled job contexts."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from ci_artifact import PINNED_UPSTREAM_REVISION, create_manifest, expected_artifacts, sha256
from ci_runtime import paper_entry
from performance_budget import CONTROLLER_REPOSITORY, receipt_bytes
from performance_evaluator import load_pair
import performance_handoff as handoff
from performance_private import BUDGET, MAIN, OWNER, PUBLIC_REPOSITORY, PUBLIC_WORKFLOW, REPOSITORY_ID
from performance_reference import build_budget, replay_reference
from performance_replay import read_json
from runtime_inputs import digest_file, load_dependencies
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import write_json

CANDIDATE = "b" * 40


class Response(io.BytesIO):
    def geturl(self):
        return handoff.MAIN_API


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "source"
        self.root.mkdir()
        properties = self.root / "native/gradle.properties"
        properties.parent.mkdir()
        properties.write_text("releaseVersion=0.2.0-rc.2\n", encoding="utf-8")
        for name in expected_artifacts(self.root):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(name.encode())
        self.build = create_manifest(self.root, CANDIDATE, PINNED_UPSTREAM_REVISION)
        self.runtime_pins = load_dependencies()
        runtime = self.root / "ci-runtime"
        runtime.mkdir()
        entries = {"paper": paper_entry(self.runtime_pins)}
        for name, pin in self.runtime_pins["mods"].items():
            if name == "jrei":
                jar = runtime / pin["filename"]
                with ZipFile(jar, "w") as archive:
                    archive.writestr("LICENSE", "Permission is hereby granted\nTHE SOFTWARE IS PROVIDED")
                pin["digest"] = digest_file(jar, pin["algorithm"])
                entries[name] = {**pin, "mode": "artifact", "license_notice": "LICENSE", "sha256": sha256(jar)}
            else:
                entries[name] = {**pin, "mode": "direct-official", "reason": "Fixture", "sha256": "a" * 64}
        self.runtime = runtime / "manifest.json"
        write_json(self.runtime, {"schema": 1, "candidate_sha": CANDIDATE, "upstream_revision": PINNED_UPSTREAM_REVISION,
                                  "platform": "Linux", "architecture": "x86_64", "dependencies": entries})
        self.prepare_budget()
        self.budget_digest = sha256(self.root / BUDGET)
        self.branch = {"name": "main", "protected": True, "commit": {"sha": CANDIDATE}}
        self.event = self.base / "event.json"
        self.payload = {"inputs": {"candidate_sha": CANDIDATE, "private_preflight": "true", "publish": "false",
                                   "private_budget_sha256": self.budget_digest},
                        "ref": "main", "workflow": "performance-certification.yml", "sender": {"login": OWNER},
                        "repository": {"id": int(REPOSITORY_ID), "private": False, "full_name": PUBLIC_REPOSITORY}}
        write_json(self.event, self.payload)
        self.needs = {name: {"result": "success"} for name in handoff.REQUIRED_JOBS}
        self.needs["build"]["outputs"] = {"artifact_name": handoff.BUILD_ARTIFACT, "candidate_sha": CANDIDATE}
        self.context = {"GITHUB_REPOSITORY": PUBLIC_REPOSITORY, "GITHUB_REPOSITORY_ID": REPOSITORY_ID,
                        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": MAIN, "GITHUB_REF_PROTECTED": "true",
                        "GITHUB_ACTOR": OWNER, "GITHUB_TRIGGERING_ACTOR": OWNER,
                        "GITHUB_WORKFLOW_REF": f"{PUBLIC_REPOSITORY}/{PUBLIC_WORKFLOW}@{MAIN}",
                        "GITHUB_EVENT_PATH": str(self.event), "GITHUB_SHA": CANDIDATE, "GITHUB_WORKFLOW_SHA": CANDIDATE,
                        "GITHUB_RUN_ID": "303", "GITHUB_RUN_ATTEMPT": "1"}
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        mocks.enter_context(patch("performance_handoff.urlopen", side_effect=self.api))
        mocks.enter_context(patch("performance_private.subprocess.run", side_effect=self.git))
        mocks.enter_context(patch("ci_runtime.load_dependencies", return_value=self.runtime_pins))
        mocks.enter_context(patch("ci_runtime.platform.system", return_value="Linux"))
        mocks.enter_context(patch("ci_runtime.platform.machine", return_value="x86_64"))

    def prepare_budget(self):
        sources = []
        for i, candidate in enumerate(("a" * 40, "c" * 40), 1):
            folder = self.base / f"reference-{i}"
            folder.mkdir()
            environment = write_fixture(folder, {"candidate": candidate, "checkout": candidate,
                                                  "upstream": PINNED_UPSTREAM_REVISION,
                                                  "build_manifest_sha256": sha256(self.build), "run_id": str(i),
                                                  "run_attempt": "1", "runner_name": handoff.RUNNER,
                                                  "runner_environment": "self-hosted"}, noisy=i == 2)
            environment.update(runner_arch="ARM64", runner_image=handoff.IMAGE,
                               cpu="Architecture: aarch64\nCPU(s): 4\nModel name: -")
            write_json(folder / "environment.json", environment)
            write_json(folder / "evaluation.json", load_pair(folder, candidate))
            machine, reference = replay_reference(folder, candidate, i, 1, CONTROLLER_REPOSITORY,
                                                  handoff.RUNNER, handoff.IMAGE,
                                                  controller_sha=handoff.REFERENCE_CONTROLLER,
                                                  approved_host_cpu=handoff.HOST_CPU)
            receipt = folder / "reference.json"
            receipt.write_bytes(receipt_bytes(machine, reference))
            sources.append((folder, sha256(receipt)))
        budget = build_budget(sources, handoff.RUNNER, handoff.IMAGE, CANDIDATE,
                              controller_sha=handoff.REFERENCE_CONTROLLER, approved_host_cpu=handoff.HOST_CPU)
        path = self.root / BUDGET
        path.parent.mkdir()
        write_json(path, budget)

    def api(self, request, timeout):
        self.assertEqual(request.full_url, handoff.MAIN_API)
        self.assertEqual(request.get_method(), "GET")
        self.assertFalse(request.has_header("Authorization"))
        self.assertGreater(timeout, 0)
        return Response(json.dumps(self.branch).encode())

    def git(self, command, **options):
        self.assertEqual(options["cwd"], self.root)
        self.assertNotIn("GITHUB_TOKEN", options["env"])
        output = f"{self.root}\n{CANDIDATE}\n" if command[3] == "rev-parse" else ""
        return subprocess.CompletedProcess(command, 0, output)

    def ready(self):
        return handoff.ready(self.root, CANDIDATE, self.budget_digest,
                             {**self.context, "HANDOFF_NEEDS": json.dumps(self.needs)})

    def test_owner_protected_dispatch_validates_budget_and_successful_artifacts(self):
        handoff.preflight(self.root, CANDIDATE, self.budget_digest, self.context)
        self.assertEqual(self.ready(), {"schema": 1, "kind": "private-performance-handoff", "status": "ready",
                                       "publish": False, "private_preflight": True,
                                       "source": {"repository": PUBLIC_REPOSITORY, "repository_id": REPOSITORY_ID,
                                                  "ref": MAIN, "sha": CANDIDATE},
                                       "public_build": {"workflow": PUBLIC_WORKFLOW, "workflow_sha": CANDIDATE,
                                                        "run_id": "303", "run_attempt": "1"},
                                       "budget_sha256": self.budget_digest,
                                       "build_manifest_sha256": sha256(self.build),
                                       "runtime_manifest_sha256": sha256(self.runtime),
                                       "runner": {"name": handoff.RUNNER, "image": handoff.IMAGE,
                                                  "host_cpu": handoff.HOST_CPU},
                                       "reference_controller_sha": handoff.REFERENCE_CONTROLLER})

    def test_ineligible_events_and_review_inputs_never_admit(self):
        for key in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR", "GITHUB_REF_PROTECTED", "GITHUB_RUN_ATTEMPT",
                    "GITHUB_EVENT_NAME", "GITHUB_WORKFLOW_SHA", "GITHUB_REPOSITORY_ID"):
            with self.subTest(key=key), patch.dict(self.context, {key: "different"}), self.assertRaises(ValueError):
                self.ready()
        with self.assertRaisesRegex(ValueError, "reviewed private budget digest is required"):
            handoff.preflight(self.root, CANDIDATE, "", self.context)
        for key, value in (("publish", "true"), ("private_preflight", "false"), ("private_budget_sha256", "a" * 64)):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "dispatch or publication intent"):
                write_json(self.event, {**self.payload, "inputs": {**self.payload["inputs"], key: value}})
                self.ready()
        write_json(self.event, self.payload)
        budget = self.root / BUDGET
        budget.write_text(budget.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "private budget digest differs"):
            self.ready()

    def test_current_protected_main_rechecked_before_handoff(self):
        handoff.preflight(self.root, CANDIDATE, self.budget_digest, self.context)
        for value in (False, "true"):
            with self.subTest(protected=value), patch.dict(self.branch, protected=value), \
                    self.assertRaisesRegex(ValueError, "current protected public main"):
                self.ready()
        self.branch["commit"]["sha"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "current protected public main"):
            self.ready()

    def test_no_handoff_after_skipped_failed_or_cancelled_prerequisite(self):
        for job in handoff.REQUIRED_JOBS:
            for outcome in ("failure", "cancelled", "skipped"):
                with self.subTest(job=job, outcome=outcome), patch.dict(self.needs[job], result=outcome), \
                        self.assertRaisesRegex(ValueError, "must all succeed"):
                    self.ready()
        self.needs["build"]["outputs"]["candidate_sha"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "Public build outputs differ"):
            self.ready()
        self.needs.pop("operational")
        with self.assertRaisesRegex(ValueError, "Missing or unexpected"):
            self.ready()

    def test_artifacts_verified_from_files_before_recording_digests(self):
        path = self.root / expected_artifacts(self.root)[0]
        baseline = path.read_bytes()
        path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            self.ready()
        path.write_bytes(baseline)
        runtime_jar = self.runtime.parent / self.runtime_pins["mods"]["jrei"]["filename"]
        runtime_jar.write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            self.ready()

    def test_cli_writes_and_prints_a_single_pinned_receipt(self):
        out = self.base / handoff.HANDOFF_FILE
        args = ["ready", "--root", str(self.root), "--candidate", CANDIDATE,
                "--budget-sha256", self.budget_digest, "--output", str(out)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict("os.environ", {**self.context, "HANDOFF_NEEDS": json.dumps(self.needs)}, clear=True), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(handoff.main(args), 0)
        self.assertEqual(stdout.getvalue().splitlines()[-1], f"private_handoff_sha256={sha256(out)}")
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(read_json(out), self.ready())

    def test_workflow_binds_handoff_to_its_prerequisites(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        workflow = (workflows / "performance-certification.yml").read_text(encoding="utf-8")
        job = workflow.split("\n  private-handoff:\n", 1)[1].split("\n  release:\n", 1)[0]
        needed = job.split("needs: [", 1)[1].split("]", 1)[0].split(", ")
        self.assertEqual(set(needed), handoff.REQUIRED_JOBS)
        self.assertIn("inputs.private_preflight && !inputs.publish && success()", job)
        self.assertNotIn("secrets.", job)
        self.assertNotIn("GH_TOKEN", job)
        self.assertIn("certification:\n    if: ${{ !inputs.private_preflight }}", workflow)
        release = workflow.split("\n  release:\n", 1)[1]
        self.assertIn("    if: ${{ inputs.publish }}", release)
        self.assertIn("    permissions: {}", release)
        self.assertNotIn("GH_TOKEN", release)
        self.assertIn("build:\n    needs: preflight", workflow)
        self.assertIn('["happy-path","transport"]', (workflows / "integration.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
