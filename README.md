# LootProxyServer

Experimental Paper → Fabric/JEI loot-table bridge for Minecraft 26.3 (Java 25).

**Status:** development preview; not yet approved for production. It coexists with JReiProxyServer, which handles recipes rather than loot.

## Installation (after successful validation)
- Paper: copy the server jar to plugins/ and restart.
- Fabric: copy the client jar to mods/ alongside Fabric API and JEI. No Advanced Loot Info dependency.
- Connect to the server. In JEI, press R on a drop to see the Server mob drops category (if the table includes it). Spawn eggs act as inputs for vanilla entities.
- No changes to loot tables, inventories, or gameplay. No commands or operator privileges needed on the client.

## Scope
Exports the live Minecraft loot-table registry (after datapack overrides), not files from a guessed datapack path. The client follows nested tables and expands item tags, shows possible base items and marks conditional entries. Custom entity tables in any namespace with entity/ or entities/ paths are included. Unknown entry types or item transformations are not evaluated; results are possibilities, not computed probabilities. A missing result is not proof an item never drops. Command-generated drops, dynamically assigned tables on particular mobs, and plugin event modifications are not inferred. No Folia support claimed.

Protocol v1: serverbound lootproxy:request_v1 (empty); clientbound lootproxy:chunk_v1 (big-endian total and index, then raw bytes). A bounded gzip UTF-8 JSON object maps loot-table identifiers to registry-encoded JSON tables. At most 4 MiB compressed and 32 MiB decompressed. Bukkit-compatible messages under 32 KiB. Server sends a cached snapshot only on request, rate-limited per player, and refreshes the cache on resource reload; reconnect to obtain refreshed data. Client clears visible loot pages on disconnect and discards stale connection results.

## Build
Requires JDK 25 and Gradle 9.7.1. Run separately:
```sh
gradle -p server build
gradle -p client build
gradle -p common test
```
See GitHub Actions for build/test status. The separate smoke job boots an isolated Paper server and a Fabric client under Xvfb with JEI and MezzConfig, then checks real loot synchronization and JEI runtime registration. A successful build alone is not an end-to-end test.

## References
- https://github.com/VanillaChan6571/JReiServerProxy (Paper NMS and custom payload approach)
- https://github.com/yanny7/AdvancedLootInfo (loot registry and JEI lifecycle)
- https://github.com/mezz/JustEnoughItems (JEI API)
