# Controlled performance calibration

The [controlled budget](performance-certification-budget.json) applies only to a non-publishing dry run on the [private v3 route](controlled-runner.md#verified-probe-and-current-status). An organization workflow needs its own references. See [#54](https://github.com/yevgmaksimovvv/LootProxyServer/issues/54) for the review and archive locations. Raw measurements are restricted to the owner.

## Reference set of 19 December 2026

Both protected main revisions passed full CI. The first introduced synchronized explicit requests. The second added a private budget evaluator without changing the paired workload. Each private job ran once, on a fresh four-vCPU guest with 8,112,276 KiB of visible RAM. Both used the same reference controller, toolchain and fixture. The independently built Fabric JARs differed only in generated Architectury identifiers in four platform helper classes and their paths. Verify each pair against its own build manifest. The runs passed operational checks and had no historical calibration of their own.

| Public build | Private run | Single / concurrent A / B (ms) | Maximum reload tick by pair, baseline / enabled (ms) |
| --- | --- | --- | --- |
| [fd20fdf](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/50526108309) | 50528058746 | 341 / 691 / 650 | 989 / 1,056 · 583 / 1,254 · 601 / 1,237 |
| [49441cf](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/50528840211) | 50531074875 | 317 / 437 / 515 | 3,111 / 1,087 · 810 / 1,284 · 877 / 2,604 |

All six enabled reloads exceeded the one-second diagnostic target. Rebuilds took 473–980 ms. A baseline tick also reached 3,111 ms, so the whole pause cannot be attributed to the bridge. Review reload safety separately from the steady-state gate.

The [limit calculation](#reproduce-the-decision) retains all observations, including a 30,428 ms startup and a 505,184 KiB paired post-GC RSS increase. The resulting median delta limits of 25,811 ms for startup and 518,184 KiB for post-GC RSS can miss smaller regressions. These two runs establish a comparison for this machine only.

Earlier schema 1 measurements are excluded. In one failed run the first client completed 601 ms before the second sent its request. Schema 2 requires both render ticks to acknowledge the wave before release. The server queue still determines whether the transfers overlap. Hosted jobs, probes and the candidate under review never supply reference samples.

## Private controller evidence

### Prepare and collect

1. Select at least two independently reviewed, known-good commits. Each must be current protected public main at dispatch and have a distinct workflow run ID. Exclude the dry-run candidate. Record the SHA, rationale, run and attempt, build and runtime digests, runner and image independently.
2. Apply the [admission checks](controlled-runner.md#verified-private-route) to each fresh guest. Download and verify the build and runtime outside the guest. Stage a clean checkout and its verified build and approved guest runtime. Preserve native ARM64 Paper and x64 Gradle/Fabric under Rosetta across the paired trials. Pin the independently approved digests, public SHA, controller SHA, runner image and host CPU. Keep the runner workspace empty. On the v3 image, prepare the ARM64 runtime on the guest. Compare it with the verified hosted runtime manifest, allowing only the recorded architecture to differ. Verify the Paper download and preload Loom with strict dependency verification in a separate disposable copy of the same client project. Keep the Gradle home local to this one fresh guest. The timed harness recreates its project and repeats launch preparation under its normal 240-second limit.
3. Dispatch the reviewed private `reference.yml` on controller main, attempt 1, with `candidate_sha`, `approved_host_cpu` and `probe_only=false`. The probe must report collector-compatible dispatch. Collection requires the original dispatch payload with the full workflow path and ref. Preserve that file unchanged. Confirm `lps-cert-reference` on the requested job and assigned runner.
4. Require the paired operational result and a verified reference receipt. Retrieve the exact [paired inputs](measurement-windows.md#paired-certification-evidence) and `reference.json` privately. Match the run, attempt, source, controller, runner and image to the receipt. Record the reference digest from the trusted job output, independently of the archive.

For a guest whose CPU model is reported as a literal dash, the collector accepts the independently attested host CPU using `--approved-host-cpu` and the matching `LOOTPROXY_HOST_CPU_MODEL` guest pin. Use the same reviewed reference controller commit for both runs.

### Replay the two references

Extract each reference into a separate empty directory. From a reviewed checkout, supply the independently recorded digests and store the draft outside the repository.

```sh
set -eu
umask 077
review_dir="$(mktemp -d)"
python3.11 scripts/performance_reference.py build \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE" \
  --controller-sha "$REFERENCE_CONTROLLER_SHA" --approved-host-cpu "$APPROVED_HOST_CPU" \
  --candidate "$CANDIDATE_SHA" \
  --reference "$FIRST_DIR" "$FIRST_REVIEWED_SHA256" \
  --reference "$SECOND_DIR" "$SECOND_REVIEWED_SHA256" \
  > "$review_dir/budget.json" 2> "$review_dir/limits.log"
```

Rebuild independently from the authenticated archives and review the resulting limits, reload diagnostics and profile. A draft requires independent review before it is committed or used for handoff.

### Prepare and replay the private dry run

1. After budget approval and inclusion in the reviewed public candidate, dispatch [controlled certification](../.github/workflows/performance-certification.yml) on current protected public main with `candidate_sha`, `private_preflight=true`, `publish=false` and the independently approved `private_budget_sha256`. Use attempt 1. Require preflight, build, runtime, all three integration scenarios, all five operational performance jobs, the aggregate and `private-handoff` to succeed. Organization certification and release must be skipped.
2. Check the exact attempt and verify the handoff receipt and public build and runtime manifests outside the guest. Stage the unchanged handoff receipt, approved budget, clean checkout and verified inputs in a fresh guest. Pin the approved public run and attempt, the controller and reference controller SHAs, budget, build, public runtime, guest runtime and handoff digests in the operator-controlled guest environment. The hosted x64 and guest ARM64 runtime manifests have separate digests.
3. Dispatch the reviewed private `dry-run.yml` on controller main with `candidate_sha`, `build_run_id`, `build_run_attempt=1`, `approved_host_cpu` and `publish=false`. Match the queued job and JIT registration to `lps-cert-dry-run`. The controller rechecks protected public main, the public attempt's job inventory and handoff digest before live preflight. It runs paired measurements and requires operational PASS and calibrated statistical PASS.
4. Retrieve the exact 19 paired inputs and `dry-run.json` privately. Take the expected `dry_run_sha256` from the trusted job output. Use the same clean public checkout, committed budget, verified build artifacts and guest runtime manifest. Set the variables from the checked handoff, dispatch and job records.

```sh
python3.11 scripts/performance_private.py verify \
  --root "$REPLAY_ROOT" --evidence "$EVIDENCE_DIR" \
  --candidate "$CANDIDATE_SHA" --build-run-id "$PUBLIC_RUN_ID" --build-run-attempt 1 \
  --run-id "$PRIVATE_RUN_ID" --run-attempt 1 --workflow-sha "$DRY_RUN_CONTROLLER_SHA" \
  --reference-controller "$REFERENCE_CONTROLLER_SHA" \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE" \
  --approved-host-cpu "$APPROVED_HOST_CPU" \
  --budget-sha256 "$APPROVED_BUDGET_SHA256" --build-manifest-sha256 "$BUILD_MANIFEST_SHA256" \
  --runtime-manifest-sha256 "$GUEST_RUNTIME_MANIFEST_SHA256" \
  --dry-run-sha256 "$REVIEWED_DRY_RUN_SHA256"
```

Verify the printed digest and confirm no release or tag was created. Keep event payloads, private logs, raw measurements and operator credentials private. A private dry-run receipt records replay of one paired workload. Publication requires a fresh certificate from the separately authorized organization route.

## Organization workflow calibration

The following procedure applies to the inactive [organization route](controlled-runner.md#organization-workflow-prerequisites).

## Select the controls before measuring the candidate

1. Confirm the trusted workflow restriction outside the repository and review the identity probe against the approved inventory. Use a fresh, isolated Linux worker without shared caches for each run. Record the approved runner name and versioned image independently of the downloads.
2. Select at least two known-good, reviewed commits on protected `main`. Record the selection rationale and any excluded runs before inspecting the candidate result. Require different full commit SHAs and different workflow run IDs. [GitHub retains the run ID on a retry](https://docs.github.com/en/actions/reference/workflows-and-actions/variables). Record the attempt as well. A retry of one reference cannot provide the second reference.
3. For each commit, dispatch `performance-reference.yml` at that reviewed main SHA. This route runs only the paired workload, without a historical budget, certificate or publication. Require a successful operational result and an uncalibrated statistical result. Inspect the complete job, build manifest, machine inventory, cleanup, tail latency, failed attempts and any reload flags before admitting the evidence. Keep the candidate under judgment out of the reference set.

The collector verifies the build manifest, workflow identity, runner and image, then [replays](../scripts/performance_replay.py) all six trials. The job runs the following commands after producing the paired measurements.

```sh
python3 scripts/performance_evaluator.py --results performance-results --candidate-sha "$GITHUB_SHA"
python3 scripts/performance_reference.py collect --candidate "$GITHUB_SHA" \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE"
```

Archive the `controlled-reference` artifact for each reviewed run and preserve the separate build manifest. Check that the manifest digest equals `build_manifest_sha256` in the reference. Copy each `reference_sha256` from the trusted job output into the review record alongside the full SHA and run-attempt link. A checksum supplied by the download itself cannot establish provenance. Keep the raw archives and trusted records available after Actions retention expires.

## Replay the downloads offline

Extract each `controlled-reference` into its own empty directory. Each directory must contain exactly the [19 paired inputs](measurement-windows.md#paired-certification-evidence) plus `reference.json`. The latter records a versioned identity, source job link, build and input digests, six reload maxima and the control and enabled series. The script replays every archive, compares it with its reviewed digest and stored values, rejects duplicate raw inventories, and sorts the results by run ID.

Use the reviewed checkout. Set the two digest variables from the independent review record and supply the intended candidate SHA. Write the draft outside the repository.

```sh
set -eu
review_dir="$(mktemp -d)"
python3.11 scripts/performance_reference.py build \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE" \
  --candidate "$CANDIDATE_SHA" \
  --reference "$FIRST_DIR" "$FIRST_REVIEWED_SHA256" \
  --reference "$SECOND_DIR" "$SECOND_REVIEWED_SHA256" \
  > "$review_dir/budget.json" 2> "$review_dir/limits.log"
python3.11 scripts/performance_certification.py preflight \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE" \
  --candidate "$CANDIDATE_SHA" --budget "$review_dir/budget.json"
```

Repeat `--reference` for any additional reviewed runs. Independently rebuild the draft from the same raw archives, compare its bytes and recomputed limits, and review the run links and checksums. Only an explicit reviewed change to the controlled budget can admit the profile. Preflight validates that profile and excludes reference candidates. It cannot authenticate the original job or measure the current hardware. The candidate must still match during evaluation and certification. Supply `--approved-image` on local verification or set `LOOTPROXY_CERTIFICATION_IMAGE` independently.

## Reproduce the decision

- Match one approved runner and image, CPU model/count and architecture, exact Linux `MemTotal`, Temurin 25 build, Gradle 9.7.1, Paper 26.3 build 272, [pinned upstream and mods](../scripts/runtime-dependencies.json), server JVM flags, prepared client launch and heap. Require identical expanded fixture digest, seed 10, 1,536 extra tables, 20 TPS target, 15-second steady windows and 200 ms RSS sampling. Use budget format 1, paired evidence format 2 and [measurement schema 2](measurement-windows.md).
- Each run has three counterbalanced pairs in baseline/enabled, enabled/baseline, baseline/enabled order. Keep the client stage outside the common RSS interval. The last enabled trial includes one explicit transfer with one client and an overlapping wave with two. Check phase order, raw ticks and RSS, counts, tails, receipt timing and cleanup. Require both render acknowledgements before release and two active queue entries at the same tick end inside the explicit transfer window. Each explicit transfer must complete on its first attempt in under 30 seconds. Both modes require a median steady p95 below 50 ms. A saturated control blocks operational acceptance.
- Compute separate limits for startup readiness, reload readiness, steady p95 MSPT, negative observed steady TPS, post-GC heap, post-GC RSS and common peak RSS. For each metric, calculate enabled minus baseline within every pair. Let `N` be the largest within-run baseline range across the references, and `D` the largest individual paired delta across them. The baseline range limit is `2 × N`. The median delta limit is `max(0, D) + N`. A zero historical range stays zero.
- For the candidate, compare the range of its three baselines and the median of its three paired deltas. A range above its limit yields **noisy**, with any excess deltas still reported. Otherwise an excess median delta yields **regression**. With complete comparable data inside both limits the statistical result is **pass**. Missing or invalid inputs block certification. A different machine or fixture remains uncalibrated. Operational acceptance is always required independently.
- Inspect every reload maximum above 1,000 ms separately, including the control. This diagnostic target has no effect on the statistical limits or the certification decision. Preserve all exceedances in the review record.

Run `python3.11 -m unittest discover -s scripts -p 'test_performance_reference.py' -v` for offline success, noise, regression, invalid evidence and provenance checks.
