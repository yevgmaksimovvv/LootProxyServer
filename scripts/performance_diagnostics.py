"""Bound the benchmark and retain structured, bounded process observations."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import stat
import time

from client_runtime import FAILURE_PATTERNS, REPOSITORIES


class DeadlineExceeded(BaseException):
    """Interrupt the workload, including waits with their own longer deadline."""


class WorkDeadline:
    def __init__(self, expires):
        self.expires = expires
        self.launching = False
        self.expired = False

    def interrupt(self, *_):
        self.expired = True
        if not self.launching:
            raise DeadlineExceeded("Benchmark wall-clock deadline exceeded")

    @contextmanager
    def armed(self):
        previous = signal.signal(signal.SIGALRM, self.interrupt)
        try:
            remaining = self.expires - time.monotonic()
            if remaining <= 0:
                self.interrupt()
            signal.setitimer(signal.ITIMER_REAL, remaining)
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        if time.monotonic() >= self.expires:
            self.interrupt()

    @contextmanager
    def registering_process(self):
        # Defer interruption between process creation and recording its owned group.
        self.launching = True
        try:
            yield
        finally:
            self.launching = False
        if self.expired:
            self.interrupt()


MARKERS = {
    "paper-startup": r"PERF STARTUP \d+ 26\.3-272\b",
    "paper-listening": r'Done \([\d.]+s\)!',
    "snapshot-ready": r"PERF SNAPSHOT_READY \d+",
    "reload": r"PERF RELOAD \d+",
    "transfer-request": r"PERF REQUEST [A-Za-z0-9_]{1,16} \d+",
    "client-driver-ready": r"SMOKE: initialized explicit client driver",
    "client-connecting": r"SMOKE: explicitly connecting to 127\.0\.0\.1:25577",
    "client-joined": r"SMOKE: joined isolated Paper",
    "client-tick": r"SMOKE: tick \d+",
    "ali-receive-complete": r"Finished receiving data\b",
    "client-data-observed": r"PERF INITIAL DATA [a-z0-9-]+ \d+ \d+ [a-f0-9]{64}",
    "jei-ready": r"PERF INITIAL READY [a-z0-9-]+ \d+",
    "fixture-pass": r"NATIVE SMOKE PASS: ALI JEI parity fixtures",
    "transfer-send": r"PERF SEND \d+ \d+",
    "transfer-complete": r"PERF COMPLETE \d+ \d+ \d+ \d+ [a-f0-9]{64} \d+",
    "upstream-timeout": r"Timeout while waiting for server data",
    "client-disconnected": r"SMOKE: disconnected after assertions",
    "client-early-disconnect": r"SMOKE: disconnected before assertions passed",
    "fixture-failure": r"SMOKE FIXTURE FAILURE",
    "gradle-preparation-timeout": r"CLIENT PREPARE \S+ attempt=[1-3]/3 timed out",
    "client-prepare": r"CLIENT PREPARE \S+ attempt=[1-3]/3",
    "client-prepare-ok": r"CLIENT PREPARE OK seconds=[\d.]+",
    "gradle-build-failed": r"BUILD FAILED in \d+",
    "gradle-dependency-verification-failed": r"dependency verification failed",
    "gradle-download-failed": r"Could not (?:GET|HEAD) ",
    "server-disconnected-clients": r"PERF DISCONNECTED \d+",
    "server-stopping": r"Stopping server\b",
}
# Keep exact preparation labels out of the pattern scanned over all game logs.
PREPARATION_MARKERS = {"PREPARE MARKER gradle-preparation-timeout": "gradle-preparation-timeout"}
for prefix, labels in (("attempt", ("1", "2", "3")), ("failure", (*FAILURE_PATTERNS, "other")),
                       ("repository", REPOSITORIES.values())):
    for label in labels:
        stage = f"gradle-{prefix}-{label}"
        PREPARATION_MARKERS[f"PREPARE MARKER {stage}"] = stage

# Export only locally defined marker names. Child strings can contain credentials,
# paths, headers, arbitrary escape sequences, or executable workflow commands.
MARKER = re.compile("|".join(f"(?P<m{i}>{pattern})" for i, pattern in enumerate(MARKERS.values())))
MARKER_NAMES = tuple(MARKERS)
LOG_CLOCK = re.compile(r"^\[(\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?)\]")


CLIENT_STAGES = frozenset({
    "process-launched", "client-driver-ready", "client-connecting", "client-joined",
    "client-tick", "ali-receive-complete", "client-data-observed", "jei-ready",
    "fixture-pass", "transfer-send", "transfer-complete", "upstream-timeout",
    "client-disconnected", "client-early-disconnect", "fixture-failure",
})
QUEUE_FIELDS = ("timestamp_ms", "tick", "active_transfers")


def tail(path):
    try:
        # Never follow a substituted log symlink or block opening a pipe.
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            status = os.fstat(stream.fileno())
            if not stat.S_ISREG(status.st_mode):
                return "", None
            stream.seek(max(0, status.st_size - 8192))
            data = stream.read(8192)
    except OSError:
        return "", None
    if status.st_size > 8192:
        data = data.partition(b"\n")[2]
    complete = data if data.endswith(b"\n") else data.rpartition(b"\n")[0]
    return complete.decode(errors="replace"), status.st_mtime_ns // 1_000_000


def group_resources(groups, proc=Path("/proc")):
    """Sum current members of each owned group. Linux /proc may be unavailable locally."""
    resources = {}
    if not groups or not proc.is_dir():
        return resources
    page_kib = os.sysconf("SC_PAGE_SIZE") // 1024
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            # comm can contain spaces and parentheses. Fields after the last ')'
            # start with state (3), ppid (4), pgrp (5), through rss (24).
            fields = (entry / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
            group = int(fields[2])
            if group not in groups:
                continue
            rss_kib = int(fields[21]) * page_kib
            cpu_ticks = int(fields[11]) + int(fields[12])
            threads = int(fields[17])
            row = resources.setdefault(group, {"members": 0, "rss_kib": 0, "cpu_ticks": 0, "threads": 0})
            row["members"] += 1
            row["rss_kib"] += rss_kib
            row["cpu_ticks"] += cpu_ticks
            row["threads"] += threads
        except (OSError, ValueError, IndexError):
            # Processes can exit between listing and reading /proc.
            continue
    return resources


def proc_lines(path):
    try:
        return path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        return ()


def memory_pressure(path):
    """Report the ten-second percentage and absolute microseconds of host memory pressure."""
    pressure = {}
    for line in proc_lines(path):
        category, _, fields = line.partition(" ")
        if category not in ("some", "full"):
            continue
        average = re.search(r"(?:^|\s)avg10=([0-9]{1,3}\.[0-9]{2})(?=\s|$)", fields)
        if average and float(average[1]) <= 100:
            pressure[f"{category}_avg10"] = float(average[1])
        total = re.search(r"(?:^|\s)total=([0-9]{1,20})(?=\s|$)", fields)
        if total:
            pressure[f"{category}_total_us"] = int(total[1])
    return pressure


def heartbeat(rows, memory=Path("/proc/meminfo"), *, sampled_ms=None):
    """Compact log fallback if the host disappears before artifact upload."""
    running = [row for row in rows.values() if row["returncode"] is None]
    observations = [row["resources"] for row in running if row["resources"]
                    and (sampled_ms is None or row["resources"].get("sampled_ms") == sampled_ms)]
    result = {"running": len(running), "observed": len(observations),
              "rss_kib": sum(row["rss_kib"] for row in observations) if observations else None,
              "cpu_ticks": sum(row["cpu_ticks"] for row in observations) if observations else None}
    if observations and all("threads" in row for row in observations):
        result["threads"] = sum(row["threads"] for row in observations)

    for line in proc_lines(memory):
        match = re.fullmatch(r"(MemAvailable|SwapFree):\s+([0-9]{1,20}) kB", line)
        if match:
            result[match[1]] = int(match[2])
    pressure = memory_pressure(memory.parent / "pressure/memory")
    if pressure:
        result["memory_psi"] = pressure
    vmstat = {}
    for line in proc_lines(memory.with_name("vmstat")):
        match = re.fullmatch(r"(oom_kill|pswpin|pswpout)\s+([0-9]{1,20})", line)
        if match:
            vmstat[match[1]] = int(match[2])
    if vmstat:
        # Host counters since boot; the swap counters are measured in pages.
        result["vmstat"] = vmstat

    # The latest observed stage is a breadcrumb, not a count of clients
    # satisfying the active wave's condition.
    client_stages = {}
    queue = None
    for row in running:
        if row.get("kind") == "client":
            stage = row.get("last_progress", {}).get("stage")
            if stage in CLIENT_STAGES:
                client_stages[stage] = client_stages.get(stage, 0) + 1
        elif row.get("kind") == "server":
            candidate = row.get("queue", {})
            if (all(type(candidate.get(key)) is int and candidate[key] >= 0 for key in QUEUE_FIELDS)
                    and (queue is None or candidate["timestamp_ms"] > queue["timestamp_ms"])):
                queue = {key: candidate[key] for key in QUEUE_FIELDS}
    if client_stages:
        result["client_stages"] = client_stages
    if queue is not None:
        result["server"] = queue
    return result


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


class Diagnostics:
    def __init__(self, directory, metadata):
        self.directory = directory
        self.metadata = metadata
        self.started = time.monotonic()
        self.processes = {}
        self.progress = {}
        self.last_event = {}
        self.last_resources = {}
        self.sampled_ms = None

    def track(self, process, actor, kind, log, ticks=None):
        self.processes[actor] = (process, kind, log, ticks, time.time_ns() // 1_000_000)

    def snapshot(self):
        processes = self.processes.copy()
        resources = group_resources({process.pid for process, *_ in processes.values()
                                     if process.returncode is None})
        actors = {}
        sampled_ms = time.time_ns() // 1_000_000
        for actor, (process, kind, log, ticks, started_ms) in processes.items():
            output, log_updated_ms = tail(log)
            milestones = self.progress.setdefault(actor, {})
            markers = []
            for line in output.splitlines():
                if kind == "runtime" and line in PREPARATION_MARKERS:
                    stage = PREPARATION_MARKERS[line]
                    event = {"stage": stage, "log_clock": None}
                    markers.append(event)
                    milestones[stage] = event
                    continue
                clock_match = LOG_CLOCK.match(line)
                for match in MARKER.finditer(line):
                    stage = MARKER_NAMES[int(match.lastgroup[1:])]
                    event = {"stage": stage, "log_clock": clock_match[1] if clock_match else None}
                    markers.append(event)
                    milestones[stage] = event
            if markers:
                self.last_event[actor] = markers[-1]
            if process.pid in resources:
                self.last_resources[actor] = {"sampled_ms": sampled_ms, **resources[process.pid]}
            row = {"kind": kind, "started_ms": started_ms, "returncode": process.returncode,
                   "output_tail": markers[-20:], "resources": self.last_resources.get(actor),
                   "milestones": milestones.copy(), "log_updated_ms": log_updated_ms,
                   "last_progress": self.last_event.get(actor, {"stage": "process-launched"})}
            if ticks:
                archive = self.directory / f"{actor}-ticks.tsv"
                tick_tail, archived_ms = tail(archive)
                if archived_ms is None:
                    tick_tail, _ = tail(ticks)
                    # The next trial reuses the live path. Recheck the archive
                    # after the read so a concurrent handoff wins.
                    archived_tail, archived_ms = tail(archive)
                    if archived_ms is not None:
                        tick_tail = archived_tail
                rows = re.findall(r"^(\d+)\t(\d+)\t[\d.eE+-]+\t\d+\t(\d+)$", tick_tail, re.M)
                if rows:
                    timestamp, tick, queue = map(int, rows[-1])
                    row["queue"] = {"timestamp_ms": timestamp, "tick": tick,
                                    "active_transfers": queue}
            actors[actor] = row
        self.sampled_ms = sampled_ms
        return actors

    def sample(self, stop_event):
        # Retain the latest sample even if the runner stops during teardown.
        next_log = self.started
        while not stop_event.wait(3):
            actors = self.snapshot()
            if time.monotonic() >= next_log:
                summary = heartbeat(actors, sampled_ms=self.sampled_ms)
                print("PERF RESOURCES " + json.dumps(summary, separators=(",", ":")), flush=True)
                next_log = time.monotonic() + 12
            write_json(self.directory / "live-progress.json", {
                "schema": 1, **self.metadata, "elapsed_seconds": round(time.monotonic() - self.started, 3),
                "cpu_ticks_per_second": os.sysconf("SC_CLK_TCK"), "processes": actors})
