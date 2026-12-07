# Integration coverage

The isolated Paper 26.3 + original Fabric ALI/ACI + JEI fixture in [smoke.py](../scripts/smoke.py) uses a generated datapack and JReiProxyServer 26.3.1. The [JEI probe](../integration/client/src/main/java/io/github/yevgmaksimovvv/lootproxy/test/JeiProbe.java) queries the actual recipe manager with item focuses and checks decoded ALI nodes, not a local loot evaluator.

| Category | Server fixture | Expected JEI result |
| --- | --- | --- |
| Entity | Override zombie; leave cow unchanged | Nether star at 25%, nested diamond at 100%; rotten flesh absent from zombie tree and output lookup. Cow beef at 100% entry chance. |
| Block | Override iron ore; leave diamond ore unchanged | Three amethyst shards at 100%; raw iron absent from iron ore tree and output lookup. Diamond ore still indexed by diamond and its self-drop has a predicate flag. |
| Gameplay / chest | Override buried treasure; leave desert pyramid unchanged | Echo shard at 100%; heart of the sea absent from buried treasure tree and output lookup. Desert pyramid remains indexed by bone. |
| Gameplay / fishing | Override the root fishing table | Prismarine shard at 100%; cod absent from the root tree and output lookup. Subtables are not independently asserted. |
| Trade | Override farmer level-2 apple offer; leave level 1 unchanged | 20 wheat → 1 emerald, 1 emerald → 6 bread, 2 emeralds → 4 amethyst shards. Check individual decoded trades and JEI input/output roles; wheat is not a farmer output, apple no longer appears as an offer. |

## Reference and limits

Upstream ALI/ACI is pinned to [c8818b43](https://github.com/yanny7/AdvancedLootInfo/tree/c8818b43eb006f68c342e40096ff1efa3e120fd9). Its [Fabric golden fixtures](https://github.com/yanny7/AdvancedLootInfo/tree/c8818b43eb006f68c342e40096ff1efa3e120fd9/ali/fabric/src/gametest/golden/default/advanced) provide the vanilla reference for these tables and farmer trades. The [26.3 vanilla trade data](https://github.com/misode/mcmeta/tree/26.3-data/data/minecraft/villager_trade/farmer) supplies the JSON schema and the overridden trade key.

- ALI's default configuration hides ordinary self-dropping blocks and splits plants and gameplay tables into separate JEI categories. This fixture uses nontrivial block drops and the chest/fishing categories. Other subcategories are not individually covered.
- ALI encodes item count expressions and a predicate flag; it does not transmit the raw condition/function lists on decoded item nodes. The count check uses the upstream expression's bounds. A predicate flag does not verify evaluation for every tool, enchantment or world state.
- ALI registers vanilla professions and wandering trader sets, resolving trade sets through the live registry. This fixture covers a replacement of an existing registry offer, not arbitrary plugin-modified merchant inventories, price adjustments, or random offer selection.
- Entry chance is ALI's displayed entry probability, not an observed drop frequency; rolls, conditional chance branches, luck, and every vanilla table are not exhaustively tested.
- This is representative coverage, not exhaustive parity. Concurrent network clients, other Minecraft versions, external maps, and arbitrary plugin rewards are outside this fixture.

## Lifecycle and failure recovery

The fixture uses the same Paper server and original ALI client process throughout. Each connection waits for its own JEI assertions and disconnect completion before the next phase.

| Phase | Expected result |
| --- | --- |
| Initial | All parity assertions above. |
| Reconnect | All initial assertions again against the same snapshot. |
| Reload | A real resource reload changes the zombie's weighted drop to emerald at 25%; nether star is absent from both tree and index. Nested diamond and all other parity assertions are retained. |
| Failed rebuild | A test-only Paper plugin seeds an actual pending queue entry and invokes the bridge rebuild with the existing access-failure property set, on the same server tick. The old snapshot is empty and no pending frame is sent. The original client reconnects, exhausts all three ALI requests per JEI registration without receiving data and has no recipes (including hidden recipes) in the five tested ALI categories. |
| Recovery | Clear the injected failure, perform another real resource reload and reconnect; verify the changed zombie and all unaffected assertions again. |

The failure injection uses reflection against the existing private rebuild/queue boundary to make pending-transfer cleanup deterministic; it is not a malformed datapack or real access-agent crash. The fixture JAR is separate from all release artifacts. Successful reload and recovery exercise the actual Paper reload event; the failed rebuild exercises the actual rebuild method directly.

Focused queue tests exercise shared frame budget, exact cooldown boundary, accepted retry, generation isolation, disconnect cleanup, failed sends and clearing pending transfers. Interruption mid-stream, network send failure and concurrent clients are not forced over the real transport. The upstream client has three 30-second request attempts per registration. JEI may restart registration on recipe updates during login; the failed-rebuild phase allows 240 seconds for two such cycles plus overhead and requires a completed empty JEI runtime, ordered exhausted request cycles and no received ALI data. It does not treat elapsed time as success.

The CI build and integration job is the source of execution results.
