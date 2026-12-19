"""Validate the public prerequisite run and record a non-publishing handoff."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import Request, urlopen

from ci_artifact import sha256, validate_commit_sha, verify_manifest
from ci_runtime import MANIFEST as RUNTIME_MANIFEST, verify as verify_runtime
from performance_budget import PUBLIC_REPOSITORY, REPOSITORY_ID, encoded, private_preflight
from performance_private import (BUDGET, BUILD_MANIFEST, MAIN, OWNER, PUBLIC_WORKFLOW, ordinary_file,
                                 read_pinned_json, require_digest, verify_checkout)
from performance_replay import read_json, require_same

REFERENCE_CONTROLLER = "c7dfb5e3d57e6cbefc69d81102891bf6a6efb76b"
RUNNER = "lps-reference-x64"
IMAGE = "lps-noble-arm-server-rosetta-988fa609-v3"
HOST_CPU = "Apple M4"
MAIN_API = f"https://api.github.com/repos/{PUBLIC_REPOSITORY}/branches/main"
BUILD_ARTIFACT = "LootProxyServer-build"
HANDOFF_FILE = "private-handoff.json"
REQUIRED_JOBS = {"preflight", "build", "prepare-runtime", "integration-happy-path",
                 "integration-failure-recovery", "operational"}


def require_public_dispatch(candidate, budget_sha, env):
    validate_commit_sha(candidate, "public handoff candidate")
    if not isinstance(budget_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", budget_sha):
        raise ValueError("An independently reviewed private budget digest is required")
    expected = {"GITHUB_REPOSITORY": PUBLIC_REPOSITORY, "GITHUB_REPOSITORY_ID": REPOSITORY_ID,
                "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": MAIN, "GITHUB_REF_PROTECTED": "true",
                "GITHUB_ACTOR": OWNER, "GITHUB_TRIGGERING_ACTOR": OWNER, "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_SHA": candidate, "GITHUB_WORKFLOW_SHA": candidate,
                "GITHUB_WORKFLOW_REF": f"{PUBLIC_REPOSITORY}/{PUBLIC_WORKFLOW}@{MAIN}"}
    if any(env.get(key) != value for key, value in expected.items()):
        raise ValueError("Private handoff requires the owner's first dispatch on protected public main")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", env.get("GITHUB_RUN_ID", "")):
        raise ValueError("Invalid public handoff run ID")
    path = Path(env.get("GITHUB_EVENT_PATH", ""))
    try:
        if not path.is_absolute() or ordinary_file(path).stat().st_size > 1_048_576:
            raise ValueError("Invalid public dispatch event file")
        event = read_json(path)
        repo, inputs = event["repository"], event["inputs"]
        publishing = inputs.get("publish", False)
        private = inputs["private_preflight"]
        allowed = (event["sender"]["login"] == OWNER and event["ref"] in (MAIN, "main")
                   and event["workflow"] in (PUBLIC_WORKFLOW, Path(PUBLIC_WORKFLOW).name)
                   and type(repo["id"]) is int and repo["id"] == int(REPOSITORY_ID)
                   and repo["full_name"] == PUBLIC_REPOSITORY and repo["private"] is False
                   and inputs["candidate_sha"] == candidate and inputs["private_budget_sha256"] == budget_sha
                   and (private is True or private == "true") and (publishing is False or publishing == "false"))
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        allowed = False
    if not allowed:
        raise ValueError("Invalid public private-preflight dispatch or publication intent")


def require_current_main(candidate):
    request = Request(MAIN_API, headers={"Accept": "application/vnd.github+json",
                                         "User-Agent": "LootProxyServer-private-handoff"})
    with urlopen(request, timeout=15) as result:
        if result.geturl() != MAIN_API:
            raise ValueError("Unexpected protected main endpoint")
        raw = result.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("Oversize public main response")
    branch = json.loads(raw)
    if branch["name"] != "main" or branch["protected"] is not True or branch["commit"]["sha"] != candidate:
        raise ValueError("Candidate is no longer the current protected public main commit")


def preflight(root, candidate, budget_sha, env):
    require_public_dispatch(candidate, budget_sha, env)
    require_current_main(candidate)
    verify_checkout(root, candidate)
    budget = read_pinned_json(root / BUDGET, budget_sha, "private budget")
    private_preflight(budget, runner=RUNNER, image=IMAGE, candidate=candidate,
                      reference_controller=REFERENCE_CONTROLLER, host_cpu=HOST_CPU)


def require_prerequisites(needs, candidate):
    if not isinstance(needs, dict) or set(needs) != REQUIRED_JOBS:
        raise ValueError("Missing or unexpected public prerequisite job")
    if any(row.get("result") != "success" for row in needs.values()):
        raise ValueError("Public prerequisite jobs must all succeed")
    outputs = needs["build"]["outputs"]
    if outputs.get("candidate_sha") != candidate or outputs.get("artifact_name") != BUILD_ARTIFACT:
        raise ValueError("Public build outputs differ from the approved candidate")


def verified_manifest_digest(root, path, candidate, verifier):
    path = root / path
    digest = sha256(ordinary_file(path))
    manifest = read_pinned_json(path, digest, path.parent.name)
    require_same(verifier(root, candidate), manifest, "Downloaded public manifest")
    require_digest(path, digest, path.parent.name)
    return digest, manifest


def ready(root, candidate, budget_sha, env):
    preflight(root, candidate, budget_sha, env)
    require_prerequisites(json.loads(env.get("HANDOFF_NEEDS", "null")), candidate)
    build_digest, _ = verified_manifest_digest(root, BUILD_MANIFEST, candidate, verify_manifest)
    runtime_digest, runtime = verified_manifest_digest(root, RUNTIME_MANIFEST, candidate, verify_runtime)
    if runtime.get("platform") != "Linux" or runtime.get("architecture") != "x86_64":
        raise ValueError("Expected the verified public hosted runtime")
    return {"schema": 1, "kind": "private-performance-handoff", "status": "ready",
            "publish": False, "private_preflight": True,
            "source": {"repository": PUBLIC_REPOSITORY, "repository_id": REPOSITORY_ID, "ref": MAIN,
                       "sha": candidate},
            "public_build": {"workflow": PUBLIC_WORKFLOW, "workflow_sha": candidate,
                             "run_id": env["GITHUB_RUN_ID"], "run_attempt": env["GITHUB_RUN_ATTEMPT"]},
            "budget_sha256": budget_sha, "build_manifest_sha256": build_digest,
            "runtime_manifest_sha256": runtime_digest,
            "runner": {"name": RUNNER, "image": IMAGE, "host_cpu": HOST_CPU},
            "reference_controller_sha": REFERENCE_CONTROLLER}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "ready"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--budget-sha256", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if (args.output is not None) != (args.command == "ready"):
        parser.error("--output is required for ready and unavailable for preflight")
    try:
        root = args.root.absolute()
        if args.command == "preflight":
            preflight(root, args.candidate, args.budget_sha256, os.environ)
            print("Owner dispatch and reviewed private budget verified for preflight")
        else:
            receipt = ready(root, args.candidate, args.budget_sha256, os.environ)
            path = args.output.absolute()
            if path.name != HANDOFF_FILE or path.parent.resolve() != path.parent:
                raise ValueError("Invalid private handoff output path")
            with path.open("xb") as stream:
                stream.write(encoded(receipt))
            print(f"private_handoff_sha256={sha256(path)}")
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Public private handoff rejected: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
