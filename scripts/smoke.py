"""Run an isolated Paper and Fabric/JEI client; assert registry and JEI sync log markers."""
import os
import pathlib
import re
import signal
import subprocess
import time
import urllib.request
import hashlib
import json
import shutil
import sys
import zipfile

native = '--native' in sys.argv

root = pathlib.Path(__file__).resolve().parent.parent
server = root / "server" / "run"
client = root / "client" / "run"
server.mkdir(parents=True, exist_ok=True)
client.mkdir(parents=True, exist_ok=True)
(server / "eula.txt").write_text("eula=true\n")
(server / "server.properties").write_text("online-mode=false\nwhite-list=false\nenforce-whitelist=false\nserver-ip=127.0.0.1\nserver-port=25577\nview-distance=3\nsimulation-distance=3\nspawn-protection=0\nlevel-type=minecraft:flat\ninitial-enabled-packs=vanilla,file/lootproxy-smoke\n")
# Prevent first-launch screens from intercepting the test connection.
(client / "options.txt").write_text("onboardAccessibility:false\nskipMultiplayerWarning:true\nenableVsync:false\nmaxFps:30\nrenderDistance:3\nsimulationDistance:3\n")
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
# Test alongside the recipe proxy used on Paper servers.
plugins = server / "plugins"
plugins.mkdir(exist_ok=True)
req = urllib.request.Request("https://github.com/VanillaChan6571/JReiServerProxy/releases/download/26.3.1/jreiproxyserver-26.3.1.jar",
    headers={"User-Agent":"LootProxyServer-CI/0.1"})
with urllib.request.urlopen(req,timeout=60) as response:
    proxy = response.read()
assert hashlib.sha256(proxy).hexdigest()=="09dfae4087d621c43fbd0e650731b7119f38e202dadd9857a1affd29f15b4361"
(plugins/"jreiproxyserver-26.3.1.jar").write_bytes(proxy)
mods = client / "mods"
mods.mkdir(exist_ok=True)
if native:
    shutil.copy2(root / "native/build/libs/LootProxyNative-0.2.0-dev.jar", plugins)
    for module in ("aci", "ali"):
        candidates = []
        for jar in (root / "upstream" / module / "fabric/build/libs").glob("*.jar"):
            if any(mark in jar.stem for mark in ("-raw", "-sources", "-javadoc")):
                continue
            with zipfile.ZipFile(jar) as z:
                if "fabric.mod.json" not in z.namelist():
                    continue
                metadata = json.loads(z.read("fabric.mod.json"))
                if metadata["id"] == module and any(n.startswith("com/yanny/" + module + "/manager/") for n in z.namelist()):
                    candidates.append(jar)
        if len(candidates) != 1:
            raise RuntimeError(f"Expected one complete {module} Fabric artifact: {candidates}")
        shutil.copy2(candidates[0], mods)
for name, url, expected in [
    ("jei-26.3-fabric-31.24.0.132.jar", "https://cdn.modrinth.com/data/u6dRKJwZ/versions/s5IfQyC6/jei-26.3-fabric-31.24.0.132.jar", "5b23d4d79c29dff1f70bde3d3c71f1adcd9899c7cc5403446ad4af727f17372f3522eb4ee24c475d988a620bd393b8daba32a4d744bcc5522b13be705207f856"),
    ("mezz_config-26.3-fabric-0.7.1.jar", "https://cdn.modrinth.com/data/7tEfOcA7/versions/26GXFp06/mezz_config-26.3-fabric-0.7.1.jar", "3edb3239ece519c6de657d14faa17838afbe37f85cfe1d9b505f5519257794d929d18e54071e993efff26ac68ed98a6b05037db73f2c0d3da8f018733c3ebb6d"),
]:
    req=urllib.request.Request(url,headers={"User-Agent":"LootProxyServer-CI/0.1"})
    with urllib.request.urlopen(req,timeout=60) as response:
        data=response.read()
    assert hashlib.sha512(data).hexdigest()==expected
    (mods/name).write_bytes(data)

procs=[]
def launch(name,cmd,env=None):
    log=root/(name+".log")
    with log.open("wb") as out:
        proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
    procs.append(proc)
    return proc,log
def wait(proc,log,patterns,seconds):
    print(f"Waiting for {log.name}: {patterns}",flush=True)
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        output=log.read_text(errors="replace")
        if all(re.search(p,output) for p in patterns):
            print(f"PASS: {log.name}: {patterns}",flush=True)
            return
        if "SMOKE: disconnected before assertions passed" in output:
            raise RuntimeError(f"{log.name}: disconnected before assertions\n{output[-12000:]}")
        if "Failed to create backend OpenGL" in output and "Failed to create backend Vulkan" in output:
            raise RuntimeError(f"{log.name}: neither graphics backend initialized\n{output[-6000:]}")
        if proc.poll() is not None:
            raise RuntimeError(f"{log.name}: process exited {proc.returncode}\n{output[-6000:]}")
        time.sleep(2)
    raise RuntimeError(f"{log.name}: missing {patterns}\n{output[-6000:]}")
try:
    s,sl=launch("paper-smoke",["gradle","-p","server","runServer","--no-daemon","--console=plain"] + (["-PnativeSmoke"] if native else []))
    wait(s,sl,[r"Native ALI snapshot ready" if native else r"Cached [1-9][0-9]* live loot tables",r"Enabling JReiProxyServer",r"Done \("],300)
    env=os.environ.copy()
    # Minecraft 26.3 uses SDL3. EGL avoids SDL's GLX visual selection on Xvfb.
    # Mesa lavapipe also provides a software Vulkan fallback.
    env.update(SDL_VIDEO_DRIVER="x11", SDL_VIDEO_FORCE_EGL="1",
               LIBGL_ALWAYS_SOFTWARE="1", GALLIUM_DRIVER="llvmpipe", ALSOFT_DRIVERS="null")
    drivers=sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    if drivers:
        env["VK_DRIVER_FILES"]=str(drivers[0])
    c,cl=launch("fabric-smoke",["xvfb-run","-a","-s",
        "-screen 0 1280x720x24 +extension GLX +render -noreset",
        "gradle","-p","client","runClient","-Psmoke","--no-daemon","--console=plain"],env=env)
    wait(c,cl,[r"SMOKE: initialized explicit client driver"],240)
    wait(c,cl,[r"SMOKE: explicitly connecting to"],120)
    wait(c,cl,[r"SMOKE: joined isolated Paper"],90)
    if native:
        wait(c,cl,[r"Adding loot information to JEI",r"NATIVE SMOKE PASS: ALI JEI lookup and decoded 25% chance"],120)
    else:
        wait(c,cl,[r"Received [1-9][0-9]* server entity loot tables",r"Registered [1-9][0-9]* server drop pages in JEI",r"SMOKE PASS: JEI output and usage searches include custom zombie drops and exclude vanilla rotten flesh"],90)
    print("PASS: live Paper datapack override reached the Fabric client and actual JEI recipe lookup",flush=True)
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
