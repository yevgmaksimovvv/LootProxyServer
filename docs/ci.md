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

This is one completed baseline sample, not a statistically meaningful median. The acceptance target is a median fast-path duration of at most 8 minutes across three comparable ubuntu-latest PR runs where the optional performance job is intentionally skipped. The fast-gate job summary measures from the changes job start through completion of every applicable required job; it does not report the short aggregator job runtime alone. Performance-sensitive PRs, including this CI refactor, also wait for the full benchmark and must be reported separately rather than mixed into the ordinary fast-path median. Record actual run IDs and durations in the implementation PR; report runner/environment deviations instead of weakening checks.

### Refactored PR run

Run [#48076547700](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48076547700), candidate SHA `d18def19ddca4432110e3a7f0011051613865464`, completed successfully:

| Stage | Duration |
| --- | ---: |
| Shared build, tests and packaging | 1m30s |
| Happy-path integration | 2m10s |
| Failure/recovery integration | 4m49s |
| Full performance workflow | 7m57s |
| Core correctness path (changes start through both integrations) | 6m29s |
| Full required gate, including performance | 9m45s |

The full performance job ran concurrently with the integration jobs. This PR changed performance-sensitive workflow and harness files, so it required the benchmark; its 9m45 full-gate time is not an ordinary fast-path sample. The 6m29 core path is the comparable correctness portion. The previous serial run took 19m41, but its performance process ended with runner shutdown / exit 143; these are single-run observations, not a statistically valid speedup comparison.

The initial performance-evidence artifact contained 3,503 files and 393,754,884 bytes because it included the disposable Paper/Fabric workspace. Successful runs now retain only `performance-results/`; the workspace is retained only on benchmark failure.

## References

- [GitHub Actions jobs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-jobs)
- [Reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)
- [Sharing artifacts between jobs](https://docs.github.com/en/actions/tutorials/store-and-share-data)
- [Workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
- [GitHub Actions contexts](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts)
- [Gradle build cache](https://docs.gradle.org/9.7.1/userguide/build_cache.html)
- [Gradle configuration cache](https://docs.gradle.org/9.7.1/userguide/configuration_cache.html)
- [Gradle daemon](https://docs.gradle.org/9.7.1/userguide/gradle_daemon.html)
