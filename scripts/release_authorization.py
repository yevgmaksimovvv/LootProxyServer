"""Verify two owner dispatches and replay the private evidence. No write operations."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from zipfile import BadZipFile, ZipFile

import performance_private as private
from performance_budget import CONTROLLER_ID, CONTROLLER_REPOSITORY, METRIC_NAMES, PUBLIC_REPOSITORY, REPOSITORY_ID
from performance_handoff import BUILD_ARTIFACT, HANDOFF_FILE, HOST_CPU, IMAGE, REFERENCE_CONTROLLER, RUNNER
from performance_replay import read_json, require_same

PUBLIC_SUCCESS = {
    "preflight", "build / build", "prepare-runtime / runtime", "private-handoff",
    "integration-happy-path / integration (happy-path)", "integration-happy-path / integration (transport)",
    "integration-failure-recovery / integration (failure-recovery)", "operational / aggregate",
    *(f"operational / benchmark ({case})" for case in ("paired", "1", "2", "5", "10")),
}
PUBLIC_JOBS = {**dict.fromkeys(PUBLIC_SUCCESS, "success"), "certification": "skipped", "release": "skipped"}
LOG_TIMESTAMP = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z "


def _get(endpoint):
    try:
        return subprocess.run(["gh", "api", "--hostname", "github.com", "repos/" + endpoint],
                              check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("Cannot read GitHub release evidence with gh api") from None


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate field in release evidence")
    return result


def _parse(raw):
    try:
        item = json.loads(raw, object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Invalid GitHub evidence JSON") from None
    if not isinstance(item, dict):
        raise ValueError("Expected a GitHub evidence object")
    return item


def _fields(row, expected, label):
    if not isinstance(row, dict):
        raise ValueError(f"Invalid {label}")
    require_same({key: row.get(key) for key in expected}, expected, label)


def _inventory(path, key):
    page = _parse(_get(path + "?per_page=100"))
    rows = page.get(key)
    if not isinstance(rows, list) or type(page.get("total_count")) is not int or page["total_count"] != len(rows):
        raise ValueError(f"Incomplete GitHub {key} inventory")
    ids = set()
    for row in rows:
        key_id = row.get("id")
        if type(key_id) is not int or key_id <= 0 or key_id in ids:
            raise ValueError(f"Ambiguous GitHub {key} inventory")
        ids.add(key_id)
    return rows


def _dispatch(run_id, sha, *, controller=False):
    if controller:
        repo, repo_id, workflow = CONTROLLER_REPOSITORY, CONTROLLER_ID, private.WORKFLOW
        expected = {"dry-run": "success"}
    else:
        repo, repo_id, workflow = PUBLIC_REPOSITORY, REPOSITORY_ID, private.PUBLIC_WORKFLOW
        expected = PUBLIC_JOBS
    branch = _parse(_get(f"{repo}/branches/main"))
    if branch["name"] != "main" or branch["commit"]["sha"] != sha or (not controller and branch["protected"] is not True):
        raise ValueError("Release requires current protected public main and current controller main")

    endpoint = f"{repo}/actions/runs/{run_id}"
    attempt = endpoint + "/attempts/1"
    for path in (endpoint, attempt):
        run = _parse(_get(path))
        _fields(run, dict(id=int(run_id), run_attempt=1, head_sha=sha, head_branch="main", event="workflow_dispatch",
                          status="completed", conclusion="success"), "Owner dispatch")
        if run["path"] not in (workflow, f"{workflow}@{private.MAIN}"):
            raise ValueError("Unexpected workflow path")
        owner = run["repository"]["owner"]
        if owner["login"] != private.OWNER or type(owner["id"]) is not int or owner["id"] <= 0:
            raise ValueError("Unexpected repository owner")
        for key in ("repository", "head_repository"):
            _fields(run[key], dict(id=int(repo_id), full_name=repo, private=controller), "Dispatch source")
        for key in ("actor", "triggering_actor"):
            _fields(run[key], dict(login=private.OWNER, id=owner["id"]), "Dispatch actor")

    jobs = {}
    for job in _inventory(attempt + "/jobs", "jobs"):
        name = job["name"]
        if name in jobs or name not in expected:
            raise ValueError("Unexpected or duplicate dispatch job")
        _fields(job, dict(run_id=int(run_id), run_attempt=1, head_sha=sha, status="completed",
                          conclusion=expected[name]), "Dispatch job")
        jobs[name] = job
    if jobs.keys() != expected.keys():
        raise ValueError("Missing dispatch job")
    if controller:
        job = jobs["dry-run"]
        _fields(job, dict(runner_name=RUNNER, labels=["self-hosted", "Linux", "ARM64", "lps-cert-dry-run"]),
                "Private runner")
        if type(job["runner_id"]) is not int or job["runner_id"] <= 0:
            raise ValueError("Invalid private runner identity")
    return jobs


def _log_record(repo, job, pattern):
    # gh returns raw, timestamped lines. Never relay log contents or command stderr.
    raw = _get(f"{repo}/actions/jobs/{job['id']}/logs").decode("utf-8-sig", errors="replace")
    matches = re.findall(LOG_TIMESTAMP + pattern + r"\r?$", raw, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError("Expected one trusted job log record")
    return matches[0]


def _artifact(rows, run, sha, name, filename):
    matches = [row for row in rows if row["name"] == name]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous {name} artifact")
    item = matches[0]
    _fields(item["workflow_run"], dict(id=int(run), head_sha=sha, head_branch="main",
                                       repository_id=int(REPOSITORY_ID), head_repository_id=int(REPOSITORY_ID)),
            "Artifact origin")
    if item["expired"] is not False:
        raise ValueError("Expired release evidence")
    raw = _get(f"{PUBLIC_REPOSITORY}/actions/artifacts/{item['id']}/zip")
    if item["digest"] != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("GitHub artifact digest differs")
    with ZipFile(BytesIO(raw)) as archive:
        files = archive.namelist()
        if files.count(filename) != 1 or (name == "private-handoff" and files != [filename]):
            raise ValueError("Missing or ambiguous release evidence in archive")
        if archive.getinfo(filename).file_size > 65536:
            raise ValueError("Oversize artifact metadata")
        return archive.read(filename)


def _public_build(run, sha, budget, job):
    rows = _inventory(f"{PUBLIC_REPOSITORY}/actions/runs/{run}/artifacts", "artifacts")
    manifest = _artifact(rows, run, sha, BUILD_ARTIFACT, str(private.BUILD_MANIFEST))
    build_digest = hashlib.sha256(manifest).hexdigest()
    raw = _artifact(rows, run, sha, "private-handoff", HANDOFF_FILE)
    logged = _log_record(PUBLIC_REPOSITORY, job, r"private_handoff_sha256=([0-9a-f]{64})")
    if hashlib.sha256(raw).hexdigest() != logged:
        raise ValueError("Public handoff differs from its logged SHA-256")
    handoff = _parse(raw)
    runtime = handoff["runtime_manifest_sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", runtime):
        raise ValueError("Invalid public runtime manifest digest")
    require_same(handoff, {
        "schema": 1, "kind": "private-performance-handoff", "status": "ready", "publish": False,
        "private_preflight": True, "budget_sha256": budget, "build_manifest_sha256": build_digest,
        "runtime_manifest_sha256": runtime, "reference_controller_sha": REFERENCE_CONTROLLER,
        "runner": {"name": RUNNER, "image": IMAGE, "host_cpu": HOST_CPU},
        "source": {"repository": PUBLIC_REPOSITORY, "repository_id": REPOSITORY_ID, "ref": private.MAIN, "sha": sha},
        "public_build": {"workflow": private.PUBLIC_WORKFLOW, "workflow_sha": sha, "run_id": run, "run_attempt": "1"},
    }, "Public handoff")
    return build_digest


def _private_receipt(job, candidate, public_run, private_run, controller_sha, budget, build):
    line = _log_record(CONTROLLER_REPOSITORY, job, r'(\{"result": "verified-dry-run", [^\r\n]*\})')
    receipt = _parse(line)
    runtime, digest = receipt["runtime_manifest_sha256"], receipt["dry_run_sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid private receipt digest")
    require_same(receipt, {
        "result": "verified-dry-run", "publish": False, "operational": "pass", "statistical": "pass",
        "candidate_sha": candidate, "controller_sha": controller_sha, "reference_controller_sha": REFERENCE_CONTROLLER,
        "run_id": int(private_run), "run_attempt": 1, "public_run_id": int(public_run), "public_run_attempt": 1,
        "runner": RUNNER, "image": IMAGE, "host_cpu": HOST_CPU, "cpu_count": 4, "memory_kib": 8112276,
        "server_jvm_arch": "aarch64", "client_jvm_arch": "amd64", "budget_sha256": budget,
        "build_manifest_sha256": build, "runtime_manifest_sha256": runtime, "dry_run_sha256": digest,
    }, "Private job receipt")
    return runtime, digest


def verify_authorization(root: Path, folder: Path, candidate: str, repo: str, public_run: str, private_run: str,
                         controller_sha: str, budget_sha256: str) -> dict:
    """Return the replayed non-publishing receipt only after independent GitHub verification."""
    if any(key in os.environ for key in ("GITHUB_ACTIONS", "GITHUB_WORKFLOW", "GITHUB_EVENT_NAME", "GITHUB_RUN_ID")):
        raise ValueError("Run the owner release gate outside GitHub Actions")
    if repo != PUBLIC_REPOSITORY or public_run == private_run or not all(
            isinstance(run, str) and re.fullmatch(r"[1-9][0-9]{0,19}", run) for run in (public_run, private_run)):
        raise ValueError("Expected the public repository and two distinct workflow run IDs")
    if not re.fullmatch(r"[a-f0-9]{40}", candidate) or not re.fullmatch(r"[a-f0-9]{40}", controller_sha) or not re.fullmatch(
            r"[a-f0-9]{64}", budget_sha256):
        raise ValueError("Expected full public and controller SHAs and reviewed budget SHA-256")
    if not folder.is_absolute() or folder.resolve() != folder:
        raise ValueError("Expected an absolute, unredirected evidence directory")
    try:
        public = _dispatch(public_run, candidate)
        controller = _dispatch(private_run, controller_sha, controller=True)
        build = _public_build(public_run, candidate, budget_sha256, public["private-handoff"])
        runtime, digest = _private_receipt(controller["dry-run"], candidate, public_run, private_run,
                                           controller_sha, budget_sha256, build)
    except (KeyError, AttributeError, TypeError, BadZipFile):
        raise ValueError("Malformed GitHub release evidence") from None

    pins = private.Pins(candidate, public_run, "1", private_run, "1", controller_sha, REFERENCE_CONTROLLER,
                        RUNNER, IMAGE, HOST_CPU, budget_sha256, build, runtime)
    receipt = private.verify(root, folder, pins, reviewed_digest=digest)
    stats = receipt["evaluation"]["statistical"]
    if (receipt["publish"] is not False or receipt["evaluation"]["operational"]["status"] != "pass"
            or stats["status"] != "pass" or stats["thresholds"].keys() != METRIC_NAMES):
        raise ValueError("Release requires operational PASS and all seven calibrated metrics")
    manifest = read_json(private.ordinary_file(root / "dist/release-manifest.json"))
    _fields(manifest, dict(repository=repo, candidate_sha=candidate, run_id=public_run, run_attempt="1"),
            "Release manifest provenance")
    return receipt
