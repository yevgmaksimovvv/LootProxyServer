"""Publish only a verified main candidate; never move an existing version tag."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from release_authorization import verify_authorization


def api(repo, endpoint):
    proc = subprocess.run(["gh", "api", "--hostname", "github.com", f"repos/{repo}/{endpoint}"], text=True, capture_output=True)
    if proc.returncode:
        # Only a confirmed 404 permits a new tag; authentication/transport errors are fatal.
        if re.fullmatch(r"gh: [^\n]+ \(HTTP 404\)", proc.stderr.strip()):
            return None
        raise RuntimeError(f"GitHub API failed: {proc.stderr.strip()}")
    result = json.loads(proc.stdout)
    if not isinstance(result, dict):
        raise RuntimeError("Unexpected GitHub API response")
    return result


def tag_target(repo, tag):
    ref = api(repo, f"git/ref/tags/{tag}")
    if ref is None:
        return None
    target = ref["object"]
    for _ in range(10):
        if target["type"] == "commit" and re.fullmatch(r"[0-9a-f]{40}", target["sha"]):
            return target["sha"]
        if target["type"] != "tag":
            break
        annotated = api(repo, f"git/tags/{target['sha']}")
        if annotated is None:
            break
        target = annotated["object"]
    raise RuntimeError("Cannot resolve existing tag to a commit")


def record(message):
    print(message)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(message, file=summary)


def require_main(repo, candidate):
    head = api(repo, "git/ref/heads/main")
    if not head or head["object"]["type"] != "commit" or head["object"]["sha"] != candidate:
        raise RuntimeError("The selected candidate is no longer the current main commit")


def download_asset(repo, asset_id):
    if type(asset_id) is not int or asset_id <= 0:
        raise RuntimeError("Invalid release asset ID")
    return subprocess.check_output(["gh", "api", "--hostname", "github.com", f"repos/{repo}/releases/assets/{asset_id}",
                                    "-H", "Accept: application/octet-stream"], timeout=60)


def verify_existing(repo, tag, candidate, assets, digests):
    from check_dist import jar_roles
    from ci_artifact import PINNED_UPSTREAM_REVISION

    def metadata(name):
        data = download_asset(repo, assets[name]["id"])
        if hashlib.sha256(data).hexdigest() != digests[name]:
            raise RuntimeError(f"Unverified release metadata: {name}")
        return data

    sums = "".join(f"{digest}  {name}\n" for name, digest in sorted(digests.items()) if name != "SHA256SUMS")
    if metadata("SHA256SUMS") != sums.encode():
        raise RuntimeError("Remote SHA256SUMS does not match release assets")
    manifest = json.loads(metadata("release-manifest.json"))
    roles = jar_roles(tag[1:])
    jars = {name: (role, digests[name]) for name, role in roles.items()}
    if (not isinstance(manifest, dict) or manifest.get("schema") != 1
            or manifest.get("version") != tag[1:] or manifest.get("candidate_sha") != candidate
            or manifest.get("repository") != repo or manifest.get("upstream_revision") != PINNED_UPSTREAM_REVISION
            or not isinstance(manifest.get("jars"), list) or len(manifest["jars"]) != len(jars)
            or {jar["name"]: (jar.get("role"), jar["sha256"]) for jar in manifest["jars"]} != jars):
        raise RuntimeError("Remote manifest does not match the candidate and release assets")


def check_remote(repo, tag, candidate, prerelease, *, published=None):
    from ci_artifact import expected_artifacts
    names = {Path(p).name for p in expected_artifacts(Path.cwd()) if p.startswith("dist/")}
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        target = tag_target(repo, tag)
        existing = api(repo, f"releases/tags/{tag}")
        require_main(repo, candidate)
        if target is None and existing is None and published is None and not delay:
            return False
        if target == candidate and existing is None and published is not None:
            continue
        if (target != candidate or existing is None or existing.get("tag_name") != tag
                or existing.get("draft") is not False or existing.get("prerelease") is not prerelease):
            raise RuntimeError(f"Publication conflict for {tag} (target {target}, candidate {candidate}). "
                               "Check the tag and release mode. Existing versions cannot be replaced.")
        entries = existing.get("assets")
        if not isinstance(entries, list) or len(entries) != len(names):
            continue
        assets = {entry["name"]: entry for entry in entries}
        if set(assets) != names or any(a.get("state") != "uploaded" or not isinstance(a.get("digest"), str)
                                       or not re.fullmatch(r"sha256:[0-9a-f]{64}", a["digest"])
                                       for a in entries):
            continue
        digests = {name: asset["digest"][7:] for name, asset in assets.items()}
        if published is None:
            verify_existing(repo, tag, candidate, assets, digests)
        elif digests != published:
            raise RuntimeError("Uploaded assets differ from the verified distribution")
        return True
    raise RuntimeError(f"Cannot confirm all uploaded files and SHA-256 digests for {tag}")


def changes(version):
    text = Path("CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.split(r"^## (.+)$", text, flags=re.MULTILINE)
    entries = [body.strip() for name, body in zip(sections[1::2], sections[2::2]) if name == version]
    if len(entries) != 1 or not entries[0]:
        raise RuntimeError(f"Expected one nonempty changelog section for {version}")
    return entries[0]


def notes(repo, tag, entry, assets):
    def jars(prefix):
        return "\n".join(f"- `{Path(name).name}` — SHA-256 `{digest}`"
                         for name, digest in sorted(assets.items())
                         if name.startswith("dist/" + prefix) and name.endswith(".jar"))

    url = f"https://github.com/{repo}/blob/{tag}/README.md"
    return f"""## LootProxyServer {tag}

{entry}

[Installation and dependencies]({url}#installation) · [Scope and limitations]({url}#scope)

Download all four JARs, `release-manifest.json`, `Architectury-MIT.txt` and
`SHA256SUMS`. [Verify the exact Fabric pair](https://github.com/{repo}/blob/{tag}/docs/distribution.md).
Check the downloaded files against `SHA256SUMS` with `sha256sum -c SHA256SUMS`
or `shasum -a 256 -c SHA256SUMS` on macOS before starting the game.

### Server
{jars("LootProxy")}

Stop Paper. Remove the legacy plugin before migration. Install Native in
`plugins/` and Access in `lib/`. Put its `-javaagent` argument before `-jar`.

### Client
{jars("Advanced")}

Replace the old companion with this exact pair in `mods/`. See the
[version table]({url}#compatibility) for Fabric Loader, Fabric API, JEI and MezzConfig.
Compatible clients receive the server loot data. Reconnect after datapack reloads.

### Rollback
Stop the server, remove the agent argument and both server JARs together,
then restore the previous server configuration and matching client profile.
"""


def release(args):
    from ci_artifact import sha256, verify_manifest
    from release_version import release_version
    if (not re.fullmatch(r"[0-9a-f]{40}", args.candidate)
            or args.version != release_version(Path.cwd())):
        raise RuntimeError("Invalid or mismatched release identity")
    prerelease = args.mode == "prerelease"
    if prerelease != ("-rc." in args.version):
        raise RuntimeError("Publication mode must match the stable or RC version")
    tag = "v" + args.version
    identity = args.repo, tag, args.candidate, prerelease
    if check_remote(*identity):
        record(f"Already published {tag} at {args.candidate}. No changes made.")
        return
    entry = changes(args.version)
    inputs = (args.evidence_dir, args.public_run, args.private_run, args.controller_sha, args.budget_sha256)
    if not args.publish and all(value is None for value in inputs):
        record(f"Version {tag} available for {args.mode} publication. Read-only preflight.")
        return
    if not all(inputs):
        raise RuntimeError("New release requires both runs, reviewed controller and budget, and private evidence")
    receipt = verify_authorization(Path.cwd(), args.evidence_dir.absolute(), args.candidate, args.repo,
                                   args.public_run, args.private_run, args.controller_sha, args.budget_sha256)
    manifest = verify_manifest(Path.cwd(), args.candidate)
    if sha256(Path("ci-artifact/manifest.json")) != receipt["build_manifest_sha256"]:
        raise RuntimeError("Build manifest changed after performance replay")
    assets = sorted(name for name in manifest["artifacts"] if name.startswith("dist/"))
    if set(assets) != {str(path) for path in Path("dist").iterdir()}:
        raise RuntimeError("Distribution contains unverified or missing release assets")
    body = notes(args.repo, tag, entry, manifest["artifacts"])
    reloads = receipt["evaluation"]["reload_check"]

    def ticks(mode):
        samples = reloads["worst_ticks_ms"]
        return ", ".join(f"{samples[f'pair-{i}-{mode}']:.0f}" for i in range(1, 4))

    body += (f"\n### Verification\n\nCommit `{args.candidate}` · "
             f"[Build and integration](https://github.com/{args.repo}/actions/runs/{args.public_run}/attempts/1)\n\n"
             "A separate controlled run passed all seven calibrated checks on this build. "
             f"The diagnostic reload target is {reloads['target_ms']} ms. "
             f"Worst reload ticks in three paired trials (ms) were {ticks('baseline')} without the bridge "
             f"and {ticks('enabled')} with it. These measurements do not bound production pauses.\n")
    if not args.publish:
        record(f"Both runs and the exact {tag} distribution verified. No changes made.")
        return
    mode = ["--prerelease", "--latest=false"] if prerelease else ["--latest"]
    if check_remote(*identity):
        record(f"Already published {tag} at {args.candidate}. No changes made.")
        return
    # Creating a ref fails atomically if another writer took the name. Never
    # update or delete a tag, even if a later check or asset upload fails.
    subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "POST", f"repos/{args.repo}/git/refs",
                    "-f", f"ref=refs/tags/{tag}", "-f", f"sha={args.candidate}", "--silent"], check=True)
    require_main(args.repo, args.candidate)
    if tag_target(args.repo, tag) != args.candidate or api(args.repo, f"releases/tags/{tag}") is not None:
        raise RuntimeError(f"Publication conflict after reserving {tag}. Check the tag and release.")
    subprocess.run(["gh", "release", "create", tag, *assets, "--repo", "github.com/" + args.repo, "--verify-tag",
                    "--target", args.candidate, *mode, "--title", f"LootProxyServer {args.version}",
                    "--notes", body], check=True)
    check_remote(*identity, published={Path(p).name: manifest["artifacts"][p] for p in assets})
    record(f"Published {tag} ({args.mode}) for validated candidate {args.candidate}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--evidence-dir", type=Path, help="Private evidence directory for local replay")
    parser.add_argument("--public-run", help="Successful public build and handoff run ID")
    parser.add_argument("--private-run", help="Successful private measurement run ID")
    parser.add_argument("--controller-sha", help="Independently reviewed controller commit")
    parser.add_argument("--budget-sha256", help="Independently reviewed calibration budget digest")
    parser.add_argument("--mode", choices=("prerelease", "stable"), default="prerelease")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    try:
        release(args)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        record(f"Release check or publication failed for {args.version}. Verify remote state before retrying.")
        raise


if __name__ == "__main__":
    main()
