"""Exercise the private dry-run boundary with deterministic measurements and local files."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import fields, replace
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from ci_artifact import PINNED_UPSTREAM_REVISION, create_manifest, expected_artifacts, sha256
from ci_runtime import paper_entry
from performance_budget import receipt_bytes
from performance_certification import configuration, verify_certificate
from performance_evaluator import load_pair
import performance_private as private
from performance_reference import build_budget, replay_reference
from performance_replay import read_json
from runtime_inputs import load_dependencies, digest_file
from test_performance_replay_fixture import write_fixture
from test_statistical_policy import write_json

CANDIDATE = "b" * 40
WORKFLOW_SHA = "e" * 40
REFERENCE_CONTROLLER = "d" * 40
RUNNER = "controlled-test"
IMAGE = "controlled-image-1"
HOST_CPU = "Apple M-series"


def move_clock(record, offset):
    stamps = {"started_ms", "ended_ms", "process_start_ms", "event_ms", "publication_ms", "gc_start_ms",
              "arm_token", "release_ms", "scheduled_send_ms", "observed_ms", "first_send_ms",
              "last_send_ms", "complete_ms",
              "data_observed_ms", "command_ms", "first_tick_ms", "end_ms"}
    if isinstance(record, list):
        return [move_clock(item, offset) for item in record]
    if not isinstance(record, dict):
        return record
    shifted = {}
    for key, value in record.items():
        if value is not None and key in stamps:
            shifted[key] = value + offset
        elif key == "armed_ms":
            shifted[key] = {name: stamp + offset for name, stamp in value.items()}
        elif value is not None and key.endswith("_bounds_ms"):
            shifted[key] = [stamp + offset for stamp in value]
        elif key == "sends":
            shifted[key] = [[str(int(stamp) + offset), count] for stamp, count in value]
        elif key == "server_requests":
            shifted[key] = [[name, str(int(stamp) + offset)] for name, stamp in value]
        elif key == "ready_monotonic_ns":
            advance = offset * 1_000_000
            shifted[key] = ({name: stamp + advance for name, stamp in value.items()}
                            if isinstance(value, dict) else value + advance)
        else:
            shifted[key] = move_clock(value, offset)
    return shifted


class PrivateEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temporary = Path(temporary.name).resolve()
        self.root = self.temporary / "public"
        self.root.mkdir()
        self.evidence = self.root / "performance-results"
        self.evidence.mkdir()
        properties = self.root / "native/gradle.properties"
        properties.parent.mkdir()
        properties.write_text("releaseVersion=0.2.0-rc.2\n", encoding="utf-8")
        for name in expected_artifacts(self.root):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
        self.build = create_manifest(self.root, CANDIDATE, PINNED_UPSTREAM_REVISION)
        self.prepare_runtime()
        self.write_pair(self.evidence, CANDIDATE, "404")
        self.prepare_budget()
        self.pins = private.Pins(CANDIDATE, "303", "2", "404", "1", WORKFLOW_SHA, REFERENCE_CONTROLLER,
                                 RUNNER, IMAGE, HOST_CPU, sha256(self.root / private.BUDGET),
                                 sha256(self.build), sha256(self.runtime))
        self.event = self.temporary / "event.json"
        write_json(self.event, {"inputs": {"candidate_sha": CANDIDATE, "build_run_id": "303",
                                          "build_run_attempt": "2", "approved_host_cpu": HOST_CPU},
                                "ref": "main", "workflow": "dry-run.yml", "sender": {"login": private.OWNER},
                                "repository": {"id": int(private.CONTROLLER_ID), "private": True,
                                               "full_name": private.CONTROLLER_REPOSITORY}})
        self.context = {"GITHUB_REPOSITORY": private.CONTROLLER_REPOSITORY,
                        "GITHUB_REPOSITORY_ID": private.CONTROLLER_ID,
                        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                        "GITHUB_ACTOR": private.OWNER, "GITHUB_TRIGGERING_ACTOR": private.OWNER,
                        "GITHUB_WORKFLOW_REF": f"{private.CONTROLLER_REPOSITORY}/{private.WORKFLOW}@refs/heads/main",
                        "GITHUB_EVENT_PATH": str(self.event), "GITHUB_SHA": WORKFLOW_SHA,
                        "GITHUB_WORKFLOW_SHA": WORKFLOW_SHA, "GITHUB_RUN_ID": "404", "GITHUB_RUN_ATTEMPT": "1",
                        "RUNNER_NAME": RUNNER, "RUNNER_ENVIRONMENT": "self-hosted", "RUNNER_OS": "Linux",
                        "RUNNER_ARCH": "ARM64", "ImageVersion": IMAGE,
                        "LOOTPROXY_CONTROLLER_SHA": WORKFLOW_SHA, "LOOTPROXY_REVIEWED_SHA": CANDIDATE,
                        "LOOTPROXY_VERIFIED_PUBLIC_REPOSITORY_ID": private.REPOSITORY_ID,
                        "LOOTPROXY_VERIFIED_PUBLIC_SHA": CANDIDATE,
                        "LOOTPROXY_VERIFIED_BUILD_RUN_ID": "303", "LOOTPROXY_VERIFIED_BUILD_RUN_ATTEMPT": "2",
                        "LOOTPROXY_BUILD_MANIFEST_SHA256": sha256(self.build),
                        "LOOTPROXY_RUNTIME_MANIFEST_SHA256": sha256(self.runtime),
                        "LOOTPROXY_HOST_CPU_MODEL": HOST_CPU, "LOOTPROXY_CANDIDATE_SHA": CANDIDATE,
                        "LOOTPROXY_RUNTIME_REQUIRED": "1", "LOOTPROXY_CACHE_MODE": "disabled"}
        self.git_failure = None
        self.hidden = False
        self.untracked = False
        self.addCleanup(self.patch_boundary().close)

    def patch_boundary(self):
        mocks = ExitStack()
        mocks.enter_context(patch("performance_private.subprocess.run", side_effect=self.git))
        mocks.enter_context(patch("performance_private.load_dependencies", return_value=self.runtime_pins))
        return mocks

    def git(self, command, **options):
        self.assertEqual(options["cwd"], self.root)
        self.assertNotIn("GITHUB_TOKEN", options["env"])
        command = command[3:]
        if command[0] == "rev-parse":
            output = f"{self.root}\n{CANDIDATE}\n"
        elif command[:2] == ["ls-files", "-v"]:
            output = ("S " if self.hidden else "H ") + str(private.BUDGET) + "\0"
        elif command[:2] == ["ls-files", "--others"]:
            output = "ci-artifact/manifest.json\0ci-artifact/agent-dependencies.txt\0"
            if self.untracked:
                output += "scripts/surprise.py\0"
        else:
            output = ""
        return subprocess.CompletedProcess(command, int(command[0] == self.git_failure), output)

    def prepare_runtime(self):
        self.runtime_pins = load_dependencies()
        local = self.root / ".ci-runtime"
        local.mkdir()
        destination = self.root / "ci-runtime"
        destination.mkdir()
        paper = local / "paper-26.3-272.jar"
        paper.write_bytes(b"deterministic guest Paper bytes")
        self.runtime_pins["paper"]["sha256"] = sha256(paper)
        entries = {"paper": paper_entry(self.runtime_pins)}
        for name, metadata in self.runtime_pins["mods"].items():
            artifact = name == "jrei"
            path = (destination if artifact else local) / metadata["filename"]
            if artifact:
                with ZipFile(path, "w") as archive:
                    archive.writestr("LICENSE", "Permission is hereby granted\nTHE SOFTWARE IS PROVIDED")
            else:
                path.write_bytes(name.encode())
            metadata["digest"] = digest_file(path, metadata["algorithm"])
            entries[name] = {**metadata, "sha256": sha256(path),
                             **({"mode": "artifact", "license_notice": "LICENSE"} if artifact else
                                {"mode": "direct-official", "reason": "Fixture acquisition"})}
        self.runtime = destination / "manifest.json"
        write_json(self.runtime, {"schema": 1, "candidate_sha": CANDIDATE,
                                  "upstream_revision": PINNED_UPSTREAM_REVISION, "platform": "Linux",
                                  "architecture": "aarch64", "dependencies": entries})

    def write_pair(self, folder, candidate, run, *, clock_run=None, **variants):
        binding = {"candidate": candidate, "checkout": candidate, "upstream": PINNED_UPSTREAM_REVISION,
                   "build_manifest_sha256": sha256(self.build), "run_id": run, "run_attempt": "1",
                   "runner_name": RUNNER, "runner_environment": "self-hosted"}
        environment = write_fixture(folder, binding, **variants)
        environment.update(cpu="Architecture: aarch64\nCPU(s): 4\nModel name: -", runner_arch="ARM64")
        write_json(folder / "environment.json", environment)
        offset = (int(run) if clock_run is None else clock_run) * 1_000_000
        for path in folder.glob("*.tsv"):
            shifted = []
            for line in path.read_text(encoding="utf-8").splitlines():
                stamp, values = line.split("\t", 1)
                shifted.append(f"{int(stamp) + offset}\t{values}\n")
            path.write_text("".join(shifted), encoding="utf-8")
        for name in ("phases.json", "trials.json", "network.json"):
            path = folder / name
            write_json(path, move_clock(read_json(path), offset))
        write_json(folder / "evaluation.json", load_pair(folder, candidate))

    def prepare_budget(self):
        sources = []
        for i, candidate in enumerate(("a" * 40, "c" * 40), 1):
            folder = self.temporary / f"reference-{i}"
            folder.mkdir()
            self.write_pair(folder, candidate, str(i), noisy=i == 2)
            machine, reference = replay_reference(folder, candidate, i, 1, private.CONTROLLER_REPOSITORY,
                                                  RUNNER, IMAGE, controller_sha=REFERENCE_CONTROLLER,
                                                  approved_host_cpu=HOST_CPU)
            path = folder / "reference.json"
            path.write_bytes(receipt_bytes(machine, reference))
            sources.append((folder, sha256(path)))
        budget = build_budget(sources, RUNNER, IMAGE, CANDIDATE, controller_sha=REFERENCE_CONTROLLER,
                              approved_host_cpu=HOST_CPU)
        path = self.root / private.BUDGET
        path.parent.mkdir()
        write_json(path, budget)

    def capture(self):
        with patch.dict(os.environ, self.context, clear=True), patch("performance_private.platform.system", return_value="Linux"), \
                patch("performance_private.platform.machine", return_value="aarch64"):
            value = private.create(self.root, self.evidence, self.pins)
        self.trusted_receipt_digest = sha256(self.evidence / private.DRY_RUN)
        return value

    def verify(self, pins=None):
        return private.verify(self.root, self.evidence, pins or self.pins,
                              reviewed_digest=self.trusted_receipt_digest)

    def test_end_to_end_and_offline_replay_with_only_guest_manifest(self):
        output = self.capture()
        self.assertIs(output["publish"], False)
        self.assertEqual(output["evaluation"]["operational"]["status"], "pass")
        self.assertEqual(output["evaluation"]["statistical"]["status"], "pass")
        self.assertEqual(output["public_build"]["run_attempt"], "2")
        self.assertEqual(len(output["evidence_sha256"]), 19)
        self.assertFalse((self.evidence / "certificate.json").exists())
        for binary in (*self.runtime.parent.glob("*.jar"), *((self.root / ".ci-runtime").glob("*.jar"))):
            binary.unlink()
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "unrelated"}, clear=True), \
                patch("performance_private.platform.machine", side_effect=AssertionError("offline host inspected")):
            self.assertEqual(self.verify(), output)
        with self.assertRaisesRegex(ValueError, "unused receipt"):
            self.capture()

    def test_create_requires_owner_private_first_attempt_context(self):
        for field in ("GITHUB_REPOSITORY", "GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR", "GITHUB_RUN_ATTEMPT",
                      "GITHUB_WORKFLOW_SHA", "GITHUB_WORKFLOW_REF", "LOOTPROXY_VERIFIED_BUILD_RUN_ID",
                      "LOOTPROXY_RUNTIME_MANIFEST_SHA256", "LOOTPROXY_HOST_CPU_MODEL"):
            with self.subTest(field=field), patch.dict(self.context, {field: "replaced"}), \
                    self.assertRaisesRegex(ValueError, "workflow, runner or guest pin differs"):
                self.capture()
        original = read_json(self.event)
        for field, value in (("publish", True), ("publish", "true"), ("build_run_attempt", "1"),
                             ("approved_host_cpu", "unreviewed")):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "owner dry-run dispatch"):
                write_json(self.event, {**original, "inputs": {**original["inputs"], field: value}})
                self.capture()
        self.assertFalse((self.evidence / private.DRY_RUN).exists())

    def test_create_requires_guest_runtime_bytes_without_hosted_x64_substitution(self):
        paper = self.root / ".ci-runtime/paper-26.3-272.jar"
        data = paper.read_bytes()
        paper.unlink()
        with self.assertRaisesRegex(ValueError, "Missing or redirected file"):
            self.capture()
        paper.write_bytes(data)
        mod = self.runtime.parent / self.runtime_pins["mods"]["jrei"]["filename"]
        mod.write_bytes(b"tampered guest input")
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            self.capture()
        hosted = read_json(self.runtime)
        hosted["architecture"] = "x86_64"
        write_json(self.runtime, hosted)
        with self.assertRaisesRegex(ValueError, "Guest runtime identity differs"):
            private.preflight(self.root, replace(self.pins, runtime_manifest_sha256=sha256(self.runtime)))

    def test_preflight_requires_clean_source_and_separately_approved_budget_bytes(self):
        private.preflight(self.root, self.pins)
        self.git_failure = "diff"
        with self.assertRaisesRegex(ValueError, "source Git check failed"):
            private.preflight(self.root, self.pins)
        self.git_failure = None
        self.hidden = True
        with self.assertRaisesRegex(ValueError, "index hides tracked paths"):
            private.preflight(self.root, self.pins)
        self.hidden = False
        self.untracked = True
        with self.assertRaisesRegex(ValueError, "untracked files"):
            private.preflight(self.root, self.pins)
        self.untracked = False
        budget = self.root / private.BUDGET
        budget.write_text(budget.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "private budget digest differs"):
            private.preflight(self.root, self.pins)

    def test_changed_rows_evaluation_and_manifest_are_not_accepted(self):
        self.capture()
        path = self.evidence / "pair-1-baseline-rss.tsv"
        data = path.read_text(encoding="utf-8")
        path.write_text(data + data.splitlines()[-1] + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "RSS samples"):
            self.verify()
        rows = data.splitlines()
        stamp, current, peak = rows[-1].split("\t")
        rows[-1] = "\t".join((stamp, str(int(current) + 1), peak))
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "private dry-run receipt differs"):
            self.verify()
        path.write_text(data)
        evaluation = self.evidence / "evaluation.json"
        result = read_json(evaluation)
        write_json(evaluation, {**result, "status": "substituted"})
        with self.assertRaisesRegex(ValueError, "uncalibrated evaluation differs"):
            self.verify()
        write_json(evaluation, result)
        self.build.write_text(self.build.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "build manifest digest differs"):
            self.verify()

    def test_wrong_external_pins_and_certificate_cannot_pass_offline(self):
        self.capture()
        for field, value in (("build_run_id", "999"), ("build_run_attempt", "3"), ("run_id", "999"),
                             ("workflow_sha", "f" * 40), ("reference_controller", "f" * 40),
                             ("approved_host_cpu", "unreviewed"), ("approved_runner", "unreviewed"),
                             ("approved_image", "unreviewed")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(replace(self.pins, **{field: value}))
        with self.assertRaisesRegex(ValueError, "first attempt"):
            replace(self.pins, run_attempt="2")
        certificate = self.evidence / "certificate.json"
        certificate.write_bytes((self.evidence / private.DRY_RUN).read_bytes())
        with self.assertRaisesRegex(ValueError, "unexpected|Unexpected"):
            self.verify()

    def test_self_consistent_rewrite_of_unmeasured_sample_and_receipt_fails(self):
        self.capture()
        path = self.evidence / "pair-1-baseline-rss.tsv"
        rows = path.read_text(encoding="utf-8").splitlines()
        stamp, current, peak = rows[-1].split("\t")
        rows[-1] = "\t".join((stamp, str(int(current) + 1), peak))
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        receipt_path = self.evidence / private.DRY_RUN
        receipt = read_json(receipt_path)
        receipt["evidence_sha256"][path.name] = sha256(path)
        write_json(receipt_path, receipt)
        with self.assertRaisesRegex(ValueError, "dry-run receipt digest differs"):
            self.verify()

    def test_same_raw_measurements_as_a_reference_cannot_create(self):
        self.write_pair(self.evidence, CANDIDATE, "404", clock_run=1)
        with self.assertRaisesRegex(ValueError, "repeats a historical reference"):
            self.capture()

    def test_same_raw_measurements_as_a_reference_cannot_verify(self):
        self.capture()
        self.write_pair(self.evidence, CANDIDATE, "404", clock_run=1)
        with self.assertRaisesRegex(ValueError, "repeats a historical reference"):
            self.verify()

    def test_public_certification_rejects_private_budget_and_renamed_receipt(self):
        self.capture()
        with self.assertRaises((ValueError, RuntimeError)):
            configuration(self.root / private.BUDGET, RUNNER, candidate=CANDIDATE, approved_image=IMAGE)
        (self.evidence / private.DRY_RUN).rename(self.evidence / "certificate.json")
        with self.assertRaisesRegex(ValueError, "Unsupported certification schema"):
            verify_certificate(self.root, self.evidence, self.root / private.BUDGET,
                               CANDIDATE, "404", RUNNER, run_attempt="1", approved_image=IMAGE)

    def test_operational_and_statistical_pass_are_required_independently(self):
        code = self.evidence / "harness-exit-code.txt"
        code.write_text("124\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Harness exited 124"):
            self.capture()
        self.write_pair(self.evidence, CANDIDATE, "404", regression=True)
        with self.assertRaisesRegex(ValueError, "calibrated PASS"):
            self.capture()
        self.assertFalse((self.evidence / private.DRY_RUN).exists())

    def test_cli_writes_no_publication_output(self):
        args = ["--root", str(self.root), "--evidence", str(self.evidence)]
        for field in fields(self.pins):
            args.extend(("--" + field.name.replace("_", "-"), getattr(self.pins, field.name)))
        self.capture()
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(private.main(["verify", *args, "--dry-run-sha256", self.trusted_receipt_digest]), 0)
        self.assertEqual(stdout.getvalue().strip(), f"dry_run_sha256={sha256(self.evidence / private.DRY_RUN)}")
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(set(entry.name for entry in self.evidence.iterdir()), {*private.PAIRED_FILES, private.DRY_RUN})

    def test_guest_preflight_checks_live_binaries_before_any_paired_evidence(self):
        args = ["--root", str(self.root), "--evidence", str(self.root / "not-yet-collected")]
        for field in fields(self.pins):
            args.extend(("--" + field.name.replace("_", "-"), getattr(self.pins, field.name)))
        paper = self.root / ".ci-runtime/paper-26.3-272.jar"
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, self.context, clear=True), patch("performance_private.platform.system", return_value="Linux"), \
                patch("performance_private.platform.machine", return_value="aarch64"), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(private.main(["preflight", "--live", *args]), 0)
            paper.unlink()
            self.assertEqual(private.main(["preflight", "--live", *args]), 1)
            self.assertEqual(private.main(["preflight", *args]), 0)
        self.assertIn("paper-26.3-272.jar", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
