"""One real Fabric client, isolated Paper and the original ALI/ACI transport."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from benchmark_wave import stop_groups
from client_runtime import BENCHMARK_USERNAME, benchmark_command, load_benchmark_runtime, prepare_client
from integration_fixture import prepare_fixture, signal_file
from paper_runtime import acquire_paper, launch_paper

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ci-diagnostics/transport"
HASH = r"[0-9a-f]{64}"
SNAPSHOT = rf"TRANSPORT [^ ]* SNAPSHOT ({HASH}) chunks=(\d+) generation=(\d+)"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def evaluate(phase, paper, fabric):
    """Correlate the actual publication, wire and ACI observations for one connection."""
    prefix = f"TRANSPORT {phase} "

    def one(pattern, text=paper):
        hits = list(re.finditer(re.escape(prefix) + pattern, text))
        require(len(hits) == 1, f"{phase}: expected one {pattern}, found {len(hits)}")
        return hits[0]

    require("TRANSPORT FAILURE" not in paper + fabric, "Probe failure")
    mode = phase.rsplit("-", 1)[1]
    publications = list(re.finditer(SNAPSHOT, paper))
    first = one(r"ACCEPT 1 elapsedMs=\d+ generation=(\d+) depth=1 retries=(\d+)")
    previous = [p for p in publications if p.start() < first.start()]
    require(previous and previous[-1][3] == first[1], f"{phase}: stale request generation")
    snapshot = previous[-1]
    generation = int(snapshot[3])
    quit_event = one(r"QUIT generation=(\d+) depth=0 retries=\d+")
    require(quit_event.start() > first.start(), "Early quit")
    requests = list(re.finditer(re.escape(prefix) + r"REQUEST (\d+) elapsedMs=(\d+)", fabric))
    require(requests and requests[0][1] == "1", "No original request")
    retry = mode == "channel"
    accepted = len(re.findall(re.escape(prefix) + "ACCEPT ", paper))
    require(accepted == 1 + int(retry), f"{phase}: unexpected accepted requests")
    row = dict(phase=phase, generation=generation, retries=accepted - 1, generation_retries_at_accept=int(first[2]), requests=len(requests),
               chunks=int(snapshot[2]), published_sha256=snapshot[1], depth_at_accept=1)
    if mode == "initial":
        one(r"REPLAY_REJECTED generation=\d+ depth=1 retries=0")
    if mode in ("overlap", "disconnect"):
        one(r"IN_FLIGHT generation=\d+ depth=1")
    if mode in ("gap", "overlap"):
        event = one(rf"EVENT generation={generation} ")
        successor = one(rf"SNAPSHOT ({HASH}) chunks=\d+ generation={generation+1} ")
        require(successor[1] != snapshot[1] and successor.start() < quit_event.start(), "No new publication")
        require(int(quit_event[1]) == generation+1, "Wrong final generation")
        ready = re.search(rf"Native ALI snapshot ready: .*? generation={generation+1} .*?activeTransfers=(\d+)", paper)
        require(ready and first.start() < ready.start() < successor.start(), "Publication out of order")
        row["depth_at_publication"] = int(ready[1])
        if mode == "gap":
            require(one("DEFER ").start() < event.start() < first.start() and ready[1] == "1",
                    "Expected pending request between event and publication")
        else:
            require(first.start() < one("IN_FLIGHT ").start() < event.start(), "Unexpected reload order")
            require(one("START ", fabric).start() < one("TAGS ", fabric).start(), "Reload overtook START")
    else:
        require(int(quit_event[1]) == generation, "Unexpected publication")
    start = one(r"START (\d+) elapsedMs=(\d+)", fabric)
    require(requests[0].start() < start.start() and start[1] == snapshot[2], "Bad frame order or count")
    chunks = list(re.finditer(re.escape(prefix) + r"CHUNK (\d+)\b(?: sha256=(\S+))?", fabric))
    row["received_chunks"] = len(chunks)
    require(0 < len(chunks) <= row["chunks"] and start.start() < chunks[0].start()
            and all(int(chunk[1]) == i for i, chunk in enumerate(chunks, 1)), "Missing or out-of-order chunks")
    complete = len(chunks) == row["chunks"]
    # ACI resolves its promise on the last chunk even when the connection closes before DONE.
    require(len(re.findall(re.escape(prefix) + r"ACI\b", fabric)) == int(complete), "Unexpected ACI count")
    if complete:
        aci = one(r"ACI (\S+)", fabric)
        require(chunks[-1].start() < aci.start() and snapshot[1] == chunks[-1][2] == aci[1],
                f"{phase}: publication, client or ACI digest mismatch")
        row["sha256"] = aci[1]
    if mode == "disconnect":
        require(prefix + "DONE " not in fabric, "Interrupted transfer completed")
        return row
    done = one(rf"DONE ({HASH}) elapsedMs=(\d+)", fabric)
    require(complete and chunks[-1].start() < done.start() and done[1] == snapshot[1], "Invalid DONE")
    row.update(first_attempt_ms=int(done[2]), complete_ms=int(done[2]))
    if retry:
        removed = one("CHANNEL_REMOVED ")
        restored = one(r"CHANNEL_RESTORED generation=\d+ depth=0 retries=0")
        second = one(rf"ACCEPT 2 elapsedMs=(\d+) generation={generation} depth=1 retries={int(first[2]) + 1}\b")
        require(removed.start() < restored.start() < second.start(), "Lost channel was not restored")
        require(len(requests) == 2 and requests[1][1] == "2" and requests[1].start() < start.start(),
                "Expected fresh START after timeout")
        # Netty observes asynchronous writes. Also require the actual upstream timeout
        # between requests, allowing one ACI polling interval of scheduling skew.
        between = fabric[requests[0].end():requests[1].start()]
        require("Timeout while waiting for server data!" in between
                and int(requests[1][2]) >= 29_500 and int(second[1]) >= 10_000, "Premature retry")
        row["first_attempt_ms"] = int(requests[1][2])
    return row


def main():
    import performance
    OUT.mkdir(exist_ok=True, parents=True)
    project = ROOT / "integration/client"
    fixture = prepare_fixture(ROOT, ROOT / "integration/server/run", project / "run")
    shutil.copy2(fixture.fixture_jar, fixture.plugins)
    paper = OUT / "paper.log"
    fabric = OUT / "fabric.log"
    children = {}
    report = []

    def wait(path, token, offset=0, timeout=150):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for name, process in children.items():
                if process.poll() is not None:
                    raise RuntimeError(f"{name} exited with {process.returncode}")
            for log in (paper, fabric):
                if log.exists() and re.search("TRANSPORT FAILURE|SMOKE FIXTURE FAILURE", log.read_text(errors="replace")):
                    raise RuntimeError(f"{log.name}: fixture failure")
            if token in path.read_bytes()[offset:].decode(errors="replace"):
                return
            time.sleep(.2)
        raise TimeoutError(f"{path.name}: missing {token}")

    try:
        prepare_client(project, BENCHMARK_USERNAME, benchmark=True)
        runtime = load_benchmark_runtime(project / "build/benchmark-launch.json")
        fabric.write_bytes(b"")
        children["paper"] = launch_paper(acquire_paper(), fixture.server, paper,
                                         ["-Xms1g", "-Xmx3g", "-Dlootproxy.transport=true"], fixture.agent)
        wait(paper, "TRANSPORT  SNAPSHOT ", timeout=300)
        wait(paper, "Done (")
        env = os.environ.copy()
        env.update(runtime["environment"])
        env.update(SDL_VIDEO_DRIVER="x11", SDL_VIDEO_FORCE_EGL="1", LIBGL_ALWAYS_SOFTWARE="1",
                   GALLIUM_DRIVER="llvmpipe", ALSOFT_DRIVERS="null")
        drivers = sorted(Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
        if drivers:
            env["VK_DRIVER_FILES"] = str(drivers[0])
        command = benchmark_command(runtime, "LootTransport", fixture.client)
        with fabric.open("wb") as stream:
            children["fabric"] = subprocess.Popen(
                ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24 +extension GLX +render -noreset", *command],
                cwd=fixture.client, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        wait(fabric, "SMOKE: initialized explicit client driver", timeout=240)
        def registry_size():
            counts = re.findall(r"Native ALI snapshot ready: .*?registryTables=(\d+)", paper.read_text(errors="replace"))
            require(counts, "Missing published registry count")
            return int(counts[-1])

        ordinary_tables = registry_size()
        command_path = fixture.server / "lootproxy-command.txt"
        zombie = fixture.pack / "data/minecraft/loot_table/entities/zombie.json"
        for profile in ("ordinary", "expanded"):
            if profile == "expanded":
                # Use exactly the 1,536 deterministic performance tables in this disposable process.
                performance.fixture = fixture
                performance.extra_fixture()
                offset = paper.stat().st_size
                signal_file(command_path, "reload")
                wait(paper, " SNAPSHOT ", offset)
                require(registry_size() == ordinary_tables + 1536, "Expanded fixture did not load")
            for mode in ("initial", "overlap", "gap", "channel", "disconnect", "reconnect"):
                phase = f"transport-{profile}-{mode}"
                token = f"TRANSPORT {phase} "
                if mode in ("overlap", "gap"):
                    data = json.loads(zombie.read_text())
                    item = "emerald" if mode == "overlap" else "nether_star"
                    data["pools"][0]["entries"][0]["name"] = "minecraft:" + item
                    zombie.write_text(json.dumps(data))
                signal_file(fixture.server / "transport-phase.txt", phase)
                signal_file(fixture.client / "lootproxy-phase.txt", phase)
                if mode != "disconnect":
                    wait(fabric, token + "DONE ")
                    wait(fabric, token + "ACI ")
                    if mode in ("overlap", "gap"):
                        wait(paper, token + "SNAPSHOT ")
                    if mode == "overlap":
                        wait(fabric, token + "TAGS ")
                    signal_file(command_path, "disconnect")
                wait(paper, token + "QUIT ")
                wait(fabric, token + "LEFT")
                row = evaluate(phase, paper.read_text(errors="replace"), fabric.read_text(errors="replace"))
                row["registry_tables"] = registry_size()
                report.append(row)
                (OUT / "results.json").write_text(json.dumps(report, indent=2) + "\n")
                print("TRANSPORT PASS", json.dumps(row), flush=True)
    finally:
        stop_groups(children)


if __name__ == "__main__":
    main()
