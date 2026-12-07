# ALI transport

LootProxyServer uses the upstream Advanced Loot Info 2.7.0 protocol without adding a client-side protocol or recipe category. The server builds the ALI tooltip, loot and trade data from the live registry; the original ALI client decodes it.

| Channel | Direction | Payload |
| --- | --- | --- |
| `ali:request_loot_data` | Client → server | Empty |
| `ali:loot_table_start` | Server → client | Chunk count (int) |
| `ali:loot_data_chunk` | Server → client | Chunk index (int), length-prefixed byte array |
| `ali:loot_table_done` | Server → client | Empty |

Payloads are encoded with the corresponding upstream stream codecs. Compressed bytes are resegmented to fit Paper's plugin-message size limit without changing their order or content.

| Limit | Value |
| --- | --- |
| Chunk data | 24 KiB |
| Compressed snapshot | 16 MiB |
| Request interval | 10 seconds per player |
| Transfer budget | 4 frames per server tick, shared across clients |

The snapshot is built on startup and after resource reload. Requests use a round-robin queue; disconnects remove pending transfers. An accepted repeated request restarts the stream with the latest snapshot; requests within the cooldown are ignored. A failed rebuild discards the snapshot and pending transfers. Existing clients reconnect after a successful reload. Large snapshots or many simultaneous clients may exceed the upstream client's request timeout.

The startup agent applies the pinned ALI/ACI access wideners before Minecraft defines its classes. Only the server-side plugin is installed in Paper's plugins directory.
