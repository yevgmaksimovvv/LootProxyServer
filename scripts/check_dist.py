"""Generate and verify release provenance, file set and packaged code and resources."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import zipfile

from check_client import verify as verify_client
from ci_artifact import (PINNED_UPSTREAM_REVISION, expected_artifacts, release_version,
                         sha256, validate_commit_sha)
from compare_dist import GENERATED
from supplement_inventory import verify_supplements

ROOT = Path(__file__).resolve().parents[1]
ACI = "AdvancedCoreInfo-fabric-26.3-1.7.0.jar"
ALI = "AdvancedLootInfo-fabric-26.3-2.7.0.jar"
OWN = "io/github/yevgmaksimovvv/lootproxy/"
AGENT = OWN + "agent/"
AGENT_LICENSES = ("ASM.txt", "AccessWidener.txt", "NOTICE.txt")
NOTICE = "Architectury-MIT.txt"
RECORD = "release-manifest.json"
LIBRARIES = {
    "asm-9.10.1.jar": ("org/objectweb/asm/", "asm/"),
    "access-widener-2.1.0.jar": ("net/fabricmc/accesswidener/", "aw/"),
}


def outputs(project, prefix):
    """Use only the main source set. Reject foreign classes even if copied by Gradle."""
    entries = set()
    for folder in ("classes/java/main", "resources/main"):
        base = project / "build" / folder
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            name = path.relative_to(base).as_posix()
            if name.endswith(".class") and (folder != "classes/java/main" or not name.startswith(prefix)):
                raise RuntimeError(f"Unexpected compiler output: {name}")
            entries.add(name)
    return entries


def relocated_classes(libraries):
    if sorted(path.name for path in libraries) != sorted(LIBRARIES):
        raise RuntimeError("Review agent runtime graph and licenses")
    entries = set()
    for path in libraries:
        prefix, target = LIBRARIES[path.name]
        with zipfile.ZipFile(path) as jar:
            for name in jar.namelist():
                if name.endswith(".class") and name != "module-info.class":
                    if not name.startswith(prefix):
                        raise RuntimeError(f"Unexpected library class: {name}")
                    entries.add(AGENT + "internal/" + target + name.removeprefix(prefix))
    return entries


def check_archive(path, required, contents, generated=()):
    with zipfile.ZipFile(path) as jar:
        names = jar.namelist()
        if len(set(names)) != len(names):
            raise RuntimeError(f"Duplicate ZIP entries: {path.name}")
        files = {name for name in names if not name.endswith("/")}
        helpers = {name for name in files if GENERATED.fullmatch(name)}
        if sorted(GENERATED.fullmatch(name)[2] for name in helpers) != sorted(generated):
            raise RuntimeError(f"Unexpected Architectury helpers in {path.name}: {helpers}")
        expected = required | contents.keys() | helpers
        if files != expected:
            raise RuntimeError(f"{path.name}: missing={sorted(expected-files)}, unexpected={sorted(files-expected)}")
        for name in files:
            if name.lower().endswith(".jar") or name.startswith((".agents/", "AGENTS.md", "assets/minecraft/")):
                raise RuntimeError(f"Unexpected bundled file: {name}")
            if name.startswith("data/minecraft/") and not name.startswith("data/minecraft/fake_loot/entities/"):
                raise RuntimeError(f"Unexpected Minecraft data: {name}")
        for name, data in contents.items():
            if jar.read(name) != data:
                raise RuntimeError(f"Content mismatch: {path.name}: {name}")


def inventory(root, libraries):
    native = root / "native"
    upstream = root / "upstream"
    agent = native / "agent"
    licenses = {"LICENSE": (root / "LICENSE").read_bytes(),
                "LICENSE-AdvancedLootInfo": (upstream / "LICENSE").read_bytes()}
    common = {mod: outputs(upstream / mod / "common", f"com/yanny/{mod}/") for mod in ("ali", "aci")}
    manifest = {"META-INF/MANIFEST.MF"}
    dist = root / "dist"
    version = release_version(root)
    plugin = dist / f"LootProxyNative-{version}.jar"
    rules = {name: (agent / "build/resources/main" / name).read_bytes()
             for name in ("ali.accesswidener", "aci.accesswidener")}
    generated = upstream / "ali/fabric/src/main/generated"
    extras = {p.relative_to(generated).as_posix()
              for p in (generated / "data/minecraft/fake_loot/entities").glob("*.json")}
    server = outputs(native, OWN + "nativebridge/") | common["ali"] | common["aci"]
    server.discard("ali.mixins.json")
    server.update({"META-INF/lootproxy/fake-loot.list", OWN + "nativebridge/NativePlugin.class",
                   "META-INF/services/com.yanny.ali.platform.services.IPlatformHelper"})
    fingerprint = (native / "build/pair/compatibility.sha256").read_bytes()
    pair_hex = fingerprint.decode("ascii")
    if len(pair_hex) != 64 or any(c not in "0123456789abcdef" for c in pair_hex):
        raise RuntimeError("Invalid compatibility fingerprint")
    check_archive(plugin, manifest | server | extras,
                  {**licenses, **rules, "META-INF/lootproxy/plugin.sha256": fingerprint,
                   "plugin.yml": (native / "build/resources/main/plugin.yml").read_bytes()})
    agent_licenses = {"META-INF/licenses/" + name for name in AGENT_LICENSES}
    agent_files = outputs(agent, AGENT) | relocated_classes(libraries) | {AGENT + "AccessAgent.class"}
    access = dist / f"LootProxyAccess-{version}.jar"
    check_archive(access, manifest | agent_files,
                  {**licenses, **rules, "META-INF/lootproxy/agent.sha256": fingerprint,
                   **{name: (agent / "src/main/resources" / name).read_bytes()
                                          for name in agent_licenses}})
    with zipfile.ZipFile(access) as jar:
        premain = b"Premain-Class: io.github.yevgmaksimovvv.lootproxy.agent.AccessAgent"
        if premain not in jar.read("META-INF/MANIFEST.MF").splitlines():
            raise RuntimeError("Missing Access premain")
    for mod, name in (("aci", ACI), ("ali", ALI)):
        fabric = upstream / mod / "fabric"
        client = common[mod] | outputs(fabric, f"com/yanny/{mod}/")
        if mod == "ali":
            for module in ("common-jei", "common-rei"):
                client |= outputs(upstream / mod / module, "com/yanny/ali/")
            client.update({"ali.mixins.json", "ali.fabric.mixins.json",
                           "com/yanny/ali/jei/compatibility/JeiCompatibility.class"})
            helpers = [f"AdvancedLootInfocommon{suffix}263270devjar" for suffix in ("", "jei", "rei")]
        else:
            client.add("com/yanny/aci/tooltip/TooltipNumber.class")
            helpers = ["AdvancedCoreInfocommon263170devjar"]
        check_archive(dist / name, manifest | client, {
            "LICENSE": licenses["LICENSE-AdvancedLootInfo"],
            **{resource: (fabric / "build/resources/main" / resource).read_bytes()
               for resource in ("fabric.mod.json", mod + ".accesswidener")}}, helpers)
    verify_supplements(plugin, dist / ALI, generated)


def jar_roles(version):
    return {f"LootProxyNative-{version}.jar": "server-plugin", f"LootProxyAccess-{version}.jar": "server-agent",
            ACI: "client-aci", ALI: "client-ali"}


def release_record(root, candidate, inputs, libraries):
    validate_commit_sha(candidate, "candidate_sha")
    if subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip() != candidate:
        raise RuntimeError("Candidate SHA does not match the checkout")
    upstream = subprocess.check_output(["git", "-C", root / "upstream", "rev-parse", "HEAD"], text=True).strip()
    if upstream != PINNED_UPSTREAM_REVISION:
        raise RuntimeError("Unexpected upstream revision")
    subprocess.run(["git", "-C", root / "upstream", "diff", "--quiet", "HEAD"], check=True)
    pins = json.loads((root / "scripts/runtime-dependencies.json").read_text())
    properties = dict(line.split("=", 1) for line in (root / "upstream/gradle.properties").read_text().splitlines()
                      if "=" in line and not line.startswith("#"))
    upstream_versions = {key: properties[key + "_version"] for key in
                         ("ali", "aci", "minecraft", "fabric", "fabric_loader", "jei", "rei")}
    for mod in ("ali", "aci"):
        if upstream_versions[mod] != pins["build"][mod]:
            raise RuntimeError(f"Unexpected upstream {mod} version")
    version = release_version(root)
    roles = jar_roles(version)
    jars = []
    for path in expected_artifacts(root):
        name = Path(path).name
        if path.startswith("dist/") or name not in roles:
            continue
        digest = sha256(root / path)
        if sha256(root / "dist" / name) != digest:
            raise RuntimeError(f"{name} differs from tested build output")
        licenses = ["LICENSE"]
        if name in (ALI, ACI):
            licenses.append("dist/" + NOTICE)
        else:
            licenses.append("LICENSE-AdvancedLootInfo")
        if roles[name] == "server-agent":
            licenses.extend("META-INF/licenses/" + file for file in AGENT_LICENSES)
        jars.append(dict(name=name, role=roles[name], sha256=digest, source_path=path, licenses=licenses))
    if {entry["name"] for entry in jars} != set(roles) or len(jars) != 4:
        raise RuntimeError("Expected four distinct outputs")
    return {"schema": 1, "version": version, "candidate_sha": candidate, "upstream_revision": upstream,
            "repository": os.getenv("GITHUB_REPOSITORY", "yevgmaksimovvv/LootProxyServer"),
            "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
            "toolchain": {"java": inputs["java"], "gradle": inputs["gradle"]},
            "integration_pins": pins["build"], "paper": pins["paper"]["build"],
            "upstream_dependencies": upstream_versions,
            "agent_inputs": {path.name: sha256(path) for path in libraries},
            "jars": jars}


def package(root, candidate, create):
    dist = root / "dist"
    inputs = json.loads((root / "native/build/distribution-inputs.json").read_text())
    libraries = [Path(path) for path in inputs["libraries"]]
    record = release_record(root, candidate, inputs, libraries)
    inventory(root, libraries)
    metadata = {RECORD: (json.dumps(record, indent=2, sort_keys=True) + "\n").encode(),
                NOTICE: (root / "scripts" / NOTICE).read_bytes()}
    expected = {Path(path).name for path in expected_artifacts(root) if path.startswith("dist/")}
    actual = {p.name for p in dist.iterdir()}
    if create:
        actual |= metadata.keys() | {"SHA256SUMS"}
    if actual != expected or any(p.is_symlink() for p in dist.iterdir()):
        raise RuntimeError("Unexpected release files")
    if create:
        for name, data in metadata.items():
            (dist / name).write_bytes(data)
    checksums = "".join(f"{sha256(dist / name)}  {name}\n" for name in sorted(expected - {"SHA256SUMS"}))
    metadata["SHA256SUMS"] = checksums.encode()
    if create:
        (dist / "SHA256SUMS").write_bytes(metadata["SHA256SUMS"])
    for name, data in metadata.items():
        if (dist / name).read_bytes() != data:
            raise RuntimeError(f"Incorrect {name}")
    verify_client(dist / RECORD, dist)
    print("PASS: four tested JARs, release manifest, checksums, licenses and 17 ALI supplements")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--create", action="store_true", help="Write metadata after validating the four JARs")
    args = parser.parse_args()
    package(ROOT, args.candidate_sha, args.create)
