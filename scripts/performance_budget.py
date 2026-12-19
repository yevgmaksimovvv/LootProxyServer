"""Historical paired regression budgets, restricted to audited runner identities."""
import hashlib
import json
import math
import re

from performance_evaluator import finalize_pair, invalid_pair, positive_integer, split_evaluation
from performance_measurements import MEASUREMENT_SCHEMA, reload_check
from performance_replay import EVIDENCE_SCHEMA, PAIRED_FILES, PAIRED_TRIALS, require_same
from runtime_inputs import load_dependencies

REPOSITORY_ID = "1482597314"
WORKFLOW = ".github/workflows/performance-reference.yml@refs/heads/main"
PUBLIC_REPOSITORY = "yevgmaksimovvv/LootProxyServer"
CONTROLLER_REPOSITORY = PUBLIC_REPOSITORY + "-cert"
CONTROLLER_ID = "1503458288"
CONTROLLER_WORKFLOW = ".github/workflows/reference.yml"


METRIC_NAMES = {"startup_ready_ms", "reload_ready_ms", "steady_p95_mspt", "steady_tps_loss",
                "post_gc_heap_bytes", "post_gc_rss_kib", "common_peak_rss_kib"}
LEGACY_METRICS = METRIC_NAMES - {"common_peak_rss_kib"} | {"peak_rss_kib"}
VALIDATION_ERRORS = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)


def identity(env):
    def cpu_field(name):
        return re.search(r"^" + re.escape(name) + r":\s*(.+)$", env["cpu"], re.M)[1].strip()
    return {"cpu_model": cpu_field("Model name"), "cpu_count": int(cpu_field("CPU(s)")),
            "architecture": cpu_field("Architecture"), "runner_image": env["runner_image"],
            "ram_gib_rounded": round(int(re.search(r"^MemTotal:\s*(\d+) kB$", env["memory"], re.M)[1]) / 1048576),
            "java_version": re.search(r"Temurin-[0-9.]+\+[0-9]+", env["java"])[0],
            "gradle_version": re.search(r"^Gradle ([0-9.]+)$", env["gradle"], re.M)[1],
            **{key: env[key] for key in ("upstream", "fixture_sha256", "paper_build", "java_flags",
                                        "steady_seconds", "extra_tables", "trials", "measurement_schema")}}


def controlled_identity(env):
    """Match the full paired design. Rounded RAM alone is insufficient on a dedicated worker."""
    for field in ("Architecture", "CPU(s)", "Model name", "MemTotal"):
        source = env["memory" if field == "MemTotal" else "cpu"]
        if len(re.findall(r"^" + re.escape(field) + r":[ \t]*\S.*$", source, re.M)) != 1:
            raise ValueError(f"Missing or ambiguous controlled {field}")
    normalized = identity(env)
    if env["java"] != normalized["java_version"] or env["gradle"] != "Gradle " + normalized["gradle_version"]:
        raise ValueError("Ambiguous controlled tool versions")
    fields = ("runner_name", "runner_environment", "runner_arch", "paired_evidence_schema",
              "seed", "tick_target", "rss_sample_seconds", "client_heap", "client_launch_mode",
              "ali", "aci", "jei", "mezz_config", "fabric_loader", "fabric_api", "jrei_proxy")
    return {**normalized, "ram_kib": int(re.search(r"^MemTotal:\s*(\d+) kB$", env["memory"], re.M)[1]),
            **{key: env[key] for key in fields}}


def finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Invalid budget measurement")
    return value


def limits(profile):
    schema = profile["identity"].get("measurement_schema")
    if type(schema) is not int or schema != MEASUREMENT_SCHEMA:
        raise ValueError("Incompatible historical measurement schema")
    return reference_limits(profile, METRIC_NAMES)


def reference_limits(profile, metric_names):
    refs = profile["references"]
    if (not isinstance(refs, list) or len(refs) < 2
            or any(type(r["run_id"]) is not int or r["run_id"] <= 0 for r in refs)
            or len({r["run_id"] for r in refs}) != len(refs)):
        raise ValueError("At least two independent historical runs are required")
    if len({r["candidate"] for r in refs}) != len(refs):
        raise ValueError("Historical reference candidates must be distinct")
    for reference in refs:
        if not re.fullmatch(r"[a-f0-9]{40}", reference["candidate"]) or set(reference["metrics"]) != metric_names:
            raise ValueError("Incomplete historical reference")
    result = {}
    for name in sorted(metric_names):
        deltas, noise = [], []
        for reference in refs:
            row = reference["metrics"][name]
            baseline, enabled = row["baseline"], row["enabled"]
            if set(row) != {"baseline", "enabled"}:
                raise ValueError("Unexpected historical metric fields")
            if not all(isinstance(series, list) and len(series) == 3 for series in (baseline, enabled)):
                raise ValueError("Historical paired trial count must be three")
            baseline = list(map(finite, baseline))
            enabled = list(map(finite, enabled))
            if any((value < 0) != (name == "steady_tps_loss") for value in baseline + enabled):
                raise ValueError(f"Invalid historical measurement sign for {name}")
            noise.append(max(baseline)-min(baseline))
            deltas.extend(e-b for b,e in zip(baseline, enabled))
        noise_max = max(noise)
        result[name] = {"median_delta_limit": finite(max(0, max(deltas)) + noise_max),
                        "baseline_range_limit": finite(2*noise_max)}
    return result


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def receipt_bytes(machine, reference):
    return encoded({"schema": 1, "identity": machine, "reference": reference})


def require_label(value, name):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", value)
            or value.lower() in {"unknown", "local"}):
        raise ValueError(f"Missing approved {name}")


def verify_identity(machine, runner, image, *, approved_host_cpu=None):
    # Import the paired harness constants only after evaluator/budget initialization.
    from performance import EXTRA_TABLES, JAVA_FLAGS, SEED, STEADY_SECONDS, TRIALS

    require_label(runner, "runner")
    require_label(image, "image")
    pins = load_dependencies()
    build = pins["build"]
    ram = positive_integer(machine["ram_kib"], "RAM")
    positive_integer(machine["cpu_count"], "CPU count")
    for key in ("cpu_model", "architecture"):
        if not isinstance(machine[key], str) or machine[key].strip().lower() in {"", "-", "unknown", "local", "n/a"}:
            raise ValueError(f"Missing controlled {key}")
    if not re.fullmatch(rf"Temurin-{build['java']}(?:\.[0-9]+)*\+[0-9]+", machine["java_version"]):
        raise ValueError("Invalid controlled JVM")
    if not re.fullmatch(r"[a-f0-9]{64}", machine["fixture_sha256"]):
        raise ValueError("Invalid controlled fixture")
    architecture = {"x86_64": "X64", "aarch64": "ARM64", "i686": "X86",
                    "armv7l": "ARM"}.get(machine["architecture"])
    if not architecture:
        raise ValueError("Unsupported runner architecture")
    mods = pins["mods"]
    mc = pins["paper"]["minecraft"]
    expected = {"runner_name": runner, "runner_image": image, "runner_environment": "self-hosted",
                "runner_arch": architecture, "ram_gib_rounded": round(ram / 1048576),
                "measurement_schema": MEASUREMENT_SCHEMA, "paired_evidence_schema": EVIDENCE_SCHEMA,
                "paper_build": pins["paper"]["build"], "upstream": build["upstream_revision"],
                "gradle_version": build["gradle"], "java_flags": JAVA_FLAGS, "tick_target": 20,
                "trials": TRIALS, "steady_seconds": STEADY_SECONDS, "seed": SEED,
                "extra_tables": EXTRA_TABLES, "rss_sample_seconds": 0.2, "client_heap": "512m/2g",
                "client_launch_mode": "prepared-java",
                "jei": mods["jei"]["filename"].removeprefix(f"jei-{mc}-fabric-").removesuffix(".jar"),
                "mezz_config": mods["mezz"]["filename"].removeprefix(f"mezz_config-{mc}-fabric-").removesuffix(".jar"),
                "jrei_proxy": mods["jrei"]["filename"].removeprefix("jreiproxyserver-").removesuffix(".jar"),
                **{k: build[k] for k in ("ali", "aci", "fabric_loader", "fabric_api")}}
    if approved_host_cpu is not None:
        if (machine["architecture"] != "aarch64" or machine["cpu_model"] != approved_host_cpu
                or approved_host_cpu.strip() != approved_host_cpu or not approved_host_cpu.isprintable()):
            raise ValueError("Invalid owner-attested ARM host CPU")
        expected.update(cpu_model_source="owner-attested-host", lscpu_cpu_model="-")
    variable = {"cpu_count", "cpu_model", "architecture", "ram_kib", "java_version", "fixture_sha256"}
    require_same({key: value for key, value in machine.items() if key not in variable},
                 expected, "Controlled machine or trial design")


def provenance(repository, run_id, attempt, *, controller_sha=None, candidate=None):
    positive_integer(run_id, "workflow run")
    positive_integer(attempt, "workflow attempt")
    run_url = f"https://github.com/{repository}/actions/runs/{run_id}/attempts/{attempt}"
    if controller_sha is None:
        if not re.fullmatch(r"[a-zA-Z0-9-]+/LootProxyServer", repository):
            raise ValueError("Invalid reference repository")
        return {"repository_id": REPOSITORY_ID, "workflow_ref": f"{repository}/{WORKFLOW}",
                "run_url": run_url}
    if (repository != CONTROLLER_REPOSITORY or controller_sha == candidate
            or not all(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40}", sha)
                       for sha in (controller_sha, candidate))):
        raise ValueError("Invalid private controller or public checkout")
    return {"repository_id": CONTROLLER_ID, "workflow_sha": controller_sha, "run_url": run_url,
            "workflow_ref": f"{repository}/{CONTROLLER_WORKFLOW}@refs/heads/main",
            "source": {"repository": PUBLIC_REPOSITORY, "repository_id": REPOSITORY_ID,
                       "ref": "refs/heads/main", "sha": candidate}}


def validate_budget(budget, runner, image, candidate=None, *, controller_sha=None, approved_host_cpu=None):
    """Check reviewed provenance, pinned design and reference independence before calibration."""
    if (type(budget["schema"]) is not int or budget["schema"] != 1 or budget["runner_name"] != runner
            or not isinstance(budget["profiles"], list) or len(budget["profiles"]) != 1):
        raise ValueError("Expected one reviewed machine profile for the approved runner and image")
    profile = budget["profiles"][0]
    machine = profile["identity"]
    if controller_sha is None and approved_host_cpu is not None:
        raise ValueError("Host attestations require a private reference controller")
    verify_identity(machine, runner, image, approved_host_cpu=approved_host_cpu)
    thresholds = limits(profile)
    seen_samples = set()
    for entry in profile["references"]:
        ref = entry.copy()
        digest = ref.pop("reference_sha256")
        if candidate == ref["candidate"]:
            raise ValueError("Candidate cannot calibrate itself")
        # Public certification never supplies a private reference controller pin.
        if controller_sha is None and ("workflow_sha" in ref or "source" in ref):
            raise ValueError("Private references cannot certify a candidate")
        expected = provenance(ref["repository"], ref["run_id"], ref["run_attempt"],
                              controller_sha=controller_sha, candidate=ref["candidate"])
        require_same({key: ref[key] for key in expected}, expected, "Reference workflow")
        hashes = ref["evidence_sha256"]
        if (set(hashes) != set(PAIRED_FILES) or
                any(not re.fullmatch(r"[a-f0-9]{64}", value)
                    for value in [*hashes.values(), ref["build_manifest_sha256"]])):
            raise ValueError("Missing or invalid reference digests")
        samples = tuple(hashes[name] for name in PAIRED_FILES if name.endswith(".tsv"))
        if samples in seen_samples:
            raise ValueError("Duplicate raw reference series")
        seen_samples.add(samples)
        maxima = ref["reload_check"]["worst_ticks_ms"]
        if set(maxima) != set(PAIRED_TRIALS) or any(finite(v) < 0 for v in maxima.values()):
            raise ValueError("Missing or invalid reload measurements")
        require_same(ref["reload_check"], reload_check({k: maxima[k] for k in PAIRED_TRIALS}), "Reload diagnostic")
        if hashlib.sha256(receipt_bytes(machine, ref)).hexdigest() != digest:
            raise ValueError("Reviewed reference digest does not match profile or measurements")
    return thresholds


def apply_budget(result, env, budget):
    if result["status"] in {"invalid", "regression"}:
        return result
    try:
        if budget["schema"] != 1 or not budget["profiles"]:
            raise ValueError("Unsupported or empty budget")
        # Keep the checked-in lifetime budget readable for historical audits.
        # Its identity and input series cannot calibrate a common-stage peak.
        if all("measurement_schema" not in profile["identity"] for profile in budget["profiles"]):
            for profile in budget["profiles"]:
                reference_limits(profile, LEGACY_METRICS)
            return {**result, "status": "uncalibrated", "reason": "Legacy lifetime RSS budget"}
        profile = budget["profiles"][0]
        thresholds = validate_budget(budget, budget["runner_name"], profile["identity"]["runner_image"])
        return {**result, **_statistics(result, env, budget, thresholds)}
    except VALIDATION_ERRORS as error:
        return {**result, "status": "invalid", "reason": str(error)}


def _statistics(result, env, budget, thresholds, *, host_cpu=None):
    """Use the same diagnostics, limits and decision order for both paths."""
    profile = budget["profiles"][0]
    try:
        actual = controlled_identity(env)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        return {"status": "uncalibrated", "reason": "Missing comparable runner identity"}
    if host_cpu is not None and actual["architecture"] == "aarch64" and actual["cpu_model"] == "-":
        actual.update(cpu_model_source="owner-attested-host", lscpu_cpu_model="-", cpu_model=host_cpu)
    try:
        require_same(actual, profile["identity"], "Candidate machine or workload")
    except ValueError:
        return {"status": "uncalibrated", "reason": "No matching historical runner identity",
                "runner_identity": actual}
    if any(env["candidate"] == r["candidate"] or env.get("run_id") == str(r["run_id"])
           for r in profile["references"]):
        return {"status": "uncalibrated", "reason": "Candidate cannot calibrate itself"}
    if result.get("measurement_schema") != MEASUREMENT_SCHEMA or set(result["paired"]) != METRIC_NAMES:
        raise ValueError("Missing paired measurements")
    noise = [name for name, row in result["paired"].items()
             if finite(row["baseline_range"]) > thresholds[name]["baseline_range_limit"]]
    regressions = [name for name, row in result["paired"].items()
                   if finite(row["median_delta"]) > thresholds[name]["median_delta_limit"]]
    evidence = {"runner_identity": actual, "budget_schema": budget["schema"],
                "historical_runs": [r["run_id"] for r in profile["references"]],
                "thresholds": thresholds, "noisy_metrics": noise, "regression_metrics": regressions}
    if noise or "Baseline exhausted" in result["reason"]:
        return {**evidence, "status": "noisy", "reason": "Baseline variability exceeds historical allowance"}
    if regressions:
        return {**evidence, "status": "regression", "reason": "Paired overhead exceeds historical allowance"}
    return {**evidence, "status": "pass", "reason": "Operational and calibrated paired limits satisfied"}


def _private_limits(budget, runner, image, candidate, reference_controller, host_cpu):
    if (candidate == reference_controller or
            not all(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40}", sha)
                    for sha in (candidate, reference_controller))):
        raise ValueError("Expected distinct private reference controller and public candidate SHAs")
    return validate_budget(budget, runner, image, candidate, controller_sha=reference_controller,
                           approved_host_cpu=host_cpu)


def private_preflight(budget, *, runner, image, candidate, reference_controller, host_cpu):
    """Validate an independently reviewed private budget for a non-publishing dry run."""
    try:
        _private_limits(budget, runner, image, candidate, reference_controller, host_cpu)
    except VALIDATION_ERRORS as error:
        raise ValueError(f"Private dry run unavailable: {error}") from error
    return budget


def apply_private_budget(result, env, budget, *, runner, image, candidate, reference_controller, host_cpu):
    """Calibrate a fresh replay_evaluation without granting public certification authority."""
    try:
        operational = result["operational"]
        if operational["status"] not in {"pass", "fail", "invalid"} or not isinstance(operational["reason"], str):
            raise ValueError("Invalid operational outcome")
    except VALIDATION_ERRORS:
        return invalid_pair("Missing or invalid operational evidence", candidate)
    if operational["status"] == "invalid":
        return split_evaluation(result, env)
    try:
        thresholds = _private_limits(budget, runner, image, candidate, reference_controller, host_cpu)
        require_same(result, split_evaluation(result, env), "Uncalibrated paired replay")
        if (result["candidate"] != candidate or env["candidate"] != candidate or env["checkout"] != candidate
                or env["concurrency"] is not None or result["harness"]["status"] != "pass"):
            raise ValueError("Expected the uncalibrated paired replay for this candidate")
        if (not all(re.fullmatch(r"[1-9][0-9]*", env[field]) for field in ("run_id", "run_attempt"))
                or any(env["run_id"] == str(r["run_id"]) for r in budget["profiles"][0]["references"])):
            raise ValueError("Expected a candidate run independent of the references")
        statistical = _statistics(result, env, budget, thresholds, host_cpu=host_cpu)
    except VALIDATION_ERRORS as error:
        statistical = {"status": "invalid", "reason": str(error)}
    return finalize_pair({**result, "statistical": statistical})
