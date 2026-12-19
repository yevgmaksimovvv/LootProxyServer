# LootProxyServer

[![Build & integration](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/yevgmaksimovvv/LootProxyServer?include_prereleases)](https://github.com/yevgmaksimovvv/LootProxyServer/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Independent [Advanced Loot Info](https://github.com/yanny7/AdvancedLootInfo) server support for Paper. The bridge reads the active Minecraft loot registry, including datapack overrides, and sends ALI's original loot tree to Fabric clients. The upstream mod provides the JEI interface, probability calculations, conditions and tooltips.

## Compatibility

| Component | Version |
| --- | --- |
| Minecraft / Paper | 26.3 |
| Java | 25 |
| Advanced Loot Info | 2.7.0 |
| Advanced Core Info | 1.7.0 |
| Fabric Loader | 0.19.5 |
| Fabric API | 0.168.0+26.3 |
| JEI | 31.24.0.132 |
| MezzConfig | 0.7.1 |

Tested alongside [JReiProxyServer 26.3.1](https://github.com/VanillaChan6571/JReiServerProxy).

## Installation

Download the matching release or [CI artifact](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml).

**Paper server**

1. Stop the server. Remove the old LootProxyServer plugin if upgrading from 0.1.0.
2. Place `LootProxyNative-0.2.0-rc.2.jar` in `plugins/` and `LootProxyAccess-0.2.0-rc.2.jar` in `lib/` (not in `plugins/`).
3. Add the Java agent to the server's JVM arguments, before `-jar`:

```sh
java -javaagent:lib/LootProxyAccess-0.2.0-rc.2.jar -jar paper.jar nogui
```

Keep existing JVM memory arguments. The agent and plugin must come from the same build.

**Fabric client**

Install the matching `AdvancedLootInfo-fabric-26.3-2.7.0.jar` and `AdvancedCoreInfo-fabric-26.3-1.7.0.jar`, [Fabric API](https://modrinth.com/mod/fabric-api), [JEI](https://modrinth.com/mod/jei) and its dependencies in `mods/`. Remove LootProxyClient 0.1.0 if installed.

Join the server and use ALI's normal JEI categories. No commands or operator privileges are required. Reconnect after reloading datapacks.

## Scope

- Vanilla and datapack loot tables, nested references, weighted entries and conditional probabilities are evaluated by ALI.
- Block, entity, gameplay and trade categories use the upstream ALI engine and client.
- Arbitrary plugin event-driven loot changes, command rewards and loader-specific integrations are not discovered automatically.
- The server exposes loot information to compatible connected clients. Do not deploy where loot rules must remain secret.
- Paper 26.3 is the supported target. Folia and other Minecraft versions are untested. The Java agent requires a full server restart.

## Development

### Build and unit tests

Use JDK 25 and Gradle 9.7.1. From the repository root, build the Paper plugin and agent without launching the game:

```sh
git clone https://github.com/yanny7/AdvancedLootInfo.git upstream
git -C upstream checkout c8818b43eb006f68c342e40096ff1efa3e120fd9
gradle -p upstream :aci:common:jar :ali:common:jar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native build --dependency-verification strict
```

The build runs Java tests and PMD, CPD and SpotBugs checks for project-owned code. The Paper plugin and agent are built in `native/build/libs/` and `native/agent/build/libs/`. The release workflow checks all JAR checksums, bundled class namespaces and retained license texts.

Run the script tests independently of the Java build with Python 3.11 or newer. Use `python3` in the command below if it points to a supported version:

```sh
python3.11 -m unittest discover -s scripts -p 'test_*.py' -v
```

### Isolated game integration on Ubuntu

The [integration workflow](.github/workflows/integration.yml) runs on Ubuntu 26.04 with the same JDK, Gradle and Python requirements. The graphical smoke test uses Xvfb with Mesa llvmpipe over EGL and Mesa Lavapipe for software Vulkan. Install the same packages as [CI](scripts/headless_graphics.py):

```sh
sudo apt-get update
sudo apt-get install xvfb xauth libgl1-mesa-dri libglx-mesa0 libegl1 libegl-mesa0 mesa-vulkan-drivers
```

On macOS arm64, the integration client's strict Gradle lock rejects `ca.weblite:java-objc-bridge:1.1`. Run the graphical smoke test on Ubuntu.

After the build above, build the Fabric mods and isolated server fixture:

```sh
gradle -p upstream :aci:fabric:shadowJar :ali:fabric:shadowJar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native smokeFixtureJar --dependency-verification strict
```

Use a disposable checkout. The harness creates or resets its owned `integration/server/run/` and `integration/client/run/` directories and automatically writes `eula.txt` with `eula=true` for the test server. Run it only if you accept the [Minecraft EULA](https://www.minecraft.net/en-us/eula). It starts an offline-mode Paper server bound to `127.0.0.1:25577`. Do not copy fixture settings to production servers.

```sh
python3 scripts/smoke.py
```

The harness launches the [pinned Paper 26.3 build 272](scripts/runtime-dependencies.json) with Java 25 and starts a Fabric client with the original ALI/ACI mods. It checks representative vanilla and datapack loot and villager trades through the original JEI index, including weighted and nested drops, quantities and stale entries. See the [integration coverage matrix](docs/integration-coverage.md) for the exact cases and limitations.

See [protocol](docs/protocol.md), [changelog](CHANGELOG.md), [CI design](docs/ci.md) and [CI workflow](.github/workflows/ci.yml). The 0.1.0 implementation remains available at [v0.1.0](https://github.com/yevgmaksimovvv/LootProxyServer/tree/v0.1.0).

## License

Not an official Minecraft product. Not approved by or associated with Mojang or Microsoft. LootProxyServer is also independent of the upstream ALI project.

[MIT](LICENSE). ALI and ACI are MIT-licensed projects by Yanny; their license is included in the server and agent artifacts.
