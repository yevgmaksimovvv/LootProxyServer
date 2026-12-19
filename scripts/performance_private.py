"""Preflight, record and replay a private paired dry run. This CLI has no publication mode."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

import performance_budget
from ci_artifact import expected_artifacts, sha256, validate_commit_sha, verify_manifest
from ci_runtime import MANIFEST as RUNTIME_MANIFEST, paper_entry, transfer_license
from performance_budget import CONTROLLER_ID, CONTROLLER_REPOSITORY, PUBLIC_REPOSITORY, REPOSITORY_ID
from performance_evaluator import gate_pair
from performance_replay import PAIRED_FILES, evidence_paths, read_json, replay_evaluation, require_same
from runtime_inputs import load_dependencies, verify_file

BUDGET = Path("docs/performance-certification-budget.json")
BUILD_MANIFEST = Path("ci-artifact/manifest.json")
DRY_RUN = "dry-run.json"
WORKFLOW = ".github/workflows/dry-run.yml"
PUBLIC_WORKFLOW = ".github/workflows/performance-certification.yml"
MAIN = "refs/heads/main"
GUEST_PLATFORM = "Linux"
GUEST_ARCH = "aarch64"
RUNNER_ARCH = "ARM64"
OWNER = PUBLIC_REPOSITORY.split("/", 1)[0]


@dataclass(frozen=True)
class Pins:
    candidate: str
    build_run_id: str
    build_run_attempt: str
    run_id: str
    run_attempt: str
    workflow_sha: str
    reference_controller: str
    approved_runner: str
    approved_image: str
    approved_host_cpu: str
    budget_sha256: str
    build_manifest_sha256: str
    runtime_manifest_sha256: str

    def __post_init__(self):
        for label, value in (("public source", self.candidate), ("private workflow", self.workflow_sha),
                             ("reference controller", self.reference_controller)):
            validate_commit_sha(value, label)
        if self.candidate in (self.workflow_sha, self.reference_controller):
            raise ValueError("The public source must have its own commit identity")
        for label, value in (("public build run", self.build_run_id), ("public build attempt", self.build_run_attempt),
                             ("private dry run", self.run_id), ("private dry run attempt", self.run_attempt)):
            if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
                raise ValueError(f"Invalid {label}")
        if self.run_attempt != "1":
            raise ValueError("The private dry run requires its first attempt")
        for label, value in (("budget", self.budget_sha256), ("build manifest", self.build_manifest_sha256),
                             ("guest runtime manifest", self.runtime_manifest_sha256)):
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ValueError(f"Invalid reviewed digest for {label}")

    def budget_context(self):
        return {"runner": self.approved_runner, "image": self.approved_image, "candidate": self.candidate,
                "reference_controller": self.reference_controller, "host_cpu": self.approved_host_cpu}


def ordinary_file(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"Missing or redirected file: {path.name}")
    return path


def require_digest(path, expected, label):
    if sha256(ordinary_file(path)) != expected:
        raise ValueError(f"Reviewed {label} digest differs")


def read_pinned_json(path, expected, label):
    raw = ordinary_file(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Reviewed {label} digest differs")

    def unique_fields(items):
        value = dict(items)
        if len(value) != len(items):
            raise ValueError(f"Duplicate JSON fields in {label}")
        return value

    def invalid_constant(_):
        raise ValueError(f"Invalid JSON constant in {label}")

    return json.loads(raw, object_pairs_hook=unique_fields, parse_constant=invalid_constant)


def verify_checkout(root, candidate):
    def git(*args):
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=root,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=15,
                                env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C",
                                     "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
                                     "GIT_OPTIONAL_LOCKS": "0"})
        if result.returncode:
            raise ValueError("Public source Git check failed")
        return result.stdout

    if root.resolve() != root or git("rev-parse", "--show-toplevel", "HEAD").splitlines() != [str(root), candidate]:
        raise ValueError("Public source checkout differs from the reviewed commit")
    git("diff", "--quiet", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "HEAD", "--")
    if any(not entry[0].isupper() or entry[0] == "S" for entry in git("ls-files", "-v", "-z").split("\0") if entry):
        raise ValueError("Public source index hides tracked paths")
    git("ls-files", "--error-unmatch", "--", str(BUDGET))
    allowed = {str(BUILD_MANIFEST), "ci-artifact/agent-dependencies.txt"}
    if set(git("ls-files", "--others", "--exclude-standard", "-z").split("\0")) - allowed - {""}:
        raise ValueError("Public source checkout contains unexpected untracked files")


def verify_dispatch(pins):
    expected = {"GITHUB_REPOSITORY": CONTROLLER_REPOSITORY, "GITHUB_REPOSITORY_ID": CONTROLLER_ID,
                "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": MAIN,
                "GITHUB_ACTOR": OWNER, "GITHUB_TRIGGERING_ACTOR": OWNER,
                "GITHUB_SHA": pins.workflow_sha, "GITHUB_WORKFLOW_SHA": pins.workflow_sha,
                "GITHUB_WORKFLOW_REF": f"{CONTROLLER_REPOSITORY}/{WORKFLOW}@{MAIN}",
                "GITHUB_RUN_ID": pins.run_id, "GITHUB_RUN_ATTEMPT": pins.run_attempt,
                "RUNNER_NAME": pins.approved_runner, "RUNNER_ENVIRONMENT": "self-hosted",
                "RUNNER_OS": GUEST_PLATFORM, "RUNNER_ARCH": RUNNER_ARCH, "ImageVersion": pins.approved_image,
                "LOOTPROXY_CONTROLLER_SHA": pins.workflow_sha, "LOOTPROXY_REVIEWED_SHA": pins.candidate,
                "LOOTPROXY_VERIFIED_PUBLIC_REPOSITORY_ID": REPOSITORY_ID,
                "LOOTPROXY_VERIFIED_PUBLIC_SHA": pins.candidate,
                "LOOTPROXY_VERIFIED_BUILD_RUN_ID": pins.build_run_id,
                "LOOTPROXY_VERIFIED_BUILD_RUN_ATTEMPT": pins.build_run_attempt,
                "LOOTPROXY_BUILD_MANIFEST_SHA256": pins.build_manifest_sha256,
                "LOOTPROXY_RUNTIME_MANIFEST_SHA256": pins.runtime_manifest_sha256,
                "LOOTPROXY_HOST_CPU_MODEL": pins.approved_host_cpu,
                "LOOTPROXY_CANDIDATE_SHA": pins.candidate, "LOOTPROXY_CACHE_MODE": "disabled",
                "LOOTPROXY_RUNTIME_REQUIRED": "1"}
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise ValueError("Private dry-run workflow, runner or guest pin differs")
    path = Path(os.environ.get("GITHUB_EVENT_PATH", ""))
    if not path.is_absolute():
        raise ValueError("Missing private dry-run dispatch event")
    try:
        if ordinary_file(path).stat().st_size > 1_048_576:
            raise ValueError("Oversize private dispatch")
        event = read_json(path)
        repository, inputs = event["repository"], event["inputs"]
        publish = inputs.get("publish", False)
        allowed = (event["ref"] in (MAIN, "main") and event["workflow"] in (WORKFLOW, Path(WORKFLOW).name)
                   and event["sender"]["login"] == OWNER and inputs["candidate_sha"] == pins.candidate
                   and inputs["build_run_id"] == pins.build_run_id
                   and inputs["build_run_attempt"] == pins.build_run_attempt
                   and inputs["approved_host_cpu"] == pins.approved_host_cpu
                   and (publish is False or publish == "false")
                   and type(repository["id"]) is int and repository["id"] == int(CONTROLLER_ID)
                   and repository["full_name"] == CONTROLLER_REPOSITORY and repository["private"] is True)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        allowed = False
    if not allowed:
        raise ValueError("Invalid private owner dry-run dispatch")
    if (platform.system(), platform.machine()) != (GUEST_PLATFORM, GUEST_ARCH):
        raise ValueError("Dry-run creation requires the admitted Linux aarch64 guest")


def verify_runtime(root, pins, *, live):
    path = root / RUNTIME_MANIFEST
    manifest = read_pinned_json(path, pins.runtime_manifest_sha256, "guest runtime manifest")
    dependencies = load_dependencies()
    require_same({key: value for key, value in manifest.items() if key != "dependencies"},
                 {"schema": 1, "candidate_sha": pins.candidate,
                  "upstream_revision": dependencies["build"]["upstream_revision"],
                  "platform": GUEST_PLATFORM, "architecture": GUEST_ARCH}, "Guest runtime identity")
    entries = manifest["dependencies"]
    if set(entries) != {"paper", *dependencies["mods"]}:
        raise ValueError("Guest runtime dependency inventory differs")
    require_same(entries["paper"], paper_entry(dependencies), "Guest Paper pin")
    expected = {path.name}
    for name, pin in dependencies["mods"].items():
        entry = entries[name]
        for key in ("filename", "url", "algorithm", "digest", "license_source"):
            if entry.get(key) != pin[key]:
                raise ValueError(f"Guest runtime dependency pin differs: {name}/{key}")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid guest runtime SHA-256: {name}")
        artifact = entry.get("mode") == "artifact"
        if artifact:
            expected.add(pin["filename"])
            if not entry.get("license_notice"):
                raise ValueError(f"Missing guest runtime license evidence: {name}")
        elif entry.get("mode") != "direct-official" or not entry.get("reason"):
            raise ValueError(f"Invalid guest runtime acquisition mode: {name}")
        if live:
            jar = ordinary_file((path.parent if artifact else root / ".ci-runtime") / pin["filename"])
            verify_file(jar, pin["algorithm"], pin["digest"])
            require_digest(jar, digest, f"guest runtime dependency {name}")
            if artifact and transfer_license(jar) != entry["license_notice"]:
                raise ValueError(f"Invalid guest runtime license evidence: {name}")
    if live:
        if {entry.name for entry in path.parent.iterdir()} != expected:
            raise ValueError("Guest runtime filesystem inventory differs")
        paper = dependencies["paper"]
        require_digest(root / ".ci-runtime" / f"paper-{paper['minecraft']}-{paper['build']}.jar",
                       paper["sha256"], "guest Paper JAR")


def preflight(root, pins, *, live=False):
    verify_checkout(root, pins.candidate)
    budget = read_pinned_json(root / BUDGET, pins.budget_sha256, "private budget")
    performance_budget.private_preflight(budget, **pins.budget_context())
    pinned_build = read_pinned_json(root / BUILD_MANIFEST, pins.build_manifest_sha256, "public build manifest")
    ordinary_file(root / "native/gradle.properties")
    for relative in expected_artifacts(root):
        ordinary_file(root / relative)
    build = verify_manifest(root, pins.candidate)
    require_same(build, pinned_build, "Verified public build manifest")
    verify_runtime(root, pins, live=live)
    return budget, build


def receipt_data(root, folder, pins, *, live):
    budget, build = preflight(root, pins, live=live)
    if folder.resolve() != folder:
        raise ValueError("Redirected private evidence directory")
    paths = evidence_paths(folder)
    checksums = {name: sha256(path) for name, path in paths.items()}
    series = tuple(name for name in PAIRED_FILES if name.endswith(".tsv"))
    if any(all(checksums[name] == reference["evidence_sha256"][name] for name in series)
           for reference in budget["profiles"][0]["references"]):
        raise ValueError("Private dry run repeats a historical reference's raw measurements")
    environment = read_json(paths["environment.json"])
    expected = {"candidate": pins.candidate, "checkout": pins.candidate, "upstream": build["upstream_revision"],
                "build_manifest_sha256": pins.build_manifest_sha256, "run_id": pins.run_id,
                "run_attempt": pins.run_attempt, "runner_name": pins.approved_runner,
                "runner_image": pins.approved_image, "runner_environment": "self-hosted", "runner_arch": RUNNER_ARCH}
    if any(environment.get(key) != value for key, value in expected.items()):
        raise ValueError("Paired environment differs from the approved run, build or runner")
    raw = replay_evaluation(folder, pins.candidate)
    if not gate_pair(raw) or raw["statistical"]["status"] != "uncalibrated":
        raise ValueError("Private evidence must first pass uncalibrated operational replay")
    require_same(read_json(paths["evaluation.json"]), raw, "Stored uncalibrated evaluation")
    result = performance_budget.apply_private_budget(raw, environment, budget, **pins.budget_context())
    if not gate_pair(result, require_calibrated=True):
        raise ValueError("Private replay requires both operational PASS and calibrated PASS")
    return {"schema": 1, "kind": "private-performance-dry-run", "publish": False,
            "source": {"repository": PUBLIC_REPOSITORY, "repository_id": REPOSITORY_ID, "ref": MAIN,
                       "sha": pins.candidate},
            "public_build": {"workflow": PUBLIC_WORKFLOW, "run_id": pins.build_run_id,
                             "run_attempt": pins.build_run_attempt,
                             "run_url": f"https://github.com/{PUBLIC_REPOSITORY}/actions/runs/{pins.build_run_id}/attempts/{pins.build_run_attempt}"},
            "private_run": {"repository": CONTROLLER_REPOSITORY, "repository_id": CONTROLLER_ID,
                            "workflow": WORKFLOW, "workflow_sha": pins.workflow_sha,
                            "run_id": pins.run_id, "run_attempt": pins.run_attempt,
                            "run_url": f"https://github.com/{CONTROLLER_REPOSITORY}/actions/runs/{pins.run_id}/attempts/{pins.run_attempt}"},
            "reference_controller_sha": pins.reference_controller, "budget_sha256": pins.budget_sha256,
            "build_manifest_sha256": pins.build_manifest_sha256, "runtime_manifest_sha256": pins.runtime_manifest_sha256,
            "evidence_sha256": checksums,
            "evaluation": result}


def create(root, folder, pins):
    verify_dispatch(pins)
    if os.path.lexists(folder / "certificate.json") or os.path.lexists(folder / DRY_RUN):
        raise ValueError("Private dry run requires an unused receipt path and no certificate")
    receipt = receipt_data(root, folder, pins, live=True)
    with (folder / DRY_RUN).open("xb") as stream:
        stream.write(performance_budget.encoded(receipt))
    return receipt


def verify(root, folder, pins, *, reviewed_digest):
    path = ordinary_file(folder / DRY_RUN)
    if {entry.name for entry in folder.iterdir()} != {*PAIRED_FILES, DRY_RUN}:
        raise ValueError("Unexpected or missing private dry-run evidence file")
    if not isinstance(reviewed_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", reviewed_digest):
        raise ValueError("Missing or invalid trusted dry-run receipt digest")
    stored = read_pinned_json(path, reviewed_digest, "dry-run receipt")
    require_same(stored, receipt_data(root, folder, pins, live=False), "Stored private dry-run receipt")
    return stored


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "create", "verify"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--live", action="store_true", help="Preflight the admitted guest and installed runtime files")
    parser.add_argument("--dry-run-sha256", help="Trusted receipt digest from the private job log, required for verify")
    for field in Pins.__dataclass_fields__:
        parser.add_argument("--" + field.replace("_", "-"), required=True)
    args = parser.parse_args(argv)
    if args.live and args.command != "preflight":
        parser.error("--live is available only for preflight")
    if (args.dry_run_sha256 is not None) != (args.command == "verify"):
        parser.error("--dry-run-sha256 is required for verify and unavailable for other commands")
    try:
        pins = Pins(**{field: getattr(args, field) for field in Pins.__dataclass_fields__})
        root = args.root.absolute()
        folder = args.evidence.absolute() if args.evidence is not None else root / "performance-results"
        if args.command == "preflight":
            if args.live:
                verify_dispatch(pins)
            preflight(root, pins, live=args.live)
            print("Private dry-run source, reviewed budget and manifests verified")
        else:
            if args.command == "create":
                create(root, folder, pins)
            else:
                verify(root, folder, pins, reviewed_digest=args.dry_run_sha256)
            print(f"dry_run_sha256={sha256(folder / DRY_RUN)}")
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Private dry run rejected: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
