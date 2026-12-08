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

The snapshot is built on startup and after resource reload. Requests use a round-robin queue; disconnects remove pending transfers. An accepted repeated request restarts the stream with the latest snapshot; requests within the cooldown are ignored. A successful rebuild publishes a new snapshot for subsequent accepted requests; already queued transfers keep their original frames until completion or an accepted retry. A failed rebuild discards the snapshot and pending transfers, and requests receive no snapshot until a successful rebuild. With no snapshot available, ALI can block JEI registration for up to three 30-second attempts per registration; JEI may repeat registration on recipe updates. Existing clients must reconnect after a successful reload; live JEI refresh is not guaranteed.

The shared four-frame budget is the aggregate server limit, not a per-player allowance. The benchmark measures original ALI/ACI + JEI synchronization at 1, 2, 5 and 10 simultaneous clients against both the ordinary integration datapack and an expanded synthetic fixture; see [performance.md](performance.md) for snapshot sizes, per-client timings, retries, fairness, tick impact and memory. These measurements are specific to the tested loopback CI environment and do not imply arbitrary concurrent capacity.

The 16 MiB compressed limit is a safety boundary, not a normal operating target or delivery guarantee. At ideal 20 TPS, five and ten simultaneous clients cannot finish a 16 MiB snapshot within the upstream 30-second request timeout; retries restart the stream. The boundary is covered by deterministic queue tests, not by sending a 16 MiB payload through the end-to-end client test.

The startup agent applies the pinned ALI/ACI access wideners before Minecraft defines its classes. Only the server-side plugin is installed in Paper's plugins directory.
