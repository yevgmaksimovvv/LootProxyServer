# Installation

## Install v0.2.0

1. Open [GitHub Releases](https://github.com/yevgmaksimovvv/LootProxyServer/releases) and select **v0.2.0**. If the tag is absent, use the [rc.3](#install-v020-rc3) or [rc.2](#install-v020-rc2) instructions for that exact kit. Save all seven assets together in an empty folder.

   | File | Destination |
   | --- | --- |
   | `LootProxyNative-0.2.0.jar` | Paper `plugins/` |
   | `LootProxyAccess-0.2.0.jar` | Server `lib/` |
   | `AdvancedLootInfo-fabric-26.3-2.7.0.jar` | Fabric `mods/` |
   | `AdvancedCoreInfo-fabric-26.3-1.7.0.jar` | Fabric `mods/` |
   | `SHA256SUMS`, `release-manifest.json`, `Architectury-MIT.txt` | Keep with the download |

2. Run `sha256sum -c SHA256SUMS` on Linux or `shasum -a 256 -c SHA256SUMS` on macOS in that folder. Stop if any of the six checks fails. A same-name Fabric JAR from another build can be incompatible.
3. Stop Paper and close Minecraft. Save the startup command, server files, configs, worlds, datapacks and client profile. Remove the old plugin, agent, agent argument and legacy companion. Copy the four verified JARs to the destinations above. Use Paper 26.3 build 272 and Java 25. Keep your memory flags and replace `paper.jar` with the actual filename.

   ```sh
   java -javaagent:lib/LootProxyAccess-0.2.0.jar -jar paper.jar nogui
   ```

4. Use a clean Minecraft 26.3 profile with the [listed Fabric dependencies](../README.md#compatibility). [Check both client JARs](distribution.md) before launching. Wait for `Native ALI snapshot ready`, run `/lootproxy status` and check for a complete snapshot. Join and verify a known server datapack override in JEI. See [status and recovery](operators.md) for missing entries.
5. Schedule [datapack reloads](#datapack-maintenance) during maintenance with players offline. The entire server can pause. Reconnect after a successful reload to refresh JEI.

### Roll back v0.2.0

Stop Paper and close Minecraft. Remove both 0.2.0 server JARs and the agent argument together. Restore the saved startup command, plugin set, configuration and matching client profile. Restore the saved world if reverting world or datapack changes. For a return to [rc.3](#install-v020-rc3), restore its Access argument and verify all four JARs against its own checksums. Restart Paper, confirm the previous snapshot and check the restored loot in JEI. For v0.1.0, restore its legacy companion instead.

## Install v0.2.0-rc.3

Use a complete rc.3 kit from one build. The [rc.2 prerelease](https://github.com/yevgmaksimovvv/LootProxyServer/releases/tag/v0.2.0-rc.2) remains available with its [own instructions](#install-v020-rc2). The rc.3 target is Paper 26.3 build 272 on Java 25 with the Fabric dependencies below.

1. In an empty directory, collect `LootProxyNative-0.2.0-rc.3.jar`, `LootProxyAccess-0.2.0-rc.3.jar`, `AdvancedLootInfo-fabric-26.3-2.7.0.jar`, `AdvancedCoreInfo-fabric-26.3-1.7.0.jar`, `release-manifest.json`, `Architectury-MIT.txt` and `SHA256SUMS`. Verify every listed checksum before copying files. [Distribution verification](distribution.md)

   ```sh
   # Linux
   sha256sum -c SHA256SUMS

   # macOS
   shasum -a 256 -c SHA256SUMS
   ```

2. Stop Paper. Back up the startup command, plugins, configs, worlds and client profile. Remove the old LootProxy plugin, agent and agent argument. Put rc.3 Native in `plugins/` and rc.3 Access in `lib/`. Use Java 25 and start from the server directory with the matching agent before `-jar`. Keep your JVM memory flags and substitute the actual Paper filename.

   ```sh
   java -javaagent:lib/LootProxyAccess-0.2.0-rc.3.jar -jar paper.jar nogui
   ```

3. Use a clean Minecraft 26.3 profile with Java 25 and Fabric Loader 0.19.5. With the game closed, install the two Fabric JARs from the verified kit and the same [Fabric API, JEI and MezzConfig versions](#install-on-paper-and-fabric) listed below. Run the [offline client checker](distribution.md) before launch.
4. Confirm `Native ALI snapshot ready` in the Paper log and inspect `/lootproxy status`. Join the server, wait for ALI to finish receiving data, and check JEI against a known server datapack override. [Status and recovery](operators.md)

### Datapack maintenance

`/minecraft:reload` can stall gameplay while Paper reloads datapacks and LootProxyServer rebuilds its snapshot on the server thread. Test the datapacks on a staging copy first. Schedule the change during maintenance, disconnect players and back up the datapacks before reloading. Wait for a new ready snapshot and check its generation and state with `/lootproxy status`. Reconnect a Fabric client and verify the changed JEI entries before reopening. If the rebuild fails, inspect the server log and restore or correct the datapack before reopening. [Reload measurements](reload-profile.md)

### Roll back rc.3

1. Stop Paper. Remove the rc.3 agent argument and both rc.3 server JARs. Restore the saved startup command, server plugins and configs, plus the saved world if reverting world or datapack changes.
2. To restore rc.2, use the verified rc.2 kit, including its matching Native and Access JARs, and restore the rc.2 agent argument shown below. Close Minecraft and restore the client profile with that kit's ALI and ACI JARs.

   ```sh
   java -javaagent:lib/LootProxyAccess-0.2.0-rc.2.jar -jar paper.jar nogui
   ```

3. Restart Paper and verify startup, the restored snapshot and the expected JEI entries from the restored Fabric profile. To remove the bridge entirely, leave its server JARs and agent argument out and remove the kit's ALI and ACI JARs from the client profile.

## Install v0.2.0-rc.2

Use the [rc.2 prerelease](https://github.com/yevgmaksimovvv/LootProxyServer/releases/tag/v0.2.0-rc.2) for the ALI bridge. Paper 26.3 is the supported target. The published rc.2 kit was smoke-tested on Paper 26.3 build 272 with Java 25. See the [build for the release tag](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/47719666424) and the [pinned runtime inputs](../scripts/runtime-dependencies.json).

### Verify the download

Download these four JARs and [SHA256SUMS](https://github.com/yevgmaksimovvv/LootProxyServer/releases/download/v0.2.0-rc.2/SHA256SUMS) from the same tag into an empty directory.

| File | Role | Destination |
| --- | --- | --- |
| `LootProxyNative-0.2.0-rc.2.jar` | Paper bridge plugin | Server `plugins/` |
| `LootProxyAccess-0.2.0-rc.2.jar` | Startup Java agent | Server `lib/` |
| `AdvancedLootInfo-fabric-26.3-2.7.0.jar` | Bundled ALI client and JEI integration | Client `mods/` |
| `AdvancedCoreInfo-fabric-26.3-1.7.0.jar` | Bundled ACI network and tooltip dependency | Client `mods/` |

Run the command for your OS inside that download directory.

```sh
# Linux
sha256sum -c SHA256SUMS

# macOS
shasum -a 256 -c SHA256SUMS
```

All four files must report `OK`. Keep the bundled ALI and ACI pair. The [same-name ACI 1.7.0 on Modrinth](https://api.modrinth.com/v2/version/2AGEDxxX) uses a different tooltip format.

### Install on Paper and Fabric

1. Confirm that your host lets you change JVM startup arguments and use `-javaagent`. Stop Paper. Back up the startup command, plugins, configs and worlds. Keep a copy of the previous client profile if upgrading.
2. Remove `LootProxyServer-0.1.0.jar` from the active server plugins if present. Copy Native to `plugins/` and Access to `lib/`. Use the matching server JARs from the verified kit.
3. Add the agent argument before `-jar` and start Paper from its server directory. Keep your existing JVM memory flags and replace `paper.jar` with your actual filename. Adding or removing the agent requires a full restart.

```sh
java -javaagent:lib/LootProxyAccess-0.2.0-rc.2.jar -jar paper.jar nogui
```

4. Create a clean Minecraft 26.3 client profile with Java 25 and Fabric Loader 0.19.5. Close the game while changing mods. Put the verified ALI 2.7.0 and ACI 1.7.0 JARs in its `mods/`, along with [Fabric API 0.168.0+26.3](https://modrinth.com/mod/fabric-api/version/MkVuWdxf), [JEI 31.24.0.132](https://modrinth.com/mod/jei/version/s5IfQyC6) and [MezzConfig 0.7.1](https://modrinth.com/mod/mezzconfig/version/26GXFp06). Remove any old `LootProxyClient-0.1.0.jar` and duplicate ALI/ACI JARs from the active profile. JReiProxyServer is an optional server recipe proxy.

### Verify the result

Wait for the server to publish the snapshot. Join with the Fabric profile and check the client log. This historical example comes from the rc.2 smoke test. Counts and timings depend on your datapacks and server.

```text
Paper   [ali] Processing 692 loot tables, 0 fake loot tables and 14 trades took 510ms
Paper   [LootProxyNative] Native ALI snapshot ready: 55665 compressed bytes, 3 chunks, 621 ms
Fabric  [ali] Data not ready. Requesting data from server (Attempt 1/3)
Fabric  [ali] Finished receiving data
```

Check JEI against a known server datapack override. To reproduce the [tagged smoke fixture](https://github.com/yevgmaksimovvv/LootProxyServer/blob/v0.2.0-rc.2/scripts/smoke.py#L28-L42), put its `pack.mcmeta` and both JSON tables in `world/datapacks/lootproxy-smoke/` on a disposable world, using the paths in the fixture. Enable the pack before joining. In JEI, look up recipes for a Nether Star and open ALI's entry for zombie drops. The fixture shows a 25% Nether Star drop and a guaranteed Diamond from a nested table. The vanilla Rotten Flesh entry is absent.

After changing a datapack, disconnect the client, reload the datapacks and wait for a new `Native ALI snapshot ready` line. Reconnect and verify the updated entry. No commands or operator privileges are required for players.

### Troubleshoot

| Symptom | Check |
| --- | --- |
| Paper fails to start | Check Java 25, the working directory, read access to Access and the agent's position before `-jar`. |
| Plugin disabled or snapshot unavailable | Read the first server exception. Check Paper's build and both server JAR checksums. Restart after correcting the setup and wait for a new ready line. |
| JEI entries empty at join | Check the exact client profile, dependency versions and both kit checksums. Look for ALI's request and receipt messages. If requests continue without receipt, compare client errors with the server log for the same join. |
| Entries stale after a datapack change | Confirm the new datapack is enabled and a new snapshot was published. Reconnect and check the affected item again. |
| Specific entries missing after receipt | Check the category and loot table, and inspect earlier ALI/ACI warnings such as `Failed to parse ... loot table ...` and `Only ... node(s) were encoded successfully`. A ready snapshot and a completed transfer can still contain partial data. |

The server's ALI config is `plugins/LootProxyNative/ali/ali_common.json`. [`hideDefaultBlockLoot`](https://github.com/yanny7/AdvancedLootInfo/blob/c8818b43eb006f68c342e40096ff1efa3e120fd9/ali/common/src/main/java/com/yanny/ali/configuration/AliConfig.java#L39-L47) defaults to `true` and hides simple self-dropping blocks. Set it to `false` to show these entries, then fully restart Paper and reconnect.

### RC.2 limitations

- Some special mob drops depend on ALI's supplemental loot resources, which the rc.2 server kit does not bundle. Enchantment tooltips can be missing on Paper 26.3 build 272. See [supplemental loot](https://github.com/yevgmaksimovvv/LootProxyServer/issues/35) and [enchantment tooltips](https://github.com/yevgmaksimovvv/LootProxyServer/issues/34).
- Changes made by arbitrary plugin events, command rewards and loader-specific integrations are outside the bridge's scope.
- Compatible connected players receive the loot data. Deploy only where those rules can be shared with players.

### Roll back

1. Stop Paper. Remove the rc.2 `-javaagent:lib/LootProxyAccess-0.2.0-rc.2.jar` argument, then remove the matching Access and Native JARs from `lib/` and `plugins/`. A missing Access JAR with the argument still present can stop the JVM before Paper starts.
2. Restore the saved startup command, server plugin set and configuration for the previous release. Restore its saved world if the rollback also reverts world or datapack changes. To remove the bridge entirely, leave both rc.2 JARs and the agent argument out.
3. Close Minecraft and switch back to the saved client profile matching the restored server plugins. For v0.1.0, use its own `LootProxyClient-0.1.0.jar` and compatible dependencies. If removing the bridge, remove the rc.2 ALI/ACI pair from the client profile.
4. Start Paper and verify it reaches normal startup. Join with the restored client profile and check the expected prior loot behavior. For removal, confirm there is no LootProxyNative snapshot and no rc.2 server loot transfer.
