"""Opt-in Linux handoff test. Use two isolated Codex App Servers without inference."""
import argparse
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ecosystem import verification
from ecosystem.core import Error, decode, encode, require
from integrations.codex import trial


def check(value, message="invalid native shell turn"):
    require(value, message, 4)


def identifier(value):
    check(isinstance(value, str) and value.strip())
    return value


def _turn(messages, request_id, thread, command, cwd):
    # thread/shellCommand replies immediately. Its acknowledgement and the
    # single completed shell turn are BOTH required, in either order.
    check(type(request_id) is int)
    identifier(thread)
    identifier(command)
    turn = item = output = None
    ack = done = False
    chunks = []
    for event in messages:
        check(isinstance(event, dict) and "error" not in event)
        if "id" in event:
            check(not ack and type(event["id"]) is int and event["id"] == request_id
                  and event["result"] == {} and "method" not in event)
            ack = True
        else:
            kind, data = event["method"], event["params"]
            check(not done and data["threadId"] == thread)
            if kind == "turn/started":
                check(turn is None and data["turn"]["status"] == "inProgress")
                turn = identifier(data["turn"]["id"])
            elif kind == "turn/completed":
                check(turn and output and data["turn"]["id"] == turn
                      and data["turn"]["status"] == "completed" and data["turn"].get("error") is None)
                done = True
            elif kind == "item/commandExecution/outputDelta":
                check(item and output is None and data["turnId"] == turn and data["itemId"] == item
                      and isinstance(data["delta"], str))
                chunks.append(data["delta"])
            else:
                entry = data["item"]
                check(turn and data["turnId"] == turn and entry["type"] == "commandExecution"
                      and entry["source"] == "userShell" and entry["cwd"] == str(cwd)
                      and isinstance(entry["command"], str) and trial.matches(entry["command"], command))
                if kind == "item/started":
                    check(item is None and entry["status"] == "inProgress")
                    item = identifier(entry["id"])
                else:
                    check(kind == "item/completed" and item and entry["id"] == item and output is None
                          and entry["status"] == "completed" and type(entry["exitCode"]) is int
                          and entry["exitCode"] == 0)
                    output = entry["aggregatedOutput"]
                    check(isinstance(output, str) and output.strip() and
                          (not chunks or "".join(chunks) == output))
        if ack and done:
            trial.response(output)
            return output
    raise Error("incomplete native shell turn", 4)


def read_turn(messages, request_id, thread, command, cwd):
    try:
        return _turn(messages, request_id, thread, command, cwd)
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError, Error) as exc:
        raise Error("invalid or incomplete native shell turn", 4) from exc


def exchange(proc, seat, command):
    threads, status = [], set()
    warnings = 0

    def send(method, number=None, **params):
        request = dict(method=method)
        if number is not None:
            request.update(id=number, params=params)
        proc.stdin.write(encode(request) + b"\n")
        proc.stdin.flush()

    def events():
        nonlocal warnings
        for _ in range(256):
            line = proc.stdout.readline(1 << 20)
            if not line:
                return
            check(line.endswith(b"\n"))
            event = decode(line)
            check(isinstance(event, dict) and "error" not in event)
            method = event.get("method")
            if "id" in event:
                check("method" not in event and type(event["id"]) is int)
                yield event
            elif method == "configWarning":
                warnings += 1
            elif method == "thread/started":
                info = event["params"]["thread"]
                check(info["ephemeral"] is True)
                threads.append(identifier(info["id"]))
            elif method == "thread/status/changed":
                status.add(identifier(event["params"]["threadId"]))
            elif method != "remoteControl/status/changed":
                yield event
        raise Error("too many host messages", 4)

    stream = events()

    def call(number, method, **params):
        send(method, number, **params)
        response = next(stream, {})
        check(response.get("id") == number and isinstance(response.get("result"), dict))
        return response["result"]

    def loaded(number, expected):
        listing = call(number, "thread/loaded/list")
        check(listing["data"] == expected and not listing.get("nextCursor"))

    call(1, "initialize", clientInfo=dict(name="pos_handoff_check", version="1.0"))
    send("initialized")
    loaded(2, [])
    info = call(3, "thread/start", cwd=str(seat), ephemeral=True, sandbox="workspace-write")["thread"]
    check(info["ephemeral"] is True)
    thread = identifier(info["id"])
    loaded(4, [thread])
    send("thread/shellCommand", 5, threadId=thread, command=command, timeoutMs=45000)
    output = read_turn(stream, 5, thread, command, seat)
    check(call(6, "thread/unsubscribe", threadId=thread)["status"] == "unsubscribed")
    proc.stdin.close()
    check(next(stream, None) is None and threads == [thread] and status <= {thread})
    return thread, output, warnings


def environment(seat, codex):
    home, profile, tmp = (seat / name for name in ("home", "profile", "tmp"))
    for directory in (home, profile, tmp):
        directory.mkdir()
    return dict(HOME=str(home), CODEX_HOME=str(profile), TMPDIR=str(tmp),
                SHELL="/bin/bash", PATH=f"{codex.parent}:/usr/bin:/bin", LANG="C.UTF-8", CI="true",
                GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL="",
                PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")


def timeout(*_):
    raise TimeoutError("native host did not finish")


def absent(group):
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return True
    return False


def abort(proc):
    # The group leader may have exited while a child still holds stdout.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=5)
    deadline = time.monotonic() + 2
    while not absent(proc.pid):
        check(time.monotonic() < deadline, "host group still present")
        time.sleep(0.02)


def host(root, codex, command):
    # userShell does not use the thread's sandbox. Wrap the whole server.
    argv = [codex, "sandbox", "-c", 'sandbox_mode="workspace-write"',
            "--", codex, "app-server", "--stdio"]
    with tempfile.TemporaryDirectory(dir=root) as name:
        seat = Path(name)
        with subprocess.Popen(argv, cwd=root, env=environment(seat, codex), start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            previous = signal.signal(signal.SIGALRM, timeout)
            signal.alarm(75)
            try:
                result = exchange(proc, seat, command)
                # Unsubscribing can leave the thread loaded. Require actual shutdown.
                check(proc.wait(timeout=12) == 0 and absent(proc.pid))
                return result
            except BaseException:
                signal.alarm(0)
                abort(proc)
                raise
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)


def fields(record, **expected):
    check(encode({key: record[key] for key in expected}) == encode(expected))


def before(study, ticket, outcome, plan):
    job = identifier(ticket["id"])
    binding = dict(id=job, input=identifier(study["asset"]),
                   input_receipt=identifier(study["receipt"]), persisted=True)
    check(encode(ticket) == encode(binding) == encode(outcome["submission"]))
    fields(outcome, schema="pos.outcome/1", attempt=None, receipt=None)
    fields(outcome["task"], id=job, state="queued", attempt=0, receipt=None,
           progress=dict(completed=0, total=2, reused=0))
    fields(outcome["task"]["spec"], id=job, input=binding["input"], input_receipt=binding["input_receipt"],
           capability="pulse.verify", migration="Pinned")
    fields(plan, selected=job, blocked_by=[], total=1, more=False)
    return job + ".1"


def after(study, prior, worker, final, node):
    ticket = prior["submission"]
    attempt = ticket["id"] + ".1"
    fields(final, schema="pos.outcome/1", submission=ticket, task=worker)
    fields(worker, id=ticket["id"], state="completed", attempt=1, receipt=attempt,
           progress=dict(completed=2, total=2, reused=0),
           spec=prior["task"]["spec"], checkpoint=prior["task"]["checkpoint"])
    latest = final["attempt"]
    fields(latest, id=attempt, receipt=attempt, state="completed", legacy=False, completed=2, reused=0)
    fields(final["receipt"], id=attempt, attempt=1, capability="pulse.verify", version=latest["verifier"],
           execution="completed", verification="passed", failure=None, scope="simulation", artifacts=[ticket["input"]])
    check(type(latest["pid"]) is int and latest["pid"] > 0)
    fields(node["requested_worker"], attempt=attempt, recorded_pid=latest["pid"], present=False)
    fields(node, schema="pos.node/1", tasks=dict(completed=1), active=[], watched_processes_exited=True,
           workers=[node["requested_worker"]])
    fields(final["recorded"], **study["check"], recomputed=False, conditions=verification.PULSE_CONDITIONS)
    fields(study["check"], scope="simulation", tolerance_a=verification.TOLERANCE_A)
    cases = study["check"]["cases"]
    for case, frame, duty in zip(cases, (2, 7), (20, 40), strict=True):
        fields(case, frame_s=frame, period_ms=10, duty_pct=duty, points=1001)
        error = case["max_error_a"]
        check(type(error) in (float, int) and 0 <= error <= verification.TOLERANCE_A)
    return sum(c["points"] for c in cases)


def exercise(root, oeal, report):
    report["stage"] = "prerequisites"
    binary = shutil.which("codex")
    check(sys.platform == "linux" and binary and oeal.is_dir())
    codex = Path(binary).absolute()
    python = str(Path(sys.executable).absolute())
    home, source = root / "index", root / "frames"
    env = dict(environment(root, codex), POS_HOME=str(home))
    pos = [python, "-B", str(ROOT / "pos")]

    def run(argv, data=b""):
        return subprocess.run(argv, input=data, cwd=ROOT, env=env, check=True,
                              capture_output=True, timeout=60).stdout

    def observe(*args, data=b""):
        return trial.response(run([*pos, "--read-only", *args], data))

    report["stage"] = "synthetic-study"
    run([python, "-B", "-c", "import sys; from pathlib import Path; "
         "from ecosystem.tests.test_study import fixture; fixture(Path(sys.argv[1]))", source])
    run([python, "-B", ROOT / "integrations/local_catalog.py", "--archive", source])
    study = trial.response(run([*pos, "--timeout", "30", "study", "--source", source, "--project", "frames",
                                "--sample", "test", "--oeal", oeal, "--key", "synthetic-study"]))

    report["stage"] = "submit-host"
    prefix = ["env", "POS_HOME=" + str(home), "OPENBLAS_NUM_THREADS=1", *pos]
    submit = shlex.join([*prefix, "submit", study["asset"], "--receipt", study["receipt"],
                         "--key", "synthetic-submission", "--seconds", "30"])
    first, raw, warnings = host(root, codex, submit)
    report["stage"] = "after-submit-exit"
    data = raw.encode()
    ticket = trial.response(data)
    lookup = ["outcome", "--from-submit"]
    prior = observe(*lookup, data=data)
    attempt = before(study, ticket, prior, observe("node", "plan"))
    path = root / "ticket.json"
    with path.open("xb") as stream:
        stream.write(data)

    report["stage"] = "takeover-host"
    run_one = shlex.join([*prefix, "worker", "--from-submit"]) + " < " + shlex.quote(str(path))
    second, worker, more = host(root, codex, run_one)
    report["stage"] = "after-takeover-exit"
    check(first != second and path.read_bytes() == data)
    final = observe(*lookup, "--recorded-cases", data=data)
    node = observe("node", "status", "--attempt", attempt)
    points = after(study, prior, trial.response(worker), final, node)
    return dict(hosts_exited=2, distinct_threads=True, queued_before_claim=True, attempts=1,
                verification="passed", points=points, worker_exited=True, config_warnings=warnings + more)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oeal", required=True, type=Path, help="reviewed local OEAL checkout")
    args = parser.parse_args()
    report = dict(schema="pos.native-handoff/1", scope="linux-synthetic", model_inference_requested=False,
                  ok=False, stage="setup")
    try:
        with tempfile.TemporaryDirectory(prefix="pos-handoff-") as name:
            result = exercise(Path(name).resolve(), args.oeal.resolve(), report)
            report["stage"] = "cleanup"
        report.update(ok=True, stage="complete", **result)
    except (OSError, subprocess.SubprocessError, Error, LookupError, TypeError, ValueError,
            AttributeError, RecursionError) as exc:
        report["failure"] = type(exc).__name__
    print(encode(report).decode())
    return 0 if report["ok"] else 4


if __name__ == "__main__":
    sys.exit(main())
