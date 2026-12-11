"""Fail-closed CI scope and required-job decisions, independent of GitHub Actions."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

DOCS = frozenset({"README.md", "CHANGELOG.md"})
UNIT_TESTS = frozenset(
    "native/src/test/java/io/github/yevgmaksimovvv/lootproxy/nativebridge/" + name
    for name in ("ChunkSplitterTest.java", "TransferCapacityTest.java", "TransferQueueTest.java")
)
GAME_JOBS = ("build", "prepare-runtime", "integration-happy-path",
             "integration-failure-recovery")
JOBS = ("changes", "docs", *GAME_JOBS, "performance")


def classify(raw: bytes) -> tuple[str, bool, list[str]]:
    """Only unambiguous modifications of explicitly known ordinary files can skip work."""
    if not raw or not raw.endswith(b"\0"):
        return "full", True, []
    parts = raw[:-1].split(b"\0")
    paths = []
    try:
        index = 0
        while index < len(parts):
            header = parts[index].decode("ascii")
            match = re.fullmatch(r":([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) M", header)
            if not match or match.group(1, 2) != ("100644", "100644"):
                return "full", True, []
            path = parts[index + 1].decode("utf-8", errors="strict")
            if not path or path in paths:
                return "full", True, []
            paths.append(path)
            index += 2
    except (UnicodeError, IndexError):
        return "full", True, []
    if paths and set(paths) <= DOCS:
        return "docs", False, paths
    if paths and set(paths) <= UNIT_TESTS:
        return "ordinary", False, paths
    return "full", True, paths


def gate_failures(scope: str, performance_required: str, results: dict[str, str]) -> list[str]:
    if scope not in {"docs", "ordinary", "full"}:
        return [f"invalid scope: {scope!r}"]
    if performance_required != ("true" if scope == "full" else "false"):
        return ["inconsistent performance decision"]
    expected = {"changes": "success", "docs": "success" if scope == "docs" else "skipped",
                **{job: "skipped" if scope == "docs" else "success" for job in GAME_JOBS},
                "performance": "success" if scope == "full" else "skipped"}
    return [f"{job}: expected {status}, got {results.get(job, 'missing')}"
            for job, status in expected.items() if results.get(job) != status]


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def executable_markdown(content: str) -> list[str]:
    """Conservatively treat changed code spans/fenced blocks and raw tags as full scope."""
    fragments = re.findall(r"(?ms)^[ ]{0,3}(?:```|~~~).*?^[ ]{0,3}(?:```|~~~)[^\n]*|`[^`\n]+`|<[^>]+>", content)
    markers = re.findall(r"(?m)^[ ]{0,3}(?:```|~~~)[^\n]*", content)
    return fragments + markers


def determine(event: str, candidate: str, head: str, base: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", candidate) or git("rev-parse", "HEAD").decode().strip() != candidate:
        raise RuntimeError("Candidate checkout does not match expected SHA")
    if event == "pull_request":
        if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (head, base)):
            raise RuntimeError("Missing or invalid PR head/base SHA")
        parents = git("show", "-s", "--format=%P", candidate).decode().split()
        if parents != [base, head]:
            raise RuntimeError(f"Expected merge result of base {base} and head {head}, got {parents}")
        scope, perf, paths = classify(git("diff", "--raw", "-z", "--no-abbrev", "--find-renames",
                                           "--find-copies", base + "..." + head))
        if scope == "docs":
            ancestor = git("merge-base", base, head).decode().strip()
            for path in paths:
                before = git("show", ancestor + ":" + path).decode("utf-8")
                after = git("show", head + ":" + path).decode("utf-8")
                if executable_markdown(before) != executable_markdown(after):
                    scope, perf = "full", True
                    break
    elif event == "push":
        scope, perf, paths = "full", True, []
        head, base = candidate, ""
    else:
        raise RuntimeError(f"Unexpected event: {event}")
    return {"candidate_sha": candidate, "head_sha": head, "base_sha": base,
            "scope": scope, "performance_required": str(perf).lower(), "paths": paths}


def validate_docs(root: Path, paths: list[str]) -> None:
    if not paths or not set(paths) <= DOCS:
        raise RuntimeError("Invalid docs-only paths")
    for name in paths:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing ordinary Markdown: {name}")
        content = path.read_text(encoding="utf-8")
        if not content.strip() or "\0" in content:
            raise RuntimeError(f"Empty or invalid Markdown: {name}")
        # Inline Markdown link destinations; external links are syntax-checked, not fetched.
        for target in re.findall(r"\]\(([^)\s]+)", content):
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc:
                if parsed.scheme not in {"https", "http", "mailto"}:
                    raise RuntimeError(f"Unsupported link scheme in {name}: {target}")
                if parsed.scheme in {"http", "https"} and not parsed.hostname:
                    raise RuntimeError(f"Invalid URL in {name}: {target}")
                continue
            if not parsed.path:
                continue
            resolved = (path.parent / unquote(parsed.path)).resolve()
            if not resolved.is_relative_to(root.resolve()) or not resolved.exists():
                raise RuntimeError(f"Invalid relative link in {name}: {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("scope", "docs", "gate"))
    args = parser.parse_args()
    if args.command == "scope":
        decision = determine(os.environ["EVENT_NAME"], os.environ["CANDIDATE_SHA"],
                             os.environ.get("HEAD_SHA", ""), os.environ.get("BASE_SHA", ""))
        print(json.dumps(decision, indent=2))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for key, value in decision.items():
                if key != "paths":
                    print(f"{key}={value}", file=output)
            print("paths_json=" + json.dumps(decision["paths"], ensure_ascii=True), file=output)
    elif args.command == "docs":
        validate_docs(Path.cwd(), json.loads(os.environ["DOCS_PATHS"]))
        print("Documentation metadata and local links verified")
    else:
        failures = gate_failures(os.environ.get("SCOPE", ""), os.environ.get("PERFORMANCE_REQUIRED", ""),
                                 json.loads(os.environ["JOB_RESULTS"]))
        if failures:
            raise SystemExit("Required CI checks failed:\n" + "\n".join(failures))
        print("All applicable CI checks passed.")


if __name__ == "__main__":
    main()
