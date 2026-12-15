"""Read-only comparison of approximations on one published synthetic B1 step."""
from math import cos, exp, expm1, sin, sqrt
from pathlib import Path

from ecosystem.core import decode, digest, encode, require

BATCHES = {
    "edge": (760., 775., 777., 778., 779., 780., 781., 782., 782.4, 782.41, 783., 800.),
    "supplement": (770.25, 775.5, 779.5, 779.75, 779.8, 779.81, 779.825, 779.85, 780.5, 782.405, 784., 810.),
    # Selected after seeing the preceding results, never part of the blind comparison.
    "targeted": (779.8075,),
}
SUMMARY = Path(__file__).with_suffix(".json")
SHA256 = "8b9f94637ccfb8d9e7ad6eb630613184b96e21523b73b87340c1e100957f1450"


def _estimates(b):
    """Four deadline estimates in A. See docs/OEAL_B1.md for the reduced equations."""
    resistance, inductance, period = .3, .0008, .00005
    poles, flux, inertia, drag = 7, .03, .002, .00001
    rate = resistance / inductance
    gamma = 1.5 * (poles * flux)**2 / (inertia * inductance)
    frequency = sqrt(gamma - rate**2 / 4)
    decay = exp(-rate * period / 2)
    wave = sin(frequency * period) / frequency
    c = decay * (cos(frequency * period) - rate * wave / 2)
    d = decay * wave / inductance
    ramp = (1 - c - resistance * d) / gamma
    a = exp(-rate * period)
    g = (1 - a) / resistance
    frozen = frozen_z = q = z = omega = correction = correction_z = 0.
    for _ in range(100):
        # The PI output includes the integral of the current error sample.
        frozen_z += resistance * b * period * (5 - frozen)
        frozen = a * frozen + g * (inductance * b * (5 - frozen) + frozen_z)
        z += resistance * b * period * (5 - q)
        next_q = c * q + d * (inductance * b * (5 - q) + z)
        # First-order voltage projection and drag around the uncorrected step.
        slope = omega**2 * q + (drag / inertia) * (flux / inductance) * omega
        correction_z -= resistance * b * period * correction
        correction = c * correction + d * (correction_z - inductance * b * correction) + ramp * slope
        omega += 1.5 * poles**2 * flux * period * (q + next_q) / (2 * inertia)
        q = next_q
    return dict(continuous=-5 * expm1(-.005 * b), sampled=frozen, emf=q, projected=q + correction)


def review(goal, source):
    data = decode(SUMMARY.read_bytes())
    require(digest(encode(data)) == SHA256 and data["goal_sha256"] == goal
            and data["source_commit"] == source, "wrong B1 summary or source", 4)
    cases = []
    for group, rates in BATCHES.items():
        require(tuple(row[0] for row in data[group]) == rates, "different B1 proposals", 4)
        for row in data[group]:
            case = dict(zip(data["columns"], row, strict=True))
            values = _estimates(case["bandwidth_per_s"])
            cases.append(dict(case, batch=group, margin_ua=(case["iq_at_6ms_a"] - 4.9) * 1e6,
                              estimated_margin_ua={k: (v - 4.9) * 1e6 for k, v in values.items()},
                              disagreements=[k for k, v in values.items()
                                             if (4.9 <= v <= 5.1) != case["passed"]]))
    return dict(study="review", source_commit=source, goal_sha256=goal, summary_sha256=SHA256,
                tracking_rate_per_s=data["tracking_rate_per_s"], cases=cases,
                scope="simulation", evidence_level="model_simulated", origin="published_summary",
                simulation_rerun=False, raw_samples_checked=False, session_reauthenticated=False)
