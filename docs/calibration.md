# Controlled performance calibration

**Blocked.** The [private probe](controlled-runner.md#verified-private-route) verified routing only. The organization route used by the workflows below is unconfigured and the [controlled budget](performance-certification-budget.json) has no approved references. Keep certification disabled until the route, measurements and budget have been reviewed. The offline tests use temporary synthetic data only.

## Private controller evidence

The private controller and the public checkout have separate identities. The controller must verify current protected public main, then stage the clean checkout and its reviewed build in a fresh guest. Keep the public source SHA in `LOOTPROXY_CANDIDATE_SHA` and the controller SHA in GitHub's workflow context. Preserve the actual dispatch payload locally for the collector. Keep credentials, event payloads, private logs and raw measurements out of the public distribution.

For private collection, pass the independently reviewed `--controller-sha` explicitly to both `collect` and `build`. Use the same reviewed controller revision for the two distinct public reference commits. The guest must also pin `LOOTPROXY_CONTROLLER_SHA` and `LOOTPROXY_REVIEWED_SHA`. The admitted workflow sets `LOOTPROXY_VERIFIED_PUBLIC_REPOSITORY_ID` and `LOOTPROXY_VERIFIED_PUBLIC_SHA` after checking the public repository and its protected branch. The collector checks the dispatch, real Git checkout, build manifest, measured environment and replay against these inputs. It records both source and workflow identities in the receipt.

If an aarch64 guest reports a literal dash for its CPU model, independently identify the host processor before every run. Only private collection supports `--approved-host-cpu` on both commands, with a matching `LOOTPROXY_HOST_CPU_MODEL` guest pin. Keep the raw guest observation, the host model and the source of the attestation in the profile. Never override an actual reported CPU. A translated JVM requires a separate image identity and evidence set.

A private draft profile cannot be used by the public certification workflow. A reviewed end-to-end route is required before admitting any such budget. The commands below describe the separate organization workflow.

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

- Match one approved runner and image, CPU model/count and architecture, exact Linux `MemTotal`, Temurin 25 build, Gradle 9.7.1, Paper 26.3 build 272, [pinned upstream and mods](../scripts/runtime-dependencies.json), server JVM flags, prepared client launch and heap. Require identical expanded fixture digest, seed 10, 1,536 extra tables, 20 TPS target, 15-second steady windows and 200 ms RSS sampling. Use budget format 1, paired evidence format 1 and [measurement schema 2](measurement-windows.md).
- Each run has three counterbalanced pairs in baseline/enabled, enabled/baseline, baseline/enabled order. Keep the client stage outside the common RSS interval. The last enabled trial includes one explicit transfer with one client and an overlapping wave with two. Check phase order, raw ticks and RSS, counts, tails, receipt timing and cleanup. Each explicit transfer must complete on its first attempt in under 30 seconds. Both modes require a median steady p95 below 50 ms. A saturated control blocks operational acceptance.
- Compute separate limits for startup readiness, reload readiness, steady p95 MSPT, negative observed steady TPS, post-GC heap, post-GC RSS and common peak RSS. For each metric, calculate enabled minus baseline within every pair. Let `N` be the largest within-run baseline range across the references, and `D` the largest individual paired delta across them. The baseline range limit is `2 × N`. The median delta limit is `max(0, D) + N`. A zero historical range stays zero.
- For the candidate, compare the range of its three baselines and the median of its three paired deltas. A range above its limit yields **noisy**, with any excess deltas still reported. Otherwise an excess median delta yields **regression**. With complete comparable data inside both limits the statistical result is **pass**. Missing or invalid inputs block certification. A different machine or fixture remains uncalibrated. Operational acceptance is always required independently.
- Inspect every reload maximum above 1,000 ms separately, including the control. This diagnostic target has no effect on the statistical limits or the certification decision. Preserve all exceedances in the review record.

Run `python3.11 -m unittest discover -s scripts -p 'test_performance_reference.py' -v` for offline success, noise, regression, invalid evidence and provenance checks.
