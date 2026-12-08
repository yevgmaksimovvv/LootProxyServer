"""Isolated paired Paper benchmark. Run after the ordinary smoke test on Linux CI."""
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
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "performance-results"
WORK = ROOT / "performance-work"
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir()
if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir()
os.environ["LOOTPROXY_FIXTURE_ROOT"] = str(WORK / "fixture")
import smoke  # Generates the existing datapack and downloads verified client mods, without launching.

JAVA_FLAGS = ["-Xms1g", "-Xmx3g", "-Dlootproxy.benchmark=true", "-Ddisable.watchdog=true"]
TRIALS = 3
STEADY_SECONDS = 15
EXTRA_TABLES = 1536
SEED = 10
SNAPSHOT = r"Native ALI snapshot ready: (\d+) compressed bytes, (\d+) chunks, (\d+) ms"
children = []
results = []
network = {}
CLIENT_NAMES = tuple(f"Perf{i:02d}" for i in range(1, 11))


def now():
    return time.time_ns() // 1_000_000


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2) + "\n")


def output(cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True, stderr=subprocess.STDOUT, timeout=60)


def download_paper():
    url = "https://fill.papermc.io/v3/projects/paper/versions/26.3/builds/272"
    req = urllib.request.Request(url, headers={"User-Agent": "LootProxyServer-CI (https://github.com/yevgmaksimovvv/LootProxyServer)"})
    with urllib.request.urlopen(req, timeout=60) as response:
        metadata = json.load(response)
    download = metadata["downloads"]["server:default"]
    path = WORK / "paper.jar"
    smoke.download_verified(download["url"], path, "sha256", download["checksums"]["sha256"])
    save("paper-build.json", metadata)
    return path


def extra_fixture(pack=smoke.pack):
    rng = random.Random(SEED)
    directory = pack / "data/lootproxy_perf/loot_table/chests"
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


def await_log(process, log, pattern, seconds=120, offset=0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        data = log.read_bytes()[offset:].decode(errors="replace")
        if "SMOKE FIXTURE FAILURE" in data or "disconnected before assertions passed" in data:
            raise RuntimeError(f"Fixture failed: {log}\n{data[-5000:]}")
        match = re.search(pattern, data)
        if match:
            return match
        if process.poll() is not None:
            raise RuntimeError(f"Process exited {process.returncode}: {log}\n{data[-5000:]}")
        time.sleep(0.1)
    raise RuntimeError(f"Missing {pattern} in {log}\n{data[-5000:]}")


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
    await_log(process, log, r"Done \(", 120)
    snapshot = await_log(process, log, SNAPSHOT, 120) if enabled else None
    # Require at least one post-startup tick recorded by the server.
    ready = int(await_log(process, log, r"PERF SNAPSHOT_READY (\d+)", 120)[1]) if enabled else None
    return int(startup[1]), startup[2], list(map(int, snapshot.groups())) if snapshot else None, ready


def start_server(directory, label, enabled):
    log = OUT / (label + ".log")
    flags = JAVA_FLAGS + (["-javaagent:" + str(smoke.agent)] if enabled else [])
    process_start = now()
    proc = launch(["java", *flags, "-jar", str(paper), "--nogui"], directory, log)
    return proc, log, process_start


def measure_vanilla_snapshot():
    directory = WORK / "vanilla"
    if directory.exists():
        shutil.rmtree(directory)
    shutil.copytree(smoke.server, directory)
    for world_name in ("world", "world_nether", "world_the_end"):
        world = directory / world_name
        if world.exists():
            shutil.rmtree(world)
    properties = directory / "server.properties"
    contents = properties.read_text()
    expected = "initial-enabled-packs=vanilla,file/lootproxy-smoke"
    if expected not in contents:
        raise RuntimeError("Vanilla fixture could not disable the smoke datapack")
    contents = contents.replace(expected, "initial-enabled-packs=vanilla")
    if re.search(r"(?m)^level-seed=", contents):
        contents = re.sub(r"(?m)^level-seed=.*$", "level-seed=10", contents)
    else:
        contents = contents.rstrip() + "\nlevel-seed=10\n"
    properties.write_text(contents)
    shutil.copy2(ROOT / "native/build/smoke-fixture/LootProxySmokeFixture.jar",
                 directory / "plugins")
    proc, log, _ = start_server(directory, "vanilla-snapshot", True)
    try:
        _, version, snapshot, _ = wait_ready(proc, log, True)
        if snapshot is None:
            raise RuntimeError("Vanilla ALI snapshot was not published")
        stop(proc, server=True)
        result = {"paper": version, "compressed_bytes": snapshot[0],
                  "chunks": snapshot[1], "build_ms": snapshot[2],
                  "custom_datapack": False}
        save("snapshot-sizes.json", {"vanilla": result})
        return result
    finally:
        if proc.poll() is None:
            stop(proc, server=True)


def prepare_world():
    # Warm Paper's launcher, create the flat world once, then use an identical on-disk clone.
    directory = smoke.server
    bridge = directory / "plugins" / f"LootProxyNative-{smoke.version}.jar"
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


def client_project(name):
    # Independent game directories and offline usernames; keep software rendering inexpensive.
    source = ROOT / "integration/client"
    target = ROOT / "integration" / ("perf-" + name)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir()
    for entry in ("src", "build.gradle", "settings.gradle"):
        path = source / entry
        if path.is_dir():
            shutil.copytree(path, target / entry)
        else:
            shutil.copy2(path, target / entry)
    shutil.copytree(smoke.client, target / "run")
    options = target / "run" / "options.txt"
    contents = options.read_text()
    contents = re.sub(r"(?m)^maxFps:\d+$", "maxFps:10", contents)
    contents = re.sub(r"(?m)^renderDistance:\d+$", "renderDistance:2", contents)
    contents = re.sub(r"(?m)^simulationDistance:\d+$", "simulationDistance:2", contents)
    options.write_text(contents)
    return target


def client_launch(name):
    project = client_project(name)
    env = os.environ.copy()
    env.update(SDL_VIDEO_DRIVER="x11", SDL_VIDEO_FORCE_EGL="1", LIBGL_ALWAYS_SOFTWARE="1",
               GALLIUM_DRIVER="llvmpipe", ALSOFT_DRIVERS="null")
    drivers = sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    if drivers:
        env["VK_DRIVER_FILES"] = str(drivers[0])
    log = OUT / (name + ".log")
    proc = launch(["xvfb-run", "-a", "-s", "-screen 0 640x480x24 +extension GLX +render -noreset",
                   "gradle", "-p", str(project), "runClient", "-PbenchmarkUsername=" + name,
                   "--no-daemon", "--console=plain"], ROOT, log, env)
    return proc, log, project


def initial_sync_wave(clients, phase, server_log):
    offsets = [log.stat().st_size for _, log, _ in clients]
    server_offset = server_log.stat().st_size
    for _, _, project in clients:
        smoke.signal_file(project / "run/lootproxy-phase.txt", phase)

    measurements = []
    for (proc, log, project), offset in zip(clients, offsets):
        data = await_log(proc, log, rf"PERF INITIAL DATA {phase} (\d+) (\d+) ([0-9a-f]{{64}})", 240, offset)
        ready = await_log(proc, log, rf"PERF INITIAL READY {phase} (\d+)", 240, offset)
        await_log(proc, log, rf"NATIVE SMOKE PASS: ALI JEI parity fixtures \[{re.escape(phase)}\]", 240, offset)
        await_log(proc, log, r"Finished receiving data", 240, offset)
        content = log.read_bytes()[offset:].decode(errors="replace")
        attempts = re.findall(r"Data not ready\. Requesting data from server \(Attempt ([123])/3\)", content)
        timeouts = re.findall(r"Timeout while waiting for server data", content)
        measurements.append({
            "client": project.name.removeprefix("perf-"),
            "data_ms": int(data[1]), "ready_ms": int(ready[1]),
            "bytes": int(data[2]), "sha256": data[3],
            "request_attempts": len(attempts), "timeouts": len(timeouts)
        })

    requests = re.findall(r"PERF REQUEST (\S+) (\d+)",
                          server_log.read_bytes()[server_offset:].decode(errors="replace"))
    first_requests = {}
    for player, timestamp in requests:
        first_requests.setdefault(player, int(timestamp))
    expected = {item["client"] for item in measurements}
    if set(first_requests) != expected:
        raise RuntimeError(f"Missing initial requests in {phase}: {requests}")

    for item in measurements:
        item["request_ms"] = first_requests[item["client"]]
        item["transfer_ms"] = item["data_ms"] - item["request_ms"]
        item["jei_ready_ms"] = item["ready_ms"] - item["request_ms"]
        item["client_registration_ms"] = item["ready_ms"] - item["data_ms"]
        if item["transfer_ms"] < 0 or item["client_registration_ms"] < 0:
            raise RuntimeError(f"Client timestamps are out of order in {phase}: {item}")
    request_times = list(first_requests.values())
    data_times = [item["data_ms"] for item in measurements]
    ready_times = [item["ready_ms"] for item in measurements]
    transfer_times = [item["transfer_ms"] for item in measurements]
    hashes = {item["sha256"] for item in measurements}
    sizes = {item["bytes"] for item in measurements}
    if len(hashes) != 1 or len(sizes) != 1:
        raise RuntimeError(f"Clients received different snapshot data in {phase}")
    result = {
        "concurrent_clients": len(clients),
        "clients": measurements,
        "server_requests": requests,
        "request_spread_ms": max(request_times) - min(request_times),
        "data_completion_spread_ms": max(data_times) - min(data_times),
        "jei_ready_spread_ms": max(ready_times) - min(ready_times),
        "median_transfer_ms": statistics.median(transfer_times),
        "max_transfer_ms": max(transfer_times),
        "median_jei_ready_ms": statistics.median(item["jei_ready_ms"] for item in measurements),
        "retry_count": sum(item["timeouts"] for item in measurements)
    }
    return (min(request_times), now()), result


def disconnect_clients(clients, phase, server_proc, server_dir, server_log):
    server_offset = server_log.stat().st_size
    offsets = [log.stat().st_size for _, log, _ in clients]
    smoke.signal_file(server_dir / "lootproxy-command.txt", "disconnect")
    await_log(server_proc, server_log, r"SMOKE FIXTURE: kicked client", 60, server_offset)
    for (proc, log, _), offset in zip(clients, offsets):
        await_log(proc, log, rf"SMOKE: disconnected after assertions \[{re.escape(phase)}\]", 60, offset)


def synchronize_clients(clients, fixture, server_proc, server_dir, server_log, phases, idle_after=False):
    for count in (1, 2, 5, 10):
        new_clients = []
        for name in CLIENT_NAMES[len(clients):count]:
            client = client_launch(name)
            clients.append(client)
            new_clients.append(client)
        for client, client_log, _ in new_clients:
            await_log(client, client_log, r"SMOKE: initialized explicit client driver", 240)
        phase = f"{fixture}-{count}"
        bounds, measurements = initial_sync_wave(clients[:count], phase, server_log)
        phases[f"{fixture}_sync_{count}"] = bounds
        network[f"{fixture}_clients_{count}"] = measurements
        save("network.json", network)
        if idle_after and count == 10:
            phases["ten_client_idle"] = (now(), now() + STEADY_SECONDS * 1000)
            time.sleep(STEADY_SECONDS)
        disconnect_clients(clients[:count], phase, server_proc, server_dir, server_log)
        time.sleep(2)


def run_trial(template, label, enabled, with_clients=False):
    directory = WORK / "trial"
    if directory.exists():
        shutil.rmtree(directory)
    shutil.copytree(template, directory)
    if enabled:
        shutil.copy2(ROOT / f"native/build/libs/LootProxyNative-{smoke.version}.jar", directory / "plugins")
    proc, log, started = start_server(directory, label, enabled)
    event = threading.Event()
    rss_path = OUT / (label + "-rss.tsv")
    monitor = threading.Thread(target=monitor_rss, args=(proc, rss_path, event), daemon=True)
    monitor.start()
    clients = []
    phases = {}
    expanded_snapshot = None
    fixture_digest = None
    try:
        startup, version, snapshot, ready = wait_ready(proc, log, enabled)
        time.sleep(5)
        phases["steady"] = (now(), now() + STEADY_SECONDS * 1000)
        time.sleep(STEADY_SECONDS)
        offset = log.stat().st_size
        reload_start = now()
        smoke.signal_file(directory / "lootproxy-command.txt", "reload")
        reload_event = int(await_log(proc, log, r"PERF RELOAD (\d+)", 120, offset)[1])
        reloaded = list(map(int, await_log(proc, log, SNAPSHOT, 120, offset).groups())) if enabled else None
        reload_ready = int(await_log(proc, log, r"PERF SNAPSHOT_READY (\d+)", 120, offset)[1]) if enabled else None
        time.sleep(3)
        # Explicit GC after the timed windows, identical for both configurations.
        gc_log = subprocess.check_output(["jcmd", str(proc.pid), "GC.run"], text=True, timeout=30)
        if "Command executed successfully" not in gc_log:
            raise RuntimeError("Unable to measure post-GC heap: " + gc_log)
        gc_start = now()
        time.sleep(2)
        gc_end = now()
        if with_clients:
            # First measure the ordinary integration datapack at every concurrency level.
            synchronize_clients(clients, "ordinary", proc, directory, log, phases)

            # Add the synthetic tables to the live datapack and reload the real server registry.
            fixture_digest = extra_fixture(directory / "world" / "datapacks" / "lootproxy-smoke")
            expanded_reload_start = now()
            expanded_offset = log.stat().st_size
            smoke.signal_file(directory / "lootproxy-command.txt", "reload")
            expanded_snapshot_match = await_log(proc, log, SNAPSHOT, 240, expanded_offset)
            expanded_ready = await_log(proc, log, r"PERF SNAPSHOT_READY (\d+)", 240, expanded_offset)
            expanded_snapshot = list(map(int, expanded_snapshot_match.groups()))
            phases["expanded_fixture_reload"] = (expanded_reload_start, int(expanded_ready[1]))

            # Reuse the same original clients after logout cleared each upstream data receiver.
            synchronize_clients(clients, "expanded", proc, directory, log, phases, idle_after=True)
        for client, _, _ in clients:
            stop(client)
        clients.clear()
        stop(proc, server=True)
    finally:
        event.set()
        monitor.join(timeout=3)
        for client, _, _ in clients:
            if client.poll() is None:
                stop(client)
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
               "snapshot_expanded_bytes_chunks_ms": expanded_snapshot,
               "fixture_sha256": fixture_digest,
               "process_peak_rss_kib": max(r[2] for r in rss),
               "windows": {name: window(ticks, rss, *bounds) for name, bounds in phases.items()}}
    results.append(metrics)
    save("trials.json", results)
    print(json.dumps(metrics), flush=True)
    if with_clients:
        for fixture, expected_snapshot in (("ordinary", reloaded), ("expanded", expanded_snapshot)):
            fixture_hashes = set()
            if expected_snapshot is None:
                raise RuntimeError(f"Missing published {fixture} snapshot")
            for count in (1, 2, 5, 10):
                group = network[f"{fixture}_clients_{count}"]
                phase = metrics["windows"][f"{fixture}_sync_{count}"]
                if phase["max_active_transfers"] < count:
                    raise RuntimeError(f"{fixture}: {count} ALI transfers did not overlap in the server queue")
                hashes = {client["sha256"] for client in group["clients"]}
                if len(hashes) != 1:
                    raise RuntimeError(f"{fixture}: {count} clients received different snapshot hashes")
                fixture_hashes.update(hashes)
                if any(client["bytes"] != expected_snapshot[0] for client in group["clients"]):
                    raise RuntimeError(f"{fixture}: received size differs from published snapshot")
            if len(fixture_hashes) != 1:
                raise RuntimeError(f"{fixture}: synchronization waves received different snapshots")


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
    final = next(r for r in enabled if r["snapshot_expanded_bytes_chunks_ms"] is not None)
    sizes = json.loads((OUT / "snapshot-sizes.json").read_text())
    small = re.search(SNAPSHOT, (ROOT / "paper-smoke.log").read_text())
    if not small:
        raise RuntimeError("Missing ordinary datapack smoke snapshot measurement")
    integration = {"compressed_bytes": int(small[1]), "chunks": int(small[2]), "build_ms": int(small[3])}
    ordinary_snapshot = final["snapshot_startup_bytes_chunks_ms"]
    expanded_snapshot = final["snapshot_expanded_bytes_chunks_ms"]
    sizes["ordinary_integration"] = {
        "compressed_bytes": ordinary_snapshot[0], "chunks": ordinary_snapshot[1],
        "build_ms": ordinary_snapshot[2], "smoke_run": integration
    }
    sizes["expanded_synthetic"] = {
        "compressed_bytes": expanded_snapshot[0], "chunks": expanded_snapshot[1],
        "build_ms": expanded_snapshot[2], "additional_tables": EXTRA_TABLES
    }
    save("snapshot-sizes.json", sizes)
    lines.append("\nSnapshot sizes (compressed bytes; vanilla uses a separate world, expanded is a post-reload variant of the integration world):")
    lines.append(f"\n- Vanilla-only registry: {sizes['vanilla']['compressed_bytes']} bytes, {sizes['vanilla']['chunks']} chunks, {sizes['vanilla']['build_ms']} ms.")
    lines.append(f"\n- Ordinary datapack/integration fixture: {ordinary_snapshot[0]} bytes, {ordinary_snapshot[1]} chunks, {ordinary_snapshot[2]} ms (smoke run: {integration['compressed_bytes']} bytes, {integration['chunks']} chunks).")
    lines.append(f"\n- Expanded synthetic fixture (1,536 additional tables): {expanded_snapshot[0]} bytes, {expanded_snapshot[1]} chunks, {expanded_snapshot[2]} ms.")
    lines.append("\nOriginal ALI/ACI + JEI initial synchronization by fixture and concurrency level:")
    lines.append("\n| Fixture | Clients | Request skew | Median transfer | Max transfer | Data completion spread | Median JEI-ready | Timeouts/retries | Queue peak | TPS | p95 MSPT | Server RSS median |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for fixture in ("ordinary", "expanded"):
        for count in (1, 2, 5, 10):
            group = network[f"{fixture}_clients_{count}"]
            phase = final["windows"][f"{fixture}_sync_{count}"]
            rss = phase["rss_kib"]["median"] if phase["rss_kib"] else None
            rss_text = f"{rss:.0f} KiB" if rss is not None else "n/a"
            lines.append(f"| {fixture} | {count} | {group['request_spread_ms']} ms | {group['median_transfer_ms']} ms | {group['max_transfer_ms']} ms | {group['data_completion_spread_ms']} ms | {group['median_jei_ready_ms']} ms | {group['retry_count']} | {phase['max_active_transfers']} | {phase['observed_tps']:.2f} | {phase['mspt']['p95']:.3f} ms | {rss_text} |")
    ten_window = final["windows"]["ten_client_idle"]
    lines.append(f"\nExpanded-fixture reload window: {final['windows']['expanded_fixture_reload']['mspt']['p95']:.3f} ms p95 MSPT, {final['windows']['expanded_fixture_reload']['observed_tps']:.2f} TPS.")
    lines.append(f"\nTen-client expanded-fixture idle window: TPS {ten_window['observed_tps']:.2f}, median MSPT {ten_window['mspt']['median']:.3f}, p95 MSPT {ten_window['mspt']['p95']:.3f}, median heap {ten_window['heap_used_bytes']['median']:.0f} B, median server RSS {ten_window['rss_kib']['median']:.0f} KiB.")
    delta = statistics.median(r["reload_ready_ms"] for r in enabled) - statistics.median(r["reload_ready_ms"] for r in baseline)
    lines.append(f"\nObserved median reload-to-ready difference: {delta:.0f} ms. Investigate snapshot rebuild on the tick thread if this overhead exceeds the deployment\'s reload budget. Concurrent measurements use original clients on loopback; the 16 MiB boundary is queue-only and does not establish a supported production capacity.")
    lines.append("\nSee docs/performance.md for methodology and limitations.")
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as stream:
            stream.write("\n".join(lines) + "\n")


try:
    paper = download_paper()
    save("environment.json", {"candidate": os.environ.get("LOOTPROXY_CANDIDATE_SHA") or output(["git", "rev-parse", "HEAD"]).strip(),
        "checkout": output(["git", "rev-parse", "HEAD"]).strip(),
        "upstream": output(["git", "-C", "upstream", "rev-parse", "HEAD"]).strip(),
        "java": output(["java", "-version"]), "gradle": output(["gradle", "--version"]),
        "cpu": output(["lscpu"]), "memory": pathlib.Path("/proc/meminfo").read_text(),
        "java_flags": JAVA_FLAGS, "client_heap": "384m/1g", "concurrent_original_clients": len(CLIENT_NAMES),
        "concurrency_levels": [1, 2, 5, 10], "extra_tables": EXTRA_TABLES,
        "fixture_sha256": None, "seed": SEED, "trials": TRIALS, "steady_seconds": STEADY_SECONDS,
        "paper_build": 272, "tick_target": 20, "ali": "2.7.0", "aci": "1.7.0", "jei": "31.24.0.132",
        "fabric_loader": "0.19.5", "fabric_api": "0.168.0+26.3", "mezz_config": "0.7.1",
        "jrei_proxy": "26.3.1", "rss_sample_seconds": 0.2})
    measure_vanilla_snapshot()
    template = prepare_world()
    for i in range(TRIALS):
        # Counterbalance order to reduce systematic warm-cache bias.
        for enabled in ([False, True] if i % 2 == 0 else [True, False]):
            run_trial(template, f"pair-{i+1}-{'enabled' if enabled else 'baseline'}",
                      enabled, with_clients=(i == TRIALS - 1 and enabled))
    final = next(r for r in results if r["snapshot_expanded_bytes_chunks_ms"] is not None)
    environment = json.loads((OUT / "environment.json").read_text())
    environment["fixture_sha256"] = final["fixture_sha256"]
    save("environment.json", environment)
    report()
finally:
    for child in reversed(children):
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=10)
    for name in CLIENT_NAMES:
        directory = ROOT / "integration" / ("perf-" + name)
        if directory.exists():
            shutil.rmtree(directory)

