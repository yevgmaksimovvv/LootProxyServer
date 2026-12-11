# Performance baseline

Run on an isolated Linux runner after building the pinned upstream, bridge and smoke fixture. The performance harness prepares its own isolated world and does not depend on the ordinary smoke job:

```sh
gradle -p upstream :aci:common:jar :ali:common:jar :aci:fabric:shadowJar :ali:fabric:shadowJar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native build smokeFixtureJar
python3 scripts/performance.py
```

Fixture and client preparation run explicitly before the paired measurements; importing the harness has no side effects. The paired benchmark prepares the pinned Loom launch graph once, then starts independent Java processes with unique usernames and game directories. No Gradle invocation is required for each client launch. Paper bootstrap remains a separate network dependency.

The CI job uploads `performance-evidence` with the exact checkout SHA, software/runner metadata, paired trial measurements, tick and RSS samples, server and client logs, and a generated report. The regular integration and distribution tests remain required.

## Method

The performance fixture extends the existing registry fixture with 1,536 chest tables, each with sixteen seeded, weighted item entries and counts. The same saved flat world is cloned for three alternating pairs of Paper build 272 trials (the same independently pinned and verified runtime as smoke); the baseline omits the bridge and Java agent only. Both run the same measurement fixture and recipe proxy, with JDK 25 and 1–3 GiB heap. The benchmark measures startup to the Paper load event and first tick or snapshot publication, resource reload to the reload event and first tick or snapshot publication, and the bridge's own logged snapshot build time and compressed bytes/chunks. Resource reload event time includes command polling and the vanilla reload, but excludes the subsequent bridge rebuild. No production code is instrumented.

Paper tick-end events record raw tick duration, timestamp, tick number and used Java heap. Linux samples RSS and high-water RSS every 200 ms. Peak sampled used heap and process RSS high-water are distinguished from a post-GC used-heap/RSS reading (an estimate of live retention, not a heap-dump retained-size analysis). The explicit GC runs after the timed steady and reload windows; RSS includes native memory. Steady state is sampled for 15 seconds after a five-second warmup. Report nearest-rank p95/p99, median, maximum and observed tick rate. The final enabled trial also records idle ticks with two connected clients, then one and two simultaneous explicit ALI requests from original Fabric clients after cooldown. Both clients must first pass the full JEI parity probe; the explicit requests use the upstream network sender, original receiver and decoder, compare complete compressed data hashes, and validate known decoded entries. Snapshot identity and queue depth are observed at tick end to establish actual overlap. The explicit test driver mirrors the upstream 30-second/three-attempt policy; it is not an independent JEI registration benchmark.

## Deterministic transfer envelope

`TransferCapacityTest` uses the real queue and shared logical frame list, plus an actual 16 MiB splitter boundary case. At ideal 20 TPS, each tick can send four frames total. For compressed bytes B and C simultaneous clients, the lower bound is ceil(C × (ceil(B / 24576) + 2) / 4) ticks, divided by TPS.

| Compressed size | Frames | 1 client | 5 clients | 10 clients |
| --- | ---: | ---: | ---: | ---: |
| 1 MiB | 45 | 0.60 s | 2.85 s | 5.65 s |
| 8 MiB | 344 | 4.30 s | 21.50 s | 43.00 s |
| 16 MiB | 685 | 8.60 s | 42.85 s | 85.65 s |

These are simulated ideal bounds, not network throughput measurements. At 16 MiB, five simultaneous clients each receive only 480 frames before the 30-second retry deadline, and synchronized retries restart their streams. Three attempts do not guarantee eventual success. At 20 TPS, two near-limit clients have an ideal 17.15-second lower bound; three require 25.70 seconds, leaving little margin. Lower TPS, connection setup, decode latency and competing requests reduce that envelope. Do not equate the 16 MiB safety limit with a supported concurrent capacity.

## Interpretation

Use the generated paired-trial report for measured variability and the network JSON for the actual tested envelope. CI hardware, software rendering, loopback transport, idle flat world, finite fixture complexity, and short sampling windows limit generalization. No wall-clock performance threshold is asserted. An overlapping-request or integrity failure is reported rather than silently relaxing the test. Before changing the sender, investigate whether real snapshots approach the timeout envelope; consider a separately reviewed scheduling or retry strategy only if measured workload justifies it.

## Regression evidence policy

The mandatory benchmark evaluator consumes trials.json, network.json, environment.json and paper-build.json. It validates exact candidate/checkout, Paper build, six counterbalanced trials, finite measurements and nonempty distributions, real server requests, decoded entries, same snapshot hash/size and actual two-client overlap. The overlap count must be exactly two integer queue entries. Each request wave must identify the expected real clients, mapping the `perf-<username>` project names to the server's login names. Every request is matched to the corresponding recorded send attempt and must occur within its send/completion interval. Transfer duration is recomputed from integer millisecond timestamps and must equal the reported duration; missing or inconsistent data fail closed. Missing or invalid evidence, an exhausted first upstream 30-second request window, or an enabled median p95 MSPT of at least 50ms when baseline is within its tick budget fail the job. A saturated baseline is explicitly inconclusive.

Valid evidence without an operational regression is explicitly uncalibrated (inconclusive), not a calibrated performance pass. Historical paired-budget calibration/enforcement, including reviewed budget files and environment/noise policy, belongs to [#16](https://github.com/yevgmaksimovvv/LootProxyServer/issues/16), not the CI reliability acceptance in #15. All paired measurements and operational checks remain required.

The [reference audit](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48821341591/job/150110699474) confirmed identical fixture digest, JDK, upstream and JVM flags, but different Intel and AMD runner CPU models. The two comparable AMD runs measured median paired startup overhead of 2707/2839ms, reload 1281/1338ms, p95 MSPT delta 0.034/0.044ms and timeout margin 29.278/29.340s. These are references, not reviewed regression budgets. Do not compare historical timings across incompatible CPU/image identities or silently change the reference.

## Harness timing baseline (#16)

[Main CI run 48848760745](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48848760745/job/150209354170) completed the existing two-client benchmark at commit `e395650d367da40f9aae248961e865701999b316`. Harness time from the first fixture-preparation output to return was approximately 442 seconds (excludes earlier workflow setup); Gradle preparation took 29.943 and 11.684 seconds. The expanded fixture published 607,316 compressed bytes (25 chunks) on the final enabled trial; explicit single/overlapping transfers took 0.336/0.593/0.668 seconds, all on the first attempt. These are measurements of the existing fixture, not a 5/10-client capacity claim or a reviewed historical budget.

The instrumented baseline adds `phases.json` to the existing evidence artifact. Each phase is written atomically on entry and completion, including nested log waits and failures. Timings use a monotonic clock; logical copied file sizes exclude filesystem allocation and shared Gradle cache usage. The baseline intentionally retains the current sequential launch and waiting behavior. A later optimization must preserve the paired trial methodology and real client checks; compare like-for-like workload and runner identities separately from expanded concurrency coverage.

The candidate shared-runtime path exports the configured `runClient` Java launcher, JVM arguments, resolved classpath and program arguments from Loom after strict dependency verification. It shares prepared classpath/assets, not game state. Explicit transfer waves use one 110-second monotonic deadline (2.5 seconds scheduled start, three 30-second upstream attempts, decoding/diagnostics margin), and persist each observed completion before any stalled client can time out. The actual CI runs determine whether the candidate preserves parity and reduces preparation/launch cost; no measured improvement is claimed until comparable reports complete.
