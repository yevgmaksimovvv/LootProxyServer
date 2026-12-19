"""Regression coverage for runtime inputs and isolated fixture preparation."""
import hashlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest.mock import patch


class RuntimeTests(unittest.TestCase):
    def inputs(self):
        self.assertTrue(pathlib.Path(__file__).with_name("runtime_inputs.py").is_file())
        import runtime_inputs
        return runtime_inputs

    def test_imports_do_not_prepare_or_delete_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            shutil.copytree(pathlib.Path(__file__).parent, root / "scripts")
            before = set(root.iterdir())
            result = subprocess.run([sys.executable, "-B", "-c", "import smoke, performance"],
                                    cwd=root, env={**os.environ, "PYTHONPATH": str(root / "scripts")},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(root.iterdir()), before)

    def test_unowned_directory_is_never_deleted(self):
        self.inputs()
        from integration_fixture import reset_owned_directory
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve(strict=True)
            target = root / "run"
            target.mkdir()
            (target / "valuable").write_text("keep")
            with self.assertRaisesRegex(RuntimeError, "unowned directory"):
                reset_owned_directory(target, root)
            self.assertEqual((target / "valuable").read_text(), "keep")

    def test_owned_directory_can_be_reset(self):
        self.inputs()
        from integration_fixture import reset_owned_directory
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve(strict=True)
            target = root / "run"
            reset_owned_directory(target, root)
            (target / "old").write_text("old")
            reset_owned_directory(target, root)
            self.assertFalse((target / "old").exists())

    def test_symlink_to_owned_directory_is_rejected(self):
        from integration_fixture import reset_owned_directory
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve(strict=True)
            target = reset_owned_directory(root / "owned", root)
            (target / "valuable").write_text("keep")
            link = root / "linked"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                reset_owned_directory(link, root)
            self.assertTrue(link.is_symlink())
            self.assertEqual((target / "valuable").read_text(), "keep")

    def test_owned_directory_outside_root_is_rejected(self):
        from integration_fixture import reset_owned_directory
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = pathlib.Path(tmp).resolve(strict=True)
            root = sandbox / "root"
            root.mkdir()
            target = reset_owned_directory(sandbox / "outside", sandbox)
            (target / "valuable").write_text("keep")
            with self.assertRaises(RuntimeError):
                reset_owned_directory(target, root)
            self.assertEqual((target / "valuable").read_text(), "keep")

    def test_transient_retry_and_integrity_failure(self):
        runtime = self.inputs()
        pin = {"url": "https://example.invalid/a.jar", "algorithm": "sha256",
               "digest": hashlib.sha256(b"valid").hexdigest()}
        rate_limit = urllib.error.HTTPError(pin["url"], 429, "limited", {"Retry-After": "1"}, None)
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "a.jar"
            with patch.object(runtime.urllib.request, "urlopen", side_effect=[rate_limit, io.BytesIO(b"valid")]) as fetch, patch.object(runtime.time, "sleep") as sleep:
                runtime.download_verified(pin, path)
                self.assertEqual(fetch.call_count, 2)
                sleep.assert_called_once_with(1)
            self.assertEqual(path.read_bytes(), b"valid")
            path.unlink()
            with patch.object(runtime.urllib.request, "urlopen", return_value=io.BytesIO(b"corrupt")) as fetch, patch.object(runtime.time, "sleep") as sleep:
                with self.assertRaises(runtime.IntegrityError):
                    runtime.download_verified(pin, path)
                fetch.assert_called_once()
                sleep.assert_not_called()
            self.assertFalse(path.exists())

    def test_persistent_rate_limit_fails(self):
        runtime = self.inputs()
        pin = {"url": "https://example.invalid/a.jar", "algorithm": "sha256",
               "digest": hashlib.sha256(b"valid").hexdigest()}
        failure = urllib.error.HTTPError(pin["url"], 429, "limited", {"Retry-After": "1"}, None)
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "a.jar"
            with patch.object(runtime.urllib.request, "urlopen", side_effect=failure) as fetch, patch.object(runtime.time, "sleep"):
                with self.assertRaises(urllib.error.HTTPError):
                    runtime.download_verified(pin, path)
                self.assertEqual(fetch.call_count, 3)
            self.assertFalse(path.exists())

    def test_manifest_rejects_missing_corrupt_or_wrong_candidate(self):
        self.inputs()
        from ci_runtime import prepare, verify, MANIFEST
        from runtime_inputs import load_dependencies
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            pins = load_dependencies()
            contents = b"fixture"
            pin = {"filename": "mod.jar", "url": "https://example.invalid/mod.jar",
                   "algorithm": "sha256", "digest": hashlib.sha256(contents).hexdigest(),
                   "license_source": "https://example.invalid/LICENSE"}
            pins["mods"] = {"test": pin}
            def acquire_fake(_pin, path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents)
                return path
            with patch("ci_runtime.load_dependencies", return_value=pins), patch("ci_runtime.acquire", side_effect=acquire_fake), patch("ci_runtime.transfer_license", return_value="LICENSE"):
                manifest = prepare(root, "a" * 40)
                self.assertEqual(manifest["dependencies"]["test"]["mode"], "artifact")
                with self.assertRaises(RuntimeError):
                    verify(root, "b" * 40)
                jar = root / MANIFEST.parent / "mod.jar"
                jar.write_bytes(b"corrupt")
                with self.assertRaises(RuntimeError):
                    verify(root, "a" * 40)
                jar.unlink()
                with self.assertRaises(RuntimeError):
                    verify(root, "a" * 40)

    def test_license_evidence_rejects_minecraft_and_unknown_content(self):
        self.inputs()
        from ci_runtime import transfer_license
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "mod.jar"
            with zipfile.ZipFile(path, "w") as jar:
                jar.writestr("LICENSE", "MIT License\nPermission is hereby granted\nTHE SOFTWARE IS PROVIDED")
            self.assertEqual(transfer_license(path), "LICENSE")
            with zipfile.ZipFile(path, "a") as jar:
                jar.writestr("net/minecraft/Test.class", b"x")
            self.assertIsNone(transfer_license(path))
            with zipfile.ZipFile(path, "w") as jar:
                jar.writestr("mod.class", b"x")
            self.assertIsNone(transfer_license(path))


if __name__ == "__main__":
    unittest.main()
