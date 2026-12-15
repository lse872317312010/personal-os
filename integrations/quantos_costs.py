"""Reconcile a native QuantOs demo report with its pinned public CSV. No trading API."""
import csv
import io
import math
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem import archive
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, content_version, decode, digest, directory, encode, require

PROJECT = "QuantOs"
NATIVE_SCHEMA = "quantos.costs.v1"
REV = "09521714f704bf2ef53213666161b93814848081"
CSV = "examples/backtrader_demo.csv"
INPUT = "d9cdec2e86d24292fa95e776b95643ed603f00d8269efaf4dc8ff109eee4e15e"
META = dict(mode="historical_exploration", adapter_version="1.0.0", engine="backtrader",
            engine_version="1.9.78.123", input_sha256=INPUT, availability="assumed_before_next_open",
            execution="next_open_fixed_adverse_slippage", terminal="mark_to_last_close")
CONDITIONS = ("公开合成日线，SMA 5/15，等量买入持有基准。假设下次开盘前可见，"
              "下次开盘含不利滑点，末次收盘估值。仅演示，未验证流动性或投资有效性。")
PROFILES = {(10000, 5): "complete", (10000, 600): "partial", (1, 5): "failed"}
TOLERANCE = Decimal("1e-8")


def fields(row, names, expected=None):
    fixed = expected or {}
    require(type(row) is dict and set(row) == set(names.split()) | set(fixed) and
            all(row[k] == v and type(row[k]) is type(v) for k, v in fixed.items()),
            "unexpected report fields or metadata", 4)


def amount(value):
    require(type(value) in (int, float) and math.isfinite(value), "not a finite amount", 4)
    return Decimal(str(value))


def match(value, expected):
    require(abs(amount(value) - expected) <= TOLERANCE, "inconsistent accounting", 4)


def settings(config, fee, slip, cash):
    fields(config, "cash fee_bps slip_bps", dict(strategy="sma", fast=5, slow=15, units=50))
    require((amount(config["cash"]), amount(config["fee_bps"]), amount(config["slip_bps"])) ==
            (cash, fee, slip), "unexpected settings", 4)


def portfolio(report, rule, rows, initial, fee, slip):
    """Check recorded fills and balances in decimal. Never submit or match orders."""
    fields(report, "equity orders cash position final_value return_pct max_drawdown_pct fees",
           dict(rule=rule, pending=None))
    prices = [Decimal(row["close"]) for row in rows]
    # The only accepted inputs are the public 120-day fixture and the two published rules.
    # Compare exact sums to avoid rounding a mean close to the crossing.
    if rule == "sma":
        long = [False] * 14 + [sum(prices[i-5:i]) * 3 > sum(prices[i-15:i])
                               for i in range(15, len(rows) + 1)]
    else:
        long = [True] * len(rows)
    signals = [i for i, held in enumerate(long) if held != (i > 0 and long[i-1])]
    orders = report["orders"]
    require(type(orders) is list and len(orders) == len(signals) and signals[-1] < len(rows) - 1
            and type(report["equity"]) is list and len(report["equity"]) == len(rows),
            "missing orders, timestamps or equity", 4)
    fills = {}
    for order, signal in zip(orders, signals, strict=True):
        index = signal + 1
        side = "buy" if long[signal] else "sell"
        fields(order, "price fee cash", dict(signal=signal, fill=index, side=side, units=50))
        sign = 1 if side == "buy" else -1
        price = Decimal(rows[index]["open"]) * (10000 + sign * slip) / 10000
        paid = price * 50 * fee / 10000
        match(order["price"], price)
        match(order["fee"], paid)
        fills[index] = (sign * 50, price, paid, order["cash"])
    cash = peak = Decimal(initial)
    drawdown = fees = Decimal(0)
    position = 0
    for i, close in enumerate(prices):
        if i in fills:
            units, price, paid, balance = fills[i]
            cash -= units * price + paid
            fees += paid
            position += units
            require(cash >= 0 and position in (0, 50), "unfunded execution", 4)
            match(balance, cash)
        value = cash + position * close
        match(report["equity"][i], value)
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) * 100 / peak)
    require(type(report["position"]) is int and report["position"] == position,
            "position mismatch", 4)
    for name, expected in (("final_value", value), ("fees", fees), ("cash", cash),
                           ("return_pct", (value / initial - 1) * 100),
                           ("max_drawdown_pct", drawdown)):
        match(report[name], expected)
    return dict(fills=len(orders), fees=float(fees), final_value=float(value),
                max_drawdown_pct=float(drawdown))


def reconcile(raw, report):
    require(digest(raw) == INPUT, "only the reviewed synthetic demo is eligible", 4)
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    fields(report, "settings status cases", dict(schema=NATIVE_SCHEMA, **META))
    initial, rate = (amount(report["settings"][name]) for name in ("cash", "fee_bps"))
    status = PROFILES.get((initial, rate))
    require(status and report["status"] == status and type(report["cases"]) is list and
            len(report["cases"]) == 3, "wrong profile or missing scenario", 4)
    settings(report["settings"], rate, 2, initial)
    cases = []
    for factor, name in enumerate(("zero", "configured", "double")):
        case = report["cases"][factor]
        fee, slip = rate * factor, 2 * factor
        error = None
        if initial == 1:
            error = "sma 第 16 根未成交（Margin），请检查资金、数量和费用"
        elif fee > 1000:
            error = "单边费率须在 0 到 1000 之间"
        outcome = "failed" if error else "complete"
        fields(case, "fee_bps slip_bps " + ("error" if error else "report"),
               dict(id=name, multiplier=factor, status=outcome))
        require((amount(case["fee_bps"]), amount(case["slip_bps"])) == (fee, slip),
                "wrong fee or slippage multiplier", 4)
        summary = dict(id=name, status=outcome, fee_bps=int(fee), slip_bps=slip)
        if error:
            require(case["error"] == error, "unrecognized failure", 4)
            summary["failure"] = error
        else:
            run = case["report"]
            fields(run, "settings timestamps strategy benchmark", dict(schema="quantos.ohlc.v1", **META))
            settings(run["settings"], fee, slip, initial)
            require(run["timestamps"] == [row["timestamp"] for row in rows], "time mismatch", 4)
            summary["strategy"] = portfolio(run["strategy"], "sma", rows, initial, fee, slip)
            summary["benchmark"] = portfolio(run["benchmark"], "hold", rows, initial, fee, slip)
        cases.append(summary)
    return dict(schema="pos.cost-check/1", status=status, cases=cases, rows=len(rows),
                scope="demo", conditions=CONDITIONS, engine_authenticated=False)


def projection(raw, report):
    # Keep the complete ledger with its producer. A summary alone cannot
    # substitute for presenting that ledger during a later reconciliation.
    return dict(schema="pos.costs/1", report_sha256=digest(encode(report)),
                settings=report["settings"], metadata=META, check=reconcile(raw, report))


def candidate(reg, data):
    return reg._projection("quantos.costs", PROJECT, "experiment",
                           "合成回放成本与逐笔对账 " + data["check"]["status"],
                           REV + ":" + CSV, CONDITIONS, [], data)


def register(reg, raw, report, key):
    require(reg.projects[PROJECT]["version"] == REV and reg.projects[PROJECT]["level"] in ("L2", "L3"),
            "unregistered QuantOs version", 4)
    data = projection(raw, report)
    check = data["check"]
    status = check["status"]

    def insert():
        ref = candidate(reg, data)
        ok = status == "complete"
        receipt = dict(schema="pos.receipt/1", id="costs-" + digest(encode(key)),
                       capability="quantos.costs", node="local", version=REV, attempt=1,
                       execution="completed" if ok else "failed",
                       verification="pending" if ok else "unknown", scope="demo",
                       result="合成场景报告对账 " + status, artifacts=[ref],
                       failure=None if ok else "native report: " + status,
                       unknowns=["执行来源未签名", "真实市场、费用和成交可行性未验证"])
        return dict(asset=ref, receipt=reg.receipt(receipt), check=check)

    return reg.transaction(key, ["quantos.costs/1", REV, data["report_sha256"]], insert)


def review(reg, ref, raw, report):
    asset = reg.get("asset", ref)
    require(asset["id"] == "quantos.costs" and asset["project"] == PROJECT and
            asset["source"] == REV + ":" + CSV and asset["conditions"] == CONDITIONS,
            "wrong cost report", 4)
    data = reg.payload(ref)
    # Early development indexes kept the whole native report. Reconcile the
    # supplied ledger in both cases, without importing or rewriting either.
    verified = projection(raw, report)
    native = isinstance(data, dict) and data.get("schema") == NATIVE_SCHEMA
    require(encode(data) == encode(report if native else verified), "report version mismatch", 4)
    return verified["check"]


def explain(reg, ref, raw, report, *, drawdowns=False):
    """Attribute the benchmark minus strategy gap on the reviewed demo's fixed fill paths."""
    return _explanation(ref, raw, report, review(reg, ref, raw, report), drawdowns=drawdowns)


def _slippage(orders, opens):
    return sum((1 if order["side"] == "buy" else -1) * order["units"] *
               (amount(order["price"]) - opens[order["fill"]]) for order in orders)


def _drawdown(book, timestamps, opens, expected):
    """Locate the already reconciled maximum in the demo's closing equity series."""
    values = [amount(value) for value in book["equity"]]
    high = peak = trough = 0
    worst = Decimal(0)
    for i, value in enumerate(values):
        if value > values[high]:
            high = i
        pct = 100 * (values[high] - value) / values[high]
        if pct > worst:  # Keep the first trough and the first equal high before it.
            worst, peak, trough = pct, high, i
    match(expected, worst)
    recovered = next((timestamps[i] for i in range(trough + 1, len(values))
                      if values[i] >= values[peak]), None)
    # Each validated fill opens or closes the entire 50-unit position at the open.
    held = sum((len(values) - o["fill"]) * (1 if o["side"] == "buy" else -1)
               for o in book["orders"])
    window = [o for o in book["orders"] if peak < o["fill"] <= trough]
    cost = sum((amount(o["fee"]) for o in window), Decimal(0)) + _slippage(window, opens)
    return dict(held_closes=held, closes=len(values), peak_at=timestamps[peak],
                peak_equity=float(values[peak]), trough_at=timestamps[trough],
                trough_equity=float(values[trough]), recovered_at=recovered,
                max_drawdown_pct=float(worst), window_cost=float(cost.quantize(TOLERANCE)))


def _explanation(ref, raw, report, check, *, drawdowns):
    require(check["status"] == "complete", "explanation requires three complete scenarios", 4)
    opens = [Decimal(row["open"]) for row in csv.DictReader(io.StringIO(raw.decode()))]

    def gap(case):
        return amount(case["benchmark"]["final_value"]) - amount(case["strategy"]["final_value"])

    zero = gap(check["cases"][0])
    # On this verified path the benchmark buys once and the SMA rule
    # alternates buy/sell, finishing long. Compare open to open only
    # while the benchmark alone holds the asset.
    base = report["cases"][0]["report"]
    orders = base["strategy"]["orders"]
    starts = base["benchmark"]["orders"] + orders[1::2]
    intervals = []
    total = Decimal(0)
    for start, end in zip(starts, orders[::2], strict=True):
        left, right = start["fill"], end["fill"]
        pnl = (opens[right] - opens[left]) * start["units"]
        total += pnl
        intervals.append(dict(start=base["timestamps"][left], end=base["timestamps"][right],
                              gap=float(pnl)))
    require(abs(total - zero) <= TOLERANCE, "unexplained zero-cost gap", 4)
    cases = []
    for case, native in zip(check["cases"], report["cases"], strict=True):
        run = native["report"]
        difference = gap(case)
        fees = amount(case["strategy"]["fees"]) - amount(case["benchmark"]["fees"])
        slip = _slippage(run["strategy"]["orders"], opens) - _slippage(run["benchmark"]["orders"], opens)
        require(abs(difference - zero - fees - slip) <= TOLERANCE, "unexplained cost gap", 4)
        # Round native binary-price noise only after the accounting identity has passed.
        slip = slip.quantize(TOLERANCE)
        extra = fees + slip
        cases.append(dict(id=case["id"], gap=float(difference), extra_fees=float(fees),
                          extra_slippage=float(slip), extra_cost=float(extra),
                          cost_share_pct=float(100 * extra / difference) if difference else None))
        if drawdowns:
            cases[-1]["drawdowns"] = {
                side: _drawdown(run[side], run["timestamps"], opens, case[side]["max_drawdown_pct"])
                for side in ("strategy", "benchmark")
            }
    return dict(schema="pos.cost-explanation/1", scope=check["scope"], conditions=check["conditions"],
                asset=ref, report_sha256=digest(encode(report)), gap_definition="benchmark_minus_strategy",
                zero_cost_gap=float(zero), flat_intervals=intervals, cases=cases,
                engine_authenticated=check["engine_authenticated"])


def report_bytes(path):
    require(not path.is_symlink() and path.is_file(), "expected a regular demo report", 4)
    with path.open("rb") as stream:
        wire = stream.read(128_001)
    require(0 < len(wire) <= 128_000, "invalid report size", 4)
    return wire


def recheck_file(ref, raw, report, *, drawdowns=False):
    """Reconcile a supplied ledger against its full content reference without reading history."""
    verified = projection(raw, report)
    source = REV + ":" + CSV

    def reference(sha):
        return "quantos.costs@" + content_version(PROJECT, source, CONDITIONS, [], sha)

    # Current references bind the projection. Early references bind the native report.
    schemas = {reference(digest(encode(verified))): verified["schema"],
               reference(verified["report_sha256"]): NATIVE_SCHEMA}
    require(ref in schemas, "report version mismatch", 4)
    check = verified["check"]
    detail = (_explanation(ref, raw, report, check, drawdowns=drawdowns)
              if check["status"] == "complete" else None)
    return dict(schema="pos.cost-recheck/1", scope=check["scope"], matched_ref=ref,
                matched_schema=schemas[ref],
                source=source, canonical_report_sha256=verified["report_sha256"], check=check,
                explanation=detail, index_checked=False, submission_verified=False,
                receipt_verified=False, original_bytes_verified=False, file_origin_authenticated=False,
                engine_authenticated=check["engine_authenticated"])


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--quantos", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    save = sub.add_parser("register")
    save.add_argument("report", type=Path)
    save.add_argument("--key", required=True)
    for name in ("review", "explain", "recheck-file"):
        read = sub.add_parser(name)
        read.add_argument("ref")
        read.add_argument("report", type=Path)
        if name != "review":
            read.add_argument("--drawdowns", action="store_true",
                              help="also locate each complete demo's peak, trough and recovery")
    args = parser.parse_args()
    raw = archive.blob(args.quantos, REV, CSV, 10)
    if args.command == "recheck-file":
        return recheck_file(args.ref, raw, decode(report_bytes(args.report)), drawdowns=args.drawdowns)
    require(args.report.is_file() and args.report.stat().st_size <= 128_000,
            "expected single demo report")
    report = decode(args.report.read_bytes())
    readonly = args.command != "register"
    reg = Registry(directory(readonly), readonly=readonly)
    try:
        if args.command == "explain":
            return explain(reg, args.ref, raw, report, drawdowns=args.drawdowns)
        if readonly:
            return review(reg, args.ref, raw, report)
        return register(reg, raw, report, args.key)
    finally:
        reg.db.close()


if __name__ == "__main__":
    sys.exit(respond(main))
