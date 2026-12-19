"""Cross-check the information-only ALI defaults in both packaged artifacts."""
from zipfile import ZipFile


def verify_supplements(native, fabric, generated):
    prefix = "data/minecraft/fake_loot/entities/"
    sources = {path.relative_to(generated).as_posix(): path.read_bytes()
               for path in (generated / prefix).glob("*.json")}
    if len(sources) != 17:
        raise RuntimeError(f"Expected 17 pinned ALI supplements, found {len(sources)}")
    for archive in (native, fabric):
        with ZipFile(archive) as jar:
            names = [name for name in jar.namelist() if name.startswith(prefix) and name.endswith(".json")]
            if sorted(names) != sorted(sources):
                raise RuntimeError(f"ALI supplement inventory mismatch in {archive.name}")
            if archive == native:
                index = "META-INF/lootproxy/fake-loot.list"
                if index not in jar.namelist() or sorted(jar.read(index).decode().splitlines()) != sorted(sources):
                    raise RuntimeError("Missing or invalid server supplement index")
            for name in names:
                if jar.read(name) != sources[name]:
                    raise RuntimeError(f"ALI supplement content mismatch in {archive.name}: {name}")
