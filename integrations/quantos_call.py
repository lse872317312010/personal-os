"""Submit one fixed, local QuantOs demonstration or look up its receipt without running it."""
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import archive, node
from ecosystem.cli import Parser, respond
from ecosystem.core import Error, Registry, decode, digest, directory, encode, require
from integrations.quantos_costs import CSV, INPUT, PROJECT, REV, candidate, projection

PROFILES = {"standard": (5, 10000, "complete"), "fee-limit": (600, 10000, "partial"),
            "insufficient-cash": (5, 1, "failed")}
MODULES = ("__init__", "contracts", "interfaces", "time", "decision/__init__", "decision/engine",
           "decision/journal", "backtest/__init__", "backtest/replay", "backtest/_backtrader",
           "backtest/cli")
SOURCE = "19114656e9a287fb82d8a9f82a41216ebad33b1d23ef5ee0344dddc391f5b89f"
CAP = "quantos.call"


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


def execute(stage, raw, profile, destination):
    code = None
    try:
        code = launch(stage, profile)
        if code not in (0, 1):
            return code, None, "native invocation failed"
        report = stage / "costs.json"
        require(not report.is_symlink() and report.is_file() and report.stat().st_size <= 128_000,
                "expected a new demo report")
        data = projection(raw, decode(report.read_bytes()))
        status = PROFILES[profile][2]
        require(data["check"]["status"] == status and code == int(status != "complete"),
                "unexpected native outcome")
        # Exclusive publication on the same filesystem. No old output is ever used as evidence.
        with report.open("rb+") as handle:
            os.fsync(handle.fileno())
        os.link(report, destination)
        return code, data, None
    except subprocess.TimeoutExpired:
        return None, None, "native timeout"
    except OSError:
        return code, None, "execution or report publication unavailable"
    except (Error, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        return code, None, "native report rejected"


def request(key, profile, target):
    require(profile in PROFILES, "unknown demo profile")
    return dict(schema="pos.quantos-call/1", version=REV, profile=profile, target_sha256=target,
                id="qrun-" + digest(encode([key, profile, target, REV])))


def reserved(reg, key):
    row = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    call = decode(row["response"])
    require(isinstance(call, dict) and call.get("schema") == "pos.quantos-call/1" and
            digest(row["response"]) == row["hash"] and
            call == request(key, call["profile"], call["target_sha256"]), "different or invalid request", 4)
    return call


def target_reserved(reg, call):
    """Check existing v1 reservations, including launches lost before the receipt."""
    target = call["target_sha256"]
    # Responses are canonical JSON bytes. Decode only matches, not all task history.
    rows = reg.db.execute("SELECT response FROM requests WHERE instr(response, ?)",
                          (encode(target),))
    for row in rows:
        other = decode(row["response"])
        if (isinstance(other, dict) and other.get("schema") == call["schema"]
                and other.get("target_sha256") == target):
            return True
    return False


def status(reg, key):
    call = reserved(reg, key)
    require(call, "unknown call", 3)
    rid = call["id"]
    row = reg.db.execute("SELECT 1 FROM records WHERE kind=? AND ref=?", (CAP, rid)).fetchone()
    if not row:
        # Still running, or lost before the final transaction. No automatic resubmission.
        return dict(call=call, execution="unknown", verification="unknown", native_exit=None,
                    asset=None, receipt=None, report_sha256=None, check=None,
                    failure="no committed receipt")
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
    destination = output.parent.resolve() / output.name
    call = request(key, profile, digest(encode(os.path.normcase(str(destination)))))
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
        require(not reg.db.execute("SELECT 1 FROM records WHERE kind IN (?,?) AND ref=?",
                                   (CAP, "receipt", call["id"])).fetchone(), "call id in use", 4)
        fresh = True
        return call

    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        raw = prepare(root, stage)
        # Commit before launch. Never hold a DB lock across the native process.
        reg.transaction(key, call, reserve)
        if fresh:
            finish(reg, key, call, *execute(stage, raw, profile, destination))
    return status(reg, key)


def main():
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("run")
    submit.add_argument("--quantos", required=True, type=Path)
    submit.add_argument("--profile", choices=PROFILES, required=True)
    submit.add_argument("--output", type=Path, required=True)
    for action in (submit, sub.add_parser("status")):
        action.add_argument("--key", required=True)
    args = parser.parse_args()
    read = args.command == "status"
    reg = Registry(directory(read), readonly=read)
    with closing(reg.db):
        if read:
            return status(reg, args.key)
        return run(reg, args.key, args.quantos, args.profile, args.output)


if __name__ == "__main__":
    sys.exit(respond(main))
