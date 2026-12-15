"""Fail-closed evidence validation for separate real-client capacity scenarios."""
import argparse
import json
from pathlib import Path
import re
from performance_evaluator import (gate_pair, harness_outcome, load_pair, log_integer, number,
                                   positive_integer, publish_evaluation, read, transfer_duration)
from performance_budget import identity as runner_identity

COUNTS = (1, 2, 5, 10)
UPSTREAM = "c8818b43eb006f68c342e40096ff1efa3e120fd9"


def digest(value):
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid fixture or snapshot digest")
    return value


def snapshot_size(snapshot):
    size, chunks, build_ms = snapshot
    positive_integer(size, "published bytes")
    if size > 16 * 1024 * 1024 or chunks != (size + 24575) // 24576:
        raise ValueError("Invalid published snapshot size/chunks")
    if number(build_ms, "snapshot build duration") < 0:
        raise ValueError("Negative snapshot build time")
    return size


def validate_window(window, count):
    for metric in ("mspt", "heap_used_bytes", "rss_kib"):
        row = window[metric]
        positive_integer(row["n"], "samples")
        values = [number(row[key], key) for key in ("median", "p95", "p99", "max")]
        if values != sorted(values) or values[0] < 0:
            raise ValueError("Invalid measurement distribution")
    if number(window["observed_tps"], "observed TPS") <= 0:
        raise ValueError("Invalid observed TPS")
    queue = window["max_active_transfers"]
    if type(queue) is not int or not 0 <= queue <= count:
        raise ValueError("Invalid active-transfer count")
    return queue


def requests_by_client(group, names):
    requests = {name: [] for name in names}
    for name, timestamp in group["server_requests"]:
        if name not in requests:
            raise ValueError("Unexpected client request")
        requests[name].append(log_integer(timestamp, "server request"))
    if any(not events or events != sorted(set(events)) for events in requests.values()):
        raise ValueError("Missing or duplicate server request timestamps")
    return requests


def summarize(rows, duration, request, completion):
    durations = [row[duration] for row in rows]
    return {"clients": rows, "max_seconds": max(durations), "min_seconds": min(durations),
            "request_skew_ms": max(row[request] for row in rows) - min(row[request] for row in rows),
            "completion_spread_ms": max(row[completion] for row in rows) - min(row[completion] for row in rows)}


def evaluate_concurrency(report, environment, paper, candidate, count):
    try:
        if not re.fullmatch(r"[a-f0-9]{40}", candidate) or count not in COUNTS:
            raise ValueError("Invalid expected scenario")
        if (report["candidate"] != candidate or environment["candidate"] != candidate
                or environment["checkout"] != candidate or report["count"] != count
                or environment["concurrency"] != count or report["status"] != "complete"
                or environment["upstream"] != UPSTREAM or paper["build"] != 272
                or environment["paper_build"] != 272):
            raise ValueError("Scenario identity or completeness mismatch")
        for key in ("cpu", "memory", "java", "gradle", "runner_image"):
            if not isinstance(environment[key], str) or not environment[key].strip():
                raise ValueError("Missing runner identity")
        runner = runner_identity(environment)
        for key in ("peak_heap_bytes", "peak_rss_kib"):
            positive_integer(report[key], key)
        if count == 1:
            snapshot_size(report["vanilla"])
        elif report["vanilla"] is not None:
            raise ValueError("Unexpected vanilla measurement")
        if set(report["fixtures"]) != {"ordinary", "expanded"}:
            raise ValueError("Missing fixture scenario")
        ordinary, expanded = (report["fixtures"][mode] for mode in ("ordinary", "expanded"))
        if (digest(ordinary["fixture_sha256"]) != environment["fixture_sha256"]
                or digest(expanded["fixture_sha256"]) == ordinary["fixture_sha256"]
                or snapshot_size(expanded["snapshot"]) <= snapshot_size(ordinary["snapshot"])):
            raise ValueError("Fixture size or digest mismatch")
        names = {f"Perf{i:02d}" for i in range(1, count+1)}
        fixtures = {}
        durations = []
        regressions = []
        for mode, row in report["fixtures"].items():
            size = snapshot_size(row["snapshot"])
            hashes = set()
            phases = {}
            for wave in ("initial", "explicit"):
                group = row[wave]
                requests = requests_by_client(group, names)
                clients = group["clients"]
                prefix = "perf-" if wave == "explicit" else ""
                if len(clients) != count or {c["client"] for c in clients} != {prefix+n for n in names}:
                    raise ValueError("Incomplete real-client wave")
                measured = []
                for client in clients:
                    name = client["client"].removeprefix(prefix) if prefix else client["client"]
                    if positive_integer(client["bytes"], "received bytes") != size:
                        raise ValueError("Received size differs from published snapshot")
                    hashes.add(digest(client["sha256"]))
                    timestamps = requests[name]
                    timeouts = None
                    if wave == "initial":
                        data = positive_integer(client["data_observed_ms"], "data observed")
                        ready = positive_integer(client["jei_ready_ms"], "JEI ready")
                        attempts = positive_integer(client["upstream_attempts"], "upstream attempts")
                        timeouts = client["upstream_timeouts"]
                        if (not timestamps[-1] <= data <= ready or attempts != len(timestamps)
                                or attempts > 3 or type(timeouts) is not int or not 0 <= timeouts < attempts):
                            raise ValueError("Inconsistent initial ALI/JEI timing")
                        duration = (data-timestamps[0])/1000
                        end = data
                        jei_seconds = (ready-timestamps[0])/1000
                        if timeouts:
                            regressions.append(f"{mode}/{name}: upstream timeout")
                    else:
                        positive_integer(client["decoded_loot_entries"], "decoded entries")
                        duration, attempts = transfer_duration(client, timestamps)
                        # PerformanceClient retries only after its upstream wait expires.
                        timeouts = attempts - 1
                        end = client["complete_ms"]
                        jei_seconds = None
                    durations.append(duration)
                    if duration >= 30 or attempts != 1:
                        regressions.append(f"{mode}/{wave}/{name}: request exhausted first window")
                    measured.append({"client": name, "seconds": duration, "jei_seconds": jei_seconds,
                                     "attempts": attempts, "retries": attempts - 1,
                                     "upstream_timeouts": timeouts,
                                     "first_request_ms": timestamps[0], "complete_ms": end})
                queue = validate_window(row["windows"][wave], count)
                if mode == "expanded" and wave == "explicit" and queue != count:
                    raise ValueError("Expanded wave lacks witnessed simultaneous queue entries")
                phases[wave] = summarize(measured, "seconds", "first_request_ms", "complete_ms")
                phases[wave]["window"] = row["windows"][wave]
            if len(hashes) != 1:
                raise ValueError("Snapshot digest differs within fixture")
            fixtures[mode] = {"snapshot": row["snapshot"], "fixture_sha256": row["fixture_sha256"],
                              "snapshot_sha256": next(iter(hashes)), **phases}
        return {"status": "regression" if regressions else "pass", "count": count,
                "runner_identity": runner, "regressions": regressions,
                "timeout_margin_seconds": 30-max(durations),
                "fixtures": fixtures, "vanilla": report["vanilla"]}
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as error:
        return {"status": "invalid", "reason": str(error)}


def load_capacity(root, candidate, count):
    try:
        result = evaluate_concurrency(read(root, "concurrency.json"), read(root, "environment.json"),
                                      read(root, "paper-build.json"), candidate, count)
    except (OSError, KeyError, TypeError, ValueError) as error:
        result = {"status": "invalid", "reason": str(error)}
    harness = harness_outcome(root)
    result["harness"] = harness
    if harness["status"] != "pass":
        result.update(status="invalid" if "invalid" in (result["status"], harness["status"]) else "failed",
                      reason=result.get("reason", "") + "; " + harness["reason"])
    return result


def aggregate(root, candidate, budget=None, require_calibrated=False, matrix_status="success"):
    environments = list(root.rglob("environment.json"))
    reports = {}
    paired = None
    for path in environments:
        folder = path.parent
        env = read(folder, "environment.json")
        count = env.get("concurrency")
        if count is None:
            if paired is not None:
                raise ValueError("Duplicate paired scenario")
            paired = load_pair(folder, candidate, budget)
            paired["fixture_sha256"] = env["fixture_sha256"]
        else:
            if count in reports:
                raise ValueError("Duplicate concurrency scenario")
            reports[count] = load_capacity(folder, candidate, count)
    if paired is None or set(reports) != set(COUNTS):
        raise ValueError("Missing paired or concurrency scenario")
    failures = []
    if matrix_status != "success":
        failures.append(f"Matrix job result: {matrix_status or 'missing'}")
    if not gate_pair(paired):
        failures.append("Paired operational or evidence validation failed")
    if any(row["status"] != "pass" for row in reports.values()):
        failures.append("One or more capacity scenarios failed")
    if not failures:
        if (len({row["fixtures"]["ordinary"]["fixture_sha256"] for row in reports.values()}) != 1
                or {row["fixtures"]["expanded"]["fixture_sha256"] for row in reports.values()} != {paired["fixture_sha256"]}):
            raise ValueError("Inconsistent fixture identity across matrix")
    operational = {"status": "fail" if failures else "pass",
                   "reason": "; ".join(failures) if failures else "All operational matrix checks passed"}
    accepted = not failures and gate_pair(paired, require_calibrated)
    return {"status": ("pass" if require_calibrated else "operational-pass") if accepted else "failed",
            "operational": operational, "statistical": paired["statistical"],
            "paired": paired, "concurrency": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--count", type=int, choices=COUNTS)
    parser.add_argument("--aggregate", action="store_true")
    parser.add_argument("--budget", type=Path)
    parser.add_argument("--require-calibrated", action="store_true")
    parser.add_argument("--matrix-status", default="")
    args = parser.parse_args()
    try:
        if args.aggregate:
            budget = json.loads(args.budget.read_text(encoding="utf-8")) if args.budget else None
            result = aggregate(args.results, args.candidate_sha, budget, args.require_calibrated,
                               args.matrix_status)
        else:
            result = load_capacity(args.results, args.candidate_sha, args.count)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError) as error:
        result = {"status": "invalid", "reason": str(error)}
        if args.aggregate:
            result.update(operational={"status": "invalid", "reason": str(error)},
                          statistical={"status": "invalid", "reason": "Incomplete matrix evidence"})
    publish_evaluation(args.results, "matrix-evaluation.json" if args.aggregate else "evaluation.json", result)
    if result["status"] not in {"pass", "operational-pass"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
