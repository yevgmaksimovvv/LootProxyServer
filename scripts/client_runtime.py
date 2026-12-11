"""Resolve the real Loom launch inputs before starting a client in offline Gradle mode."""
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


def retry_delay(output, attempt):
    if INTEGRITY.search(output) or not (TRANSIENT.search(output) and RESOLUTION.search(output)):
        return None
    header = re.search(r"Retry-After:\s*(\d+)", output, re.I)
    delay = int(header.group(1)) if header else 15 * (2 ** attempt)
    return delay if 0 <= delay <= 30 else None


def prepare_client(project, username=None, no_daemon=False):
    command = ["gradle", "-p", str(project), "prepareClientRuntime", "--dependency-verification", "strict", "--build-cache",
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
            raise
        print(f"CLIENT PREPARE {project.name} attempt={attempt+1}/3 returncode={result.returncode}\n{result.stdout}", flush=True)
        if result.returncode == 0:
            print(f"CLIENT PREPARE OK seconds={time.monotonic()-started:.3f}", flush=True)
            return
        delay = retry_delay(result.stdout, attempt)
        if attempt == 2 or delay is None:
            raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout)
        print(f"CLIENT PREPARE transient repository response; retry after {delay}s", flush=True)
        time.sleep(delay)
