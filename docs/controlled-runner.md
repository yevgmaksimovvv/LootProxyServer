# Controlled runner admission

The public repository belongs to a personal account. GitHub provides [restricted runner groups](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access) for organizations and enterprises. The owner approved a **separate private controller and disposable VM** for [#43](https://github.com/yevgmaksimovvv/LootProxyServer/issues/43). Only the identity probe has completed. The [controlled budget](performance-certification-budget.json) is empty. Certification remains blocked.

## Verified private route

The public repository has no access to the private runner. Ordinary pushes, pull requests and fork jobs stay on hosted runners. A runner label alone cannot enforce this separation.

1. Check that the private controller (repository ID `1503458288`) has exactly the owner as collaborator and only the reviewed workflow inventory. Review its main commit independently. Stop on any change to ownership, visibility, SHA, allowed workflow paths or pending jobs. No guest receives an operator credential.
2. Allow only an owner-initiated first-attempt manual dispatch of `.github/workflows/probe.yml@refs/heads/main`. Specify the full reviewed SHA on protected public main (repository ID `1482597314`). Confirm the exact controller revision and the single queued job before generating a [just-in-time runner configuration](https://docs.github.com/en/actions/reference/security/secure-use#using-just-in-time-runners) scoped to the private repository.
3. Start with a new guest, no shared caches or host directories, no SSH agent and an empty workspace. Check the worker's groups, capabilities, mounts and full sudo policy as administrator. Block access to the host and local network. Supply the reviewed public and controller SHAs and image identity independently. Grant no token permissions to the probe. It reads public repository and branch metadata, checks the guest and tools, and produces only a log receipt. It cannot issue a certificate, publish or run project code.
4. Verify the run and job identities, the logged receipt, completion and automatic removal from the runner list. Destroy the guest. Never repurpose the workspace. A different image or additional workflow requires its own admission review and probe.

### Observed on 2026-12-19

| Field | Verified value |
|---|---|
| Public protected main | [5103f001ebe2e6eaeb708571d796c90c31ab9bc8](https://github.com/yevgmaksimovvv/LootProxyServer/commit/5103f001ebe2e6eaeb708571d796c90c31ab9bc8) |
| Private controller main | `976879ed4c497d8958793536b4e83502b35cf3ce` |
| Probe workflow SHA-256 | `a560ac5691ed4b1bffee817f80f56c6d8ace8eee9fab5219742f98caf6acb654` |
| Private run / attempt / job | `50512312815` / 1 / `155859128078`, success |
| Runner / image | `lps-cert-01` / `lps-noble-arm64-988fa609-v1` |
| Guest | Ubuntu 24.04 aarch64, 4 virtual CPUs, 8 GiB allocated, 8,112,276 KiB visible |
| Tools | Temurin 25.0.5.1+2, Gradle 9.7.1, Actions runner 2.339.1 |
| Cleanup | Zero registered runners after the job. Guest deleted. |

Twelve private policy tests checked the actual guard and rejection paths, including untrusted events, wrong refs, altered SHAs, worker and image mismatch, dirty workspaces, mounts and privileges. The run log is available only to the owner. This ARM64 probe did not exercise the pinned x86-64 game libraries. It supplies no measurements for [calibration](calibration.md).

## Organization workflow prerequisites

The workflows in this public checkout use an organization group. That route is inactive. It would require separate authorization and the following controls.

Use a dedicated organization-managed group and label named `lootproxy-performance`. Approval of the organization, plan, repository ownership, access controls, machine and cost must precede provisioning. Confirm the plan supports restricting **both** the allowed repository and selected workflows. Verify those controls on the intended account before planning a transfer. See the [GitHub Enterprise Cloud group policy](https://docs.github.com/en/enterprise-cloud@latest/actions/how-tos/manage-runners/self-hosted-runners/manage-access) and [self-hosted runner security guidance](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners). Keep the route disabled if either restriction is unavailable.

1. Restrict the group to repository ID `1482597314` under its approved owner. Require review and protection of `main`, including workflow changes. Initially allow only `<owner>/LootProxyServer/.github/workflows/runner-probe.yml@refs/heads/main`. GitHub must enforce this allowlist outside the repository. A label, a workflow condition or a local container alone cannot isolate untrusted jobs.
2. Dedicate one ephemeral Linux worker to the group. Recreate it from an immutable versioned image for every job, with a fresh empty workspace, no production access, no inherited credentials or shared caches. Prepare Temurin 25, Gradle 9.7.1 and the [Ubuntu graphics stack](../README.md#isolated-game-integration-on-ubuntu) in the image. Keep the machine profile stable across comparisons. Set the image's `ImageVersion` and independently record the expected name and version in repository variables `LOOTPROXY_CERTIFICATION_RUNNER` and `LOOTPROXY_CERTIFICATION_IMAGE`.
3. Dispatch the [identity probe](../.github/workflows/runner-probe.yml) manually on reviewed main. It requests no token permissions, downloads no project code and writes no certificate or release. A mismatched worker stops before running toolchain probes. Review the run ID, attempt, workflow SHA, machine name, image, CPU model and count, architecture, memory, Java and Gradle against the approved inventory. A skipped job or a queued job does not demonstrate routing.
4. Only after independent review, restrict access for the [paired workload](../.github/workflows/performance-run.yml) to the reviewed main workflow only when called by the protected main reference or certification dispatches described in [certification prerequisites](performance.md#controlled-certification-and-publication). Ordinary pushes and pull requests stay on hosted runners. Collect and review independent references before certification. Leave publication off.

No probe is evidence of measured performance. Hardware identity and calibration are separate checks. Stop routing if the approved image, hardware, ownership or workflow restrictions change.
