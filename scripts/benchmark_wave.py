"""Observe an entire benchmark wave against one monotonic deadline."""
import json
import os
import signal
import re
import time


class WaveFailure(RuntimeError):
    def __init__(self, elapsed, unfinished):
        self.unfinished = unfinished
        super().__init__(f"Wave failed after {elapsed:.3f}s: " + json.dumps(unfinished))


def wait_wave(waits, pattern, seconds, *, on_complete=None, clock=time.monotonic,
              sleep=time.sleep, deadline=None):
    """Observe and persist all completions strictly before the shared monotonic deadline."""
    pending = {name: (process, log, offset) for name, process, log, offset in waits}
    if not pending or len(pending) != len(waits) or seconds <= 0:
        raise ValueError("Invalid benchmark wave")
    started = clock()
    deadline = started + seconds if deadline is None else min(deadline, started + seconds)
    next_progress = started + 10
    completed = {}
    while pending:
        states = {}
        failed = False
        for name, (process, log, offset) in list(pending.items()):
            with log.open("rb") as stream:
                stream.seek(offset)
                data = stream.read().decode(errors="replace")
            complete_lines = data if data.endswith("\n") else data.rpartition("\n")[0]
            fatal = ("SMOKE FIXTURE FAILURE" in complete_lines
                     or "disconnected before assertions passed" in complete_lines)
            match = re.search(pattern, complete_lines)
            returncode = process.poll()
            late = clock() >= deadline
            if match and not fatal and not late:
                if on_complete is not None:
                    on_complete(name, match, complete_lines)
                late = clock() >= deadline
                if not late:
                    completed[name] = match
                    del pending[name]
                    print(f"WAVE COMPLETE client={name} elapsed={clock()-started:.3f}s", flush=True)
                    continue
            failed |= fatal or returncode is not None or late
            states[name] = {
                "state": "fixture-failure" if fatal else "deadline" if late else "exited" if returncode is not None else "waiting",
                "returncode": returncode,
                "explicit_sends": len(re.findall(r"PERF SEND \d+ \d+", data)),
                "upstream_timeouts": data.count("Timeout while waiting for server data"),
                "log_tail": data[-3000:],
            }
        current = clock()
        if not pending:
            if current >= deadline:
                # A delayed final progress write must not turn a late wave into success.
                raise WaveFailure(current - started, {
                    name: {"state": "deadline-after-observation"} for name in completed})
            return completed
        if failed or current >= deadline:
            raise WaveFailure(current - started, states)
        if current >= next_progress:
            print(f"WAVE WAIT elapsed={current-started:.1f}s remaining={deadline-current:.1f}s "
                  f"pending={','.join(pending)}", flush=True)
            next_progress = current + 10
        sleep(max(0, min(0.1, deadline-clock())))


def stop_groups(processes, term_seconds=15, kill_seconds=10, *, clock=time.monotonic,
                sleep=time.sleep, signal_group=os.killpg):
    """Signal all children together; bound cleanup independently of client count."""
    pending = {name: proc for name, proc in processes if proc.poll() is None}

    def send(sig):
        for proc in pending.values():
            try:
                signal_group(proc.pid, sig)
            except ProcessLookupError:
                pass

    def drain(seconds):
        deadline = clock() + seconds
        while pending:
            for name, proc in list(pending.items()):
                if proc.poll() is not None:
                    del pending[name]
            remaining = deadline - clock()
            if not pending or remaining <= 0:
                return
            sleep(min(0.1, remaining))

    send(signal.SIGTERM)
    drain(term_seconds)
    if pending:
        escalated = list(pending)
        send(signal.SIGKILL)
        drain(kill_seconds)
        raise RuntimeError(f"Unclean client shutdown: {escalated}; still active: {list(pending)}")
