"""Resolve one historical result. Never silently prefer the newest conflicting version."""
import re

from . import oeal
from .core import Error, encode, require
from .study import pulse_receipt
from .verification import FRAME_CONDITIONS, PULSE_CONDITIONS, inspect_pulse


def select(refs, query):
    require(query and query.strip() and len(query) <= 256, "expected a nonempty search")
    selected = None
    for ref in refs:
        if query.strip().casefold() in ref.casefold():
            require(selected is None, "multiple studies: select a version with --ref", 4)
            selected = ref
    require(selected is not None, "no matching pulse study", 3)
    return selected


def check_origin(receipt, parent, ref):
    require(type(receipt) is dict and type(receipt.get("id")) is str,
            "missing study receipt", 4)
    identifier = receipt["id"]
    require(re.fullmatch("sim-[0-9a-f]{64}", identifier) and
            encode(receipt) == encode(pulse_receipt(identifier, parent, ref)),
            "inconsistent study receipt", 4)


def origin(reg, ref, parent, *, receipt_id=None):
    if receipt_id is not None:
        require(isinstance(receipt_id, str) and re.fullmatch("sim-[0-9a-f]{64}", receipt_id),
                "expected a study receipt identifier")
        receipt = reg.get("receipt", receipt_id)
        check_origin(receipt, parent, ref)
        return receipt
    # The execution ID hashes the request key, not time. A later identical
    # experiment must not displace the first local receipt by sorting ahead of it.
    for _, receipt in reg.records("receipt", "sim-", insertion_order=True):
        if receipt["artifacts"] == [parent, ref]:
            check_origin(receipt, parent, ref)
            return receipt
    raise Error("missing original study receipt", 4)


def summary(evidence, check, receipt):
    parent, ref = receipt["artifacts"]
    cases = [
        dict(case, line=frame["line"], evidence_id=frame["id"], high_ms=frame["high_ms"])
        for case, frame in zip(check["cases"], evidence["frames"], strict=True)
    ]
    return {
        "schema": "pos.reuse/1", "asset": ref, "source": parent,
        "source_revision": evidence["revision"], "index": evidence["index"],
        "model": oeal.REV + ":examples/pmsm_step.json",
        "conditions": PULSE_CONDITIONS, "source_conditions": FRAME_CONDITIONS,
        "scope": check["scope"], "tolerance_a": check["tolerance_a"], "cases": cases,
        "receipt": receipt["id"], "unknowns": receipt["unknowns"],
    }


def reuse(reg, *, ref=None, query=None, receipt_id=None):
    require((ref is None) != (query is None), "choose a reference or search term")
    if ref is None:
        selected = select((r for r, _ in reg.records("asset", "pwm.pulse@")), query)
    else:
        selected = ref
    asset, source, evidence, check = inspect_pulse(reg, selected)
    receipt = origin(reg, selected, asset["dependencies"][0], receipt_id=receipt_id)
    project = reg.projects.get(source["project"])
    require(project and project["level"] in ("L2", "L3"), "source project unavailable", 4)
    matches = project["version"] == evidence["revision"]
    require(matches or ref is not None, "archive revision changed: use --ref for history", 4)
    return dict(summary(evidence, check, receipt), matches_catalog=matches,
                rechecked="stored_projection", sharing=asset["sharing"])
