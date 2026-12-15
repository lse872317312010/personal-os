"""Optional offline comparison of synthetic 5 ms pulses using OEAL's actual PMSM model."""
import argparse
import json
from itertools import pairwise
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from ecosystem import archive, oeal
from ecosystem.core import Error, decode, digest, require

FIXTURE_SHA = "19c0806fed7a6c9abafcd5381f1df8c4552c18c7e885eebcfb13b09348789822"
STEPS = (1e-5, 5e-6, 2.5e-6)
RESOLUTION_A = 1e-5
FLUX_LIMITS = (2e-8, 2e-8, 2e-7, 2e-9, 2e-8)


def trace(api, motor, pieces, speed, dt):
    state = api.PMSMState(mechanical_speed_rad_s=speed)
    r, inductance = motor.stator_resistance_ohm, motor.d_inductance_h
    blocks = []
    offset = start_a = work = rl_error = 0.
    for ms, volts in pieces:
        part = api.simulate(motor, api.PMSMInput(vd_v=volts), ms / 1000, dt, state)
        t, s = part.times_s, part.states
        require(np.array_equal(s[0], state.as_array()), "discontinuous segment")
        block = np.column_stack((offset + t, s, part.torque_nm))
        blocks.append(block[1:] if blocks else block)
        offset += ms / 1000
        state = api.PMSMState.from_array(s[-1])
        i, q, w = s[:, 0], s[:, 1], s[:, 2]
        if not speed:
            exact = start_a - (volts / r - start_a) * np.expm1(-r * t / inductance)
            rl_error = max(rl_error, float(np.max(np.abs(i - exact))))
            start_a = exact[-1]
        # Segment-wise Simpson quadrature uses the correct voltage on each side of an edge.
        power = 1.5 * (volts * i - r * (i * i + q * q)) - motor.viscous_friction_nms * w * w
        require(len(power) % 2 == 1, "incomplete Simpson pair")
        work += dt / 3 * (power[0] + power[-1] + 4 * power[1:-1:2].sum() + 2 * power[2:-1:2].sum())
    rows = np.vstack(blocks)  # time, id, iq, mechanical speed, mechanical angle, torque
    times = np.arange(round(.005 / dt) + 1) * dt
    require(rows.shape == (len(times), 6) and np.isfinite(rows).all()
            and np.max(np.abs(rows[:, 0] - times)) <= 1e-14, "invalid OEAL trace")
    torque = 1.5 * motor.pole_pairs * motor.flux_linkage_wb * rows[:, 2]
    require(np.max(np.abs(torque - rows[:, 5])) <= 1e-12, "torque mismatch")
    if not speed:
        require(rl_error <= 1e-8 and not rows[:, 2:].any(), "rest RL mismatch")
    i, q, w = rows[-1, 1:4]
    energy = .75 * inductance * (i * i + q * q) + .5 * motor.inertia_kg_m2 * (w * w - speed * speed)
    return rows, rl_error, float(abs(energy - work))


def check_grids(grids, speed):
    differences = []
    for coarse, fine in pairwise(grids):
        delta = np.max(np.abs(coarse[:, 1:] - fine[::2, 1:]), axis=0)
        require(np.all(delta <= [1e-6, 1e-6, 1e-5, 1e-7, 1e-6]), "grid mismatch")
        differences.append(delta[:2])
    first, second = differences
    if speed:
        require(np.all(first > 0) and np.all(first >= 8 * second), "current convergence")
    return float(max(first.max(), second.max()))


def stationary_flux(motor, pieces, speed):
    """Independent reference in stationary alpha/beta coordinates for equal d and q inductances."""
    try:
        from scipy.integrate import solve_ivp
    except ImportError as exc:
        raise Error("--check-flux requires SciPy") from exc
    pole_pairs, magnet = motor.pole_pairs, motor.flux_linkage_wb
    state = (magnet, 0., speed, 0.)
    times = np.linspace(0., .005, 2001)
    start = 0
    parts = []

    def derivative(t, y, volts):
        flux = complex(y[0], y[1])
        angle = pole_pairs * y[3]
        rotor = complex(math.cos(angle), math.sin(angle))
        current = (flux - magnet * rotor) / motor.d_inductance_h
        change = volts * rotor - motor.stator_resistance_ohm * current
        torque = 1.5 * pole_pairs * (flux.conjugate() * current).imag
        accel = (torque - motor.viscous_friction_nms * y[2]) / motor.inertia_kg_m2
        return change.real, change.imag, accel, y[2]

    for ms, volts in pieces:
        end = start + round(ms / 1000 / STEPS[-1])
        sample = times[start + int(start > 0):end + 1]
        run = solve_ivp(derivative, (times[start], times[end]), state, args=(volts,),
                        t_eval=sample, method="DOP853", atol=2e-16, rtol=8e-14, max_step=2.5e-5)
        require(run.success and np.array_equal(run.t, sample), "stationary flux integration")
        state = run.y[:, -1]
        parts.append(run.y)
        start = end
    x, y, w, theta = np.concatenate(parts, axis=1)
    flux = x + 1j * y
    rotor = np.exp(1j * pole_pairs * theta)
    current = (flux - magnet * rotor) / motor.d_inductance_h
    dq = current * rotor.conj()
    torque = 1.5 * pole_pairs * (x * current.imag - y * current.real)
    return np.column_stack((times, dq.real, dq.imag, w, theta, torque))


def resolved_order(ends):
    order = sorted(ends, key=lambda name: ends[name][-1])
    for left, right in pairwise(order):
        require(np.all(ends[right] - ends[left] > RESOLUTION_A), "unresolved endpoint order")
    return order


def compare(api, sample, *, check_flux=False):
    motor = api.MotorParameters(**sample["model"])
    require(motor.d_inductance_h == motor.q_inductance_h, "expected equal inductances")
    rows = []
    checked = 0
    comparisons = []
    max_fixture = max_grid = max_energy = max_rl = 0.
    for frame, original in zip(sample["evidence"]["frames"], sample["traces"], strict=True):
        high, duty = frame["high_ms"], frame["duty_pct"]
        patterns = {"front": [(high, 1.), (5 - high, 0.)], "constant": [(5, duty / 100)],
                    "back": [(5 - high, 0.), (high, 1.)]}
        for speed in (0., 100., 200., 300., 400.):
            ends = {}
            for name, pieces in patterns.items():
                require(sum(ms * v for ms, v in pieces) == high, "unequal volt seconds")
                runs = [trace(api, motor, pieces, speed, dt) for dt in STEPS]
                grids, errors, residuals = zip(*runs, strict=True)
                max_rl = max(max_rl, *errors)
                max_energy = max(max_energy, residuals[-1])
                require(residuals[-1] <= 1e-7, "energy balance")
                max_grid = max(max_grid, check_grids(grids, speed))
                ends[name] = np.array([grid[-1, 1] for grid in grids])
                if check_flux:
                    reference = stationary_flux(motor, pieces, speed)
                    for grid, step in zip(grids, STEPS, strict=True):
                        ref = reference[::round(step / STEPS[-1])]
                        require(np.max(np.abs(grid[:, 0] - ref[:, 0])) <= 1e-14, "time mismatch")
                        delta = np.max(np.abs(grid[:, 1:] - ref[:, 1:]), axis=0)
                        passed = bool(np.all(delta < FLUX_LIMITS))
                        comparisons.append(dict(duty_pct=duty, initial_mechanical_rad_s=speed,
                                                pattern=name, step_s=step, points=len(grid),
                                                max_errors=delta.tolist(), passed=passed))
                        if step == STEPS[-1]:
                            require(passed, "finest mesh disagrees with stationary flux")
                    ends[name] = np.append(ends[name], reference[-1, 1])
                if name == "front":
                    front = grids[-1]
                    if not speed:
                        dt, di = np.max(np.abs(grids[0][:, :2] - original), axis=0)
                        require(dt <= 1e-14 and di <= 1e-8, "synthetic baseline mismatch")
                        max_fixture = max(max_fixture, float(di))
                        checked += len(original)
            require(np.all(ends["front"] * (-1 if speed else 1) > RESOLUTION_A), "unresolved front sign")
            early = front[round(.001 / STEPS[-1])]
            rows.append(dict(duty_pct=duty, initial_mechanical_rad_s=speed,
                             ascending_end_id=resolved_order(ends),
                             end_id_a={key: float(value[len(STEPS)-1]) for key, value in ends.items()},
                             front_1ms_id_a=float(early[1]), front_1ms_mechanical_rad_s=float(early[3]),
                             front_end_iq_a=float(front[-1, 2]),
                             front_end_mechanical_rad_s=float(front[-1, 3]),
                             front_end_torque_nm=float(front[-1, 5])))
    require(checked == 1002, "incomplete fixture")
    return dict(oeal=oeal.REV, python=sys.version.split()[0], numpy=np.__version__, step_s=STEPS,
                fixture_points=checked, max_fixture_error_a=max_fixture, max_rl_error_a=max_rl,
                max_grid_current_difference_a=max_grid, max_fine_energy_residual_j=max_energy,
                cases=rows, reported_step_s=STEPS[-1],
                stationary_flux=dict(limits=FLUX_LIMITS, runs=comparisons) if check_flux else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oeal", type=Path, required=True)
    parser.add_argument("--check-flux", action="store_true", help="also check all points with SciPy")
    args = parser.parse_args()
    root = args.oeal
    raw = Path(__file__).with_name("synthetic_5ms_linux.json").read_bytes().replace(b"\r\n", b"\n")
    require(digest(raw) == FIXTURE_SHA, "unexpected public fixture")
    sample = decode(raw)
    with tempfile.TemporaryDirectory() as tmp:
        for name, sha in oeal.FILES.items():
            data = archive.blob(root, oeal.REV, name, 10)
            require(digest(data) == sha, "unreviewed OEAL file")
            dest = Path(tmp) / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        config = decode((Path(tmp) / "examples/pmsm_step.json").read_bytes())
        require(config["model"] == sample["model"] and config["simulation"]["step_s"]
                == sample["step_s"] == STEPS[0], "fixture and model disagree")
        src = Path(tmp).resolve() / "src"
        sys.path.insert(0, str(src))
        try:
            from oeal.models import pmsm
            require(Path(pmsm.__file__).resolve() == src / "oeal/models/pmsm.py", "wrong OEAL")
            result = compare(pmsm, sample, check_flux=args.check_flux)
        finally:
            sys.path.pop(0)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Error as exc:
        sys.exit(str(exc))
    except (OSError, subprocess.SubprocessError):
        sys.exit("cannot read the local fixture or pinned OEAL files")
