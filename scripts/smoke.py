"""Run one isolated Paper and Fabric/JEI smoke scenario against prebuilt artifacts."""
import os
import pathlib
import re
import signal
import subprocess
import time
import urllib.request
import hashlib
import json
import ctypes
import shutil

from gradle_preflight import run_gradle_preflight

root = pathlib.Path(__file__).resolve().parent.parent
fixture_root = os.environ.get("LOOTPROXY_FIXTURE_ROOT")
server = pathlib.Path(fixture_root) / "server" if fixture_root else root / "integration" / "server" / "run"
client = pathlib.Path(fixture_root) / "client" if fixture_root else root / "integration" / "client" / "run"
# Both run directories belong exclusively to this integration fixture.
for run in (server, client):
    if run.exists():
        shutil.rmtree(run)
    run.mkdir(parents=True)
version = next(line.split("=", 1)[1] for line in (root / "native/gradle.properties").read_text().splitlines()
               if line.startswith("releaseVersion="))
agent = root / f"native/agent/build/libs/LootProxyAccess-{version}.jar"
fixture_jar = root / "native/build/smoke-fixture/LootProxySmokeFixture.jar"
if not fixture_jar.is_file():
    raise RuntimeError("Missing prebuilt smoke fixture; run gradle -p native build smokeFixtureJar first")
(server / "eula.txt").write_text("eula=true\n")
(server / "server.properties").write_text("online-mode=false\nwhite-list=false\nenforce-whitelist=false\nserver-ip=127.0.0.1\nserver-port=25577\nview-distance=3\nsimulation-distance=3\nspawn-protection=0\nlevel-type=minecraft:flat\ninitial-enabled-packs=vanilla,file/lootproxy-smoke\n")
# Prevent first-launch screens from intercepting the test connection.
(client / "options.txt").write_text("onboardAccessibility:false\nskipMultiplayerWarning:true\nenableVsync:false\nmaxFps:30\nrenderDistance:3\nsimulationDistance:5\n")
# Prove datapack overrides actually reach JEI, not just vanilla tables.
pack = server / "world" / "datapacks" / "lootproxy-smoke"
(pack / "data/minecraft/loot_table/entities").mkdir(parents=True, exist_ok=True)
(pack / "pack.mcmeta").write_text(json.dumps({"pack":{"description":"LootProxy CI fixture","min_format":[121,0],"max_format":[121,0]}}))
(pack / "data/minecraft/loot_table/entities/zombie.json").write_text(json.dumps({
    "type":"minecraft:entity","pools":[
        {"rolls":1,"entries":[{"type":"minecraft:item","name":"minecraft:nether_star","weight":1},{"type":"minecraft:empty","weight":3}]},
        {"rolls":1,"entries":[{"type":"minecraft:loot_table","value":"lootproxy_test:gameplay/zombie_bonus"}]}
    ]
}))
bonus = pack / "data/lootproxy_test/loot_table/gameplay"
bonus.mkdir(parents=True, exist_ok=True)
(bonus / "zombie_bonus.json").write_text(json.dumps({
    "pools":[{"rolls":1,"entries":[{"type":"minecraft:item","name":"minecraft:diamond"}]}]
}))

# Other registry categories use distinct outputs so a client-side vanilla fallback cannot pass.
def write_data(path, data):
    destination = pack / "data" / "minecraft" / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(data))


def single_drop(path, context, item, count=1):
    entry = {"type": "minecraft:item", "name": item}
    if count != 1:
        entry["modifier"] = {"type": "minecraft:set_count", "count": count}
    write_data("loot_table/" + path + ".json", {
        "type": context, "pools": [{"rolls": 1, "entries": [entry]}]
    })


single_drop("blocks/iron_ore", "minecraft:block", "minecraft:amethyst_shard", 3)
single_drop("chests/buried_treasure", "minecraft:chest", "minecraft:echo_shard")
single_drop("gameplay/fishing", "minecraft:fishing", "minecraft:prismarine_shard")
# 26.3 resolves villager trades via the live trade_set / villager_trade registries.
# Replace one existing level-2 farmer offer; leave level 1 and other offers intact.
write_data("villager_trade/farmer/2/emerald_apple.json", {
    "gives": {"id": "minecraft:amethyst_shard", "count": 4},
    "max_uses": 16, "reputation_discount": 0.05,
    "wants": {"id": "minecraft:emerald", "count": 2}, "xp": 5
})

# Test alongside the recipe proxy used on Paper servers.
plugins = server / "plugins"
plugins.mkdir(exist_ok=True)
def download_verified(url, destination, algorithm, expected):
    request = urllib.request.Request(url, headers={"User-Agent": "LootProxyServer-CI"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read()
    if hashlib.new(algorithm, data).hexdigest() != expected:
        raise RuntimeError(f"Checksum mismatch: {destination.name}")
    destination.write_bytes(data)


download_verified(
    "https://github.com/VanillaChan6571/JReiServerProxy/releases/download/26.3.1/jreiproxyserver-26.3.1.jar",
    plugins / "jreiproxyserver-26.3.1.jar",
    "sha256",
    "09dfae4087d621c43fbd0e650731b7119f38e202dadd9857a1affd29f15b4361",
)
mods = client / "mods"
mods.mkdir(exist_ok=True)
shutil.copy2(root / f"native/build/libs/LootProxyNative-{version}.jar", plugins)
for module, name in (("aci", "AdvancedCoreInfo-fabric-26.3-1.7.0.jar"),
                     ("ali", "AdvancedLootInfo-fabric-26.3-2.7.0.jar")):
    shutil.copy2(root / "upstream" / module / "fabric/build/libs" / name, mods)
for name, url, expected in [
    ("jei-26.3-fabric-31.24.0.132.jar", "https://cdn.modrinth.com/data/u6dRKJwZ/versions/s5IfQyC6/jei-26.3-fabric-31.24.0.132.jar", "5b23d4d79c29dff1f70bde3d3c71f1adcd9899c7cc5403446ad4af727f17372f3522eb4ee24c475d988a620bd393b8daba32a4d744bcc5522b13be705207f856"),
    ("mezz_config-26.3-fabric-0.7.1.jar", "https://cdn.modrinth.com/data/7tEfOcA7/versions/26GXFp06/mezz_config-26.3-fabric-0.7.1.jar", "3edb3239ece519c6de657d14faa17838afbe37f85cfe1d9b505f5519257794d929d18e54071e993efff26ac68ed98a6b05037db73f2c0d3da8f018733c3ebb6d"),
]:
    download_verified(url, mods / name, "sha512", expected)

procs=[]
def launch(name,cmd,env=None):
    log=root/(name+".log")
    with log.open("wb") as out:
        proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
    procs.append(proc)
    return proc,log
def wait(proc,log,patterns,seconds,offset=0):
    print(f"Waiting for {log.name}: {patterns}",flush=True)
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        output=log.read_bytes()[offset:].decode(errors="replace")
        if "SMOKE: disconnected before assertions passed" in output or "SMOKE FIXTURE FAILURE" in output:
            raise RuntimeError(f"{log.name}: fixture failure before completion\n{output[-12000:]}")
        if all(re.search(p,output) for p in patterns):
            print(f"PASS: {log.name}: {patterns}",flush=True)
            return
        if "Failed to create backend OpenGL" in output and "Failed to create backend Vulkan" in output:
            raise RuntimeError(f"{log.name}: neither graphics backend initialized\n{output[-6000:]}")
        if proc.poll() is not None:
            raise RuntimeError(f"{log.name}: process exited {proc.returncode}\n{output[-6000:]}")
        time.sleep(2)
    raise RuntimeError(f"{log.name}: missing {patterns}\n{output[-6000:]}")
def signal_file(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(value)
    temporary.replace(path)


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


if __name__ == "__main__":
    try:
        shutil.copy2(fixture_jar, plugins)
        server_command_line = ["gradle", "-p", "integration/server", "runServer",
                               f"-PagentJar={agent}", "--build-cache", "--stacktrace", "--console=plain"]
        # Resolve the plugin classpath before Paper starts. Never retry a running
        # game or a failed JEI/lifecycle assertion.
        run_gradle_preflight([*server_command_line, "--dry-run"])
        s,sl=launch("paper-smoke",server_command_line)
        wait(s,sl,[r"Native ALI snapshot ready",r"Enabling JReiProxyServer",r"Done \("],300)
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
            "gradle","-p","integration/client","runClient","--build-cache","--stacktrace","--console=plain"],env=env)
        wait(c,cl,[r"SMOKE: initialized explicit client driver"],240)

        if scenario in {"all", "happy-path"}:
            client_phase("initial")
            disconnect("initial")
            client_phase("reconnect")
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
