"""Incremental phase evidence for the isolated performance harness."""
from contextlib import contextmanager
import json
import time


def directory_bytes(path):
    """Logical file bytes, not filesystem allocation or cache size."""
    return sum(entry.stat().st_size for entry in path.rglob("*")
               if entry.is_file() and not entry.is_symlink())


class PhaseEvidence:
    def __init__(self, path, *, error_detail=str):
        self.path = path
        self.error_detail = error_detail
        self.records = []

    def flush(self):
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.records, indent=2, allow_nan=False) + "\n",
                             encoding="utf-8")
        temporary.replace(self.path)

    @contextmanager
    def phase(self, name, **details):
        start = time.monotonic()
        record = {"phase": name, **details, "started_ms": time.time_ns() // 1_000_000,
                  "status": "running"}
        self.records.append(record)
        self.flush()
        print("PHASE START " + json.dumps(record), flush=True)
        try:
            yield record
        except BaseException as error:
            record["status"] = "cancelled" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed"
            record["error"] = self.error_detail(error)[-5000:]
            raise
        else:
            record["status"] = "success"
        finally:
            record["ended_ms"] = time.time_ns() // 1_000_000
            record["elapsed_seconds"] = round(time.monotonic() - start, 3)
            self.flush()
            print("PHASE END " + json.dumps(record), flush=True)
