"""Regression cases for the shipped bytes, inventory and client install."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile

import check_client
import check_dist
from compare_dist import compare


class DistributionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.mods = self.root / "mods"
        self.mods.mkdir()
        self.aci = self.mods / "AdvancedCoreInfo-fabric-26.3-1.7.0.jar"
        self.ali = self.mods / "AdvancedLootInfo-fabric-26.3-2.7.0.jar"
        self.mod(self.aci, "aci")
        self.mod(self.ali, "ali")
        self.manifest = self.root / "release-manifest.json"
        self.save_manifest()

    def save_manifest(self):
        jars = [{"name": p.name, "role": role, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                for p, role in [(self.aci, "client-aci"), (self.ali, "client-ali")]]
        self.manifest.write_text(json.dumps({"schema": 1, "jars": jars}))

    @staticmethod
    def mod(path, mod_id, payload=b"first"):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps({"id": mod_id}))
            archive.writestr("data", payload)

    def verify(self):
        check_client.verify(self.manifest, self.mods)

    def test_hashes_come_from_selected_release(self):
        self.mod(self.mods / "jei.jar", "jei")
        self.verify()
        self.mod(self.aci, "aci", b"different build")
        with self.assertRaisesRegex(ValueError, "SHA-256.*AdvancedCoreInfo.*release"):
            self.verify()
        self.save_manifest()
        self.verify()

    def test_duplicate_identity_under_unrelated_name(self):
        self.mod(self.mods / "old.JAR", "ali", b"other release")
        with self.assertRaisesRegex(ValueError, "old.JAR"):
            self.verify()

    def test_missing_and_swapped_mods(self):
        self.ali.unlink()
        with self.assertRaisesRegex(ValueError, "AdvancedLootInfo"):
            self.verify()
        self.mod(self.ali, "aci")
        self.mod(self.aci, "ali")
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "id"):
            self.verify()

    def test_duplicate_or_missing_role(self):
        manifest = json.loads(self.manifest.read_text())
        for entries in [manifest["jars"][:1], manifest["jars"] * 2]:
            self.manifest.write_text(json.dumps({"schema": 1, "jars": entries}))
            with self.assertRaises(ValueError):
                self.verify()

    def test_jar_inventory(self):
        jar = self.root / "test.jar"
        required = {"com/yanny/aci/Core.class": b"code", "META-INF/MANIFEST.MF": b"manifest",
                    "LICENSE": b"license", "META-INF/licenses/NOTICE.txt": b"notice"}
        def check(entries):
            with warnings.catch_warnings(), zipfile.ZipFile(jar, "w") as archive:
                warnings.simplefilter("ignore", UserWarning)
                for key, value in entries:
                    archive.writestr(key, value)
            check_dist.check_archive(jar, set(required), {"LICENSE": b"license"})
        check(required.items())
        for path in ["LICENSE", "com/yanny/aci/Foreign.class", "com/yanny/aci/Fixture.class",
                     "LootProxySmokeFixture.jar", "nested.JAR", "net/minecraft/Test.class",
                     "io/papermc/Paper.class", "org/bukkit/Bukkit.class", ".agents/info"]:
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                check([*required.items(), (path, b"extra")])
        for path in required:
            with self.subTest(missing=path), self.assertRaises(RuntimeError):
                check([(k, v) for k, v in required.items() if k != path])
        with self.assertRaises(RuntimeError):
            check(dict(required, LICENSE=b"other").items())

    def test_comparison_retains_resource_and_bytecode_differences(self):
        first = self.root / "a.jar"
        second = self.root / "b.jar"
        def write(path, digit, payload):
            name = ("architectury_inject_MultiLoaderAdvancedLootInfo_common_" + digit * 32
                    + "_" + digit * 64 + "AdvancedCoreInfocommon263170devjar/PlatformMethods.class")
            with zipfile.ZipFile(path, "w") as jar:
                jar.writestr(name, name.encode() + payload)
                jar.writestr("resource", payload)
        write(first, "a", b"original")
        write(second, "b", b"original")
        self.assertEqual(compare(first, second)["unexplained"], [])
        write(second, "b", b"change")
        self.assertEqual(len(compare(first, second)["unexplained"]), 2)
