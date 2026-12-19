import json
from pathlib import Path
import tempfile
import unittest

import client_runtime


class BenchmarkRuntimeTests(unittest.TestCase):
    def test_shared_runtime_independent_usernames_and_game_directories(self):
        self.assertTrue(hasattr(client_runtime, "load_benchmark_runtime"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve(strict=True)
            java = root / "java"
            jar = root / "game.jar"
            java.write_bytes(b"java")
            jar.write_bytes(b"jar")
            manifest = root / "launch.json"
            manifest.write_text(json.dumps({
                "java": str(java), "jvm_args": ["-Xms512m", "-Xmx2g", "-Dfabric.dli.env=client"],
                "classpath": [str(jar)], "main_class": "net.fabricmc.devlaunchinjector.Main",
                "program_args": ["--username", "LootProxyBenchmark", "--gameDir", "run"],
                "environment": {"TEST_RUNTIME": "fabric"}
            }))
            runtime = client_runtime.load_benchmark_runtime(manifest)
            for username in ("PerfAlpha", "PerfBeta"):
                game_dir = root / username
                game_dir.mkdir()
                command = client_runtime.benchmark_command(runtime, username, game_dir)
                self.assertEqual(command, [str(java), "-Xms512m", "-Xmx2g", "-Dfabric.dli.env=client",
                                           "-Dorg.lwjgl.system.SharedLibraryExtractPath=" + str(game_dir / ".lwjgl-natives"),
                                           "-cp", str(jar), "net.fabricmc.devlaunchinjector.Main",
                                           "--username", username, "--gameDir", str(game_dir)])
            self.assertEqual(runtime["program_args"][1], "LootProxyBenchmark")
            with self.assertRaises(ValueError):
                client_runtime.benchmark_command(runtime, "../bad", root / "PerfAlpha")
            jar.unlink()
            with self.assertRaises(ValueError):
                client_runtime.load_benchmark_runtime(manifest)


    def test_native_extraction_path_is_unique_per_client(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            java = root / "java"
            jar = root / "game.jar"
            java.write_bytes(b"java")
            jar.write_bytes(b"jar")
            runtime = {"java": str(java), "jvm_args": ["-Xmx1g"], "classpath": [str(jar)],
                       "main_class": "net.fabricmc.devlaunchinjector.Main",
                       "program_args": ["--username", "LootProxyBenchmark", "--gameDir", "run"],
                       "environment": {}}
            paths = []
            for username in ("Perf01", "Perf02", "Perf03", "Perf04", "Perf05"):
                game_dir = root / username
                game_dir.mkdir()
                command = client_runtime.benchmark_command(runtime, username, game_dir)
                properties = [arg for arg in command
                              if arg.startswith("-Dorg.lwjgl.system.SharedLibraryExtractPath=")]
                self.assertEqual(len(properties), 1)
                paths.append(Path(properties[0].split("=", 1)[1]))
            self.assertEqual(len(set(paths)), 5)
            self.assertEqual(paths[0], (root / "Perf01" / ".lwjgl-natives").resolve())
            self.assertFalse(any(arg.startswith("-Dorg.lwjgl.system.SharedLibraryExtractPath=")
                                 for arg in runtime["jvm_args"]))

    def test_rejects_shared_lwjgl_extraction_override(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            game_dir = root / "Perf01"
            game_dir.mkdir()
            runtime = {"java": "/java", "jvm_args": ["-Dorg.lwjgl.system.SharedLibraryExtractPath=/shared"],
                       "classpath": ["/game.jar"], "main_class": "net.fabricmc.devlaunchinjector.Main",
                       "program_args": ["--username", "LootProxyBenchmark"], "environment": {}}
            with self.assertRaisesRegex(ValueError, "LWJGL native extraction path"):
                client_runtime.benchmark_command(runtime, "Perf01", game_dir)

    def test_rejects_ambiguous_username_and_game_directory(self):
        self.assertTrue(hasattr(client_runtime, "benchmark_command"))
        runtime = {"java": "/java", "jvm_args": [], "classpath": ["/game.jar"],
                   "main_class": "net.fabricmc.devlaunchinjector.Main",
                   "program_args": ["--username", "LootProxyBenchmark", "--username", "Other"],
                   "environment": {}}
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                client_runtime.benchmark_command(runtime, "PerfAlpha", Path(directory))
            runtime["program_args"] = ["--username", "LootProxyBenchmark", "--gameDir=shared"]
            with self.assertRaises(ValueError):
                client_runtime.benchmark_command(runtime, "PerfAlpha", Path(directory))


if __name__ == "__main__":
    unittest.main()
