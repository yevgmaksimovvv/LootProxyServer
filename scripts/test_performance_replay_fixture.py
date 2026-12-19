"""Deterministic paired collector inputs for replay tests, with no game or network I/O."""
from paper_runtime import load_pin
from performance import collect_trial
from performance_measurements import read_rss, read_ticks
from test_statistical_policy import paired_environment, write_json

TRIALS = ("pair-1-baseline", "pair-1-enabled", "pair-2-enabled",
          "pair-2-baseline", "pair-3-baseline", "pair-3-enabled")
CLIENTS = ("perf-PerfAlpha", "perf-PerfBeta")


def phase(journal, name, start, end, **details):
    row = {"phase": name, "status": "success", "started_ms": start, "ended_ms": end,
           "elapsed_seconds": (end - start) / 1000, **details}
    journal.append(row)
    return row


def wait(journal, actor, start, pattern):
    phase(journal, "wait-log", start, start + 5, actor=actor, pattern=pattern, deadline_seconds=120)


def snapshot_wait(journal, actor, start):
    wait(journal, actor, start, r"Native ALI snapshot ready: (\d+) compressed bytes, (\d+) chunks, (\d+) ms")
    wait(journal, actor, start + 10, r"PERF SNAPSHOT_READY (\d+)")


def startup_wait(journal, actor, start, enabled):
    wait(journal, actor, start, r"PERF STARTUP (\d+) ([^\n]+)")
    wait(journal, actor, start + 10, r"Done \(")
    if enabled:
        snapshot_wait(journal, actor, start + 40)


def completed_clients(names, start):
    # Reverse polling order demonstrates observations can overlap and finish out of name order.
    return {name: {"observed_ms": start + i * 10, "elapsed_seconds": 1.0}
            for i, name in enumerate(reversed(names))}


def transfer(journal, wave, names, base, cooldown_end, previously_ready):
    scheduled = cooldown_end + 2500
    synchronization = {}
    if wave == "overlap":
        synchronization = {"arm_token": cooldown_end + 15,
                           "armed_ms": dict(zip(names, (cooldown_end + 30, cooldown_end + 40))),
                           "release_ms": cooldown_end + 50, "arm_elapsed_ns": 35_000_000}
        scheduled += 50
    phase(journal, "transfer-wave", base, scheduled + 1500, wave=wave, clients=len(names))
    phase(journal, "transfer-cooldown", base + 10, cooldown_end, wave=wave,
          remaining_seconds=max(0, previously_ready + 12000 - (base + 10)) / 1000,
          ready_monotonic_ns=cooldown_end * 1_000_000)
    clients = []
    requests = []
    for i, name in enumerate(names):
        sent = scheduled + 50 + i * 10
        complete = scheduled + 1050 - i * 10
        clients.append({"client": name, "first_send_ms": sent, "last_send_ms": sent,
                        "complete_ms": complete, "data_observed_ms": complete + 10,
                        "attempts": 1, "bytes": 100, "sha256": "9" * 64, "decoded_loot_entries": 45,
                        "sends": [[str(sent), "1"]], "completion_seconds": (complete - sent) / 1000})
        requests.append([name.removeprefix("perf-"), str(sent + 20)])
    completed = {row["client"]: {"observed_ms": row["complete_ms"] + 100, "elapsed_seconds": 2.0,
                                 **{key: value for key, value in row.items() if key != "completion_seconds"}}
                 for row in reversed(clients)}
    phase(journal, "transfer-wait", cooldown_end + 10, scheduled + 1400, wave=wave, expected_clients=list(names),
          scheduled_send_ms=scheduled,
          ready_monotonic_ns={name: row["observed_ms"] * 1_000_000 for name, row in completed.items()},
          completed=completed, server_requests=requests,
          pattern=r"PERF COMPLETE (\d+) (\d+) (\d+) (\d+) ([0-9a-f]{64}) (\d+) observed_ms=(\d+)",
          **synchronization)
    return {"clients": clients, "server_requests": requests}


def fixture_trial(folder, journal, network, base, label, common_peak, tick_ms, short_request_gap=False):
    enabled = label.endswith("-enabled")
    with_clients = label == "pair-3-enabled"
    cleanup_start = base + (70000 if with_clients else 28500)
    trial = phase(journal, "trial", base, cleanup_start + 2000, trial=label, enabled=enabled)
    phase(journal, "paper-launch", base + 5, base + 10, actor=label, process_start_ms=base)
    startup = phase(journal, "paper-startup", base + 20, base + 2500, trial=label, enabled=enabled,
                    event_ms=base + 1000, publication_ms=base + 1050 if enabled else None,
                    snapshot_bytes_chunks_ms=[100, 1, 2] if enabled else None, paper="26.3-272")
    startup_wait(journal, label, base + 1000, enabled)
    steady = [base + 7500, base + 22500]
    phase(journal, "steady", base + 2500, base + 22500, trial=label, tick_bounds_ms=steady,
          warmup_elapsed_ns=5_000_000_000)
    reload = phase(journal, "reload", base + 22600, base + 22900, trial=label, enabled=enabled,
                   command_ms=base + 22600, event_ms=base + 22700, publication_ms=base + 22750 if enabled else None,
                   snapshot_bytes_chunks_ms=[100, 1, 3] if enabled else None)
    wait(journal, label, base + 22700, r"PERF RELOAD (\d+)")
    if enabled:
        snapshot_wait(journal, label, base + 22750)
    gc = phase(journal, "post-gc", base + 25900, base + 28000, trial=label, gc_start_ms=base + 26000,
               reload_settle_elapsed_ns=3_000_000_000, sampling_elapsed_ns=2_000_000_000)
    windows = {"steady": steady}
    launch = None
    if with_clients:
        launch = base + 28100
        phase(journal, "client-launch-wave", launch, base + 30000, clients=2, expected_clients=list(CLIENTS),
              completed=completed_clients(CLIENTS, base + 29800), pattern=r"SMOKE: initialized explicit client driver")
        phase(journal, "client-launch", launch, launch + 10, actor="PerfAlpha")
        phase(journal, "client-launch", launch + 30, launch + 40, actor="PerfBeta")
        phase(journal, "client-initial-wave", base + 30000, base + 32000, clients=2, expected_clients=list(CLIENTS),
              completed=completed_clients(CLIENTS, base + 31800), ready_monotonic_ns=(base + 32000) * 1_000_000,
              pattern=r"NATIVE SMOKE PASS: ALI JEI parity fixtures \[initial\]")
        windows["two_client_idle"] = [base + 32000, base + 47000]
        phase(journal, "two-client-idle", base + 32000, base + 47000, trial=label,
              tick_bounds_ms=windows["two_client_idle"])
        network["single"] = transfer(journal, "single", CLIENTS[:1], base + 48000, base + 48050, base + 32000)
        overlap_start, overlap_end = (52100, 52150) if short_request_gap else (54000, 63800)
        network["overlap"] = transfer(journal, "overlap", CLIENTS, base + overlap_start, base + overlap_end,
                                      base + 51700)
        windows["single_transfer"] = (base + 50600, base + 51600)
        windows["two_transfers"] = (base + overlap_end + 2600, base + overlap_end + 3600)
        overlap_tick = overlap_end + 3000
    cleanup = phase(journal, "trial-cleanup", cleanup_start, cleanup_start + 200, trial=label)
    tick_file, rss_file = (folder / f"{label}-{series}.tsv" for series in ("ticks", "rss"))
    tick_file.write_text("".join(f"{base + t}\t{i}\t{tick_ms}\t10000\t{2 if with_clients and t == overlap_tick else 0}\n"
                                 for i, t in enumerate(range(500, cleanup_start - base + 100, 50))), encoding="utf-8")
    rss_file.write_text("".join(f"{base + t}\t1000\t{common_peak if t < 28000 else 3000}\n"
                                for t in range(100, cleanup_start - base + 200, 200)), encoding="utf-8")
    ticks, rss = read_ticks(tick_file), read_rss(rss_file)
    trial["sample_counts"] = {"ticks": len(ticks), "rss": len(rss)}
    return collect_trial(label, enabled, ticks, rss, base, startup, reload, gc, launch, cleanup, windows)


def write_fixture(folder, binding, *, noisy=False, regression=False, short_request_gap=False):
    journal, network = [], {}
    phase(journal, "benchmark", 1000, 700000)
    phase(journal, "fixture-setup", 1001, 1100)
    phase(journal, "shared-project-copy", 1100, 1200, logical_bytes=2048)
    phase(journal, "client-gradle-prepare", 1200, 1300, client="shared", classpath_entries=42)
    phase(journal, "client-game-copy", 1300, 1400, client="PerfAlpha", logical_bytes=4096)
    phase(journal, "client-game-copy", 1400, 1500, client="PerfBeta", logical_bytes=4096)
    phase(journal, "paper-runtime", 1500, 1600)
    phase(journal, "expanded-fixture", 1600, 1700, fixture_sha256="c" * 64, extra_tables=1536)
    phase(journal, "world-warmup", 1700, 9000)
    phase(journal, "paper-launch", 1710, 1720, actor="warmup", process_start_ms=1701)
    startup_wait(journal, "warmup", 3000, False)
    rows = [fixture_trial(folder, journal, network, 100000 * (i + 1), label,
                          2001 if noisy and i == 0 else 2000,
                          3 if regression and label.endswith("-enabled") else 2, short_request_gap)
            for i, label in enumerate(TRIALS)]
    phase(journal, "report", 675000, 680000)
    phase(journal, "final-cleanup", 700001, 700010)
    environment = paired_environment({**binding, "measurement_schema": 2,
                                      "trials": 3, "paper_build": 272, "fixture_sha256": "c" * 64,
                                      "steady_seconds": 15, "extra_tables": 1536})
    pin = load_pin()
    paper = {"build": pin["build"], "minecraft": pin["minecraft"],
             "downloads": {"server:default": {"url": pin["url"], "checksums": {"sha256": pin["sha256"]}}}}
    for name, value in (("phases.json", journal), ("trials.json", rows), ("network.json", network),
                        ("environment.json", environment), ("paper-build.json", paper)):
        write_json(folder / name, value)
    (folder / "harness-exit-code.txt").write_text("0\n", encoding="utf-8")
    return environment
