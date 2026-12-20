"""Tests for the shared CI artifact manifest."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import unittest

from ci_artifact import (
    PINNED_UPSTREAM_REVISION,
    create_manifest,
    release_version,
    verify_manifest,
)


EXPECTED_ARTIFACTS = (
    "native/build/libs/LootProxyNative-0.2.0-rc.2.jar",
    "native/agent/build/libs/LootProxyAccess-0.2.0-rc.2.jar",
    "native/build/smoke-fixture/LootProxySmokeFixture.jar",
    "upstream/aci/fabric/build/libs/AdvancedCoreInfo-fabric-26.3-1.7.0.jar",
    "upstream/ali/fabric/build/libs/AdvancedLootInfo-fabric-26.3-2.7.0.jar",
    "dist/LootProxyNative-0.2.0-rc.2.jar",
    "dist/LootProxyAccess-0.2.0-rc.2.jar",
    "dist/AdvancedCoreInfo-fabric-26.3-1.7.0.jar",
    "dist/AdvancedLootInfo-fabric-26.3-2.7.0.jar",
    "dist/SHA256SUMS",
    "dist/release-manifest.json",
    "dist/Architectury-MIT.txt",
    "ci-artifact/agent-dependencies.txt",
)


class BuildArtifactManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temporary_directory.name)
        properties = self.root / "native" / "gradle.properties"
        properties.parent.mkdir(parents=True)
        properties.write_text("releaseVersion=0.2.0-rc.2\n", encoding="utf-8")
        for relative_path in EXPECTED_ARTIFACTS:
            path = self.root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"artifact:{relative_path}".encode("utf-8"))

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_manifest_records_and_verifies_every_expected_file(self) -> None:
        candidate_sha = "a" * 40
        manifest_path = create_manifest(self.root, candidate_sha, PINNED_UPSTREAM_REVISION)

        self.assertTrue(manifest_path.is_file())
        manifest = verify_manifest(self.root, candidate_sha)
        self.assertEqual(set(manifest["artifacts"]), set(EXPECTED_ARTIFACTS))
        self.assertEqual(manifest["candidate_sha"], candidate_sha)

    def test_verification_rejects_modified_artifact(self) -> None:
        candidate_sha = "b" * 40
        create_manifest(self.root, candidate_sha, PINNED_UPSTREAM_REVISION)
        target = self.root / EXPECTED_ARTIFACTS[0]
        target.write_bytes(b"modified")

        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            verify_manifest(self.root, candidate_sha)

    def test_verification_rejects_different_candidate_sha(self) -> None:
        create_manifest(self.root, "c" * 40, PINNED_UPSTREAM_REVISION)

        with self.assertRaisesRegex(RuntimeError, "Artifact SHA mismatch"):
            verify_manifest(self.root, "d" * 40)

    def test_verification_rejects_missing_artifact(self) -> None:
        candidate_sha = "f" * 40
        create_manifest(self.root, candidate_sha, PINNED_UPSTREAM_REVISION)
        (self.root / EXPECTED_ARTIFACTS[0]).unlink()

        with self.assertRaisesRegex(RuntimeError, "Missing or invalid downloaded artifact"):
            verify_manifest(self.root, candidate_sha)

    def test_verification_rejects_jars_for_a_different_release_version(self) -> None:
        candidate_sha = "f" * 40
        create_manifest(self.root, candidate_sha, PINNED_UPSTREAM_REVISION)
        (self.root / "native/gradle.properties").write_text("releaseVersion=0.2.0\n", encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, r"file set mismatch.*LootProxyNative-0\.2\.0-rc\.2\.jar"):
            verify_manifest(self.root, candidate_sha)

    def test_release_version_cli_prints_stable_and_rc_versions(self) -> None:
        command = [sys.executable, str(pathlib.Path(__file__).with_name("release_version.py")),
                   "--root", str(self.root)]
        for version in ("0.2.0", "0.2.0-rc.3"):
            with self.subTest(version=version):
                (self.root / "native/gradle.properties").write_text(f"releaseVersion={version}\n", encoding="utf-8")
                result = subprocess.run(command, text=True, capture_output=True, check=True)
                self.assertEqual(result.stdout, f"{version}\n")
                self.assertEqual(result.stderr, "")

    def test_release_version_rejects_invalid_or_ambiguous_properties(self) -> None:
        for content in (
            "",
            "releaseVersion=\n",
            "releaseVersion=0.2.0\nreleaseVersion=0.2.0\n",
            "releaseVersion=0.2.0\n releaseVersion:1.2.3\n",
            "releaseVersion=v0.2.0\n",
            "releaseVersion=0.2.0-rc\n",
            "releaseVersion= 0.2.0\n",
            "releaseVersion=0.2.0 \n",
        ):
            with self.subTest(content=content):
                (self.root / "native/gradle.properties").write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "releaseVersion"):
                    release_version(self.root)

    def test_verification_rejects_non_object_manifest(self) -> None:
        manifest_path = self.root / "ci-artifact" / "manifest.json"
        manifest_path.write_text("[]", encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, "JSON object"):
            verify_manifest(self.root, "1" * 40)

    def test_creation_rejects_unpinned_upstream_revision(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Unexpected upstream revision"):
            create_manifest(self.root, "e" * 40, "f" * 40)


if __name__ == "__main__":
    unittest.main()
