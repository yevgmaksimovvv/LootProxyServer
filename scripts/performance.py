"""Isolated paired Paper benchmark. Run after the ordinary smoke test on Linux CI."""
import argparse
import hashlib
import json
import math
import os
import pathlib
import random
import re
import shutil
import signal
import statistics
import subprocess
import threading
import time
from paper_runtime import acquire_paper, launch_paper, load_pin

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "performance-results"
WORK = ROOT / "performance-work"
from integration_fixture import prepare_fixture, reset_owned_directory, signal_file
from client_runtime import BENCHMARK_USERNAME, benchmark_command, load_benchmark_runtime, prepare_client
from benchmark_wave import WaveFailure, wait_wave, stop_groups
from concurrency_evaluator import evaluate_concurrency
from performance_evidence import PhaseEvidence, directory_bytes

JAVA_FLAGS = ["-Xms1g", "-Xmx3g", "-Dlootproxy.benchmark=true", "-Ddisable.watchdog=true"]
TRIALS = 3
STEADY_SECONDS = 15
EXTRA_TABLES = 1536
SEED = 10
SNAPSHOT = r"Native ALI snapshot ready: (\d+) compressed bytes, (\d+) chunks, (\d+) ms"
COMPLETE = r"PERF COMPLETE (\d+) (\d+) (\d+) (\d+) ([0-9a-f]{64}) (\d+)"
children = []
results = []
network = {}


def now():
    return time.time_ns() // 1_000_000


def save(name, value):
    path = OUT / name
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def output(cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True, stderr=subprocess.STDOUT, timeout=60)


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


def launch(cmd, cwd, log, env=None):
    with log.open("wb") as stream:
        process = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True, env=env)
    children.append(process)
    return process


def await_log(process, log, pattern, seconds=120, offset=0, *, deadline=None):
    with journal.phase("wait-log", log=log.name, pattern=pattern, deadline_seconds=seconds) as record:
        try:
            match = wait_wave([(log.name, process, log, offset)], pattern, seconds,
                              deadline=deadline)[log.name]
        except WaveFailure as error:
            record["unfinished"] = error.unfinished
            raise
        record["match"] = list(match.groups())
        return match


def stop(process, server=False):
    if process.poll() is None:
        if server:
            process.stdin.write(b"stop\n")
            process.stdin.flush()
        else:
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=45 if server else 15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
            raise RuntimeError("Process failed to stop cleanly")
    if server and process.returncode:
        raise RuntimeError(f"Paper exited {process.returncode}")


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


def distribution(values):
    if not values:
        raise RuntimeError("Empty measurement window")
    ordered = sorted(values)
    return {"n": len(values), "median": statistics.median(values),
            "p95": ordered[math.ceil(0.95 * len(values)) - 1],
            "p99": ordered[math.ceil(0.99 * len(values)) - 1], "max": ordered[-1]}


def window(ticks, rss, start, end):
    selected = [r for r in ticks if start <= r[0] <= end]
    memory = [r for r in rss if start <= r[0] <= end]
    if not selected:
        raise RuntimeError(f"No ticks in window {start}..{end}")
    return {"mspt": distribution([r[2] for r in selected]),
            "observed_tps": ((selected[-1][1] - selected[0][1]) * 1000 / max(1, selected[-1][0] - selected[0][0])) if len(selected) > 1 else None,
            "heap_used_bytes": distribution([r[3] for r in selected]),
            "rss_kib": distribution([r[1] for r in memory]) if memory else None,
            "max_active_transfers": max(r[4] for r in selected)}


def read_ticks(path):
    return [(int(a), int(b), float(c), int(d), int(e))
            for a, b, c, d, e in (line.split("\t") for line in path.read_text().splitlines())]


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
    log = OUT / (label + ".log")
    process_start = now()
    proc = launch_paper(paper, directory, log, JAVA_FLAGS, fixture.agent if enabled else None)
    children.append(proc)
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
        prepare_client(target, BENCHMARK_USERNAME, no_daemon=True, benchmark=True)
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
    log = OUT / (name + ".log")
    env.update(launch_runtime["environment"])
    game_dir = project / "run"
    command = benchmark_command(launch_runtime, name, game_dir)
    proc = launch(["xvfb-run", "-a", "-s", f"-screen 0 {screen} +extension GLX +render -noreset",
                   *command], game_dir, log, env)
    return proc, log, project


def client_start_wave(clients, projects):
    # No client is launched during the paired startup, steady or reload measurements.
    with journal.phase("client-launch-wave", clients=len(projects), deadline_seconds=240) as record:
        started = time.monotonic()
        deadline = started + 240
        record["completed"] = {}
        launches = {}
        for name, project in projects.items():
            launches[project.name] = time.monotonic()
            clients.append(launch_client(project, name))
        def observed(name, match, data):
            record["completed"][name] = {"elapsed_seconds": time.monotonic()-launches[name]}
            journal.flush()
        waits = [(project.name, proc, log, 0) for proc, log, project in clients]
        try:
            wait_wave(waits, r"SMOKE: initialized explicit client driver", 240,
                      deadline=deadline, on_complete=observed)
        except WaveFailure as error:
            record["unfinished"] = error.unfinished
            raise
    with journal.phase("client-initial-wave", clients=len(clients), deadline_seconds=180) as record:
        started = time.monotonic()
        offsets = [log.stat().st_size for _, log, _ in clients]
        record["completed"] = {}
        for _, _, project in clients:
            signal_file(project / "run/lootproxy-phase.txt", "initial")
        def observed(name, match, data):
            record["completed"][name] = {"elapsed_seconds": time.monotonic()-started}
            journal.flush()
        waits = [(project.name, proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        try:
            wait_wave(waits, r"NATIVE SMOKE PASS: ALI JEI parity fixtures \[initial\]", 180,
                      deadline=started+180, on_complete=observed)
        except WaveFailure as error:
            record["unfinished"] = error.unfinished
            raise
    return {project.name: time.monotonic() for _, _, project in clients}


def transfers(clients, label, server_log, ready_since):
    # Completion was observed after server request acceptance. Retain the conservative
    # 12-second cooldown allowance, but credit elapsed idle time instead of sleeping twice.
    with journal.phase("transfer-cooldown", wave=label) as record:
        remaining = max(0, max(ready_since[project.name] for _, _, project in clients)
                        + 12 - time.monotonic())
        record["remaining_seconds"] = remaining
        time.sleep(remaining)
    deadline = time.monotonic() + 110
    start = now() + 2500
    offsets = [log.stat().st_size for _, log, _ in clients]
    server_offset = server_log.stat().st_size
    for _, _, project in clients:
        signal_file(project / "run/performance-request.txt", str(start))
    with journal.phase("transfer-wait", wave=label, deadline_seconds=110) as record:
        record["completed"] = {}

        def observed(name, match, data):
            a, b, attempts, size, digest, entries = match.groups()
            sends = re.findall(r"PERF SEND (\d+) (\d+)", data)
            if not sends:
                raise RuntimeError(f"Missing original send evidence for {name}")
            record["completed"][name] = {
                "client": name, "first_send_ms": int(sends[0][0]),
                "last_send_ms": int(a), "complete_ms": int(b),
                "attempts": int(attempts), "bytes": int(size), "sha256": digest,
                "decoded_loot_entries": int(entries), "sends": sends,
                "completion_seconds": (int(b) - int(sends[0][0])) / 1000}
            journal.flush()
            ready_since[name] = time.monotonic()

        waits = [(project.name, proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        try:
            # One deadline includes the scheduled 2.5s start delay, three
            # original 30s attempts, and diagnostic/decoding margin.
            wait_wave(waits, COMPLETE, 110, on_complete=observed, deadline=deadline)
        except WaveFailure as error:
            record["unfinished"] = error.unfinished
            raise
        measurements = [record["completed"][project.name] for _, _, project in clients]
    requests = re.findall(r"PERF REQUEST (\S+) (\d+)", server_log.read_bytes()[server_offset:].decode(errors="replace"))
    if len(set(m["sha256"] for m in measurements)) != 1:
        raise RuntimeError("Clients received different snapshots")
    if len(set(name for name, _ in requests)) != len(clients):
        raise RuntimeError(f"Missing real network requests: {requests}")
    network[label] = {"clients": measurements, "server_requests": requests}
    save("network.json", network)
    return min(m["first_send_ms"] for m in measurements), max(m["complete_ms"] for m in measurements)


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
    try:
        with journal.phase("paper-startup", trial=label, enabled=enabled) as record:
            startup, version, snapshot, ready = wait_ready(proc, log, enabled)
            record["snapshot_bytes_chunks_ms"] = snapshot
        with journal.phase("steady", trial=label):
            time.sleep(5)
            phases["steady"] = (now(), now() + STEADY_SECONDS * 1000)
            time.sleep(STEADY_SECONDS)
        with journal.phase("reload", trial=label, enabled=enabled) as record:
            offset = log.stat().st_size
            reload_start = now()
            signal_file(directory / "lootproxy-command.txt", "reload")
            reload_event = int(await_log(proc, log, r"PERF RELOAD (\d+)", 120, offset)[1])
            reloaded = list(map(int, await_log(proc, log, SNAPSHOT, 120, offset).groups())) if enabled else None
            reload_ready = int(await_log(proc, log, r"PERF SNAPSHOT_READY (\d+)", 120, offset)[1]) if enabled else None
            record["snapshot_bytes_chunks_ms"] = reloaded
        time.sleep(3)
        # Explicit GC after the timed windows, identical for both configurations.
        gc_log = subprocess.check_output(["jcmd", str(proc.pid), "GC.run"], text=True, timeout=30)
        if "Command executed successfully" not in gc_log:
            raise RuntimeError("Unable to measure post-GC heap: " + gc_log)
        gc_start = now()
        time.sleep(2)
        gc_end = now()
        if with_clients:
            ready_since = client_start_wave(clients, client_projects)
            phases["two_client_idle"] = (now(), now() + STEADY_SECONDS * 1000)
            time.sleep(STEADY_SECONDS)
            with journal.phase("transfer-wave", wave="single", clients=1):
                phases["single_transfer"] = transfers(clients[:1], "single", log, ready_since)
            with journal.phase("transfer-wave", wave="overlap", clients=2):
                phases["two_transfers"] = transfers(clients, "overlap", log, ready_since)
            time.sleep(2)
        with journal.phase("trial-cleanup", trial=label):
            stop_groups([(project.name, client) for client, _, project in clients])
            clients.clear()
            stop(proc, server=True)
    finally:
        event.set()
        monitor.join(timeout=3)
        stop_groups([(project.name, client) for client, _, project in clients])
        ticks_path = directory / "performance-ticks.tsv"
        if ticks_path.exists():
            shutil.copy2(ticks_path, OUT / (label + "-ticks.tsv"))
    ticks = read_ticks(OUT / (label + "-ticks.tsv"))
    rss = [list(map(int, line.split("\t"))) for line in rss_path.read_text().splitlines()]
    first_tick = next(row[0] for row in ticks if row[0] >= startup)
    reload_tick = next(row[0] for row in ticks if row[0] >= reload_event)
    gc_heap = next(row[3] for row in ticks if gc_start <= row[0] <= gc_end)
    gc_rss = next(row[1] for row in rss if gc_start <= row[0] <= gc_end)
    metrics = {"trial": label, "enabled": enabled, "paper": version,
               "startup_event_ms": startup - started, "startup_first_tick_ms": first_tick - started,
               "startup_ready_ms": (ready or first_tick) - started,
               "snapshot_startup_bytes_chunks_ms": snapshot, "reload_event_ms": reload_event - reload_start,
               "reload_first_tick_ms": reload_tick - reload_start,
               "reload_ready_ms": (reload_ready or reload_tick) - reload_start,
               "post_gc_used_heap_bytes": gc_heap, "post_gc_rss_kib": gc_rss,
               "sampled_peak_heap_bytes": max(r[3] for r in ticks),
               "snapshot_reload_bytes_chunks_ms": reloaded,
               "process_peak_rss_kib": max(r[2] for r in rss),
               "windows": {name: window(ticks, rss, *bounds) for name, bounds in phases.items()}}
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


def report():
    baseline = [r for r in results if not r["enabled"]]
    enabled = [r for r in results if r["enabled"]]
    lines = ["# Paper bridge performance", "", "Raw per-tick, RSS and client logs accompany trials.json and network.json.",
             "", "| Metric | Baseline median [min, max] | Enabled median [min, max] |",
             "| --- | ---: | ---: |"]
    for label, fn in [
        ("Startup to ready, ms", lambda r: r["startup_ready_ms"]),
        ("Resource reload event, ms", lambda r: r["reload_event_ms"]),
        ("Reload to ready, ms", lambda r: r["reload_ready_ms"]),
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
    delta = statistics.median(r["reload_ready_ms"] for r in enabled) - statistics.median(r["reload_ready_ms"] for r in baseline)
    lines.append(f"\nObserved median reload-to-ready difference: {delta:.0f} ms. Investigate snapshot rebuild on the tick thread if this overhead exceeds the deployment\'s reload budget. The network envelope is limited to the tested fixture and two original clients; larger simulations can exceed the upstream timeout.")
    lines.append("\nSee docs/performance.md for methodology and limitations.")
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
    pattern = (rf"(?s)PERF INITIAL DATA {escaped} (\d+) (\d+) ([0-9a-f]{{64}}).*?"
               rf"PERF INITIAL READY {escaped} (\d+).*?NATIVE SMOKE PASS: ALI JEI parity fixtures \[{escaped}\]")
    with journal.phase("initial-wave", wave=phase, deadline_seconds=180) as record:
        record["completed"] = {}

        def observed(name, match, data):
            if "Finished receiving data" not in data:
                raise RuntimeError(f"No original ALI receive evidence for {name}")
            timestamp, size, digest, ready = match.groups()
            record["completed"][name] = {
                "client": name, "bytes": int(size), "sha256": digest,
                "data_observed_ms": int(timestamp), "jei_ready_ms": int(ready),
                "upstream_attempts": len(re.findall(r"Data not ready\. Requesting data from server \(Attempt \d+/3\)", data)),
                "upstream_timeouts": data.count("Timeout while waiting for server data")}
            journal.flush()

        waits = [(project.name.removeprefix("perf-"), proc, log, offset)
                 for (proc, log, project), offset in zip(clients, offsets)]
        try:
            wait_wave(waits, pattern, 180, on_complete=observed, deadline=deadline)
        except WaveFailure as error:
            record["unfinished"] = error.unfinished
            raise
        measurements = list(record["completed"].values())
    requests = re.findall(r"PERF REQUEST (\S+) (\d+)", server_log.read_bytes()[server_offset:].decode(errors="replace"))
    return {"clients": measurements, "server_requests": requests}


def disconnect_wave(proc, server_log, clients, phase):
    waits = [(project.name, client, log, log.stat().st_size) for client, log, project in clients]
    server_offset = server_log.stat().st_size
    deadline = time.monotonic() + 60
    signal_file(fixture.server / "lootproxy-command.txt", f"perf-disconnect:{len(clients)}")
    await_log(proc, server_log, rf"PERF DISCONNECTED {len(clients)}\b", 60, server_offset, deadline=deadline)
    wait_wave(waits, rf"SMOKE: disconnected after assertions \[{re.escape(phase)}\]",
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
    try:
        _, _, snapshot, _ = wait_ready(proc, log, True)
        return snapshot
    finally:
        stop(proc, server=True)


def run_concurrency(count, candidate):
    # Separate runner per count, never mixed with the paired overhead trials.
    # Preserve real clients but reduce rendering load on the four-core runner.
    launch_runtime["jvm_args"] = [arg for arg in launch_runtime["jvm_args"]
                                 if not arg.startswith(("-Xms", "-Xmx"))] + ["-Xms384m", "-Xmx1g"]
    shutil.copy2(fixture.fixture_jar, fixture.plugins)
    evidence = {"candidate": candidate, "count": count, "status": "incomplete",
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
    try:
        _, _, snapshot, _ = wait_ready(proc, log, True)
        with journal.phase("client-launch-wave", clients=count, deadline_seconds=240):
            deadline = time.monotonic() + 240
            for index in range(1, count + 1):
                name = f"Perf{index:02d}"
                project = client_project(name)
                options = project / "run/options.txt"
                options.write_text(options.read_text().replace("maxFps:30", "maxFps:10")
                                   .replace("renderDistance:3", "renderDistance:2")
                                   .replace("simulationDistance:5", "simulationDistance:2"))
                clients.append(launch_client(project, name, "640x480x24"))
            waits = [(project.name, client, client_log, 0) for client, client_log, project in clients]
            wait_wave(waits, r"SMOKE: initialized explicit client driver", 240, deadline=deadline)
        for mode in ("ordinary", "expanded"):
            if mode == "expanded":
                with journal.phase("expanded-fixture", extra_tables=EXTRA_TABLES):
                    extra_fixture()
                    offset = log.stat().st_size
                    signal_file(fixture.server / "lootproxy-command.txt", "reload")
                    await_log(proc, log, r"PERF RELOAD (\d+)", 120, offset)
                    snapshot = list(map(int, await_log(proc, log, SNAPSHOT, 120, offset).groups()))
                    await_log(proc, log, r"PERF SNAPSHOT_READY (\d+)", 120, offset)
            phase = f"perf-{mode}-{count}"
            row = {"fixture_sha256": fixture_digest(fixture.pack), "snapshot": snapshot}
            evidence["fixtures"][mode] = row
            save("concurrency.json", evidence)
            start = now()
            row["initial"] = initial_sync(clients, phase, log)
            ready_since = {project.name: time.monotonic() for _, _, project in clients}
            bounds[(mode, "initial")] = (start, max(c["jei_ready_ms"] for c in row["initial"]["clients"]))
            save("concurrency.json", evidence)
            with journal.phase("transfer-wave", wave=mode, clients=count):
                bounds[(mode, "explicit")] = transfers(clients, mode, log, ready_since)
            row["explicit"] = network[mode]
            save("concurrency.json", evidence)
            with journal.phase("disconnect-wave", wave=phase, clients=count):
                disconnect_wave(proc, log, clients, phase)
        stop_groups([(project.name, client) for client, _, project in clients])
        clients.clear()
        stop(proc, server=True)
    finally:
        event.set()
        monitor.join(timeout=3)
        stop_groups([(project.name, client) for client, _, project in clients])
        if proc.poll() is None:
            stop(proc, server=True)
        ticks_path = fixture.server / "performance-ticks.tsv"
        if ticks_path.exists():
            shutil.copy2(ticks_path, OUT / "concurrency-ticks.tsv")
    ticks = read_ticks(OUT / "concurrency-ticks.tsv")
    rss = [list(map(int, line.split("\t"))) for line in rss_path.read_text().splitlines()]
    evidence["peak_heap_bytes"] = max(r[3] for r in ticks)
    evidence["peak_rss_kib"] = max(r[2] for r in rss)
    for mode, row in evidence["fixtures"].items():
        # Include 200ms either side to capture RSS samples even for very short transfers.
        row["windows"] = {wave: window(ticks, rss, bounds[(mode, wave)][0]-200,
                                       bounds[(mode, wave)][1]+200)
                          for wave in ("initial", "explicit")}
        row["window_bounds_ms"] = {wave: list(bounds[(mode, wave)]) for wave in ("initial", "explicit")}
    evidence["status"] = "complete"
    save("concurrency.json", evidence)
    print(json.dumps(evidence), flush=True)


def main():
    global paper, fixture, client_projects, journal, launch_runtime
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, choices=(1, 2, 5, 10))
    args = parser.parse_args()
    reset_owned_directory(OUT, ROOT)
    journal = PhaseEvidence(OUT / "phases.json")
    try:
        with journal.phase("fixture-setup"):
            reset_owned_directory(WORK, ROOT)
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
            "java": output(["java", "-version"]), "gradle": output(["gradle", "--version"]),
            "cpu": output(["lscpu"]), "memory": pathlib.Path("/proc/meminfo").read_text(),
            "runner_image": os.environ.get("ImageVersion", "local"),
            "runner_arch": os.environ.get("RUNNER_ARCH", "local"),
            "java_flags": JAVA_FLAGS, "client_heap": "384m/1g" if args.concurrency else "512m/2g", "concurrency": args.concurrency, "client_launch_mode": "prepared-java", "extra_tables": EXTRA_TABLES,
            "fixture_sha256": digest, "seed": SEED, "trials": TRIALS, "steady_seconds": STEADY_SECONDS,
            "paper_build": 272, "tick_target": 20, "ali": "2.7.0", "aci": "1.7.0", "jei": "31.24.0.132",
            "fabric_loader": "0.19.5", "fabric_api": "0.168.0+26.3", "mezz_config": "0.7.1",
            "jrei_proxy": "26.3.1", "rss_sample_seconds": 0.2}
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
                with journal.phase("trial", trial=label, enabled=enabled):
                    run_trial(template, label, enabled, with_clients=(i == TRIALS - 1 and enabled))
        with journal.phase("report"):
            report()
    finally:
        with journal.phase("final-cleanup"):
            for child in reversed(children):
                if child.poll() is None:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=10)
        # Retain owned client directories for failure diagnostics. The next run
        # validates their ownership before replacing them.


if __name__ == "__main__":
    main()
