# LootProxyServer

[![CI](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Show server-side mob drops in Just Enough Items (JEI) on a Paper server. LootProxyServer reads the server's loaded loot tables, including datapack overrides, and sends them to a companion Fabric mod.

## Compatibility

| Component | Supported version |
| --- | --- |
| Minecraft / Paper | 26.3 |
| Java | 25 |
| Fabric Loader | 0.19.5 |
| Fabric API | 0.168.0+26.3 |
| JEI | 31.24.0.132 |
| MezzConfig | 0.7.1 |

## Installation

Download both JARs from [Releases](https://github.com/yevgmaksimovvv/LootProxyServer/releases).

| Server | Client |
| --- | --- |
| Stop Paper. | Close Minecraft. |
| Place `LootProxyServer-0.1.0.jar` in `plugins/`. | Place `LootProxyClient-0.1.0.jar` in `mods/`. |
| Start Paper. | Install [Fabric API](https://modrinth.com/mod/fabric-api), [JEI](https://modrinth.com/mod/jei) and its required dependencies. Start Minecraft and join. |

Both components are required. Advanced Loot Info and Just Enough Resources are not required. LootProxyServer can be used alongside [JReiProxyServer](https://github.com/VanillaChan6571/JReiServerProxy), which synchronizes crafting recipes rather than loot.

## Usage

- Hover over an item in JEI and press **R** to open its recipes. Select **Server mob drops** to see loot sources.
- Hover over a vanilla mob's spawn egg and press **U** to browse its possible drops.
- Hover over the output slot to inspect the loot table identifier and recorded conditions or modifiers.
- Reconnect after a datapack reload to refresh the client-side index.

No commands, operator permissions or changes to gameplay are required.

## Features

- Reads live loot tables after datapack overrides have been applied.
- Supports nested loot-table references, item tags and grouped entries.
- Includes custom tables under `entity/` and `entities/`, in any namespace.
- Sends compressed, bounded snapshots only to clients requesting loot data.
- Clears visible loot entries when leaving a server.

## Limitations

The viewer lists **possible base items**, not guaranteed drops or exact drop probabilities. Conditions, weights and modifiers are shown as loot rules rather than evaluated against a simulated kill. Item transformations, plugin-generated drops, command-generated rewards and entity-specific runtime loot assignments are not fully represented. A missing entry is not proof that an item cannot drop.

All loaded loot tables may be sent to a client, including tables not displayed in JEI. Do not use the plugin if those tables must remain private. Folia and other Minecraft versions are not supported.

## Development

JDK 25 and Gradle 9.7.1 are required.

```sh
gradle -p common test
gradle -p server build
gradle -p client build
```

The server and client artifacts are written to their respective `build/libs/` directories. The [CI workflow](.github/workflows/ci.yml) also runs a Paper/Fabric/JEI integration test with a custom datapack.

See [protocol documentation](docs/protocol.md) for the wire format and lifecycle.

## License

[MIT](LICENSE)
