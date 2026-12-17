"""One checked QuantOs demo for the owner's private store. No replay or transport."""
import csv
import io
import os
import re
import subprocess
from contextlib import closing
from pathlib import Path

from ecosystem import archive, core
from ecosystem.core import Error, Registry, decode, digest, encode, require
from integrations import quantos_call as calls
from integrations import quantos_costs as costs

FORMAT = "pos.quantos-asset/1"
FIXED = {"schema": FORMAT, "audience": "owner-private", "project": costs.PROJECT,
         "version": costs.REV, "source_sha256": calls.SOURCE, "input_sha256": costs.INPUT}
INVALID = (AttributeError, KeyError, TypeError, ValueError, IndexError, ArithmeticError, RecursionError)


def _ledger(report, raw, *, pack):
    """Store the public timeline once. Restore only constants and CSV timestamps."""
    require(digest(raw) == costs.INPUT, "unexpected synthetic input", 4)
    stamps = [row["timestamp"] for row in csv.DictReader(io.StringIO(raw.decode()))]
    doc = decode(encode(report))
    require(type(doc) is dict and type(doc["cases"]) is list and len(doc["cases"]) == 3,
            "expected three QuantOs scenarios", 4)
    for case in doc["cases"]:
        if "report" not in case:
            continue
        book = case["report"]
        for key, value in dict(costs.META, timestamps=stamps).items():
            if pack:
                require(book.pop(key) == value, "unexpected ledger metadata", 4)
            else:
                require(key not in book, "unexpected ledger override", 4)
                book[key] = value
    return doc


def _receipt(rid, ref, status):
    # Only this fixed subset of quantos_call.finish outcomes has a published ledger.
    ok = status == "complete"
    return {
        "schema": "pos.receipt/1", "id": rid, "capability": calls.CAP, "node": "local",
        "version": costs.REV, "attempt": 1, "scope": "demo", "artifacts": [ref],
        "execution": "completed" if ok else "failed", "verification": "pending" if ok else "unknown",
        "result": "合成场景报告对账 " + status, "failure": None if ok else "native report: " + status,
        "unknowns": ["运行环境未经签名认证", "真实市场、费用和成交可行性未验证"],
    }


def inspect_asset(payload: dict) -> dict:
    """Reconcile the archived figures and receipt digest using only the standard library."""
    try:
        costs.fields(payload, "ref receipt receipt_sha256 profile csv report", FIXED)
        ref, rid, profile = payload["ref"], payload["receipt"], payload["profile"]
        require(re.fullmatch(r"quantos\.costs@[0-9a-f]{64}", ref) and
                re.fullmatch(r"qrun-[0-9a-f]{64}", rid) and profile in calls.PROFILES and
                type(payload["csv"]) is str and len(encode(payload)) <= 128_000,
                "invalid QuantOs evidence", 4)
        raw = payload["csv"].encode()
        report = _ledger(payload["report"], raw, pack=False)
        result = costs.recheck_file(ref, raw, report, drawdowns=True)
        status = result["check"]["status"]
        require(result["matched_schema"] == "pos.costs/1" and status == calls.PROFILES[profile][2],
                "unexpected QuantOs projection or profile", 4)
        receipt = _receipt(rid, ref, status)
        require(digest(encode(receipt)) == payload["receipt_sha256"], "receipt digest mismatch", 4)
        return {
            "schema": "pos.quantos-reuse/1", "sharing": FIXED["audience"], "project": costs.PROJECT,
            "ref": ref, "receipt": rid, "receipt_sha256": payload["receipt_sha256"], "profile": profile,
            "version": costs.REV, "source_sha256": calls.SOURCE, "input_sha256": costs.INPUT,
            "report_sha256": result["canonical_report_sha256"], "settings": report["settings"],
            "metadata": dict(costs.META), "check": result["check"], "explanation": result["explanation"],
            "scope": receipt["scope"], "asset_verification": "candidate", "execution": receipt["execution"],
            "native_exit": int(status != "complete"), "verification": receipt["verification"],
            "failure": receipt["failure"], "unknowns": receipt["unknowns"], "receipt_digest_matched": True,
            "index_checked": False, "submission_verified": False, "receipt_verified": False,
            "original_bytes_verified": False, "file_origin_authenticated": False, "engine_authenticated": False,
        }
    except INVALID:
        raise Error("invalid QuantOs evidence", 4) from None


def capture(home: Path, quantos: Path, report: Path, call_id: str) -> dict:
    """Check the exact reservation, pre-publication record and committed local candidate."""
    try:
        require(not home.is_symlink() and home.is_dir(), "expected an existing POS_HOME", 3)
        if os.name == "posix":
            info = home.stat()
            require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                    "require owner-only POS_HOME (0700)", 4)
        reg = Registry(home, readonly=True)
        with closing(reg.db):
            seen = calls.inspect_report(reg, None, quantos, report, call_id=call_id)
            ref, status = seen["asset"], seen["check"]["status"]
            require(seen["receipt"] == call_id and ref, "missing committed QuantOs receipt", 4)
            asset = reg.get("asset", ref)
            require(asset["verification"] == "candidate" and asset["kind"] == "experiment" and
                    asset["title"] == "合成回放成本与逐笔对账 " + status,
                    "expected the original QuantOs candidate", 4)
            receipt = reg.get("receipt", call_id)
            receipt_sha = digest(encode(receipt))
            end = {"id": call_id, "native_exit": seen["checked_native_exit"], "receipt_sha256": receipt_sha}
            require(encode(reg.get(calls.CAP, call_id)) == encode(end) and
                    encode(receipt) == encode(_receipt(call_id, ref, status)),
                    "unexpected QuantOs call or receipt", 4)

        # inspect_report deliberately returns no ledger. Check the second read
        # against its exact byte digest before discarding layout and duplicates.
        wire = costs.report_bytes(report)
        require(digest(wire) == seen["file_sha256"], "report changed during capture", 4)
        raw = archive.blob(quantos, costs.REV, costs.CSV, 10)
        payload = dict(FIXED, ref=ref, receipt=call_id, receipt_sha256=receipt_sha,
                       profile=seen["call"]["profile"], csv=raw.decode(),
                       report=_ledger(decode(wire), raw, pack=True))
        require(inspect_asset(payload)["report_sha256"] == seen["report_sha256"],
                "archived ledger does not match the original report", 4)
        return payload
    except (OSError, subprocess.SubprocessError, *core.DATABASE_ERRORS):
        raise Error("local QuantOs evidence unavailable", 5) from None
    except (RuntimeError, *INVALID):
        raise Error("invalid local QuantOs evidence", 4) from None
