"""Tests for the shared CI artifact manifest."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from ci_artifact import (
    PINNED_UPSTREAM_REVISION,
    create_manifest,
    expected_artifacts,
    verify_manifest,
)


class BuildArtifactManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temporary_directory.name)
        properties = self.root / "native" / "gradle.properties"
        properties.parent.mkdir(parents=True)
        properties.write_text("releaseVersion=0.2.0-rc.2\n", encoding="utf-8")
        for relative_path in expected_artifacts(self.root):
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
        self.assertEqual(set(manifest["artifacts"]), set(expected_artifacts(self.root)))
        self.assertEqual(manifest["candidate_sha"], candidate_sha)

    def test_verification_rejects_modified_artifact(self) -> None:
        candidate_sha = "b" * 40
        create_manifest(self.root, candidate_sha, PINNED_UPSTREAM_REVISION)
        target = self.root / expected_artifacts(self.root)[0]
        target.write_bytes(b"modified")

        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            verify_manifest(self.root, candidate_sha)

    def test_verification_rejects_different_candidate_sha(self) -> None:
        create_manifest(self.root, "c" * 40, PINNED_UPSTREAM_REVISION)

        with self.assertRaisesRegex(RuntimeError, "Artifact SHA mismatch"):
            verify_manifest(self.root, "d" * 40)

    def test_creation_rejects_unpinned_upstream_revision(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Unexpected upstream revision"):
            create_manifest(self.root, "e" * 40, "f" * 40)


if __name__ == "__main__":
    unittest.main()
