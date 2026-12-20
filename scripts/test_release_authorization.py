"""Offline checks for the owner-operated release gate."""
import hashlib
from io import BytesIO
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import performance_handoff as handoff
import performance_private as private
from performance_budget import METRIC_NAMES, encoded
import release_authorization as gate

PUBLIC = private.PUBLIC_REPOSITORY
PRIVATE = private.CONTROLLER_REPOSITORY
SHA = "a" * 40
CONTROLLER = "b" * 40
BUDGET = "c" * 64
BUILD = b"public build manifest"
DIGEST = hashlib.sha256(BUILD).hexdigest()
DRY = "e" * 64
STAMP = "2026-12-20T13:04:52.0123456Z "
PUBLIC_RUN = f"{PUBLIC}/actions/runs/101"
PRIVATE_RUN = f"{PRIVATE}/actions/runs/202"
PRIVATE_LOG = f"{PRIVATE}/actions/jobs/200/logs"
PUBLIC_LOG = f"{PUBLIC}/actions/jobs/112/logs"
ARTIFACTS = PUBLIC_RUN + "/artifacts?per_page=100"


class GitHubReadTests(unittest.TestCase):
    def test_explicit_host_and_no_leak_on_failure(self):
        error = subprocess.CalledProcessError(1, ["gh"], output=b"private log", stderr=b"secret")
        with patch("release_authorization.subprocess.run", side_effect=error) as command, \
                self.assertRaisesRegex(RuntimeError, "^Cannot read GitHub release evidence with gh api$"):
            gate._get("fixture")
        self.assertEqual(command.call_args.args[0], ["gh", "api", "--hostname", "github.com", "repos/fixture"])


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for name in list(os.environ):
            if name.startswith("GITHUB_"):
                del os.environ[name]
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "evidence"
        self.folder.mkdir()
        (self.root / "dist").mkdir()
        self.release = self.root / "dist/release-manifest.json"
        self.manifest = dict(repository=PUBLIC, candidate_sha=SHA, run_id="101", run_attempt="1")
        self.release.write_bytes(encoded(self.manifest))
        self.responses = {}
        self.jobs = {}
        self.dispatch(PUBLIC, private.REPOSITORY_ID, private.PUBLIC_WORKFLOW, SHA, 101, [
            "preflight", "build / build", "prepare-runtime / runtime",
            "integration-happy-path / integration (happy-path)", "integration-happy-path / integration (transport)",
            "integration-failure-recovery / integration (failure-recovery)", "operational / aggregate",
            *(f"operational / benchmark ({case})" for case in ("paired", "1", "2", "5", "10")),
            "private-handoff", "certification", "release"])
        self.dispatch(PRIVATE, private.CONTROLLER_ID, private.WORKFLOW, CONTROLLER, 202, ["dry-run"])
        self.jobs["dry-run"].update(runner_name=handoff.RUNNER, runner_id=9,
                                    labels=["self-hosted", "Linux", "ARM64", "lps-cert-dry-run"])
        self.handoff = dict(schema=1, kind="private-performance-handoff", status="ready", publish=False,
                            private_preflight=True, budget_sha256=BUDGET, build_manifest_sha256=DIGEST,
                            runtime_manifest_sha256="1" * 64, reference_controller_sha=handoff.REFERENCE_CONTROLLER,
                            runner=dict(name=handoff.RUNNER, image=handoff.IMAGE, host_cpu=handoff.HOST_CPU),
                            source=dict(repository=PUBLIC, repository_id=private.REPOSITORY_ID, ref=private.MAIN, sha=SHA),
                            public_build=dict(workflow=private.PUBLIC_WORKFLOW, workflow_sha=SHA,
                                              run_id="101", run_attempt="1"))
        self.receipt = dict(result="verified-dry-run", publish=False, operational="pass", statistical="pass",
                            candidate_sha=SHA, controller_sha=CONTROLLER, reference_controller_sha=handoff.REFERENCE_CONTROLLER,
                            run_id=202, run_attempt=1, public_run_id=101, public_run_attempt=1, runner=handoff.RUNNER,
                            image=handoff.IMAGE, host_cpu=handoff.HOST_CPU, cpu_count=4, memory_kib=8112276,
                            server_jvm_arch="aarch64", client_jvm_arch="amd64", budget_sha256=BUDGET,
                            build_manifest_sha256=DIGEST, runtime_manifest_sha256="2" * 64, dry_run_sha256=DRY)
        self.responses[ARTIFACTS] = dict(total_count=2, artifacts=[])
        self.artifact(301, handoff.BUILD_ARTIFACT, str(private.BUILD_MANIFEST), BUILD)
        self.upload_handoff()
        self.responses[PRIVATE_LOG] = self.log()
        self.get = self.enterContext(patch.object(gate, "_get", side_effect=self.fetch))
        self.replay = self.enterContext(patch.object(private, "verify", return_value={
            "publish": False, "build_manifest_sha256": DIGEST,
            "evaluation": {"statistical": {"status": "pass", "thresholds": dict.fromkeys(METRIC_NAMES)},
                           "operational": {"status": "pass"}}}))

    def dispatch(self, repo, repo_id, workflow, sha, run_id, names):
        owner = dict(login=private.OWNER, id=1)
        source = dict(id=int(repo_id), full_name=repo, private=repo == PRIVATE, owner=owner)
        self.responses[repo + "/branches/main"] = dict(name="main", protected=repo == PUBLIC, commit=dict(sha=sha))
        run = dict(repository=source, head_repository=source, actor=owner, triggering_actor=owner,
                   path=workflow, head_sha=sha, head_branch="main", event="workflow_dispatch", id=run_id,
                   run_attempt=1, status="completed", conclusion="success")
        endpoint = f"{repo}/actions/runs/{run_id}"
        self.responses[endpoint] = run
        self.responses[endpoint + "/attempts/1"] = run.copy()
        jobs = []
        for i, name in enumerate(names, 100 if repo == PUBLIC else 200):
            result = "skipped" if name in ("certification", "release") else "success"
            self.jobs[name] = dict(id=i, name=name, run_id=run_id, run_attempt=1, head_sha=sha,
                                   status="completed", conclusion=result)
            jobs.append(self.jobs[name])
        self.responses[endpoint + "/attempts/1/jobs?per_page=100"] = dict(total_count=len(names), jobs=jobs)

    def artifact(self, key, name, filename, content):
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr(filename, content)
        raw = stream.getvalue()
        self.responses[f"{PUBLIC}/actions/artifacts/{key}/zip"] = raw
        self.responses[ARTIFACTS]["artifacts"].append(dict(
            id=key, name=name, expired=False, digest="sha256:" + hashlib.sha256(raw).hexdigest(),
            workflow_run=dict(id=101, repository_id=int(private.REPOSITORY_ID),
                              head_repository_id=int(private.REPOSITORY_ID), head_branch="main", head_sha=SHA)))

    def upload_handoff(self):
        raw = encoded(self.handoff)
        self.artifact(302, "private-handoff", handoff.HANDOFF_FILE, raw)
        self.responses[PUBLIC_LOG] = (STAMP + "private_handoff_sha256=" + hashlib.sha256(raw).hexdigest() + "\n").encode()

    def log(self):
        return (STAMP + "private log line\n" + STAMP + json.dumps(self.receipt) + "\r\n").encode()

    def fetch(self, endpoint):
        item = self.responses[endpoint]
        return item if isinstance(item, bytes) else encoded(item)

    def authorize(self, *args):
        return gate.verify_authorization(self.root, self.folder, SHA, PUBLIC, *(args or ("101", "202", CONTROLLER, BUDGET)))

    def test_exact_dispatches_and_trusted_replay(self):
        self.assertIs(self.authorize(), self.replay.return_value)
        pins = private.Pins(SHA, "101", "1", "202", "1", CONTROLLER, handoff.REFERENCE_CONTROLLER,
                            handoff.RUNNER, handoff.IMAGE, handoff.HOST_CPU, BUDGET, DIGEST, "2" * 64)
        self.replay.assert_called_once_with(self.root, self.folder, pins, reviewed_digest=DRY)

    def test_invalid_cli_or_actions_environment_before_network(self):
        for run in ("101?x", "202", "01"):
            with self.subTest(run=run), self.assertRaises(ValueError):
                self.authorize(run, "202", CONTROLLER, BUDGET)
        for key in ("GITHUB_RUN_ID", "GITHUB_ACTIONS", "GITHUB_EVENT_NAME", "GITHUB_WORKFLOW"):
            with patch.dict(os.environ, {key: "x"}), self.assertRaisesRegex(ValueError, "GitHub Actions"):
                self.authorize()
        self.get.assert_not_called()

    def test_bad_dispatch_or_attempt_job_inventory(self):
        for row, key, value in (
            (self.responses[PUBLIC + "/branches/main"], "protected", False),
            (self.responses[PRIVATE + "/branches/main"], "commit", {"sha": SHA}),
            (self.responses[PUBLIC_RUN], "run_attempt", 2),
            (self.responses[PRIVATE_RUN], "run_attempt", True),
            (self.responses[PRIVATE_RUN], "path", private.PUBLIC_WORKFLOW),
            (self.responses[PUBLIC_RUN], "actor", {"login": "someone"}),
            (self.responses[PRIVATE_RUN], "triggering_actor", {"login": "someone"}),
            (self.responses[PRIVATE_RUN], "head_repository", self.responses[PUBLIC_RUN]["repository"]),
            (self.responses[PUBLIC_RUN + "/attempts/1"], "event", "push"),
            (self.responses[PRIVATE_RUN + "/attempts/1"], "conclusion", "failure"),
            (self.responses[PUBLIC_RUN + "/attempts/1/jobs?per_page=100"], "total_count", 16),
            (self.jobs["preflight"], "name", "private-handoff"),
            (self.jobs["preflight"], "id", 112),
            (self.jobs["operational / benchmark (10)"], "conclusion", "cancelled"),
            (self.jobs["certification"], "conclusion", "success"),
            (self.jobs["release"], "conclusion", "success"),
            (self.jobs["dry-run"], "run_id", 101),
            (self.jobs["dry-run"], "runner_name", "other"),
            (self.jobs["dry-run"], "labels", ["self-hosted"]),
        ):
            with self.subTest(key=key, value=value), patch.dict(row, {key: value}), self.assertRaises(ValueError):
                self.authorize()
        self.replay.assert_not_called()

    def test_no_log_substitution_or_ambiguous_receipt(self):
        for endpoint in (PRIVATE_LOG, PUBLIC_LOG):
            for raw in (b"secret line", self.responses[endpoint] * 2,
                        b"irrelevant prefix " + self.responses[endpoint].splitlines()[-1]):
                with patch.dict(self.responses, {endpoint: raw}), self.assertRaises(ValueError) as failure:
                    self.authorize()
                self.assertNotIn("secret", str(failure.exception))
        for key, value in (("public_run_id", 777), ("publish", True), ("controller_sha", SHA),
                           ("build_manifest_sha256", BUDGET), ("budget_sha256", DIGEST),
                           ("runner", "wrong"), ("statistical", "noisy"), ("run_attempt", True)):
            with patch.dict(self.receipt, {key: value}), patch.dict(self.responses, {PRIVATE_LOG: self.log()}), \
                    self.assertRaises(ValueError):
                self.authorize()
        self.replay.assert_not_called()

    def test_substituted_artifact_or_rewritten_handoff(self):
        wrong_digest = self.responses[PUBLIC_LOG].split(b"=")[0] + b"=" + DRY.encode()
        with patch.dict(self.responses, {PUBLIC_LOG: wrong_digest}), self.assertRaises(ValueError):
            self.authorize()
        build, receipt = self.responses[ARTIFACTS]["artifacts"]
        for item, key, value in ((receipt, "expired", True), (build, "digest", "sha256:" + DRY),
                                 (receipt["workflow_run"], "id", 202), (build, "name", "private-handoff")):
            with patch.dict(item, {key: value}), self.assertRaises(ValueError):
                self.authorize()
        self.responses[ARTIFACTS]["artifacts"].pop()
        self.handoff["public_build"]["run_id"] = "303"
        self.upload_handoff()
        with self.assertRaises(ValueError):
            self.authorize()
        self.replay.assert_not_called()

    def test_dist_manifest_provenance(self):
        for key, value in (("candidate_sha", CONTROLLER), ("run_id", "202"),
                           ("run_attempt", "2"), ("repository", PRIVATE)):
            self.release.write_bytes(encoded({**self.manifest, key: value}))
            with self.assertRaises(ValueError):
                self.authorize()

    def test_failed_or_incomplete_replay(self):
        self.replay.side_effect = ValueError("altered evidence")
        with self.assertRaisesRegex(ValueError, "altered evidence"):
            self.authorize()
        self.replay.side_effect = None
        self.replay.return_value["evaluation"]["statistical"]["thresholds"].popitem()
        with self.assertRaises(ValueError):
            self.authorize()
