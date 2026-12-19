"""Report every changed JAR member. Only compare generated names in memory."""
import argparse
import json
from pathlib import Path
import re
import zipfile

from ci_artifact import sha256

GENERATED = re.compile(
    r"architectury_inject_MultiLoaderAdvancedLootInfo_(common(?:jei|rei)?)_"
    r"[a-f0-9]{32}_[a-f0-9]{64}(Advanced(?:Core|Loot)Info\1\d+devjar)/PlatformMethods\.class"
)


def members(path):
    normalized = {}
    with zipfile.ZipFile(path) as jar:
        for name in jar.namelist():
            if name.endswith("/"):
                continue
            match = GENERATED.fullmatch(name)
            key = match[2] + "/PlatformMethods.class" if match else name
            if key in normalized:
                raise ValueError(f"Duplicate member {key} in {path}")
            data = jar.read(name)
            if match:
                data = data.replace(name.removesuffix(".class").encode(), key.removesuffix(".class").encode())
            normalized[key] = (name, data)
    return normalized


def compare(first, second):
    left, right = members(first), members(second)
    result = {"sha256": [sha256(first), sha256(second)], "generated": [], "unexplained": []}
    for key in sorted(left.keys() | right.keys()):
        old, before = left.get(key, (None, None))
        new, after = right.get(key, (None, None))
        if old and new and old != new:
            result["generated"].append([old, new])
        if before != after:
            result["unexplained"].append([old, new])
    if len(set(result["sha256"])) == 2 and left == right:
        result["unexplained"].append("Archive metadata, compression or ordering")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    jars = {p.name for p in args.first.glob("*.jar")}
    if len(jars) != 4 or jars != {p.name for p in args.second.glob("*.jar")}:
        parser.error("Expected the same four JAR names in both directories")
    report = {name: compare(args.first / name, args.second / name) for name in sorted(jars)}
    print(json.dumps(report, indent=2))
    raise SystemExit(int(any(entry["unexplained"] for entry in report.values())))
