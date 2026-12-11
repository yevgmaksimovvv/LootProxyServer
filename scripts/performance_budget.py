"""Historical paired regression budgets, restricted to audited runner identities."""
import math
import re


METRIC_NAMES = {"startup_ready_ms", "reload_ready_ms", "steady_p95_mspt", "steady_tps_loss",
                "post_gc_heap_bytes", "post_gc_rss_kib", "peak_rss_kib"}


def identity(env):
    def cpu_field(name):
        return re.search(r"^" + re.escape(name) + r":\s*(.+)$", env["cpu"], re.M)[1].strip()
    return {"cpu_model": cpu_field("Model name"), "cpu_count": int(cpu_field("CPU(s)")),
            "architecture": cpu_field("Architecture"), "runner_image": env["runner_image"],
            "ram_gib_rounded": round(int(re.search(r"^MemTotal:\s*(\d+) kB$", env["memory"], re.M)[1]) / 1048576),
            "java_version": re.search(r"Temurin-[0-9.]+\+[0-9]+", env["java"])[0],
            "gradle_version": re.search(r"^Gradle ([0-9.]+)$", env["gradle"], re.M)[1],
            **{key: env[key] for key in ("upstream", "fixture_sha256", "paper_build", "java_flags",
                                        "steady_seconds", "extra_tables", "trials")}}


def finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Invalid budget measurement")
    return value


def limits(profile):
    refs = profile["references"]
    if len(refs) < 2 or len({r["run_id"] for r in refs}) != len(refs):
        raise ValueError("At least two independent historical runs are required")
    if len({r["candidate"] for r in refs}) != len(refs):
        raise ValueError("Historical reference candidates must be distinct")
    for reference in refs:
        if not re.fullmatch(r"[a-f0-9]{40}", reference["candidate"]) or set(reference["metrics"]) != METRIC_NAMES:
            raise ValueError("Incomplete historical reference")
    result = {}
    for name in sorted(METRIC_NAMES):
        deltas, noise = [], []
        for reference in refs:
            row = reference["metrics"][name]
            baseline, enabled = row["baseline"], row["enabled"]
            if len(baseline) != 3 or len(enabled) != 3:
                raise ValueError("Historical paired trial count must be three")
            baseline = list(map(finite, baseline))
            enabled = list(map(finite, enabled))
            noise.append(max(baseline)-min(baseline))
            deltas.extend(e-b for b,e in zip(baseline, enabled))
        noise_max = max(noise)
        result[name] = {"median_delta_limit": max(0, max(deltas)) + noise_max,
                        "baseline_range_limit": 2*noise_max}
    return result


def apply_budget(result, env, budget):
    if result["status"] in {"invalid", "regression"}:
        return result
    try:
        if budget["schema"] != 1 or not budget["profiles"]:
            raise ValueError("Unsupported or empty budget")
        profiles = [(profile, limits(profile)) for profile in budget["profiles"]]
        if len({str(sorted(profile["identity"].items())) for profile, _ in profiles}) != len(profiles):
            raise ValueError("Ambiguous historical profiles")
        try:
            actual = identity(env)
        except (KeyError, TypeError, IndexError, AttributeError, ValueError):
            return {**result, "status": "uncalibrated", "reason": "Missing comparable runner identity"}
        matches = [(profile, thresholds) for profile, thresholds in profiles if profile["identity"] == actual]
        if len(matches) != 1:
            return {**result, "status": "uncalibrated", "reason": "No matching historical runner identity",
                    "runner_identity": actual}
        profile, thresholds = matches[0]
        if set(result["paired"]) != METRIC_NAMES:
            raise ValueError("Missing paired measurements")
        noise = [name for name, row in result["paired"].items()
                 if finite(row["baseline_range"]) > thresholds[name]["baseline_range_limit"]]
        regressions = [name for name, row in result["paired"].items()
                       if finite(row["median_delta"]) > thresholds[name]["median_delta_limit"]]
        evidence = {**result, "runner_identity": actual, "budget_schema": budget["schema"],
                    "historical_runs": [r["run_id"] for r in profile["references"]],
                    "thresholds": thresholds, "noisy_metrics": noise, "regression_metrics": regressions}
        if noise or "Baseline exhausted" in result["reason"]:
            return {**evidence, "status": "noisy", "reason": "Baseline variability exceeds historical allowance"}
        if regressions:
            return {**evidence, "status": "regression", "reason": "Paired overhead exceeds historical allowance"}
        return {**evidence, "status": "pass", "reason": "Operational and calibrated paired limits satisfied"}
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as error:
        return {**result, "status": "invalid", "reason": str(error)}
