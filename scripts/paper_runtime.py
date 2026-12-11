"""Acquire and launch the exact Paper build used by integration and performance."""
import pathlib
import re
import subprocess

from runtime_inputs import load_dependencies, verify_file, download_verified as acquire_download

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_PAPER = ROOT / ".ci-runtime" / "paper-26.3-272.jar"


def load_pin():
    pin = load_dependencies()["paper"]
    if (pin["minecraft"], pin["build"]) != ("26.3", 272):
        raise RuntimeError("Unexpected Paper build identity")
    if not re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]):
        raise RuntimeError("Invalid Paper SHA-256 pin")
    expected_url = (
        f"https://fill-data.papermc.io/v1/objects/{pin['sha256']}/"
        f"paper-{pin['minecraft']}-{pin['build']}.jar"
    )
    if pin["url"] != expected_url:
        raise RuntimeError("Unexpected Paper distribution URL")
    return pin


def verify_jar(path, expected):
    verify_file(path, "sha256", expected)


def download_verified(url, destination, expected):
    acquire_download({"url": url, "algorithm": "sha256", "digest": expected}, destination)


def acquire_paper(destination=DEFAULT_PAPER):
    pin = load_pin()
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        verify_jar(destination, pin["sha256"])
    else:
        download_verified(pin["url"], destination, pin["sha256"])
        verify_jar(destination, pin["sha256"])
    print(f"Verified Paper {pin['minecraft']} build {pin['build']} SHA-256 {pin['sha256']}", flush=True)
    return destination


def server_command(paper, flags, agent=None):
    if not paper.is_file() or paper.is_symlink():
        raise RuntimeError(f"Missing or invalid Paper JAR: {paper}")
    command = ["java", *flags]
    if agent is not None:
        if not agent.is_file() or agent.is_symlink():
            raise RuntimeError(f"Missing or invalid Java agent: {agent}")
        command.append("-javaagent:" + str(agent.absolute()))
    return [*command, "-jar", str(paper.absolute()), "--nogui"]


def launch_paper(paper, directory, log, flags, agent=None):
    if not directory.is_dir():
        raise RuntimeError(f"Missing Paper working directory: {directory}")
    with log.open("wb") as stream:
        return subprocess.Popen(server_command(paper, flags, agent), cwd=directory,
                                stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
                                start_new_session=True)
