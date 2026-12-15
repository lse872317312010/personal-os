"""Stitch two constant commands using the existing OEAL integrator."""
import json
import sys
from pathlib import Path


def main():
    sys.path.insert(0, str(Path("src").resolve()))
    import numpy
    from oeal.models import MotorParameters, PMSMInput, PMSMState, simulate

    config = json.loads(Path("examples/pmsm_step.json").read_bytes())
    motor = MotorParameters(**config["model"])
    dt = config["simulation"]["step_s"]
    cases = []
    for frame in json.load(sys.stdin):
        state = PMSMState()
        rows = []
        high = frame["high_ms"]
        for ms, volts in [(high, 1.0), (frame["period_ms"] - high, 0.0)]:
            trace = simulate(motor, PMSMInput(vd_v=volts), ms / 1000, dt, state)
            skip = 1 if rows else 0
            offset = high / 1000 if rows else 0
            rows.extend([[float(t + offset), *x.tolist(), float(torque)]
                         for t, x, torque in zip(trace.times_s[skip:], trace.states[skip:],
                                                 trace.torque_nm[skip:], strict=True)])
            state = PMSMState.from_array(trace.states[-1])
        cases.append(dict(frame=frame["id"], trace=rows))
    json.dump(dict(model=config["model"], step_s=dt, cases=cases, numpy=numpy.__version__,
                   python=sys.version.split()[0]), sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
