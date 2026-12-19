# ALI transport

LootProxyServer uses the upstream Advanced Loot Info 2.7.0 protocol without adding a client-side protocol or recipe category. The server builds the ALI tooltip, loot and trade data from the live registry; the original ALI client decodes it.

| Channel | Direction | Payload |
| --- | --- | --- |
| `ali:request_loot_data` | Client → server | Empty |
| `ali:loot_table_start` | Server → client | Chunk count (int) |
| `ali:loot_data_chunk` | Server → client | Chunk index (int), length-prefixed byte array |
| `ali:loot_table_done` | Server → client | Empty |

Payloads are encoded with the corresponding upstream stream codecs. The bridge resegments the compressed bytes in order. The tested 24 KiB chunk size bounds the data sent per tick. [Paper 272](https://github.com/PaperMC/Paper/blob/d749869f85d9477d43706ba7b2f76b4be2a9f5e5/paper-api/src/main/java/org/bukkit/plugin/messaging/Messenger.java#L20-L23) allows up to 1 MiB per outbound message. See [interruption tests and limits](transport.md).

| Limit | Value |
| --- | --- |
| Chunk data | 24 KiB |
| Compressed payload ceiling | 16 MiB |
| Request interval | 10 seconds per player |
| Transfer budget | 4 frames per server tick, shared across clients |

The snapshot is built on startup and after resource reload. Requests use a round-robin queue; disconnects remove pending transfers. An accepted repeated request restarts the stream with the latest snapshot; requests within the cooldown are ignored. A successful rebuild publishes a new snapshot for subsequent accepted requests; already queued transfers keep their original frames until completion or an accepted retry. A failed rebuild discards the snapshot and pending transfers, and requests receive no snapshot until a successful rebuild. With no snapshot available, ALI can block JEI registration for up to three 30-second attempts per registration; JEI may repeat registration on recipe updates. Existing clients must reconnect after a successful reload; live JEI refresh is not guaranteed. Large snapshots or many simultaneous clients may exceed the upstream client's request timeout.

The startup agent applies the pinned ALI/ACI access wideners before Minecraft defines its classes. Only the server-side plugin is installed in Paper's plugins directory.
