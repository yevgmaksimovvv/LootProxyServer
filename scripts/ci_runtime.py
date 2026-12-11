"""Prepare and verify CI-only runtime inputs; never publish Minecraft runtime binaries."""
import argparse
import json
import pathlib
import platform
import shutil
import zipfile

from ci_artifact import PINNED_UPSTREAM_REVISION, validate_commit_sha
from runtime_inputs import ROOT, acquire, digest_file, load_dependencies, verify_file

MANIFEST = pathlib.Path("ci-runtime/manifest.json")


def transfer_license(path):
    # Conservative allowlist: original mod JAR with its own MIT notice, no nested
    # JARs or Minecraft classes. Other contents need separate redistribution review.
    with zipfile.ZipFile(path) as jar:
        names = jar.namelist()
        if any(name.lower().endswith(".jar") or name.startswith("net/minecraft/") for name in names):
            return None
        for name in names:
            if pathlib.PurePosixPath(name).name.lower().startswith(("license", "copying")):
                if jar.getinfo(name).file_size > 65536:
                    continue
                notice = jar.read(name).decode("utf-8", errors="replace")
                if "Permission is hereby granted" in notice and "THE SOFTWARE IS PROVIDED" in notice:
                    return name
    return None


def paper_entry(pins):
    pin = pins["paper"]
    # Paperclip is a GPL patch distribution; no redistribution clearance for
    # this project's public CI artifacts. Acquire the official pinned file locally.
    return {"mode": "direct-official", "sha256": pin["sha256"],
            "url": pin["url"], "reason": "Paperclip redistribution not cleared"}


def prepare(root, candidate_sha):
    validate_commit_sha(candidate_sha, "candidate_sha")
    pins = load_dependencies()
    destination = root / MANIFEST.parent
    destination.mkdir(parents=True, exist_ok=False)
    entries = {"paper": paper_entry(pins)}
    for name, pin in pins["mods"].items():
        local = acquire(pin, root / ".ci-runtime" / pin["filename"])
        entry = {"filename": pin["filename"], "url": pin["url"], "sha256": digest_file(local),
                 "algorithm": pin["algorithm"], "digest": pin["digest"],
                 "license_source": pin["license_source"]}
        notice = transfer_license(local)
        if notice is not None:
            shutil.copy2(local, destination / pin["filename"])
            entry.update(mode="artifact", license_notice=notice)
        else:
            entry.update(mode="direct-official", reason="Embedded license or contents not cleared")
        entries[name] = entry
        print(f"RUNTIME {name} mode={entry['mode']} sha256={entry['sha256']}", flush=True)
    manifest = {"schema": 1, "candidate_sha": candidate_sha,
                "upstream_revision": PINNED_UPSTREAM_REVISION, "platform": platform.system(),
                "architecture": platform.machine(), "dependencies": entries}
    (root / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return verify(root, candidate_sha)


def verify(root, candidate_sha):
    validate_commit_sha(candidate_sha, "candidate_sha")
    path = root / MANIFEST
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Missing or invalid runtime manifest")
    manifest = json.loads(path.read_text())
    for key, value in {"schema": 1, "candidate_sha": candidate_sha,
                       "upstream_revision": PINNED_UPSTREAM_REVISION,
                       "platform": platform.system(), "architecture": platform.machine()}.items():
        if manifest.get(key) != value:
            raise RuntimeError(f"Runtime manifest {key} mismatch")
    pins = load_dependencies()
    entries = manifest["dependencies"]
    if set(entries) != {"paper", *pins["mods"]} or entries["paper"] != paper_entry(pins):
        raise RuntimeError("Runtime manifest dependency identity mismatch")
    expected = {"manifest.json"}
    for name, pin in pins["mods"].items():
        entry = entries[name]
        for key in ("filename", "url", "algorithm", "digest", "license_source"):
            if entry.get(key) != pin[key]:
                raise RuntimeError(f"Runtime pin mismatch: {name}/{key}")
        if entry.get("mode") == "artifact":
            jar = path.parent / pin["filename"]
            verify_file(jar, pin["algorithm"], pin["digest"])
            verify_file(jar, "sha256", entry["sha256"])
            if transfer_license(jar) != entry.get("license_notice") or not entry.get("license_notice"):
                raise RuntimeError(f"Missing redistribution evidence: {name}")
            expected.add(pin["filename"])
        elif entry.get("mode") != "direct-official" or not entry.get("reason"):
            raise RuntimeError(f"Unrecognized runtime acquisition mode: {name}")
    if {p.name for p in path.parent.iterdir()} != expected:
        raise RuntimeError("Runtime artifact file set mismatch")
    print(f"Verified runtime manifest for {candidate_sha}: {sorted(expected)}", flush=True)
    return manifest


def resolve_mod(root, name, manifest=None):
    pin = load_dependencies()["mods"][name]
    entry = manifest["dependencies"][name] if manifest else None
    if entry and entry["mode"] == "artifact":
        path = root / MANIFEST.parent / pin["filename"]
        verify_file(path, pin["algorithm"], pin["digest"])
        verify_file(path, "sha256", entry["sha256"])
        return path
    path = acquire(pin, root / ".ci-runtime" / pin["filename"])
    if entry:
        verify_file(path, "sha256", entry["sha256"])
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "verify"))
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args()
    (prepare if args.command == "prepare" else verify)(args.root.resolve(), args.candidate_sha)


if __name__ == "__main__":
    main()
