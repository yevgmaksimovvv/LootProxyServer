"""Read the project version used in Gradle JAR names and release tags."""
import argparse
from pathlib import Path
import re
import sys


def release_version(root: Path) -> str:
    properties = root / "native" / "gradle.properties"
    with properties.open(encoding="utf-8") as source:
        # Count alternate property separators as well, so they cannot hide a duplicate.
        entries = [line.rstrip("\n") for line in source
                   if re.match(r"[ \t\f]*releaseVersion(?=[ \t\f:=\n]|$)", line)]
    if len(entries) != 1:
        raise RuntimeError(f"Expected exactly one releaseVersion entry in {properties}")
    match = re.fullmatch(r"releaseVersion=([0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?)", entries[0])
    if not match:
        raise RuntimeError(f"Expected releaseVersion=X.Y.Z or releaseVersion=X.Y.Z-rc.N in {properties}")
    return match[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        print(release_version(args.root))
    except (OSError, UnicodeError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
