# Continuous integration

Start with the [CI workflow](../.github/workflows/ci.yml), [performance methodology](performance.md#method) and [integration coverage](integration-coverage.md). Check the [Actions runs](https://github.com/yevgmaksimovvv/LootProxyServer/actions/workflows/ci.yml) for the exact commit you intend to use.

## Workflow contract

CI validates the exact GitHub proposed merge SHA (both parents must match the pull_request event); main pushes validate their exact SHA. A NUL-delimited raw diff determines the scope. Unknown, mixed, executable documentation, renamed, deleted, mode-changed, production, workflow and dependency paths use full scope. Ordinary is limited to modifications of the three known native unit-test files; it is not a production-change timing claim.

| Scope | Documentation check | Build + runtime | Both real integration jobs | Full operational performance |
| --- | --- | --- | --- | --- |
| docs | Required | Skip | Skip | Skip |
| ordinary | Skip | Required | Required | Skip |
| full | Skip | Required | Required | Required |

Docs-only permits ordinary modifications to README.md or CHANGELOG.md without changed code spans, fenced code or raw tags. The check validates UTF-8, local links and URL syntax. The stable required fast-gate always runs and rejects any missing, failed, cancelled or unauthorized skipped job. A change under `docs/` takes full scope.

Run `python3 scripts/check_docs.py` from the repository root to verify local targets and Markdown anchors in README, CHANGELOG and `docs/`. Use `python3 scripts/check_docs.py --external` for the network report. Unreachable or rate-limited destinations can require a later check.

[Build candidate](../.github/workflows/build.yml) and [runtime preparation](../.github/workflows/runtime.yml) run concurrently. Their verified artifacts feed three isolated [integration jobs](../.github/workflows/integration.yml) and, for full scope, the [performance runner](../.github/workflows/performance-run.yml). The required fast-gate accepts only complete operational success. The hosted statistical outcome remains visible but cannot certify a release. Ordinary main pushes do not publish. The separate [controlled certification workflow](../.github/workflows/performance-certification.yml) dispatches on the exact current main SHA. Its private handoff mode runs the public build, runtime, integration and operational gates with publication disabled. The organization route is inactive and is the only route with a release job. It requires an approved organization runner, a reviewed budget and a fresh calibrated certificate for the exact build. See [certification prerequisites](performance.md#controlled-certification-and-publication). The standalone [performance orchestrator](../.github/workflows/performance.yml) supports exact-SHA dispatch and weekly Monday 03:00 UTC diagnostic runs on hosted resources; it does not certify performance or publish. It is read-only for caches and has its own queue; obsolete CI PR runs are cancelled.

## Artifacts and runtime

The build artifact contains the four distribution JARs, original upstream Fabric JARs, smoke fixture, agent dependency report and a SHA-256 manifest recording candidate and upstream commits. Each consumer verifies all bytes before use. Native compiles against the original common classes/resources, not prebuilt upstream releases. No arbitrary build directories are shared.

The separate CI runtime artifact transfers only pinned, verified original mod JARs with their own MIT notice and no nested JARs/Minecraft classes. JEI and Mezz Config were eligible; JRei lacked sufficient embedded evidence and uses direct official acquisition. Paper 26.3 build 272 uses the content-addressed official URL and SHA-256 independently verified in [#48814602421](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48814602421). Paperclip launches directly with JDK 25; the agent is present only for enabled runs. Paper bootstrap can still fetch official Mojang inputs. No Minecraft/Paper bootstrap, full Gradle Home or CI-only runtime artifacts are redistributed in release. See [runtime pins](../scripts/runtime-dependencies.json), [Paper's license](https://github.com/PaperMC/Paper/blob/d749869f85d9477d43706ba7b2f76b4be2a9f5e5/LICENSE.md) and [Minecraft EULA](https://www.minecraft.net/en-us/eula). This is a technical inventory, not blanket redistribution clearance.

Fixture preparation is explicit and side-effect-free on import. Existing unmarked/symlinked local fixture directories are rejected; move them aside before using the harness. Smoke starts Paper and prepares the independent Fabric client concurrently, waits for both and then launches the real client using supported Loom `runClient --offline`. Each benchmark scenario prepares one Loom launch graph and reuses it across separate Java processes. Each process has its own username, writable game directory and LWJGL extraction directory. Paired baseline and enabled trials still run sequentially. Upstream ALI/ACI/JEI parity, reload, reconnect, failed rebuild, both real 90-second retry cycles and recovery remain required. No game assertion is retried or shortened. Direct downloads and client preparation retry only explicitly classified transient acquisition failures, not integrity failures or arbitrary unknown-plugin errors. Detailed preflight logs retain the actual repository/status evidence. Offline Gradle does not mean all game bootstrap is network-independent.

## Dependency and cache policy

The canonical runtime/toolchain/upstream pins are checked by validate_pins.py. The upstream revision is unchanged; common/Fabric build uses supported `-Pneoforge_enabled=false -Pforge_enabled=false` flags, not a fork or a patched upstream checkout. External actions are pinned to immutable Node 24 release commits. Native, agent and client lock the selected resolved compile/runtime/test/CPD configurations in strict mode. Native and client additionally enforce Gradle SHA-256 dependency verification (including plugin/buildscript artifacts and metadata) in strict mode; the checked-in XML is derived from two independent clean resolutions and official artifact downloads, not an unchecked generation run.

The [review #48828706739](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48828706739) reconciled 503 identical native artifacts plus nine independently source-checked metadata-only entries (512 pins), and 437 identical client artifacts plus seven source-checked entries (444 pins). Across both projects 118 direct/unique Maven artifacts were independently fetched and hash-matched. The exact Loom-generated net.minecraft:minecraft-merged-130c51ffa2:26.3 JAR is the only explicit exemption: its independent builds have different archive hashes; Loom merges Mojang input JARs verified using version metadata. No broad group or wildcard exemption. Locally built ALI/ACI and bridge JARs use the candidate manifest. Gradle does not verify changing SNAPSHOT dependencies or local/generated artifacts in the same way as immutable external artifacts; inherited spark-api:0.1-SNAPSHOT is a known limitation. The pinned upstream checkout's own dependency graph, Mojang assets and bootstrap downloads are governed by upstream/Loom/Paper rather than our native/client XML. Checksum pins provide integrity relative to reviewed bytes, not a universal proof of publisher signatures. See [Gradle verification](https://docs.gradle.org/9.7.1/userguide/dependency_verification.html) and [locking](https://docs.gradle.org/9.7.1/userguide/dependency_locking.html). Review provenance and changes before regenerating pins; never disable verification to obtain green CI.

The pinned setup-gradle action manages the Gradle User Home cache. Integration and benchmark jobs exclude native build-cache data.

| CI job | Push to main | Ordinary PR | Same-repository warm PR for #15 |
| --- | --- | --- | --- |
| Build | Read/write | Read | Read/write |
| Integration, happy-path | Read/write | Read | Read/write |
| Integration, transport and failure-recovery | Read | Read | Read |
| Performance, paired | Read/write | Read | Read |
| Performance, 1/2/5/10 clients | Read | Read | Read |

Only `ci-warm/*` PRs into `ci-warm-base/15` can prime their own merge-ref caches. They cannot populate main or unrelated PR caches. The same happy-path job owns APT writes. `ci-cold/*` disables Gradle and APT caches. Standalone performance and hosted certification prerequisites are read-only. Controlled benchmarks and the reference build disable caching.

Do not equate Gradle distribution or APT cache hits with Gradle User Home hits. The runner's preinstalled tools are not removed. Upstream's daemon setting is unchanged; no speculative configuration cache or new cache provider.

[Headless graphics](../.github/actions/setup-headless-graphics/action.yml) refreshes signed Ubuntu package indexes (targeted official updates/security when available, otherwise normal discovery), resolves the exact package plan and restores only matching .deb archives. Only the happy-path writer saves that shared APT key. Cache failures fall back to signed package acquisition; actual EGL, Mesa and Vulkan checks remain required.

## Evidence and acceptance

The fast-gate timer starts before changes-job checkout and ends at the gate enforcement step after all applicable jobs; it includes intervening job scheduling, excludes the initial runner queue and is not the aggregator job's duration. Report full benchmark separately from ordinary test-only PRs. Docs-only goal <=60s; ordinary genuine warm median objective <=480s. Cold-cache runs must pass; their median is reported, not an automatic time-based gate. Use at least three successful comparable cold and three genuinely warm runs, a stable base and the same measurement PR/ref for priming and reuse. Record runner image/CPU, exact candidate, Gradle cache matched keys/scope, bytes and restore/save durations, and every failed/cancelled attempt. If warm timing misses after measured changes, report the residual critical path for architectural review; never shorten the real ALI retry window.

The mandatory benchmark validates complete evidence and hard operational limits. Historical comparison is diagnostic on hosted runners (including REGRESSION, NOISY and UNCALIBRATED); only a valid controlled calibrated PASS can certify release performance. The required job still fails on any operational or evidence failure. See [performance method](performance.md).

### Historical evidence

- [Issue #15](https://github.com/yevgmaksimovvv/LootProxyServer/issues/15) closed on 2026-12-11. [PR #21](https://github.com/yevgmaksimovvv/LootProxyServer/pull/21) and the [architectural reassessment](https://github.com/yevgmaksimovvv/LootProxyServer/issues/15#issuecomment-7627259030) record the earlier timing work.
- On 2026-12-15, the GitHub-hosted Ubuntu 26.04 check for [PR #30](https://github.com/yevgmaksimovvv/LootProxyServer/pull/30) tested proposed merge `bfe3a58b7290559c4951b4fd8c2ca8093f3452ed` and passed all five performance jobs ([PR run 49546094928](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49546094928)). The GitHub-hosted [main run 49568179736](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49568179736) tested merge commit `85aa2d7e70d17592a39ff37a2d3555a594069506` with the same tree. The [ten-client job](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49568179736/job/152627337903) reached its 30-minute limit and left no scenario artifact. Both integration jobs and the other four performance jobs passed. The [fast gate](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49568179736/job/152655205251) rejected the incomplete matrix and the overall run was cancelled. Both runs were hosted operational checks.
- The original serial benchmark in [#48061705061](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48061705061) was interrupted after about 19m37s; not a successful ordinary sample.
- The old main run [#48583251357](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48583251357) failed before game startup (empty Ubuntu source file and Maven Central 429). Direct Paper launcher and runtime preparation passed [#48815312666](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48815312666) (556s) and [#48817339723](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48817339723) (572s).
- Synthetic-merge full CI [#48819859372](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48819859372) passed in 779s with a new v2 Gradle User Home cache miss; docs-only [#48820039399](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820039399) passed in 20s.
- Earlier ordinary cold attempts [740s](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820392273), [632s](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820413757), [590s](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820431901) passed. Cache-enabled attempts [516s](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820453273), [575s failure](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820468350), [561s](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48820487660) missed Gradle User Home. The failure was unresolved Loom marker 1.17.493 without HTTP status; its exact historical transport cause is undetermined. Successful detailed cold log [#48823285228](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48823285228/job/150119983045) shows the marker and implementation downloaded from Architectury after unrelated repository misses. Route those exact modules to that repository and retain explicit transport diagnostics.
- The three earlier priming attempts [1](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48823561060), [2](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48823570406), [3](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48823572762) failed the strict parent check because the base moved. They are not warm samples. Do not weaken parent validation.
- Initial cold platform comparison [#48826990719](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/48826990719) measured 171.14s vs 118.62s and excluded NeoForge. Exact archive hashes differed only for generated Architectury injector identifiers; normalized comparison is recorded in the PR evidence.

References: [setup-gradle cache keys](https://github.com/gradle/actions/blob/8da46b539cd8fe6ab27ca75128919a18d757604c/docs/setup-gradle.md#cache-keys), [GitHub cache scope](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching), [workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).

### Investigating a missing capacity result

If the runner stops before upload, look for the last surviving `PHASE START`,
`WAVE WAIT` and `PERF RESOURCES` lines. Each heartbeat counts running and
observed process groups. It sums RSS (KiB), CPU ticks and threads over
the groups observed in that sample. Shared pages can be counted more than
once. The client stage counts and latest server tick and queue depth reflect
log progress and can lag behind execution.

On Linux, compare `MemAvailable` and `SwapFree` (KiB) with
[memory pressure](https://docs.kernel.org/accounting/psi.html) over the
last ten seconds and the cumulative stall time in microseconds. Compare
changes in the host-wide `oom_kill`, `pswpin` and `pswpout` counters between
samples. The swap counters count pages. A missing or null value means
there was no observation. A shutdown or a host counter alone cannot
identify a failed process. Losing the runner can also lose the job log.
Missing evidence still fails the gate.
