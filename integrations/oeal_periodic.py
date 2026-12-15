"""Derive a periodic limit from a rechecked zero-speed pulse without running a solver."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import handoff, oeal
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, digest, directory, encode, require
from ecosystem.reuse import reuse
from ecosystem.verification import PULSE_CONDITIONS, TOLERANCE_A
from integrations.oeal_compare import MODEL, PROJECT, link_original

METHOD = "pos.pulse-periodic/1"
SCOPE = ("将同一周期无限重复，d 轴 1 V 和 0 V，恒定组电压等于占空比乘以 1 V。"
         "零速、q 轴和负载为零。末值在同一周期边界采样，均值与有效值取完整周期。")
LIMITS = ["归档来源未独立认证", "无实际开关、负载、发热或真机结论"]
R, L = 0.3, 0.0008


def periodic(case):
    """An affine one-period map. The saved zero-state response is its intercept."""
    ms, high_ms, percent = case["period_ms"], case["high_ms"], case["duty_pct"]
    require(all(type(x) is int for x in (ms, high_ms, percent)) and
            0 < high_ms < ms <= 100 and percent * ms == high_ms * 100,
            "unexpected pulse timing", 4)
    t, h, d = ms / 1000, high_ms / 1000, percent / 100
    first = case["final_id_a"]
    require(type(first) in (int, float) and math.isfinite(first), "invalid initial response", 4)
    decay = R / L
    low = first / -math.expm1(-decay * t)
    high = low * math.exp(-decay * h) - math.expm1(-decay * h) / R
    mean = d / R
    swing = high - low
    require(0 <= low < mean < high <= 1 / R + TOLERANCE_A and
            abs(high * math.exp(-decay * (t - h)) - low) <= TOLERANCE_A,
            "period boundary mismatch", 4)
    # Over a periodic orbit, R * integral(i^2) = integral(v*i). Voltage is
    # one volt during the high segment. Integrating L di/dt + R i = 1 gives:
    square = (d - L * swing / t) / R**2
    require(mean**2 <= square <= high**2, "inconsistent periodic energy", 4)
    rms = math.sqrt(square)
    return dict(frame_s=case["frame_s"], period_ms=ms, duty_pct=percent, first_front_end_a=first,
                front_end_a=low, back_end_a=high, common_mean_a=mean,
                pulse_peak_to_peak_a=swing, pulse_rms_a=rms,
                constant_end_a=mean, constant_rms_a=mean, constant_peak_to_peak_a=0.0,
                rms_above_constant_pct=100 * (rms / mean - 1))


def derive(basis):
    require(basis["schema"] == "pos.reuse/1" and basis["scope"] == "simulation"
            and basis["conditions"] == PULSE_CONDITIONS and basis["model"] == MODEL
            and basis["tolerance_a"] == TOLERANCE_A and len(basis["cases"]) == 2,
            "unexpected baseline model or coverage", 4)
    return dict(schema=METHOD, original=basis["asset"], original_receipt=basis["receipt"],
                source=basis["source"], source_revision=basis["source_revision"],
                commit=basis.get("commit"), projection_sha256=basis.get("sha256"),
                method="periodic_rl_limit", simulation_rerun=False, conditions=SCOPE,
                model=MODEL, resistance_ohm=R, inductance_h=L, unknowns=LIMITS,
                cases=[periodic(case) for case in basis["cases"]])


def register(reg, basis, result, key):
    require(reg.projects[PROJECT]["version"] == oeal.REV and
            reg.projects[PROJECT]["level"] in ("L2", "L3"), "model no longer registered", 4)

    def insert():
        parent = link_original(reg, basis)
        ref = reg._projection("pwm.periodic", PROJECT, "knowledge", "PWM 采样末值和周期稳态统计",
                              MODEL, SCOPE, [parent], result)
        rid = reg.receipt(dict(schema="pos.receipt/1", id="periodic-" + digest(encode(key)),
                               capability="oeal.periodic", version=oeal.REV, node="local", attempt=1,
                               execution="completed", verification="pending", scope="simulation",
                               result="已复核首周期并解析求值，未启动新仿真或设备",
                               artifacts=[ref, parent], failure=None, unknowns=LIMITS))
        return dict(asset=ref, dependency=parent, receipt=rid, verification="candidate")

    return reg.transaction(key, [METHOD, result], insert)


def main():
    parser = Parser(description=__doc__)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--ref")
    selector.add_argument("--query")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--from-git", type=Path)
    source.add_argument("--from-github", action="store_true")
    parser.add_argument("--commit", help="pin the Git source revision")
    parser.add_argument("--receipt", help="pin the original simulation execution")
    parser.add_argument("--key", help="also save a candidate to the local index")
    args = parser.parse_args()
    if args.from_github:
        from integrations.github.reuse import recover
        basis = recover(args.ref, args.query, args.commit, receipt_id=args.receipt)
    elif args.from_git is not None:
        basis = handoff.from_git(args.from_git, args.commit, args.ref, args.query, 30,
                                 receipt_id=args.receipt)
    else:
        require(args.commit is None, "--commit requires a Git source")
        reg = Registry(directory(True), readonly=True)
        try:
            basis = reuse(reg, ref=args.ref, query=args.query, receipt_id=args.receipt)
        finally:
            reg.db.close()
    data = derive(basis)
    saved = None
    if args.key is not None:
        reg = Registry(directory())
        try:
            saved = register(reg, basis, data, args.key)
        finally:
            reg.db.close()
    return dict(analysis=data, registration=saved, rechecked=basis["rechecked"],
                matches_catalog=basis["matches_catalog"])


if __name__ == "__main__":
    sys.exit(respond(main))
