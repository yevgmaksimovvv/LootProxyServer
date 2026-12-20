import hashlib
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from ci_artifact import create_manifest, expected_artifacts, PINNED_UPSTREAM_REVISION
from release_candidate import api, download_asset, main, tag_target


class ReleaseIdentityTests(unittest.TestCase):
    @patch.dict(os.environ, {"GH_HOST": "mirror.invalid"})
    def test_metadata_and_downloads_use_the_reviewed_host(self):
        with patch("release_candidate.subprocess.run", return_value=Mock(returncode=0, stdout="{}")) as run:
            api("owner/repo", "git/ref/heads/main")
            self.assertEqual(run.call_args.args[0][:4], ["gh", "api", "--hostname", "github.com"])
        with patch("release_candidate.subprocess.check_output", return_value=b"data") as command:
            download_asset("owner/repo", 123)
            self.assertEqual(command.call_args.args[0][:4], ["gh", "api", "--hostname", "github.com"])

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
        self.sleep = self.enterContext(patch("time.sleep"))
        self.head = self.candidate
        self.tag = self.release = None
        self.api = self.enterContext(patch("release_candidate.api", side_effect=self.github))
        self.run = self.enterContext(patch("release_candidate.subprocess.run", side_effect=self.create))
        self.verify = self.enterContext(patch("release_candidate.verify_authorization"))
        self.verify.return_value = self.receipt()
        self.record = self.enterContext(patch("release_candidate.record"))

    def receipt(self):
        ticks = {f"pair-{i}-{mode}": start + i for i in range(1, 4)
                 for mode, start in (("baseline", 510), ("enabled", 1200))}
        return {"build_manifest_sha256": self.manifest_digest,
                "evaluation": {"reload_check": {"target_ms": 1000, "worst_ticks_ms": ticks}}}

    def prepare(self, version):
        self.version = version
        Path("native").mkdir(exist_ok=True)
        Path("native/gradle.properties").write_text(f"releaseVersion={version}\n")
        Path("CHANGELOG.md").write_text(f"## {version}\n\n- Current change\n\n## Older\n- Old change\n")
        for path in expected_artifacts(self.root):
            file = Path(path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(path)
        self.make_metadata()
        manifest = create_manifest(self.root, self.candidate, PINNED_UPSTREAM_REVISION)
        self.manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()

    def make_metadata(self):
        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()

        dist = Path("dist")
        roles = {f"LootProxyNative-{self.version}.jar": "server-plugin",
                 f"LootProxyAccess-{self.version}.jar": "server-agent",
                 "AdvancedCoreInfo-fabric-26.3-1.7.0.jar": "client-aci",
                 "AdvancedLootInfo-fabric-26.3-2.7.0.jar": "client-ali"}
        manifest = {"schema": 1, "candidate_sha": self.candidate, "version": self.version,
                    "repository": "owner/repo", "upstream_revision": PINNED_UPSTREAM_REVISION,
                    "jars": [{"name": p.name, "role": roles[p.name], "sha256": digest(p)} for p in dist.glob("*.jar")]}
        (dist / "release-manifest.json").write_text(json.dumps(manifest))
        self.update_checksums()

    def update_checksums(self):
        files = sorted(Path("dist").iterdir())
        checksums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                            for p in files if p.name != "SHA256SUMS")
        Path("dist/SHA256SUMS").write_text(checksums)
        self.assets = [{"name": p.name, "state": "uploaded", "id": i,
                        "digest": "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()}
                       for i, p in enumerate(files, 1)]
        self.downloads = {i: p.read_bytes() for i, p in enumerate(files, 1)}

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
            self.assertEqual(command, ["gh", "api", "--hostname", "github.com", "--method", "POST",
                                       "repos/owner/repo/git/refs",
                                       "-f", "ref=refs/tags/v" + self.version, "-f",
                                       "sha=" + self.candidate, "--silent"])
            self.assertIsNone(self.tag)
            self.tag = self.candidate
            return
        self.assertEqual(self.tag, self.candidate)
        self.assertEqual(command[command.index("--repo") + 1], "github.com/owner/repo")
        self.assertIn("--verify-tag", command)
        self.assertEqual(command[:4], ["gh", "release", "create", "v" + self.version])
        self.assertEqual(command[command.index("--target") + 1], self.candidate)
        self.tag = self.candidate
        self.release = {"assets": self.assets, "draft": False, "tag_name": "v" + self.version, "prerelease": "--prerelease" in command}

    def invoke(self, mode="prerelease", publish=True, evidence=True):
        args = ["release_candidate.py", "--version", self.version, "--candidate", self.candidate,
                "--repo", "owner/repo", "--mode", mode]
        if publish:
            args += ["--publish"]
        if evidence:
            args += ["--evidence-dir", "evidence", "--public-run", "123", "--private-run", "456",
                     "--controller-sha", "b"*40, "--budget-sha256", "d"*64]
        with patch("sys.argv", args):
            main()

    def test_default_preflight_never_uploads_or_needs_evidence(self):
        self.invoke(publish=False, evidence=False)
        self.verify.assert_not_called()
        self.run.assert_not_called()
        self.assertIn("available", self.record.call_args.args[0])

    def test_new_release_without_evidence_fails_before_publication(self):
        with self.assertRaisesRegex(RuntimeError, "requires both runs"):
            self.invoke(evidence=False)
        self.run.assert_not_called()

    def test_two_run_validation_is_read_only_without_publish(self):
        self.invoke(publish=False)
        self.verify.assert_called_once()
        self.run.assert_not_called()
        self.assertIn("verified", self.record.call_args.args[0])

    def test_changed_manifest_after_replay_cannot_publish(self):
        self.verify.return_value = {"build_manifest_sha256": "e"*64}
        with self.assertRaisesRegex(RuntimeError, "manifest changed"):
            self.invoke()
        self.run.assert_not_called()

    def test_partial_inputs_are_not_read_only_success(self):
        with patch("sys.argv", ["release_candidate.py", "--version", self.version, "--candidate",
                                self.candidate, "--repo", "owner/repo", "--public-run", "123"]):
            with self.assertRaisesRegex(RuntimeError, "requires both runs"):
                main()
        self.verify.assert_not_called()
        self.run.assert_not_called()

    def existing(self):
        self.tag = self.candidate
        self.release = {"tag_name": "v" + self.version, "draft": False,
                        "prerelease": True, "assets": self.assets}

    def test_existing_version_is_not_republished(self):
        self.existing()
        next(Path("dist").glob("AdvancedCore*.jar")).write_bytes(b"different rebuild")
        with patch("release_candidate.download_asset", side_effect=lambda repo, key: self.downloads[key]):
            self.invoke()
        self.assertIn("Already published", self.record.call_args.args[0])
        self.run.assert_not_called()

    def test_incomplete_remote_distribution_is_never_confirmed(self):
        self.existing()
        first, *rest = self.assets
        for assets in ([], rest, self.assets + [dict(first, name="extra")],
                       [rest[0], *rest], [dict(first, state="open"), *rest],
                       [dict(first, digest=""), *rest], [dict(first, digest=None), *rest]):
            self.release["assets"] = assets
            with self.subTest(assets=assets), self.assertRaises(RuntimeError):
                self.invoke()
            self.run.assert_not_called()

    def test_existing_metadata_must_match_remote_files_and_candidate(self):
        for fault in ("jar", "manifest", "checksum", "download", "missing-role", "wrong-role"):
            self.prepare(self.version)
            if fault == "manifest":
                p = Path("dist/release-manifest.json")
                p.write_text(p.read_text().replace(self.candidate, "b" * 40))
                self.update_checksums()
            elif fault in ("missing-role", "wrong-role"):
                p = Path("dist/release-manifest.json")
                manifest = json.loads(p.read_bytes())
                aci = next(j for j in manifest["jars"] if j["role"] == "client-aci")
                if fault == "missing-role":
                    del aci["role"]
                else:
                    aci["role"] = "client-ali"
                p.write_text(json.dumps(manifest))
                self.update_checksums()
            elif fault == "jar":
                next(Path("dist").glob("*.jar")).write_bytes(b"changed")
                self.update_checksums()
            elif fault == "checksum":
                self.assets[0]["digest"] = "sha256:" + "c"*64
            else:
                self.downloads = dict.fromkeys(self.downloads, b"wrong bytes")
            self.existing()
            with (self.subTest(fault=fault), self.assertRaises(RuntimeError),
                  patch("release_candidate.download_asset", side_effect=lambda repo, key: self.downloads[key])):
                self.invoke()
            self.run.assert_not_called()

    def test_delayed_upload_is_rechecked_without_republishing(self):
        def delayed(repo, path):
            result = self.github(repo, path)
            if result is self.release and result and not self.sleep.called:
                return dict(result, assets=[])
            return result
        self.api.side_effect = delayed
        self.invoke()
        self.sleep.assert_called_once()
        self.assertEqual(self.run.call_count, 2)

    def test_created_release_requires_every_verified_build_digest(self):
        for assets in ([], [dict(self.assets[0], digest="sha256:" + "f"*64), *self.assets[1:]]):
            self.tag = self.release = None
            self.run.reset_mock()
            def corrupt(command, check):
                self.create(command, check)
                if self.release:
                    self.release["assets"] = assets
            self.run.side_effect = corrupt
            with self.subTest(assets=assets), self.assertRaises(RuntimeError):
                self.invoke()
            self.assertEqual(self.run.call_count, 2)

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
            self.verify.side_effect = lambda *args: setattr(self, attr, "b" * 40) or self.receipt()
            with self.subTest(attr=attr), self.assertRaises(RuntimeError):
                self.invoke()
            self.run.assert_not_called()

    def test_api_error_bad_evidence_or_extra_asset(self):
        self.api.side_effect = RuntimeError("GitHub API failed")
        with self.assertRaisesRegex(RuntimeError, "GitHub API failed"):
            self.invoke()
        self.api.side_effect = self.github
        self.verify.side_effect = RuntimeError("invalid evidence")
        with self.assertRaisesRegex(RuntimeError, "invalid evidence"):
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

    @patch.dict(os.environ, {"GH_HOST": "mirror.invalid"})
    def test_fresh_rc_notes_and_evidence(self):
        self.invoke()
        self.verify.assert_called_once_with(self.root, self.root / "evidence", self.candidate,
                                            "owner/repo", "123", "456", "b"*40, "d"*64)
        self.assertEqual(self.run.call_count, 2)
        command = self.run.call_args.args[0]
        self.assertIn("--prerelease", command)
        self.assertIn("--latest=false", command)
        notes = command[command.index("--notes") + 1]
        for fragment in ("actions/runs/123", "511, 512, 513", "1201, 1202, 1203", self.candidate, "Server", "Client", "Rollback", "SHA256SUMS", "Current change",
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
        self.verify.return_value = self.receipt()
        with self.assertRaisesRegex(RuntimeError, "mode"):
            self.invoke()
        self.run.assert_not_called()
        self.invoke(mode="stable")
        command = self.run.call_args.args[0]
        self.assertNotIn("--prerelease", command)
        self.assertIn("--latest", command)


if __name__ == "__main__":
    unittest.main()
