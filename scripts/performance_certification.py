"""Bind controlled statistical PASS to a candidate, exact build and raw evidence."""
import argparse
import json
from pathlib import Path
import re

from ci_artifact import sha256, verify_manifest, validate_commit_sha
from performance_budget import limits
from performance_evaluator import gate_pair, load_pair, read

BUDGET_PATH = Path("docs/performance-certification-budget.json")
EVIDENCE_FILES = ("evaluation.json", "trials.json", "network.json", "environment.json",
                  "paper-build.json", "phases.json", "harness-exit-code.txt")


def configuration(budget_path, approved_runner):
    if not isinstance(approved_runner, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", approved_runner):
        raise RuntimeError("Certification unavailable: no approved controlled runner")
    budget = json.loads(budget_path.read_text(encoding="utf-8"))
    if (budget.get("schema") != 1 or budget.get("runner_name") != approved_runner
            or not budget.get("profiles")):
        raise RuntimeError("Certification unavailable: no matching reviewed controlled references")
    for profile in budget["profiles"]:
        limits(profile)
        if profile["identity"]["runner_image"] in ("", "local", "unknown"):
            raise RuntimeError("Controlled reference lacks a versioned runner image")
    return budget


def certificate_data(root, evidence, budget_path, candidate, run_id, approved_runner,
                     runner_name, runner_environment):
    validate_commit_sha(candidate, "certified candidate")
    if not re.fullmatch(r"[1-9][0-9]*", run_id):
        raise RuntimeError("Invalid certification workflow run ID")
    if runner_environment != "self-hosted" or runner_name != approved_runner:
        raise RuntimeError("Certification must run on the approved controlled runner")
    budget = configuration(budget_path, approved_runner)
    verify_manifest(root, candidate)
    result = load_pair(evidence, candidate, budget)
    if not gate_pair(result, require_calibrated=True):
        raise RuntimeError("No valid calibrated PASS for the exact release candidate")
    if result != read(evidence, "evaluation.json"):
        raise RuntimeError("Stored statistical evaluation differs from recomputed evidence")
    return {"schema": 1, "candidate": candidate, "run_id": run_id,
            "runner_name": runner_name, "runner_environment": runner_environment,
            "build_manifest_sha256": sha256(root / "ci-artifact/manifest.json"),
            "budget_sha256": sha256(budget_path),
            "evidence_sha256": {name: sha256(evidence / name) for name in EVIDENCE_FILES},
            "runner_identity": result["statistical"]["runner_identity"],
            "historical_runs": result["statistical"]["historical_runs"],
            "operational": "pass", "statistical": "pass"}


def write_certificate(root, evidence, budget_path, candidate, run_id, approved_runner,
                      runner_name, runner_environment):
    certificate = certificate_data(root, evidence, budget_path, candidate, run_id,
                                   approved_runner, runner_name, runner_environment)
    path = evidence / "certificate.json"
    path.write_text(json.dumps(certificate, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Controlled calibrated PASS for {candidate}, workflow {run_id}")
    return certificate


def verify_certificate(root, evidence, budget_path, candidate, run_id, approved_runner):
    """Revalidate raw evidence and checksum-bind it to the artifact being published.

    The caller downloads the certificate and build artifact from the same
    trusted certification workflow run, not from an arbitrary supplied run.
    """
    actual = read(evidence, "certificate.json")
    expected = certificate_data(root, evidence, budget_path, candidate, run_id,
                                approved_runner, approved_runner, "self-hosted")
    if actual != expected:
        raise RuntimeError("Certificate does not match the candidate, workflow, approved runner or artifact")
    print(f"Verified controlled certification for {candidate}")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "create"))
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--approved-runner", required=True)
    parser.add_argument("--runner-name", default="")
    parser.add_argument("--runner-environment", default="")
    parser.add_argument("--run-id", default="")
    args = parser.parse_args()
    validate_commit_sha(args.candidate, "candidate")
    if args.command == "preflight":
        configuration(BUDGET_PATH, args.approved_runner)
        print("Approved controlled runner and versioned reference budget configured")
    else:
        write_certificate(Path.cwd(), Path("performance-results"), BUDGET_PATH, args.candidate,
                          args.run_id, args.approved_runner, args.runner_name, args.runner_environment)


if __name__ == "__main__":
    main()
