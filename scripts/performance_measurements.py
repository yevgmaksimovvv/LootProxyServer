"""Versioned reductions of benchmark timestamps, tick-end events and Linux RSS samples."""
import math
import statistics

MEASUREMENT_SCHEMA = 2
RSS_PADDING_MS = 200
RELOAD_TARGET_MS = 1000
STEADY_WARMUP_SECONDS = 5
RELOAD_SETTLE_SECONDS = 3
POST_GC_SECONDS = 2
TRANSFER_COOLDOWN_SECONDS = 12
TRANSFER_ARM_SECONDS = 15
TRANSFER_ARM_TO_SEND_SECONDS = 20
TRANSFER_LEAD_MS = 2500
# The minimum interval enforced by the bridge's TransferQueue for one player.
SERVER_REQUEST_INTERVAL_MS = 10_000
NS_PER_SECOND = 1_000_000_000


def validate_paired_delays(steady, reload, gc):
    intervals = (("Steady warm-up", STEADY_WARMUP_SECONDS, steady.get("warmup_elapsed_ns"),
                  steady["started_ms"], steady["tick_bounds_ms"][0]),
                 ("Post-reload settling", RELOAD_SETTLE_SECONDS, gc.get("reload_settle_elapsed_ns"),
                  reload["ended_ms"], gc["started_ms"]),
                 ("Post-GC sampling", POST_GC_SECONDS, gc.get("sampling_elapsed_ns"),
                  gc["gc_start_ms"], gc["ended_ms"]))
    for label, minimum, elapsed, start, end in intervals:
        bounds(start, end)
        # The sleep is measured with a monotonic clock. The Unix interval must also
        # cover the required span because tick and RSS samples use that clock.
        if type(elapsed) is not int or elapsed < minimum * NS_PER_SECOND or end - start < minimum * 1000:
            raise ValueError(f"{label} lacks evidence for the minimum of {minimum} seconds")


def transfer_cooldown_deadline(ready_since, names):
    return max(ready_since[name] for name in names) + TRANSFER_COOLDOWN_SECONDS * NS_PER_SECOND


def validate_transfer_schedule(cooldown, waiting, clients, ready_since):
    names = {client["client"] for client in clients}
    ended_ns = cooldown.get("ready_monotonic_ns")
    if type(ended_ns) is not int or ended_ns < transfer_cooldown_deadline(ready_since, names):
        raise ValueError("Transfer cooldown ended before clients were ready")
    scheduled = waiting.get("scheduled_send_ms")
    if (type(scheduled) is not int or scheduled < cooldown["ended_ms"] + TRANSFER_LEAD_MS
            or any(client["first_send_ms"] < scheduled for client in clients)):
        raise ValueError("Explicit transfer did not respect the scheduled send lead")
    if waiting.get("wave") == "overlap":
        started = waiting.get("started_ms")
        token = waiting.get("arm_token")
        armed = waiting.get("armed_ms")
        released = waiting.get("release_ms")
        arm_elapsed = waiting.get("arm_elapsed_ns")
        if (len(clients) != 2 or len(names) != 2 or not isinstance(armed, dict) or set(armed) != names
                or any(type(stamp) is not int for stamp in (started, token, released))
                or not 0 < started <= token <= released
                or released - token > TRANSFER_ARM_SECONDS * 1000
                or type(arm_elapsed) is not int or not 0 <= arm_elapsed < TRANSFER_ARM_SECONDS * NS_PER_SECOND
                or any(type(stamp) is not int or not token <= stamp <= released for stamp in armed.values())
                or any(client["first_send_ms"] - armed[client["client"]] > TRANSFER_ARM_TO_SEND_SECONDS * 1000
                       for client in clients)
                or scheduled != released + TRANSFER_LEAD_MS):
            raise ValueError("Invalid synchronized overlap schedule")
    observed = waiting.get("ready_monotonic_ns")
    if (not isinstance(observed, dict) or set(observed) != names
            or any(type(value) is not int or value < ended_ns for value in observed.values())):
        raise ValueError("Invalid monotonic client readiness observations")


def validate_request_spacing(waves):
    previous = {}
    for wave in waves.values():
        for name, capture in wave["server_requests"]:
            stamp = int(capture)
            if name in previous and stamp - previous[name] < SERVER_REQUEST_INTERVAL_MS:
                raise ValueError(f"Requests for the same player are too close: {name}")
            previous[name] = stamp


def read_ticks(path):
    rows = [(int(a), int(b), float(c), int(d), int(e))
            for a, b, c, d, e in (line.split("\t") for line in path.read_text().splitlines())]
    if (not rows or any(t <= 0 or i < 0 or not math.isfinite(ms) or ms < 0 or heap < 0 or queue < 0
                        for t, i, ms, heap, queue in rows)
            or any(b[0] < a[0] or b[1] != a[1]+1 for a, b in zip(rows, rows[1:]))):
        raise ValueError("Invalid, missing or unordered tick samples")
    return rows


def read_rss(path):
    rows = [(int(a), int(b), int(c))
            for a, b, c in (line.split("\t") for line in path.read_text().splitlines())]
    if (not rows or any(t <= 0 or not 0 <= current <= peak for t, current, peak in rows)
            or any(b[0] <= a[0] for a, b in zip(rows, rows[1:]))):
        raise ValueError("Invalid, missing or unordered RSS samples")
    return rows


def distribution(values):
    if not values:
        raise ValueError("Empty measurement window")
    ordered = sorted(values)
    return {"n": len(values), "median": statistics.median(values),
            "p95": ordered[math.ceil(0.95 * len(values)) - 1],
            "p99": ordered[math.ceil(0.99 * len(values)) - 1], "max": ordered[-1]}


def bounds(start, end):
    if type(start) is not int or type(end) is not int or not 0 < start <= end:
        raise ValueError("Invalid measurement boundaries")
    return [start, end]


def window(ticks, rss, start, end, *, rss_padding=0):
    tick_bounds = bounds(start, end)
    rss_bounds = bounds(start - rss_padding, end + rss_padding)
    selected = [r for r in ticks if start <= r[0] <= end]
    memory = [r[1] for r in rss if rss_bounds[0] <= r[0] <= rss_bounds[1]]
    if not selected or not memory:
        raise ValueError(f"Missing ticks or RSS in window {start}..{end}")
    elapsed = selected[-1][0] - selected[0][0]
    return {"tick_bounds_ms": tick_bounds, "rss_bounds_ms": rss_bounds,
            "tick_span_ms": elapsed, "mspt": distribution([r[2] for r in selected]),
            "observed_tps": (selected[-1][1] - selected[0][1]) * 1000 / elapsed if elapsed else None,
            "heap_used_bytes": distribution([r[3] for r in selected]),
            "rss_kib": distribution(memory),
            "max_active_transfers": max(r[4] for r in selected)}


def reload_metrics(ticks, rss, command, event, publication, rebuild):
    bounds(command, event)
    if publication is not None:
        bounds(event, publication)
    first = next((r[0] for r in ticks if r[0] >= event), None)
    # SNAPSHOT_READY is emitted just before the probe writes the tick sample.
    # A millisecond boundary between those operations must not lose that tick.
    end = next((r[0] for r in ticks if r[0] >= (publication or event)), None)
    if end is None:
        raise ValueError("Missing tick at reload readiness")
    sample = window(ticks, rss, command, end, rss_padding=RSS_PADDING_MS)
    return {"command_ms": command, "event_ms": event, "publication_ms": publication,
            "rebuild_ms": rebuild, "first_tick_ms": first, "end_ms": end,
            "worst_tick_ms": sample["mspt"]["max"]}, sample


def reload_check(maxima):
    return {"policy": "diagnostic", "target_ms": RELOAD_TARGET_MS, "worst_ticks_ms": maxima,
            "exceeded": [key for key, value in maxima.items() if value > RELOAD_TARGET_MS]}


def common_memory(rss, started, common_end):
    common = bounds(started, common_end)
    selected = [r for r in rss if started <= r[0] < common_end]
    if not selected or any(b[0] <= a[0] for a, b in zip(rss, rss[1:])):
        raise ValueError("Missing or unordered common RSS samples")
    return {"common_rss_bounds_ms": common, "common_rss_samples": len(selected),
            "common_peak_rss_kib": max(r[2] for r in selected),
            "common_last_rss_kib": selected[-1][1], "process_peak_rss_kib": max(r[2] for r in rss)}


def memory_metrics(rss, started, gc_start, common_end, launch, cleanup):
    """Use a half-open common interval. Do not assign a boundary sample to both phases."""
    common = common_memory(rss, started, common_end)
    post_gc = bounds(gc_start, common_end)
    if not started < gc_start < common_end <= cleanup:
        raise ValueError("Invalid post-GC or cleanup boundaries")
    if launch is not None and not common_end <= launch < cleanup:
        raise ValueError("Invalid client launch boundary")
    retained = [r for r in rss if gc_start <= r[0] < common_end]
    if not retained or not any(started <= r[0] < gc_start for r in rss):
        raise ValueError("Missing common or post-GC RSS samples")
    return {**common, "post_gc_bounds_ms": post_gc, "post_gc_rss_kib": retained[0][1],
            "client_rss_bounds_ms": bounds(launch, cleanup) if launch is not None else None,
            "client_rss_kib": distribution([r[1] for r in rss if launch <= r[0] < cleanup])
            if launch is not None else None}


def paired_metric(rows, metric):
    baseline = [metric(rows[f"pair-{i}-baseline"]) for i in range(1, 4)]
    enabled = [metric(rows[f"pair-{i}-enabled"]) for i in range(1, 4)]
    deltas = [e - b for b, e in zip(baseline, enabled)]
    return {"baseline": baseline, "enabled": enabled, "deltas": deltas,
            "median_delta": statistics.median(deltas),
            "baseline_range": max(baseline) - min(baseline)}
