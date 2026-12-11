import json
from pathlib import Path
import tempfile
import unittest

import performance


class PhaseEvidenceTests(unittest.TestCase):
    def test_partial_evidence_survives_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "phases.json"
            self.assertTrue(hasattr(performance, "PhaseEvidence"))
            journal = performance.PhaseEvidence(path)
            with self.assertRaisesRegex(RuntimeError, "fixture failed"):
                with journal.phase("trial", trial="pair-1-enabled") as record:
                    self.assertEqual(json.loads(path.read_text())[0]["status"], "running")
                    with journal.phase("client-launch", client="PerfAlpha", deadline_seconds=240):
                        pass
                    record["snapshot_bytes"] = 607316
                    raise RuntimeError("fixture failed")
            parent, child = json.loads(path.read_text())
            self.assertEqual(parent["status"], "failed")
            self.assertEqual(parent["trial"], "pair-1-enabled")
            self.assertEqual(parent["snapshot_bytes"], 607316)
            self.assertIn("fixture failed", parent["error"])
            self.assertEqual(child["status"], "success")
            self.assertEqual(child["client"], "PerfAlpha")
            self.assertEqual(child["deadline_seconds"], 240)
            for record in (parent, child):
                self.assertGreaterEqual(record["elapsed_seconds"], 0)

    def test_logical_copy_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "nested").mkdir()
            (path / "a").write_bytes(b"abc")
            (path / "nested" / "b").write_bytes(b"12345")
            self.assertEqual(performance.directory_bytes(path), 8)


if __name__ == "__main__":
    unittest.main()
