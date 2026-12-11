"""Fail on divergence between the canonical build/runtime pins and static declarations."""
from pathlib import Path
import re
from runtime_inputs import ROOT, load_dependencies


def validate(root: Path = ROOT):
    pins = load_dependencies()
    build = pins["build"]
    paper = pins["paper"]
    mc = paper["minecraft"]
    checks = {
        "native/build.gradle": [f"paperweight.paperDevBundle('{mc}.build.{paper['build']}-stable')"],
        "integration/client/build.gradle": [
            f"minecraft 'com.mojang:minecraft:{mc}'",
            f"implementation 'net.fabricmc:fabric-loader:{build['fabric_loader']}'",
            f"implementation 'net.fabricmc.fabric-api:fabric-api:{build['fabric_api']}'",
            f"id 'dev.architectury.loom' version '{build['loom']}'",
            f"compileOnly 'mezz.jei:jei-{mc}-common-api:{build['jei_api']}'",
        ],
        ".github/workflows/build.yml": [f"ref: {build['upstream_revision']}"],
        "README.md": [f"| Minecraft / Paper | {mc} |",
                      f"| Advanced Loot Info | {build['ali']} |",
                      f"| Advanced Core Info | {build['aci']} |",
                      f"| Fabric Loader | {build['fabric_loader']} |",
                      f"| Fabric API | {build['fabric_api']} |",
                      f"git -C upstream checkout {build['upstream_revision']}"],
    }
    for path in ("native/build.gradle", "native/agent/build.gradle", "integration/client/build.gradle"):
        checks.setdefault(path, []).append(f"JavaLanguageVersion.of({build['java']})")
    for path in (".github/workflows/build.yml", ".github/workflows/integration.yml",
                 ".github/workflows/performance-run.yml"):
        checks.setdefault(path, []).extend([f"java-version: '{build['java']}'",
                                           f"gradle-version: '{build['gradle']}'"])
    for path in ("scripts/ci_artifact.py", "scripts/check_dist.py", "scripts/integration_fixture.py",
                 "integration/client/build.gradle", ".github/workflows/build.yml", "README.md"):
        checks.setdefault(path, []).extend([f"AdvancedCoreInfo-fabric-{mc}-{build['aci']}.jar",
                                           f"AdvancedLootInfo-fabric-{mc}-{build['ali']}.jar"])
    for path, declarations in checks.items():
        content = (root / path).read_text(encoding="utf-8")
        for declaration in declarations:
            if declaration not in content:
                raise RuntimeError(f"Pin divergence in {path}: missing {declaration}")
    for path in (root / ".github").rglob("*.yml"):
        for ref in re.findall(r"^\s*(?:-\s*)?uses:\s+([^\s#]+)", path.read_text(), re.M):
            if not ref.startswith("./") and not re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref):
                raise RuntimeError(f"Unpinned external action in {path}: {ref}")
    print("Canonical pins match checked declarations; external actions use immutable SHAs.")


if __name__ == "__main__":
    validate()
