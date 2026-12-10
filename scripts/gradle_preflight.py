"""Retry only rate-limited Gradle dependency resolution before starting a game JVM."""

import re
import subprocess
import time


MAVEN_RATE_LIMIT = re.compile(
    r"Could not (?:GET|HEAD) 'https://repo\.maven\.apache\.org/maven2/[^'\n]+'"
    r"\. Received status code 429 from server"
)


def run_gradle_preflight(command: list[str]) -> None:
    """Run a Gradle dry-run, retrying at most twice on the observed Maven Central 429."""
    for attempt in range(3):
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=120, check=False,
        )
        print(f"Gradle preflight attempt {attempt + 1}/3:\n{result.stdout}", flush=True)
        if result.returncode == 0:
            return
        rate_limited_resolution = (
            MAVEN_RATE_LIMIT.search(result.stdout)
            and ("ArtifactResolveException" in result.stdout
                 or "Could not resolve" in result.stdout
                 or "Could not download" in result.stdout)
        )
        if not rate_limited_resolution or attempt == 2:
            raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout)
        delay = 15 * (2 ** attempt)
        print(f"Maven Central rate limited dependency resolution; retrying in {delay}s.", flush=True)
        time.sleep(delay)
