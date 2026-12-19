"""Collect one controlled reference or replay independently reviewed archives into a draft profile."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from ci_artifact import sha256, validate_commit_sha, verify_manifest
from performance_budget import (CONTROLLER_ID, CONTROLLER_REPOSITORY, CONTROLLER_WORKFLOW,
                                REPOSITORY_ID, WORKFLOW, controlled_identity, encoded, limits,
                                provenance, receipt_bytes, validate_budget, verify_identity)
from performance_evaluator import gate_pair
from performance_replay import PAIRED_FILES, evidence_paths, read_json, replay_evaluation, require_same

RECEIPT = "reference.json"


def replay_reference(folder, candidate, run, attempt, repository, runner, image, *,
                     controller_sha=None, approved_host_cpu=None):
    paths = evidence_paths(folder)
    env = read_json(paths["environment.json"])
    if (env["candidate"] != candidate or env["checkout"] != candidate
            or env["run_id"] != str(run) or env["run_attempt"] != str(attempt)):
        raise ValueError("Reference candidate, checkout, run or attempt differs")
    machine = controlled_identity(env)
    if approved_host_cpu is not None:
        if controller_sha is None:
            raise ValueError("Host CPU pin requires an approved private controller")
        # Apple VZ guests may expose only a dash. Preserve this observation separately.
        machine.update(lscpu_cpu_model=machine["cpu_model"], cpu_model_source="owner-attested-host",
                       cpu_model=approved_host_cpu)
    verify_identity(machine, runner, image, approved_host_cpu=approved_host_cpu)
    result = replay_evaluation(folder, candidate)
    if not gate_pair(result) or result["statistical"]["status"] != "uncalibrated":
        raise ValueError("Reference must pass operational checks without calibration")
    require_same(read_json(paths["evaluation.json"]), result, "Stored reference evaluation")
    ref = {"candidate": candidate, "repository": repository, "run_id": run, "run_attempt": attempt,
           **provenance(repository, run, attempt, controller_sha=controller_sha, candidate=candidate),
           "build_manifest_sha256": env["build_manifest_sha256"],
           "evidence_sha256": {name: sha256(path) for name, path in paths.items()},
           "reload_check": result["reload_check"],
           "metrics": {name: {key: values[key] for key in ("baseline", "enabled")}
                       for name, values in result["paired"].items()}}
    return machine, ref


def verify_private_dispatch(root, candidate, controller_sha):
    """Bind the owner dispatch and guest pins to the verified public checkout."""
    validate_commit_sha(controller_sha, "private workflow")
    owner = CONTROLLER_REPOSITORY.split("/")[0]
    expected = {"GITHUB_REPOSITORY": CONTROLLER_REPOSITORY, "GITHUB_REPOSITORY_ID": CONTROLLER_ID,
                "GITHUB_ACTOR": owner, "GITHUB_TRIGGERING_ACTOR": owner,
                "GITHUB_SHA": controller_sha, "GITHUB_WORKFLOW_SHA": controller_sha,
                "GITHUB_WORKFLOW_REF": f"{CONTROLLER_REPOSITORY}/{CONTROLLER_WORKFLOW}@refs/heads/main",
                "LOOTPROXY_CONTROLLER_SHA": controller_sha, "LOOTPROXY_REVIEWED_SHA": candidate,
                "LOOTPROXY_VERIFIED_PUBLIC_REPOSITORY_ID": REPOSITORY_ID,
                "LOOTPROXY_VERIFIED_PUBLIC_SHA": candidate}
    if candidate == controller_sha or any(os.environ.get(key) != value for key, value in expected.items()):
        raise ValueError("Private controller or public source differs from the reviewed pins")
    path = Path(os.environ.get("GITHUB_EVENT_PATH", ""))
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Missing or invalid private dispatch event file")
    try:
        event = read_json(path)
        repo = event["repository"]
        valid = (event["ref"] == "refs/heads/main" and event["workflow"] == CONTROLLER_WORKFLOW
                 and event["sender"]["login"] == owner and event["inputs"]["candidate_sha"] == candidate
                 and type(repo["id"]) is int and repo["id"] == int(CONTROLLER_ID)
                 and repo["full_name"] == CONTROLLER_REPOSITORY and repo["private"] is True)
    except (OSError, KeyError, TypeError, ValueError):
        # Never forward the controller payload, its fields or credentials to a job log.
        valid = False
    if not valid:
        raise ValueError("Invalid private reference dispatch")
    # Resolve the public copy itself, without inheriting Git overrides or credentials.
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=10,
                              env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1"})

    result = git("rev-parse", "--show-toplevel", "HEAD")
    if (result.returncode or result.stdout.splitlines() != [str(root.resolve()), candidate]
            or git("diff", "--quiet", "--no-ext-diff", "HEAD", "--").returncode):
        raise ValueError("Private runner checkout differs from the verified public commit")


def collect(root, folder, candidate, runner, image, *, controller_sha=None, approved_host_cpu=None):
    """Run after the separate trusted job has finished its uncalibrated paired evaluation."""
    validate_commit_sha(candidate, "reference candidate")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    expected = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                "RUNNER_ENVIRONMENT": "self-hosted", "RUNNER_NAME": runner, "RUNNER_OS": "Linux",
                "ImageVersion": image, "LOOTPROXY_CACHE_MODE": "disabled"}
    if controller_sha is None:
        expected.update(GITHUB_REPOSITORY_ID=REPOSITORY_ID, GITHUB_REF_PROTECTED="true",
                        GITHUB_SHA=candidate, GITHUB_WORKFLOW_REF=f"{repository}/{WORKFLOW}")
    else:
        verify_private_dispatch(root, candidate, controller_sha)
        if approved_host_cpu is not None:
            expected["LOOTPROXY_HOST_CPU_MODEL"] = approved_host_cpu
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise ValueError("Wrong reference workflow, machine or cache mode")
    run, attempt = (os.environ.get(key, "") for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in (run, attempt)):
        raise ValueError("Invalid reference run or attempt")
    if (folder / "certificate.json").exists():
        raise ValueError("Certification output cannot be used for reference collection")
    verify_manifest(root, candidate)
    machine, ref = replay_reference(folder, candidate, int(run), int(attempt), repository, runner, image,
                                    controller_sha=controller_sha, approved_host_cpu=approved_host_cpu)
    if controller_sha is not None and machine["runner_arch"] != os.environ.get("RUNNER_ARCH"):
        raise ValueError("Private runner architecture differs from the measured machine")
    if ref["build_manifest_sha256"] != sha256(root / "ci-artifact/manifest.json"):
        raise ValueError("Reference build manifest does not match the paired evidence")
    path = folder / RECEIPT
    with path.open("xb") as stream:
        stream.write(receipt_bytes(machine, ref))
    return sha256(path)


def build_budget(sources, runner, image, candidate=None, *, controller_sha=None, approved_host_cpu=None):
    """Require a separately reviewed digest for each extracted reference archive."""
    if candidate is not None:
        validate_commit_sha(candidate, "candidate")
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
                                         source["run_attempt"], source["repository"], runner, image,
                                         controller_sha=controller_sha, approved_host_cpu=approved_host_cpu)
        require_same(stored, {"schema": 1, "identity": observed, "reference": ref}, "Replayed reference")
        if machine is not None:
            require_same(observed, machine, "Reference runner or workload")
        machine = observed
        references.append({**ref, "reference_sha256": digest})
    if len(references) < 2:
        raise ValueError("At least two independent reference runs are required")
    references.sort(key=lambda ref: ref["run_id"])
    budget = {"schema": 1, "runner_name": runner, "profiles": [{"identity": machine, "references": references}]}
    validate_budget(budget, runner, image, candidate, controller_sha=controller_sha,
                    approved_host_cpu=approved_host_cpu)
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
        command.add_argument("--controller-sha", help="Reviewed private workflow SHA for reference collection or replay")
        command.add_argument("--approved-host-cpu", help="Owner-attested host model for ARM guests reporting '-'")
        command.add_argument("--candidate", required=command is capture)
    args = parser.parse_args()
    if args.command == "collect":
        digest = collect(args.root, args.evidence, args.candidate, args.approved_runner, args.approved_image,
                         controller_sha=args.controller_sha, approved_host_cpu=args.approved_host_cpu)
        print(f"reference_sha256={digest}")
    else:
        sources = [(Path(folder), digest) for folder, digest in args.reference]
        budget = build_budget(sources, args.approved_runner, args.approved_image, args.candidate,
                              controller_sha=args.controller_sha, approved_host_cpu=args.approved_host_cpu)
        print("Recomputed limits", json.dumps(limits(budget["profiles"][0]), sort_keys=True), file=sys.stderr)
        sys.stdout.buffer.write(encoded(budget))


if __name__ == "__main__":
    main()
