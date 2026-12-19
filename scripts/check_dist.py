"""Check release composition, checksums and retained license texts."""
import hashlib
import pathlib
import zipfile

from supplement_inventory import verify_supplements

root = pathlib.Path(__file__).resolve().parent.parent
dist = root / "dist"
version = next(line.split("=", 1)[1] for line in (root / "native/gradle.properties").read_text().splitlines()
               if line.startswith("releaseVersion="))
own_license = (root / "LICENSE").read_bytes()
upstream_license = (root / "upstream/LICENSE").read_bytes()
agent_licenses = root / "native/agent/src/main/resources/META-INF/licenses"
own = "io/github/yevgmaksimovvv/lootproxy/"
expected = {
    f"LootProxyNative-{version}.jar": (
        (own + "nativebridge/", "com/yanny/ali/", "com/yanny/aci/"),
        {"LICENSE": own_license, "LICENSE-AdvancedLootInfo": upstream_license},
    ),
    f"LootProxyAccess-{version}.jar": (
        (own + "agent/",),
        {"LICENSE": own_license, "LICENSE-AdvancedLootInfo": upstream_license,
         **{"META-INF/licenses/" + p.name: p.read_bytes() for p in agent_licenses.glob("*.txt")}},
    ),
    "AdvancedCoreInfo-fabric-26.3-1.7.0.jar": (
        ("com/yanny/aci/", "architectury_inject_"), {"LICENSE": upstream_license},
    ),
    "AdvancedLootInfo-fabric-26.3-2.7.0.jar": (
        ("com/yanny/ali/", "architectury_inject_"), {"LICENSE": upstream_license},
    ),
}
if {p.name for p in dist.iterdir()} != set(expected) | {"SHA256SUMS"}:
    raise RuntimeError("Unexpected release files")
checksums = dict((name.strip(), digest) for digest, name in
                 (line.split(maxsplit=1) for line in (dist / "SHA256SUMS").read_text().splitlines()))
if set(checksums) != set(expected):
    raise RuntimeError("Checksum manifest does not cover every release JAR")
for name, (prefixes, licenses) in expected.items():
    path = dist / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != checksums[name]:
        raise RuntimeError(f"Checksum mismatch: {name}")
    with zipfile.ZipFile(path) as jar:
        files = jar.namelist()
        if len(set(files)) != len(files):
            raise RuntimeError(f"Duplicate ZIP entries: {name}")
        for entry in files:
            if entry.endswith(".jar") or (entry.endswith(".class") and not entry.startswith(prefixes)):
                raise RuntimeError(f"Unexpected bundled code: {name}: {entry}")
            if entry.startswith((".agents/", "AGENTS.md")):
                raise RuntimeError(f"Development-only file: {name}: {entry}")
        for entry, content in licenses.items():
            if jar.read(entry) != content:
                raise RuntimeError(f"License mismatch: {name}: {entry}")
        if not any(entry.endswith(".class") for entry in files):
            raise RuntimeError(f"Empty code archive: {name}")
    print(f"PASS: {name}: checksum, bundled classes and licenses")

verify_supplements(dist / f"LootProxyNative-{version}.jar",
                   dist / "AdvancedLootInfo-fabric-26.3-2.7.0.jar",
                   root / "upstream/ali/fabric/src/main/generated")
print("PASS: 17 ALI supplements match the pinned sources, Native index and Fabric client")
