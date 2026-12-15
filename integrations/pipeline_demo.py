"""Import only the public Pipeline demo's native JSON. No customer files or delivery."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem.core import Registry, decode, digest, directory, encode, require

PROJECT = "embedded-project-pipeline"
REV = "8210b6a647395d3d26acc39c92de0f052b5a69c3"
ORDER = "4c824bf65b4f1c8bb4d881e0f81bb2320ee1e7a57f0691546a73e6ce144120c8"


def register(reg, plan, review, key):
    require(reg.projects[PROJECT]["version"] == REV, "pipeline revision changed")
    require(plan["stage"] == "quote_review" and review["stage"] == "demo_review"
            and plan["order_sha256"] == review["order_sha256"] == ORDER
            and plan["estimate"] == review["estimate"] == {"hours": [14, 24], "cny": [2420, 4020]}
            and review["revision"] == "d" * 40, "expected the pinned public example", 4)
    raw = encode([plan, review])
    asset = dict(schema="pos.asset/1", id="pipeline.demo", version=digest(raw),
                 project=PROJECT, kind="experience", title="订单与交付证据示例的两次审核门槛",
                 source=REV + ":examples/order.json", location=REV + ":examples/evidence.demo.json",
                 sha256=digest(raw), conditions="仅演示。按 plan、verify 顺序对规范化 JSON 数组取摘要。",
                 dependencies=[], sharing="local-only", verification="candidate")

    def insert():
        ref = reg.asset(asset)
        receipt = dict(schema="pos.receipt/1", id="review-" + digest(encode(key)),
                       capability="pipeline.review", node="local", version=REV, attempt=1,
                       execution="completed", verification="pending", scope="demo",
                       result="quote_review → demo_review", artifacts=[ref], failure=None,
                       unknowns=["客户验收", "台架实测", "实际成本"])
        return dict(asset=ref, receipt=reg.receipt(receipt))

    return reg.transaction(key, ["pipeline.demo", asset], insert)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("plan", type=Path)
    p.add_argument("review", type=Path)
    p.add_argument("--key", required=True)
    a = p.parse_args()
    print(json.dumps(register(Registry(directory()), decode(a.plan.read_bytes()),
                              decode(a.review.read_bytes()), a.key)))
