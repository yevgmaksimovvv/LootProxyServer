"""One-off #16 controlled harness comparison; not part of the production PR."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from client_runtime import prepare_client
from integration_fixture import reset_owned_directory
from performance_budget import identity
from performance_evaluator import evaluate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "comparison-results"
BASELINE = "2b7828a2f960c6c58b0b8b54b5143b3ccf119e49"


def read(directory, name):
    return json.loads((directory / name).read_text(encoding="utf-8"))


def write(value):
    temporary = OUT / "comparison.tmp"
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(OUT / "comparison.json")


def run(label, script, candidate):
    print(f"COMPARISON START {label}", flush=True)
    started = time.monotonic()
    process = subprocess.run([sys.executable, str(script)], cwd=ROOT, check=False)
    elapsed = time.monotonic() - started
    directory = OUT / label
    shutil.move(ROOT / "performance-results", directory)
    if process.returncode:
        raise RuntimeError(f"{label} exited {process.returncode}; evidence retained")
    trials, network, env, paper = [read(directory, name) for name in
                                  ("trials.json", "network.json", "environment.json", "paper-build.json")]
    result = evaluate(trials, network, env, paper, candidate)
    if (result["status"] != "inconclusive"
            or not result["reason"].startswith("Operational limits satisfied")):
        raise RuntimeError(f"{label} invalid operational evidence: {result}")
    phases = read(directory, "phases.json")
    if any(p["status"] != "success" for p in phases):
        raise RuntimeError(f"{label} has unsuccessful phases")
    def phase_sum(*names):
        return sum(p["elapsed_seconds"] for p in phases if p["phase"] in names)
    summary = {"wall_seconds": elapsed, "candidate": candidate, "identity": identity(env),
               "client_heap": env["client_heap"], "seed": env["seed"],
               "preparation_seconds": phase_sum("client-gradle-prepare"),
               "launch_seconds": phase_sum("client-launch-to-driver", "client-launch-wave"),
               "initial_jei_seconds": phase_sum("client-initial-jei", "client-initial-wave"),
               "transfer_wave_seconds": phase_sum("transfer-wave"),
               "paired_trials": len(trials), "transfer_margin_seconds": result["timeout_margin_seconds"]}
    print(f"COMPARISON END {label} " + json.dumps(summary), flush=True)
    return summary


def main():
    order = {"legacy-first": ["legacy", "optimized"], "optimized-first": ["optimized", "legacy"]}[sys.argv[1]]
    candidate = os.environ["LOOTPROXY_CANDIDATE_SHA"]
    reset_owned_directory(OUT, ROOT)
    control = ROOT / "scripts/.performance-control.py"
    if control.exists():
        raise RuntimeError("Unexpected existing control script")
    control.write_bytes(subprocess.check_output(["git", "show", f"{BASELINE}:scripts/performance.py"], cwd=ROOT))
    result = {"status": "incomplete", "order": order, "baseline_harness": BASELINE,
              "candidate": candidate, "runs": {}}
    write(result)
    try:
        # Warm the same verified dependency cache before either timed run.
        # Both harnesses still prepare fresh owned projects and independent game state.
        prepare_client(ROOT / "integration/client", no_daemon=True)
        for label in order:
            result["runs"][label] = run(label, control if label == "legacy" else ROOT / "scripts/performance.py",
                                        candidate)
            write(result)
        old, new = (result["runs"][name] for name in ("legacy", "optimized"))
        for key in ("candidate", "identity", "client_heap", "seed", "paired_trials"):
            if old[key] != new[key]:
                raise RuntimeError(f"Unmatched comparison identity/workload: {key}")
        result["reduction_percent"] = 100 * (old["wall_seconds"]-new["wall_seconds"])/old["wall_seconds"]
        result["status"] = "complete"
        write(result)
        print("COMPARISON RESULT " + json.dumps(result), flush=True)
    finally:
        control.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
