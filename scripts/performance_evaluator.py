"""Validate required benchmark evidence and operational limits."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import statistics

from performance_measurements import MEASUREMENT_SCHEMA, RSS_PADDING_MS, bounds, paired_metric, reload_check

METRICS = {
    "startup_ready_ms": lambda row: row["startup_ready_ms"],
    "reload_ready_ms": lambda row: row["reload_ready_ms"],
    "steady_p95_mspt": lambda row: row["windows"]["steady"]["mspt"]["p95"],
    "steady_tps_loss": lambda row: -row["windows"]["steady"]["observed_tps"],
    "post_gc_heap_bytes": lambda row: row["post_gc_used_heap_bytes"],
    "post_gc_rss_kib": lambda row: row["post_gc_rss_kib"],
    "common_peak_rss_kib": lambda row: row["common_peak_rss_kib"],
}


def number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name}: expected finite numeric measurement")
    return value


def positive_integer(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name}: expected positive integer")
    return value


def log_integer(value, name):
    # re.findall() in performance.py serializes log captures as decimal strings.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"{name}: expected decimal log capture")
    return positive_integer(int(value), name)


def require_schema(record):
    if positive_integer(record["measurement_schema"], "measurement schema") != MEASUREMENT_SCHEMA:
        raise ValueError("Incompatible measurement schema")


def validate_distribution(row):
    size = positive_integer(row["n"], "samples")
    values = [number(row[key], key) for key in ("median", "p95", "p99", "max")]
    if values != sorted(values) or values[0] < 0:
        raise ValueError("Invalid measurement distribution")
    return size


def validate_window(window, count, padding=RSS_PADDING_MS):
    start, end = bounds(*window["tick_bounds_ms"])
    if bounds(*window["rss_bounds_ms"]) != [start-padding, end+padding]:
        raise ValueError("RSS bounds differ from declared sampling policy")
    n = validate_distribution(window["mspt"])
    if n != validate_distribution(window["heap_used_bytes"]):
        raise ValueError("Tick and heap sample counts differ")
    validate_distribution(window["rss_kib"])
    span = window["tick_span_ms"]
    if type(span) is not int or not 0 <= span <= end-start or (n == 1 and span):
        raise ValueError("Invalid tick span")
    if span == 0:
        if window["observed_tps"] is not None:
            raise ValueError("No elapsed time to establish TPS")
    elif number(window["observed_tps"], "observed TPS") != (n - 1) * 1000 / span:
        raise ValueError("Invalid observed TPS")
    queue = window["max_active_transfers"]
    if type(queue) is not int or not 0 <= queue <= count:
        raise ValueError("Invalid active-transfer count")
    return queue


def validate_reload(row, snapshot):
    reload = row["reload"]
    window = row["windows"]["reload"]
    validate_window(window, 0)
    command, event = bounds(reload["command_ms"], reload["event_ms"])
    first, end = bounds(reload["first_tick_ms"], reload["end_ms"])
    if first < event or window["tick_bounds_ms"] != [command, end]:
        raise ValueError("Inconsistent reload interval")
    if snapshot is None:
        if reload["publication_ms"] is not None or reload["rebuild_ms"] is not None or end != first:
            raise ValueError("Unexpected baseline publication")
    else:
        ready = positive_integer(reload["publication_ms"], "publication")
        if (not event <= ready <= end or number(reload["rebuild_ms"], "rebuild") < 0
                or reload["rebuild_ms"] != snapshot[2]):
            raise ValueError("Invalid reload publication or rebuild")
    if number(reload["worst_tick_ms"], "worst tick") != window["mspt"]["max"]:
        raise ValueError("Inconsistent worst reload tick")
    return reload


def validate_trial(row):
    require_schema(row)
    start, end = bounds(*row["common_rss_bounds_ms"])
    gc_start, gc_end = bounds(*row["post_gc_bounds_ms"])
    steady = row["windows"]["steady"]
    validate_window(steady, 0, padding=0)
    snapshot = row["snapshot_reload_bytes_chunks_ms"]
    if row["enabled"] != (snapshot is not None):
        raise ValueError("Invalid trial snapshot mode")
    reload = validate_reload(row, snapshot)
    command = reload["command_ms"]
    if (not start < steady["tick_bounds_ms"][0] <= steady["tick_bounds_ms"][1] <= command
            or not reload["end_ms"] < gc_start < gc_end == end
            or row["reload_event_ms"] != reload["event_ms"] - command
            or row["reload_first_tick_ms"] != reload["first_tick_ms"] - command
            or row["reload_ready_ms"] != (reload["publication_ms"] or reload["first_tick_ms"]) - command):
        raise ValueError("Inconsistent trial boundaries")
    peak = positive_integer(row["common_peak_rss_kib"], "common peak")
    if (positive_integer(row["common_rss_samples"], "common RSS samples") < 2
            or peak > positive_integer(row["process_peak_rss_kib"], "lifetime peak")
            or peak < positive_integer(row["common_last_rss_kib"], "last common RSS")
            or peak < positive_integer(row["post_gc_rss_kib"], "post-GC RSS")):
        raise ValueError("Invalid common RSS measurements")
    if row["trial"] == "pair-3-enabled":
        launch, cleanup = bounds(*row["client_rss_bounds_ms"])
        if not end <= launch < cleanup:
            raise ValueError("Client workload overlaps common RSS stage")
        validate_distribution(row["client_rss_kib"])
        for name in ("two_client_idle", "single_transfer", "two_transfers"):
            validate_window(row["windows"][name], 2, padding=0 if name == "two_client_idle" else RSS_PADDING_MS)
    elif row["client_rss_bounds_ms"] is not None or row["client_rss_kib"] is not None:
        raise ValueError("Unexpected client workload")


def transfer_duration(client, requests):
    first = positive_integer(client["first_send_ms"], "first send timestamp")
    last = positive_integer(client["last_send_ms"], "last send timestamp")
    complete = positive_integer(client["complete_ms"], "completion timestamp")
    if positive_integer(client["data_observed_ms"], "observation timestamp") < complete:
        raise ValueError("Client observation precedes ACI completion")
    attempts = positive_integer(client["attempts"], "attempts")
    sends = client["sends"]
    if not 1 <= attempts <= 3 or not isinstance(sends, list) or len(sends) != attempts:
        raise ValueError("Inconsistent send attempt count")
    timestamps = []
    for index, event in enumerate(sends, 1):
        if not isinstance(event, (list, tuple)) or len(event) != 2:
            raise ValueError("Malformed send record")
        timestamp, sequence = event
        if log_integer(sequence, "send sequence") != index:
            raise ValueError("Inconsistent send sequence")
        timestamps.append(log_integer(timestamp, "send timestamp"))
    if timestamps[0] != first or timestamps[-1] != last or not first <= last <= complete:
        raise ValueError("Inconsistent send/completion timestamps")
    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError("Send timestamps are not increasing")
    if len(requests) != attempts:
        raise ValueError("Server request count differs from client attempts")
    for sent, received, end in zip(timestamps, requests, timestamps[1:] + [complete]):
        if not sent <= received <= end:
            raise ValueError("Server request outside corresponding send/completion interval")
    duration = (complete - first) / 1000
    if number(client["completion_seconds"], "transfer duration") != duration:
        raise ValueError("Transfer duration differs from raw timestamps")
    return duration, attempts


def evaluate(trials, network, environment, paper, candidate):
    """Missing/invalid data fails; historical calibration belongs to #16."""
    try:
        if not re.fullmatch(r"[a-f0-9]{40}", candidate):
            raise ValueError("Invalid expected candidate")
        require_schema(environment)
        if environment["candidate"] != candidate or environment["checkout"] != candidate:
            raise ValueError("Benchmark candidate mismatch")
        if environment["trials"] != 3 or environment["paper_build"] != 272 or paper["build"] != 272:
            raise ValueError("Unexpected trial count or Paper identity")
        if not re.fullmatch(r"[a-f0-9]{64}", environment["fixture_sha256"]):
            raise ValueError("Missing fixture digest")
        expected = [f"pair-{i}-{mode}" for i in range(1, 4)
                    for mode in (("baseline", "enabled") if i % 2 else ("enabled", "baseline"))]
        if [row["trial"] for row in trials] != expected:
            raise ValueError("Missing, duplicated or out-of-order paired trials")
        identities = {row["paper"] for row in trials}
        if len(identities) != 1 or not re.match(r"26\.3-272\b", next(iter(identities))):
            raise ValueError("Inconsistent Paper identity")
        rows = {row["trial"]: row for row in trials}
        for row in trials:
            if row["enabled"] is not row["trial"].endswith("-enabled"):
                raise ValueError("Incorrect trial mode")
            validate_trial(row)
            for name, metric in METRICS.items():
                measured = number(metric(row), name)
                if name == "steady_tps_loss":
                    if measured >= 0:
                        raise ValueError("Missing steady TPS")
                elif measured < 0:
                    raise ValueError(f"Negative measurement: {name}")
        final = rows["pair-3-enabled"]
        if positive_integer(final["windows"]["two_transfers"]["max_active_transfers"],
                            "max active transfers") != 2:
            raise ValueError("No witnessed concurrent transfers")
        if set(network) != {"single", "overlap"}:
            raise ValueError("Missing transfer waves")
        digests = set()
        transfers = []
        for wave, names in (("single", {"PerfAlpha"}), ("overlap", {"PerfAlpha", "PerfBeta"})):
            group = network[wave]
            clients = group["clients"]
            # The harness stores project.name (perf-<username>), while the
            # server probe records the actual login name passed to runClient.
            if len(clients) != len(names) or {c["client"] for c in clients} != {"perf-" + n for n in names}:
                raise ValueError(f"Unexpected client identities for {wave}")
            requests = {name: [] for name in names}
            for event in group["server_requests"]:
                if not isinstance(event, (list, tuple)) or len(event) != 2:
                    raise ValueError("Malformed server request")
                name, timestamp = event
                if name not in requests:
                    raise ValueError(f"Unexpected server request identity for {wave}")
                requests[name].append(log_integer(timestamp, "server request timestamp"))
            published_bytes = positive_integer(final["snapshot_reload_bytes_chunks_ms"][0], "published bytes")
            for client in clients:
                digest = client["sha256"]
                if not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError("Invalid snapshot digest")
                digests.add(digest)
                if positive_integer(client["bytes"], "bytes") != published_bytes:
                    raise ValueError("Transfer size differs from published snapshot")
                positive_integer(client["decoded_loot_entries"], "decoded entries")
                name = client["client"].removeprefix("perf-")
                duration, attempts = transfer_duration(client, requests[name])
                transfers.append({"wave": wave, "client": name, "seconds": duration, "attempts": attempts,
                                  "first_send_ms": client["first_send_ms"], "first_request_ms": requests[name][0],
                                  "complete_ms": client["complete_ms"], "data_observed_ms": client["data_observed_ms"]})
        if len(digests) != 1:
            raise ValueError("Snapshot hash mismatch across waves")
        paired = {name: paired_metric(rows, fn) for name, fn in METRICS.items()}
        # Assess every hard limit even when another operational check failed.
        # In particular, saturated baseline data cannot confirm a bridge regression.
        transfer_failed = any(t["seconds"] >= 30 or t["attempts"] != 1 for t in transfers)
        report = {"measurement_schema": MEASUREMENT_SCHEMA, "paired": paired, "transfers": transfers,
                  "reload_check": reload_check({label: r["reload"]["worst_tick_ms"] for label, r in rows.items()}),
                  "timeout_margin_seconds": 30 - max(t["seconds"] for t in transfers)}
        steady = paired["steady_p95_mspt"]
        baseline_saturated = statistics.median(steady["baseline"]) >= 50
        enabled_saturated = statistics.median(steady["enabled"]) >= 50
        failures = []
        if transfer_failed:
            failures.append("Transfer exhausted the first 30-second request window")
        if baseline_saturated:
            failures.append("Baseline exhausted the 50ms tick budget")
        elif enabled_saturated:
            failures.append("Enabled median p95 MSPT exhausted the 50ms tick budget")
        if failures:
            reason = "; ".join(failures)
            return {**report, "status": "inconclusive" if baseline_saturated and not transfer_failed else "regression",
                    "reason": reason, "operational": {"status": "fail", "reason": reason}}
        return {**report, "status": "inconclusive",
                "reason": "Operational limits satisfied; historical calibration deferred to #16",
                "operational": {"status": "pass", "reason": "Operational limits satisfied"}}
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as error:
        return {"status": "invalid", "reason": str(error),
                "operational": {"status": "invalid", "reason": str(error)}}


STATISTICAL_OUTCOMES = {"pass", "regression", "noisy", "uncalibrated"}


def gate_pair(result, require_calibrated=False):
    """Hosted gates require operational PASS; strict gates require both PASS."""
    if not isinstance(result, dict):
        return False
    operational = result.get("operational")
    statistical = result.get("statistical")
    if not isinstance(operational, dict) or not isinstance(statistical, dict):
        return False
    operational = operational.get("status")
    statistical = statistical.get("status")
    if not isinstance(statistical, str):
        return False
    return (operational == "pass" and statistical in STATISTICAL_OUTCOMES
            and (not require_calibrated or statistical == "pass"))


def split_evaluation(raw, environment, budget=None):
    """Keep calibration diagnostics separate from the hard operational decision."""
    operational = raw["operational"]
    if operational["status"] == "invalid":
        statistical = {"status": "invalid", "reason": "Invalid measurement evidence"}
    elif budget is None:
        statistical = {"status": "uncalibrated", "reason": "No historical budget supplied"}
    else:
        from performance_budget import apply_budget
        # The historical comparator consumes valid paired measurements even
        # when a separate operational limit failed. Never replace that failure.
        calibrated = apply_budget({**raw, "status": "inconclusive"}, environment, budget)
        statistical = {key: value for key, value in calibrated.items()
                       if key in {"status", "reason", "runner_identity", "budget_schema",
                                  "historical_runs", "thresholds", "noisy_metrics", "regression_metrics"}}
    result = {key: value for key, value in raw.items() if key not in {"status", "reason"}}
    result["statistical"] = statistical
    return finalize_pair(result)


def finalize_pair(result):
    operational = result["operational"]
    statistical = result["statistical"]
    if operational["status"] == "invalid" or statistical["status"] == "invalid":
        result.update(status="invalid", reason=(operational["reason"] if operational["status"] == "invalid"
                                                else statistical["reason"]))
    else:
        result.update(status="operational-pass" if gate_pair(result) else "failed",
                      reason=operational["reason"])
    return result


def evaluate_pair(trials, network, environment, paper, candidate, budget=None):
    return {**split_evaluation(evaluate(trials, network, environment, paper, candidate),
                               environment, budget), "candidate": candidate}


def read(root, name):
    return json.loads((root / name).read_text(encoding="utf-8"))


def harness_outcome(root):
    """Require independent exit evidence and a completed final-cleanup phase."""
    try:
        exit_code = (root / "harness-exit-code.txt").read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[0-9]+", exit_code):
            raise ValueError("Malformed harness exit code")
        if int(exit_code) != 0:
            return {"status": "fail", "reason": f"Harness exited {exit_code}"}
        phases = read(root, "phases.json")
        if (not isinstance(phases, list) or not phases
                or any(not isinstance(phase, dict) or not isinstance(phase.get("phase"), str)
                       or phase.get("status") not in {"success", "failed", "cancelled", "running"}
                       for phase in phases)):
            raise ValueError("Missing or malformed phase evidence")
        cleanups = [phase for phase in phases if phase["phase"] == "final-cleanup"]
        if len(cleanups) != 1 or phases[-1]["phase"] != "final-cleanup":
            raise ValueError("Missing or misplaced final-cleanup evidence")
        failures = [phase["phase"] for phase in phases if phase["status"] != "success"]
        if failures:
            return {"status": "fail", "reason": f"Unsuccessful harness phases: {failures}"}
        return {"status": "pass", "reason": "Harness and final cleanup completed"}
    except (OSError, ValueError, TypeError) as error:
        return {"status": "invalid", "reason": str(error)}


def invalid_pair(reason, candidate):
    return {"status": "invalid", "reason": reason, "candidate": candidate,
            "operational": {"status": "invalid", "reason": reason},
            "statistical": {"status": "invalid", "reason": "Invalid measurement evidence"}}


def load_pair(root, candidate, budget=None):
    try:
        data = [read(root, name) for name in
                ("trials.json", "network.json", "environment.json", "paper-build.json")]
        result = evaluate_pair(*data, candidate, budget)
    except (OSError, ValueError) as error:
        result = invalid_pair(str(error), candidate)
    harness = harness_outcome(root)
    result["harness"] = harness
    if harness["status"] != "pass":
        prior = result["operational"]
        result["operational"] = {
            "status": "invalid" if "invalid" in (prior["status"], harness["status"]) else "fail",
            "reason": prior["reason"] + "; " + harness["reason"]}
    return finalize_pair(result)


def publish_evaluation(root, filename, result):
    encoded = json.dumps(result, indent=2, allow_nan=False)
    print(encoded)
    root.mkdir(parents=True, exist_ok=True)
    (root / filename).write_text(encoded + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        operational = result.get("operational", {"status": result["status"],
                                                "reason": result.get("reason", "")})
        statistical = result.get("statistical")
        with open(summary, "a", encoding="utf-8") as stream:
            print("### Benchmark evidence", file=stream)
            print(f"- Operational: **{operational['status'].upper()}** — {operational['reason']}", file=stream)
            if "reload_check" in result:
                check = result["reload_check"]
                print(f"- Diagnostic reload target {check['target_ms']} ms, exceeded by {check['exceeded']}", file=stream)
            if statistical is not None:
                print(f"- Statistical: **{statistical['status'].upper()}** — {statistical['reason']}", file=stream)
                print(f"- Noisy metrics: {statistical.get('noisy_metrics', [])}", file=stream)
                print(f"- Apparent regression metrics: {statistical.get('regression_metrics', [])}", file=stream)
                print("- Hosted statistical results are diagnostic, not release certification.", file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--budget", type=Path)
    parser.add_argument("--require-calibrated", action="store_true")
    args = parser.parse_args()
    try:
        budget = json.loads(args.budget.read_text(encoding="utf-8")) if args.budget else None
        result = load_pair(args.results, args.candidate_sha, budget)
    except (OSError, ValueError) as error:
        result = invalid_pair(str(error), args.candidate_sha)
    publish_evaluation(args.results, "evaluation.json", result)
    if not gate_pair(result, args.require_calibrated):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
