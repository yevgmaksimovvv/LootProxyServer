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

from paper_runtime import acquire_paper, launch_paper
from integration_fixture import prepare_fixture, signal_file
from client_runtime import prepare_client

root = pathlib.Path(__file__).resolve().parent.parent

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


def prepare_with_paper_startup(process, log, project):
    """Wait for Paper and prepare the independent client concurrently."""
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=1) as startup:
        ready = startup.submit(wait, process, log,
                               [r"26\.3-272\b", r"Native ALI snapshot ready",
                                r"Enabling JReiProxyServer", r"Done \("], 300)
        try:
            prepare_client(project)
            ready.result()
            if process.poll() is not None:
                raise RuntimeError(f"Paper exited during client preparation: {process.returncode}")
        except BaseException:
            # Wake the readiness waiter promptly; main's process-group cleanup
            # remains responsible for waiting and escalation.
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            raise
    print(f"STARTUP overlap ready seconds={time.monotonic()-started:.3f}", flush=True)


def main():
    procs=[]
    def launch(name,cmd,env=None):
        log=root/(name+".log")
        with log.open("wb") as out:
            proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
        procs.append(proc)
        return proc,log

    def server_command(command, patterns):
        offset = sl.stat().st_size
        signal_file(server / "lootproxy-command.txt", command)
        wait(s, sl, patterns, 120, offset)


    def client_phase(phase, unavailable=False):
        offset = cl.stat().st_size
        signal_file(client / "lootproxy-phase.txt", phase)
        wait(c, cl, [rf"SMOKE: joined isolated Paper \[{phase}\]"], 90, offset)
        if unavailable:
            # JEI restarts on recipe updates. Each registration can block the render
            # thread for three 30-second ALI requests, twice on this connection.
            # Allow both cycles plus startup overhead, but require a real client tick
            # with a completed, empty JEI runtime, not merely a timeout log.
            wait(c, cl, [r"\[ali\] Data not ready. Requesting data from server \(Attempt 1/3\)",
                         r"\[ali\] CRITICAL: Could not fetch data from server after 3 attempts",
                         rf"NATIVE SMOKE PASS: ALI unavailable \[{phase}\]"], 240, offset)
            output = cl.read_bytes()[offset:].decode(errors="replace")
            if re.search(r"\[ali\] (Started receiving data|Adding loot information to JEI)", output):
                raise RuntimeError("Failed rebuild served ALI data to a new connection")
            attempts = re.findall(
                r"\[ali\] (?:Data not ready\. Requesting data from server \(Attempt ([123])/3\)"
                r"|CRITICAL: Could not fetch data from server after 3 attempts)", output)
            cycle = ["1", "2", "3", ""]
            if attempts != cycle * 2:
                raise RuntimeError(f"Expected two complete ALI retry cycles, got: {attempts}")
            print("PASS: two complete ALI retry cycles without data", flush=True)
        else:
            wait(c, cl, [r"\[ali\] Adding loot information to JEI",
                         rf"NATIVE SMOKE PASS: ALI JEI parity fixtures \[{phase}\]"], 120, offset)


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
        server_command("reload", [r"Native ALI snapshot ready"])
        client_phase("reload")
        disconnect("reload")


    scenario = os.environ.get("LOOTPROXY_SMOKE_SCENARIO", "all")
    if scenario not in {"all", "happy-path", "failure-recovery"}:
        raise RuntimeError(f"Unsupported LOOTPROXY_SMOKE_SCENARIO: {scenario}")



    try:
        fixture = prepare_fixture(root, root / "integration/server/run", root / "integration/client/run")
        server, client, pack = fixture.server, fixture.client, fixture.pack
        shutil.copy2(fixture.fixture_jar, fixture.plugins)
        paper = acquire_paper()
        sl = root / "paper-smoke.log"
        s = launch_paper(paper, server, sl, ["-Xms1g", "-Xmx3g"], fixture.agent)
        procs.append(s)
        prepare_with_paper_startup(s, sl, root / "integration/client")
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

        if scenario in {"all", "failure-recovery"}:
            if scenario == "failure-recovery":
                client_phase("initial")
                disconnect("initial")
                reload_zombie_emerald()
            server_command("fail", [r"Native ALI snapshot unavailable",
                                    r"SMOKE FIXTURE: failed rebuild discarded snapshot and pending transfer"])
            client_phase("unavailable", unavailable=True)
            disconnect("unavailable")
            server_command("recover", [r"Native ALI snapshot ready"])
            client_phase("recovery")

        if scenario == "happy-path":
            print("PASS: initial sync, same-snapshot reconnect and successful datapack reload", flush=True)
        elif scenario == "failure-recovery":
            print("PASS: failed rebuild, no stale data, two complete retry cycles and recovery", flush=True)
        else:
            print("PASS: initial sync, same-snapshot reconnect, reload, failed rebuild and recovery", flush=True)
    except BaseException:
        for log in (root/"paper-smoke.log",root/"fabric-smoke.log"):
            if log.exists():
                print(f"--- {log.name} (tail) ---",flush=True)
                print(log.read_text(errors="replace")[-18000:],flush=True)
        raise
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                try: os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError: pass
        for p in procs:
            try: p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try: os.killpg(p.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                p.wait(timeout=10)


if __name__ == "__main__":
    main()
