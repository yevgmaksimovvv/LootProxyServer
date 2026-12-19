"""Create and verify the checksum manifest for the shared CI build artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
from typing import Any

PINNED_UPSTREAM_REVISION = json.loads(
    pathlib.Path(__file__).with_name("runtime-dependencies.json").read_text(encoding="utf-8")
)["build"]["upstream_revision"]


def release_version(root: pathlib.Path) -> str:
    properties = root / "native" / "gradle.properties"
    for line in properties.read_text(encoding="utf-8").splitlines():
        if line.startswith("releaseVersion="):
            version = line.partition("=")[2].strip()
            if version:
                return version
    raise RuntimeError(f"releaseVersion is missing from {properties}")


def expected_artifacts(root: pathlib.Path) -> tuple[str, ...]:
    version = release_version(root)
    return (
        f"native/build/libs/LootProxyNative-{version}.jar",
        f"native/agent/build/libs/LootProxyAccess-{version}.jar",
        "native/build/smoke-fixture/LootProxySmokeFixture.jar",
        "upstream/aci/fabric/build/libs/AdvancedCoreInfo-fabric-26.3-1.7.0.jar",
        "upstream/ali/fabric/build/libs/AdvancedLootInfo-fabric-26.3-2.7.0.jar",
        f"dist/LootProxyNative-{version}.jar",
        f"dist/LootProxyAccess-{version}.jar",
        "dist/AdvancedCoreInfo-fabric-26.3-1.7.0.jar",
        "dist/AdvancedLootInfo-fabric-26.3-2.7.0.jar",
        "dist/SHA256SUMS",
        "dist/release-manifest.json",
        "dist/Architectury-MIT.txt",
        "ci-artifact/agent-dependencies.txt",
    )


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_commit_sha(value: str, label: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise RuntimeError(f"{label} must be a full 40-character commit SHA")


def create_manifest(root: pathlib.Path, candidate_sha: str, upstream_revision: str) -> pathlib.Path:
    validate_commit_sha(candidate_sha, "candidate_sha")
    validate_commit_sha(upstream_revision, "upstream_revision")
    if upstream_revision != PINNED_UPSTREAM_REVISION:
        raise RuntimeError(
            f"Unexpected upstream revision: {upstream_revision}; expected {PINNED_UPSTREAM_REVISION}"
        )

    artifacts: dict[str, str] = {}
    for relative_path in expected_artifacts(root):
        path = root / relative_path
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or invalid build artifact: {relative_path}")
        artifacts[relative_path] = sha256(path)

    manifest = {
        "schema_version": 1,
        "candidate_sha": candidate_sha,
        "upstream_revision": upstream_revision,
        "artifacts": artifacts,
    }
    destination = root / "ci-artifact" / "manifest.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return destination


def verify_manifest(root: pathlib.Path, candidate_sha: str) -> dict[str, Any]:
    validate_commit_sha(candidate_sha, "candidate_sha")
    manifest_path = root / "ci-artifact" / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Cannot read build artifact manifest: {error}") from error

    if not isinstance(manifest, dict):
        raise RuntimeError("Build artifact manifest must be a JSON object")
    if manifest.get("schema_version") != 1:
        raise RuntimeError("Unsupported build artifact manifest schema")
    if manifest.get("candidate_sha") != candidate_sha:
        raise RuntimeError(
            f"Artifact SHA mismatch: expected {candidate_sha}, got {manifest.get('candidate_sha')}"
        )
    if manifest.get("upstream_revision") != PINNED_UPSTREAM_REVISION:
        raise RuntimeError(
            "Artifact uses an unexpected upstream revision: "
            f"{manifest.get('upstream_revision')}"
        )

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise RuntimeError("Artifact manifest has no checksum map")

    expected = set(expected_artifacts(root))
    if set(artifacts) != expected:
        missing = sorted(expected - set(artifacts))
        unexpected = sorted(set(artifacts) - expected)
        raise RuntimeError(f"Artifact manifest file set mismatch; missing={missing}, unexpected={unexpected}")

    for relative_path, expected_digest in artifacts.items():
        path = root / relative_path
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or invalid downloaded artifact: {relative_path}")
        if not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
            raise RuntimeError(f"Invalid SHA-256 entry for {relative_path}")
        actual_digest = sha256(path)
        if actual_digest != expected_digest:
            raise RuntimeError(
                f"SHA-256 mismatch for {relative_path}: expected {expected_digest}, got {actual_digest}"
            )

    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "verify"))
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parents[1])
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--upstream-sha", help="Pinned upstream revision; required for create.")
    args = parser.parse_args()
    root = args.root.resolve()

    try:
        if args.command == "create":
            if not args.upstream_sha:
                raise RuntimeError("--upstream-sha is required for create")
            manifest_path = create_manifest(root, args.candidate_sha, args.upstream_sha)
            print(f"Created {manifest_path.relative_to(root)}")
        else:
            manifest = verify_manifest(root, args.candidate_sha)
            print(
                f"Verified {len(manifest['artifacts'])} files for {manifest['candidate_sha']} "
                f"(upstream {manifest['upstream_revision']})"
            )
    except (OSError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
