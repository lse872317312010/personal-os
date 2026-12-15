"""Check a structured answer against a pinned owner-approved study, without launching a model."""
import sys
from math import isclose
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ecosystem import handoff
from ecosystem.cli import Parser, respond
from ecosystem.core import decode, encode, require


def object_schema(fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


TEXT = {"type": "string"}
NUMBER = {"type": "number"}
IDENTITY = dict.fromkeys(("asset", "source", "receipt", "scope"), TEXT)
ROW = object_schema(dict(
    **dict.fromkeys(("line", "frame_s", "period_ms", "high_ms", "duty_pct", "points"),
                    {"type": "integer"}),
    evidence_id=TEXT, final_id_a=NUMBER, max_error_a=NUMBER))
WRITER = object_schema(IDENTITY)
READER = object_schema(dict(
    **IDENTITY, source_revision=TEXT, model=TEXT, source_conditions=TEXT, conditions=TEXT,
    tolerance_a=NUMBER, unknowns=dict(type="array", items=TEXT), cases=dict(type="array", items=ROW),
    hardware_measured={"type": "boolean"}, interpretation=TEXT))
# Local native trials use the index. Web questions must identify the actual
# private copy as well as the experiment and its original execution.
WEB_READER = object_schema(dict(READER["properties"], commit=TEXT, sha256=TEXT))


def writer(answer, evidence):
    require(encode(answer) == encode({k: evidence[k] for k in IDENTITY}),
            "study summary differs from saved execution", 4)


def reader(answer, evidence, *, facts_only=False):
    """Facts and declared scope only. Neither event provenance nor interpretation is inferred."""
    require(evidence["schema"] == "pos.reuse/1" and evidence["scope"] == "simulation" and
            len(evidence["cases"]) == 2, "unsupported study", 4)
    committed = evidence.get("rechecked") == "committed_projection"
    pinned = committed and not facts_only
    schema = WEB_READER if pinned else READER
    if pinned:
        require(isinstance(answer, dict) and "commit" in answer and "sha256" in answer,
                "web answer needs the copy commit and sha256; old answers require --facts-only", 4)
    require(isinstance(answer, dict) and answer.keys() == schema["properties"].keys()
            and answer["hardware_measured"] is False and isinstance(answer["interpretation"], str)
            and 0 < len(answer["interpretation"].strip()) <= 1024,
            "missing fields, interpretation or incorrect measurement scope", 4)
    for key in answer.keys() - {"hardware_measured", "interpretation", "cases"}:
        require(encode(answer[key]) == encode(evidence[key]), "answer provenance or scope differs", 4)
    require(type(answer["cases"]) is list and len(answer["cases"]) == 2, "need two ordered cases", 4)
    for case, expected in zip(answer["cases"], evidence["cases"], strict=True):
        require(type(case) is dict and case.keys() == ROW["properties"].keys(),
                "unexpected case fields", 4)
        value, error = case["final_id_a"], case["max_error_a"]
        require(type(value) in (int, float) and type(error) in (int, float)
                and f"{value:.6f}" == f"{expected['final_id_a']:.6f}"
                and 0 <= error <= evidence["tolerance_a"]
                and isclose(error, expected["max_error_a"], rel_tol=1e-5, abs_tol=1e-16),
                "case current or error differs", 4)
        require(encode(dict(case, final_id_a=expected["final_id_a"],
                            max_error_a=expected["max_error_a"])) == encode(expected),
                "frame, location, timing or coverage differs", 4)
    result = dict(schema="pos.answer-check/1", asset=evidence["asset"], receipt=evidence["receipt"],
                  facts_match=True, points=sum(c["points"] for c in evidence["cases"]),
                  session_separation="not_checked", model_rerun="not_checked",
                  interpretation="manual_review_required")
    if committed:
        result.update(schema="pos.answer-check/2", copy_match=True if pinned else "not_checked",
                      origin_authenticated=False)
        if pinned:
            result.update(commit=evidence["commit"], sha256=evidence["sha256"])
    return result


def main():
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    schema = sub.add_parser("schema")
    check = sub.add_parser("check")
    for mode in (schema, check):
        mode.add_argument("--facts-only", action="store_true",
                          help="Old answers without a copy commit and digest. Cannot verify the copy used.")
    check.add_argument("--input-timeout", type=int, default=10, help="seconds to receive a complete pipe input")
    source = check.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-git", type=Path)
    source.add_argument("--from-github", action="store_true")
    for flag in ("ref", "commit", "receipt"):
        check.add_argument("--" + flag, required=True)
    args = parser.parse_args()
    if args.command == "schema":
        return READER if args.facts_only else WEB_READER
    raw = handoff.read_input(sys.stdin.buffer, 65536, args.input_timeout)
    require(0 < len(raw) <= 65536, "expected one small JSON answer on stdin")
    answer = decode(raw)
    if args.from_github:
        from integrations.github.reuse import recover
        evidence = recover(args.ref, None, args.commit, receipt_id=args.receipt)
    else:
        evidence = handoff.from_git(args.from_git, args.commit, args.ref, None, 30,
                                    receipt_id=args.receipt)
    require(evidence.get("rechecked") == "committed_projection" and evidence.get("commit") == args.commit,
            "expected a pinned Git copy", 4)
    return reader(answer, evidence, facts_only=args.facts_only)


if __name__ == "__main__":
    sys.exit(respond(main))
