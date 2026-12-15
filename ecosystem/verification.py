"""Independent closed-form acceptance for the reviewed zero-speed fixture."""
import math

from .core import Catalog, encode, require
from .oeal import FILES, REV

TOLERANCE_A = 1e-8
FRAME_CONDITIONS = "仅核对归档记录与媒体摘要，未重做 OCR"
PULSE_CONDITIONS = "全零初态，d 轴假设先 1 V 后 0 V，q 轴与负载为零。非硬件实测。"


def check_motor(output):
    # Frozen reference independent of the simulator and its summary.
    r, inductance, dt = 0.3, 0.0008, 1e-5
    require(output["model"] == dict(stator_resistance_ohm=r, d_inductance_h=inductance,
            q_inductance_h=inductance, flux_linkage_wb=0.03, pole_pairs=7, inertia_kg_m2=0.0002,
            viscous_friction_nms=1e-5) and output["step_s"] == dt, "wrong reference model")
    return r, inductance, dt


def measured(row, time):
    require(len(row) == 6 and all(type(x) in (int, float) and math.isfinite(x)
                                  for x in row), "invalid trajectory")
    t, current, *zero_axes = row
    require(abs(t - time) <= 1e-12 and max(map(abs, zero_axes)) <= 1e-12,
            "time, q-axis, speed, angle or torque mismatch")
    return t, current


def check_layout(evidence, output):
    check_motor(output)
    require(len(output["cases"]) == len(evidence["frames"]) == 2, "incomplete cases")
    first, second = evidence["frames"]
    require(first["at_s"] < second["at_s"] and first["id"] != second["id"] and
            first["period_ms"] == second["period_ms"] and first["duty_pct"] != second["duty_pct"]
            and first["media_sha256"] == second["media_sha256"], "unpaired pulse cases", 4)


def verify_case(frame, case, output):
    r, inductance, dt = check_motor(output)
    require(all(type(frame[k]) is int and frame[k] >= 0
                for k in ("at_s", "high_ms", "period_ms", "duty_pct")), "invalid timing")
    on = frame["high_ms"] / 1000
    period = frame["period_ms"] / 1000
    require(case["frame"] == frame["id"] and 0 < on < period <= 0.1 and
            frame["duty_pct"] * frame["period_ms"] == 100 * frame["high_ms"] and
            len(case["trace"]) == round(period / dt) + 1, "invalid case coverage")
    worst = 0.0
    for n, row in enumerate(case["trace"]):
        t, current = measured(row, n * dt)
        expected = -math.expm1(-r * min(t, on) / inductance) / r
        expected *= math.exp(-r * max(0, t - on) / inductance)
        worst = max(worst, abs(current - expected))
    require(worst <= TOLERANCE_A, "current outside analytic bound", 4)
    return dict(frame_s=frame["at_s"], period_ms=frame["period_ms"],
                duty_pct=frame["duty_pct"], final_id_a=case["trace"][-1][1],
                max_error_a=worst, points=len(case["trace"]))


def verify(evidence, output):
    check_layout(evidence, output)
    summaries = [verify_case(frame, case, output) for frame, case in
                 zip(evidence["frames"], output["cases"], strict=True)]
    return dict(cases=summaries, tolerance_a=TOLERANCE_A, scope="simulation")


def check_result(evidence, result):
    require(result["revision"] == REV and result["files"] == FILES, "model pin mismatch", 4)
    return match_report(result["check"], verify(evidence, result["output"]))


def match_report(saved, check):
    # libm can round exp/expm1 differently. Both measurements must meet the
    # original limit. Allow rounding only when comparing the two error reports.
    require(len(saved["cases"]) == 2, "incomplete verification", 4)
    cases = []
    for old, current in zip(saved["cases"], check["cases"], strict=True):
        error = old["max_error_a"]
        require(type(error) in (float, int) and 0 <= error <= TOLERANCE_A and
                abs(error - current["max_error_a"]) <= 1e-14, "verification error mismatch", 4)
        cases.append(dict(old, max_error_a=current["max_error_a"]))
    require(encode(check) == encode(dict(saved, cases=cases)), "verification report mismatch", 4)
    return check


def manifests(registry, ref):
    """Check the two versioned references without opening either payload."""
    asset = registry.get("asset", ref)
    require(asset["id"] == "pwm.pulse" and asset["kind"] == "experiment" and
            asset["verification"] == "verified" and asset["project"] == "open-engineering-agent-lab"
            and asset["conditions"] == PULSE_CONDITIONS and asset["source"] == REV + ":examples/pmsm_step.json" and
            len(asset["dependencies"]) == 1, "not a verified pulse study", 4)
    parent = asset["dependencies"][0]
    source = registry.get("asset", parent)
    require(source["id"] == "pwm.frames" and source["kind"] == "evidence" and
            source["conditions"] == FRAME_CONDITIONS and
            source["verification"] == "verified" and not source["dependencies"],
            "invalid frame reference", 4)
    return asset, source


def available(registry, fresh, source):
    """Both the captured and the current project registration must allow local reuse."""
    return all(index.projects.get(source["project"], {}).get("level") in ("L2", "L3")
               for index in (registry, fresh))


def require_source(registry, source):
    require(available(registry, Catalog(registry.home), source), "source unavailable", 4)


def load_pulse(registry, ref):
    """Check again just before reading stored evidence, including after a claim."""
    asset, source = manifests(registry, ref)
    require_source(registry, source)
    parent = asset["dependencies"][0]
    evidence = registry.payload(parent)
    require(evidence["index"] == "data/evidence.jsonl" and
            source["source"] == evidence["revision"] + ":" + evidence["index"],
            "frame source mismatch", 4)
    result = registry.payload(ref)
    require(result["revision"] == REV and result["files"] == FILES, "model pin mismatch", 4)
    check_layout(evidence, result["output"])
    return asset, source, evidence, result


def inspect_pulse(registry, ref):
    """Recheck stored inputs and every sample without a checkout or model process."""
    asset, source, evidence, result = load_pulse(registry, ref)
    return asset, source, evidence, check_result(evidence, result)


def replay(registry, ref):
    return inspect_pulse(registry, ref)[-1]
