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

## Job dependency graph

~~~mermaid
flowchart TD
  changes --> build
  build --> happy[integration-happy-path]
  build --> failure[integration-failure-recovery]
  build --> perf[performance runner, conditional]
  happy --> gate[fast-gate]
  failure --> gate
  perf --> gate
  gate --> release[release, main only]
~~~

| Job | Depends on | Purpose |
| --- | --- | --- |
| changes | — | Candidate SHA and performance-path decision |
| build | changes | Single producer of the verified artifact |
| integration-happy-path | changes, build | Initial sync, reconnect and datapack reload |
| integration-failure-recovery | changes, build | Failed rebuild, stale-data absence and recovery |
| performance | changes, build; conditional | Full benchmark on a separate runner |
| fast-gate | All applicable jobs | Stable required status check |
| release | changes, build, fast-gate; main only | Publish the exact verified candidate |

## Required pull-request contract

Every pull request runs:

1. changes — resolves the exact PR head SHA and decides whether full performance validation applies. This job always runs; there are no workflow-level path filters.
2. build — builds the pinned upstream and bridge once, runs unit tests and static analysis, compiles the smoke fixture, validates distribution contents and uploads LootProxyServer-build.
3. integration-happy-path — independently verifies initial synchronization, JEI parity, reconnect and successful datapack reload.
4. integration-failure-recovery — independently verifies an initial snapshot, failed rebuild, stale-data absence, two complete upstream retry cycles and recovery.
5. performance — calls the reusable runner only when the PR changes performance-sensitive production code, Gradle/build configuration, integration fixtures, benchmark scripts or workflow definitions.
6. fast-gate — stable aggregator. It fails if any required job fails or is unexpectedly skipped. It accepts a skipped performance job only when changes explicitly marked performance as not required.

CI / fast-gate is the single status check to require in branch protection. Do not require the conditional performance job directly: its intentional skip on ordinary PRs is part of the contract. Workflow files deliberately avoid path filters so the aggregator always reports a result.

Performance-sensitive paths include bridge and agent sources, Gradle/properties/quality configuration, integration/**, benchmark and smoke scripts, the artifact manifest utility and .github/workflows/**.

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

smoke.py expects the fixture JAR to exist before it starts. Its scenario selector lets the two integration jobs run independently without sharing server/client state. The benchmark runs baseline/enabled pairs and its single-client/two-client phases sequentially on one isolated runner. Only the two-client phase intentionally overlaps client transfers. The reusable workflow is the seam for scenario-specific dispatch or a matrix in the follow-up performance work; this change does not treat timings from different runners as paired measurements. The always-uploaded performance-evidence artifact contains result files and process logs; the larger disposable workspace is uploaded only when the benchmark job fails. Integration and performance runners check for preinstalled headless graphics packages first and invoke apt only for missing packages; package-index refresh is a fallback rather than an unconditional step.

## Triggers and release validation

- Pull request: correctness gate on every change; full performance only for the paths above.
- Push to main: correctness gate and full performance for that exact commit SHA. The release job is downstream of fast-gate, so a release candidate cannot be published without successful performance validation.
- Manual performance dispatch: build once, then run the full benchmark for the selected SHA.
- Weekly schedule: build the current default-branch SHA once, then run the full benchmark.

CI concurrency cancels obsolete PR/ref runs when newer commits arrive. The standalone Performance workflow uses the fixed group `lootproxy-performance-orchestrator` for both `workflow_dispatch` and `schedule`, with `queue: max` and no `cancel-in-progress` setting (the default is false). Manual and scheduled runs therefore share one active slot and can retain up to 100 pending runs instead of replacing one another. Once the queue is full, additional runs are cancelled. GitHub does not guarantee dispatch-order FIFO: ordering is based on when a run starts waiting on the group, and actual start order can vary. Cancelled obsolete CI runs are cancellations, not test failures.

## Gradle execution and caching

gradle/actions/setup-gradle@v4 remains the only Gradle User Home cache. Build artifacts are transferred separately with Actions artifacts; no second cache is added for the same Gradle files.

The build and smoke jobs use Gradle's build cache and allow daemon reuse within their isolated runner. Configuration cache remains disabled: the pinned Paperweight/Loom task graph has not been demonstrated compatible with it in this repository, and the isolated jobs do not share project configuration-cache state. Do not enable it without a dedicated compatibility run.

## Baseline and target

The previous workflow had one serial build job followed by release. In [run #48061705061](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48061705061), the job ran on `ubuntu-latest`. The old workflow had no explicit timer, so its comparable interval is reconstructed from the first checkout step (12:38:38 UTC) through completion of the final required benchmark step (12:58:15 UTC): **19m37s**. The raw job timestamps span 19m41s (12:38:36–12:58:17), including runner setup and final cleanup. The issue description records 19m39s; the log timestamps differ slightly. The benchmark process ended with exit code 143 after the runner logged a shutdown signal; the logs do not establish why the runner was stopped. This is one baseline observation, not a statistically meaningful median.

The current fast-gate timer is recorded by the first step of the `changes` job, before checkout. The `fast-gate` job calculates elapsed time at its enforcement step after all applicable required jobs have completed. The reported duration therefore runs from the first `changes`-job step before checkout through the `fast-gate` enforcement step. It includes checkout, build, both integration jobs and the benchmark when required; it excludes time waiting for a runner to become available. Do not use the short aggregator job's own runtime.

The corrected PR implementation run [#48096495879](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48096495879), candidate SHA `44fcd710d8ef944cbf125641e921cfdf8c9c7b21`, completed the full required gate in **610s (10m10s)**, including the performance benchmark. This PR changes performance-sensitive workflow files, so performance was required. This is a full-gate measurement, not an ordinary fast-path sample.

The acceptance target is a median fast-gate duration of at most 8 minutes across three comparable `ubuntu-latest` PR runs where the performance job is intentionally skipped. Each sample must be a successful full PR run with `performance_required=false`, `performance: skipped`, and the duration taken from the `fast-gate` summary. Do not substitute the core-path duration from a full CI run.

### Fast-path samples

The three independent samples were triggered by docs-only commits on temporary measurement PR #18 against this CI implementation. The changed file was only `docs/ci-fast-gate-samples.md`; performance-sensitive paths were unchanged.

| Sample | Run ID | Commit SHA | Fast-gate duration | Performance |
| --- | ---: | --- | ---: | --- |
| 1 | [48098910575](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48098910575) | `2409c3ff8a0c11f3ed5928df26038710ec95bd4b` | 464s (7m44s) | skipped |
| 2 | [48100569677](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48100569677) | `b2b2317a276b2cf6dfc7e2bdb1d539bab97cf2a2` | 522s (8m42s) | skipped |
| 3 | [48102533752](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48102533752) | `fc74436e0928f59a1837e7f29a36643ac91d3d5e` | 540s (9m00s) | skipped |

**Measured median: 522s (8m42s), 42s above the 8-minute target.** All three runs passed the build, both real integration scenarios and the fast-gate. All six integration runners used `ubuntu-26.04`, image version `20261129.15.1`.

All six integration runners encountered HTTP 404 responses from `security.ubuntu.com` while fetching `libegl-mesa0` and/or `mesa-vulkan-drivers`. The existing fallback ran `apt-get update` and installed the dependencies successfully; no test or assertion was skipped. The dependency-setup step durations varied:

| Sample | Happy-path dependency setup | Failure/recovery dependency setup |
| --- | ---: | ---: |
| 1 | 103s | 13s |
| 2 | 18s | 87s |
| 3 | 85s | 111s |

These environment delays are included in the measured fast-gate durations; they have not been subtracted or used to weaken the checks. The three-run median target is therefore **not met** under the observed hosted-runner/package-mirror conditions. The result is reported as measured rather than replaced with a core-path duration.

## References

- [GitHub Actions jobs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-jobs)
- [Reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)
- [Sharing artifacts between jobs](https://docs.github.com/en/actions/tutorials/store-and-share-data)
- [Workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
- [GitHub Actions contexts](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts)
- [Gradle build cache](https://docs.gradle.org/9.7.1/userguide/build_cache.html)
- [Gradle configuration cache](https://docs.gradle.org/9.7.1/userguide/configuration_cache.html)
- [Gradle daemon](https://docs.gradle.org/9.7.1/userguide/gradle_daemon.html)
