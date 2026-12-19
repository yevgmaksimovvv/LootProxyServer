# Benchmark measurement schema 2

Use `measurement_schema: 2` in the environment, each paired trial, the capacity report and the budget profile identity. The budget container still uses format 1. Its historical profiles with lifetime `peak_rss_kib` are **uncalibrated** for these measurements. New references must use `common_peak_rss_kib`, match the runner and fixture, and exclude the candidate under test.

## Time and samples

Timestamps use Unix milliseconds on the same host. The monotonic wave deadlines remain independent of measurement timestamps. Each `*-ticks.tsv` line records end time, tick number, duration in ms, used heap bytes and active queue depth. Each `*-rss.tsv` line records sample time, current RSS and the process high-water mark in KiB.

The workflow records `ci-diagnostics/runtime-acquisition-start-ms.txt` before downloading the runtime artifact and `ci-diagnostics/runtime-acquisition-end-ms.txt` after verification and manifest capture. Both values are monotonic milliseconds on the same runner. Subtract the start from the end for the download and verification duration. A missing end marker leaves the duration unavailable.

For each window, include tick ends on **both** `tick_bounds_ms` limits. Calculate queue depth, heap and MSPT from just these ticks. Select current RSS separately using inclusive `rss_bounds_ms`. Reload and transfer windows, including initial sync, pad only RSS by 200 ms per side to accommodate the sampling cadence. Steady and two-client idle have no padding. A missing series fails the measurement.

Each distribution reports its own count, median, maximum and nearest-rank p95 and p99. For percentile p, sort ascending and use one-based rank `ceil(p × n)`. Observed TPS is `1000 × (n − 1) / tick_span_ms`. The span runs from the first to the last selected tick end. TPS is unavailable for zero elapsed time, including single-tick windows.

| Phase | First boundary | Last boundary |
| --- | --- | --- |
| Reload | Harness command timestamp | First tick end at or after observed publication, or at or after the resource event for baseline |
| Initial sync | Harness start before signaling clients | Last successful JEI parity observation |
| Explicit transfer | First client send | Last successful ACI completion |

The `reload` record separates command, resource event, first tick at or after the event, snapshot publication observed by the tick-end probe, logged rebuild duration, window end and worst tick duration. Publication and rebuild are null on baseline. Reload-to-ready ends at observed publication or the first baseline tick after the event. The expanded capacity reload must finish before initial sync. The worst tick includes other server work and host contention.

## Transfer evidence

The test client attaches a synchronous completion callback to ACI's data promise before connecting or explicitly sending. ACI completion measures the assembled payload becoming available. The next client tick reports `data_observed_ms`. Initial sync additionally records `jei_ready_ms` after parity checks. Explicit requests check the original decoder and do not repeat JEI registration.

The initial receipt is `aci_complete_ms` in the raw client record and `complete_ms` in the evaluation. Explicit records use `complete_ms` throughout. Server request timestamps stay separate. Initial duration starts at the first server request, explicit duration at the first send. If ACI replaced the initial promise or it had already completed, the receipt, duration and dependent aggregate statistics remain null. An observation under 30 seconds establishes an upper bound. A later observation without a receipt leaves the first-attempt deadline unverified and blocks acceptance. Only upstream timeout evidence counts as an initial timeout. Retries always fail.

## Matched memory

Compare three counterbalanced expanded-fixture pairs. For each metric, subtract baseline from enabled **within each pair** and report the median of those three differences.

For Paper, `common_rss_bounds_ms` starts at process launch and ends when the two-second post-GC stage closes, before any client launch or cleanup. Common, post-GC and client RSS intervals include the start and **exclude** the end. Use the maximum third column within the common interval. Linux [VmHWM](https://docs.kernel.org/filesystems/proc.html) records a process peak that can reflect earlier allocations. It cannot isolate a later stage by subtraction. Use the maximum sampled value, preserving earlier spikes.

Retain the sample count, last common current RSS, first post-GC current RSS and heap, full sampled lifetime high-water mark and client-stage current RSS distribution separately. Only the last enabled trial has a client interval, from launch through the start of cleanup. Missing common, post-GC or required client samples and inconsistent boundaries fail the measurement.

## Decision and replay

- **Operational checks block acceptance.** Require complete evidence, successful cleanup, parity, matching payloads, real overlap, first-attempt completion strictly under 30 seconds, and a steady median p95 below 50 ms for both modes. A saturated baseline blocks acceptance without attributing the stall to the bridge. The hosted matrix requires both fixtures and all 1, 2, 5 and 10 client jobs.
- **Reload diagnostics** flag each maximum above 1,000 ms, including baseline. Review every exceedance separately before controlled calibration. This engineering target is independent of steady p95 and has no certification authority.
- **Statistical checks** are diagnostic on hosted CI. Controlled certification additionally requires a calibrated PASS. No old profile is automatically converted.

Before a successful hosted paired job is accepted, replay rebuilds the measurements from the raw paired evidence and compares the full evaluation using the same candidate and hosted budget. Missing raw evidence or a mismatch fails the job. The hosted check does not create a certificate.

### Paired certification evidence

The paired journal records monotonic delays as well as the wall-clock timestamps used to select samples. Replay checks at least five seconds of warm-up before steady sampling, three seconds after reload and two seconds of post-GC sampling. The explicit transfer schedule allows twelve seconds after client readiness, credits elapsed idle time and sets a send time at least 2,500 ms ahead. Two server requests by the same player must be at least ten seconds apart. A journal without the timing observations cannot certify a candidate.

For the final paired overlap, both clients acknowledge the same wave from their render ticks. The driver allows 15 seconds for both acknowledgements within the existing 110-second wave deadline, then schedules one target 2,500 ms ahead. Each client stays in the acknowledging callback for at most 20 seconds, including the wait for the target. Replay checks the monotonic arming duration, wave token, both acknowledgement timestamps, release and first sends. This barrier only coordinates the start. Two entries must still be active together at a server tick end between the first explicit send and the last ACI completion. A queue peak during login cannot satisfy this check. Single requests and the capacity matrix retain their original schedule.

Certificate schema 2 binds paired evidence schema 2 to the candidate, workflow run and attempt, approved runner, reviewed budget digest and verified build manifest digest. The `statistical-certificate` Actions artifact contains `certificate.json`, `environment.json`, `paper-build.json`, `phases.json`, `harness-exit-code.txt`, `trials.json`, `network.json` and `evaluation.json`, plus a tick TSV and an RSS TSV for each of the six counterbalanced trials. The 19 inputs have individual SHA-256 digests. The release step retrieves the artifact from its own trusted run and verifies it again. The release uploads the verified distribution files. Replay evidence stays in Actions artifacts.

Replay checks the full journal from setup and warm-up through all trials, the last enabled trial's two-client stages, report and final cleanup. It checks nesting and phase order while accepting either order of client completions within a wave. It derives windows from phase markers and reconstructs per-client transfer durations from send and receipt observations. It uses the original evaluator on the reconstructed trials and checks that every stored trial, transfer and evaluation agrees. Duplicate JSON fields, duplicate or out-of-order samples, count mismatches, missing required samples or observations and extra files in the certificate artifact invalidate verification. RSS sampling is periodic with scheduler jitter. An observed gap in RSS alone cannot identify how many samples were taken.

Follow the [reference review and controlled preflight](calibration.md#replay-the-downloads-offline) to prepare the reviewed budget. Preflight requires the approved runner and image. The offline verifier checks the downloaded build tree and evidence without publishing:

```sh
python3.11 scripts/performance_certification.py verify \
  --root "$BUILD_TREE" --evidence "$EVIDENCE_DIR" \
  --budget docs/performance-certification-budget.json \
  --candidate "$CANDIDATE_SHA" --run-id "$RUN_ID" --run-attempt "$RUN_ATTEMPT" \
  --approved-runner "$APPROVED_RUNNER" --approved-image "$APPROVED_IMAGE"
```

Use the candidate checkout and its reviewed budget. An attempt change requires fresh evidence for that attempt. Reference collection can reuse the raw paired measurements without passing a budget to `replay_evaluation`. Reference provenance and a reviewed compatible budget are separate requirements for a future controlled PASS.

Run the deterministic collector/replay fixture with `python3.11 -m unittest discover -s scripts -p 'test_performance_certification.py' -v`. The original [audit run](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49568179736) predates the new completion markers.
