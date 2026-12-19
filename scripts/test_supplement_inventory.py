"""Packaged ALI defaults must match both the source revision and the paired client."""
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from supplement_inventory import verify_supplements


class SupplementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.native = self.root / "native.jar"
        self.fabric = self.root / "ali.jar"
        self.paths = [f"data/minecraft/fake_loot/entities/{n}.json" for n in range(17)]
        for name in self.paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        self.pack(self.native)
        self.pack(self.fabric)

    def pack(self, path, *, missing=False, corrupt=False, duplicate_index=False):
        with ZipFile(path, "w") as jar:
            for name in self.paths[int(missing):]:
                jar.writestr(name, "corrupt" if corrupt else name)
            if path == self.native:
                index = self.paths + self.paths[:int(duplicate_index)]
                jar.writestr("META-INF/lootproxy/fake-loot.list", "\n".join(index))

    def test_paired_resources(self):
        verify_supplements(self.native, self.fabric, self.root)

    def test_missing_resource_changed_bytes_and_duplicate_id(self):
        for path, defect in ((self.native, "missing"), (self.native, "duplicate_index"),
                             (self.native, "corrupt"), (self.fabric, "missing"), (self.fabric, "corrupt")):
            with self.subTest(path=path, defect=defect):
                self.pack(path, **{defect: True})
                with self.assertRaises(RuntimeError):
                    verify_supplements(self.native, self.fabric, self.root)
                self.pack(path)

    def test_missing_source(self):
        (self.root / self.paths[0]).unlink()
        with self.assertRaises(RuntimeError):
            verify_supplements(self.native, self.fabric, self.root)
