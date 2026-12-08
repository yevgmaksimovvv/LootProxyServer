# Continuous integration

## Workflow inventory

| Workflow | Triggers | Responsibility |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Every pull request; pushes to main | Select the candidate SHA, produce the shared build, run correctness checks, conditionally call performance, enforce the stable gate and publish a release candidate |
| [Build candidate](../.github/workflows/build.yml) | Reusable workflow | Build pinned ALI/ACI, LootProxyServer and the smoke fixture once; run unit/static/distribution checks; upload one verified build artifact |
| [Integration scenario](../.github/workflows/integration.yml) | Reusable workflow | Run one isolated real Paper/Fabric/ALI/ACI/JEI scenario on its own runner |
| [Performance](../.github/workflows/performance.yml) | Reusable workflow, manual dispatch, weekly schedule | Run the paired overhead and concurrency benchmark on one isolated runner |

The performance schedule runs every Monday at 03:00 UTC. Manual runs can target an explicit commit SHA; otherwise they use the selected branch head.

## Required pull-request contract

Every pull request runs:

1. changes — resolves the exact PR head SHA and decides whether full performance validation applies. This job always runs; there are no workflow-level path filters.
2. build — builds the pinned upstream and bridge once, runs unit tests and static analysis, compiles the smoke fixture, validates distribution contents and uploads LootProxyServer-build.
3. integration-happy-path — independently verifies initial synchronization, JEI parity, reconnect and successful datapack reload.
4. integration-failure-recovery — independently verifies an initial snapshot, failed rebuild, stale-data absence, two complete upstream retry cycles and recovery.
5. performance — runs only when the PR changes performance-sensitive production code, Gradle/build configuration, integration fixtures, benchmark scripts or workflow definitions.
6. fast-gate — stable aggregator. It fails if any required job fails or is unexpectedly skipped. It accepts a skipped performance job only when changes explicitly marked performance as not required.

fast-gate is the single status check to require in branch protection. Do not require the conditional performance job directly: its intentional skip on ordinary PRs is part of the contract. Workflow files deliberately avoid path filters so the aggregator always reports a result.

Performance-sensitive paths include bridge and agent sources, Gradle/properties/quality configuration, integration/**, benchmark and smoke scripts, the artifact manifest utility and .github/workflows/**.

## Build artifact contract

build.yml produces exactly one shared artifact per workflow run: LootProxyServer-build. It preserves the repository-relative paths consumed by the smoke and performance harnesses:

- native/build/libs/ and native/agent/build/libs/
- native/build/smoke-fixture/
- upstream/aci/fabric/build/libs/ and upstream/ali/fabric/build/libs/
- dist/
- ci-artifact/manifest.json and the agent dependency report

The manifest records the candidate commit SHA, pinned upstream revision and SHA-256 for every file in the artifact. Every consumer downloads the same artifact and verifies the manifest before using it. Integration and performance jobs do not rebuild ALI/ACI, the bridge or the smoke fixture. The release job downloads and verifies the same artifact; it never rebuilds release JARs.

smoke.py expects the fixture JAR to exist before it starts. Its scenario selector lets the two integration jobs run independently without sharing server/client state. The benchmark continues to run its baseline/enabled pairs sequentially on one runner; concurrent load scenarios are not placed on the same runner.

## Triggers and release validation

- Pull request: correctness gate on every change; full performance only for the paths above.
- Push to main: correctness gate and full performance for that exact commit SHA. The release job is downstream of fast-gate, so a release candidate cannot be published without successful performance validation.
- Manual performance dispatch: build once, then run the full benchmark for the selected SHA.
- Weekly schedule: build the current default-branch SHA once, then run the full benchmark.

CI concurrency cancels obsolete PR/ref runs when newer commits arrive. The performance workflow does not independently cancel queued dispatch/scheduled runs. Cancelled runs are reported as cancellations, not test failures.

## Gradle execution and caching

gradle/actions/setup-gradle@v4 remains the only Gradle User Home cache. Build artifacts are transferred separately with Actions artifacts; no second cache is added for the same Gradle files.

The build and smoke jobs use Gradle's build cache and allow daemon reuse within their isolated runner. Configuration cache remains disabled: the pinned Paperweight/Loom task graph has not been demonstrated compatible with it in this repository, and the isolated jobs do not share project configuration-cache state. Do not enable it without a dedicated compatibility run.

## Baseline and target

The previous workflow had one serial build job followed by a release job. In [run #48061705061](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48061705061), the job ran on ubuntu-latest:

| Step | Observed duration |
| --- | ---: |
| Build pinned ALI/ACI | 47 s |
| Build and unit-test Paper bridge | 33 s |
| Agent dependency report | 6 s |
| Install headless graphics dependencies | 11 s |
| Paper/Fabric/JEI integration | 4 min 42 s |
| Isolated performance benchmark | 12 min 56 s |
| End-to-end job | 19 min 41 s |

The issue records the end-to-end duration as 19m39s; the raw job timestamps span 19m41s. Integration and distribution validation completed successfully. The performance process ended with exit code 143 after the runner logged a shutdown signal; the logs do not establish why the runner was stopped. The release job was skipped for this PR. Six other runs on the same branch were cancelled as newer commits arrived and are not counted as failures.

This is one completed baseline sample, not a statistically meaningful median. The acceptance target is a median end-to-end fast-gate duration of at most 8 minutes across three comparable ubuntu-latest PR runs. The fast-gate job summary measures from the changes job start through completion of every applicable required job; it does not report the short aggregator job runtime alone. Record actual run IDs and durations in the implementation PR; report runner/environment deviations instead of weakening checks.

## References

- [GitHub Actions jobs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-jobs)
- [Reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)
- [Sharing artifacts between jobs](https://docs.github.com/en/actions/tutorials/store-and-share-data)
- [Workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
- [Gradle build cache](https://docs.gradle.org/9.7.1/userguide/build_cache.html)
- [Gradle configuration cache](https://docs.gradle.org/9.7.1/userguide/configuration_cache.html)
- [Gradle daemon](https://docs.gradle.org/9.7.1/userguide/gradle_daemon.html)
