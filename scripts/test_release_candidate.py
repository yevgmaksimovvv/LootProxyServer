import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from ci_artifact import create_manifest, expected_artifacts, PINNED_UPSTREAM_REVISION
from release_candidate import api, main, tag_target


class ReleaseIdentityTests(unittest.TestCase):
    def test_existing_lightweight_tag(self):
        with patch("release_candidate.api", return_value={"object": {"type": "commit", "sha": "a"*40}}):
            self.assertEqual(tag_target("owner/repo", "v1"), "a"*40)

    def test_annotated_tag_and_missing_tag(self):
        with patch("release_candidate.api", side_effect=[{"object": {"type": "tag", "sha": "b"*40}},
                                                      {"object": {"type": "commit", "sha": "a"*40}}]):
            self.assertEqual(tag_target("owner/repo", "v1"), "a"*40)
        with patch("release_candidate.api", return_value=None):
            self.assertIsNone(tag_target("owner/repo", "v1"))

    def test_permission_and_transport_errors_are_not_missing_tags(self):
        for error in ("gh: Not Found (HTTP 404)", "gh: Forbidden (HTTP 403)", "connection timed out"):
            with patch("release_candidate.subprocess.run", return_value=Mock(returncode=1, stderr=error)):
                if "404" in error:
                    self.assertIsNone(api("owner/repo", "git/ref/tags/v1"))
                else:
                    with self.assertRaises(RuntimeError):
                        api("owner/repo", "git/ref/tags/v1")


    def test_malformed_success_or_misleading_error_is_not_a_404(self):
        for result in (Mock(returncode=0, stdout="null"), Mock(returncode=0, stdout="[]"),
                       Mock(returncode=1, stderr="gh: nested (HTTP 404) (HTTP 500)")):
            with patch("release_candidate.subprocess.run", return_value=result), self.assertRaises(RuntimeError):
                api("owner/repo", "git/ref/tags/v1")


class PublicationTests(unittest.TestCase):
    candidate = "a" * 40
    version = "1.2.3-rc.4"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        self.prepare(self.version)
        self.head = self.candidate
        self.tag = self.release = None
        self.api = self.enterContext(patch("release_candidate.api", side_effect=self.github))
        self.run = self.enterContext(patch("release_candidate.subprocess.run", side_effect=self.create))
        self.verify = self.enterContext(patch("performance_certification.verify_certificate"))
        self.record = self.enterContext(patch("release_candidate.record"))

    def prepare(self, version):
        self.version = version
        Path("native").mkdir(exist_ok=True)
        Path("native/gradle.properties").write_text(f"releaseVersion={version}\n")
        Path("CHANGELOG.md").write_text(f"## {version}\n\n- Current change\n\n## Older\n- Old change\n")
        for path in expected_artifacts(self.root):
            file = Path(path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(path)
        create_manifest(self.root, self.candidate, PINNED_UPSTREAM_REVISION)

    def github(self, repo, path):
        self.assertEqual(repo, "owner/repo")
        if path == "git/ref/heads/main":
            return {"object": {"type": "commit", "sha": self.head}}
        if path == f"git/ref/tags/v{self.version}":
            return None if self.tag is None else {"object": {"type": "commit", "sha": self.tag}}
        if path == f"releases/tags/v{self.version}":
            return self.release
        self.fail(path)

    def create(self, command, check):
        self.assertTrue(check)
        if command[1] == "api":
            self.assertEqual(command, ["gh", "api", "--method", "POST", "repos/owner/repo/git/refs",
                                       "-f", "ref=refs/tags/v" + self.version, "-f",
                                       "sha=" + self.candidate, "--silent"])
            self.assertIsNone(self.tag)
            self.tag = self.candidate
            return
        self.assertEqual(self.tag, self.candidate)
        self.assertIn("--verify-tag", command)
        self.assertEqual(command[:4], ["gh", "release", "create", "v" + self.version])
        self.assertEqual(command[command.index("--target") + 1], self.candidate)
        self.tag = self.candidate
        self.release = {"draft": False, "tag_name": "v" + self.version, "prerelease": "--prerelease" in command}

    def invoke(self, mode="prerelease", publish=True, certificate=True):
        args = ["release_candidate.py", "--version", self.version, "--candidate", self.candidate,
                "--repo", "owner/repo", "--mode", mode, "--run-id", "123", "--approved-runner", "runner"]
        if publish:
            args += ["--publish"]
        if certificate:
            args += ["--certificate-dir", "certificate"]
        with patch("sys.argv", args):
            main()

    def test_default_preflight_never_uploads_or_needs_certificate(self):
        self.invoke(publish=False, certificate=False)
        self.verify.assert_not_called()
        self.run.assert_not_called()
        self.assertIn("available", self.record.call_args.args[0])

    def test_new_release_without_certificate_fails_before_publication(self):
        with self.assertRaisesRegex(RuntimeError, "requires exact controlled performance certification"):
            self.invoke(certificate=False)
        self.run.assert_not_called()

    def test_existing_version_is_not_republished(self):
        self.tag = self.candidate
        self.release = {"tag_name": "v" + self.version, "draft": False, "prerelease": True}
        self.invoke()
        self.assertIn("Already published", self.record.call_args.args[0])
        self.run.assert_not_called()

    def test_conflicts_and_incomplete_releases(self):
        existing = {"tag_name": "v" + self.version, "draft": False, "prerelease": True}
        for self.tag, self.release in (("b"*40, existing), (self.candidate, None), (None, existing),
                                      (self.candidate, dict(existing, draft=True)),
                                      (self.candidate, dict(existing, prerelease=False))):
            with self.subTest(tag=self.tag, release=self.release), self.assertRaisesRegex(RuntimeError, "conflict"):
                self.invoke()
            self.run.assert_not_called()

    def test_moved_main_or_new_tag_during_verification(self):
        for attr in ("head", "tag"):
            self.head, self.tag = self.candidate, None
            self.verify.side_effect = lambda *args: setattr(self, attr, "b" * 40)
            with self.subTest(attr=attr), self.assertRaises(RuntimeError):
                self.invoke()
            self.run.assert_not_called()

    def test_api_error_bad_certificate_or_extra_asset(self):
        self.api.side_effect = RuntimeError("GitHub API failed")
        with self.assertRaisesRegex(RuntimeError, "GitHub API failed"):
            self.invoke()
        self.api.side_effect = self.github
        self.verify.side_effect = RuntimeError("invalid certificate")
        with self.assertRaisesRegex(RuntimeError, "invalid certificate"):
            self.invoke()
        self.verify.side_effect = None
        Path("dist/extra").touch()
        with self.assertRaisesRegex(RuntimeError, "unverified"):
            self.invoke()
        self.run.assert_not_called()

    def test_version_and_changelog_must_match_before_build(self):
        Path("CHANGELOG.md").write_text("## Unreleased\nChanges\n")
        with self.assertRaisesRegex(RuntimeError, "changelog"):
            self.invoke(publish=False)
        Path("native/gradle.properties").write_text("releaseVersion=1.2.3-rc.3\n")
        with self.assertRaisesRegex(RuntimeError, "identity"):
            self.invoke(publish=False)
        self.run.assert_not_called()

    def test_racing_tag_creation_cannot_publish(self):
        def conflict(command, check):
            self.assertEqual(command[1], "api")
            self.tag = "b" * 40
            raise subprocess.CalledProcessError(1, command)

        self.run.side_effect = conflict
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertIsNone(self.release)
        self.run.assert_called_once()

    def test_remote_changes_after_reservation_block_release(self):
        for attr in ("tag", "head"):
            self.head, self.tag = self.candidate, None
            self.run.reset_mock()
            def changed(command, check):
                self.create(command, check)
                setattr(self, attr, "b" * 40)
            self.run.side_effect = changed
            with self.subTest(attr=attr), self.assertRaises(RuntimeError):
                self.invoke()
            self.assertIsNone(self.release)
            self.run.assert_called_once()

    def test_post_creation_check_cannot_report_success_for_wrong_tag(self):
        def changed_tag(command, check):
            self.create(command, check)
            if command[1] == "release":
                self.tag = "b" * 40

        self.run.side_effect = changed_tag
        with self.assertRaisesRegex(RuntimeError, "conflict"):
            self.invoke()
        self.assertIn("failed", self.record.call_args.args[0])
        self.assertEqual(self.run.call_count, 2)

    def test_fresh_rc_notes_and_certificate(self):
        self.invoke()
        self.verify.assert_called_once_with(self.root, Path("certificate"),
                                            Path("docs/performance-certification-budget.json"),
                                            self.candidate, "123", "runner")
        self.assertEqual(self.run.call_count, 2)
        command = self.run.call_args.args[0]
        self.assertIn("--prerelease", command)
        self.assertIn("--latest=false", command)
        notes = command[command.index("--notes") + 1]
        for fragment in ("Server", "Client", "Rollback", "SHA256SUMS", "Current change",
                         "release-manifest.json", "Architectury-MIT.txt", "docs/distribution.md",
                         f"owner/repo/blob/v{self.version}/README.md#installation",
                         f"LootProxyNative-{self.version}.jar", "AdvancedCoreInfo", "Fabric API"):
            self.assertIn(fragment, notes)
        self.assertNotIn("Old change", notes)
        self.assertIn("Published", self.record.call_args.args[0])

    def test_stable_requires_explicit_intent_and_stable_version(self):
        with self.assertRaisesRegex(RuntimeError, "mode"):
            self.invoke(mode="stable")
        for asset in Path("dist").iterdir():
            asset.unlink()
        self.prepare("1.2.3")
        with self.assertRaisesRegex(RuntimeError, "mode"):
            self.invoke()
        self.run.assert_not_called()
        self.invoke(mode="stable")
        command = self.run.call_args.args[0]
        self.assertNotIn("--prerelease", command)
        self.assertIn("--latest", command)


if __name__ == "__main__":
    unittest.main()
