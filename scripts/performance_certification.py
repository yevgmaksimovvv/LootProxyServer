"""Bind controlled statistical PASS to a candidate, exact build and raw evidence."""
import argparse
import json
import os
from pathlib import Path
import re

from ci_artifact import sha256, verify_manifest, validate_commit_sha
from performance_budget import validate_budget
from performance_evaluator import gate_pair
from performance_replay import (EVIDENCE_SCHEMA, PAIRED_FILES, evidence_paths, read_json,
                                replay_evaluation, require_same)

BUDGET_PATH = Path("docs/performance-certification-budget.json")


def configuration(budget_path, approved_runner, *, candidate, approved_image=None):
    if approved_image is None:
        approved_image = os.environ.get("LOOTPROXY_CERTIFICATION_IMAGE", "")
    validate_commit_sha(candidate, "certification candidate")
    budget = read_json(budget_path)
    try:
        validate_budget(budget, approved_runner, approved_image, candidate)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as error:
        raise RuntimeError(f"Certification unavailable: {error}") from error
    return budget


def certificate_data(root, evidence, budget_path, candidate, run_id, approved_runner,
                     runner_name, runner_environment, run_attempt, approved_image=None):
    validate_commit_sha(candidate, "certified candidate")
    if not all(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value)
               for value in (run_id, run_attempt)):
        raise RuntimeError("Invalid certification workflow run ID or attempt")
    if runner_environment != "self-hosted" or runner_name != approved_runner:
        raise RuntimeError("Certification must run on the approved controlled runner")
    budget = configuration(budget_path, approved_runner, candidate=candidate, approved_image=approved_image)
    manifest = verify_manifest(root, candidate)
    manifest_digest = sha256(root / "ci-artifact/manifest.json")
    paths = evidence_paths(evidence)
    environment = read_json(paths["environment.json"])
    binding = {"candidate": candidate, "checkout": candidate, "run_id": run_id,
               "run_attempt": run_attempt, "runner_name": runner_name,
               "runner_environment": runner_environment, "build_manifest_sha256": manifest_digest,
               "upstream": manifest["upstream_revision"]}
    if any(environment.get(key) != value for key, value in binding.items()):
        raise RuntimeError("Paired evidence does not match the candidate, workflow, approved runner or artifact")
    result = replay_evaluation(evidence, candidate, budget)
    if not gate_pair(result, require_calibrated=True):
        raise RuntimeError("No valid calibrated PASS for the exact release candidate")
    require_same(read_json(paths["evaluation.json"]), result, "Stored statistical evaluation")
    return {"schema": 2, "evidence_schema": EVIDENCE_SCHEMA, "scenario": "paired",
            "candidate": candidate, "run_id": run_id, "run_attempt": run_attempt,
            "runner_name": runner_name, "runner_environment": runner_environment,
            "build_manifest_sha256": manifest_digest,
            "budget_sha256": sha256(budget_path),
            "evidence_sha256": {name: sha256(path) for name, path in paths.items()},
            "runner_identity": result["statistical"]["runner_identity"],
            "historical_runs": result["statistical"]["historical_runs"],
            "operational": "pass", "statistical": "pass"}


def write_certificate(root, evidence, budget_path, candidate, run_id, approved_runner,
                      runner_name, runner_environment, *, run_attempt, approved_image=None):
    certificate = certificate_data(root, evidence, budget_path, candidate, run_id,
                                   approved_runner, runner_name, runner_environment, run_attempt, approved_image)
    path = evidence / "certificate.json"
    path.write_text(json.dumps(certificate, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Controlled calibrated PASS for {candidate}, workflow {run_id}, attempt {run_attempt}")
    return certificate


def verify_certificate(root, evidence, budget_path, candidate, run_id, approved_runner, *,
                       run_attempt=None, approved_image=None):
    """Revalidate raw evidence and checksum-bind it to the artifact being published.

    The caller downloads the certificate and build artifact from the same
    trusted certification workflow run, not from an arbitrary supplied run.
    """
    certificate = evidence / "certificate.json"
    if evidence.is_symlink() or certificate.is_symlink() or not certificate.is_file():
        raise ValueError("Missing or invalid certificate file")
    if {path.name for path in evidence.iterdir()} != {*PAIRED_FILES, "certificate.json"}:
        raise ValueError("Missing or unexpected file in the certificate artifact")
    actual = read_json(certificate)
    if not isinstance(actual, dict) or type(actual.get("schema")) is not int or actual["schema"] != 2:
        raise ValueError("Unsupported certification schema")
    expected = certificate_data(root, evidence, budget_path, candidate, run_id,
                                approved_runner, approved_runner, "self-hosted",
                                os.environ.get("GITHUB_RUN_ATTEMPT", "") if run_attempt is None else run_attempt,
                                approved_image)
    require_same(actual, expected, "Stored certificate")
    print(f"Verified controlled certification for {candidate}")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "create", "verify"))
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--approved-runner", required=True)
    parser.add_argument("--approved-image", default=os.environ.get("LOOTPROXY_CERTIFICATION_IMAGE", ""))
    parser.add_argument("--runner-name", default="")
    parser.add_argument("--runner-environment", default="")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", ""))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--evidence", type=Path, default=Path("performance-results"))
    parser.add_argument("--budget", type=Path, default=BUDGET_PATH)
    args = parser.parse_args()
    validate_commit_sha(args.candidate, "candidate")
    if args.command == "preflight":
        configuration(args.budget, args.approved_runner, candidate=args.candidate, approved_image=args.approved_image)
        print("Approved controlled runner and versioned reference budget configured")
    elif args.command == "verify":
        verify_certificate(args.root, args.evidence, args.budget, args.candidate,
                           args.run_id, args.approved_runner, run_attempt=args.run_attempt, approved_image=args.approved_image)
    else:
        write_certificate(args.root, args.evidence, args.budget, args.candidate,
                          args.run_id, args.approved_runner, args.runner_name, args.runner_environment,
                          run_attempt=args.run_attempt, approved_image=args.approved_image)


if __name__ == "__main__":
    main()
