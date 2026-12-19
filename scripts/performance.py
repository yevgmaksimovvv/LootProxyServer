"""Isolated paired Paper benchmark. Run after the ordinary smoke test on Linux CI."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
from paper_runtime import acquire_paper, load_pin, server_command

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "performance-results"
WORK = ROOT / "performance-work"
from integration_fixture import prepare_fixture, reset_owned_directory, signal_file
from client_runtime import BENCHMARK_USERNAME, benchmark_command, load_benchmark_runtime
from ci_artifact import sha256
from benchmark_wave import WaveFailure, wait_wave, stop_groups
from concurrency_evaluator import evaluate_concurrency
from performance_evidence import PhaseEvidence, directory_bytes
from performance_measurements import (MEASUREMENT_SCHEMA, NS_PER_SECOND, POST_GC_SECONDS,
                                      RELOAD_SETTLE_SECONDS, RSS_PADDING_MS, STEADY_WARMUP_SECONDS,
                                      TRANSFER_ARM_SECONDS, TRANSFER_LEAD_MS, memory_metrics, paired_metric,
                                      read_rss, read_ticks,
                                      reload_check, reload_metrics, transfer_cooldown_deadline,
                                      validate_paired_delays, validate_request_spacing,
                                      validate_transfer_schedule, window)
from performance_diagnostics import DeadlineExceeded, Diagnostics, WorkDeadline, write_json
from performance_replay import EVIDENCE_SCHEMA

JAVA_FLAGS = ["-Xms1g", "-Xmx3g", "-Dlootproxy.benchmark=true", "-Ddisable.watchdog=true"]
TRIALS = 3
STEADY_SECONDS = 15
EXTRA_TABLES = 1536
SEED = 10
SNAPSHOT = r"Native ALI snapshot ready: (\d+) compressed bytes, (\d+) chunks, (\d+) ms"
COMPLETE = r"PERF COMPLETE (\d+) (\d+) (\d+) (\d+) ([0-9a-f]{64}) (\d+) observed_ms=(\d+)"
children = {}
results = []
network = {}


def now():
    return time.time_ns() // 1_000_000


def measured_sleep(seconds):
    started = time.monotonic_ns()
    time.sleep(seconds)
    return time.monotonic_ns() - started


def save(name, value):
    path = OUT / name
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def output(cmd, *, env=None):
    return subprocess.check_output(cmd, cwd=ROOT, text=True, stderr=subprocess.STDOUT,
                                   timeout=60, env=env)


def tool_versions():
    # Version commands can echo JVM option values to stderr. Keep their output
    # private and retain only the identifiers consumed by performance_budget.
    probe_env = os.environ.copy()
    for name in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "JAVA_OPTS", "GRADLE_OPTS"):
        probe_env.pop(name, None)
    java = re.search(r"^OpenJDK Runtime Environment (Temurin-[0-9.]+\+[0-9]+)(?:[ \t]|$)",
                     output(["java", "-version"], env=probe_env), re.M)
    gradle = re.search(r"^Gradle [0-9.]+$", output(["gradle", "--version"], env=probe_env), re.M)
    if java is None or gradle is None:
        raise RuntimeError("Could not identify Temurin and Gradle versions")
    return {"java": java[1], "gradle": gradle[0]}


def extra_fixture():
    rng = random.Random(SEED)
    directory = fixture.pack / "data/lootproxy_perf/loot_table/chests"
    directory.mkdir(parents=True)
    items = ["diamond", "emerald", "iron_ingot", "gold_ingot", "amethyst_shard",
             "echo_shard", "nether_star", "prismarine_shard", "bone", "bread",
             "coal", "lapis_lazuli", "quartz", "copper_ingot", "redstone", "apple"]
    for i in range(EXTRA_TABLES):
        suffix = "".join(chr(97 + (i // 26**power) % 26) for power in (3, 2, 1, 0))
        entries = [{"type": "minecraft:item", "name": "minecraft:" + item,
                    "weight": rng.randrange(1, 1000),
                    "modifier": {"type": "minecraft:set_count", "count": rng.randrange(1, 65)}}
                   for item in rng.sample(items, len(items))]
        table = {"type": "minecraft:chest", "pools": [{"rolls": 1, "entries": entries}]}
        (directory / ("perf_" + suffix + ".json")).write_text(json.dumps(table))
    return fixture_digest(fixture.pack)


def fixture_digest(pack):
    digest = hashlib.sha256()
    for path in sorted(pack.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(pack)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def launch(cmd, cwd, log, env=None, *, actor, kind, ticks=None):
    with work_deadline.registering_process():
        with log.open("wb") as stream:
            process = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=True, env=env)
        children[process] = log.name
        diagnostics.track(process, actor, kind, log, ticks)
    return process


def unfinished_states(error):
    # The generic wave observer may include raw process output in its exception.
    return {name: {key: value for key, value in state.items() if key != "log_tail"}
            for name, state in error.unfinished.items()}


def await_log(process, log, pattern, seconds=120, offset=0, *, deadline=None):
    with journal.phase("wait-log", actor=log.stem, pattern=pattern, deadline_seconds=seconds) as record:
        try:
            return wait_wave([(log.name, process, log, offset)], pattern, seconds,
                             deadline=deadline)[log.name]
        except WaveFailure as error:
            record["unfinished"] = unfinished_states(error)
            raise


def await_clients(record, waits, pattern, seconds, *, deadline=None, observed=None):
    record["expected_clients"] = [name for name, *_ in waits]
    record["pattern"] = pattern
    record["completed"] = {}
    journal.flush()
    started = time.monotonic()
    measurements = {}

    def completed(name, match, data):
        detail = observed(name, match, data) if observed is not None else {}
        measurements[name] = detail
        record["completed"][name] = {"observed_ms": now(),
                                     "elapsed_seconds": time.monotonic() - started, **detail}
        journal.flush()

    try:
        wait_wave(waits, pattern, seconds, deadline=deadline, on_complete=completed)
    except WaveFailure as error:
        record["unfinished"] = unfinished_states(error)
        raise

    return measurements


def stop_owned_groups(processes=None, **options):
    if processes is None:
        processes = [(f"{label} (pgid={proc.pid})", proc)
                     for proc, label in reversed(list(children.items()))]
    stop_groups(processes, on_stopped=children.pop, **options)


def stop(process, server=False):
    if not server:
        stop_owned_groups([(children[process], process)])
        return
    if process.poll() is None:
        process.stdin.write(b"stop\n")
        process.stdin.flush()
        try:
            process.wait(timeout=45)
        except subprocess.TimeoutExpired as error:
            # The outer fallback will kill all remaining owned groups together.
            raise RuntimeError("Paper failed to stop cleanly") from error
    stop_owned_groups([(children[process], process)])
    if process.returncode:
        raise RuntimeError(f"Paper exited {process.returncode}")


@contextmanager
def measurement_evidence(event, monitor, ticks_path, destination):
    try:
        yield
    finally:
        try:
            event.set()
            monitor.join(timeout=3)
        finally:
            if ticks_path.exists():
                temporary = destination.with_suffix(".tmp")
                shutil.copy2(ticks_path, temporary)
                temporary.replace(destination)


def monitor_rss(process, destination, stop_event):
    with destination.open("w") as stream:
        while not stop_event.is_set():
            try:
                status = pathlib.Path(f"/proc/{process.pid}/status").read_text()
            except FileNotFoundError:
                return
            rss = re.search(r"^VmRSS:\s+(\d+)", status, re.M)
            hwm = re.search(r"^VmHWM:\s+(\d+)", status, re.M)
            if rss and hwm:
                stream.write(f"{now()}\t{rss[1]}\t{hwm[1]}\n")
                stream.flush()
            stop_event.wait(0.2)


def wait_ready(process, log, enabled):
    startup = await_log(process, log, r"PERF STARTUP (\d+) ([^\n]+)", 240)
    if not re.match(r"26\.3-272\b", startup[2]):
        raise RuntimeError(f"Unexpected Paper runtime version: {startup[2]}")
    await_log(process, log, r"Done \(", 120)
    snapshot = await_log(process, log, SNAPSHOT, 120) if enabled else None
    # Require at least one post-startup tick recorded by the server.
    ready = int(await_log(process, log, r"PERF SNAPSHOT_READY (\d+)", 120)[1]) if enabled else None
    return int(startup[1]), startup[2], list(map(int, snapshot.groups())) if snapshot else None, ready


def start_server(directory, label, enabled):
    log = WORK / "logs" / (label + ".log")
    process_start = now()
    command = server_command(paper, JAVA_FLAGS, fixture.agent if enabled else None)
    with journal.phase("paper-launch", actor=label, process_start_ms=process_start):
        proc = launch(command, directory, log, actor=label, kind="server",
                      ticks=directory / "performance-ticks.tsv")
    return proc, log, process_start


def prepare_world():
    # Warm Paper's launcher, create the flat world once, then use an identical on-disk clone.
    directory = fixture.server
    bridge = directory / "plugins" / f"LootProxyNative-{fixture.version}.jar"
    bridge.unlink()
    shutil.copy2(ROOT / "native/build/smoke-fixture/LootProxySmokeFixture.jar", directory / "plugins")
    with (directory / "server.properties").open("a") as stream:
        stream.write("level-seed=10\n")
    proc, log, _ = start_server(directory, "warmup", False)
    wait_ready(proc, log, False)
    time.sleep(3)
    stop(proc, server=True)
    (directory / "performance-ticks.tsv").unlink()
    return directory


def prepare_benchmark_project():
    source = ROOT / "integration/client"
    target = ROOT / "integration/perf-runtime"
    with journal.phase("shared-project-copy") as record:
        reset_owned_directory(target, ROOT)
        for entry in ("src", "build.gradle", "settings.gradle", "gradle.lockfile", "gradle"):
            path = source / entry
            if path.is_dir():
                shutil.copytree(path, target / entry)
            else:
                shutil.copy2(path, target / entry)
        record["logical_bytes"] = directory_bytes(target)
    with journal.phase("client-gradle-prepare", client="shared", attempt_timeout_seconds=240) as record:
        # Run preparation in an owned session so its Gradle descendants are
        # included in teardown even if the global deadline interrupts the wait.
        code = ("from pathlib import Path; import sys; from client_runtime import prepare_client; "
                "prepare_client(Path(sys.argv[1]), sys.argv[2], no_daemon=True, benchmark=True)")
        preparation = launch([sys.executable, "-c", code, str(target), BENCHMARK_USERNAME],
                             ROOT / "scripts", WORK / "logs" / "client-prepare.log",
                             actor="client-prepare", kind="runtime")
        if preparation.wait():
            raise RuntimeError("Client Gradle preparation failed")
        stop_owned_groups([("client-prepare", preparation)])
        runtime = load_benchmark_runtime(target / "build/benchmark-launch.json")
        record["prepared_logical_bytes"] = directory_bytes(target)
        record["classpath_entries"] = len(runtime["classpath"])
        record["main_class"] = runtime["main_class"]
    return runtime


def client_project(name):
    # The prepared code and assets are shared read-only; each JVM owns its game directory.
    if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name):
        raise RuntimeError(f"Invalid performance client name: {name}")
    target = ROOT / "integration" / ("perf-" + name)
    with journal.phase("client-game-copy", client=name) as record:
        reset_owned_directory(target, ROOT)
        shutil.copytree(fixture.client, target / "run")
        record["logical_bytes"] = directory_bytes(target)
    return target


def launch_client(project, name, screen="1280x720x24"):
    env = os.environ.copy()
    env.update(SDL_VIDEO_DRIVER="x11", SDL_VIDEO_FORCE_EGL="1", LIBGL_ALWAYS_SOFTWARE="1",
               GALLIUM_DRIVER="llvmpipe", ALSOFT_DRIVERS="null")
    drivers = sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    if drivers:
        env["VK_DRIVER_FILES"] = str(drivers[0])
    log = WORK / "logs" / (name + ".log")
    env.update(launch_runtime["environment"])
    game_dir = project / "run"
    command = benchmark_command(launch_runtime, name, game_dir)
    with journal.phase("client-launch", actor=name):
        proc = launch(["xvfb-run", "-a", "-s", f"-screen 0 {screen} +extension GLX +render -noreset",
                       *command], game_dir, log, env, actor=name, kind="client")
    return proc, log, project


def client_start_wave(clients, projects):
    # No client is launched during the paired startup, steady or reload measurements.
    with journal.phase("client-launch-wave", clients=len(projects), deadline_seconds=240) as record:
        deadline = time.monotonic() + 240
        record["expected_clients"] = list(projects)
        journal.flush()
        for name, project in projects.items():
            clients.append(launch_client(project, name))
        waits = [(project.name, proc, log, 0) for proc, log, project in clients]
        await_clients(record, waits, r"SMOKE: initialized explicit client driver", 240,
                      deadline=deadline)
    launch = record["started_ms"]
    with journal.phase("client-initial-wave", clients=len(clients), deadline_seconds=180) as record:
        started = time.monotonic()
        offsets = [log.stat().st_size for _, log, _ in clients]
        for _, _, project in clients:
            signal_file(project / "run/lootproxy-phase.txt", "initial")
        waits = [(project.name, proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        await_clients(record, waits, r"NATIVE SMOKE PASS: ALI JEI parity fixtures \[initial\]", 180,
                      deadline=started+180)
        record["ready_monotonic_ns"] = time.monotonic_ns()
    return launch, {project.name: record["ready_monotonic_ns"] for _, _, project in clients}


def schedule_transfers(clients, waits, record, deadline):
    paths = [project / "run/performance-request.txt" for _, _, project in clients]
    if record["wave"] != "overlap":
        record["scheduled_send_ms"] = now() + TRANSFER_LEAD_MS
        for path in paths:
            signal_file(path, str(record["scheduled_send_ms"]))
        return

    # A timestamp alone can land between slow render ticks on different clients.
    # Keep both clients in the callback that acknowledged this particular wave.
    if len(set(paths)) != 2 or len(paths) != 2 or len(waits) != 2:
        raise ValueError("Expected two independent clients for paired overlap")
    arm_start = time.monotonic_ns()
    arm_deadline = min(deadline, arm_start / NS_PER_SECOND + TRANSFER_ARM_SECONDS)
    token = record["arm_token"] = now()
    armed = record["armed_ms"] = {}
    for path in paths:
        signal_file(path, f"arm {token}")

    def acknowledge(name, match, data):
        armed[name] = int(match[1])

    try:
        wait_wave(waits, rf"PERF ARMED {token} (\d+)\b", TRANSFER_ARM_SECONDS,
                  on_complete=acknowledge, deadline=arm_deadline)
    except WaveFailure as error:
        record["unfinished"] = unfinished_states(error)
        raise
    if any(process.poll() is not None for process, _, _ in clients):
        raise RuntimeError("Client exited before paired release")
    release = now()
    elapsed = record["arm_elapsed_ns"] = time.monotonic_ns() - arm_start
    if elapsed >= TRANSFER_ARM_SECONDS * NS_PER_SECOND or time.monotonic() >= arm_deadline:
        raise RuntimeError("Missed the paired arming deadline")
    if (set(armed) != {project.name for _, _, project in clients}
            or any(not token <= stamp <= release for stamp in armed.values())):
        raise RuntimeError("Missing or stale render tick acknowledgement")
    record["release_ms"] = release
    start = record["scheduled_send_ms"] = release + TRANSFER_LEAD_MS
    for path in paths:
        signal_file(path, f"go {token} {start}")
    if now() >= start:
        raise RuntimeError("Missed the paired transfer release time")


def transfers(clients, label, server_log, ready_since):
    # Completion was observed after server request acceptance. Retain the conservative
    # 12-second cooldown allowance, but credit elapsed idle time instead of sleeping twice.
    with journal.phase("transfer-cooldown", wave=label) as cooldown:
        names = [project.name for _, _, project in clients]
        ready = {name: ready_since[name] for name in names}
        target_ns = transfer_cooldown_deadline(ready, names)
        remaining_ns = max(0, target_ns - time.monotonic_ns())
        cooldown["remaining_seconds"] = remaining_ns / NS_PER_SECOND
        time.sleep(cooldown["remaining_seconds"])
        cooldown["ready_monotonic_ns"] = time.monotonic_ns()
    deadline = time.monotonic() + 110
    offsets = [log.stat().st_size for _, log, _ in clients]
    server_offset = server_log.stat().st_size
    with journal.phase("transfer-wait", wave=label, deadline_seconds=110) as record:
        def observed(name, match, data):
            a, b, attempts, size, digest, entries, observed_ms = match.groups()
            sends = re.findall(r"PERF SEND (\d+) (\d+)", data)
            if not sends:
                raise RuntimeError(f"Missing original send evidence for {name}")
            ready_since[name] = time.monotonic_ns()
            return {
                "client": name, "first_send_ms": int(sends[0][0]),
                "last_send_ms": int(a), "complete_ms": int(b), "data_observed_ms": int(observed_ms),
                "attempts": int(attempts), "bytes": int(size), "sha256": digest,
                "decoded_loot_entries": int(entries), "sends": sends}

        waits = [(project.name, proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        schedule_transfers(clients, waits, record, deadline)
        # Preserve the shared allowance for the scheduled start, original
        # three 30s attempts, and diagnostic/decoding margin.
        completed = await_clients(record, waits, COMPLETE, 110, observed=observed, deadline=deadline)
        measurements = [completed[project.name] for _, _, project in clients]
        requests = re.findall(r"PERF REQUEST (\S+) (\d+)", server_log.read_bytes()[server_offset:].decode(errors="replace"))
        record["server_requests"] = requests
        record["ready_monotonic_ns"] = {name: ready_since[name] for name in names}
        validate_transfer_schedule(cooldown, record, measurements, ready)
    measurements = [{**row, "completion_seconds": (row["complete_ms"] - row["first_send_ms"]) / 1000}
                    for row in measurements]
    if len(set(m["sha256"] for m in measurements)) != 1:
        raise RuntimeError("Clients received different snapshots")
    if len(set(name for name, _ in requests)) != len(clients):
        raise RuntimeError(f"Missing real network requests: {requests}")
    network[label] = {"clients": measurements, "server_requests": requests}
    save("network.json", network)
    return min(m["first_send_ms"] for m in measurements), max(m["complete_ms"] for m in measurements)


def reload_server(proc, log, directory, label, enabled):
    with journal.phase("reload", trial=label, enabled=enabled) as record:
        offset = log.stat().st_size
        record["command_ms"] = now()
        signal_file(directory / "lootproxy-command.txt", "reload")
        record["event_ms"] = int(await_log(proc, log, r"PERF RELOAD (\d+)", 120, offset)[1])
        snapshot = list(map(int, await_log(proc, log, SNAPSHOT, 120, offset).groups())) if enabled else None
        record["snapshot_bytes_chunks_ms"] = snapshot
        record["publication_ms"] = (int(await_log(proc, log, r"PERF SNAPSHOT_READY (\d+)", 120, offset)[1])
                                    if enabled else None)
    return record


def measured_reload(ticks, rss, record):
    snapshot = record["snapshot_bytes_chunks_ms"]
    return reload_metrics(ticks, rss, record["command_ms"], record["event_ms"], record["publication_ms"],
                          snapshot[2] if snapshot else None)


def run_trial(template, label, enabled, with_clients=False):
    directory = WORK / "trial"
    reset_owned_directory(directory, ROOT)
    shutil.copytree(template, directory, dirs_exist_ok=True)
    if enabled:
        shutil.copy2(ROOT / f"native/build/libs/LootProxyNative-{fixture.version}.jar", directory / "plugins")
    proc, log, started = start_server(directory, label, enabled)
    event = threading.Event()
    rss_path = OUT / (label + "-rss.tsv")
    monitor = threading.Thread(target=monitor_rss, args=(proc, rss_path, event), daemon=True)
    monitor.start()
    clients = []
    phases = {}
    with measurement_evidence(event, monitor, directory / "performance-ticks.tsv",
                              OUT / (label + "-ticks.tsv")):
        with journal.phase("paper-startup", trial=label, enabled=enabled) as record_startup:
            startup, version, snapshot, ready = wait_ready(proc, log, enabled)
            record_startup.update(event_ms=startup, publication_ms=ready, snapshot_bytes_chunks_ms=snapshot,
                                  paper=version)
        with journal.phase("steady", trial=label) as steady:
            steady["warmup_elapsed_ns"] = measured_sleep(STEADY_WARMUP_SECONDS)
            start = now()
            phases["steady"] = steady["tick_bounds_ms"] = [start, start + STEADY_SECONDS * 1000]
            time.sleep(STEADY_SECONDS)
        reload_record = reload_server(proc, log, directory, label, enabled)
        reloaded = reload_record["snapshot_bytes_chunks_ms"]
        settled_ns = measured_sleep(RELOAD_SETTLE_SECONDS)
        # Close the identical post-GC stage before launching clients or stopping Paper.
        with journal.phase("post-gc", trial=label, reload_settle_elapsed_ns=settled_ns) as gc:
            gc_log = subprocess.check_output(["jcmd", str(proc.pid), "GC.run"], text=True, timeout=30)
            if "Command executed successfully" not in gc_log:
                raise RuntimeError("Unable to measure post-GC heap: " + gc_log)
            gc["gc_start_ms"] = now()
            gc["sampling_elapsed_ns"] = measured_sleep(POST_GC_SECONDS)
        validate_paired_delays(steady, reload_record, gc)
        launch_ms = None
        if with_clients:
            launch_ms, ready_since = client_start_wave(clients, client_projects)
            with journal.phase("two-client-idle", trial=label) as record:
                start = now()
                phases["two_client_idle"] = record["tick_bounds_ms"] = [start, start + STEADY_SECONDS * 1000]
                time.sleep(STEADY_SECONDS)
            with journal.phase("transfer-wave", wave="single", clients=1):
                phases["single_transfer"] = transfers(clients[:1], "single", log, ready_since)
            with journal.phase("transfer-wave", wave="overlap", clients=2):
                phases["two_transfers"] = transfers(clients, "overlap", log, ready_since)
            validate_request_spacing(network)
            time.sleep(2)
        with journal.phase("trial-cleanup", trial=label) as cleanup:
            stop_owned_groups([(project.name, client) for client, _, project in clients])
            stop(proc, server=True)
    ticks = read_ticks(OUT / (label + "-ticks.tsv"))
    rss = read_rss(rss_path)
    metrics = collect_trial(label, enabled, ticks, rss, started, record_startup, reload_record,
                            gc, launch_ms, cleanup, phases)
    results.append(metrics)
    save("trials.json", results)
    print(json.dumps(metrics), flush=True)
    if with_clients:
        # Sampling at tick end directly witnesses two active queue entries, not just overlapping log times.
        if metrics["windows"]["two_transfers"]["max_active_transfers"] < 2:
            raise RuntimeError("Two real transfers did not overlap in the actual server queue")
        if len({client["sha256"] for group in network.values() for client in group["clients"]}) != 1:
            raise RuntimeError("Single and concurrent requests received different snapshots")
        for group in network.values():
            if any(client["bytes"] != reloaded[0] for client in group["clients"]):
                raise RuntimeError("Received size differs from published snapshot")
    return {"ticks": len(ticks), "rss": len(rss)}


def collect_trial(label, enabled, ticks, rss, started, startup_record, reload_record,
                  gc, launch_ms, cleanup, phases):
    startup, version, snapshot, ready = (startup_record[key] for key in
        ("event_ms", "paper", "snapshot_bytes_chunks_ms", "publication_ms"))
    first_tick = next(row[0] for row in ticks if row[0] >= startup)
    reload, sample = measured_reload(ticks, rss, reload_record)
    reload_start = reload["command_ms"]
    gc_start, common_end = gc["gc_start_ms"], gc["ended_ms"]
    memory = memory_metrics(rss, started, gc_start, common_end, launch_ms, cleanup["started_ms"])
    gc_heap = next(row[3] for row in ticks if gc_start <= row[0] < common_end)
    windows = {name: window(ticks, rss, *times, rss_padding=RSS_PADDING_MS if "transfer" in name else 0)
               for name, times in phases.items()}
    windows["reload"] = sample
    return {"measurement_schema": MEASUREMENT_SCHEMA, "trial": label, "enabled": enabled, "paper": version,
               "startup_event_ms": startup - started, "startup_first_tick_ms": first_tick - started,
               "startup_ready_ms": (ready or first_tick) - started,
               "snapshot_startup_bytes_chunks_ms": snapshot, "reload": reload,
               "reload_event_ms": reload["event_ms"] - reload_start,
               "reload_first_tick_ms": reload["first_tick_ms"] - reload_start,
               "reload_ready_ms": (reload["publication_ms"] or reload["first_tick_ms"]) - reload_start,
               "post_gc_used_heap_bytes": gc_heap, **memory,
               "sampled_peak_heap_bytes": max(r[3] for r in ticks),
               "snapshot_reload_bytes_chunks_ms": reload_record["snapshot_bytes_chunks_ms"], "windows": windows}


def report():
    baseline = [r for r in results if not r["enabled"]]
    enabled = [r for r in results if r["enabled"]]
    lines = ["# Paper bridge performance", "", "Raw tick and RSS samples and sanitized process progress accompany trials.json and network.json.",
             "", "| Metric | Baseline median [min, max] | Enabled median [min, max] |",
             "| --- | ---: | ---: |"]
    for label, fn in [
        ("Startup to ready, ms", lambda r: r["startup_ready_ms"]),
        ("Resource reload event, ms", lambda r: r["reload_event_ms"]),
        ("Reload to ready, ms", lambda r: r["reload_ready_ms"]),
        ("Worst reload tick, ms", lambda r: r["reload"]["worst_tick_ms"]),
        ("Common peak RSS KiB", lambda r: r["common_peak_rss_kib"]),
        ("Steady median MSPT", lambda r: r["windows"]["steady"]["mspt"]["median"]),
        ("Steady p95 MSPT", lambda r: r["windows"]["steady"]["mspt"]["p95"]),
        ("Steady p99 MSPT", lambda r: r["windows"]["steady"]["mspt"]["p99"]),
        ("Steady max MSPT", lambda r: r["windows"]["steady"]["mspt"]["max"]),
        ("Steady TPS", lambda r: r["windows"]["steady"]["observed_tps"]),
        ("Steady median heap bytes", lambda r: r["windows"]["steady"]["heap_used_bytes"]["median"]),
        ("Steady median RSS KiB", lambda r: r["windows"]["steady"]["rss_kib"]["median"]),
        ("Post-GC used heap bytes", lambda r: r["post_gc_used_heap_bytes"]),
        ("Post-GC RSS KiB", lambda r: r["post_gc_rss_kib"]),
    ]:
        def fmt(group):
            values = [fn(r) for r in group]
            return f"{statistics.median(values):.2f} [{min(values):.2f}, {max(values):.2f}]"
        lines.append(f"| {label} | {fmt(baseline)} | {fmt(enabled)} |")
    for r in enabled:
        lines.append(f"\n{r['trial']} snapshot startup / reload (bytes, chunks, ms): {r['snapshot_startup_bytes_chunks_ms']} / {r['snapshot_reload_bytes_chunks_ms']}")
    final = next(r for r in enabled if "two_transfers" in r["windows"])
    lines.append("\nTransfer phase metrics (single trial; no external load):")
    for phase in ("two_client_idle", "single_transfer", "two_transfers"):
        lines.append(f"\n- {phase}: {json.dumps(final['windows'][phase])}")
    for group, values in network.items():
        lines.append(f"\n{group}: " + ", ".join(f"{r['client']}: {r['completion_seconds']:.3f}s, {r['attempts']} attempt(s), {r['bytes']} bytes" for r in values["clients"]))
    smoke_log = ROOT / "paper-smoke.log"
    if smoke_log.is_file():
        small = re.search(SNAPSHOT, smoke_log.read_text())
        if small:
            lines.append(f"\nOrdinary smoke fixture: {small[1]} bytes, {small[2]} chunks (different launch configuration; size comparison only).")
    rows = {r["trial"]: r for r in results}
    delta = paired_metric(rows, lambda r: r["reload_ready_ms"])["median_delta"]
    check = reload_check({label: r["reload"]["worst_tick_ms"] for label, r in rows.items()})
    lines.append(f"\nMedian within-pair reload-to-ready difference {delta:+.0f} ms.")
    lines.append(f"\nReload target (diagnostic) {check['target_ms']} ms. Exceeded by {check['exceeded']}.")
    lines.append("\nOperational acceptance requires complete evidence, parity, overlap, first-attempt "
                 "completion under 30 s and steady median p95 below 50 ms for both modes. "
                 "Hosted statistical results are diagnostic. Certification also requires calibrated PASS.")
    lines.append("\nSee docs/measurement-windows.md for methodology and limitations.")
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as stream:
            stream.write("\n".join(lines) + "\n")



def initial_sync(clients, phase, server_log):
    deadline = time.monotonic() + 180
    offsets = [log.stat().st_size for _, log, _ in clients]
    server_offset = server_log.stat().st_size
    for _, _, project in clients:
        signal_file(project / "run/lootproxy-phase.txt", phase)
    escaped = re.escape(phase)
    pattern = (rf"(?s)PERF INITIAL DATA {escaped} (\d+) (\d+) ([0-9a-f]{{64}}) aci_ms=(\d+|unavailable).*?"
               rf"PERF INITIAL READY {escaped} (\d+).*?NATIVE SMOKE PASS: ALI JEI parity fixtures \[{escaped}\]")
    with journal.phase("initial-wave", wave=phase, deadline_seconds=180) as record:
        def observed(name, match, data):
            if "Finished receiving data" not in data:
                raise RuntimeError(f"No original ALI receive evidence for {name}")
            timestamp, size, digest, completed_ms, ready = match.groups()
            return {
                "client": name, "bytes": int(size), "sha256": digest,
                "aci_complete_ms": None if completed_ms == "unavailable" else int(completed_ms),
                "data_observed_ms": int(timestamp), "jei_ready_ms": int(ready),
                "upstream_attempts": len(re.findall(r"Data not ready\. Requesting data from server \(Attempt \d+/3\)", data)),
                "upstream_timeouts": data.count("Timeout while waiting for server data")}

        waits = [(project.name.removeprefix("perf-"), proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        completed = await_clients(record, waits, pattern, 180, observed=observed, deadline=deadline)
        measurements = list(completed.values())
    requests = re.findall(r"PERF REQUEST (\S+) (\d+)", server_log.read_bytes()[server_offset:].decode(errors="replace"))
    return {"clients": measurements, "server_requests": requests}


def disconnect_wave(proc, server_log, clients, phase, record):
    waits = [(project.name, client, log, log.stat().st_size) for client, log, project in clients]
    server_offset = server_log.stat().st_size
    deadline = time.monotonic() + 60
    signal_file(fixture.server / "lootproxy-command.txt", f"perf-disconnect:{len(clients)}")
    await_log(proc, server_log, rf"PERF DISCONNECTED {len(clients)}\b", 60, server_offset, deadline=deadline)
    await_clients(record, waits, rf"SMOKE: disconnected after assertions \[{re.escape(phase)}\]",
              60, deadline=deadline)


def measure_vanilla():
    directory = WORK / "vanilla"
    reset_owned_directory(directory, ROOT)
    shutil.copytree(fixture.server, directory, dirs_exist_ok=True)
    shutil.rmtree(directory / fixture.pack.relative_to(fixture.server))
    properties = directory / "server.properties"
    properties.write_text(properties.read_text().replace("initial-enabled-packs=vanilla,file/lootproxy-smoke",
                                                        "initial-enabled-packs=vanilla"))
    proc, log, _ = start_server(directory, "vanilla", True)
    _, _, snapshot, _ = wait_ready(proc, log, True)
    with journal.phase("vanilla-cleanup"):
        stop(proc, server=True)
    return snapshot


def run_concurrency(count, candidate):
    # Separate runner per count, never mixed with the paired overhead trials.
    # Preserve real clients but reduce rendering load on the four-core runner.
    launch_runtime["jvm_args"] = [arg for arg in launch_runtime["jvm_args"]
                                 if not arg.startswith(("-Xms", "-Xmx"))] + ["-Xms384m", "-Xmx1g"]
    shutil.copy2(fixture.fixture_jar, fixture.plugins)
    evidence = {"measurement_schema": MEASUREMENT_SCHEMA, "candidate": candidate, "count": count,
                "status": "incomplete",
                "vanilla": None, "fixtures": {}}
    save("concurrency.json", evidence)
    if count == 1:
        with journal.phase("vanilla-snapshot"):
            evidence["vanilla"] = measure_vanilla()
            save("concurrency.json", evidence)
    proc, log, _ = start_server(fixture.server, "concurrency", True)
    event = threading.Event()
    rss_path = OUT / "concurrency-rss.tsv"
    monitor = threading.Thread(target=monitor_rss, args=(proc, rss_path, event), daemon=True)
    monitor.start()
    clients = []
    bounds = {}
    with measurement_evidence(event, monitor, fixture.server / "performance-ticks.tsv",
                              OUT / "concurrency-ticks.tsv"):
        _, _, snapshot, _ = wait_ready(proc, log, True)
        with journal.phase("client-launch-wave", clients=count, deadline_seconds=240) as record:
            deadline = time.monotonic() + 240
            names = [f"Perf{index:02d}" for index in range(1, count + 1)]
            record["expected_clients"] = names
            journal.flush()
            for name in names:
                project = client_project(name)
                options = project / "run/options.txt"
                options.write_text(options.read_text().replace("maxFps:30", "maxFps:10")
                                   .replace("renderDistance:3", "renderDistance:2")
                                   .replace("simulationDistance:5", "simulationDistance:2"))
                clients.append(launch_client(project, name, "640x480x24"))
            waits = [(project.name, client, client_log, 0) for client, client_log, project in clients]
            await_clients(record, waits, r"SMOKE: initialized explicit client driver", 240,
                          deadline=deadline)
        for mode in ("ordinary", "expanded"):
            if mode == "expanded":
                with journal.phase("expanded-fixture", extra_tables=EXTRA_TABLES):
                    extra_fixture()
                reload_record = reload_server(proc, log, fixture.server, "concurrency", True)
                snapshot = reload_record["snapshot_bytes_chunks_ms"]
            phase = f"perf-{mode}-{count}"
            row = {"fixture_sha256": fixture_digest(fixture.pack), "snapshot": snapshot}
            evidence["fixtures"][mode] = row
            save("concurrency.json", evidence)
            start = now()
            row["initial"] = initial_sync(clients, phase, log)
            ready_since = {project.name: time.monotonic_ns() for _, _, project in clients}
            bounds[(mode, "initial")] = (start, max(c["jei_ready_ms"] for c in row["initial"]["clients"]))
            save("concurrency.json", evidence)
            with journal.phase("transfer-wave", wave=mode, clients=count):
                bounds[(mode, "explicit")] = transfers(clients, mode, log, ready_since)
            row["explicit"] = network[mode]
            save("concurrency.json", evidence)
            with journal.phase("disconnect-wave", wave=phase, clients=count) as record:
                disconnect_wave(proc, log, clients, phase, record)
        with journal.phase("concurrency-cleanup"):
            stop_owned_groups([(project.name, client) for client, _, project in clients])
            stop(proc, server=True)
    ticks = read_ticks(OUT / "concurrency-ticks.tsv")
    rss = read_rss(rss_path)
    evidence["peak_heap_bytes"] = max(r[3] for r in ticks)
    evidence["peak_rss_kib"] = max(r[2] for r in rss)
    for mode, row in evidence["fixtures"].items():
        row["windows"] = {wave: window(ticks, rss, *bounds[(mode, wave)], rss_padding=RSS_PADDING_MS)
                          for wave in ("initial", "explicit")}
        if mode == "expanded":
            row["reload"], row["windows"]["reload"] = measured_reload(ticks, rss, reload_record)
    evidence["status"] = "complete"
    save("concurrency.json", evidence)
    print(json.dumps(evidence), flush=True)


def run_benchmark(args):
    global paper, fixture, client_projects, launch_runtime
    with journal.phase("fixture-setup"):
        reset_owned_directory(WORK, ROOT)
        (WORK / "logs").mkdir()
        fixture = prepare_fixture(ROOT, WORK / "fixture/server", WORK / "fixture/client")
    launch_runtime = prepare_benchmark_project()
    client_projects = ({name: client_project(name) for name in ("PerfAlpha", "PerfBeta")}
                       if args.concurrency is None else {})
    with journal.phase("paper-runtime"):
        paper = acquire_paper()
    pin = load_pin()
    save("paper-build.json", {"minecraft": pin["minecraft"], "build": pin["build"],
                             "downloads": {"server:default": {"url": pin["url"],
                                                               "checksums": {"sha256": pin["sha256"]}}}})
    if args.concurrency is None:
        with journal.phase("expanded-fixture", extra_tables=EXTRA_TABLES) as record:
            digest = extra_fixture()
            record["fixture_sha256"] = digest
    else:
        digest = fixture_digest(fixture.pack)
    manifest_path = ROOT / "ci-artifact/manifest.json"
    build_manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    environment = {"candidate": os.environ.get("LOOTPROXY_CANDIDATE_SHA") or build_manifest.get("candidate_sha") or output(["git", "rev-parse", "HEAD"]).strip(),
        "checkout": output(["git", "rev-parse", "HEAD"]).strip(),
        "upstream": build_manifest.get("upstream_revision") or output(["git", "-C", "upstream", "rev-parse", "HEAD"]).strip(),
        "build_manifest_sha256": sha256(manifest_path) if build_manifest else None,
        "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "runner_name": os.environ.get("RUNNER_NAME"), "runner_environment": os.environ.get("RUNNER_ENVIRONMENT"),
        **tool_versions(),
        "cpu": output(["lscpu"]), "memory": pathlib.Path("/proc/meminfo").read_text(),
        "runner_image": os.environ.get("ImageVersion", "local"),
        "runner_arch": os.environ.get("RUNNER_ARCH", "local"),
        "java_flags": JAVA_FLAGS, "client_heap": "384m/1g" if args.concurrency else "512m/2g", "concurrency": args.concurrency, "client_launch_mode": "prepared-java", "extra_tables": EXTRA_TABLES,
        "fixture_sha256": digest, "seed": SEED, "trials": TRIALS, "steady_seconds": STEADY_SECONDS,
        "paper_build": 272, "tick_target": 20, "ali": "2.7.0", "aci": "1.7.0", "jei": "31.24.0.132",
        "fabric_loader": "0.19.5", "fabric_api": "0.168.0+26.3", "mezz_config": "0.7.1",
        "jrei_proxy": "26.3.1", "rss_sample_seconds": 0.2, "measurement_schema": MEASUREMENT_SCHEMA}
    if args.concurrency is None:
        environment["paired_evidence_schema"] = EVIDENCE_SCHEMA
    save("environment.json", environment)
    print("BENCHMARK ENVIRONMENT " + json.dumps(environment), flush=True)
    if args.concurrency:
        run_concurrency(args.concurrency, environment["candidate"])
        return
    with journal.phase("world-warmup"):
        template = prepare_world()
    for i in range(TRIALS):
        # Counterbalance order to reduce systematic warm-cache bias.
        for enabled in ([False, True] if i % 2 == 0 else [True, False]):
            label = f"pair-{i+1}-{'enabled' if enabled else 'baseline'}"
            with journal.phase("trial", trial=label, enabled=enabled) as trial:
                trial["sample_counts"] = run_trial(template, label, enabled,
                                                   with_clients=(i == TRIALS - 1 and enabled))
    with journal.phase("report"):
        report()


def safe_error(error):
    if isinstance(error, WaveFailure):
        return json.dumps(unfinished_states(error))
    location = traceback.extract_tb(error.__traceback__)[-1]
    return f"{type(error).__name__} at {pathlib.Path(location.filename).name}:{location.lineno}"


def run_guarded(work, expires, metadata, job_ends=None):
    global journal, work_deadline, diagnostics
    journal = PhaseEvidence(OUT / "phases.json", error_detail=safe_error)
    diagnostics = Diagnostics(OUT, metadata)
    work_deadline = WorkDeadline(expires)
    stop_sampling = threading.Event()
    sampler_errors = []

    def sample_live_progress():
        try:
            diagnostics.sample(stop_sampling)
        except Exception as error:
            sampler_errors.append(safe_error(error))

    sampler = threading.Thread(target=sample_live_progress, daemon=True)
    started = time.monotonic()
    sampler.start()
    outcome, status = "success", 0
    try:
        with journal.phase("benchmark"):
            with work_deadline.armed():
                work()
    except DeadlineExceeded:
        outcome, status = "deadline", 124
    except KeyboardInterrupt:
        outcome, status = "interrupted", 130
    except Exception as error:
        print("BENCHMARK FAILED " + safe_error(error), flush=True)
        outcome, status = "failed", 1
    finally:
        # Snapshot before killing children so remaining processes and queue
        # entries are visible even if the workload never committed a result.
        work_phases = journal.records.copy()
        cleanup = "complete"
        processes = {}
        sampling = {"status": "complete"}
        try:
            stop_sampling.set()
            sampler.join(timeout=2)
            if sampler.is_alive():
                sampling = {"status": "join-timeout"}
            else:
                if sampler_errors:
                    sampling = {"status": "failed", "error": sampler_errors[0]}
                processes = diagnostics.snapshot()
        except OSError as error:
            print("BENCHMARK OBSERVATION FAILED " + safe_error(error), flush=True)
            status = status or 1
        finally:
            try:
                with journal.phase("final-cleanup"):
                    stop_owned_groups(kill_only=True)
            except OSError as error:
                # Evidence I/O can fail before the phase is entered.
                stop_owned_groups(kill_only=True)
                print("BENCHMARK CLEANUP JOURNAL FAILED " + safe_error(error), flush=True)
                status = status or 1
            except RuntimeError as error:
                print("BENCHMARK CLEANUP FAILED " + safe_error(error), flush=True)
                cleanup = "failed"
                status = status or 1
        if sampling["status"] != "complete":
            print("BENCHMARK SAMPLING FAILED " + json.dumps(sampling), flush=True)
            status = status or 1
        for actor, row in processes.items():
            row["returncode"] = diagnostics.processes[actor][0].returncode
        last = next((record for record in reversed(work_phases) if record["status"] != "success"),
                    work_phases[-1] if work_phases else {})
        wave = next((record for record in reversed(work_phases)
                     if "expected_clients" in record and record["status"] != "success"), {})
        missing = set(wave.get("expected_clients", ())) - (
            set(wave.get("completed", ())) - set(wave.get("unfinished", ())))
        finished = time.monotonic()
        write_json(OUT / "diagnostics.json", {
            "schema": 1, **metadata, "outcome": outcome if outcome != "success" or status == 0 else "failed",
            "exit_code": status, "cleanup": cleanup, "sampler": sampling,
            "elapsed_seconds": round(finished - started, 3),
            "work_budget_seconds": round(expires - started, 3),
            "remaining_job_seconds": round(job_ends - finished, 3) if job_ends is not None else None,
            "last_work_phase": last.get("phase"),
            "missing_clients": sorted(name.removeprefix("perf-") for name in missing),
            "cpu_ticks_per_second": os.sysconf("SC_CLK_TCK"), "processes": processes,
        })
    return status


def diagnostic_metadata(scenario):
    return {
        "scenario": scenario,
        "candidate_sha": os.environ.get("LOOTPROXY_CANDIDATE_SHA"),
        "workflow_sha": os.environ.get("GITHUB_SHA"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "cache_mode": os.environ.get("LOOTPROXY_CACHE_MODE", "local"),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, choices=(1, 2, 5, 10))
    args = parser.parse_args()
    reset_owned_directory(OUT, ROOT)
    metadata = diagnostic_metadata(args.concurrency or "paired")
    job_start = os.environ.get("LOOTPROXY_JOB_START_MONOTONIC")
    job_ends = float(job_start) + 30 * 60 if job_start is not None else None
    expires = (job_ends if job_ends is not None else time.monotonic() + 30 * 60) - 150
    return run_guarded(lambda: run_benchmark(args), expires, metadata, job_ends)


if __name__ == "__main__":
    sys.exit(main())
