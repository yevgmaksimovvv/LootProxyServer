"""Check local inline Markdown links and ATX headings. Network checks are opt-in."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen


def markdown_lines(path):
    fence = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            yield number, line


def anchors(path):
    result = set()
    for _, line in markdown_lines(path):
        match = re.match(r"^ {0,3}#{1,6}\s+(.+)", line)
        if match:
            title = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", match[1]).strip()
            base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            slug = base
            index = 0
            while slug in result:
                index += 1
                slug = f"{base}-{index}"
            result.add(slug)
    return result


def inspect_docs(root, paths=None):
    root = root.resolve()
    errors, urls = [], set()
    if paths is None:
        files = [root / "README.md", root / "CHANGELOG.md", *sorted((root / "docs").rglob("*.md"))]
    else:
        files = [root / path for path in paths]
    for path in files:
        for number, line in markdown_lines(path):
            line = re.sub(r"(`+).*?\1", "", line)
            for link in re.findall(r"\]\(([^)\s]+)", line):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    if url.scheme in ("https", "http") and url.hostname:
                        urls.add(link)
                        continue
                    if url.scheme == "mailto" and url.path:
                        continue
                    reason = "invalid URL"
                else:
                    target = (path.parent / unquote(url.path)).resolve() if url.path else path
                    if not target.is_relative_to(root) or not target.exists():
                        reason = "missing or outside repository"
                    elif (url.fragment and target.suffix.lower() == ".md"
                          and unquote(url.fragment) not in anchors(target)):
                        reason = "missing heading"
                    else:
                        continue
                errors.append(f"{path.relative_to(root)}:{number} {reason} {link}")
    return errors, urls


def check_url(url):
    try:
        # Some release and project pages reject HEAD. Close GET without reading assets.
        request = Request(url, headers={"User-Agent": "LootProxyServer-doc-check"})
        with urlopen(request, timeout=12) as response:
            return "OK", response.status
    except HTTPError as exc:
        return ("BROKEN" if exc.code in (404, 410) else "UNVERIFIED"), exc.code
    except (TimeoutError, URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return ("TIMEOUT" if isinstance(reason, TimeoutError) else "UNVERIFIED"), str(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--external", action="store_true", help="Request URLs from a trusted checkout")
    args = parser.parse_args()
    errors, urls = inspect_docs(Path(__file__).resolve().parents[1])
    for error in errors:
        print(error)
    print(f"{len(errors)} local errors, {len(urls)} distinct external URLs")
    broken = bool(errors)
    unverified = False
    if args.external:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for url, (status, detail) in zip(sorted(urls), pool.map(check_url, sorted(urls))):
                print(status, detail, url, flush=True)
                broken |= status == "BROKEN"
                unverified |= status in ("TIMEOUT", "UNVERIFIED")
    return 1 if broken else 2 if unverified else 0


if __name__ == "__main__":
    raise SystemExit(main())
