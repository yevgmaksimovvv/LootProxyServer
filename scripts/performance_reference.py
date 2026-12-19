"""Collect one controlled reference or replay independently reviewed archives into a draft profile."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from ci_artifact import sha256, validate_commit_sha, verify_manifest
from performance_budget import (REPOSITORY_ID, WORKFLOW, controlled_identity, encoded, limits,
                                provenance, receipt_bytes, validate_budget, verify_identity)
from performance_evaluator import gate_pair
from performance_replay import PAIRED_FILES, evidence_paths, read_json, replay_evaluation, require_same

RECEIPT = "reference.json"


def replay_reference(folder, candidate, run, attempt, repository, runner, image):
    paths = evidence_paths(folder)
    env = read_json(paths["environment.json"])
    if (env["candidate"] != candidate or env["checkout"] != candidate
            or env["run_id"] != str(run) or env["run_attempt"] != str(attempt)):
        raise ValueError("Reference candidate, checkout, run or attempt differs")
    machine = controlled_identity(env)
    verify_identity(machine, runner, image)
    result = replay_evaluation(folder, candidate)
    if not gate_pair(result) or result["statistical"]["status"] != "uncalibrated":
        raise ValueError("Reference must pass operational checks without calibration")
    require_same(read_json(paths["evaluation.json"]), result, "Stored reference evaluation")
    ref = {"candidate": candidate, "repository": repository, "run_id": run, "run_attempt": attempt,
           **provenance(repository, run, attempt), "build_manifest_sha256": env["build_manifest_sha256"],
           "evidence_sha256": {name: sha256(path) for name, path in paths.items()},
           "reload_check": result["reload_check"],
           "metrics": {name: {key: values[key] for key in ("baseline", "enabled")}
                       for name, values in result["paired"].items()}}
    return machine, ref


def collect(root, folder, candidate, runner, image):
    """Run after the separate trusted job has finished its uncalibrated paired evaluation."""
    validate_commit_sha(candidate, "reference candidate")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    expected = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY_ID": REPOSITORY_ID,
                "GITHUB_REF": "refs/heads/main", "GITHUB_REF_PROTECTED": "true", "GITHUB_SHA": candidate,
                "GITHUB_WORKFLOW_REF": f"{repository}/{WORKFLOW}", "RUNNER_ENVIRONMENT": "self-hosted",
                "RUNNER_NAME": runner, "RUNNER_OS": "Linux", "ImageVersion": image,
                "LOOTPROXY_CACHE_MODE": "disabled"}
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise ValueError("Wrong reference workflow, machine or cache mode")
    run, attempt = (os.environ.get(key, "") for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in (run, attempt)):
        raise ValueError("Invalid reference run or attempt")
    if (folder / "certificate.json").exists():
        raise ValueError("Certification output cannot be used for reference collection")
    verify_manifest(root, candidate)
    machine, ref = replay_reference(folder, candidate, int(run), int(attempt), repository, runner, image)
    if ref["build_manifest_sha256"] != sha256(root / "ci-artifact/manifest.json"):
        raise ValueError("Reference build manifest does not match the paired evidence")
    path = folder / RECEIPT
    with path.open("xb") as stream:
        stream.write(receipt_bytes(machine, ref))
    return sha256(path)


def build_budget(sources, runner, image, candidate=None):
    """Require a separately reviewed digest for each extracted reference archive."""
    references = []
    machine = None
    for folder, digest in sources:
        receipt = folder / RECEIPT
        if (folder.is_symlink() or receipt.is_symlink() or not receipt.is_file()
                or {path.name for path in folder.iterdir()} != {*PAIRED_FILES, RECEIPT}
                or sha256(receipt) != digest):
            raise ValueError("Invalid reference inventory or unreviewed digest")
        stored = read_json(receipt)
        source = stored["reference"]
        observed, ref = replay_reference(folder, source["candidate"], source["run_id"],
                                         source["run_attempt"], source["repository"], runner, image)
        require_same(stored, {"schema": 1, "identity": observed, "reference": ref}, "Replayed reference")
        if machine is not None:
            require_same(observed, machine, "Reference runner or workload")
        machine = observed
        references.append({**ref, "reference_sha256": digest})
    if len(references) < 2:
        raise ValueError("At least two independent reference runs are required")
    references.sort(key=lambda ref: ref["run_id"])
    budget = {"schema": 1, "runner_name": runner, "profiles": [{"identity": machine, "references": references}]}
    validate_budget(budget, runner, image, candidate)
    return budget


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("collect")
    capture.add_argument("--root", type=Path, default=Path.cwd())
    capture.add_argument("--evidence", type=Path, default=Path("performance-results"))
    draft = commands.add_parser("build")
    draft.add_argument("--reference", action="append", nargs=2, metavar=("DIRECTORY", "REVIEWED_SHA256"),
                       required=True)
    for command in (capture, draft):
        command.add_argument("--approved-runner", required=True)
        command.add_argument("--approved-image", required=True)
        command.add_argument("--candidate", required=command is capture)
    args = parser.parse_args()
    if args.candidate is not None:
        validate_commit_sha(args.candidate, "candidate")
    if args.command == "collect":
        digest = collect(args.root, args.evidence, args.candidate, args.approved_runner, args.approved_image)
        print(f"reference_sha256={digest}")
    else:
        sources = [(Path(folder), digest) for folder, digest in args.reference]
        budget = build_budget(sources, args.approved_runner, args.approved_image, args.candidate)
        print("Recomputed limits", json.dumps(limits(budget["profiles"][0]), sort_keys=True), file=sys.stderr)
        sys.stdout.buffer.write(encoded(budget))


if __name__ == "__main__":
    main()
