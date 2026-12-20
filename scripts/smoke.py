"""Run one isolated Paper and Fabric/JEI smoke scenario against prebuilt artifacts."""
import os
import pathlib
import re
import signal
import subprocess
import time
import json
import ctypes
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from benchmark_wave import stop_groups
from paper_runtime import acquire_paper, launch_paper
from integration_fixture import prepare_fixture, signal_file
from client_runtime import prepare_client
from ci_artifact import PINNED_UPSTREAM_REVISION
from runtime_inputs import digest_file

root = pathlib.Path(__file__).resolve().parent.parent
REQUEST = r"\[ali\] Data not ready\. Requesting data from server \(Attempt ([123])/3\)"
EXHAUSTED = r"\[ali\] CRITICAL: Could not fetch data from server after 3 attempts"
START = r"\[ali\] Started receiving data"
FINISH = r"\[ali\] Finished receiving data"
INDEX = r"\[ali\] Adding loot information to JEI"
JREI_WARNING = r"\[JReiProxyServer\] (Failed to encode REI display [^\r\n]+)"
LINKAGE_ERROR = r"\b(?:NoSuchFieldError|NoSuchMethodError|LinkageError|IllegalAccessError)\b"


def unavailable_sessions(profile):
    # JRei triggers a second recipe registration on one connection.
    # Minimal Paper needs a second login to exercise the same two cycles.
    if profile == "minimal":
        return (("unavailable", 1), ("unavailable-reconnect", 1))
    if profile == "jrei":
        return (("unavailable", 2),)
    raise ValueError(f"Unknown profile: {profile}")


def verify_retry_cycles(output):
    if re.search(rf"{START}|{FINISH}|{INDEX}", output):
        raise RuntimeError("Failed rebuild served ALI data to a new connection")
    attempts = re.findall(rf"{REQUEST}|{EXHAUSTED}", output)
    if attempts != ["1", "2", "3", ""] * 2:
        raise RuntimeError(f"Expected two complete ALI retry cycles, got: {attempts}")


@contextmanager
def smoke_process_groups(processes, failure_logs=()):
    primary_error = None
    try:
        yield
    except BaseException as error:
        primary_error = error
        for log in failure_logs:
            try:
                tail = log.read_text(errors="replace")[-18000:]
                print(f"--- {log.name} (tail) ---\n{tail}", flush=True)
            except FileNotFoundError:
                pass
            except OSError as log_error:
                error.add_note(f"Could not print {log.name}: {log_error}")
        raise
    finally:
        try:
            stop_groups(reversed(processes.items()))
        except Exception as cleanup_error:
            if primary_error is None:
                raise
            primary_error.add_note(f"Smoke cleanup failed: {cleanup_error}")


def jrei_warning_control(paper, warnings):
    if not warnings:
        print("PASS: no JRei REI display warnings to reproduce", flush=True)
        return
    fixture = prepare_fixture(root, root / "integration/server/jrei-control",
                              root / "integration/client/jrei-control", bridge=False)
    log = root / "paper-jrei-control.log"
    processes = {}
    with smoke_process_groups(processes):
        process = launch_paper(paper, fixture.server, log, ["-Xms1g", "-Xmx3g"])
        processes["paper-jrei-control"] = process
        wait(process, log, [r"26\.3-272\b", r"Enabling JReiProxyServer v26\.3\.1\b", r"Done \("], 300)
        output = log.read_text(errors="replace")
        if "[LootProxyNative]" in output:
            raise RuntimeError("JRei control loaded the bridge")
        reproduced = set(re.findall(JREI_WARNING, output))
        missing = warnings - reproduced
        if missing:
            raise RuntimeError(f"JRei-only startup did not reproduce display warnings: {sorted(missing)}")
        print(f"PASS: JRei-only startup reproduced all {len(warnings)} distinct REI display warnings", flush=True)

def require_jei_preview(game):
    image = game / "screenshots" / "lootproxy-zombie.png"
    if not image.is_file() or image.is_symlink() or image.stat().st_size > 8 * 1024 * 1024:
        raise RuntimeError("Missing or oversized JEI screenshot")
    data = image.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB`\x82"):
        raise RuntimeError("Incomplete JEI screenshot")


def wait(proc,log,patterns,seconds,offset=0):
    print(f"Waiting for {log.name}: {patterns}",flush=True)
    started=time.monotonic()
    deadline=started+seconds
    while time.monotonic()<deadline:
        output=log.read_bytes()[offset:].decode(errors="replace")
        if "SMOKE: disconnected before assertions passed" in output or "SMOKE FIXTURE FAILURE" in output:
            raise RuntimeError(f"{log.name}: fixture failure before completion\n{output[-12000:]}")
        if all(re.search(p,output) for p in patterns):
            print(f"PASS: {log.name}: {patterns} elapsed={time.monotonic()-started:.3f}s",flush=True)
            return
        if "Failed to create backend OpenGL" in output and "Failed to create backend Vulkan" in output:
            raise RuntimeError(f"{log.name}: neither graphics backend initialized\n{output[-6000:]}")
        if proc.poll() is not None:
            raise RuntimeError(f"{log.name}: process exited {proc.returncode}\n{output[-6000:]}")
        time.sleep(0.25)
    raise RuntimeError(f"{log.name}: missing {patterns}\n{output[-6000:]}")


def ready_snapshot(generation, overrides=0):
    return (rf"Native ALI snapshot ready: .*state=complete generation={generation}\b.*"
            rf"supplements=17 overrides={overrides} knownSkips=0\b")


def prepare_with_paper_startup(process, log, project, *, jrei=True):
    """Wait for Paper and prepare the independent client concurrently."""
    started = time.monotonic()
    patterns = [r"26\.3-272\b", ready_snapshot(1), r"Done \("]
    if jrei:
        patterns.append(r"Enabling JReiProxyServer v26\.3\.1\b")
    with ThreadPoolExecutor(max_workers=1) as startup:
        ready = startup.submit(wait, process, log, patterns, 300)
        try:
            prepare_client(project)
            ready.result()
            if process.poll() is not None:
                raise RuntimeError(f"Paper exited during client preparation: {process.returncode}")
            if not jrei and "[JReiProxyServer]" in log.read_text(errors="replace"):
                raise RuntimeError("Minimal Paper profile loaded JReiProxyServer")
        except BaseException as error:
            # Wake the readiness waiter promptly; main's process-group cleanup
            # remains responsible for waiting and escalation.
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError as signal_error:
                    error.add_note(f"Could not interrupt Paper startup: {signal_error}")
            raise
    print(f"STARTUP overlap ready seconds={time.monotonic()-started:.3f}", flush=True)


def main():
    processes = {}
    def launch(name,cmd,env=None):
        log=root/(name+".log")
        with log.open("wb") as out:
            proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
            processes[name] = proc
        return proc,log

    def server_command(command, patterns):
        offset = sl.stat().st_size
        signal_file(server / "lootproxy-command.txt", command)
        wait(s, sl, patterns, 120, offset)


    def client_phase(phase, cycles=0):
        print(f"BEGIN {profile}/{scenario}/{phase}", flush=True)
        offset = cl.stat().st_size
        server_offset = sl.stat().st_size
        signal_file(client / "lootproxy-phase.txt", phase)
        wait(c, cl, [rf"SMOKE: joined isolated Paper \[{phase}\]"], 90, offset)
        fresh = rf"SMOKE: fresh JEI runtime \d+ \[{phase}\]"
        if cycles:
            # Require a fresh, empty JEI runtime after the final exhausted attempt.
            exhausted = (EXHAUSTED + ".*") * cycles
            wait(c, cl, [rf"(?s){exhausted}{fresh}",
                         rf"NATIVE SMOKE PASS: ALI unavailable \[{phase}\]"], 240, offset)
        else:
            wait(c, cl, [rf"(?s){REQUEST}.*{START}.*{FINISH}", INDEX, fresh,
                         rf"NATIVE SMOKE PASS: ALI JEI parity fixtures \[{phase}\]"], 120, offset)
        for log, start in ((cl, offset), (sl, server_offset)):
            if re.search(LINKAGE_ERROR, log.read_bytes()[start:].decode(errors="replace")):
                raise RuntimeError(f"{log.name}: linkage failure in {phase}")
        result = f"{cycles} exhausted ALI cycle(s) and empty JEI" if cycles else "fresh ALI request and JEI assertions"
        print(f"PASS {profile}/{scenario}/{phase}: {result}", flush=True)


    def disconnect(phase):
        offset = cl.stat().st_size
        server_command("disconnect", [r"SMOKE FIXTURE: kicked client"])
        wait(c, cl, [rf"SMOKE: disconnected after assertions \[{phase}\]"], 60, offset)


    def reload_zombie_emerald():
        # Preserve every other fixture while changing the weighted zombie drop.
        zombie_path = pack / "data/minecraft/loot_table/entities/zombie.json"
        zombie = json.loads(zombie_path.read_text())
        zombie["pools"][0]["entries"][0]["name"] = "minecraft:emerald"
        zombie_path.write_text(json.dumps(zombie))
        server_command("reload", [ready_snapshot(2)])
        client_phase("reload")
        disconnect("reload")

    def check_supplement_override():
        wither = pack / "data/minecraft/fake_loot/entities/wither.json"
        wither.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / "integration/fixtures/wither-override.json", wither)
        server_command("reload", [ready_snapshot(3, overrides=1)])
        client_phase("supplement-override")
        disconnect("supplement-override")
        wither.unlink()
        server_command("reload", [ready_snapshot(4)])
        client_phase("supplement-removed")
        disconnect("supplement-removed")

        # Change the active supplement twice in succession without a client
        # between reloads. Require the exact final stream and another fresh JEI index.
        server_command("remember-frames", ["SMOKE FIXTURE: remembered frames"])
        shutil.copy2(root / "integration/fixtures/wither-override.json", wither)
        server_command("reload", [ready_snapshot(5, overrides=1)])
        server_command("changed-frames", ["SMOKE FIXTURE: different frames"])
        wither.unlink()
        server_command("reload", [ready_snapshot(6)])
        server_command("compare-frames", ["SMOKE FIXTURE: identical frames"])
        client_phase("burst-removed")
        disconnect("burst-removed")


    scenario = os.environ.get("LOOTPROXY_SMOKE_SCENARIO", "all")
    if scenario not in {"all", "happy-path", "failure-recovery"}:
        raise RuntimeError(f"Unsupported LOOTPROXY_SMOKE_SCENARIO: {scenario}")

    profile = os.environ.get("LOOTPROXY_SMOKE_PROFILE", "jrei")
    if profile not in {"minimal", "jrei"}:
        raise RuntimeError(f"Unsupported LOOTPROXY_SMOKE_PROFILE: {profile}")
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    print(f"RUN profile={profile} scenario={scenario} candidate={candidate} upstream={PINNED_UPSTREAM_REVISION}",
          flush=True)
    with smoke_process_groups(processes, (root / "paper-smoke.log", root / "fabric-smoke.log")):
        fixture = prepare_fixture(root, root / "integration/server/run", root / "integration/client/run",
                                  jrei=profile == "jrei")
        server, client, pack = fixture.server, fixture.client, fixture.pack
        with (client / "options.txt").open("a") as options:
            options.write("lang:en_us\n")
            if scenario in {"all", "happy-path"}:
                options.write("tutorialStep:none\n")
        (client / "lootproxy-smoke-fixtures").touch()
        shutil.copy2(root / "integration/fixtures/enchanted-treasure.json",
                     pack / "data/minecraft/loot_table/chests/buried_treasure.json")
        shutil.copy2(fixture.fixture_jar, fixture.plugins)
        for jar in sorted((client / "mods").glob("*.jar")):
            print(f"CLIENT {jar.name} sha256={digest_file(jar)}", flush=True)
        paper = acquire_paper()
        sl = root / "paper-smoke.log"
        s = launch_paper(paper, server, sl, ["-Xms1g", "-Xmx3g"], fixture.agent)
        processes["paper-smoke"] = s
        prepare_with_paper_startup(s, sl, root / "integration/client", jrei=profile == "jrei")
        env=os.environ.copy()
        # Minecraft 26.3 uses SDL3. EGL avoids SDL's GLX visual selection on Xvfb.
        # Mesa lavapipe also provides a software Vulkan fallback.
        env.update(SDL_VIDEO_DRIVER="x11", SDL_VIDEO_FORCE_EGL="1",
                   LIBGL_ALWAYS_SOFTWARE="1", GALLIUM_DRIVER="llvmpipe", ALSOFT_DRIVERS="null")
        try:
            ctypes.CDLL("libEGL.so.1")
            ctypes.CDLL("libEGL_mesa.so.0")
        except OSError as error:
            raise RuntimeError(
                "The real client smoke test requires the EGL loader and Mesa EGL implementation"
            ) from error
        drivers=sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
        if not drivers:
            raise RuntimeError(
                "The real client smoke test requires mesa-vulkan-drivers (Lavapipe ICD)"
            )
        env["VK_DRIVER_FILES"]=str(drivers[0])
        c,cl=launch("fabric-smoke",["xvfb-run","-a","-s",
            "-screen 0 1280x720x24 +extension GLX +render -noreset",
            "gradle","-p","integration/client","runClient","--offline","--dependency-verification","strict","--build-cache","--stacktrace","--console=plain"],env=env)
        wait(c,cl,[r"SMOKE: initialized explicit client driver"],240)

        if scenario in {"all", "happy-path"}:
            client_phase("initial")
            disconnect("initial")
            (client / "capture-jei-preview").touch()
            client_phase("reconnect")
            wait(c, cl, [r"SMOKE: JEI preview capture finished"], 45)
            require_jei_preview(client)
            disconnect("reconnect")

            reload_zombie_emerald()
            check_supplement_override()

        if scenario in {"all", "failure-recovery"}:
            if scenario == "failure-recovery":
                client_phase("initial")
                disconnect("initial")
                reload_zombie_emerald()
            failed_generation = 7 if scenario == "all" else 3
            server_command("fail", [rf"Native ALI snapshot unavailable state=unavailable generation={failed_generation}\b"
                                    r".*bytes=0\b.*activeTransfers=0 retries=0\b",
                                    r"SMOKE FIXTURE: failed rebuild discarded snapshot and pending transfer"])
            failed_offset = cl.stat().st_size
            for phase, cycles in unavailable_sessions(profile):
                client_phase(phase, cycles)
                disconnect(phase)
            verify_retry_cycles(cl.read_bytes()[failed_offset:].decode(errors="replace"))
            server_command("recover", [ready_snapshot(failed_generation + 1)])
            client_phase("recovery")
            disconnect("recovery")
            server_command("fail-ready-log", [
                r"SMOKE FIXTURE: ready log failure preserved snapshot, generation and transfer"
            ])

        for log in (sl, cl):
            if re.search(LINKAGE_ERROR, log.read_text(errors="replace")):
                raise RuntimeError(f"{log.name}: linkage failure")
    if profile == "jrei":
        jrei_warning_control(paper, set(re.findall(JREI_WARNING, sl.read_text(errors="replace"))))
    print(f"PASS {profile}/{scenario}", flush=True)


if __name__ == "__main__":
    main()
