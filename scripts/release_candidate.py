"""Publish only a verified main candidate; never move an existing version tag."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess


def api(repo, endpoint):
    proc = subprocess.run(["gh", "api", f"repos/{repo}/{endpoint}"], text=True, capture_output=True)
    if proc.returncode:
        # Only a confirmed 404 permits a new tag; authentication/transport errors are fatal.
        if "(HTTP 404)" in proc.stderr:
            return None
        raise RuntimeError(f"GitHub API failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def tag_target(repo, tag):
    ref = api(repo, f"git/ref/tags/{tag}")
    if ref is None:
        return None
    target = ref["object"]
    for _ in range(10):
        if target["type"] == "commit":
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--certificate-dir", type=Path)
    parser.add_argument("--approved-runner", default=os.environ.get("LOOTPROXY_CERTIFICATION_RUNNER", ""))
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.candidate) or not re.fullmatch(r"[0-9][A-Za-z0-9.+-]*", args.version):
        raise RuntimeError("Invalid release identity")
    tag = "v" + args.version
    target = tag_target(args.repo, tag)
    existing = api(args.repo, f"releases/tags/{tag}")
    if target:
        record(f"Publication intentionally skipped: {tag} already targets {target}; "
               f"validated candidate {args.candidate}; existing release: {existing is not None}.")
        return
    if existing is not None:
        raise RuntimeError(f"Release {tag} exists without a resolvable tag")
    if args.certificate_dir is None:
        raise RuntimeError("New release requires exact controlled performance certification")
    from performance_certification import verify_certificate
    verify_certificate(Path.cwd(), args.certificate_dir,
                       Path("docs/performance-certification-budget.json"),
                       args.candidate, args.run_id, args.approved_runner)
    from ci_artifact import expected_artifacts
    assets = sorted(path for path in expected_artifacts(Path.cwd()) if path.startswith("dist/"))
    if set(assets) != {str(path) for path in Path("dist").iterdir()}:
        raise RuntimeError("Distribution contains unverified or missing release assets")
    subprocess.run(["gh", "release", "create", tag, *assets, "--repo", args.repo,
                    "--target", args.candidate, "--prerelease", "--title", f"LootProxyServer {args.version}",
                    "--notes", "Paper 26.3 with ALI 2.7.0 and ACI 1.7.0. See the README for installation."],
                   check=True)
    if tag_target(args.repo, tag) != args.candidate:
        raise RuntimeError("Published tag does not resolve to the verified candidate")
    record(f"Published {tag} for validated candidate {args.candidate}.")


if __name__ == "__main__":
    main()
