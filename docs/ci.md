# Continuous integration

## Workflow inventory

| Workflow | Triggers | Responsibility |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Every pull request; pushes to main | Select the candidate SHA, produce the shared build, run correctness checks, conditionally call performance, enforce the stable gate and publish a release candidate |
| [Build candidate](../.github/workflows/build.yml) | Reusable workflow | Build pinned ALI/ACI, LootProxyServer and the smoke fixture once; run unit/static/distribution checks; upload one verified build artifact |
| [Integration scenario](../.github/workflows/integration.yml) | Reusable workflow | Run one isolated real Paper/Fabric/ALI/ACI/JEI scenario on its own runner |
| [Performance](../.github/workflows/performance.yml) | Manual dispatch, weekly schedule | Build the selected/default SHA once, then call the reusable runner |
| [Performance runner](../.github/workflows/performance-run.yml) | Reusable workflow | Verify the shared artifact and run the paired benchmark on an isolated runner |

The performance schedule runs every Monday at 03:00 UTC. Manual runs can target an explicit commit SHA; otherwise they use the selected branch head. The scheduled/manual orchestrator is separate from the reusable performance runner: it builds once and passes the exact artifact and SHA to the runner. The orchestrator reads the optional dispatch SHA from `github.event.inputs`; the reusable runner alone uses the `inputs` context, which GitHub exposes to reusable and manually triggered workflows but not to `schedule` events.

## Job dependency graph and required contract

~~~mermaid
flowchart TD
  changes --> docs[docs-only check]
  changes --> build
  changes --> runtime[prepare-runtime]
  build --> happy[integration-happy-path]
  runtime --> happy
  build --> failure[integration-failure-recovery]
  runtime --> failure
  build --> perf[performance, full scope]
  runtime --> perf
  changes --> gate[fast-gate]
  docs --> gate
  happy --> gate
  failure --> gate
  perf --> gate
  gate --> release[release, main only]
~~~

On pull_request, candidate is the GitHub proposed merge SHA, not PR head. The changes job verifies its two parents against the event base and head and records all three identities. Scope comes from the NUL-delimited raw base...head diff; main pushes always run the full suite. All artifact producers/consumers use the candidate SHA.

| Scope | Docs | Build + runtime | Both real integration jobs | Performance |
| --- | --- | --- | --- | --- |
| docs | Required | Skip | Skip | Skip |
| ordinary | Skip | Required | Required | Skip |
| full | Skip | Required | Required | Required |

Docs-only permits ordinary modifications to README.md or CHANGELOG.md without changed code spans, fenced code blocks or raw tags. The lightweight check verifies UTF-8, existing in-repository relative links and URL syntax; it does not depend on availability of external websites. The ordinary code path is deliberately limited to modifications of the three known native unit-test files: build, static/unit/distribution checks and both original-client integrations remain required. New files, unknown paths, mixed scopes, renames, deletions, mode changes, relevant instructions, production, workflow, runtime and dependency changes use full scope. Scope and gate decisions have deterministic tests.

The strict Protect main ruleset is unchanged. The stable required fast-gate always evaluates every required job and accepts only explicitly authorized skips. Existing release tags are resolved to their actual commit; publication is intentionally skipped if a tag already exists, not attributed to the newly validated candidate. No release rebuild occurs.

## Build artifact contract

build.yml produces exactly one shared artifact per workflow run: LootProxyServer-build. It preserves the repository-relative paths consumed by the smoke and performance harnesses:

- native/build/libs/ and native/agent/build/libs/
- native/build/smoke-fixture/
- upstream/aci/fabric/build/libs/ and upstream/ali/fabric/build/libs/
- dist/
- ci-artifact/manifest.json and the agent dependency report

The manifest records the candidate commit SHA, pinned upstream revision and SHA-256 for every file in the artifact. The manifest itself is metadata and is not included in its own checksum map. Every consumer downloads the same artifact and verifies the manifest before using it. Integration and performance jobs do not rebuild ALI/ACI, the bridge or the smoke fixture. The release job downloads and verifies the same artifact; it never rebuilds release JARs.

Abbreviated manifest example (the real artifact map contains all 11 files):

~~~json
{
  "schema_version": 1,
  "candidate_sha": "0000000000000000000000000000000000000000",
  "upstream_revision": "c8818b43eb006f68c342e40096ff1efa3e120fd9",
  "artifacts": {
    "native/build/libs/LootProxyNative-0.2.0-rc.2.jar": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "native/build/smoke-fixture/LootProxySmokeFixture.jar": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "dist/SHA256SUMS": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  }
}
~~~

smoke.py expects the fixture JAR to exist before it starts. Its scenario selector lets the two integration jobs run independently without sharing server/client state. The benchmark runs baseline/enabled pairs and its single-client/two-client phases sequentially on one isolated runner. Only the two-client phase intentionally overlaps client transfers. The reusable workflow is the seam for scenario-specific dispatch or a matrix in the follow-up performance work; this change does not treat timings from different runners as paired measurements. The always-uploaded performance-evidence artifact contains result files, evaluation and diagnostics; on failure selected game logs/crash reports are uploaded, not the full game workspace.

## Headless graphics runtime

Both integration and performance workflows call the same [setup-headless-graphics composite action](../.github/actions/setup-headless-graphics/action.yml), backed by one implementation in [scripts/headless_graphics.py](../scripts/headless_graphics.py). There is no duplicated APT shell setup in the workflows.

The action follows this sequence:

1. Check the required packages with `dpkg-query`. If all are installed, return without running APT.
2. If packages are missing, build a temporary Deb822 source file containing only enabled official Ubuntu `<codename>-updates` and `<codename>-security` binary-package pockets for the runner's native architecture. Base, backports, PPAs and other third-party sources are not refreshed.
3. When selective source construction succeeds, run `apt-get update` against that file only, leaving unrelated indexes untouched. If the expected file is missing, empty, unreadable or has no matching enabled Ubuntu pockets, log the actual APT source layout and use normal APT source discovery instead. Both paths disable translation and DEP-11 metadata downloads and fail on update errors. Neither path bypasses APT signature verification.
4. Resolve the current package plan with `apt-get --print-uris`. Cache only the exact required `.deb` archives. The cache key includes the Ubuntu codename, architecture, package filenames, sizes and archive digests; it does not pin package versions.
5. Install from the restored archive cache when available. Cache failures are non-fatal: APT can download the same current package plan from the refreshed indexes.

The script emits separate `HEADLESS_GRAPHICS_TIMING` measurements for the package check, targeted index refresh, package-plan resolution and installation. On installation failure it prints APT policy, installed package status, source configuration and Vulkan ICD diagnostics.

The runtime check verifies the EGL loader, Mesa EGL implementation and Lavapipe ICD/library. This is only a prerequisite check: `smoke.py` still launches the real Paper server and original Fabric ALI/ACI + JEI client. The EGL and Vulkan packages are required and are not removed or replaced with mocks.

Caching exact package archives is the selected optimization. A prepared runner image or custom container would add image maintenance and runtime complexity while not eliminating the need to validate the real Xvfb/EGL/Vulkan client path.

## Triggers and release validation

- Pull request: conservative docs/ordinary/full scope as above; fast-gate always runs.
- Push to main: correctness gate and full performance for that exact commit SHA. The release job is downstream of fast-gate, so a release candidate cannot be published without successful performance validation.
- Manual performance dispatch: build once, then run the full benchmark for the selected SHA.
- Weekly schedule: build the current default-branch SHA once, then run the full benchmark.

CI concurrency cancels obsolete PR/ref runs when newer commits arrive. The standalone Performance workflow uses the fixed group `lootproxy-performance-orchestrator` for both `workflow_dispatch` and `schedule`, with `queue: max` and no `cancel-in-progress` setting (the default is false). Manual and scheduled runs therefore share one active slot and can retain up to 100 pending runs instead of replacing one another. Once the queue is full, additional runs are cancelled. GitHub does not guarantee dispatch-order FIFO: ordering is based on when a run starts waiting on the group, and actual start order can vary. Cancelled obsolete CI runs are cancellations, not test failures.

## Gradle execution and caching

The pinned Node 24 setup-gradle action remains the only Gradle User Home cache. Build artifacts are transferred separately with Actions artifacts; no second cache is added for the same Gradle files.

Each reusable integration invocation has a single-value scenario matrix. The matrix value participates in the setup-gradle cache key, separating happy-path and failure/recovery Gradle User Home entries even on the same candidate SHA. Shared immutable dependency entries may still be deduplicated by setup-gradle. No additional Gradle cache is introduced.

Smoke and performance use the same direct Java launcher and checked-in [Paper runtime pin](../scripts/runtime-dependencies.json), matching the native Paperweight dev bundle `26.3.build.272-stable`. The pinned distribution URL and SHA-256 were independently checked against the official downloads service, downloaded bytes and the successful [main benchmark #48806426010](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48806426010) in [pin evidence run #48814602421](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48814602421). The old run-paper task selected Minecraft 26.3 without a build pin, so exact historical build parity is not guaranteed. All new scenarios use build 272, verify its bytes and assert the logged version. Smoke and enabled trials use the Java agent; baseline trials do not. Paper and JEI assertions are never retried.

This removes the run-paper plugin configuration and its Maven Central preflight failure mode. Fabric/Loom still resolves client dependencies and Paper may bootstrap additional runtime files; direct launch is not a network-independent runtime. The Paperclip launcher is fetched directly from its official content-addressed URL on each runner. [Paper's GPL source license](https://github.com/PaperMC/Paper/blob/d749869f85d9477d43706ba7b2f76b4be2a9f5e5/LICENSE.md), [Paperclip's patch distribution design](https://github.com/PaperMC/Paperclip/blob/main/readme.md) and the [Minecraft EULA](https://www.minecraft.net/en-us/eula) do not establish redistribution clearance for all prepared game inputs. We deliberately do not upload the patched Paper server, Minecraft client, natives, assets or an entire Gradle User Home as workflow artifacts. Paperclip can still fetch Mojang inputs during bootstrap.

## Runtime preparation

The independent `prepare-runtime` producer runs alongside `build`. It acquires JReiProxyServer, JEI and Mezz Config from their pinned official URLs, verifies their original digests and creates a separate `LootProxyServer-runtime` artifact. The runtime manifest records candidate/upstream SHA, platform/architecture, original digests and SHA-256. Only original mod JARs with their own embedded MIT notice and no nested JARs or Minecraft classes are eligible for transfer; unresolved redistribution evidence uses an explicit direct-official acquisition fallback. Consumers reject mismatched or missing transferred files, verify the original pin and runtime SHA-256, and never put CI runtime inputs in `dist/`. This is a conservative technical inventory, not blanket legal clearance.

Fixture preparation is explicit; importing either harness does not create, delete or download files. Each run directory is inside the checkout and marked as owned by the CI fixture; unmarked or symlinked directories are rejected. Move any pre-existing unmarked local test directories aside before upgrading. No game assertion is retried. Direct downloads retry only classified transient transport failures (at most three attempts and at most 30 seconds per backoff, respecting Retry-After); checksum failures are terminal.

Fabric/Loom's `prepareClientRuntime` resolves the real client classpath, compiles the probe, and runs its supported `configureClientLaunch` graph before any game launch. Consumers start `runClient --offline` using the prepared local Gradle inputs. Performance prepares the two isolated client projects before the timed trials. The client runtime is not transferred between runners because it contains Minecraft binaries and assets; supported Gradle offline launch is preferred over reconstructing Loom's internal argument files. Cold-cache preparation still needs the official repositories, and Paper bootstrap and signed APT acquisition can still need network access. No claim of fully network-independent execution is made.

Integration and benchmark diagnostics include runner/image identity, acquisition and APT logs, cache restore state, preparation durations, game logs and return codes; failure artifacts contain selected logs rather than whole game directories. The build remains the only production build-cache owner; client consumers exclude the native build-cache directory and only the main happy-path job writes a client Gradle cache. The existing per-scenario isolation remains. Actual byte and duration improvements require comparable cold/warm runs.

Branches prefixed ci-cold/ opt out of setup-gradle and APT archive caching (no cache deletion). Branches prefixed ci-warm/ permit designated build and isolated client cache writers only within that pull request's merge-ref scope; prime once and record subsequent actual restore hits. Normal PRs remain read-only. Only the main build and main happy-path consumer write default-branch caches; standalone performance is read-only. The APT action has separate restore/save steps; only happy-path writes when the exact archive cache misses. This avoids simultaneous same-key saves. The runner's preinstalled tool cache is not claimed to be empty. The build and Fabric client smoke tasks use Gradle's build cache and allow daemon reuse within their isolated runner. Configuration cache remains disabled: the pinned Paperweight/Loom task graph has not been demonstrated compatible with it in this repository, and the isolated jobs do not share project configuration-cache state. Do not enable it without a dedicated compatibility run.

## Baseline and target

The previous workflow had one serial build job followed by release. In [run #48061705061](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48061705061), the job ran on `ubuntu-latest`. The old workflow had no explicit timer, so its comparable interval is reconstructed from the first checkout step (12:38:38 UTC) through completion of the final required benchmark step (12:58:15 UTC): **19m37s**. The raw job timestamps span 19m41s (12:38:36–12:58:17), including runner setup and final cleanup. The issue description records 19m39s; the log timestamps differ slightly. The benchmark process ended with exit code 143 after the runner logged a shutdown signal; the logs do not establish why the runner was stopped. This is one baseline observation, not a statistically meaningful median.

The current fast-gate timer is recorded by the first step of the `changes` job, before checkout. The `fast-gate` job calculates elapsed time at its enforcement step after all applicable required jobs have completed. The reported duration therefore runs from the first `changes`-job step before checkout through the `fast-gate` enforcement step. It includes checkout, build, both integration jobs and the benchmark when required; it excludes time waiting for a runner to become available. Do not use the short aggregator job's own runtime.

The post-optimization full CI run [#48142631739](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48142631739), candidate SHA `dbe4fd0295055f202db24ba6fca61056d8df3e75`, completed successfully with performance required: build, both real integration scenarios and the full performance benchmark all passed. Its fast-gate summary was **516s (8m36s)**, including the performance benchmark; it is a full-CI validation, not an ordinary fast-path acceptance sample.

The acceptance target is a median fast-gate duration of at most 8 minutes across three comparable `ubuntu-26.04` PR runs using the same hosted-runner image version, where the performance job is intentionally skipped. Each sample must be a successful full PR run with `performance_required=false`, `performance: skipped`, and the duration taken from the `fast-gate` summary. Record the runner image version from each integration job log and discard samples from a different image version. Do not substitute the core-path duration from a full CI run.

### Baseline fast-path samples

The original three independent samples were triggered by docs-only commits on temporary measurement PR #18. The changed file was only `docs/ci-fast-gate-samples.md`; performance-sensitive paths were unchanged.

| Sample | Run ID | Commit SHA | Fast-gate duration | Performance |
| --- | ---: | --- | ---: | --- |
| 1 | [48098910575](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48098910575) | `2409c3ff8a0c11f3ed5928df26038710ec95bd4b` | 464s (7m44s) | skipped |
| 2 | [48100569677](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48100569677) | `b2b2317a276b2cf6dfc7e2bdb1d539bab97cf2a2` | 522s (8m42s) | skipped |
| 3 | [48102533752](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48102533752) | `fc74436e0928f59a1837e7f29a36643ac91d3d5e` | 540s (9m00s) | skipped |

Baseline median: **522s (8m42s)**, 42 seconds above the target.

### Baseline dependency setup investigation

All six baseline integration runners lacked `libegl-mesa0` and `mesa-vulkan-drivers`. Their baked-in APT indexes selected version `26.0.8-1ubuntu0.3`, but the corresponding archives returned HTTP 404 from Ubuntu mirrors. A successful `apt-get update` refreshed the candidate to `26.2.4-1ubuntu1~26.04.1`; the subsequent install succeeded. No test or assertion was skipped.

The timestamps below are reconstructed from the six integration job logs. The package-check interval runs from the setup step start to its first output after the `dpkg-query` loop. The initial install ends at APT's `Unable to fetch some archives` error. Because the old `apt-get update -qq` emitted no normal output, its interval is bracketed from that error to the first package-list output of the retry install. The retry interval ends when the next smoke step starts.

| Run ID | Scenario | Package check | Initial install (404) | `apt-get update` | Retry install | Dependency step |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [48098910575](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48098910575) | Failure/recovery | 82ms | 2.81s | 4.41s | 5.65s | 12.95s |
| [48098910575](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48098910575) | Happy path | 84ms | 4.48s | 4.76s | 5.37s | 14.69s |
| [48100569677](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48100569677) | Happy path | 64ms | 3.24s | 5.53s | 8.28s | 17.12s |
| [48100569677](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48100569677) | Failure/recovery | 97ms | 4.52s | 4.55s | 78.54s | 87.71s |
| [48102533752](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48102533752) | Failure/recovery | 304ms | 6.64s | 5.56s | 98.19s | 110.70s |
| [48102533752](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48102533752) | Happy path | 75ms | 2.93s | 3.55s | 5.66s | 12.21s |

The package check took 64–304ms; the first install attempt took 2.81–6.64s; the targeted part of the old fallback update took 3.55–5.56s. The dominant variable was the retry install: four runners completed it in 5.37–8.28s, while two took 78.54s and 98.19s. Those slow logs report 36.1MB fetched in 1m14s at 487kB/s and 34.6MB in 1m33s at 371kB/s. The retry also upgraded Mesa dependencies, including `mesa-libgallium` (12.4MB), in addition to the 23.1MB Vulkan driver archive.

This isolates the cause: stale package indexes force a guaranteed failed install attempt, but the long-tail delay is the subsequent package transfer, not the package-presence check or index refresh. The six dependency steps took 12.21–110.70s (approximately 13–111s). The fast-gate samples include all of this time; no setup time is subtracted.

### Optimized fast-path samples

The three independent samples were triggered by docs-only commits on temporary [measurement PR #19](https://github.com/yevgmaksimovvv/LootProxyServer/pull/19), based on `issue-15-ci-pipeline`. Only `docs/ci-fast-gate-measurements.md` changed. The warm-up run [#48144522255](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48144522255) populated the PR-scoped archive cache and is excluded from the sample.

| Sample | Run ID | Commit SHA | Runner image | Fast-gate duration | Performance |
| --- | ---: | --- | --- | ---: | --- |
| 1 | [48146107658](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48146107658) | `434293fa0d1b0dd4254d05daf6f2c67cb878f4e3` | `ubuntu-26.04 / 20261129.15.1` | 446s (7m26s) | skipped |
| 2 | [48147650886](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48147650886) | `af2ca877786f5f74620c243f54c960e7341bb72b` | `ubuntu-26.04 / 20261129.15.1` | 458s (7m38s) | skipped |
| 3 | [48149248714](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48149248714) | `3fbf2145e3a5a8cece997af33c31654f13069ba2` | `ubuntu-26.04 / 20261129.15.1` | 456s (7m36s) | skipped |

All three runs succeeded with `performance_required=false`, `performance: skipped`, and the same hosted-runner image version. Both integration jobs in every sample restored the same APT archive cache key; all six archive-cache checks were hits. The full fast-gate duration from the CI summary is used without subtracting dependency setup or substituting a core-path duration.

The sorted durations are 446s, 456s and 458s. The measured median is therefore **456s (7m36s)**, 24 seconds below the 480-second target. Compared with the baseline median of 522s (8m42s), the measured improvement is **66 seconds**.

### Optimized dependency setup timings

The six integration jobs in the measured sample runs reported:

| Operation | Measured range |
| --- | ---: |
| Package-presence check | 57–254ms |
| Targeted Ubuntu index refresh | 3.20–5.79s |
| Package-plan resolution | 0.93–1.19s |
| Package installation | 5.16–11.96s |
| Exact APT archive cache | 6/6 hits |
| HTTP 404 / failed-install retry | 0/6 |

There were no stale-index 404 responses and no second installation attempt in the measured runs. The cache removes repeated archive downloads, but package unpacking/configuration still takes 5–12 seconds; the targeted index refresh also remains part of every run. The cache stores only `/tmp/lootproxy-apt-archives/*.deb`, excluding APT's root-owned `lock` and `partial` entries.

The temporary measurement PR #19 is closed without merging. Its run links and sample SHAs remain available above.

Post-merge [run #48583251357](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48583251357) on runner image `20261207.23.1` failed before game startup: one integration runner had an empty expected `ubuntu.sources`, while the other received Maven Central HTTP 429 resolving Kotlin serialization artifacts. Build, artifact verification and performance passed; the required gate failed and release was skipped. The earlier fast-path measurements do not establish reliability on the newer image.

## References

- [GitHub Actions jobs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-jobs)
- [Reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)
- [Sharing artifacts between jobs](https://docs.github.com/en/actions/tutorials/store-and-share-data)
- [Workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
- [GitHub Actions contexts](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts)
- [Gradle build cache](https://docs.gradle.org/9.7.1/userguide/build_cache.html)
- [Gradle configuration cache](https://docs.gradle.org/9.7.1/userguide/configuration_cache.html)
- [Gradle daemon](https://docs.gradle.org/9.7.1/userguide/gradle_daemon.html)

## Reproducibility and current follow-up evidence

The checked-in runtime-dependencies.json records the unchanged toolchain, upstream commit, Paper identity, mod versions and official digests. validate_pins.py rejects divergent static declarations and mutable external action refs. The external actions use release commits for Node 24 (checkout 7.0.1, setup-java 6.3.0, setup-gradle 6.4.1, upload-artifact 7.0.2, download-artifact 8.0.2 and cache 6.1.0). Their release tags and action runtime declarations were inspected before pinning; CI must validate their behavior. The agent runtimeClasspath lock is based on the resolved two-artifact graph in run #48817339723. Complete native/client locking and dependency-verification metadata still require audited resolution of the Paperweight/Loom/plugin graph; do not generate or trust unchecked verification metadata. The upstream checkout is verified by the build manifest; the upstream source is not modified.

Follow-up run [#48815312666](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48815312666) (head 601ee1f7103f121d1880ffc8d4419fbf4c50b24c) passed full CI after the direct launcher, 556s. [#48817339723](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48817339723) (head 720ffeef5ff6cd341df249eb0a4c9fd26d6bc516) passed full CI after runtime preparation, 572s. Both precede the synthetic-merge contract and cannot count as new ordinary cold/warm acceptance samples. Runner image in the second run was ubuntu-26.04 / 20261129.15.1. Its runtime producer acquired JEI (7,142,239 bytes), Mezz Config (390,537 bytes) and JRei (2,113,637 bytes); transferred artifact was 7,535,601 bytes (JEI + Mezz + manifest). JRei remained direct-official because embedded redistribution evidence was insufficient. The build restored a 977,066,999-byte primary Gradle cache; happy-path and failure/recovery restored 970,696,541 and 961,910,995-byte primary entries, respectively, in addition to shared Gradle cache entries. The old restore keys still selected broad caches, so the intended narrower cache savings are not established. Happy-path graphics install was 14.692s; failure/recovery 7.665s. Actual unavailable-state client assertion took 181.178s, consistent with two complete upstream retry cycles. Do not shorten it.

Acceptance remains open until the final candidate's full PR checks, docs-only check, three ordinary cold and three ordinary warm samples (same image; record cache bytes, hits and all failed/cancelled attempts) and post-merge exact main SHA have been verified. Historical docs-only timings under the previous contract are reference data, not substitutes for ordinary code measurements. The target remains median <= 480s; docs-only <= 60s, ordinary 180–300s and full 420–540s are objectives, not measured promises.

The Node 24 setup-gradle release changed its primary Gradle User Home cache namespace from v1 to v2. The first new candidate build in [#48819859372](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48819859372/job/150105577308) missed the Gradle User Home cache and restored only the 151,337,698-byte Gradle distribution. Upstream and native build took 165s and 53s, respectively. A cache-enabled miss must not be classified as a warm sample; use the explicit PR-scoped warm-up and actual restore logs. Docs-only [#48820039399](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820039399) validated the proposed merge and completed the gate in 20s with all game/build jobs skipped.

An initial cache-enabled ordinary attempt [#48820468350](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820468350/job/150110051113) failed in Loom plugin preparation before game startup: Gradle reported the pinned plugin could not be resolved, without a specific HTTP status. It was not retried as a proven transient error. Client preparation now records Gradle --info diagnostics and retries only a resolution failure with explicit transient HTTP evidence; controlled tests cover successful retry, exhausted retries, unknown plugin, integrity failure and Retry-After. The original game assertions remain untouched.
