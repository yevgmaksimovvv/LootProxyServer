#!/usr/bin/env python3
"""Prepare, cache and install the graphics runtime required by the real JEI smoke test."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import json
import os
import pathlib
import shlex
import subprocess
import sys
import time
from urllib.parse import urlsplit


PACKAGES = (
    "xvfb",
    "xauth",
    "libgl1-mesa-dri",
    "libglx-mesa0",
    "libegl1",
    "libegl-mesa0",
    "mesa-vulkan-drivers",
)
UBUNTU_SOURCES = pathlib.Path("/etc/apt/sources.list.d/ubuntu.sources")


def parse_deb822_fields(lines: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    current: str | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            if current is not None:
                fields[current] += " " + line.strip()
            continue
        key, separator, value = line.partition(":")
        if separator:
            current = key.casefold()
            fields[current] = value.strip()
        else:
            current = None
    return fields


def is_ubuntu_uri(uri: str) -> bool:
    if uri == "mirror+file:/etc/apt/apt-mirrors.txt":
        return True
    parsed = urlsplit(uri)
    host = parsed.hostname or ""
    return host == "ubuntu.com" or host.endswith(".ubuntu.com")


def select_ubuntu_update_sources(source_text: str, codename: str, architecture: str) -> tuple[str, list[str]]:
    """Keep only enabled Ubuntu update/security pockets from a Deb822 source file."""
    wanted = {f"{codename}-updates", f"{codename}-security"}
    selected_blocks: list[str] = []
    selected_suites: list[str] = []

    for block in source_text.strip().split("\n\n"):
        lines = block.splitlines()
        fields = parse_deb822_fields(lines)
        if fields.get("enabled", "yes").casefold() in {"no", "false", "0"}:
            continue
        if "deb" not in fields.get("types", "").split():
            continue

        uris = fields.get("uris", "").split()
        if not uris or not all(is_ubuntu_uri(uri) for uri in uris):
            continue

        suites = [suite for suite in fields.get("suites", "").split() if suite in wanted]
        if not suites:
            continue

        rewritten: list[str] = []
        replacing_field = False
        architecture_written = False
        types_position: int | None = None
        for line in lines:
            if line.lstrip().startswith("#"):
                rewritten.append(line)
                continue
            if line and not line[0].isspace():
                replacing_field = False
                key, separator, value = line.partition(":")
                if separator and key.casefold() == "suites":
                    rewritten.append(f"{key}: {' '.join(suites)}")
                    replacing_field = True
                    continue
                if separator and key.casefold() == "types":
                    types_position = len(rewritten)
                    rewritten.append(f"{key}: deb")
                    replacing_field = True
                    continue
                if separator and key.casefold() == "architectures":
                    rewritten.append(f"{key}: {architecture}")
                    architecture_written = True
                    replacing_field = True
                    continue
            elif line and line[0].isspace() and replacing_field:
                continue
            rewritten.append(line)

        if not architecture_written:
            insert_at = (types_position + 1) if types_position is not None else 0
            rewritten.insert(insert_at, f"Architectures: {architecture}")
        selected_blocks.append("\n".join(rewritten))
        selected_suites.extend(suites)

    if not selected_blocks:
        raise ValueError("no enabled Ubuntu update/security pockets were found in ubuntu.sources")

    return "\n\n".join(selected_blocks) + "\n", list(dict.fromkeys(selected_suites))


def parse_apt_download_plan(output: str) -> list[str]:
    """Return canonical apt-get --print-uris records for .deb archives only."""
    plan: list[str] = []
    for line in output.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) >= 3 and fields[1].endswith(".deb"):
            # Exclude the selected mirror URI: package filename, size and digest
            # identify the archive and keep cache keys stable across runner regions.
            plan.append(" ".join(fields[1:]))
    return sorted(plan)


def package_cache_key(plan: list[str], codename: str, architecture: str) -> str:
    material = "\n".join([codename, architecture, *sorted(plan)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def elapsed_ms(started_ns: int) -> int:
    return (time.perf_counter_ns() - started_ns) // 1_000_000


def log_timing(name: str, started_ns: int) -> None:
    print(f"HEADLESS_GRAPHICS_TIMING {name}_ms={elapsed_ms(started_ns)}", flush=True)


def run_command(name: str, command: list[str], *, capture_output: bool = False) -> subprocess.CompletedProcess[str]:
    started = time.perf_counter_ns()
    try:
        return subprocess.run(
            command,
            check=True,
            text=True,
            capture_output=capture_output,
        )
    finally:
        log_timing(name, started)


def read_os_codename() -> str:
    for line in pathlib.Path("/etc/os-release").read_text().splitlines():
        if line.startswith("VERSION_CODENAME="):
            return line.partition("=")[2].strip().strip('"')
    raise RuntimeError("VERSION_CODENAME is missing from /etc/os-release")


def missing_packages() -> list[str]:
    missing: list[str] = []
    for package in PACKAGES:
        result = subprocess.run(
            ["dpkg-query", "-W", "-f=${Status}", package],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0 or result.stdout.strip() != "install ok installed":
            missing.append(package)
    return missing


def output_to_github(**values: str) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as output:
        for key, value in values.items():
            output.write(f"{key}={value}\n")


def apt_cache_directory() -> pathlib.Path:
    configured = os.environ.get("LOOTPROXY_APT_CACHE_DIR")
    if configured:
        path = pathlib.Path(configured)
    else:
        path = pathlib.Path("/tmp/lootproxy-apt-archives")
    path.mkdir(parents=True, exist_ok=True)
    (path / "partial").mkdir(exist_ok=True)
    path.chmod(0o777)
    (path / "partial").chmod(0o777)
    return path


def log_apt_source_layout() -> None:
    print("=== APT source layout ===", flush=True)
    subprocess.run(
        ["apt-config", "shell", "SOURCE_LIST", "Dir::Etc::sourcelist/f",
         "SOURCE_PARTS", "Dir::Etc::sourceparts/d"],
        check=False,
    )
    paths = [pathlib.Path("/etc/apt/sources.list"),
             *sorted(pathlib.Path("/etc/apt/sources.list.d").glob("*.list")),
             *sorted(pathlib.Path("/etc/apt/sources.list.d").glob("*.sources"))]
    for path in paths:
        if path.is_file():
            print(f"{path}: {path.stat().st_size} bytes", flush=True)


def diagnostics(target_sources: pathlib.Path | None = None) -> None:
    print("=== APT package policy ===", flush=True)
    subprocess.run(["apt-cache", "policy", *PACKAGES], check=False)
    print("=== Installed package status ===", flush=True)
    subprocess.run(
        ["dpkg-query", "-W", "-f=${binary:Package} ${Version} ${Status}\n", *PACKAGES],
        check=False,
    )
    log_apt_source_layout()
    print("=== Ubuntu source configuration ===", flush=True)
    if UBUNTU_SOURCES.is_file():
        try:
            print(UBUNTU_SOURCES.read_text(), flush=True)
        except OSError as error:
            print(f"Cannot read {UBUNTU_SOURCES}: {error}", flush=True)
    else:
        print(f"Missing {UBUNTU_SOURCES}", flush=True)
    if target_sources and target_sources.exists():
        print("=== Selected update/security source configuration ===", flush=True)
        print(target_sources.read_text(), flush=True)
    print("=== Vulkan ICD files ===", flush=True)
    for path in sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("*.json")):
        print(path, flush=True)


def apt_update_command(
    source: pathlib.Path, target: pathlib.Path, codename: str, architecture: str
) -> list[str]:
    """Use normal APT source discovery if a targeted refresh cannot be constructed."""
    command = [
        "sudo", "apt-get", "update", "-qq",
        "-o", "APT::Update::Error-Mode=any",
        "-o", "Acquire::Languages=none",
        "-o", "Acquire::IndexTargets::deb::DEP-11::DefaultEnabled=false",
    ]
    try:
        selected_text, suites = select_ubuntu_update_sources(
            source.read_text(), codename, architecture
        )
    except (OSError, ValueError) as error:
        print(f"Selective Ubuntu index refresh unavailable: {error}", flush=True)
        print("Refreshing indexes using the normal APT source configuration.", flush=True)
        return command

    target.write_text(selected_text, encoding="utf-8")
    print(f"Refreshing Ubuntu package indexes only: {' '.join(suites)}", flush=True)
    print(f"APT source file: {target}", flush=True)
    return command + [
        "-o", f"Dir::Etc::sourcelist={target}",
        "-o", "Dir::Etc::sourceparts=-",
        "-o", "APT::Get::List-Cleanup=0",
    ]


def prepare() -> None:
    check_started = time.perf_counter_ns()
    missing = missing_packages()
    log_timing("package_check", check_started)
    if not missing:
        print("All headless graphics dependencies are already installed.", flush=True)
        output_to_github(install_required="false", missing_packages="", cache_key="")
        return

    codename = read_os_codename()
    architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    target_sources = pathlib.Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "lootproxy-ubuntu-update.sources"
    print(f"Missing packages: {' '.join(missing)}", flush=True)
    update_command = apt_update_command(UBUNTU_SOURCES, target_sources, codename, architecture)
    selective = "Dir::Etc::sourceparts=-" in update_command
    if not selective:
        log_apt_source_layout()
    try:
        run_command(
            "ubuntu_update_security_index_refresh" if selective else "normal_index_refresh",
            update_command,
        )
    except subprocess.CalledProcessError:
        diagnostics(target_sources if selective else None)
        raise

    cache_dir = apt_cache_directory()
    plan_command = [
        "apt-get",
        "--print-uris",
        "--yes",
        "--no-install-recommends",
        "-o",
        f"Dir::Cache::archives={cache_dir}",
        "install",
        *missing,
    ]
    try:
        plan_result = run_command("package_plan", plan_command, capture_output=True)
    except subprocess.CalledProcessError:
        diagnostics(target_sources if selective else None)
        raise

    plan = parse_apt_download_plan(plan_result.stdout)
    if not plan:
        diagnostics(target_sources if selective else None)
        raise RuntimeError("APT returned no .deb archive records for missing graphics packages")

    key = package_cache_key(plan, codename, architecture)
    total_bytes = sum(int(shlex.split(line)[1]) for line in plan)
    print(f"APT package plan: {len(plan)} archives, {total_bytes} bytes", flush=True)
    print(f"APT archive cache key: {key}", flush=True)
    output_to_github(
        install_required="true",
        missing_packages=" ".join(missing),
        cache_key=key,
    )


def verify_graphics_runtime() -> None:
    egl_library = ctypes.util.find_library("EGL") or "libEGL.so.1"
    ctypes.CDLL(egl_library)
    mesa_egl_library = ctypes.util.find_library("EGL_mesa") or "libEGL_mesa.so.0"
    ctypes.CDLL(mesa_egl_library)

    drivers = sorted(pathlib.Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))
    if not drivers:
        raise RuntimeError("mesa-vulkan-drivers installed but no Lavapipe ICD JSON was found")
    driver = drivers[0]
    manifest = json.loads(driver.read_text())
    library_path = manifest["ICD"]["library_path"]
    ctypes.CDLL(library_path)
    print(
        f"Verified graphics runtime: EGL={egl_library}, Mesa EGL={mesa_egl_library}, "
        f"Lavapipe ICD={driver}, library={library_path}",
        flush=True,
    )


def install() -> None:
    missing = os.environ.get("LOOTPROXY_MISSING_PACKAGES", "").split()
    if not missing:
        print("No missing headless graphics dependencies were reported by prepare.", flush=True)
        return

    cache_dir = apt_cache_directory()
    cache_hit = os.environ.get("LOOTPROXY_APT_CACHE_HIT", "false") == "true"
    print(f"APT archive cache hit: {str(cache_hit).lower()}", flush=True)
    print(f"Installing missing packages: {' '.join(missing)}", flush=True)

    command = [
        "sudo",
        "apt-get",
        "install",
        "--yes",
        "--no-install-recommends",
        "-o",
        f"Dir::Cache::archives={cache_dir}",
        "-o",
        "APT::Keep-Downloaded-Packages=true",
        *missing,
    ]
    try:
        run_command("package_install", command)
        remaining = missing_packages()
        if remaining:
            raise RuntimeError(f"Packages remain uninstalled: {' '.join(remaining)}")
        verify_graphics_runtime()
    except (subprocess.CalledProcessError, RuntimeError, OSError, KeyError, ValueError):
        diagnostics()
        raise

    archive_bytes = sum(path.stat().st_size for path in cache_dir.glob("*.deb"))
    print(f"Cached APT archive bytes: {archive_bytes}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "install"))
    args = parser.parse_args()
    if args.command == "prepare":
        prepare()
    else:
        install()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        print(f"Command failed with exit status {error.returncode}: {error.cmd}", file=sys.stderr)
        raise
