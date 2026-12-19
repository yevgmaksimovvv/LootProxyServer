"""Resolve the real Loom launch inputs before starting a client in offline Gradle mode."""
import json
import os
from pathlib import Path
import re
import subprocess
import time

# Gradle's --info output can contain the status that is omitted from a plugin
# resolution exception. An unknown plugin without transport evidence is terminal.
TRANSIENT = re.compile(
    r"(?:Could not (?:GET|HEAD) 'https://[^'\n]+'\. Received status code (?:408|429|500|502|503|504) from server"
    r"|Failed to get resource: (?:GET|HEAD)\. \[HTTP (?:HTTP/\S+ )?(?:408|429|500|502|503|504)\b[^\n]*https://)",
    re.I,
)
RESOLUTION = re.compile(r"could not resolve|could not download|could not get resource|plugin .* was not found", re.I)
INTEGRITY = re.compile(r"dependency verification failed|checksum mismatch|signature verification failed", re.I)


# Only these local labels can be copied to performance diagnostics. Do not retain
# repository paths, request parameters, headers, response bodies or exception text.
REPOSITORIES = {"maven.fabricmc.net": "fabric", "maven.architectury.dev": "architectury",
                "maven.blamejared.com": "blamejared", "plugins.gradle.org": "gradle",
                "libraries.minecraft.net": "minecraft", "repo.maven.apache.org": "central",
                "maven.neoforged.net": "neoforged"}
FAILURE_PATTERNS = {
    "integrity": INTEGRITY,
    "dns": re.compile(r"UnknownHostException|Name or service not known", re.I),
    "tls": re.compile(r"SSLHandshakeException|PKIX path building failed", re.I),
    "timeout": re.compile(r"SocketTimeoutException|(?:read|connect(?:ion)?) timed out", re.I),
    **{f"http-{code}": re.compile(rf"Received status code {code} from server|\[HTTP (?:HTTP/\S+ )?{code}\b", re.I)
       for code in (401, 403, 404, 408, 429, 500, 502, 503, 504)},
}


def report_preparation_failure(output, attempt):
    # Gradle can print many pages of stack traces after the transport error.
    # Place the summary after them so the bounded tail still contains it.
    print(f"PREPARE MARKER gradle-attempt-{attempt}", flush=True)
    matches = [label for label, pattern in FAILURE_PATTERNS.items() if pattern.search(output)]
    for label in matches or ["other"]:
        print(f"PREPARE MARKER gradle-failure-{label}", flush=True)
    for host, label in REPOSITORIES.items():
        if re.search(r"(?:Could not (?:GET|HEAD) '|Failed to get resource: (?:GET|HEAD)\. "
                     r"\[HTTP [^\]\r\n]*?: )https://" + re.escape(host) + "/", output, re.I):
            print(f"PREPARE MARKER gradle-repository-{label}", flush=True)


def retry_delay(output, attempt):
    if INTEGRITY.search(output) or not (TRANSIENT.search(output) and RESOLUTION.search(output)):
        return None
    header = re.search(r"Retry-After:\s*(\d+)", output, re.I)
    delay = int(header.group(1)) if header else 15 * (2 ** attempt)
    return delay if 0 <= delay <= 30 else None


def prepare_client(project, username=None, no_daemon=False, benchmark=False):
    task = "exportBenchmarkRuntime" if benchmark else "prepareClientRuntime"
    command = ["gradle", "-p", str(project), task, "--dependency-verification", "strict", "--build-cache",
               "--stacktrace", "--info", "--console=plain"]
    if username:
        command.append("-PbenchmarkUsername=" + username)
    if no_daemon:
        command.append("--no-daemon")
    started = time.monotonic()
    for attempt in range(3):
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=240, check=False)
        except subprocess.TimeoutExpired as error:
            captured = error.stdout or ""
            if isinstance(captured, bytes):
                captured = captured.decode(errors="replace")
            print(f"CLIENT PREPARE {project.name} attempt={attempt+1}/3 timed out\n{captured}", flush=True)
            report_preparation_failure(captured, attempt + 1)
            print("PREPARE MARKER gradle-preparation-timeout", flush=True)
            raise
        print(f"CLIENT PREPARE {project.name} attempt={attempt+1}/3 returncode={result.returncode}\n{result.stdout}", flush=True)
        if result.returncode == 0:
            print(f"CLIENT PREPARE OK seconds={time.monotonic()-started:.3f}", flush=True)
            return
        delay = retry_delay(result.stdout, attempt)
        if attempt == 2 or delay is None:
            report_preparation_failure(result.stdout, attempt + 1)
            raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout)
        print(f"CLIENT PREPARE transient repository response; retry after {delay}s", flush=True)
        time.sleep(delay)

BENCHMARK_USERNAME = "LootProxyBenchmark"


def load_benchmark_runtime(path):
    """Read the launch graph exported from the pinned Loom JavaExec task."""
    value = json.loads(path.read_text(encoding="utf-8"))
    fields = {"java", "jvm_args", "classpath", "main_class", "program_args", "environment"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("Invalid benchmark launch manifest")
    java = value["java"]
    if not isinstance(java, str) or not Path(java).is_absolute() or not Path(java).is_file():
        raise ValueError("Missing Java launcher")
    for field in ("jvm_args", "classpath", "program_args"):
        if not isinstance(value[field], list) or not all(isinstance(item, str) and "\0" not in item
                                                          for item in value[field]):
            raise ValueError("Invalid launch argument list: " + field)
    if not value["classpath"] or any(not Path(item).is_absolute() or not Path(item).exists()
                                     for item in value["classpath"]):
        raise ValueError("Missing prepared client classpath")
    if value["main_class"] != "net.fabricmc.devlaunchinjector.Main":
        raise ValueError("Unexpected Fabric development launcher")
    if not isinstance(value["environment"], dict) or not all(
            isinstance(key, str) and isinstance(item, str) for key, item in value["environment"].items()):
        raise ValueError("Invalid launch environment")
    return value


def benchmark_command(runtime, username, game_dir):
    """Use one immutable launch graph with a different username and game directory per JVM."""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", username) or not game_dir.is_dir():
        raise ValueError("Invalid benchmark client identity or game directory")
    args = list(runtime["program_args"])

    def replace(name, value, expected=None):
        positions = [i for i, arg in enumerate(args) if arg == name]
        if any(arg.startswith(name + "=") for arg in args) or len(positions) > 1:
            raise ValueError("Ambiguous benchmark launch argument: " + name)
        if positions:
            index = positions[0] + 1
            if index >= len(args) or args[index].startswith("--") or (expected is not None and args[index] != expected):
                raise ValueError("Unexpected benchmark launch argument: " + name)
            args[index] = value
        elif expected is not None:
            raise ValueError("Missing benchmark username argument")
        else:
            args.extend((name, value))

    replace("--username", username, BENCHMARK_USERNAME)
    replace("--gameDir", str(game_dir.resolve()))
    jvm_args = list(runtime["jvm_args"])
    native_property = "-Dorg.lwjgl.system.SharedLibraryExtractPath="
    if any(arg == native_property[:-1] or arg.startswith(native_property) for arg in jvm_args):
        raise ValueError("Prepared launcher already overrides the LWJGL native extraction path")
    if any(arg.startswith("-Duser.dir=") for arg in jvm_args):
        raise ValueError("Prepared launcher overrides the game working directory")
    # LWJGL 3.4.3 extracts natives before taking its file lock. Concurrent JVMs
    # must not share the default temporary extraction directory.
    native_dir = game_dir.resolve() / ".lwjgl-natives"
    jvm_args.append(native_property + str(native_dir))
    return [runtime["java"], *jvm_args, "-cp", os.pathsep.join(runtime["classpath"]),
            runtime["main_class"], *args]
