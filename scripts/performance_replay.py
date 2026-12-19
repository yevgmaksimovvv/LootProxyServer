"""Rebuild paired benchmark inputs from the phase journal and raw tick/RSS samples."""
from contextlib import contextmanager
import json
from math import isfinite

from paper_runtime import load_pin
from performance_evaluator import evaluate_pair, harness_outcome, positive_integer, require_schema
from performance_measurements import (MEASUREMENT_SCHEMA, RSS_PADDING_MS, bounds, memory_metrics,
                                      read_rss, read_ticks, reload_metrics, validate_paired_delays,
                                      validate_request_spacing, validate_transfer_schedule, window)

EVIDENCE_SCHEMA = 1
PAIRED_TRIALS = ("pair-1-baseline", "pair-1-enabled", "pair-2-enabled",
                 "pair-2-baseline", "pair-3-baseline", "pair-3-enabled")
CLIENTS = ("PerfAlpha", "PerfBeta")
SUMMARY_FILES = ("trials.json", "network.json", "environment.json", "paper-build.json",
                 "phases.json", "harness-exit-code.txt", "evaluation.json")
PAIRED_FILES = SUMMARY_FILES + tuple(f"{trial}-{series}.tsv"
                                     for trial in PAIRED_TRIALS for series in ("ticks", "rss"))


def evidence_paths(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Invalid evidence directory: {root}")
    paths = {name: root / name for name in PAIRED_FILES}
    for name, path in paths.items():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or invalid paired evidence file: {name}")
    return paths


def read_json(path):
    def unique_fields(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError(f"Duplicate JSON fields in {path.name}")
        return result

    def invalid_constant(value):
        raise ValueError(f"Invalid JSON constant in {path.name}: {value}")

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields,
                      parse_constant=invalid_constant)


def require_same(actual, expected, label):
    if (json.dumps(actual, sort_keys=True, allow_nan=False) !=
            json.dumps(expected, sort_keys=True, allow_nan=False)):
        raise ValueError(f"{label} differs from recomputed evidence")


class PhaseJournal:
    """Consume the paired harness's preorder journal with nested time intervals."""

    def __init__(self, records):
        if not isinstance(records, list):
            raise ValueError("Invalid paired phase journal")
        self.records = iter(records)
        self.container = None
        self.previous_end = 0

    def take(self, name, **details):
        row = next(self.records, None)
        if not isinstance(row, dict) or row.get("phase") != name:
            raise ValueError(f"Missing or misplaced paired phase: {name}")
        start, end = bounds(row["started_ms"], row["ended_ms"])
        elapsed = row["elapsed_seconds"]
        if (row.get("status") != "success" or "error" in row or "unfinished" in row
                or type(elapsed) not in (int, float) or not isfinite(elapsed) or elapsed < 0
                or any(key not in row or type(row[key]) is not type(value) or row[key] != value
                       for key, value in details.items())):
            raise ValueError(f"Invalid paired phase: {name}")
        if start < self.previous_end or (self.container is not None and end > self.container["ended_ms"]):
            raise ValueError(f"Out-of-order paired phase interval: {name}")
        self.previous_end = end
        return row

    @contextmanager
    def inside(self, name, **details):
        previous_container = self.container
        row = self.take(name, **details)
        self.container = row
        self.previous_end = row["started_ms"]
        try:
            yield row
        finally:
            self.container = previous_container
            self.previous_end = row["ended_ms"]

    def finish(self):
        for _ in self.records:
            raise ValueError("Unexpected or duplicate paired phase after final cleanup")


def within(phase, start, end):
    bounds(start, end)
    if not phase["started_ms"] <= start <= end <= phase["ended_ms"]:
        raise ValueError(f"Measurement outside paired phase: {phase['phase']}")


def paper_launch(phases, owner, actor):
    launch = phases.take("paper-launch", actor=actor)
    started = launch["process_start_ms"]
    if type(started) is not int or not owner["started_ms"] <= started <= launch["started_ms"]:
        raise ValueError(f"Process start outside launch owner: {actor}")
    return launch


def observed_by(wait, marker):
    # Polling can find a line that was already present when the wait began.
    bounds(marker, marker)
    if marker > wait["ended_ms"]:
        raise ValueError(f"Log marker after wait ended: {wait['actor']} {wait['pattern']}")


def wait_ready(phases, actor, startup=None):
    wait = phases.take("wait-log", actor=actor, pattern=r"PERF STARTUP (\d+) ([^\n]+)")
    if startup is not None:
        observed_by(wait, startup["event_ms"])
    phases.take("wait-log", actor=actor, pattern=r"Done \(")
    if startup is not None and startup["enabled"]:
        snapshot_wait(phases, actor, startup["publication_ms"])


def snapshot_wait(phases, actor, publication):
    phases.take("wait-log", actor=actor,
                pattern=r"Native ALI snapshot ready: (\d+) compressed bytes, (\d+) chunks, (\d+) ms")
    ready = phases.take("wait-log", actor=actor, pattern=r"PERF SNAPSHOT_READY (\d+)")
    observed_by(ready, publication)


def snapshot(phase, enabled):
    evidence = phase["snapshot_bytes_chunks_ms"]
    publication = phase["publication_ms"]
    if enabled:
        if (not isinstance(evidence, list) or len(evidence) != 3
                or any(type(value) is not int or value <= 0 for value in evidence[:2])
                or type(evidence[2]) is not int or evidence[2] < 0):
            raise ValueError("Invalid published snapshot observation")
        bounds(phase["event_ms"], publication)
    elif evidence is not None or publication is not None:
        raise ValueError("Baseline has an unexpected snapshot observation")
    return evidence


def idle_bounds(phase, steady_seconds):
    start, end = phase["tick_bounds_ms"]
    within(phase, start, end)
    if end - start != steady_seconds * 1000:
        raise ValueError(f"Unexpected sampling window duration: {phase['phase']}")
    return start, end


def completions(phase, names):
    completed = phase.get("completed")
    if (phase.get("expected_clients") != list(names) or not isinstance(completed, dict)
            or set(completed) != set(names)):
        raise ValueError(f"Missing, duplicate or unexpected client observation: {phase['phase']}")
    for detail in completed.values():
        observed = detail["observed_ms"]
        within(phase, observed, observed)
    return [completed[name] for name in names]


def replay_transfers(phases, wave, names, ready_since):
    with phases.inside("transfer-wave", wave=wave, clients=len(names)) as interval:
        cooldown = phases.take("transfer-cooldown", wave=wave)
        wait = phases.take("transfer-wait", wave=wave, pattern=(
            r"PERF COMPLETE (\d+) (\d+) (\d+) (\d+) ([0-9a-f]{64}) (\d+) observed_ms=(\d+)"))
        clients = []
        for name, observed in zip(names, completions(wait, names)):
            client = {key: observed[key] for key in ("client", "first_send_ms", "last_send_ms",
                      "complete_ms", "data_observed_ms", "attempts", "bytes", "sha256",
                      "decoded_loot_entries", "sends")}
            if client["client"] != name:
                raise ValueError(f"Wrong client observation for {wave}: {name}")
            within(interval, client["first_send_ms"], client["complete_ms"])
            if client["first_send_ms"] < cooldown["ended_ms"]:
                raise ValueError(f"Transfer sent before cooldown ended: {wave} {name}")
            bounds(client["complete_ms"], client["data_observed_ms"])
            bounds(client["data_observed_ms"], observed["observed_ms"])
            client["completion_seconds"] = (client["complete_ms"] - client["first_send_ms"]) / 1000
            clients.append(client)
        validate_transfer_schedule(cooldown, wait, clients, ready_since)
        ready_since.update(wait["ready_monotonic_ns"])
        return {"clients": clients, "server_requests": wait["server_requests"]}


def replay_trial(phases, paths, label, steady_seconds, network):
    enabled = label.endswith("-enabled")
    names = tuple("perf-" + name for name in CLIENTS)
    with phases.inside("trial", trial=label, enabled=enabled) as trial:
        launch = paper_launch(phases, trial, label)
        started = launch["process_start_ms"]
        with phases.inside("paper-startup", trial=label, enabled=enabled) as startup:
            wait_ready(phases, label, startup)
        steady_phase = phases.take("steady", trial=label)
        steady = idle_bounds(steady_phase, steady_seconds)
        with phases.inside("reload", trial=label, enabled=enabled) as reload:
            wait = phases.take("wait-log", actor=label, pattern=r"PERF RELOAD (\d+)")
            if reload["command_ms"] > wait["started_ms"]:
                raise ValueError(f"Reload wait started before the command: {label}")
            observed_by(wait, reload["event_ms"])
            if enabled:
                snapshot_wait(phases, label, reload["publication_ms"])
        gc = phases.take("post-gc", trial=label)
        bounds(gc["started_ms"], gc["gc_start_ms"])
        validate_paired_delays(steady_phase, reload, gc)
        client_start = None
        transfer_windows = {}
        if label == "pair-3-enabled":
            with phases.inside("client-launch-wave", clients=2,
                               pattern=r"SMOKE: initialized explicit client driver") as client_launch:
                launches = [phases.take("client-launch", actor=name) for name in CLIENTS]
                # The harness starts polling after all subprocesses have been launched.
                for detail in completions(client_launch, names):
                    if detail["observed_ms"] < launches[-1]["ended_ms"]:
                        raise ValueError("Client observation before launch polling")
            client_start = client_launch["started_ms"]
            initial = phases.take("client-initial-wave", clients=2,
                                  pattern=r"NATIVE SMOKE PASS: ALI JEI parity fixtures \[initial\]")
            completions(initial, names)
            initial_ready = positive_integer(initial["ready_monotonic_ns"], "initial client readiness")
            ready_since = dict.fromkeys(names, initial_ready)
            idle = phases.take("two-client-idle", trial=label)
            transfer_windows["two_client_idle"] = idle_bounds(idle, steady_seconds)
            for wave, window_name, active in (("single", "single_transfer", names[:1]),
                                              ("overlap", "two_transfers", names)):
                group = replay_transfers(phases, wave, active, ready_since)
                network[wave] = group
                clients = group["clients"]
                transfer_windows[window_name] = (min(c["first_send_ms"] for c in clients),
                                                 max(c["complete_ms"] for c in clients))
            validate_request_spacing(network)
        cleanup = phases.take("trial-cleanup", trial=label)

    ticks = read_ticks(paths[label + "-ticks.tsv"])
    rss = read_rss(paths[label + "-rss.tsv"])
    require_same(trial["sample_counts"], {"ticks": len(ticks), "rss": len(rss)}, f"Raw sample counts for {label}")
    if ticks[0][0] < launch["started_ms"] or rss[0][0] < launch["ended_ms"]:
        raise ValueError(f"Raw sample predates Paper launch: {label}")
    bounds(ticks[-1][0], cleanup["ended_ms"])
    # A sampler that read /proc just before exit may flush after stop() returns.
    bounds(rss[-1][0], trial["ended_ms"])
    start_snapshot = snapshot(startup, enabled)
    reload_snapshot = snapshot(reload, enabled)
    start_event = startup["event_ms"]
    start_ready = startup["publication_ms"]
    bounds(launch["started_ms"], start_event)
    first_tick = next((r[0] for r in ticks if r[0] >= start_event), None)
    bounds(first_tick, steady[0])
    command, event, publication = reload["command_ms"], reload["event_ms"], reload["publication_ms"]
    bounds(command, event)
    within(reload, command, publication if enabled else event)
    reload_record, reload_window = reload_metrics(ticks, rss, command, event, publication,
                                                  reload_snapshot[2] if enabled else None)
    gc_start, common_end = gc["gc_start_ms"], gc["ended_ms"]
    memory = memory_metrics(rss, started, gc_start, common_end, client_start, cleanup["started_ms"])
    gc_heap = next((r[3] for r in ticks if gc_start <= r[0] < common_end), None)
    if gc_heap is None:
        raise ValueError(f"Missing post-GC heap sample for {label}")
    windows = {"steady": window(ticks, rss, *steady), "reload": reload_window}
    for name, interval in transfer_windows.items():
        windows[name] = window(ticks, rss, *interval, rss_padding=0 if name == "two_client_idle" else RSS_PADDING_MS)
    return {"measurement_schema": MEASUREMENT_SCHEMA, "trial": label, "enabled": enabled,
            "paper": startup["paper"], "startup_event_ms": start_event - started,
            "startup_first_tick_ms": first_tick - started, "startup_ready_ms": (start_ready or first_tick) - started,
            "snapshot_startup_bytes_chunks_ms": start_snapshot, "reload": reload_record,
            "reload_event_ms": event - command, "reload_first_tick_ms": reload_record["first_tick_ms"] - command,
            "reload_ready_ms": (publication or reload_record["first_tick_ms"]) - command,
            "post_gc_used_heap_bytes": gc_heap, **memory, "sampled_peak_heap_bytes": max(r[3] for r in ticks),
            "snapshot_reload_bytes_chunks_ms": reload_snapshot, "windows": windows}


def replay_evaluation(root, candidate, budget=None):
    """Validate complete paired evidence and rebuild the evaluation without the stored metrics."""
    paths = evidence_paths(root)
    environment = read_json(paths["environment.json"])
    require_schema(environment)
    if positive_integer(environment["paired_evidence_schema"], "paired evidence schema") != EVIDENCE_SCHEMA:
        raise ValueError("Incompatible paired evidence schema")
    if environment["concurrency"] is not None:
        raise ValueError("Only the paired scenario has a certification inventory")
    paper = read_json(paths["paper-build.json"])
    pin = load_pin()
    require_same(paper, {"minecraft": pin["minecraft"], "build": pin["build"],
                         "downloads": {"server:default": {"url": pin["url"],
                                                            "checksums": {"sha256": pin["sha256"]}}}}, "Paper pin")
    phases = PhaseJournal(read_json(paths["phases.json"]))
    steady = positive_integer(environment["steady_seconds"], "steady duration")
    network = {}
    with phases.inside("benchmark"):
        phases.take("fixture-setup")
        phases.take("shared-project-copy")
        phases.take("client-gradle-prepare", client="shared")
        for name in CLIENTS:
            phases.take("client-game-copy", client=name)
        phases.take("paper-runtime")
        phases.take("expanded-fixture", extra_tables=environment["extra_tables"],
                    fixture_sha256=environment["fixture_sha256"])
        with phases.inside("world-warmup") as warmup:
            paper_launch(phases, warmup, "warmup")
            wait_ready(phases, "warmup")
        trials = [replay_trial(phases, paths, label, steady, network) for label in PAIRED_TRIALS]
        phases.take("report")
    phases.take("final-cleanup")
    phases.finish()
    harness = harness_outcome(root)
    if harness["status"] != "pass":
        raise ValueError(harness["reason"])
    require_same(read_json(paths["trials.json"]), trials, "Stored trials")
    require_same(read_json(paths["network.json"]), network, "Stored transfer observations")
    return {**evaluate_pair(trials, network, environment, paper, candidate, budget), "harness": harness}
