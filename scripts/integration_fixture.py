"""Explicit isolated integration fixture preparation shared by both game harnesses."""
from dataclasses import dataclass
import json
import os
import pathlib
import shutil
import time

from ci_runtime import MANIFEST, resolve_mod, verify

MARKER = ".lootproxy-ci-owned"


@dataclass(frozen=True)
class Fixture:
    server: pathlib.Path
    client: pathlib.Path
    pack: pathlib.Path
    plugins: pathlib.Path
    agent: pathlib.Path
    fixture_jar: pathlib.Path
    version: str


def reset_owned_directory(path, root):
    root, path = root.resolve(), path.absolute()
    if path == root or not path.is_relative_to(root) or path.resolve() != path:
        raise RuntimeError(f"Refusing unsafe fixture directory: {path}")
    if path.exists():
        marker = path / MARKER
        if not path.is_dir() or marker.is_symlink() or not marker.is_file() or marker.read_text() != "LootProxy CI fixture\n":
            raise RuntimeError(f"Refusing to delete unowned directory: {path}")
        shutil.rmtree(path)
    path.mkdir(parents=True)
    (path / MARKER).write_text("LootProxy CI fixture\n")
    return path


def signal_file(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(value)
    temporary.replace(path)


def prepare_fixture(root, server, client, *, jrei=True, bridge=True):
    started = time.monotonic()
    candidate = os.environ.get("LOOTPROXY_CANDIDATE_SHA")
    if os.environ.get("LOOTPROXY_RUNTIME_REQUIRED") == "1" or (root / MANIFEST).exists():
        if not candidate:
            raise RuntimeError("Candidate SHA required for runtime manifest")
        manifest = verify(root, candidate)
    else:
        manifest = None
    version = next(line.split("=", 1)[1] for line in (root / "native/gradle.properties").read_text().splitlines()
                   if line.startswith("releaseVersion="))
    agent = root / f"native/agent/build/libs/LootProxyAccess-{version}.jar"
    fixture_jar = root / "native/build/smoke-fixture/LootProxySmokeFixture.jar"
    if not fixture_jar.is_file():
        raise RuntimeError("Missing prebuilt smoke fixture; run gradle -p native build smokeFixtureJar first")
    reset_owned_directory(server, root)
    reset_owned_directory(client, root)
    (server / "eula.txt").write_text("eula=true\n")
    (server / "server.properties").write_text("online-mode=false\nwhite-list=false\nenforce-whitelist=false\nserver-ip=127.0.0.1\nserver-port=25577\nview-distance=3\nsimulation-distance=3\nspawn-protection=0\nlevel-type=minecraft:flat\ninitial-enabled-packs=vanilla,file/lootproxy-smoke\n")
    # Prevent first-launch screens from intercepting the test connection.
    (client / "options.txt").write_text("onboardAccessibility:false\nskipMultiplayerWarning:true\nenableVsync:false\nmaxFps:30\nrenderDistance:3\nsimulationDistance:5\n")
    # Prove datapack overrides actually reach JEI, not just vanilla tables.
    pack = server / "world" / "datapacks" / "lootproxy-smoke"
    (pack / "data/minecraft/loot_table/entities").mkdir(parents=True, exist_ok=True)
    (pack / "pack.mcmeta").write_text(json.dumps({"pack":{"description":"LootProxy CI fixture","min_format":[121,0],"max_format":[121,0]}}))
    (pack / "data/minecraft/loot_table/entities/zombie.json").write_text(json.dumps({
        "type":"minecraft:entity","pools":[
            {"rolls":1,"entries":[{"type":"minecraft:item","name":"minecraft:nether_star","weight":1},{"type":"minecraft:empty","weight":3}]},
            {"rolls":1,"entries":[{"type":"minecraft:loot_table","value":"lootproxy_test:gameplay/zombie_bonus"}]}
        ]
    }))
    bonus = pack / "data/lootproxy_test/loot_table/gameplay"
    bonus.mkdir(parents=True, exist_ok=True)
    (bonus / "zombie_bonus.json").write_text(json.dumps({
        "pools":[{"rolls":1,"entries":[{"type":"minecraft:item","name":"minecraft:diamond"}]}]
    }))

    # Other registry categories use distinct outputs so a client-side vanilla fallback cannot pass.
    def write_data(path, data):
        destination = pack / "data" / "minecraft" / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(data))


    def single_drop(path, context, item, count=1):
        entry = {"type": "minecraft:item", "name": item}
        if count != 1:
            entry["modifier"] = {"type": "minecraft:set_count", "count": count}
        write_data("loot_table/" + path + ".json", {
            "type": context, "pools": [{"rolls": 1, "entries": [entry]}]
        })


    single_drop("blocks/iron_ore", "minecraft:block", "minecraft:amethyst_shard", 3)
    single_drop("chests/buried_treasure", "minecraft:chest", "minecraft:echo_shard")
    single_drop("gameplay/fishing", "minecraft:fishing", "minecraft:prismarine_shard")
    # 26.3 resolves villager trades via the live trade_set / villager_trade registries.
    # Replace one existing level-2 farmer offer; leave level 1 and other offers intact.
    write_data("villager_trade/farmer/2/emerald_apple.json", {
        "gives": {"id": "minecraft:amethyst_shard", "count": 4},
        "max_uses": 16, "reputation_discount": 0.05,
        "wants": {"id": "minecraft:emerald", "count": 2}, "xp": 5
    })

    # Test alongside the recipe proxy used on Paper servers.
    plugins = server / "plugins"
    plugins.mkdir(exist_ok=True)
    if jrei:
        shutil.copy2(resolve_mod(root, "jrei", manifest), plugins)
    mods = client / "mods"
    mods.mkdir(exist_ok=True)
    if bridge:
        shutil.copy2(root / f"native/build/libs/LootProxyNative-{version}.jar", plugins)
    for module, name in (("aci", "AdvancedCoreInfo-fabric-26.3-1.7.0.jar"),
                         ("ali", "AdvancedLootInfo-fabric-26.3-2.7.0.jar")):
        shutil.copy2(root / "upstream" / module / "fabric/build/libs" / name, mods)
    for name in ("jei", "mezz"):
        shutil.copy2(resolve_mod(root, name, manifest), mods)
    print(f"FIXTURE prepared seconds={time.monotonic()-started:.3f}", flush=True)
    return Fixture(server, client, pack, plugins, agent, fixture_jar, version)
