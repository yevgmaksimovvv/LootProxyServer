"""Pinned dependency acquisition, with bounded retries only for transient transport failures."""
import datetime
import email.utils
import hashlib
import json
import pathlib
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN_FILE = pathlib.Path(__file__).with_name("runtime-dependencies.json")
USER_AGENT = "LootProxyServer-CI (https://github.com/yevgmaksimovvv/LootProxyServer)"
TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}


class IntegrityError(RuntimeError):
    pass


def load_dependencies():
    return json.loads(PIN_FILE.read_text(encoding="utf-8"))


def digest_file(path, algorithm="sha256"):
    if path.is_symlink() or not path.is_file():
        raise IntegrityError(f"Missing or invalid runtime input: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def verify_file(path, algorithm, expected):
    if algorithm not in {"sha256", "sha512"} or not re.fullmatch(
            r"[0-9a-f]{%d}" % (hashlib.new(algorithm).digest_size * 2), expected):
        raise IntegrityError(f"Invalid digest pin for {path.name}")
    actual = digest_file(path, algorithm)
    if actual != expected:
        raise IntegrityError(f"{algorithm} mismatch for {path}: expected {expected}, got {actual}")


def retry_delay(error, attempt):
    delay = 2 ** (attempt + 1)
    if isinstance(error, urllib.error.HTTPError):
        if error.code not in TRANSIENT_HTTP:
            return None
        header = error.headers.get("Retry-After") if error.headers else None
        if header:
            try:
                delay = int(header)
            except ValueError:
                try:
                    deadline = email.utils.parsedate_to_datetime(header)
                    delay = max(0, (deadline - datetime.datetime.now(datetime.timezone.utc)).total_seconds())
                except (TypeError, ValueError):
                    return None
    elif isinstance(error, urllib.error.URLError):
        if not isinstance(error.reason, (TimeoutError, ConnectionError)):
            return None
    elif not isinstance(error, (TimeoutError, ConnectionError)):
        return None
    # Do not retry sooner than the server's requested delay; fail if it exceeds the budget.
    return delay if 0 <= delay <= 30 else None


def download_verified(pin, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    request = urllib.request.Request(pin["url"], headers={"User-Agent": USER_AGENT})
    for attempt in range(3):
        temporary = None
        print(f"ACQUIRE {destination.name} source={pin['url']} attempt={attempt + 1}/3", flush=True)
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                temporary = pathlib.Path(stream.name)
                with urllib.request.urlopen(request, timeout=60) as response:
                    shutil.copyfileobj(response, stream)
            verify_file(temporary, pin["algorithm"], pin["digest"])
            temporary.replace(destination)
            print(f"ACQUIRE OK {destination.name} bytes={destination.stat().st_size} seconds={time.monotonic()-started:.3f}", flush=True)
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            delay = retry_delay(error, attempt)
            print(f"ACQUIRE FAILED {destination.name} attempt={attempt + 1} error={error}", flush=True)
            if attempt == 2 or delay is None:
                raise
            print(f"ACQUIRE retry after {delay}s", flush=True)
            time.sleep(delay)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def acquire(pin, path):
    if path.exists() or path.is_symlink():
        verify_file(path, pin["algorithm"], pin["digest"])
        print(f"ACQUIRE verified local {path.name} bytes={path.stat().st_size}", flush=True)
    else:
        download_verified(pin, path)
    return path
