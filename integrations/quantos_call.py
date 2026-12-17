"""Submit a fixed local QuantOs demo or inspect its evidence without running it again."""
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import archive, node
from ecosystem.cli import Parser, respond
from ecosystem.core import Error, Registry, decode, digest, directory, encode, require
from integrations.quantos_costs import CSV, INPUT, PROJECT, REV, candidate, projection, report_bytes

PROFILES = {"standard": (5, 10000, "complete"), "fee-limit": (600, 10000, "partial"),
            "insufficient-cash": (5, 1, "failed")}
MODULES = ("__init__", "contracts", "interfaces", "time", "decision/__init__", "decision/engine",
           "decision/journal", "backtest/__init__", "backtest/replay", "backtest/_backtrader",
           "backtest/cli")
SOURCE = "19114656e9a287fb82d8a9f82a41216ebad33b1d23ef5ee0344dddc391f5b89f"
CAP = "quantos.call"
CHECKED = "quantos.checked"
CALL_SCHEMA = "pos.quantos-call/1"


def prepare(root, stage):
    """Materialize only the reviewed modules. Never import the project's working tree."""
    hashes = {}
    for name in MODULES:
        path = "quantos/" + name + ".py"
        blob = archive.blob(root, REV, "src/" + path, 10)
        hashes[name] = digest(blob)
        (stage / path).parent.mkdir(parents=True, exist_ok=True)
        (stage / path).write_bytes(blob)
    raw = archive.blob(root, REV, CSV, 10)
    require(digest(encode(hashes)) == SOURCE and digest(raw) == INPUT, "demo source mismatch", 4)
    (stage / "demo.csv").write_bytes(raw)
    return raw


def launch(stage, profile):
    rate, cash, _ = PROFILES[profile]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    args = ["--fee-bps", str(rate), "--slip-bps", "2"]
    if cash != 10000:
        args.extend(["--cash", str(cash)])
    return subprocess.run([sys.executable, "-B", "-s", "-X", "utf8", "-m", "quantos.backtest.cli",
                           "--input", "demo.csv", "--output", "costs.json", "--compare-costs", *args],
                          env=env, cwd=stage, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=35).returncode


def execute(stage, raw, profile, destination, *, before_publish):
    code = None
    try:
        code = launch(stage, profile)
        if code not in (0, 1):
            return code, None, "native invocation failed"
        report = stage / "costs.json"
        wire = report_bytes(report)
        data = projection(raw, decode(wire))
        status = PROFILES[profile][2]
        require(data["check"]["status"] == status and code == int(status != "complete"),
                "unexpected native outcome")
        # Exclusive publication on the same filesystem. No old output is ever used as evidence.
        with report.open("rb+") as handle:
            os.fsync(handle.fileno())
    except subprocess.TimeoutExpired:
        return None, None, "native timeout"
    except OSError:
        return code, None, "execution or report publication unavailable"
    except (Error, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        return code, None, "native report rejected"
    # A checked file may never reach its destination. Keep this separate from
    # the final receipt and do not hold a database lock while publishing.
    before_publish(code, data, digest(wire))
    try:
        os.link(report, destination)
    except OSError:
        return code, None, "execution or report publication unavailable"
    return code, data, None


def request(key, profile, target):
    require(profile in PROFILES, "unknown demo profile")
    return dict(schema=CALL_SCHEMA, version=REV, profile=profile, target_sha256=target,
                id="qrun-" + digest(encode([key, profile, target, REV])))


def reserved(reg, key):
    row = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    call = decode(row["response"])
    require(isinstance(call, dict) and call.get("schema") == CALL_SCHEMA and
            isinstance(call.get("target_sha256"), str) and re.fullmatch("[0-9a-f]{64}", call["target_sha256"]) and
            isinstance(call.get("profile"), str) and call["profile"] in PROFILES and
            row["response"] == encode(call) and digest(row["response"]) == row["hash"] and
            call == request(key, call["profile"], call["target_sha256"]), "different or invalid request", 4)
    return call


def _matching_keys(reg, field, value):
    """Search canonical v1 reservations, including launches lost before the receipt."""
    rows = reg.db.execute("SELECT key,response FROM requests WHERE instr(response, ?)", (encode(value),))
    for row in rows:
        other = decode(row["response"])
        if (isinstance(other, dict) and other.get("schema") == CALL_SCHEMA
                and other.get(field) == value):
            key = row["key"]
            require(isinstance(key, str) and key.strip() and len(key) <= 128, "invalid reservation key", 4)
            yield key


def target_reserved(reg, call):
    return any(_matching_keys(reg, "target_sha256", call["target_sha256"]))


def _lookup(reg, key, call_id, target):
    require(sum(x is not None for x in (key, call_id, target)) == 1, "need one call selector")
    if key is None:
        if call_id is not None:
            require(isinstance(call_id, str) and re.fullmatch("qrun-[0-9a-f]{64}", call_id),
                    "expected a complete QuantOs call ID")
            keys = _matching_keys(reg, "id", call_id)
        else:
            keys = _matching_keys(reg, "target_sha256", target)
        key = next(keys, None)
        if key is None and call_id is not None:
            require(not reg.db.execute("SELECT 1 FROM records WHERE kind IN (?,?,?) AND ref=?",
                                       (CAP, CHECKED, "receipt", call_id)).fetchone(), "lost reservation", 4)
        require(key is not None, "unknown call", 3)
        require(next(keys, None) is None, "ambiguous call reservation", 4)
    call = reserved(reg, key)
    require(call, "unknown call", 3)
    return call


def _status(reg, key, *, call_id=None, target=None):
    call = _lookup(reg, key, call_id, target)
    rid = call["id"]
    rows = reg.db.execute("SELECT kind FROM records WHERE kind IN (?,?) AND ref=?",
                          (CAP, "receipt", rid)).fetchall()
    if not rows:
        # Still running, or lost before the final transaction. No automatic resubmission.
        return dict(call=call, execution="unknown", verification="unknown", native_exit=None,
                    asset=None, receipt=None, report_sha256=None, check=None,
                    failure="no committed receipt")
    require(len(rows) == 2, "incomplete call receipt", 4)
    end = reg.get(CAP, rid)
    receipt = reg.get("receipt", rid)
    require(end["id"] == rid and end["receipt_sha256"] == digest(encode(receipt)) and
            receipt["capability"] == CAP and receipt["version"] == REV, "call receipt mismatch", 4)
    ref = receipt["artifacts"][0] if receipt["artifacts"] else None
    data = reg.payload(ref) if ref else None
    return dict(call=call, execution=receipt["execution"], verification=receipt["verification"],
                native_exit=end["native_exit"], asset=ref, receipt=rid,
                report_sha256=data["report_sha256"] if data else None, check=data["check"] if data else None,
                failure=receipt["failure"])


def status(reg, key=None, *, call_id=None, output=None):
    """A report path selects a reservation only. Never read or adopt the report here."""
    target = _destination(output)[1] if output is not None else None
    if reg.db.in_transaction:
        return _status(reg, key, call_id=call_id, target=target)
    with reg.db:
        reg.db.execute("BEGIN")
        return _status(reg, key, call_id=call_id, target=target)


def _evidence(call, code, data, file_sha256):
    return dict(schema="pos.quantos-checked/1", call_sha256=digest(encode(call)),
                native_exit=code, file_sha256=file_sha256, projection_sha256=digest(encode(data)))


def _destination(output):
    path = output.parent.resolve() / output.name
    return path, digest(encode(os.path.normcase(str(path))))


def inspect_report(reg, key, root, output, *, call_id=None):
    """Recheck bytes and arithmetic. Never infer publication, adopt a file or repair a receipt."""
    destination, target = _destination(output)
    with reg.db:
        reg.db.execute("BEGIN")
        previous = _status(reg, key, call_id=call_id)
        call = previous["call"]
        require(call["target_sha256"] == target, "not the reserved destination", 4)
        require(not previous["receipt"] or previous["asset"], "publication was not confirmed", 4)
        try:
            checked = reg.get(CHECKED, call["id"])
        except Error as exc:
            if exc.code == 3:
                raise Error("no pre-publication check for this call", 3) from exc
            raise
    wire = report_bytes(destination)
    fingerprint = digest(wire)
    require(checked["file_sha256"] == fingerprint, "report bytes changed", 4)
    data = projection(archive.blob(root, REV, CSV, 10), decode(wire))
    expected = PROFILES[call["profile"]][2]
    code = int(expected != "complete")
    require(data["check"]["status"] == expected and
            encode(checked) == encode(_evidence(call, code, data, fingerprint)),
            "report does not match the original check", 4)
    if previous["receipt"]:
        require(previous["native_exit"] == code and previous["report_sha256"] == data["report_sha256"] and
                encode(previous["check"]) == encode(data["check"]), "receipt and report disagree", 4)
    return dict(schema="pos.quantos-inspection/1", call=call, execution=previous["execution"],
                verification=previous["verification"], receipt=previous["receipt"], asset=previous["asset"],
                checked_native_exit=code, bytes_match=True, file_origin_authenticated=False,
                file_sha256=fingerprint, report_sha256=data["report_sha256"], check=data["check"])


def finish(reg, key, call, code, data, error):
    result = data["check"]["status"] if data else None
    ok = result == "complete"
    rid = call["id"]
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        require(reserved(reg, key) == call, "call reservation changed", 4)
        refs = [candidate(reg, data)] if data else []
        receipt = dict(schema="pos.receipt/1", id=rid, capability=CAP, node="local", version=REV,
                       attempt=1, scope="demo", artifacts=refs,
                       execution=("completed" if ok else "failed") if data else "unknown",
                       verification="pending" if ok else "unknown",
                       result="合成场景报告对账 " + result if data else "无已核验的本次报告",
                       failure=None if ok else error or "native report: " + result,
                       unknowns=["运行环境未经签名认证", "真实市场、费用和成交可行性未验证"])
        reg.receipt(receipt)
        reg._store(CAP, rid, dict(id=rid, native_exit=code, receipt_sha256=digest(encode(receipt))))


def run(reg, key, root, profile, output):
    destination, target = _destination(output)
    call = request(key, profile, target)
    prior = reserved(reg, key)
    if prior:
        require(prior == call, "idempotency key conflict", 4)
        return status(reg, key)
    require(reg.projects[PROJECT]["version"] == REV and reg.projects[PROJECT]["level"] == "L3"
            and reg.caps[CAP]["project"] == PROJECT, "unregistered QuantOs call", 4)
    require(destination.suffix == ".json" and not destination.is_relative_to(reg.home.resolve())
            and not destination.is_relative_to(root.resolve())
            and not destination.is_relative_to(Path(__file__).resolve().parents[1]),
            "use an external JSON report path", 4)
    require(sys.version_info >= (3, 12), "requires Python 3.12+", 5)
    fresh = False

    def reserve():
        nonlocal fresh
        require(node.admitted(reg), "local admission refused", 4)
        require(not destination.exists() and not destination.is_symlink(), "output already exists", 4)
        require(not target_reserved(reg, call), "output reserved by another call", 4)
        require(not reg.db.execute("SELECT 1 FROM records WHERE kind IN (?,?,?) AND ref=?",
                                   (CAP, CHECKED, "receipt", call["id"])).fetchone(), "call id in use", 4)
        fresh = True
        return call

    def remember(code, data, file_sha256):
        with reg.db:
            reg.db.execute("BEGIN IMMEDIATE")
            require(reserved(reg, key) == call, "call reservation changed", 4)
            reg._store(CHECKED, call["id"], _evidence(call, code, data, file_sha256))

    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        raw = prepare(root, stage)
        # Commit before launch. Never hold a DB lock across the native process.
        reg.transaction(key, call, reserve)
        if fresh:
            finish(reg, key, call, *execute(stage, raw, profile, destination, before_publish=remember))
    return status(reg, key)


def main():
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("run")
    submit.add_argument("--profile", choices=PROFILES, required=True)
    inspect = sub.add_parser("inspect", help="Recheck an existing report against pre-publication evidence")
    for action in (submit, inspect):
        action.add_argument("--quantos", required=True, type=Path)
        action.add_argument("--output", type=Path, required=True)
    submit.add_argument("--key", required=True)
    lookup = sub.add_parser("status", help="Check a reservation without opening the report or running the demo")
    for action in (inspect, lookup):
        by = action.add_mutually_exclusive_group(required=True)
        by.add_argument("--key", help="original submission key")
        by.add_argument("--call", help="full qrun- call ID")
        if action is lookup:
            by.add_argument("--output", type=Path, help="original report destination, even if the file is missing")
    args = parser.parse_args()
    read = args.command != "run"
    reg = Registry(directory(read), readonly=read)
    with closing(reg.db):
        if args.command == "status":
            return status(reg, args.key, call_id=args.call, output=args.output)
        if args.command == "inspect":
            return inspect_report(reg, args.key, args.quantos, args.output, call_id=args.call)
        result = run(reg, args.key, args.quantos, args.profile, args.output)
    from integrations.github.owner_session import after
    return after(reg.home, "quantos.costs", result, quantos=args.quantos, report=args.output)


if __name__ == "__main__":
    sys.exit(respond(main))
