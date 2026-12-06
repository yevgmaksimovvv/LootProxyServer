# Native Advanced Loot Info bridge (development)

This is an experimental alternative to LootProxyServer 0.1.0. It uses the original
Advanced Loot Info and Advanced Core Info common code, including its chance
evaluator and tooltip tree, rather than estimating probabilities in a new UI.

Pinned upstream: yanny7/AdvancedLootInfo@c8818b43eb006f68c342e40096ff1efa3e120fd9
(ALI 2.7.0 / ACI 1.7.0, Minecraft 26.3). The upstream MIT license is bundled.
Paper target: 26.3.build.272-stable; Java 25.

## Build
From the repository root, clone the upstream repository into `upstream`,
checkout the pinned commit, and run:
```sh
gradle -p upstream :aci:common:jar :ali:common:jar :aci:fabric:shadowJar :ali:fabric:shadowJar --no-daemon
gradle -p native build :agent:shadowJar --no-daemon
```

## Isolated test deployment
Do not use on production until both compilation and a Paper/Fabric connection
test pass. Place the native plugin JAR in `plugins/` and the separate agent
JAR outside that directory. Launch Paper using Java 25:
```sh
java -javaagent:lib/LootProxyAccess-0.2.0-dev.jar -jar paper.jar nogui
```
Install the matching upstream ACI and ALI Fabric JARs, Fabric API and JEI on the
client. Do not install the 0.1.0 companion client for this test.

## Scope
The bridge exposes the upstream ALI vanilla/datapack implementation and native
wire protocol. Arbitrary Paper plugin event-driven loot or trade changes and
loader-specific integrations are not represented automatically. The agent
applies upstream access rules at JVM startup; a full restart is necessary.
Compilation and runtime compatibility must be verified before release.
