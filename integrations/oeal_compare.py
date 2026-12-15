"""Reuse a verified front pulse. Simulate only the two new waveforms in OEAL."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import handoff, oeal
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, digest, directory, encode, require
from ecosystem.reuse import reuse
from ecosystem.verification import PULSE_CONDITIONS, TOLERANCE_A, check_motor, measured

PROJECT = "open-engineering-agent-lab"
MODEL = oeal.REV + ":examples/pmsm_step.json"
CONDITIONS = ("零初态、q 轴与负载为零。保持单周期伏秒，比较前置 1 V 脉冲、"
              "恒定平均电压和后置 1 V 脉冲。仅限该模型的周期末 d 轴电流。")
LIMITS = ["未独立认证归档来源", "实际开关、负载、真机及长期行为未知"]
METHOD = "pos.pulse-placement/1"


def assess(basis, output):
    """Independent RL responses at both resolutions, including all zero axes."""
    require(basis["schema"] == "pos.reuse/1" and basis["model"] == MODEL and
            basis["conditions"] == PULSE_CONDITIONS and basis["scope"] == "simulation" and
            len(basis["cases"]) == 2 and len(output["cases"]) == 8, "wrong scope or coverage", 4)
    r, inductance, dt = check_motor(output)
    observed = iter(output["cases"])
    findings = []
    for original in basis["cases"]:
        period = original["period_ms"] / 1000
        duty = original["duty_pct"] / 100
        high = original["high_ms"] / 1000
        front = original["final_id_a"]
        require(0 < high < period <= 0.1 and abs(period * duty - high) <= 1e-12 and
                abs(front + math.expm1(-r * high / inductance) *
                    math.exp(-r * (period - high) / inductance) / r) <= TOLERANCE_A,
                "invalid front pulse", 4)
        resolutions = []
        for step in (dt, dt / 2):
            values = {}
            for mode in ("average", "back"):
                case = next(observed)
                rows = case["trace"]
                require(case["frame"] == original["evidence_id"] and case["step_s"] == step
                        and case["mode"] == mode and len(rows) == round(period / step) + 1,
                        "wrong comparison case", 4)
                worst = 0.0
                for n, row in enumerate(rows):
                    t = n * step
                    _, current = measured(row, t)
                    if mode == "average":
                        expected = -duty * math.expm1(-r * t / inductance) / r
                    else:
                        elapsed = max(0.0, t - period * (1 - duty))
                        expected = -math.expm1(-r * elapsed / inductance) / r
                    worst = max(worst, abs(current - expected))
                require(worst <= TOLERANCE_A, "analytic check failed", 4)
                values[mode] = dict(final_id_a=rows[-1][1], max_error_a=worst, points=len(rows))
            resolutions.append(dict(step_s=step, **values))
        for mode in ("average", "back"):
            a, b = (v[mode]["final_id_a"] for v in resolutions)
            require(abs(a - b) <= 2 * TOLERANCE_A, "refinement mismatch", 4)
        average = resolutions[0]["average"]["final_id_a"]
        back = resolutions[0]["back"]["final_id_a"]
        findings.append(dict(frame_s=original["frame_s"], duty_pct=original["duty_pct"],
                             period_ms=original["period_ms"], front_id_a=front,
                             average_minus_front_a=average - front, back_minus_front_a=back - front,
                             resolved_front_lt_average_lt_back=(
                                 min(average - front, back - average) > 2 * TOLERANCE_A),
                             resolutions=resolutions))
    return dict(schema=METHOD, source=basis["asset"], original_receipt=basis["receipt"],
                scope="simulation", conditions=CONDITIONS, cases=findings,
                tolerance_a=TOLERANCE_A, unknowns=LIMITS)


def link_original(reg, basis):
    """Keep the original dependency, or a candidate summary of a rechecked Git projection."""
    if basis["rechecked"] == "committed_projection":
        return reg._projection("pwm.snapshot", "personal-os", "evidence", "历史仿真只读摘要",
                               basis["commit"] + ":" + basis["file"],
                               "仅投影复核，来源未独立认证", [], basis)
    return basis["asset"]


def compare(reg, basis, model_root, key, timeout):
    """Only a local candidate is stored. No upload or trust promotion."""
    require(reg.projects[PROJECT]["version"] == oeal.REV and
            reg.projects[PROJECT]["level"] in ("L2", "L3"), "model no longer registered", 4)
    request = [METHOD, basis["asset"], basis.get("commit"), basis.get("sha256"), oeal.REV]

    def execute():
        parent = link_original(reg, basis)
        frames = [dict(id=c["evidence_id"], high_ms=c["high_ms"], period_ms=c["period_ms"])
                  for c in basis["cases"]]
        output = oeal.run(model_root, {"frames": frames}, timeout, placement=True)
        check = assess(basis, output)
        data = dict(method=METHOD, files=oeal.FILES, output=output, original=basis["asset"],
                    original_receipt=basis["receipt"])
        result = reg._projection("pwm.placement", PROJECT, "experiment", "相同伏秒下的单周期末值对照",
                                 MODEL, CONDITIONS, [parent], data)
        receipt = dict(schema="pos.receipt/1", id="sim-placement-" + digest(encode(key)),
                       node="local", capability="oeal.placement", version=oeal.REV, attempt=1,
                       execution="completed", verification="passed", scope="simulation",
                       result="新增两种波形及两种步长均通过解析核对",
                       artifacts=[parent, result], failure=None, unknowns=LIMITS)
        return dict(asset=result, dependency=parent, receipt=reg._receipt(receipt, internal=True),
                    verification="candidate", check=check)

    # Preserve the v1 idempotency fingerprint. A replay must still be tied
    # to the execution selected by the caller, including on older indexes.
    result = reg.transaction(key, request, execute)
    require(result["check"]["original_receipt"] == basis["receipt"],
            "comparison key belongs to a different original execution", 4)
    return result


def review(reg, ref):
    asset = reg.get("asset", ref)
    require(asset["id"] == "pwm.placement" and asset["project"] == PROJECT and
            asset["conditions"] == CONDITIONS and asset["source"] == MODEL and
            len(asset["dependencies"]) == 1, "not a comparison", 4)
    data = reg.payload(ref)
    parent = asset["dependencies"][0]
    if parent.startswith("pwm.snapshot@"):
        basis = reg.payload(parent)
        require(basis["rechecked"] == "committed_projection" and
                basis["origin_authenticated"] is False and
                data["original_receipt"] == basis["receipt"], "invalid summary", 4)
    else:
        basis = reuse(reg, ref=parent, receipt_id=data["original_receipt"])
    require(data["method"] == METHOD and data["files"] == oeal.FILES and
            data["original"] == basis["asset"], "missing original version", 4)
    return assess(dict(basis, receipt=data["original_receipt"]), data["output"])


def main():
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    source = run.add_mutually_exclusive_group()
    source.add_argument("--from-git", type=Path)
    source.add_argument("--from-github", action="store_true")
    run.add_argument("--commit")
    run.add_argument("--ref", required=True)
    run.add_argument("--receipt", help="Pin the execution used as the baseline")
    run.add_argument("--oeal", type=Path, required=True)
    run.add_argument("--timeout", type=int, default=30)
    run.add_argument("--key", required=True)
    sub.add_parser("review").add_argument("ref")
    args = parser.parse_args()
    if args.command == "review":
        reg = Registry(directory(True), readonly=True)
        try:
            return review(reg, args.ref)
        finally:
            reg.db.close()
    external = args.from_git is not None or args.from_github
    require(external == (args.commit is not None), "pin a commit only for a Git source")
    require(1 <= args.timeout <= 300, "timeout must be 1..300 seconds")
    if args.from_github:
        from integrations.github.reuse import recover
        basis = recover(args.ref, None, args.commit, receipt_id=args.receipt)
    elif args.from_git is not None:
        basis = handoff.from_git(args.from_git, args.commit, args.ref, None, args.timeout,
                                 receipt_id=args.receipt)
    reg = Registry(directory(), args.timeout)
    try:
        if not external:
            basis = reuse(reg, ref=args.ref, receipt_id=args.receipt)
        return compare(reg, basis, args.oeal, args.key, args.timeout)
    finally:
        reg.db.close()


if __name__ == "__main__":
    sys.exit(respond(main))
