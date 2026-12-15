"""Stitch fixed commands using the existing OEAL integrator."""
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
    def trace_for(pieces, step):
        state = PMSMState()
        rows = []
        offset = 0.0
        for ms, volts in pieces:
            trace = simulate(motor, PMSMInput(vd_v=volts), ms / 1000, step, state)
            skip = 1 if rows else 0
            rows.extend([[float(t + offset), *x.tolist(), float(torque)]
                         for t, x, torque in zip(trace.times_s[skip:], trace.states[skip:],
                                                 trace.torque_nm[skip:], strict=True)])
            state = PMSMState.from_array(trace.states[-1])
            offset += ms / 1000
        return rows

    cases = []
    for frame in json.loads(sys.stdin.buffer.read()):
        high, period = frame["high_ms"], frame["period_ms"]
        if sys.argv[1:] == ["--placement"]:
            for step in (dt, dt / 2):
                for mode, pieces in (
                    ("average", [(period, high / period)]),
                    ("back", [(period - high, 0.0), (high, 1.0)]),
                ):
                    cases.append(dict(frame=frame["id"], mode=mode, step_s=step,
                                      trace=trace_for(pieces, step)))
        else:
            cases.append(dict(frame=frame["id"],
                              trace=trace_for([(high, 1.0), (period - high, 0.0)], dt)))
    json.dump(dict(model=config["model"], step_s=dt, cases=cases, numpy=numpy.__version__,
                   python=sys.version.split()[0]), sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
