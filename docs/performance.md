# Performance baseline

Run on an isolated Linux runner after building the pinned upstream, bridge and smoke fixture. The performance harness prepares its own isolated world and does not depend on the ordinary smoke job:

```sh
gradle -p upstream :aci:common:jar :ali:common:jar :aci:fabric:shadowJar :ali:fabric:shadowJar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native build smokeFixtureJar
python3 scripts/performance.py
```

Fixture and client preparation run explicitly before the paired measurements; importing the harness has no side effects. The two real clients launch with prepared local Loom inputs in Gradle offline mode. Paper bootstrap remains a separate network dependency.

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

The evaluator consumes trials.json, network.json, environment.json and paper-build.json. It checks exact candidate and checkout, Paper 272 identity, the six counterbalanced trials, finite measurements and nonempty distributions, real server request evidence, decoded entries, same snapshot hash/size and observed two-client overlap. Missing or invalid evidence and an exhausted first upstream 30-second transfer window fail the performance job. evaluation.json distinguishes invalid, regression, inconclusive and pass.

Paired metrics cover startup/reload-to-ready, steady p95 MSPT and TPS loss, post-GC heap/RSS and process peak RSS; a calibrated budget must define the maximum paired median delta and maximum baseline range per metric for the same fixture/build identity. Noise beyond that range is inconclusive, not a pass. Without reviewed budgets the evaluator reports inconclusive explicitly and enforces evidence integrity and the transfer deadline only. Use --budget and --require-calibrated only after comparable historical data have been reviewed. Do not silently replace the reference on a regression.

Reference observations on ubuntu-26.04 / 20261129.15.1, Paper 26.3-272-d749869:

| Full benchmark run | Paired startup delta range (ms) | Paired reload delta range (ms) | Steady enabled p95 MSPT range | Slowest overlap (s) |
| --- | ---: | ---: | ---: | ---: |
| [48806426010](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48806426010/job/150058987976) | 2016–2511 | 508–990 | 0.565–0.813 | 0.710 |
| [48815312666](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48815312666/job/150090255360) | 2365–3951 | 1001–1924 | 0.579–0.648 | 0.722 |

The startup/reload absolute measurements differ significantly between runs on the same image, despite identical production code. These are preliminary references rather than calibrated regression budgets. A 20 TPS target implies a 50 ms tick budget; operational timeout margin is measured against the actual 30-second ALI request window. Validate reference repeatability and choose reviewed budgets before requiring calibrated pass; detailed independent 1/2/5/10-client and capacity work belongs to #16. Paired trials remain sequential on one runner.

The independent artifact audit [#48821341591](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48821341591/job/150110699474) verified identical fixture SHA-256 c5b3c0786d0c3a58c4041dd8c7ec8700e05dcce4278b243abcb32fccedc19b69, JDK 25.0.5.1, four vCPUs, identical JVM flags, 15-second windows and upstream revision in all three reference runs. However, the older main run used Intel Xeon 6975P-C (and older Paper evidence schema); the other two used AMD EPYC 7763. They are not three interchangeable calibrated references. In the two comparable AMD runs, median paired startup overhead was 2707/2839ms, reload 1281/1338ms, post-GC heap 5,434,688/4,522,144 bytes, post-GC RSS 19,676/9,328 KiB, p95 MSPT delta 0.034/0.044ms and timeout margin 29.278/29.340s. Retain the reference rather than inventing a cross-CPU budget. The evaluator matches image, CPU, JDK, upstream, flags and fixture for any reviewed calibrated budget; the operational gate additionally rejects an enabled median p95 MSPT of at least 50ms when baseline is within its tick budget. A saturated baseline is inconclusive. Broader performance calibration remains dependent on comparable reference/holdout evidence, not merely a green functional benchmark.
