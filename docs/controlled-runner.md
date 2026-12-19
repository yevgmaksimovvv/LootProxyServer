# Controlled runner admission

The public repository belongs to a personal account. GitHub provides [restricted runner groups](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access) for organizations and enterprises. The owner approved a separate private controller and disposable VM for [#43](https://github.com/yevgmaksimovvv/LootProxyServer/issues/43). The private route supports reference collection and a dry run. The separate organization route is inactive and is the only publication path.

## Verified private route

The public repository has no access to the private runner. Public pushes, pull requests and fork jobs use hosted runners. Enforce isolation with private repository access and a repository-scoped [just-in-time runner](https://docs.github.com/en/actions/reference/security/secure-use#using-just-in-time-runners).

1. Verify sole controller ownership, private visibility, reviewed controller main SHA and the exact workflow inventory. Admit a single owner-initiated `workflow_dispatch` on controller main, attempt 1. Pin the controller commit, current protected public main commit and guest image independently.
2. Check the single queued job's workflow, ref, run and attempt. Match the complete requested label set to the intended workflow. For the v3 probe and reference collection, `reference.yml` requires `self-hosted`, `Linux`, `ARM64` and `lps-cert-reference`. The reviewed `dry-run.yml` uses the same standard labels and `lps-cert-dry-run`. Verify the labels on the JIT registration and the assigned job. Labels select the worker within the private repository.
3. Recreate the approved guest for each job. Verify the service account, full sudo policy, capabilities, mount namespace and network isolation as administrator. Use an empty runner workspace and no shared caches, host directories, forwarded SSH agent or operator credentials. Permit only the approved system Rosetta mount on the mixed-architecture image. Stage verified inputs outside the runner workspace. Allow the HTTPS required by the workflow and block guest access to the host and LAN.
4. Match the job and receipt to the reviewed public and controller SHAs, run and attempt, assigned runner, approved image and toolchain. Verify completion and automatic removal from the runner list. Preserve the checked receipts privately and destroy the guest after evidence retrieval.

### Verified probe and current status

The [first isolation check](https://github.com/yevgmaksimovvv/LootProxyServer/blob/a08d05e78fb25120155a8a6bd465f815316615d8/docs/controlled-runner.md#observed-on-2026-12-19) used the original ARM64 image. It verified the private route only. Require a new admission review for changes to workflows or guest configuration, and probe the image before measurements.

On 2026-12-19, the v3 routing probe (run `50515368657`, attempt 1, job `155868542392`) succeeded on the disposable Ubuntu 24.04 ARM64 guest with four vCPUs and 8 GiB allocated. It reported a native ARM64 Paper JVM, x64 Gradle and Fabric client JVMs under Rosetta, Temurin 25.0.5.1+2 and Gradle 9.7.1. The original dispatch was compatible with the collector. No registered runners remained and the guest was deleted.

The probe checked admission and toolchain identity. Reference collection is in progress. Budget review, the public handoff and private dry run are pending. See [private calibration and replay](calibration.md#private-controller-evidence).

## Organization workflow prerequisites

The workflows in this public checkout use an organization group. That route is inactive. It would require separate authorization and the following controls.

Use a dedicated organization-managed group and label named `lootproxy-performance`. Approval of the organization, plan, repository ownership, access controls, machine and cost must precede provisioning. Confirm the plan supports restricting **both** the allowed repository and selected workflows. Verify those controls on the intended account before planning a transfer. See the [GitHub Enterprise Cloud group policy](https://docs.github.com/en/enterprise-cloud@latest/actions/how-tos/manage-runners/self-hosted-runners/manage-access) and [self-hosted runner security guidance](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners). Keep the route disabled if either restriction is unavailable.

1. Restrict the group to repository ID `1482597314` under its approved owner. Require review and protection of `main`, including workflow changes. Initially allow only `<owner>/LootProxyServer/.github/workflows/runner-probe.yml@refs/heads/main`. GitHub must enforce this allowlist outside the repository. A label, a workflow condition or a local container alone cannot isolate untrusted jobs.
2. Dedicate one ephemeral Linux worker to the group. Recreate it from an immutable versioned image for every job, with a fresh empty workspace, no production access, no inherited credentials or shared caches. Prepare Temurin 25, Gradle 9.7.1 and the [Ubuntu graphics stack](../README.md#isolated-game-integration-on-ubuntu) in the image. Keep the machine profile stable across comparisons. Set the image's `ImageVersion` and independently record the expected name and version in repository variables `LOOTPROXY_CERTIFICATION_RUNNER` and `LOOTPROXY_CERTIFICATION_IMAGE`.
3. Dispatch the [identity probe](../.github/workflows/runner-probe.yml) manually on reviewed main. It requests no token permissions, downloads no project code and writes no certificate or release. A mismatched worker stops before running toolchain probes. Review the run ID, attempt, workflow SHA, machine name, image, CPU model and count, architecture, memory, Java and Gradle against the approved inventory. A skipped job or a queued job does not demonstrate routing.
4. Only after independent review, restrict access for the [paired workload](../.github/workflows/performance-run.yml) to the reviewed main workflow only when called by the protected main reference or certification dispatches described in [certification prerequisites](performance.md#controlled-certification-and-publication). Ordinary pushes and pull requests stay on hosted runners. Collect and review independent references before certification. Leave publication off.

No probe is evidence of measured performance. Hardware identity and calibration are separate checks. Stop routing if the approved image, hardware, ownership or workflow restrictions change.
