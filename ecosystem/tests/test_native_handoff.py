"""Synthetic app-server frames only. No shell, host or registry is started."""
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from ecosystem.core import Error, encode
from ecosystem.verification import PULSE_CONDITIONS
from integrations.codex.native_handoff import after, before, exchange, read_turn


CWD = Path("/synthetic/work")
COMMAND = "pos --read-only node plan"
OUTPUT = '{"data":{"state":"已排队"},"ok":true,"schema":"pos.cli/1"}\n'


def frames(raw=OUTPUT, command=COMMAND):
    def event(method, **params):
        return dict(method=method, params=dict(threadId="thread", **params))

    def turn(status):
        return dict(id="turn", status=status, items=[], itemsView="notLoaded")

    def item(status, **more):
        return dict(type="commandExecution", id="item", source="userShell", status=status,
                    cwd=str(CWD), command=command, commandActions=[], **more)

    def delta(text):
        return event("item/commandExecution/outputDelta", turnId="turn", itemId="item", delta=text)

    return [
        dict(id=1, result={}),
        event("turn/started", turn=turn("inProgress")),
        event("item/started", turnId="turn", startedAtMs=10, item=item("inProgress")),
        delta(raw[:12]), delta(raw[12:]),
        event("item/completed", turnId="turn", completedAtMs=11,
              item=item("completed", exitCode=0, aggregatedOutput=raw)),
        event("turn/completed", turn=turn("completed")),
    ]


class NativeHandoffTest(unittest.TestCase):
    def read(self, messages, request_id=1):
        return read_turn(iter(messages), request_id, "thread", COMMAND, CWD)

    def reject(self, messages, request_id=1):
        with self.assertRaises(Error) as raised:
            self.read(messages, request_id)
        self.assertEqual(raised.exception.code, 4)

    def test_ack_before_during_or_after_turn(self):
        ack, *events = frames()
        for position in range(len(events) + 1):
            with self.subTest(position=position):
                self.assertEqual(self.read(events[:position] + [ack] + events[position:]), OUTPUT)

    def test_exact_wrapper_without_deltas(self):
        stream = frames(command=f"/bin/bash -lc '{COMMAND}'")
        self.assertEqual(self.read(stream[:3] + stream[5:]), OUTPUT)

    def test_incomplete_duplicate_and_out_of_order(self):
        stream = frames()
        for end in range(len(stream)):
            with self.subTest(prefix=end):
                self.reject(stream[:end])
        self.reject(stream[1:])  # Successful turn without acknowledgement.
        self.reject(stream[:2] + stream[-1:])  # Empty turn.
        for order in ((0, 0, 1, 2, 3, 4, 5, 6), (0, 1, 1, 2, 3, 4, 5, 6),
                      (0, 1, 2, 2, 3, 4, 5, 6), (0, 1, 2, 3, 4, 5, 5, 6),
                      (0, 1, 3, 2, 4, 5, 6), (0, 1, 2, 3, 5, 4, 6),
                      (0, 1, 2, 3, 4, 6, 5), (1, 2, 3, 4, 5, 6, 6, 0)):
            with self.subTest(order=order):
                self.reject([stream[i] for i in order])

    def test_identity_and_completion(self):
        for i in range(1, 7):
            with self.subTest(other_thread=i):
                stream = frames()
                stream[i]["params"]["threadId"] = "other"
                self.reject(stream)
        for i, path, value in (
            (0, "id", True), (0, "id", 9), (0, "result", None), (0, "error", {}),
            (1, "params.turn.status", "failed"), (6, "params.turn.error", {}),
            (3, "params.turnId", "other"), (3, "params.itemId", "other"),
            (3, "params.delta", "different"), (5, "params.turnId", "other"),
            (5, "params.item.id", "other"), (5, "params.item.exitCode", False),
            (5, "params.item.exitCode", 1), (6, "params.turn.id", "other"),
            (6, "params.turn.status", "interrupted"),
        ):
            with self.subTest(index=i, path=path, value=value):
                stream = frames()
                target = stream[i]
                *parents, field = path.split(".")
                for key in parents:
                    target = target[key]
                target[field] = value
                self.reject(stream)
        self.reject(frames(), request_id=True)

    def test_item_identity_at_both_ends(self):
        for index in (2, 5):
            for field, value in (("source", "agent"), ("cwd", "/other"), ("type", "agentMessage"),
                                 ("status", "failed"), ("command", "echo " + COMMAND)):
                with self.subTest(index=index, field=field):
                    stream = frames()
                    stream[index]["params"]["item"][field] = value
                    self.reject(stream)

    def test_requires_successful_pos_envelope(self):
        for raw in ("", " ", "null", "{}", OUTPUT.replace("true", "false"),
                    OUTPUT.replace("pos.cli/1", "pos.cli/2"), OUTPUT + OUTPUT):
            with self.subTest(raw=raw):
                self.reject(frames(raw))

    def test_exchange_through_eof(self):
        def reply(number, **result):
            return dict(id=number, result=result)

        def replay(messages):
            wire = b"".join(encode(frame) + b"\n" for frame in messages)
            proc = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(wire))
            result = exchange(proc, CWD, COMMAND)
            self.assertTrue(proc.stdin.closed)
            self.assertEqual(proc.stdout.read(), b"")
            return result

        info = dict(id="thread", ephemeral=True)
        started = dict(method="thread/started", params=dict(thread=info))
        status = dict(method="thread/status/changed", params=dict(threadId="thread", status=dict(type="idle")))
        warning = dict(method="configWarning", params=dict(summary="synthetic"))
        head = [reply(1), reply(2, data=[]), reply(3, thread=info), started, reply(4, data=["thread"])]
        turn = [reply(5), *frames()[1:]]
        valid = head + turn + [reply(6, status="unsubscribed")]
        self.assertEqual(replay(valid + [status, warning]), ("thread", OUTPUT, 1))

        extra = frames()[1]
        extra["params"]["turn"]["id"] = "another"
        persistent = dict(info, ephemeral=False)
        cases = {
            "preloaded": [head[0], reply(2, data=["other"]), *valid[2:]],
            "paginated": [head[0], reply(2, data=[], nextCursor="more"), *valid[2:]],
            "persistent": [*head[:2], reply(3, thread=persistent), *valid[3:]],
            "persistent notification": [*head[:3], dict(started, params=dict(thread=persistent)), *valid[4:]],
            "missing start": valid[:3] + valid[4:],
            "wrong loaded thread": [*head[:4], reply(4, data=["other"]), *valid[5:]],
            "request": [*head, dict(id=5, method="item/commandExecution/requestApproval", params={}), *valid[5:]],
            "unsubscribe": [*valid[:-1], reply(6, status="notSubscribed")],
            "late turn": [*valid, extra],
            "foreign status": [*valid, dict(status, params=dict(status["params"], threadId="other"))],
            "duplicate start": [*valid, started],
            "empty reply": [*valid[:-1], {}],
        }
        cases.update({f"EOF at {end}": valid[:end] for end in range(len(valid))})
        for name, messages in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(Error) as raised:
                    replay(messages)
                self.assertEqual(raised.exception.code, 4)

    def test_persisted_and_completed_evidence(self):
        cases = [dict(frame_s=f, period_ms=10, duty_pct=d, points=1001, max_error_a=1e-12)
                 for f, d in [(2, 20), (7, 40)]]
        summary = dict(scope="simulation", cases=cases, tolerance_a=1e-8)
        study = dict(asset="input", receipt="simulation", check=summary)
        ticket = dict(id="job", input="input", input_receipt="simulation", persisted=True)
        spec = dict(id="job", input="input", input_receipt="simulation", migration="Pinned",
                    capability="pulse.verify")
        task = dict(id="job", spec=spec, attempt=0, state="queued", checkpoint="checkpoint", receipt=None,
                    progress=dict(completed=0, reused=0, total=2))
        prior = dict(schema="pos.outcome/1", submission=ticket, task=task, attempt=None, receipt=None)
        plan = dict(selected="job", blocked_by=[], total=1, more=False)
        self.assertEqual(before(study, ticket, prior, plan), "job.1")
        for changed, observed, order in [
            (dict(ticket, persisted=1), prior, plan), (ticket, prior, dict(plan, selected="other")),
            (ticket, dict(prior, task=dict(task, attempt=False)), plan),
            (ticket, dict(prior, task=dict(task, spec=dict(spec, input_receipt="other"))), plan),
        ]:
            with self.assertRaises(Error):
                before(study, changed, observed, order)

        worker = dict(task, attempt=1, receipt="job.1", state="completed",
                      progress=dict(completed=2, reused=0, total=2))
        attempt = dict(id="job.1", pid=123, receipt="job.1", verifier="v", state="completed",
                       completed=2, reused=0, legacy=False)
        receipt = dict(id="job.1", attempt=1, capability="pulse.verify", version="v", failure=None,
                       execution="completed", verification="passed", scope="simulation", artifacts=["input"])
        recorded = dict(summary, recomputed=False, conditions=PULSE_CONDITIONS)
        final = dict(prior, task=worker, attempt=attempt, receipt=receipt, recorded=recorded)
        observed = dict(attempt="job.1", recorded_pid=123, present=False)
        node = dict(schema="pos.node/1", tasks=dict(completed=1), active=[], watched_processes_exited=True,
                    workers=[observed], requested_worker=observed)
        self.assertEqual(after(study, prior, worker, final, node), 2002)
        for record, field, value in [
            (worker, "checkpoint", "other"), (attempt, "pid", 456), (attempt, "receipt", "other"),
            (attempt, "completed", 1), (attempt, "reused", 1), (receipt, "verification", "unknown"),
            (recorded, "recomputed", True), (recorded, "tolerance_a", 1.0),
            (observed, "present", None), (node, "active", ["job.1"]), (node, "tasks", {}),
            (cases[0], "frame_s", 3), (cases[1], "max_error_a", 1e-7),
        ]:
            with self.subTest(field=field, value=value):
                # Keep any matching references together, including the two reports.
                copy, *evidence = deepcopy([record, study, prior, worker, final, node])
                copy[field] = value
                with self.assertRaises(Error):
                    after(*evidence)
