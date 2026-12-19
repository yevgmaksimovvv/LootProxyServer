"""Verify installed Fabric ALI/ACI offline against the selected release."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile


def mod_id(jar):
    with zipfile.ZipFile(jar) as archive:
        if "fabric.mod.json" not in archive.namelist():
            return None
        if archive.namelist().count("fabric.mod.json") != 1:
            raise ValueError(f"Duplicate Fabric metadata in {jar.name}")
        return json.loads(archive.read("fabric.mod.json"))["id"]


def verify(manifest, mods):
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if record["schema"] != 1:
        raise ValueError("Unsupported release manifest")
    installed = {}
    for mod in ("aci", "ali"):
        matches = [jar for jar in record["jars"] if jar["role"] == f"client-{mod}"]
        if len(matches) != 1:
            raise ValueError(f"Expected one client-{mod} in release manifest")
        jar, = matches
        name = jar["name"]
        if Path(name).name != name or not name.endswith(".jar"):
            raise ValueError("Invalid client filename")
        path = mods / name
        if not path.is_file():
            raise ValueError(f"Missing {name}. Install both Fabric JARs from this release.")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != jar["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {name} (got {actual}, expected {jar['sha256']}). "
                             "Replace both Fabric JARs with the files from this release.")
        if mod_id(path) != mod:
            raise ValueError(f"Wrong Fabric id in {name}, expected {mod}")
        installed[mod] = name
    for path in mods.iterdir():
        if path.is_file() and path.suffix.lower() == ".jar" and path.name not in installed.values():
            identity = mod_id(path)
            if identity in installed:
                raise ValueError(f"Duplicate {identity}: remove {path.name}, keep {installed[identity]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("mods", type=Path)
    args = parser.parse_args()
    try:
        verify(args.manifest, args.mods)
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Client check failed: {error}\n")
    print("PASS: ALI and ACI match this release")
