# LootProxyServer

[![Build & integration](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Independent [Advanced Loot Info](https://github.com/yanny7/AdvancedLootInfo) server support for Paper. The bridge reads the active Minecraft loot registry, including datapack overrides, and sends ALI's original loot tree to Fabric clients. The upstream mod provides the JEI interface, probability calculations, conditions and tooltips.

**[Download from GitHub Releases](https://github.com/yevgmaksimovvv/LootProxyServer/releases)** · [Install and verify v0.2.0](docs/install.md#install-v020). Choose the release marked `v0.2.0` and download all seven files from that release together. For earlier builds, follow the [rc.3](docs/install.md#install-v020-rc3) or [rc.2](docs/install.md#install-v020-rc2) guide. [v0.1.0](https://github.com/yevgmaksimovvv/LootProxyServer/releases/tag/v0.1.0) is the incompatible legacy line with a separate server plugin and client mod.

Players can look up drops from the connected server in JEI, including chance and conditions from server datapacks. Crafting recipe sync is separate. A local loot viewer alone cannot read those server overrides.

[Report a bug or request a feature](https://github.com/yevgmaksimovvv/LootProxyServer/issues/new/choose) · [Contribute](CONTRIBUTING.md) · [Report a vulnerability privately](SECURITY.md)

![JEI Entity Drops for a zombie with a nether star and a nested diamond drop](docs/images/jei-zombie.png)

[In-game capture](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/50510366240/job/155853986692) from a development build on Paper 26.3 build 272 with Fabric ALI 2.7.0, ACI 1.7.0 and JEI 31.24.0.132. The [test datapack](scripts/integration_fixture.py) gives this zombie a 25% chance of dropping a nether star and a guaranteed diamond. These custom drops come from the server.

## Compatibility

Use Paper 26.3 build 272 with Java 25. The bridge checks its target and the plugin and agent fingerprints at startup.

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

The second integration profile adds [JReiProxyServer 26.3.1](https://github.com/VanillaChan6571/JReiServerProxy), an optional recipe proxy.

## Installation

Follow the [v0.2.0 installation, verification and rollback guide](docs/install.md#install-v020). On Paper, install Native in `plugins/` and Access in `lib/`. Add Access as a Java agent before `-jar` and fully restart the server.

On Fabric, use the bundled `AdvancedLootInfo-fabric-26.3-2.7.0.jar` and `AdvancedCoreInfo-fabric-26.3-1.7.0.jar` together with the dependencies in the compatibility table. The same-name ACI 1.7.0 from Modrinth uses a different tooltip format.

[Verify the exact client pair and distribution](docs/distribution.md) before launch. See [server startup and snapshot status](docs/operators.md) for plugin and agent checks, partial data and recovery.

**Datapack reloads can pause the entire server.** During `/minecraft:reload`, LootProxyServer rebuilds its loot snapshot on the server thread. A [shared-host test of rc.3](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/50627663404) with ten clients recorded a 70.2-second tick and a 24.4-second rebuild. These timings are examples, not upper bounds. The cause of the full tick was not isolated. Test your datapacks on staging, schedule reloads in a maintenance window with players disconnected, and verify the new snapshot and affected JEI entries before reopening. [Measurement record](https://github.com/yevgmaksimovvv/LootProxyServer/issues/56#issuecomment-7878921003)

## Scope

- Vanilla and datapack loot tables, nested references, weighted entries and conditional probabilities are evaluated by ALI.
- Block, entity, gameplay and trade categories use the upstream ALI engine and client.
- Arbitrary plugin event-driven loot changes, command rewards and loader-specific integrations are not discovered automatically.
- The server exposes loot information to compatible connected clients. Do not deploy where loot rules must remain secret.
- Folia and other Minecraft versions are untested. A successful transfer can still contain partial data. Check [snapshot status](docs/operators.md) and the [integration coverage matrix](docs/integration-coverage.md).

## Development

### Build and unit tests

Use JDK 25 and Gradle 9.7.1. From the repository root, build the Paper plugin and agent without launching the game:

```sh
git clone https://github.com/yanny7/AdvancedLootInfo.git upstream
git -C upstream checkout c8818b43eb006f68c342e40096ff1efa3e120fd9
gradle -p upstream :aci:common:jar :ali:common:jar :aci:fabric:shadowJar :ali:fabric:shadowJar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native build --dependency-verification strict
```

The build checks Native and Fabric tooltip codecs in separate JVMs and runs Java tests and PMD, CPD and SpotBugs checks for project-owned code. The Paper plugin and agent are built in `native/build/libs/` and `native/agent/build/libs/`. The build checks JAR checksums, bundled class namespaces and retained license texts. Maintainers follow the [local release procedure](docs/distribution.md#verify-and-publish-a-candidate).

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

After the build above, build the isolated server fixture:

```sh
gradle -p native smokeFixtureJar --dependency-verification strict
```

Use a disposable checkout. The harness creates or resets its owned `run/` and `jrei-control/` directories under both `integration/server/` and `integration/client/` and automatically writes `eula.txt` with `eula=true` for the test server. Run it only if you accept the [Minecraft EULA](https://www.minecraft.net/en-us/eula). It starts an offline-mode Paper server bound to `127.0.0.1:25577`. Do not copy fixture settings to production servers.

```sh
LOOTPROXY_SMOKE_PROFILE=minimal python3 scripts/smoke.py
LOOTPROXY_SMOKE_PROFILE=jrei python3 scripts/smoke.py
```

The harness launches the [pinned Paper 26.3 build 272](scripts/runtime-dependencies.json) with Java 25 and starts a Fabric client with the original ALI/ACI mods. It checks representative vanilla and datapack loot and villager trades through the original JEI index, including weighted and nested drops, quantities and stale entries. See the [integration coverage matrix](docs/integration-coverage.md) for the exact cases and limitations.

See the [protocol](docs/protocol.md), [changelog](CHANGELOG.md), [CI workflow and evidence](docs/ci.md), [performance methodology](docs/performance.md#method) and [integration coverage](docs/integration-coverage.md).

## License

Not an official Minecraft product. Not approved by or associated with Mojang or Microsoft. LootProxyServer is also independent of the upstream ALI project.

[MIT](LICENSE). ALI and ACI are MIT-licensed projects by Yanny; their license is included in the server and agent artifacts.
