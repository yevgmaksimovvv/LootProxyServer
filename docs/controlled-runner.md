# Controlled runner admission

The personal repository uses a separate private controller and disposable VM for reference collection and candidate measurements. See [#43](https://github.com/yevgmaksimovvv/LootProxyServer/issues/43) for the isolation decision. The owner verifies release evidence and publishes from a local checkout.

## Verified private route

The public repository has no access to the private runner. Public pushes, pull requests and fork jobs use hosted runners. Enforce isolation with private repository access and a repository-scoped [just-in-time runner](https://docs.github.com/en/actions/reference/security/secure-use#using-just-in-time-runners).

1. Verify sole controller ownership, private visibility, reviewed controller main SHA and the exact workflow inventory. Admit a single owner-initiated `workflow_dispatch` on controller main, attempt 1. Pin the controller commit, current protected public main commit and guest image independently.
2. Check the single queued job's workflow, ref, run and attempt. Match the complete requested label set to the intended workflow. For the v3 probe and reference collection, `reference.yml` requires `self-hosted`, `Linux`, `ARM64` and `lps-cert-reference`. The reviewed `dry-run.yml` uses the same standard labels and `lps-cert-dry-run`. Verify the labels on the JIT registration and the assigned job. Labels select the worker within the private repository.
3. Recreate the approved guest for each job. Verify the service account, full sudo policy, capabilities, mount namespace and network isolation as administrator. Use an empty runner workspace and no shared caches, host directories, forwarded SSH agent or operator credentials. Permit only the approved system Rosetta mount on the mixed-architecture image. Stage verified inputs outside the runner workspace. Allow the HTTPS required by the workflow and block guest access to the host and LAN.
4. Match the job and receipt to the reviewed public and controller SHAs, run and attempt, assigned runner, approved image and toolchain. Verify completion and automatic removal from the runner list. Preserve the checked receipts privately and destroy the guest after evidence retrieval.

### Historical admission checks

The [first isolation check](https://github.com/yevgmaksimovvv/LootProxyServer/blob/a08d05e78fb25120155a8a6bd465f815316615d8/docs/controlled-runner.md#observed-on-2026-12-19) used the original ARM64 image. It verified the private route only. Require a new admission review for changes to workflows or guest configuration, and probe the image before measurements.

On 2026-12-19, the v3 routing probe (run `50515368657`, attempt 1, job `155868542392`) succeeded on the disposable Ubuntu 24.04 ARM64 guest with four vCPUs and 8 GiB allocated. It reported a native ARM64 Paper JVM, x64 Gradle and Fabric client JVMs under Rosetta, Temurin 25.0.5.1+2 and Gradle 9.7.1. The original dispatch was compatible with the collector. No registered runners remained and the guest was deleted.

Two subsequent [reference runs](calibration.md#reference-set-of-19-december-2026) established the budget for this guest profile. Require a separate public handoff and a fresh private dry run for each candidate.

Verify the approved image and hardware before routing any measurement job. A successful identity probe establishes runner identity. Calibration requires separate benchmark runs.
