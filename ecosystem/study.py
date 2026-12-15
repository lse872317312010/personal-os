"""A bounded, local-only experiment with atomic publication of both references."""
from . import archive, oeal
from .core import content_version, digest, encode, require
from .verification import FRAME_CONDITIONS, PULSE_CONDITIONS, verify


def pulse_receipt(identifier, source, ref):
    return dict(schema="pos.receipt/1", id=identifier, capability="oeal.pulse",
                node="local", version=oeal.REV, attempt=1, execution="completed",
                verification="passed", scope="simulation",
                result="分段 OEAL 轨迹通过独立逐点解析核对", artifacts=[source, ref],
                failure=None, unknowns=["真机、实际开关及负载行为"])


def publish(reg, name, project, kind, title, source, conditions, parents, data, *,
            verification="verified"):
    sha = digest(encode(data))
    version = content_version(project, source, conditions, parents, sha)
    ref = name + "@" + version
    doc = dict(schema="pos.asset/1", id=name, version=version, project=project, kind=kind,
               title=title, source=source, location="pos:" + ref, sha256=sha,
               conditions=conditions, dependencies=parents, sharing="local-only",
               verification=verification)
    return reg._asset(doc, payload=data)


def study(reg, args):
    project = reg.projects.get(args.project)
    require(project and project["level"] in ("L2", "L3"), "unregistered source", 4)
    rev = archive.head(args.source, args.timeout)
    require(project["version"] == rev, "source revision differs from catalog", 4)
    request = ["study/1", args.project, rev, args.sample, oeal.REV]

    def execute():
        evidence = archive.extract(args.source, rev, args.sample, args.timeout)
        output = oeal.run(args.oeal, evidence, args.timeout)
        check = verify(evidence, output)
        source = publish(reg, "pwm.frames", args.project, "evidence", "PWM 帧标注与 OCR",
                         rev + ":" + evidence["index"], FRAME_CONDITIONS,
                         [], evidence)
        data = dict(output=output, check=check, files=oeal.FILES, revision=oeal.REV)
        ref = publish(reg, "pwm.pulse", "open-engineering-agent-lab", "experiment",
                      "PWM 单周期 d 轴电流仿真", oeal.REV + ":examples/pmsm_step.json",
                      PULSE_CONDITIONS,
                      [source], data)
        record = pulse_receipt("sim-" + digest(encode(args.key)), source, ref)
        rid = reg._receipt(record, internal=True)
        return dict(asset=ref, source=source, receipt=rid, check=check)

    return reg.transaction(args.key, request, execute)
