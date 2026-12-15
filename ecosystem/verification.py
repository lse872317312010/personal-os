"""Independent closed-form acceptance for the reviewed zero-speed fixture."""
import math

from .core import require

TOLERANCE_A = 1e-8


def verify(evidence, output):
    # Frozen reference independent of the simulator and its summary.
    r, inductance, dt = 0.3, 0.0008, 1e-5
    require(output["model"] == dict(stator_resistance_ohm=r, d_inductance_h=inductance,
            q_inductance_h=inductance, flux_linkage_wb=0.03, pole_pairs=7, inertia_kg_m2=0.0002,
            viscous_friction_nms=1e-5) and output["step_s"] == dt, "wrong reference model")
    require(len(output["cases"]) == len(evidence["frames"]) == 2, "incomplete cases")
    summaries = []
    for frame, case in zip(evidence["frames"], output["cases"], strict=True):
        on = frame["high_ms"] / 1000
        period = frame["period_ms"] / 1000
        require(case["frame"] == frame["id"] and 0 < on < period <= 0.1 and
                frame["duty_pct"] * frame["period_ms"] == 100 * frame["high_ms"] and
                len(case["trace"]) == round(period / dt) + 1, "invalid case coverage")
        worst = 0.0
        for n, row in enumerate(case["trace"]):
            require(len(row) == 6 and all(type(x) in (int, float) and math.isfinite(x)
                                          for x in row), "invalid trajectory")
            t, current, *zero_axes = row
            require(abs(t - n * dt) <= 1e-12 and max(map(abs, zero_axes)) <= 1e-12,
                    "time, q-axis, speed, angle or torque mismatch")
            expected = -math.expm1(-r * min(t, on) / inductance) / r
            expected *= math.exp(-r * max(0, t - on) / inductance)
            worst = max(worst, abs(current - expected))
        require(worst <= TOLERANCE_A, "current outside analytic bound", 4)
        summaries.append(dict(frame_s=frame["at_s"], period_ms=frame["period_ms"],
                              duty_pct=frame["duty_pct"], final_id_a=case["trace"][-1][1],
                              max_error_a=worst, points=len(case["trace"])))
    return dict(cases=summaries, tolerance_a=TOLERANCE_A, scope="simulation")


def replay(registry, ref):
    asset = registry.get("asset", ref)
    require(asset["kind"] == "experiment" and asset["verification"] == "verified" and
            len(asset["dependencies"]) == 1, "not a verified pulse study", 4)
    evidence = registry.payload(asset["dependencies"][0])
    result = registry.payload(ref)
    check = verify(evidence, result["output"])
    require(check == result["check"], "verification report mismatch", 4)
    return check
