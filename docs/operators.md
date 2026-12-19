# Inspect the ALI snapshot

Run `/lootproxy status` in the server console or as an operator. The read-only command requires `lootproxy.status`, granted to operators by default. Ordinary Fabric ALI clients need no permission to request loot. The command never lists players, resource IDs, loot contents or stack traces.

Example with one invalid datapack override

```text
state=partial generation=4 buildMs=152 bytes=58635 registryTables=1447 supplements=16 overrides=1 knownSkips=1 pages=unknown upstreamSkips=unknown lastSuccess=2026-12-19T15:56:45Z failure=none activeTransfers=0 retries=0
```

| State | What to do |
| --- | --- |
| `complete` | The bridge published a snapshot without known resource skips. Check upstream warnings if expected entries are missing. |
| `partial` | The snapshot is available. Locate `Cannot parse fake loot` in the server log for the offending ID. Correct or remove the override, run `/minecraft:reload`, confirm the next generation and reconnect clients. |
| `unavailable` | Generation zero means the first build is pending. After a failed rebuild, the bridge clears the snapshot and all pending streams. Inspect `Native ALI snapshot unavailable` and the exception in the server log. Correct the cause and reload. For a linkage or access error, install a matching plugin and agent for the supported Paper version and fully restart the JVM. |

Each rebuild increments `generation`, including failures. `lastSuccess` is the UTC time of the latest publication, including a partial publication. `failure` identifies the current failure category. See the private server log for details. If startup disables the plugin, diagnose that error from the log before using the command.

`registryTables` counts gameplay loot table IDs. The bridge loads 17 informational supplements from the pinned ALI build. A higher-priority datapack file such as `data/minecraft/fake_loot/entities/wither.json` replaces its matching default for ALI only. A malformed override masks that default until corrected. `supplements` counts valid resources, including new IDs. `overrides` counts replaced defaults, including malformed replacements. `knownSkips` counts rejected datapack resources.

ALI filters pages and may skip nodes internally. Its public server interface provides no exact final page or internal skip count. Both fields report `unknown`. Review the corresponding generation's `[ali]` messages for `Processing`, `Failed to parse`, `Failed to write data`, `Failed to encode` and `node(s) were encoded successfully`. A successful publication alone cannot establish that a specific JEI entry exists.

`activeTransfers` counts queued streams across generations. Existing streams keep their frames after a successful reload. `retries` counts accepted repeat requests on the same connection since the latest build began. Cooldown rejections do not count. Disconnecting clears that player's request history. See [ALI transport](protocol.md) for limits and reconnect behavior.
