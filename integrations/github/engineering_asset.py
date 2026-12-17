"""Owner-only reuse of two pinned public Pipeline demonstrations. No network or execution."""
import os
import re
from contextlib import closing
from io import BytesIO
from pathlib import Path

from ecosystem import core, handoff, portable
from ecosystem.core import Error, decode, digest, encode, require
from ecosystem.study import pulse_receipt
from integrations import pipeline_demo as demo

FORMAT = "pos.engineering-asset/1"
DEMO_REF = "pipeline.demo@" + demo.PAIR
# SHA-256 of the public adapter's [asset, receipt] with only the request-specific id nulled.
DEMO_SHA = "b60801b39449f12805b261cd96f3e47338c3fcaa797f1040992a08ce8e9fbc14"
FRAMES = "pwm.frames@21b018d7f0c8e72e6ad1931644b3de516597987ee65e2f9a82390ff44a103c7a"
PROJECTION_SHA = "3371155ec24fbb720e87ee915c888c6d85ad65c6196ee79affafaa05b8d5dd62"
# Complete pipeline_pulse.py --from-stdin reply for that projection, including the final LF.
COMPARISON_SHA = "abc2ef880d9a1b2a822bb438d0af4bd9544ffe98c244b55c052d0c3995b0a9dc"


def _record(db, kind, ref):
    row = db.execute("SELECT body,digest FROM records WHERE kind=? AND ref=?", (kind, ref)).fetchone()
    require(row is not None, "missing public Pipeline record", 3)
    raw, sha = row
    require(type(raw) is bytes and len(raw) <= 4096 and digest(raw) == sha,
            "invalid Pipeline record digest", 4)
    doc = decode(raw)
    require(type(doc) is dict and encode(doc) == raw, "invalid Pipeline record", 4)
    return doc


def capture_demo(home: Path, receipt_id: str | None = None) -> dict:
    """Read the requested original registration, or the first one when no receipt was supplied."""
    require(receipt_id is None or type(receipt_id) is str and re.fullmatch("review-[0-9a-f]{64}", receipt_id),
            "expected a Pipeline demo receipt", 4)
    wanted = None if receipt_id is None else encode(dict(asset=DEMO_REF, receipt=receipt_id))
    core.require_sqlite()
    path = home / "registry.db"
    try:
        require(not home.is_symlink() and not path.is_symlink(), "unsafe index", 4)
        require(path.is_file(), "no index", 3)
        if os.name == "posix":
            info = home.stat()
            require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                    "require owner-only POS_HOME (0700)", 4)
        with closing(core.sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            require(db.execute("PRAGMA user_version").fetchone()[0] == 1, "invalid index", 4)
            asset = _record(db, "asset", DEMO_REF)
            # Match the complete reply before checking the key independently. A separately
            # imported receipt or a different run of this same demo cannot satisfy a pin.
            fingerprint = digest(encode(["pipeline.demo", asset]))
            row = db.execute("SELECT key,response FROM requests WHERE hash=? AND (? IS NULL OR response=?) "
                             "ORDER BY rowid LIMIT 1", (fingerprint, wanted, wanted)).fetchone()
            require(row is not None, "missing Pipeline registration", 4)
            key, response = row
            core.validate_key(key)
            rid = "review-" + digest(encode(key))
            require(response == encode(dict(asset=DEMO_REF, receipt=rid)),
                    "inconsistent Pipeline registration", 4)
            receipt = _record(db, "receipt", rid)
            require(receipt.get("id") == rid, "Pipeline receipt mismatch", 4)
    except (OSError, *core.DATABASE_ERRORS):
        raise Error("Pipeline index unavailable", 5) from None
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise Error("invalid Pipeline registration", 4) from None
    payload = dict(schema=FORMAT, audience="owner-private", id="pipeline.demo",
                   asset=asset, receipt=receipt, receipt_sha256=digest(encode(receipt)))
    inspect_asset(payload)
    return payload


def capture_comparison(path: Path) -> dict:
    """Accept only the fixed public reply, never a general order, study or registration."""
    try:
        require(not path.is_symlink() and path.is_file(), "expected a regular comparison file", 4)
        with path.open("rb") as stream:
            raw = stream.read(4097)
    except OSError:
        raise Error("Pipeline comparison unavailable", 5) from None
    require(len(raw) <= 4096 and digest(raw) == COMPARISON_SHA,
            "expected the complete public Pipeline comparison", 4)
    return from_comparison(decode(raw)["data"])


def from_comparison(data: dict) -> dict:
    """Apply the same export policy to pipeline_pulse.main() before CLI serialization."""
    require(type(data) is dict and set(data) == {"comparison", "rechecked", "matches_catalog", "registration"}
            and data["rechecked"] == "supplied_projection" and data["matches_catalog"] is None
            and data["registration"] is None, "unexpected Pipeline comparison source", 4)
    payload = dict(schema=FORMAT, audience="owner-private", id="pipeline.pulse", comparison=data["comparison"])
    inspect_asset(payload)
    return decode(encode(payload))


def _recheck(report):
    from integrations.pipeline_pulse import demo_order

    # Reconstruct the approved public input locally. No pathname, project checkout,
    # simulator or untrusted receipt from the comparison is used to select the source.
    receipt = pulse_receipt(portable.ORIGINAL, FRAMES, portable.ASSET)
    doc = dict(portable._sample(), receipt=receipt, schema=handoff.FORMAT, audience="owner-private")
    raw = encode(dict(schema="pos.cli/1", ok=True, data=doc)) + b"\n"
    basis = handoff.from_stream(BytesIO(raw), portable.ASSET, PROJECTION_SHA, receipt_id=portable.ORIGINAL)
    require(report["original"] == basis["asset"] and report["original_receipt"] == basis["receipt"] and
            report["projection_sha256"] == basis["sha256"] and report["pipeline"] == demo.REV,
            "Pipeline source mismatch", 4)
    binding = digest(encode([basis["asset"], basis["receipt"]]))
    for name, bench in (("host_plan", False), ("bench_plan", True)):
        expected = digest(encode(demo_order(binding, bench=bench)))
        require(report[name]["order_sha256"] == expected, "Pipeline order mismatch", 4)
    metric, cases = report["metric"], basis["cases"]
    # The saved reply is pinned exactly. Only the local libm recomputation may differ.
    require(metric["cases"] == len(cases) and metric["points"] == sum(c["points"] for c in cases)
            and abs(metric["max_error_a"] - max(c["max_error_a"] for c in cases)) <= 1e-14,
            "Pipeline measurement mismatch", 4)
    return basis


def inspect_asset(payload: dict) -> dict:
    """Recheck the complete allowlist offline. Content equality cannot authenticate a run."""
    try:
        require(type(payload) is dict and payload.get("schema") == FORMAT and
                payload.get("audience") == "owner-private", "unexpected engineering asset", 4)
        kind = payload.get("id")
        info = dict(schema="pos.engineering-reuse/1", id=kind, project=demo.PROJECT, version=demo.REV,
                    sharing=payload["audience"],
                    scope="demo", verification="candidate", professional_acceptance="unknown",
                    origin_authenticated=False)
        if kind == "pipeline.demo":
            require(set(payload) == {"schema", "audience", "id", "asset", "receipt", "receipt_sha256"},
                    "unexpected Pipeline demo fields", 4)
            asset, receipt = payload["asset"], payload["receipt"]
            rid = receipt["id"]
            require(re.fullmatch("review-[0-9a-f]{64}", rid) and
                    digest(encode(receipt)) == payload["receipt_sha256"] and
                    digest(encode([asset, dict(receipt, id=None)])) == DEMO_SHA and
                    receipt["artifacts"] == [DEMO_REF], "unexpected Pipeline demo or receipt", 4)
            return dict(info, original=DEMO_REF, original_receipt=rid, source=asset["source"],
                        location=asset["location"], conditions=asset["conditions"],
                        receipt_verification=receipt["verification"], receipt_sha256=payload["receipt_sha256"],
                        result=receipt["result"],
                        unknowns=receipt["unknowns"])
        require(kind == "pipeline.pulse" and set(payload) == {"schema", "audience", "id", "comparison"},
                "unexpected Pipeline comparison fields", 4)
        report = payload["comparison"]
        data = dict(comparison=report, rechecked="supplied_projection", matches_catalog=None,
                    registration=None)
        require(digest(encode(dict(schema="pos.cli/1", ok=True, data=data)) + b"\n") == COMPARISON_SHA,
                "unexpected Pipeline comparison", 4)
        basis = _recheck(report)
        return dict(info, **{key: report[key] for key in (
            "original", "original_receipt", "projection_sha256", "conditions", "simulation_rerun",
            "metric", "host_plan", "host_review", "bench_plan", "bench_review", "unknowns")},
            model=basis["model"], simulation_conditions=basis["conditions"], source=basis["source"],
            cases=basis["cases"], tolerance_a=basis["tolerance_a"])
    except OSError:
        raise Error("public PWM sample unavailable", 5) from None
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise Error("invalid engineering asset", 4) from None
