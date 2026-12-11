"""Resolve the real Loom launch inputs before starting a client in offline Gradle mode."""
import re
import subprocess
import time

TRANSIENT = re.compile(r"Could not (?:GET|HEAD) 'https://[^'\n]+'\. Received status code (?:429|50[0234]) from server")


def prepare_client(project, username=None, no_daemon=False):
    command = ["gradle", "-p", str(project), "prepareClientRuntime", "--build-cache",
               "--stacktrace", "--console=plain"]
    if username:
        command.append("-PbenchmarkUsername=" + username)
    if no_daemon:
        command.append("--no-daemon")
    started = time.monotonic()
    for attempt in range(3):
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=240, check=False)
        print(f"CLIENT PREPARE {project.name} attempt={attempt+1}/3 returncode={result.returncode}\n{result.stdout}", flush=True)
        if result.returncode == 0:
            print(f"CLIENT PREPARE OK seconds={time.monotonic()-started:.3f}", flush=True)
            return
        if attempt == 2 or not (TRANSIENT.search(result.stdout) and
                ("Could not resolve" in result.stdout or "Could not download" in result.stdout)):
            raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout)
        delay = 15 * (2 ** attempt)
        print(f"CLIENT PREPARE transient repository response; retry after {delay}s", flush=True)
        time.sleep(delay)
