"""Run with python3 -m unittest discover -s scripts -p test_transport.py."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import transport
from transport import evaluate


class TransportFixtureTests(unittest.TestCase):
    def test_transport_starts_without_the_performance_driver(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(sys.modules, {"performance": None}), \
             patch.object(transport, "OUT", Path(directory)), \
             patch.object(transport, "prepare_fixture", side_effect=RuntimeError("test fixture boundary")):
            with self.assertRaisesRegex(RuntimeError, "test fixture boundary"):
                transport.main()

    def test_expanded_datapacks_are_independent_and_match_the_reference(self):
        from benchmark_fixture import expand_fixture, fixture_digest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            alpha, beta = root / "alpha", root / "beta"
            for pack in (alpha, beta):
                pack.mkdir()
                (pack / "pack.mcmeta").write_text(pack.name)
            beta_before = fixture_digest(beta)
            self.assertEqual(expand_fixture(alpha), "24b5bf099f810b09c602ab09bff510f570f429680d153683af73251ec19619f9")
            self.assertEqual(fixture_digest(beta), beta_before)
            self.assertEqual(expand_fixture(beta), "6631e69bcfb74bf41d886764d066bd685e8fb8b7f803834d6593a5d2b7fde53e")
            for pack in (alpha, beta):
                self.assertEqual(len(list(pack.rglob("*.json"))), 1536)
            self.assertEqual(fixture_digest(alpha), "24b5bf099f810b09c602ab09bff510f570f429680d153683af73251ec19619f9")


def chunks(phase, count, digest):
    return "\n".join(f"TRANSPORT {phase} CHUNK {i}" for i in range(1, count + 1)) + f" sha256={digest}"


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
{chunks(self.phase, 3, self.digest)}
TRANSPORT {self.phase} ACI {self.digest}
TRANSPORT {self.phase} DONE {self.digest} elapsedMs=910"""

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
{chunks(phase, 12, self.digest)}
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
        fresh = stale.replace(chunks(phase, 3, self.digest), chunks(phase, 4, self.digest))
        fresh = fresh.replace(self.digest, "b" * 64).replace("START 3", "START 4")
        self.assertEqual(evaluate(phase, paper, fresh)["generation"], 2)

    def test_disconnect_before_done_requires_exactly_one_matching_aci_for_complete_payload(self):
        phase = "transport-ordinary-disconnect"
        paper = f"""TRANSPORT  SNAPSHOT {self.digest} chunks=3 generation=1 depth=0 retries=0
TRANSPORT {phase} ACCEPT 1 elapsedMs=0 generation=1 depth=1 retries=1
TRANSPORT {phase} IN_FLIGHT generation=1 depth=1 retries=1
TRANSPORT {phase} QUIT generation=1 depth=0 retries=1"""
        request = f"""[21:15:00] TRANSPORT {phase} REQUEST 1 elapsedMs=0
[21:15:00] TRANSPORT {phase} START 3 elapsedMs=5
"""
        partial = request + f"TRANSPORT {phase} CHUNK 1\nTRANSPORT {phase} CHUNK 2\n"
        complete = partial + f"TRANSPORT {phase} CHUNK 3 sha256={self.digest}\n"
        aci = f"TRANSPORT {phase} ACI {self.digest}\n"
        wrong = aci.replace(self.digest, "b" * 64)
        for trace in (request + wrong, partial + aci, complete, complete + wrong,
                      complete + aci + aci, complete + aci + wrong,
                      complete.replace(self.digest, "b" * 64) + aci, partial + aci + complete[len(partial):]):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                evaluate(phase, paper, trace)
        row = evaluate(phase, paper, complete + aci + f"TRANSPORT {phase} LEFT")
        self.assertEqual((row["received_chunks"], row["sha256"]), (3, self.digest))
        self.assertNotIn("complete_ms", row)
        row = evaluate(phase, paper, partial)
        self.assertEqual(row["received_chunks"], 2)
        self.assertNotIn("sha256", row)
