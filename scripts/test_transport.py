"""Run with python3 -m unittest discover -s scripts -p test_transport.py."""
import unittest

from transport import evaluate


class TransportEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.phase = "transport-ordinary-gap"
        self.digest = "a" * 64
        self.paper = f"""TRANSPORT  SNAPSHOT {self.digest} chunks=3 generation=1 depth=0 retries=0
TRANSPORT {self.phase} DEFER generation=1 depth=0 retries=0
TRANSPORT {self.phase} EVENT generation=1 depth=0 retries=0
TRANSPORT {self.phase} ACCEPT 1 elapsedMs=320 generation=1 depth=1 retries=0
Native ALI snapshot ready: 123 compressed bytes generation=2 snapshot activeTransfers=1
TRANSPORT {self.phase} SNAPSHOT {'b'*64} chunks=4 generation=2 depth=1 retries=0
TRANSPORT {self.phase} QUIT generation=2 depth=0 retries=0"""
        self.fabric = f"""TRANSPORT {self.phase} REQUEST 1 elapsedMs=0
TRANSPORT {self.phase} START 3 elapsedMs=370
TRANSPORT {self.phase} DONE {self.digest} elapsedMs=910
TRANSPORT {self.phase} ACI {self.digest}"""

    def test_request_inside_reload_keeps_its_generation(self):
        row = evaluate(self.phase, self.paper, self.fabric)
        self.assertEqual((row["generation"], row["first_attempt_ms"], row["retries"]), (1, 910, 0))

    def test_rejects_mixed_stale_or_incomplete_evidence(self):
        for paper, fabric in (
            (self.paper.replace("EVENT", "NOEVENT"), self.fabric),
            (self.paper, self.fabric.replace(self.digest, "b" * 64)),
            (self.paper, self.fabric.replace(self.digest, "b" * 64, 1)),
            (self.paper, self.fabric.replace("START 3", "START 4")),
            (self.paper, self.fabric.replace("DONE", "NO_DONE")),
            (self.paper.replace("QUIT", "NOQUIT"), self.fabric),
            (self.paper.replace("activeTransfers=1", "activeTransfers=0"), self.fabric),
        ):
            with self.subTest(paper=paper, fabric=fabric), self.assertRaises(ValueError):
                evaluate(self.phase, paper, fabric)

    def test_channel_loss_requires_upstream_timeout_and_fresh_start(self):
        phase = "transport-expanded-channel"
        paper = f"""TRANSPORT  SNAPSHOT {self.digest} chunks=12 generation=5 depth=0 retries=0
TRANSPORT {phase} ACCEPT 1 elapsedMs=0 generation=5 depth=1 retries=0
TRANSPORT {phase} CHANNEL_REMOVED generation=5 depth=1 retries=0
TRANSPORT {phase} CHANNEL_RESTORED generation=5 depth=0 retries=0
TRANSPORT {phase} ACCEPT 2 elapsedMs=30003 generation=5 depth=1 retries=1
TRANSPORT {phase} QUIT generation=5 depth=0 retries=1"""
        fabric = f"""TRANSPORT {phase} REQUEST 1 elapsedMs=0
[ali] Timeout while waiting for server data!
TRANSPORT {phase} REQUEST 2 elapsedMs=30002
TRANSPORT {phase} START 12 elapsedMs=30051
TRANSPORT {phase} DONE {self.digest} elapsedMs=30202
TRANSPORT {phase} ACI {self.digest}"""
        row = evaluate(phase, paper, fabric)
        self.assertEqual((row["first_attempt_ms"], row["complete_ms"], row["retries"]), (30002, 30202, 1))
        for bad in (fabric.replace("Timeout", "No timeout"), fabric.replace("30002", "10000"),
                    fabric.replace("START 12", "START 11")):
            with self.assertRaises(ValueError):
                evaluate(phase, paper, bad)
        with self.assertRaises(ValueError):
            evaluate(phase, paper.replace("RESTORED generation=5 depth=0", "RESTORED generation=5 depth=1"), fabric)

    def test_overlap_requires_start_before_reload_tags(self):
        phase = "transport-ordinary-overlap"
        paper = self.paper.replace(self.phase, phase)
        a = paper.splitlines()
        paper = "\n".join([a[0], a[3], f"TRANSPORT {phase} IN_FLIGHT generation=1 depth=1 retries=0",
                          a[2], *a[4:]])
        fabric = self.fabric.replace(self.phase, phase) + f"\nTRANSPORT {phase} TAGS elapsedMs=930"
        self.assertEqual(evaluate(phase, paper, fabric)["generation"], 1)
        lines = fabric.splitlines()
        lines.insert(1, lines.pop())
        with self.assertRaises(ValueError):
            evaluate(phase, paper, "\n".join(lines))

    def test_reconnect_cannot_replay_an_older_generation(self):
        phase = "transport-ordinary-reconnect"
        paper = self.paper + f"""
TRANSPORT {phase} ACCEPT 1 elapsedMs=0 generation=2 depth=1 retries=1
TRANSPORT {phase} QUIT generation=2 depth=0 retries=1"""
        stale = self.fabric.replace(self.phase, phase)
        with self.assertRaises(ValueError):
            evaluate(phase, paper, stale)
        fresh = stale.replace(self.digest, "b" * 64).replace("START 3", "START 4")
        self.assertEqual(evaluate(phase, paper, fresh)["generation"], 2)
