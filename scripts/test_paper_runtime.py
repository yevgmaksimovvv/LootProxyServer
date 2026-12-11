"""Regression tests for the pinned Paper runtime and direct Java launch."""
import hashlib
import pathlib
import tempfile
import unittest
from unittest.mock import patch


class PaperRuntimeTests(unittest.TestCase):
    def runtime(self):
        module = pathlib.Path(__file__).with_name("paper_runtime.py")
        self.assertTrue(module.is_file(), "Shared Paper runtime module is missing")
        import paper_runtime
        return paper_runtime

    def test_pinned_identity(self):
        runtime = self.runtime()
        pin = runtime.load_pin()
        self.assertEqual((pin["minecraft"], pin["build"]), ("26.3", 272))
        self.assertRegex(pin["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(pin["url"].startswith("https://"))

    def test_direct_java_commands(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            paper = directory / "paper.jar"
            agent = directory / "agent.jar"
            for jar in (paper, agent):
                jar.write_bytes(b"fixture")
            flags = ["-Xmx3g", "-Dlootproxy.benchmark=true"]
            self.assertEqual(runtime.server_command(paper, flags), [
                "java", *flags, "-jar", str(paper), "--nogui"])
            self.assertEqual(runtime.server_command(paper, flags, agent), [
                "java", *flags, "-javaagent:" + str(agent), "-jar", str(paper), "--nogui"])
            with self.assertRaises(RuntimeError):
                runtime.server_command(paper, flags, directory / "missing.jar")

    def test_missing_and_corrupt_runtime_rejected(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as tmp:
            paper = pathlib.Path(tmp) / "paper.jar"
            expected = hashlib.sha256(b"valid").hexdigest()
            with self.assertRaises(RuntimeError):
                runtime.verify_jar(paper, expected)
            paper.write_bytes(b"invalid")
            with self.assertRaises(RuntimeError):
                runtime.verify_jar(paper, expected)
            paper.write_bytes(b"valid")
            runtime.verify_jar(paper, expected)

    def test_corrupt_cached_runtime_never_redownloaded(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as tmp:
            paper = pathlib.Path(tmp) / "paper.jar"
            paper.write_bytes(b"corrupt")
            with patch.object(runtime, "download_verified") as download:
                with self.assertRaises(RuntimeError):
                    runtime.acquire_paper(paper)
                download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
