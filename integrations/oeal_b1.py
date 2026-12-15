"""Read OEAL's published 5 A B1 regression. Never run a controller or reissue its verdict."""
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import archive, oeal
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, decode, digest, directory, encode, require
from integrations.oeal_compare import PROJECT

CAP = "oeal.b1"
FOLDER = "evidence/toolkit/current-loop-design/2026-12-10"
MANIFEST = "a693928e08af09676db80c0c2a142e5417adaafa6aa07b1fc5a72d5314d50229"
GOAL = "examples/ir/foc-experiment.json"
SCOPE = "合成 PMSM，5 A q 轴阶跃，d 轴指令与负载为零，平均电压模型。仅核对历史 B1 记录。"
LIMITS = ["无法重新认证原工具会话或作者", "未验证实际开关、时序和硬件性能"]


def study(root):
    # The archive snapshot and the revision that produced the samples are distinct.
    def blob(path):
        return archive.blob(root, oeal.REV, path, 10)

    manifest = blob(FOLDER + "/sha256.json")
    require(digest(manifest) == MANIFEST, "unexpected B1 archive", 4)
    hashes = decode(manifest)

    def read(name):
        raw = blob(FOLDER + "/" + name)
        require(digest(raw) == hashes[name], "B1 file mismatch", 4)
        return decode(raw)

    runtime = read("runtime.json")
    report = read("p3/report.json")
    iteration = report["iteration"]
    goal = decode(blob(GOAL))
    require(digest(encode(goal)) == iteration["goal_sha256"], "B1 goal changed", 4)
    ledger = {}
    for name in hashes:
        if name.startswith("p3/ledger/"):
            record = read(name)
            identity = digest(encode(record))
            require(name == f"p3/ledger/{identity}.json", "B1 ledger identity mismatch", 4)
            ledger[identity] = record
    # These fixed records are ASCII JSON. OEAL's canonical bytes agree with encode here.
    require(len(ledger) == 5 and ledger[report["repeat_sha256"]] == iteration and
            report["passed"] is True and iteration["passed"] is True, "incomplete B1 history", 4)
    runs = {digest(encode(r["result"])): (name, r) for name, r in ledger.items() if "result" in r}
    cases = []
    for entry in iteration["trace"]:
        verdict = entry["verification"]
        verification_id = digest(encode(verdict))
        run_id, record = runs[verdict["result_sha256"]]
        candidate = {**goal, "settings": {**goal["settings"], **entry["proposal"]}}
        result = record["result"]
        require(ledger[verification_id] == verdict and
                encode(record["experiment"]) == encode(candidate) and
                result["experiment_sha256"] == verdict["experiment_sha256"] == digest(encode(candidate))
                and result["source_commit"] == runtime["source_commit"]
                and result["evidence_level"] == verdict["evidence_level"] == "model_simulated"
                and result["metrics"] == verdict["metrics"], "B1 evidence mismatch", 4)
        cases.append(dict(proposal=entry["proposal"], hypothesis=entry["hypothesis"], **verdict,
                          run_record=run_id, verification_record=verification_id,
                          samples_sha256=digest(encode(result["samples"])), points=len(result["samples"])))
    require([case["passed"] for case in cases] == [False, True], "missing B1 counterexample", 4)
    return dict(schema="pos.oeal-b1/1", archive_commit=oeal.REV, folder=FOLDER, manifest_sha256=MANIFEST,
                source_commit=runtime["source_commit"], python=runtime["python_version"].split()[0],
                versions=runtime["versions"], goal_sha256=iteration["goal_sha256"], goal=goal,
                repeat_sha256=report["repeat_sha256"], cases=cases, scope="simulation", conditions=SCOPE,
                simulation_rerun=False, session_reauthenticated=False, unknowns=LIMITS)


def register(reg, data, key):
    require(reg.projects[PROJECT]["version"] == oeal.REV and reg.projects[PROJECT]["level"] in ("L2", "L3")
            and reg.caps[CAP]["project"] == PROJECT, "B1 archive no longer registered", 4)

    def insert():
        ref = reg._projection(CAP, PROJECT, "evidence", "5 A 电流环 B1 仿真失败与修正",
                              oeal.REV + ":" + FOLDER, SCOPE, [], data)
        rid = reg.receipt(dict(schema="pos.receipt/1", id="b1-" + digest(encode(key)), capability=CAP,
                               version=oeal.REV, node="local", attempt=1, execution="completed",
                               verification="pending", scope="simulation", artifacts=[ref], failure=None,
                               result="核对历史目标、两次提案、原始采样与原验收记录，未重跑", unknowns=LIMITS))
        return dict(asset=ref, receipt=rid, verification="candidate")

    return reg.transaction(key, [CAP, data], insert)


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--oeal", type=Path, required=True)
    parser.add_argument("--key", help="also save the checked summary as a local candidate")
    args = parser.parse_args()
    data = study(args.oeal)
    saved = None
    if args.key is not None:
        reg = Registry(directory())
        with closing(reg.db):
            saved = register(reg, data, args.key)
    return dict(study=data, registration=saved)


if __name__ == "__main__":
    sys.exit(respond(main))
