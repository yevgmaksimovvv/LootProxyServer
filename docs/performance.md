# Performance baseline

Run on an isolated Linux runner after building the pinned upstream and bridge and running the ordinary smoke test:

```sh
python3 scripts/smoke.py
python3 scripts/performance.py
```

The CI job uploads `performance-evidence` with the exact checkout SHA, software/runner metadata, paired trial measurements, tick and RSS samples, server and client logs, snapshot-size measurements, network measurements, and a generated report. The regular integration and distribution tests remain required.

## Fixtures

The benchmark measures three distinct snapshots:

- **Vanilla-only registry:** a separate Paper world with only the vanilla datapack enabled.
- **Ordinary integration fixture:** the repository's existing datapack fixture, covering entity, block, chest, fishing and villager-trade overrides. Its snapshot size is measured during the benchmark and cross-checked against the ordinary end-to-end smoke run.
- **Expanded synthetic fixture:** the integration fixture plus 1,536 deterministic chest tables, each with sixteen seeded weighted item entries and counts. This is a controlled stress fixture, not a real map or a claim about typical production data.

The benchmark records compressed bytes, chunk count and ALI snapshot build time for each fixture. The vanilla-only measurement is a separate single server startup. The ordinary fixture is used for the paired baseline/enabled trials; the expanded fixture is measured after a live datapack update and resource reload in the final enabled trial.

## Method

The same saved flat world is cloned for three alternating pairs of Paper 26.3 build 272 trials. The baseline omits the bridge and Java agent only. Baseline and enabled trials use the same ordinary integration datapack and recipe proxy, with JDK 25 and 1–3 GiB server heap. In the final enabled trial, the expanded synthetic tables are added to the active datapack and measured after a real resource reload. The benchmark measures startup to the Paper load event and first tick or snapshot publication, resource reload to the reload event and first tick or snapshot publication, and the bridge's own logged snapshot build time. Resource reload event time includes command polling and the vanilla reload, but excludes the subsequent bridge rebuild. No production code is instrumented.

Paper tick-end events record raw tick duration, timestamp, tick number, used Java heap and active transfer count. Linux samples server RSS and high-water RSS every 200 ms. Peak sampled used heap and process RSS high-water are distinguished from a post-GC used-heap/RSS reading (an estimate of live retention, not a heap-dump retained-size analysis). The explicit GC runs after the timed steady and reload windows; RSS includes native memory. Steady state is sampled for 15 seconds after a five-second warmup. Report nearest-rank p95/p99, median, maximum and observed tick rate.

The final enabled trial uses up to ten independent original Fabric clients with ALI 2.7.0, ACI 1.7.0 and JEI. It runs two fixture phases: the ordinary integration datapack and an expanded synthetic datapack containing 1,536 additional loot tables. Each phase runs four initial synchronization waves with 1, 2, 5 and 10 clients. Each selected client starts from a disconnected state; clients from earlier waves reconnect after logout, which clears the upstream ALI receiver and data promise. After the ordinary waves, the synthetic tables are added to the active datapack and a real Paper resource reload publishes the expanded snapshot before its four waves. The selected clients connect together, receive the live server snapshot, pass the full JEI parity probe, and are disconnected before the next wave. Client processes are launched as the concurrency level grows, so the one-client wave does not run nine idle game instances.

The client test driver observes the original ACI `activeDataPromise`; it does not replace the ALI sender, receiver, chunk reassembly or JEI integration. It records when the compressed snapshot future completes and when the JEI parity probe passes. The server fixture records each original request arrival. The report derives request-to-data completion, request-to-JEI-ready, per-client completion spread, request arrival skew, retry/timeout count, queue peak, server TPS/MSPT, heap and RSS. All clients in a wave must receive the same compressed byte count and SHA-256; the JEI probe independently checks representative probabilities, counts, conditions, categories and trades. The benchmark waits for the upstream `Finished receiving data` marker before disconnecting a client.

The concurrency waves are real original ALI/ACI + JEI initial registrations, not synthetic network clients or queue-only simulations. The 16 MiB boundary scenario below remains deterministic queue-only testing. Server heap and RSS measurements describe the Paper process, not the combined memory of the client processes. Client rendering is software-backed on the same loopback CI runner, so CPU contention and client-side polling can affect observed timings.

## Deterministic transfer envelope

`TransferCapacityTest` exercises the real queue and shared logical frame list, plus an actual 16 MiB splitter boundary case. At ideal 20 TPS, each tick can send four frames total. For compressed bytes B and C simultaneous clients, the lower bound is:

```text
ticks = ceil(C * (ceil(B / 24576) + 2) / 4)
```

The two additional frames are the upstream start and done messages.

| Compressed size | Frames per client | 1 client | 2 clients | 5 clients | 10 clients |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 MiB | 45 | 0.60 s | 1.15 s | 2.85 s | 5.65 s |
| 8 MiB | 344 | 4.30 s | 8.60 s | 21.50 s | 43.00 s |
| 16 MiB | 685 | 8.60 s | 17.15 s | 42.85 s | 85.65 s |

These are ideal queue bounds, not network throughput measurements. The upstream client retries after a 30-second timeout, up to three attempts; a retry restarts the stream. At 16 MiB, two simultaneous clients fit within one ideal timeout window, while five and ten do not. Three clients require 25.70 seconds, leaving little margin. In the 30-second simulation, five clients receive 480 frames each per attempt and ten receive 240; three synchronized attempts still do not complete the snapshot. Lower TPS, connection setup, decode latency and competing requests reduce this envelope. Do not equate the 16 MiB safety limit with a supported concurrent capacity.

## Interpretation

Use the generated paired-trial report for measured variability and `network.json` for per-client results. CI hardware, software rendering, loopback transport, an idle flat world, finite fixture complexity and short sampling windows limit generalization. The measured 1/2/5/10-client envelope applies only to the tested ordinary and expanded snapshots and CI environment; it is not a production load test or a guarantee for arbitrary datapacks, maps, plugin behavior, network latency or slower servers. No wall-clock performance threshold is asserted. An overlapping-request or integrity failure is reported rather than silently relaxing the test.

Before changing the sender, compare real deployed snapshot sizes and request concurrency with the measured results and upstream timeout. Consider a separately reviewed scheduling or retry strategy only if measured workload justifies it.
