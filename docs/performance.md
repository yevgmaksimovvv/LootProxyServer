# Performance baseline

Run on an isolated Linux runner after building the pinned upstream, bridge and smoke fixture. The performance harness prepares its own isolated world and does not depend on the ordinary smoke job:

```sh
gradle -p upstream :aci:common:jar :ali:common:jar :aci:fabric:shadowJar :ali:fabric:shadowJar -Pneoforge_enabled=false -Pforge_enabled=false
gradle -p native build smokeFixtureJar
python3 scripts/performance.py
```

Fixture and client preparation run explicitly before the paired measurements; importing the harness has no side effects. The paired benchmark prepares the pinned Loom launch graph once, then starts independent Java processes with unique usernames and game directories. No Gradle invocation is required for each client launch. Paper bootstrap remains a separate network dependency.

The CI job uploads `performance-evidence` with the exact checkout SHA, runner metadata, paired trial measurements, tick and RSS samples, and a generated report. On a stalled workload, look for partial `phases.json`, `diagnostics.json` and the harness exit code in the scenario's evidence artifact. The diagnostics contain phase and progress markers and resource samples. They omit raw server and client log dumps. The regular integration and distribution tests remain required.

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

### Current acceptance policy (#32)

The paired evaluation reports independent operational and statistical outcomes
with a status and reason. All hard checks remain required: exact candidate
and checkout, valid complete evidence, parity, matching payloads,
first-attempt deadlines, real overlap, the 50 ms tick budget, successful
harness exit and final cleanup. A saturated baseline fails operational
acceptance without attributing the slowdown to the bridge. Every capacity
leg (1/2/5/10) must succeed for both fixtures, with consistent fixture identity
across the matrix. Missing, invalid, failed, cancelled or unexpectedly
skipped legs fail closed.

| Operational | Statistical | Hosted merge gate | Controlled certification |
| --- | --- | --- | --- |
| PASS | PASS | PASS | Eligible |
| PASS | NOISY | PASS | Inconclusive |
| PASS | UNCALIBRATED | PASS | Inconclusive |
| PASS | REGRESSION | PASS | Fail; confirm on controlled hardware |
| FAIL / INVALID | Any | Fail | Fail |
| Any | INVALID | Fail | Fail |

The hosted operational-pass result is not statistical certification.
Historical comparison still runs using the unchanged hosted budget, reports
noise and apparent regression metrics separately and retains raw/evaluated
artifacts and both statuses in job summaries. When noise and apparent excess
coexist, the comparison remains NOISY; the excess is not hidden.

The two noisy observations from [CI 49540266759, attempt 1](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49540266759/attempts/1)
(Intel 8573C peak RSS range 82,140 KiB against 18,224 KiB) and
[attempt 2](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49540266759/attempts/2)
(AMD 9V45 p95 MSPT range 0.282997 ms) are preserved. Neither observed
a calibrated regression metric. Deterministic tests use the affected series
from the logs and independent fixtures for remaining measurements, not
replays of the original archived artifacts.

### Controlled certification and publication

The [Controlled performance certification workflow](../.github/workflows/performance-certification.yml)
is manual-only. Dispatch on the protected main ref with its full current
commit SHA. The default `publish: false` performs certification without
publishing. With `publish: true`, the workflow checks the version, tag and
current main SHA before building. The default `publication_mode: prerelease`
publishes a prerelease. Choose `stable` explicitly to publish a stable
version and mark it Latest.
The workflow builds once, verifies artifacts, requires both real integration
jobs and the hosted operational matrix, then runs the same paired workload
strictly on the approved controlled runner. Only calibrated statistical PASS
with operational PASS permits a certificate. Publication consumes the same
run's build artifact and certificate, revalidates the raw paired evidence
and checks candidate, runner, run ID and SHA-256 digests of the build manifest,
controlled budget and evidence. No rebuild or cross-run artifact substitution
occurs at publication.

Certification is currently unavailable. The separate
[controlled budget](performance-certification-budget.json) is deliberately
empty; preflight fails before requesting a self-hosted runner. Hosted
reference profiles are not controlled reference profiles. No automatic
release is published by ordinary CI.

To enable certification, repository administrators must:

1. Approve an isolated Linux runner with stable CPU/memory, fixed Ubuntu
   image and the existing JDK/Gradle/headless-graphics prerequisites.
   Set its versioned ImageVersion in the runner environment; reset the
   workspace and isolate workload between runs. Do not share production
   servers or personal machines.
2. Restrict the lootproxy-performance runner group and label
   lootproxy-performance to the trusted main workflow
   (performance-run.yml@refs/heads/main when called only by
   performance-certification.yml@refs/heads/main). Enforce the runner-group
   workflow allowlist at the GitHub organization/repository boundary; a
   repository-level label alone is not a security boundary. Do not register
   unrestricted self-hosted runners for public PR jobs. Configure the
   repository variable LOOTPROXY_CERTIFICATION_RUNNER to the exact approved
   runner name and protect main. Configure the performance-release
   environment for independent approval and main-only deployment.
3. Independently collect and review controlled reference series with exact
   runner identity, fixture, pinned software, candidate and raw evidence
   hashes. Commit a separately reviewed controlled budget with schema 1,
   approved runner_name and at least two distinct historical reference
   candidates per profile using the existing calibration formula.
   Do not copy shared-host profiles or calibrate on the release candidate
   to obtain a favorable result.

Only then dispatch certification for an exact main candidate. Any absent
runner, missing configuration, NOISY, UNCALIBRATED, REGRESSION, INVALID,
failed operational check or certificate mismatch prevents new publication.
Keep prior releases and immutable tags unchanged.

The [reference audit](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48821341591/job/150110699474) confirmed identical fixture digest, JDK, upstream and JVM flags, but different Intel and AMD runner CPU models. The two comparable AMD runs measured median paired startup overhead of 2707/2839ms, reload 1281/1338ms, p95 MSPT delta 0.034/0.044ms and timeout margin 29.278/29.340s. These are references, not reviewed regression budgets. Do not compare historical timings across incompatible CPU/image identities or silently change the reference.

## Historical evidence

These observations apply to the listed commits and runner profiles. For the later PR #30 and incomplete main results, see the [CI history](ci.md#historical-evidence). Hosted timing comparisons are separate from [controlled certification](#controlled-certification-and-publication).

### Harness timing baseline (#16)

[Main CI run 48848760745](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48848760745/job/150209354170) completed the existing two-client benchmark at commit `e395650d367da40f9aae248961e865701999b316`. Harness time from the first fixture-preparation output to return was approximately 442 seconds (excludes earlier workflow setup); Gradle preparation took 29.943 and 11.684 seconds. The expanded fixture published 607,316 compressed bytes (25 chunks) on the final enabled trial; explicit single/overlapping transfers took 0.336/0.593/0.668 seconds, all on the first attempt. These are measurements of the existing fixture, not a 5/10-client capacity claim or a reviewed historical budget.

The instrumented baseline adds `phases.json` to the existing evidence artifact. Each phase is written atomically on entry and completion, including nested log waits and failures. Timings use a monotonic clock; logical copied file sizes exclude filesystem allocation and shared Gradle cache usage. The baseline retained the sequential launch and waiting behavior for comparison with the later shared runtime.

The shared-runtime implementation exported the configured `runClient` Java launcher, JVM arguments, resolved classpath and program arguments from Loom after strict dependency verification. It shares prepared classpath/assets, not game state. Explicit transfer waves use one 110-second monotonic deadline (2.5 seconds scheduled start, three 30-second upstream attempts, decoding/diagnostics margin), and persist each observed completion before any stalled client can time out. The comparisons below record the timing and parity results.


### Issue #16: prepared runtime and capacity matrix

The direct Java launcher exports the pinned Loom task's actual executable,
classpath, JVM arguments, program arguments, and explicit run environment
once, after strict dependency verification. It substitutes only the benchmark
username and game directory. All clients have independent writable game
directories; the prepared runtime is shared. [Completed paired run 48857168813](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48857168813)
verified the original clients and both functional integration scenarios.

| Phase | Instrumented baseline | Prepared JVM |
|---|---:|---:|
| Gradle preparation | 40.646 s | 26.265 s |
| Launch to driver, two clients | 37.723 s | 29.857 s |
| Initial JEI, two clients | 24.159 s | 35.662 s |
| Harness elapsed | 393.9 s | 417.3 s |

Baseline: [48854874001](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48854874001).
Preparation and launch improved in these observations, but total elapsed time
did not. The prepared runtime is needed to avoid repeated Gradle work as
concurrency grows. Prepared logical disk usage decreased from 175,031,263 bytes
(two projects) to 96,164,032 bytes (shared project and two game directories);
shared Gradle caches and filesystem allocation are excluded. The paired
expanded payload was 607,316 bytes, 25 chunks; explicit requests took 0.347,
0.601 and 0.688 s on the first attempt, with a 29.312 s minimum margin.
These are fixture observations, not a population estimate of public servers.

The matrix adds isolated 1/2/5/10-client jobs, each with ordinary and expanded
datapacks, real JEI assertions, initial ALI completion observations and
explicit original requests. Vanilla is measured separately in the 1-client
job. The paired runner retains its original three sequential baseline/enabled
trials and two-client expanded workload. Matrix clients use 384 MiB/1 GiB
heap, 640×480 rendering, reduced render distance and frame limit to limit
client-side load; timings from different runner classes are not paired
comparisons. The data observation timestamp is a client tick observation,
not the exact arrival of the last network packet. Initial readiness includes
JEI registration; explicit duration uses the original send timestamp.
For short windows RSS/tick sampling includes 200 ms on either side.

One 240 s driver-launch deadline, one 180 s initial ALI/JEI deadline and one
110 s explicit-request deadline apply to the entire wave. The latter covers
the scheduled 2.5 s delay and three upstream 30 s attempts plus diagnostics;
the first 30 s attempt remains the operational acceptance boundary. Group
disconnect has one 60 s deadline. Group process termination sends TERM to
all clients before waiting for up to 15 s, then KILL to survivors with a
10 s deadline and fails the scenario on escalation. Partial phase/client
evidence and logs are retained. The final matrix requires complete evidence
for all counts and both fixtures, validates size/hash, requests and expanded
queue overlap, and separates initial synchronization from explicit transfer.

#### Historical paired budget

The versioned [budget](performance-budget.json) is a developer-proposed
calibration for independent review in PR #30. Its source is the [artifact
audit](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48821341591/job/150110699474),
which validates [48815312666](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48815312666)
and [48817339723](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48817339723).
Both use four logical CPUs on AMD EPYC 7763, the same runner image
20261129.15.1, pinned upstream, fixture, Paper 272 and JDK/Gradle versions.
Intel run 48806426010 is excluded because its older evidence schema fails
current validation; one cannot infer an Intel budget from AMD results.
The raw paired series are retained, not just averages. The subsequent archive review adds three successful AMD EPYC 7763 series (48832085051, 48840027743, 48846643745) and two Intel Xeon 6975P-C series (48823285228, 48842637320).

For each metric, the maximum historical individual enabled-minus-baseline
delta (floored at zero) plus maximum observed within-run baseline range is
the conservative median-delta allowance. Twice the maximum baseline range
is the noise ceiling. The reference series are a small sample, not a confidence
interval; do not broaden identity matching or change limits to make a run
pass. Missing or unmatched identity is uncalibrated, excessive baseline
noise is noisy, malformed evidence is invalid, and operational or calibrated
exceedance is a regression. Under the historical #16 policy, the paired gate
and aggregate required calibrated PASS on hosted runners. The #32 policy
above supersedes that gate; the hosted reference series and thresholds remain
unchanged. Only controlled certification uses --require-calibrated.
A new runner image, CPU class or runtime requires independently reviewed
reference evidence before claiming historical comparability.

The following sections record historical #16 observations, including the
two successful comparable calibrated matrix runs. They are evidence for their
exact historical candidates, not current controlled certification. No
production scheduler change is included.


#### First complete capacity matrix

[Run 48859023185](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48859023185)
passed all five benchmark jobs and aggregate operational checks (candidate
`80ec15e4134ffae1bda1e845cd959a857792cb30`). This predates the strict
deadline fix and calibrated gate. Measured vanilla snapshot: 55,721 bytes
(3 chunks). Ordinary snapshots: 54,525–54,528 bytes (3 chunks); expanded:
607,329–607,378 bytes (25 chunks). Hashes agree across clients within each
published fixture, not necessarily across independent server starts.

| Real clients | Ordinary max explicit s | Expanded max explicit s | Max initial observation s (either fixture) | Expanded max queue |
|---:|---:|---:|---:|---:|
| 1 | 0.100 | 0.400 | 0.800 | 1 |
| 2 | 0.102 | 0.699 | 2.473 | 2 |
| 5 | 0.327 | 1.606 | 8.857 | 5 |
| 10 | 6.246 | 3.417 | 17.074 | 10 |

All observed requests completed on the first attempt. Ten-client maximum
observed initial delay leaves 12.926 s before the upstream 30 s boundary.
The 10-client ordinary explicit window also recorded a p95 MSPT of
13,616.124 ms, versus 17.321 ms in its expanded explicit window. This
is a severe observed stall, not proof of sustained 20 TPS or a queue
bottleneck. Client rendering and server execution share four logical CPUs;
short-window TPS can exceed 20 due to tick catch-up and sampling. CPU models
differ across scenarios (9V74, 6975P-C, 8573C); this is not a same-machine
throughput curve. The measured 25-chunk expanded payload and first-attempt
completion support retaining the current four-frame-per-tick shared queue
provisionally, but do not establish a general public-server capacity SLA.
The 16 MiB adversarial boundary remains a deterministic queue/protocol test.

The earlier 393.9 s and 417.3 s paired benchmarks used different runner
CPU models (Intel Xeon 6973P-C and AMD EPYC 7763 respectively). The
preparation and launch measurements are observations, not controlled
end-to-end speedup. The updated harness launches both real clients only
after the timed paired server windows and polls driver readiness/JEI
parity concurrently, with one absolute deadline per wave. It credits the
already-observed 15 s two-client idle interval toward the conservative
12 s cooldown allowance. No timed steady windows or network assertions
are shortened. At or after expiry, even a matching log or late persistence
callback cannot return success; synchronous log I/O itself is not
preemptible. A second full matrix and matched timing evidence remain
required.

Separate exact CPU profiles use visible RAM rounded to the nearest GiB to tolerate minor boot-time accounting differences. The budget contains 13 prior-run references across five exact profiles: AMD EPYC 7763 (5), Intel Xeon 6975P-C (2), AMD EPYC 9V74 (2), AMD EPYC 9V45 (2), and Intel Xeon Platinum 8573C (2). Two additional independently audited prior AMD EPYC 9V74 runs, [48117641729](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48117641729) and [48142631739](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48142631739), are separately audited: their older Paper metadata records `id: 272` instead of `build: 272`, with the exact current pinned SHA-256 and server JAR name; runner image 20261129.15.1 is confirmed by the job logs. Raw six-trial, finite-distribution, queue-overlap, candidate/checkout, request timestamp, size, hash and first-attempt evidence was revalidated against the same operational conditions. The legacy schema is accepted only as historical reference evidence after this audit; the live evaluator still requires its current schema. No current-candidate data are used to set limits; the existing Intel thresholds are unchanged.

#### Second capacity matrix and calibrated gate

[Run 48863991399](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48863991399)
(candidate `2a7204a79fae23f365c1a68199786586ef27b944`) completed all
four real-client scenarios and both integration scenarios. All observed
requests again completed on the first attempt with matching hashes.

| Real clients | Ordinary max explicit s | Expanded max explicit s | Max initial observation s (either fixture) |
|---:|---:|---:|---:|
| 1 | 0.098 | 0.399 | 1.856 |
| 2 | 0.100 | 0.700 | 2.497 |
| 5 | 0.375 | 1.611 | 6.718 |
| 10 | 0.638 | 3.359 | 14.861 |

The ten-client ordinary p95 MSPT was 29.798 ms in this observation,
versus 13,616.124 ms in the first matrix; tick-end sampling includes
ticks that may have started before the measured request window. Do not
attribute the first stall to the queue without isolated evidence.
The expanded ten-client queue witnessed ten active entries in both runs.

The paired harness completed in approximately 331.4 s on Intel Xeon
6975P-C (preparation 26.606 s, launch wave 15.609 s, JEI wave 16.480 s).
The calibrated gate returned **noisy**, not PASS: within-run baseline
p95 MSPT range 0.146152 ms exceeded its historical 0.122586 ms ceiling,
with no measured median-delta regression. The aggregate and required
fast gate failed. The reference limit was not raised. This is a second
complete capacity observation, not a second successful full workflow.

#### Counterbalanced end-to-end harness comparison

Temporary audit [CI 48864642785](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48864642785)
completed both counterbalanced orders on 2026-12-11 (audit PR head
`7e1dc45a9644afcc6471828154621ea590c15884`). Each runner executed the exact
instrumented baseline script from `2b7828a2` and the optimized harness
sequentially with the same verified Paper/build/runtime, upstream, fixture,
JDK, Gradle, client heap, seed and six paired server trials. The four
measured runs matched identity within each runner; the two runner profiles
are deliberately reported separately.

| Runner profile | Order | Legacy harness | Optimized harness | Wall-time reduction |
|---|---|---:|---:|---:|
| AMD EPYC 7763, 4 vCPU | Legacy first | 429.916 s | 369.544 s | 14.04% |
| Intel Xeon Platinum 8573C, 4 vCPU | Optimized first | 395.832 s | 341.745 s | 13.66% |

Both orders show a 13.7–14.0% reduction. The opposite execution order
reduces the risk that the result is only a first-run/cache-order effect.
Absolute times must not be averaged across CPU profiles. The optimized
`performance.py`, `client_runtime.py`, `benchmark_wave.py` and
`performance_evaluator.py` used in the audit are byte-identical to the
files at interim [PR #30](https://github.com/yevgmaksimovvv/LootProxyServer/pull/30) head `089b8f97`. The PR later merged from
head `51b52711322232de3fd307928e778bb41618a43e` on 2026-12-15.
The A/B runs on GitHub-hosted Linux measure end-to-end harness time.
They predate controlled release certification. Temporary [audit PR #31](https://github.com/yevgmaksimovvv/LootProxyServer/pull/31)
closed without merging.

[Subsequent full CI 48865906692](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48865906692)
passed build, tests and both functional integrations, but did not pass the
full matrix: the five-client job lost one Minecraft JVM to a native
`SIGBUS` (exit 134, reported in `ld-linux-x86-64.so.2`) during client
startup, before any transfer request. This is a runner/client-process
failure, not evidence of a queue throughput regression. The paired gate
also reported `NOISY` on `steady_tps_loss`: historical baseline range is
zero and this run observed a one-sample tick-rate deviation. No threshold
was relaxed. This run is not an accepted complete calibrated matrix.


#### Audited AMD EPYC 9V45 calibration profile

The exact AMD EPYC 9V45 profile is backed by two independently audited prior benchmark
jobs: [48074306963](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48074306963/job/147506634820)
and [48151248154](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48151248154/job/147780055654).
Both benchmark jobs completed successfully on four logical CPUs, runner image
20261129.15.1, 16 GiB visible RAM, Temurin 25.0.5.1+2, Gradle 9.7.1,
the pinned upstream, fixture, Paper 272 and the same Java flags. Candidate
SHAs and all six paired trial series are distinct and retained in the budget.
The first workflow had a separate integration-failure-recovery failure; its
performance benchmark job itself succeeded. The second workflow passed its
full gate. Both old Paper metadata files use id: 272 rather than the current
build: 272 field; the official paper-26.3-272.jar filename and pinned
SHA-256 were verified against the runtime pin. The historical schema is used
only for these independently audited references; live evidence still must
match the current schema.

#### Concurrent client native-library extraction

[Run 49022426719](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49022426719) had
successful 1-, 2- and 10-client capacity jobs, but the five-client job lost
a JVM during LWJGL native bootstrap with a SIGBUS; its log also showed an
LWJGL native/classpath hash mismatch. The clients shared the default LWJGL
extraction directory. LWJGL 3.4.3's
[SharedLibraryLoader](https://github.com/LWJGL/lwjgl3/blob/3.4.3/modules/lwjgl/core/src/main/java/org/lwjgl/system/SharedLibraryLoader.java)
extracts a missing or mismatched native file before acquiring its file lock.
The lock serializes threads inside one JVM, not concurrent JVM extraction,
so multiple clients can race while replacing the same mapped native file.

Each benchmark JVM now sets the supported
-Dorg.lwjgl.system.SharedLibraryExtractPath property to a dedicated
.lwjgl-natives directory inside its own game directory. This preserves the
shared immutable Java classpath while isolating native extraction. The failure
artifact also retains JVM hs_err_pid*.log reports for future native crashes.
The fix does not alter production code or the server transfer scheduler.
The paired run in 49022426719 was also correctly rejected as uncalibrated:
its AMD EPYC 9V45 profile had not yet been added. That profile is now backed
by the two independently audited prior runs above.


#### Audited Intel Xeon Platinum 8573C calibration profile

The exact 8573C profile is backed by two independent prior paired benchmarks:
the optimized-harness run in [A/B audit 48864642785](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48864642785/job/150265647012)
and the completed paired benchmark in [matrix run 49025199829](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49025199829/job/150796551799).
Both used four logical CPUs, runner image 20261129.15.1, 16 GiB visible RAM,
Temurin 25.0.5.1+2, Gradle 9.7.1, the same pinned upstream, Paper 272,
fixture, JVM flags and three paired trials. Candidate SHAs are distinct.
The second workflow's paired benchmark completed with valid raw evidence but
was marked uncalibrated because the 8573C profile did not yet exist; all four
real-client matrix jobs and both functional integrations passed. Re-evaluating
its paired series against the now-audited two-run profile yields no noisy or
regression metrics. This historical profile was assembled after the two source runs.

#### Aggregated matrix evidence

Each 1/2/5/10 result now carries a normalized runner_identity in the aggregate
report: exact CPU model, logical CPU count, architecture, runner image, rounded
RAM, JDK, Gradle and benchmark/runtime identity. Per-fixture output retains the
common snapshot SHA-256; per-client output retains attempts, retries and
upstream timeout counts alongside JEI readiness, request skew, completion
spread, queue windows, TPS/MSPT, heap and RSS. The four isolated scenario
results are therefore explicitly identifiable and are not represented as a
same-machine scaling curve.


#### First complete calibrated performance workflow

[CI 49027024396](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49027024396)
completed on 2026-12-12 (PR head `6aa94a1a518d21fcc8b1dcbb4fa6d34befa59f12`). The hosted run passed 76 Python tests, both original Fabric/ALI/ACI/JEI
integration scenarios, the paired calibrated benchmark, all four real-client
capacity jobs and the aggregate fast gate. The paired run used AMD EPYC
7763 (4 logical CPUs, runner image 20261129.15.1). Its calibrated gate reported
no noisy metrics or regressions and retained a 29.338 s transfer-timeout margin.

| Real clients | Runner CPU | Ordinary snapshot | Expanded snapshot | Max initial ordinary / expanded | Max explicit ordinary / expanded | Max active queue | Overall 30 s margin |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | AMD EPYC 7763 | 54,532 B / 3 chunks | 607,353 B / 25 chunks | 2.234 / 0.809 s | 0.100 / 0.399 s | 1 | 27.766 s |
| 2 | AMD EPYC 7763 | 54,525 B / 3 chunks | 607,378 B / 25 chunks | 4.029 / 2.840 s | 0.104 / 0.699 s | 2 | 25.971 s |
| 5 | AMD EPYC 9V74 | 54,525 B / 3 chunks | 607,329 B / 25 chunks | 7.748 / 6.605 s | 0.227 / 1.712 s | 5 | 22.252 s |
| 10 | AMD EPYC 7763 | 54,528 B / 3 chunks | 607,324 B / 25 chunks | 18.701 / 15.973 s | 2.293 / 3.469 s | 10 | 11.299 s |

The vanilla snapshot was 55,746 bytes / 3 chunks. All initial and explicit
client requests completed on their first attempt; no upstream timeouts or
retries were observed. SHA-256 values matched across clients within each
fixture/scenario. Independent server starts can produce different snapshot
hashes, so the aggregate report records each scenario's digest separately.

The 1-, 2- and 10-client jobs ran on AMD EPYC 7763; the five-client job ran
on AMD EPYC 9V74. These are isolated runners, not one same-machine scaling
curve. The aggregate JSON carries each runner identity, per-client request
skew/completion spread, attempts/retries/timeouts, hashes, queue depth, TPS,
MSPT, heap and RSS.

At ten clients the expanded explicit window reached queue depth 10 and still
completed every transfer in at most 3.469 s. The shared four-vCPU runner also
showed a short ordinary explicit p95 MSPT of 223.579 ms / 10.14 observed TPS;
the expanded explicit window was 25.884 ms / 20.14 TPS. Client JVMs and Paper
share the same four logical CPUs, and the short windows are sensitive to host
contention and tick catch-up. These observations do not establish a general
server SLA or isolate a TransferQueue bottleneck. Retain the existing
four-frame-per-tick shared queue provisionally; no production scheduler or
protocol changes are included.

This was the first complete calibrated run on that harness. The
second successful full run is recorded below; both paired gates used the
same AMD EPYC 7763 runner profile and passed without noise or regression.


#### Second complete calibrated performance workflow

[CI 49028470860](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49028470860)
also completed on 2026-12-12 (PR head `33e6b11d55db227fa9d7e6c9b9d88ea481f989f5`). The hosted run passed 77 Python tests, both original integration
scenarios, all four real-client capacity jobs, the paired calibrated gate and
the aggregate fast gate. Its paired benchmark used the same AMD EPYC
7763 profile as run 490270 (4 logical CPUs, runner image 20261129.15.1);
the calibrated gate reported no noisy metrics or regressions and a 29.316 s
transfer-timeout margin.

| Real clients | Matrix runner CPU | Expanded snapshot | Max expanded explicit transfer | Overall 30 s margin |
|---:|---|---:|---:|---:|
| 1 | Intel Xeon 6973P-C | 607,324 B / 25 chunks | 0.400 s | 29.164 s |
| 2 | Intel Xeon Platinum 8573C | 607,375 B / 25 chunks | 0.697 s | 26.818 s |
| 5 | AMD EPYC 9V74 | 607,363 B / 25 chunks | 1.727 s | 23.006 s |
| 10 | Intel Xeon 6975P-C | 607,370 B / 25 chunks | 3.494 s | 17.642 s |

All four matrix scenarios completed on the first attempt with matching
per-fixture client hashes and no retries or upstream timeouts. Matrix jobs
used distinct runner models, all preserved in the aggregate report; these
numbers are not presented as a same-machine scaling curve. The paired
benchmark runner identity is comparable to the first full run.

The two hosted runs passed the calibrated gate used at the time:
[49027024396](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49027024396) and
[49028470860](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49028470860). Both predate the controlled certification policy.
