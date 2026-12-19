# Integration coverage

The [smoke fixture](../scripts/smoke.py) runs against Paper 26.3 build 272 with original Fabric ALI/ACI and JEI. Each CI scenario runs on a minimal server with the bridge and test controller and on a separate server with JReiProxyServer 26.3.1 added. The [JEI probe](../integration/client/src/main/java/io/github/yevgmaksimovvv/lootproxy/test/JeiProbe.java) queries the live recipe manager by ingredient role and source and checks decoded ALI nodes.

| Category | Server fixture | Expected JEI result |
| --- | --- | --- |
| Entity | Override zombie; leave cow unchanged | Nether star at 25%, nested diamond at 100%; rotten flesh absent from zombie tree and output lookup. Cow beef at 100% entry chance. |
| Entity | Leave wither and creeper gameplay tables unchanged | The wither source has exactly one nether star in JEI OUTPUT. The creeper source has exactly one creeper head in OUTPUT and its decoded tooltip retains the attacker, creeper and `{powered:1b}` condition. |
| Block | Override iron ore; leave diamond ore unchanged | Three amethyst shards at 100%; raw iron absent from iron ore tree and output lookup. Diamond ore still indexed by diamond and its self-drop has a predicate flag. |
| Gameplay / chest | [Override buried treasure](../integration/fixtures/enchanted-treasure.json); leave desert pyramid unchanged | Echo shard at 100%; heart of the sea absent from buried treasure tree and output lookup. The sword with Sharpness III and the book with Protection IV each resolve in the chest's JEI OUTPUT. Check the enchantment component and the decoded tooltip name and level for both. Desert pyramid remains indexed by bone. |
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

Each run keeps one Paper server and one original ALI client process for its profile. Each successful connection has an observed new ALI request, a completed transfer and a new JEI runtime. It completes the phase assertions and disconnects before the next phase.

| Phase | Expected result |
| --- | --- |
| Initial | All parity assertions above. |
| Reconnect | All initial assertions again against the same snapshot. |
| Reload | A real resource reload changes the zombie's weighted drop to emerald at 25%; nether star is absent from both tree and index. Nested diamond and all other parity assertions are retained. |
| Supplement override | [Replace the wither supplement](../integration/fixtures/wither-override.json), reload and reconnect. JEI shows one emerald at the wither source and no star there. The server reports 17 supplements and one override. |
| Supplement removal | Delete the override, reload and reconnect. JEI shows one nether star at the wither source and no emerald there. The new server generation reports 17 supplements and zero overrides. |
| Reload burst | Apply and remove the wither override with no intervening login. Compare all framed channel IDs, lengths and bytes against the previous ordinary reload. The intermediate digest must change and the final digest must match. A fresh client session must find the default wither, changed zombie and all other expected JEI entries. |
| Failed rebuild | A test-only Paper plugin seeds an actual pending queue entry and invokes the bridge rebuild with the existing access-failure property set, on the same server tick. The old snapshot is empty and no pending frame is sent. The original client reconnects, exhausts all three ALI requests per JEI registration without receiving data and has no recipes (including hidden recipes) in the five tested ALI categories. |
| Recovery | Clear the injected failure, perform another real resource reload and reconnect; verify the changed zombie and all unaffected assertions again. |

The failure injection uses reflection against the existing private rebuild/queue boundary to make pending-transfer cleanup deterministic; it is not a malformed datapack or real access-agent crash. The fixture JAR is separate from all release artifacts. Successful reload and recovery exercise the actual Paper reload event; the failed rebuild exercises the actual rebuild method directly.

Focused queue tests exercise shared frame budget, exact cooldown boundary, accepted retry, generation isolation, disconnect cleanup, failed sends and clearing pending transfers. A separate [interrupted-transfer job](transport.md) exercises mid-stream reload, channel loss, retries and disconnects on both pack sizes. The performance matrix covers simultaneous connections. The upstream client has three 30-second request attempts per registration. Minimal Paper performs two separate logins while the snapshot is unavailable. JRei triggers two JEI registrations during one login. The fixture allows up to 240 seconds per login and checks the same two complete three-attempt series in each profile. It requires the ordered attempts, no received ALI data and a new empty JEI runtime after the second exhaustion.

## Reproduction and evidence

Follow the [Ubuntu setup](../README.md#isolated-game-integration-on-ubuntu) and run `LOOTPROXY_SMOKE_PROFILE=minimal python3 scripts/smoke.py` and `LOOTPROXY_SMOKE_PROFILE=jrei python3 scripts/smoke.py` in sequence. By default each command runs all phases. CI splits them between the required happy-path and failure-recovery jobs.

The integration artifacts contain per-profile Paper and Fabric logs, each phase result, the candidate and upstream commits, client JAR hashes and runtime verification. If the JRei profile logs REI display encoding warnings, the harness starts the same Paper build with JReiProxyServer as its only plugin and compares the distinct warning messages. The reproducer needs only a disposable Paper 272 server and the pinned JRei 26.3.1 plugin. Review `paper-jrei-control.log` for the startup warning messages.

Happy-path captures the open JEI zombie drop screen in each profile. The other assertions verify JEI ingredient indexing and decoded tooltip content. The visual presentation of the wither, creeper condition and enchanted entries still needs inspection in the corresponding JEI views.
