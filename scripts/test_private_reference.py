"""Private dispatch and public checkout bindings, using only temporary paired fixtures."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ci_artifact import sha256
from performance_budget import controlled_identity, verify_identity
from performance_certification import configuration
from performance_reference import build_budget, collect
import test_performance_reference as paired
from test_statistical_policy import write_json

CONTROLLER = "d" * 40
OWNER = "yevgmaksimovvv"
PUBLIC = OWNER + "/LootProxyServer"
PRIVATE = PUBLIC + "-cert"
WORKFLOW = ".github/workflows/reference.yml"


class PrivateReferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = paired.ReferenceTests()
        self.fixture.root = self.root

    def prepare(self, name, candidate="a" * 40, run="101", attempt="1", *, noisy=False):
        folder, env = self.fixture.prepare(name, candidate, run, attempt, noisy=noisy)
        event = folder.parent / "event.json"
        write_json(event, {"inputs": {"candidate_sha": candidate}, "ref": "refs/heads/main",
                           "repository": {"id": 1503458288, "full_name": PRIVATE, "private": True},
                           "sender": {"login": OWNER}, "workflow": WORKFLOW, "extra": "never-export-this"})
        # The private controller and the protected public checkout have distinct commits.
        env.update(GITHUB_REPOSITORY=PRIVATE, GITHUB_REPOSITORY_ID="1503458288", GITHUB_REF_PROTECTED="false",
                   GITHUB_WORKFLOW_REF=f"{PRIVATE}/{WORKFLOW}@refs/heads/main", GITHUB_WORKFLOW_SHA=CONTROLLER,
                   GITHUB_SHA=CONTROLLER, GITHUB_ACTOR=OWNER, GITHUB_TRIGGERING_ACTOR=OWNER,
                   RUNNER_ARCH="X64", GITHUB_EVENT_PATH=str(event), LOOTPROXY_CONTROLLER_SHA=CONTROLLER,
                   LOOTPROXY_REVIEWED_SHA=candidate, LOOTPROXY_VERIFIED_PUBLIC_SHA=candidate,
                   LOOTPROXY_VERIFIED_PUBLIC_REPOSITORY_ID="1482597314", GITHUB_TOKEN="never-export-this")
        return folder, candidate, env

    def capture(self, folder, candidate, env, *, checked_out=None, controller=CONTROLLER, host_cpu=None):
        # Only the read-only local Git queries are simulated. The manifest and replay are real.
        git = subprocess.CompletedProcess([], 0, f"{folder.parent.resolve()}\n{checked_out or candidate}\n")
        with patch.dict(os.environ, env, clear=True), patch("subprocess.run", return_value=git):
            digest = collect(folder.parent, folder, candidate, paired.RUNNER, paired.IMAGE,
                             controller_sha=controller, approved_host_cpu=host_cpu)
        return folder, digest

    def test_separate_controller_and_public_source_survive_offline_replay(self):
        first = self.capture(*self.prepare("one"))
        second = self.capture(*self.prepare("two", "c" * 40, "102", "2", noisy=True))
        args = [sys.executable, str(paired.REFERENCE), "build", "--approved-runner", paired.RUNNER,
                "--approved-image", paired.IMAGE, "--controller-sha", CONTROLLER, "--candidate", paired.CANDIDATE]
        for folder, digest in (second, first):
            self.assertFalse((folder / "certificate.json").exists())
            self.assertEqual(digest, sha256(folder / "reference.json"))
            args.extend(["--reference", str(folder), digest])
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("never-export-this", result.stdout + result.stderr)
        budget = json.loads(result.stdout)
        refs = budget["profiles"][0]["references"]
        self.assertEqual([r["run_id"] for r in refs], [101, 102])
        self.assertEqual(refs[1]["run_url"], f"https://github.com/{PRIVATE}/actions/runs/102/attempts/2")
        self.assertEqual(refs[1]["workflow_sha"], CONTROLLER)
        self.assertEqual(refs[1]["workflow_ref"], f"{PRIVATE}/{WORKFLOW}@refs/heads/main")
        self.assertEqual(refs[1]["repository_id"], "1503458288")
        self.assertEqual(refs[1]["source"], {"repository": PUBLIC, "repository_id": "1482597314",
                                            "ref": "refs/heads/main", "sha": "c" * 40})
        path = self.root / "review.json"
        write_json(path, budget)
        with self.assertRaises(RuntimeError):
            configuration(path, paired.RUNNER, candidate=paired.CANDIDATE, approved_image=paired.IMAGE)
        for controller in (None, "e" * 40, "D" * 40, ""):
            with self.subTest(controller=controller), self.assertRaises((ValueError, RuntimeError)):
                build_budget([first, second], paired.RUNNER, paired.IMAGE, controller_sha=controller)

    def test_controller_cannot_be_substituted_or_enabled_by_environment(self):
        folder, candidate, env = self.prepare("one")
        for field in set(env) - {"GITHUB_REF_PROTECTED", "GITHUB_TOKEN", "GITHUB_EVENT_PATH"}:
            value = {"GITHUB_RUN_ID": "102", "GITHUB_RUN_ATTEMPT": "2",
                     "GITHUB_SHA": candidate, "GITHUB_WORKFLOW_SHA": candidate}.get(field, "wrong")
            with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                self.capture(folder, candidate, {**env, field: value})
        for controller in (None, "", "e" * 40, candidate):
            with self.subTest(controller=controller), self.assertRaises((ValueError, RuntimeError)):
                self.capture(folder, candidate, env, controller=controller)
        with self.assertRaises((ValueError, RuntimeError)):
            self.capture(folder, candidate, env, checked_out=CONTROLLER)
        with self.assertRaises((ValueError, RuntimeError)):
            self.capture(folder, candidate, paired.dispatch(candidate, "101"))
        self.assertFalse((folder / "reference.json").exists())

    def test_checkout_with_modified_tracked_files_cannot_collect(self):
        folder, candidate, env = self.prepare("one")
        head = subprocess.CompletedProcess([], 0, f"{folder.parent.resolve()}\n{candidate}\n")
        dirty = subprocess.CompletedProcess([], 1)
        with patch.dict(os.environ, env, clear=True), patch("subprocess.run", side_effect=[head, dirty]):
            with self.assertRaises(ValueError):
                collect(folder.parent, folder, candidate, paired.RUNNER, paired.IMAGE, controller_sha=CONTROLLER)
        self.assertFalse((folder / "reference.json").exists())

    def test_event_requires_a_private_owner_dispatch_for_the_reviewed_public_sha(self):
        folder, candidate, env = self.prepare("one")
        event = Path(env["GITHUB_EVENT_PATH"])
        payload = json.loads(event.read_text())
        for field, value in (("repository.private", False), ("repository.private", 1),
                             ("repository.id", 1482597314), ("repository.id", "1503458288"),
                             ("repository.full_name", PUBLIC), ("sender.login", "other"),
                             ("ref", "refs/heads/feature"), ("workflow", ".github/workflows/probe.yml"),
                             ("inputs.candidate_sha", CONTROLLER), ("inputs", None)):
            changed = copy.deepcopy(payload)
            container, _, key = field.rpartition(".")
            (changed[container] if container else changed)[key] = value
            write_json(event, changed)
            with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                self.capture(folder, candidate, env)
        for body in ('{"repository": {}, "repository": {}}', 'null', '{}'):
            event.write_text(body)
            with self.assertRaises((ValueError, RuntimeError)):
                self.capture(folder, candidate, env)
        event.unlink()
        with self.assertRaises((ValueError, RuntimeError)):
            self.capture(folder, candidate, env)
        self.assertFalse((folder / "reference.json").exists())

    def arm_guest(self, name, candidate, run, *, noisy=False):
        folder, candidate, env = self.prepare(name, candidate, run, noisy=noisy)
        env.update(RUNNER_ARCH="ARM64", LOOTPROXY_HOST_CPU_MODEL="Apple M-series")
        path = folder / "environment.json"
        raw = json.loads(path.read_text())
        raw.update(cpu="Architecture: aarch64\nCPU(s): 4\nModel name: -", runner_arch="ARM64")
        write_json(path, raw)
        return folder, candidate, env

    def test_absent_cpu_needs_matching_host_attestation_on_both_private_steps(self):
        first = self.arm_guest("first", "a" * 40, "101")
        second = self.arm_guest("second", "c" * 40, "102", noisy=True)
        path = first[0] / "environment.json"
        raw = json.loads(path.read_text())
        with self.assertRaises(ValueError):
            verify_identity(controlled_identity(raw), paired.RUNNER, paired.IMAGE)
        for host in (None, "-", "unknown", "Apple Other", "a\nb"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                self.capture(*first, host_cpu=host)
        host = "Apple M-series"
        sources = [self.capture(*case, host_cpu=host) for case in (first, second)]
        self.assertEqual(raw, json.loads(path.read_text()))
        budget = build_budget(sources, paired.RUNNER, paired.IMAGE, controller_sha=CONTROLLER,
                              approved_host_cpu=host)
        machine = budget["profiles"][0]["identity"]
        self.assertEqual(machine["cpu_model"], host)
        self.assertEqual(machine["lscpu_cpu_model"], "-")
        self.assertEqual(machine["cpu_model_source"], "owner-attested-host")
        for authority, model in ((None, host), (CONTROLLER, None), (CONTROLLER, "Apple Other")):
            with self.subTest(authority=authority, model=model), self.assertRaises(ValueError):
                build_budget(sources, paired.RUNNER, paired.IMAGE, controller_sha=authority,
                             approved_host_cpu=model)

    def test_host_attestation_cannot_replace_a_reported_cpu_or_a_public_controller(self):
        folder, candidate, env = self.prepare("named")
        model = "Apple M-series"
        env["LOOTPROXY_HOST_CPU_MODEL"] = model
        with self.assertRaises(ValueError):
            self.capture(folder, candidate, env, host_cpu=model)
        with self.assertRaises(ValueError):
            self.capture(folder, candidate, paired.dispatch(candidate, "101"), controller=None, host_cpu=model)
        folder, candidate, env = self.arm_guest("arm", "c" * 40, "102")
        for model in ("-", "unknown", "local", "foo\nbar", ""):
            with self.subTest(model=model), self.assertRaises(ValueError):
                self.capture(folder, candidate, {**env, "LOOTPROXY_HOST_CPU_MODEL": model}, host_cpu=model)

    def test_mixed_duplicate_and_tampered_archives_never_build(self):
        first = self.capture(*self.prepare("one"))
        second = self.capture(*self.prepare("two", "c" * 40, "102", noisy=True))
        public = self.fixture.collect(*self.fixture.prepare("public", "c" * 40, "102", noisy=True))
        retry = self.capture(*self.prepare("retry", "c" * 40, "101", "2", noisy=True))
        duplicate = self.capture(*self.prepare("duplicate", "a" * 40, "102", noisy=True))
        copied = self.capture(*self.prepare("copy", "c" * 40, "102"))
        for archive in (public, retry, duplicate, copied):
            with self.subTest(folder=archive[0]), self.assertRaises((ValueError, RuntimeError)):
                build_budget([first, archive], paired.RUNNER, paired.IMAGE, controller_sha=CONTROLLER)
        with self.assertRaises(ValueError):
            build_budget([first, second], paired.RUNNER, paired.IMAGE, "a" * 40, controller_sha=CONTROLLER)
        receipt = second[0] / "reference.json"
        original = json.loads(receipt.read_text())
        for field, value in (("workflow_sha", "f" * 40), ("repository_id", "1482597314"),
                             ("run_url", f"https://github.com/{PUBLIC}/actions/runs/102/attempts/1"),
                             ("source", {**original["reference"]["source"], "sha": "e" * 40})):
            changed = copy.deepcopy(original)
            changed["reference"][field] = value
            receipt.write_text(json.dumps(changed, indent=2, sort_keys=True) + "\n")
            with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                build_budget([first, (second[0], sha256(receipt))], paired.RUNNER, paired.IMAGE,
                             controller_sha=CONTROLLER)
