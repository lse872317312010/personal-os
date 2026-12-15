"""Test the checker with local CLI data and constructed events. Never invoke a model here."""
import copy
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

from ecosystem.core import Error, decode, encode
from ecosystem.tests.test_study import fixture
from integrations.codex import accept, answer, trial


def events(commands, raw, result, thread="one"):
    rows = [dict(type="thread.started", thread_id=thread), dict(type="turn.started")]
    for i, (command, output) in enumerate(zip(commands, raw, strict=True)):
        base = dict(id=str(i), type="command_execution", command="bash -lc " + shlex.quote(command))
        rows.append(dict(type="item.started", item=dict(**base, status="in_progress")))
        rows.append(dict(type="item.completed", item=dict(**base, status="completed", exit_code=0,
                                                            aggregated_output=output.decode())))
    rows.append(dict(type="item.completed", item=dict(type="agent_message", text=encode(result).decode())))
    rows.append(dict(type="turn.completed", usage=dict(input_tokens=11, output_tokens=9)))
    return rows


def jsonl(rows):
    return b"\n".join(map(encode, rows))


class Audit(unittest.TestCase):
    def setUp(self):
        self.commands = ["POS_HOME='study space' python3 pos --read-only discover --query PWM"]
        self.output = [encode(dict(schema="pos.cli/1", ok=True, data=dict(index="missing")))]
        self.rows = events(self.commands, self.output, {"ok": True})

    def test_sessions_commands_output_and_usage_are_separate_checks(self):
        for schema in (answer.WRITER, answer.READER, answer.WEB_READER):
            Draft202012Validator.check_schema(schema)
        self.assertEqual(set(answer.WEB_READER["required"]) - set(answer.READER["required"]),
                         {"commit", "sha256"})
        record = trial.inspect(jsonl(self.rows), self.commands)
        trial.check_outputs(record, [{"index": "missing"}])
        self.assertEqual(record["metrics"]["usage"]["output_tokens"], 9)
        with self.assertRaises(Error):
            trial.check_outputs(record, [{"index": "available"}])
        with self.assertRaises(Error):
            trial.distinct(record, record)
        self.rows[-1]["usage"] = dict(input_tokens=0, output_tokens=0)
        self.assertIsNone(trial.inspect(jsonl(self.rows), self.commands)["metrics"]["usage"])

    def test_failed_extra_unsuccessful_or_incomplete_calls_are_not_evidence(self):
        for change in (dict(command="echo pos discover PWM"), dict(exit_code=False),
                       dict(exit_code=1), dict(status="declined"), dict(id="different"),
                       dict(type="mcp_tool_call"), dict(aggregated_output='{"ok":true}'),
                       dict(aggregated_output='{"ok":true,"ok":false}')):
            rows = copy.deepcopy(self.rows)
            rows[3]["item"].update(change)
            with self.subTest(change=change), self.assertRaises(Error):
                trial.inspect(jsonl(rows), self.commands)
        for rows in (self.rows[:-1], self.rows[1:], self.rows + self.rows,
                     self.rows[:2] + self.rows[3:], self.rows[:3] + self.rows[4:],
                     self.rows[:4] + self.rows[2:], self.rows[:-1] + [dict(type="turn.failed")],
                     self.rows[:2] + [dict(type="error", message="failed")] + self.rows[2:]):
            with self.assertRaises(Error):
                trial.inspect(jsonl(rows), self.commands)

    def test_numeric_text_alone_does_not_identify_authentication_failure(self):
        for message, expected in ((b"points: 401", "exited 1"),
                                  (b"sign in again", "authentication failed")):
            proc = subprocess.CompletedProcess(["codex"], 1, stdout=message, stderr=b"")
            with patch.object(subprocess, "run", return_value=proc), self.assertRaisesRegex(Error, expected):
                accept.run(["codex"], Path.cwd())


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
class OfflineTrial(unittest.TestCase):
    def test_real_pos_commands_synthetic_native_events_and_swapped_answer(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        local = Path(temp.name).resolve()
        home, archive = local / "new folder", local / "frames"
        fixture(archive)
        env = {**os.environ, "POS_HOME": str(home)}
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", archive],
                       env=env, capture_output=True, check=True)
        argv = ["accept.py", "--source", str(archive), "--project", "frames", "--sample",
                "test", "--oeal", os.environ["OEAL_ROOT"], "--key", "fixture"]
        run = accept.run
        stored = {}
        seen = []

        def local_only(cmd, directory):
            if cmd[0] != "codex":
                return run(cmd, directory)
            prompt = cmd[-1]
            schema = decode(Path(cmd[cmd.index("--output-schema") + 1]).read_bytes())
            mode = cmd[cmd.index("-s") + 1]
            seen.append(mode)
            if mode == "read-only":
                for k in ("asset", "source", "receipt"):
                    self.assertNotIn(stored[k], prompt)
            scripts = [line for line in prompt.splitlines() if line.startswith("POS_HOME=")]
            outputs = []
            actual = []
            for script in scripts:
                if script.endswith(" REF"):
                    script = script[:-3] + stored["asset"]
                assignment, interpreter, program, *args = shlex.split(script)
                self.assertEqual(assignment, "POS_HOME=" + str(home))
                self.assertEqual([interpreter, program], [sys.executable, str(accept.ROOT / "pos")])
                actual.append(script)
                outputs.append(run([interpreter, program, *args], directory))
            data = trial.response(outputs[-1])
            if mode == "workspace-write":
                stored.update(data)
                reply = dict(asset=data["asset"], source=data["source"], receipt=data["receipt"],
                             scope=data["check"]["scope"])
            else:
                reply = {name: data[name] for name in schema["required"] if name in data}
                reply.update(hardware_measured=False, interpretation="限定条件下的单周期模型结果")
                for row in reply["cases"]:
                    row["final_id_a"] = round(row["final_id_a"], 6)
                changed = copy.deepcopy(reply)
                first, last = changed["cases"]
                first["final_id_a"], last["final_id_a"] = last["final_id_a"], first["final_id_a"]
                evidence = trial.response(outputs[-1])
                local = answer.reader(reply, evidence)
                self.assertEqual(local["schema"], "pos.answer-check/1")
                self.assertNotIn("copy_match", local)
                self.assertEqual(local["session_separation"], "not_checked")
                for bad in (changed, dict(reply, source="wrong"), dict(reply, hardware_measured=True),
                            dict(reply, unknowns=[]), dict(reply, conditions="simulated"),
                            dict(reply, cases=list(reversed(reply["cases"])))):
                    with self.assertRaises(Error):
                        answer.reader(bad, evidence)
            Draft202012Validator(schema).validate(reply)
            return jsonl(events(actual, outputs, reply, mode))

        with patch.dict(os.environ, env), patch.object(sys, "argv", argv), \
                patch.object(accept, "run", side_effect=local_only):
            result = accept.main()
        self.assertEqual(seen, ["workspace-write", "read-only"])
        self.assertEqual(result["discovery"]["calls"], 2)
        self.assertEqual(result["reuse"]["calls"], 3)
        self.assertIn("manual", result["review"])
        self.assertNotIn("accepted", result)
