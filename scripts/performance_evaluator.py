"""Validate required benchmark evidence and operational limits."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import statistics

METRICS = {
    "startup_ready_ms": lambda row: row["startup_ready_ms"],
    "reload_ready_ms": lambda row: row["reload_ready_ms"],
    "steady_p95_mspt": lambda row: row["windows"]["steady"]["mspt"]["p95"],
    "steady_tps_loss": lambda row: -row["windows"]["steady"]["observed_tps"],
    "post_gc_heap_bytes": lambda row: row["post_gc_used_heap_bytes"],
    "post_gc_rss_kib": lambda row: row["post_gc_rss_kib"],
    "peak_rss_kib": lambda row: row["process_peak_rss_kib"],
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


def transfer_duration(client, requests):
    first = positive_integer(client["first_send_ms"], "first send timestamp")
    last = positive_integer(client["last_send_ms"], "last send timestamp")
    complete = positive_integer(client["complete_ms"], "completion timestamp")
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
            for name, metric in METRICS.items():
                measured = number(metric(row), name)
                if name == "steady_tps_loss":
                    if measured >= 0:
                        raise ValueError("Missing steady TPS")
                elif measured < 0:
                    raise ValueError(f"Negative measurement: {name}")
            for name in ("mspt", "heap_used_bytes", "rss_kib"):
                distribution = row["windows"]["steady"][name]
                positive_integer(distribution["n"], name + " sample count")
                previous = -1
                for quantile in ("median", "p95", "p99", "max"):
                    current = number(distribution[quantile], name + " " + quantile)
                    if current < 0 or current < previous:
                        raise ValueError(f"Invalid {name} distribution")
                    previous = current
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
                duration, attempts = transfer_duration(client, requests[client["client"].removeprefix("perf-")])
                transfers.append({"wave": wave, "seconds": duration, "attempts": attempts})
        if len(digests) != 1:
            raise ValueError("Snapshot hash mismatch across waves")
        paired = {}
        for name, fn in METRICS.items():
            baseline = [fn(rows[f"pair-{i}-baseline"]) for i in range(1, 4)]
            enabled = [fn(rows[f"pair-{i}-enabled"]) for i in range(1, 4)]
            deltas = [e - b for b, e in zip(baseline, enabled)]
            paired[name] = {"baseline": baseline, "enabled": enabled, "deltas": deltas,
                            "median_delta": statistics.median(deltas),
                            "baseline_range": max(baseline) - min(baseline)}
        # Operational limit derived from the upstream 30-second request window.
        if any(t["seconds"] >= 30 or t["attempts"] != 1 for t in transfers):
            reason = "Transfer exhausted the first 30-second request window"
            return {"status": "regression", "reason": reason,
                    "operational": {"status": "fail", "reason": reason},
                    "paired": paired, "transfers": transfers}
        report = {"paired": paired, "transfers": transfers, "timeout_margin_seconds":
                  30 - max(t["seconds"] for t in transfers)}
        # 20 TPS implies 50ms per tick. A slow baseline is not evidence of bridge regression.
        tick_budget = 50
        steady = paired["steady_p95_mspt"]
        if statistics.median(steady["baseline"]) >= tick_budget:
            reason = "Baseline exhausted the 50ms tick budget"
            return {**report, "status": "inconclusive", "reason": reason,
                    "operational": {"status": "fail", "reason": reason}}
        if statistics.median(steady["enabled"]) >= tick_budget:
            reason = "Enabled median p95 MSPT exhausted the 50ms tick budget"
            return {**report, "status": "regression", "reason": reason,
                    "operational": {"status": "fail", "reason": reason}}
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
