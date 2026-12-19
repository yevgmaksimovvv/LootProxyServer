# Interrupted ALI transfers

Use the [protocol and reconnect rules](protocol.md) when diagnosing stale results. A request accepted after a reload event but before publication still belongs to the previous snapshot. After a successful publication, reconnect to receive the new data. After a failed rebuild, wait for a successful publication before reconnecting.

## Limits

The bridge accepts up to **16 MiB of compressed snapshot data**. This ceiling says nothing about the time required to deliver that data. At 24 KiB per chunk, four shared frames carry at most 96 KiB of compressed data per tick, plus codec and packet overhead. START and DONE consume frame slots too. Paper 272 permits [1 MiB per outbound plugin message](https://github.com/PaperMC/Paper/blob/d749869f85d9477d43706ba7b2f76b4be2a9f5e5/paper-api/src/main/java/org/bukkit/plugin/messaging/Messenger.java#L20-L23). Changing the chunk size would require measuring bytes per tick and retesting the complete client path.

The deterministic capacity test models 685 frames for a full snapshot. At 20 TPS, five synchronized clients each receive 480 frames in 30 seconds. Restarting all five at each timeout prevents completion over three attempts. This is a modeled limit. It does not establish a safe player count.

## Isolated reproduction

On the Linux [integration setup](../README.md) with the pinned artifacts and graphics runtime, run these commands from the repository root. The test owns the same disposable run directories and loopback port as smoke. Use separate jobs or run them sequentially.

```sh
gradle -p native build smokeFixtureJar --dependency-verification strict
python3 -m unittest discover -s scripts -p transport_test.py
python3 scripts/transport.py
```

The test uses one Fabric client, first on the ordinary fixture and then with 1,536 extra tables. The server fixture delegates the actual request to the bridge listener and reads the queue, generation and compressed payload without modifying them. A client observer checks decoded START, consecutive chunk indices and DONE and compares the SHA-256 digest with both the published generation and the original ACI promise. Tag updates can [clear the current client receiver](https://github.com/yanny7/AdvancedLootInfo/blob/c8818b43eb006f68c342e40096ff1efa3e120fd9/ali/common/src/main/java/com/yanny/ali/mixin/MixinClientPlayNetworkHandler.java#L12-L18). The observer follows the promise captured at START.

| Phase | Check |
| --- | --- |
| Initial | Replay the first request immediately at the Paper listener. The duplicate must leave the accepted stream intact. Unit tests check one nanosecond before and exactly at the 10-second boundary. |
| Overlap | Dispatch a real reload after the first send tick with the stream pending. On the client, START precedes the reload tag update. The original stream may finish before publication. |
| Gap | Hold a real incoming request until Paper fires the reload event. Deliver it before the scheduled rebuild. The previous generation must still be queued at publication. |
| Channel | Remove the DONE registration from the test player's Paper channel set for one send tick. Require an empty queue, retained cooldown, a real [ACI timeout](https://github.com/yanny7/AdvancedLootInfo/blob/c8818b43eb006f68c342e40096ff1efa3e120fd9/aci/common/src/main/java/com/yanny/aci/manager/CoreClientRegistry.java#L293-L331) and a fresh START on retry. |
| Disconnect and reconnect | Kick the client with frames pending. Check that the queue and cooldown clear and the next connection receives the newest publication. |

Inspect `ci-diagnostics/transport/results.json`, `paper.log` and `fabric.log`. Times start at the first outbound request on the client. The first attempt ends at DONE or at the next request after timeout. The channel test allows one 500 ms polling interval for asynchronous network scheduling and requires the upstream timeout message. An interrupted connection has no completion time. These observations measure transport. JEI assertions and both failed-rebuild retry cycles run separately in the smoke fixture.
