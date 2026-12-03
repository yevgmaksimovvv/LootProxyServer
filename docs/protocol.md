# Loot synchronization protocol v1

The server snapshots the active loot-table registry using Minecraft's registry-aware JSON codec. The client receives the snapshot and builds an entity loot index for JEI. It does not execute loot functions or simulate drops.

## Channels

| Channel | Direction | Payload |
| --- | --- | --- |
| `lootproxy:request_v1` | Client to server | Empty |
| `lootproxy:chunk_v1` | Server to client | Frame count (4 bytes), frame index (4 bytes), compressed data |

Integers use big-endian byte order. The frame index starts at zero. The data is a gzip-compressed UTF-8 JSON object, keyed by namespaced loot-table identifiers. Each value is the registry-encoded loot table. Every non-final frame carries exactly 24 KiB of compressed data.

| Limit | Value |
| --- | --- |
| Frame data | 24 KiB |
| Compressed snapshot | 4 MiB |
| Decompressed snapshot | 32 MiB |
| Minimum request interval per player | 10 seconds |
| Frames sent per server tick (global) | 4 |

The client rejects out-of-order, duplicate, malformed and oversized frames. The server refreshes its cached snapshot on resource reload; connected clients obtain the new snapshot after reconnecting. The client clears visible loot entries on disconnect.

## Validation

The CI smoke test starts a loopback-only Paper server with a datapack overriding the zombie loot table, then launches a Fabric client with JEI. The test queries JEI's recipe index to verify that the replacement drop is present and the vanilla drop is absent. Shared unit tests cover framing, nested references and cycles.
