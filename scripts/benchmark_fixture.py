"""Deterministic expanded datapack shared by the integration harnesses."""
import hashlib
import json
import random

EXTRA_TABLES = 1536
SEED = 10


def expand_fixture(pack):
    rng = random.Random(SEED)
    directory = pack / "data/lootproxy_perf/loot_table/chests"
    directory.mkdir(parents=True)
    items = ["diamond", "emerald", "iron_ingot", "gold_ingot", "amethyst_shard",
             "echo_shard", "nether_star", "prismarine_shard", "bone", "bread",
             "coal", "lapis_lazuli", "quartz", "copper_ingot", "redstone", "apple"]
    for i in range(EXTRA_TABLES):
        suffix = "".join(chr(97 + (i // 26**power) % 26) for power in (3, 2, 1, 0))
        entries = [{"type": "minecraft:item", "name": "minecraft:" + item,
                    "weight": rng.randrange(1, 1000),
                    "modifier": {"type": "minecraft:set_count", "count": rng.randrange(1, 65)}}
                   for item in rng.sample(items, len(items))]
        table = {"type": "minecraft:chest", "pools": [{"rolls": 1, "entries": entries}]}
        (directory / ("perf_" + suffix + ".json")).write_text(json.dumps(table))
    return fixture_digest(pack)


def fixture_digest(pack):
    digest = hashlib.sha256()
    for path in sorted(pack.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(pack)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()
