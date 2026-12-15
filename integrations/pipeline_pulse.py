"""Check what an existing simulation covers in a fictional, local Pipeline review."""
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import archive, oeal
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, decode, digest, directory, encode, require
from ecosystem.verification import PULSE_CONDITIONS, TOLERANCE_A
from integrations.pipeline_demo import PROJECT, REV
from integrations.pulse_basis import add_source, link_original, read_basis

METHOD = "pos.pipeline-pulse/1"
FILES = {"__init__": "c6337c45c3735cd1cb0bb54449ec3675c4e4e847e6bf5ba1a6f35ba7c2ea641e",
         "__main__": "dbcc3030d288b3c182d84294333dc1dc75a12d5156a538fd31338e6778edcb2e"}
SCOPE = "虚构范围对照。仅在主机复核单周期仿真，未验证控制软件、实物或客户要求。"
UNKNOWN = ["台架数据", "客户确认", "真实工时和价格"]


def prepare(root, stage):
    (stage / "pipeline").mkdir()
    for name, sha in FILES.items():
        path = "pipeline/" + name + ".py"
        blob = archive.blob(root, REV, path, 10)
        require(digest(blob) == sha, "unexpected Pipeline source", 4)
        (stage / path).write_bytes(blob)


def native(stage, host, bench, evidence):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    script = Path(__file__).resolve().with_name("_pipeline_review.py")
    proc = subprocess.run([sys.executable, "-B", "-I", "-S", "-X", "utf8", script],
                          input=encode([host, bench, evidence]), env=env, cwd=stage,
                          capture_output=True, timeout=10, check=True)
    return decode(proc.stdout)


def demo_order(binding, *, bench):
    # These figures keep the fictional time and cost constraints constant in both arms.
    rules = [dict(id="TRACE", method="host", condition="两组单周期仿真与解析解逐点最大绝对误差",
                  op="<=", limit=TOLERANCE_A, unit="A")]
    if bench:
        rules.append(dict(id="DEVICE", method="bench", condition="两种占空比各一组独立台架记录",
                          op="==", limit=2, unit="组"))
    return dict(id="DEMO-PWM-" + binding, title="演示复核", target="OEAL 零速单周期参考模型",
                toolchain="Python 与固定版本的 OEAL", hardware="unavailable",
                scope="轨迹复核" + ("及台架记录" if bench else ""), exclusions="无交付或客户验收",
                deliverables=["内部核对结果"], available_hours=2, budget_cny=400,
                rate_cny_per_hour=160, expenses_cny=0,
                tasks=[dict(name="演示复核", low_h=1, high_h=2)], acceptance=rules)


def compare(root, basis):
    """The native program receives an aggregate and an opaque binding, never raw evidence."""
    require(basis["schema"] == "pos.reuse/1" and basis["scope"] == "simulation" and
            basis["model"] == oeal.REV + ":examples/pmsm_step.json" and
            basis["conditions"] == PULSE_CONDITIONS and basis["tolerance_a"] == TOLERANCE_A and
            len(basis["cases"]) == 2, "wrong model or simulation scope", 4)
    errors = [case["max_error_a"] for case in basis["cases"]]
    require(all(type(e) in (int, float) and 0 <= e <= TOLERANCE_A for e in errors),
            "outside numerical acceptance", 4)
    binding = digest(encode([basis["asset"], basis["receipt"]]))
    metric = dict(method="host", scope="simulation", cases=2, max_error_a=max(errors),
                  points=sum(c["points"] for c in basis["cases"]))
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        prepare(root, stage)
        first, second = (demo_order(binding, bench=b) for b in (False, True))
        raw = encode(metric)
        (stage / "error.json").write_bytes(raw)
        trace = dict(method="host", unit="A", value=metric["max_error_a"],
                     file="error.json", sha256=digest(raw))
        evidence = dict(kind="demo", revision=oeal.REV, order_sha256=digest(encode(first)),
                        results=dict(TRACE=trace))
        host, bench, result = native(stage, first, second, evidence)
        require(host["stage"] == "quote_review" and host["order_sha256"] == digest(encode(first))
                and bench["stage"] == "renegotiate" and bench["order_sha256"] == digest(encode(second))
                and result["stage"] == "demo_review" and result["revision"] == oeal.REV and
                result["order_sha256"] == host["order_sha256"] != bench["order_sha256"] and
                result["estimate"] == host["estimate"] == bench["estimate"],
                "wrong demo decision or altered conditions", 4)
    return dict(schema=METHOD, pipeline=REV, original=basis["asset"], original_receipt=basis["receipt"],
                commit=basis.get("commit"), projection_sha256=basis.get("sha256"), conditions=SCOPE,
                simulation_rerun=False, metric=metric, host_plan=host, host_review=result,
                bench_plan=bench, bench_review=None, unknowns=UNKNOWN)


def register(reg, basis, report, key):
    require(reg.projects[PROJECT]["version"] == REV and reg.projects[PROJECT]["level"] in ("L2", "L3")
            and reg.projects["open-engineering-agent-lab"]["version"] == oeal.REV,
            "different project version", 4)

    def save():
        parent = link_original(reg, basis)
        ref = reg._projection("pipeline.pulse", PROJECT, "decision", "仿真复核与台架缺口",
                              REV + ":pipeline/__init__.py", SCOPE, [parent], report)
        rid = reg.receipt(dict(schema="pos.receipt/1", id="pipeline-" + digest(encode(key)),
                               capability="pipeline.pulse", node="local", version=REV, attempt=1,
                               execution="completed", verification="pending", scope="demo",
                               result="主机复核仅达演示，台架条件待协商", artifacts=[ref, parent],
                               failure=None, unknowns=UNKNOWN))
        return dict(asset=ref, dependency=parent, receipt=rid, verification="candidate")

    return reg.transaction(key, [METHOD, report], save)


def main():
    parser = Parser(description=__doc__)
    add_source(parser)
    parser.add_argument("--pipeline", required=True, type=Path)
    parser.add_argument("--key", help="also save the comparison as a local candidate")
    args = parser.parse_args()
    basis = read_basis(args)
    report = compare(args.pipeline, basis)
    saved = None
    if args.key is not None:
        reg = Registry(directory())
        with closing(reg.db):
            saved = register(reg, basis, report, args.key)
    return dict(comparison=report, registration=saved, rechecked=basis["rechecked"],
                matches_catalog=basis["matches_catalog"])


if __name__ == "__main__":
    sys.exit(respond(main))
