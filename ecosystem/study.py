"""A bounded, local-only experiment with atomic publication of both references."""
from . import archive, oeal
from .core import Catalog, digest, encode, require
from .verification import FRAME_CONDITIONS, PULSE_CONDITIONS, verify


def pulse_receipt(identifier, source, ref):
    return dict(schema="pos.receipt/1", id=identifier, capability="oeal.pulse",
                node="local", version=oeal.REV, attempt=1, execution="completed",
                verification="passed", scope="simulation",
                result="分段 OEAL 轨迹通过独立逐点解析核对", artifacts=[source, ref],
                failure=None, unknowns=["真机、实际开关及负载行为"])


def check_projects(reg, source=None):
    """Waiting for another experiment is not permission to use a withdrawn source."""
    current = Catalog(reg.home)
    model = "open-engineering-agent-lab"
    projects = (model, source) if source else (model,)
    for name in projects:
        previous, fresh = reg.projects.get(name), current.projects.get(name)
        require(previous and fresh and previous["level"] in ("L2", "L3") and
                fresh["level"] in ("L2", "L3") and previous["version"] == fresh["version"],
                "experiment project unavailable or changed", 4)
    require(current.projects[model]["version"] == oeal.REV, "model no longer registered", 4)


def study(reg, args):
    project = reg.projects.get(args.project)
    require(project and project["level"] in ("L2", "L3"), "unregistered source", 4)
    rev = archive.head(args.source, args.timeout)
    require(project["version"] == rev, "source revision differs from catalog", 4)
    request = ["study/1", args.project, rev, args.sample, oeal.REV]

    def measure():
        check_projects(reg, args.project)
        evidence = archive.extract(args.source, rev, args.sample, args.timeout)
        output = oeal.run(args.oeal, evidence, args.timeout)
        return evidence, output, verify(evidence, output)

    def publish(measurement):
        check_projects(reg, args.project)
        evidence, output, check = measurement
        source = reg._projection("pwm.frames", args.project, "evidence", "PWM 帧标注与 OCR",
                                 rev + ":" + evidence["index"], FRAME_CONDITIONS,
                                 [], evidence, verification="verified")
        data = dict(output=output, check=check, files=oeal.FILES, revision=oeal.REV)
        ref = reg._projection("pwm.pulse", "open-engineering-agent-lab", "experiment",
                              "PWM 单周期 d 轴电流仿真", oeal.REV + ":examples/pmsm_step.json",
                              PULSE_CONDITIONS, [source], data, verification="verified")
        record = pulse_receipt("sim-" + digest(encode(args.key)), source, ref)
        rid = reg._receipt(record, internal=True)
        return dict(asset=ref, source=source, receipt=rid, check=check)

    return reg.compute(args.key, request, measure, publish)
