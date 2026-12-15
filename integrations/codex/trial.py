"""Audit the observable events from one opt-in Codex CLI trial. Never execute event text."""
import shlex
from pathlib import Path

from ecosystem.core import decode, encode, require


def matches(command, expected):
    if command == expected:
        return True
    # The CLI may render the same literal command in a shell wrapper.
    argv = shlex.split(command)
    return (len(argv) == 3 and Path(argv[0]).name in ("bash", "sh", "zsh")
            and argv[1] in ("-lc", "-c") and argv[2] == expected)


def response(raw):
    reply = decode(raw)
    require(type(reply) is dict and set(reply) == {"ok", "schema", "data"}
            and reply["ok"] is True and reply["schema"] == "pos.cli/1", "invalid POS response", 4)
    return reply["data"]


def inspect(raw, commands):
    events = [decode(line) for line in raw.splitlines() if line.strip()]
    require([e["type"] for e in events if not e["type"].startswith("item.")] ==
            ["thread.started", "turn.started", "turn.completed"] and
            events[0]["type"] == "thread.started" and events[-1]["type"] == "turn.completed",
            "expected one successful native turn", 4)
    thread = events[0]["thread_id"]
    require(type(thread) is str and thread.strip(), "missing session identity", 4)
    outputs = []
    pending = final = None
    seen = set()
    warnings = 0
    started = False
    for event in events[1:-1]:
        stage = event["type"]
        if stage == "turn.started":
            started = True
            continue
        item = event["item"]
        kind = item["type"]
        if kind == "command_execution":
            require(started and len(outputs) < len(commands) and
                    matches(item["command"], commands[len(outputs)]),
                    "unexpected command or order", 4)
            identifier = item["id"]
            require(isinstance(identifier, str) and identifier and identifier not in seen,
                    "missing or duplicate command identity", 4)
            if stage == "item.started":
                require(pending is None and item["status"] == "in_progress",
                        "overlapping commands", 4)
                pending = identifier
            else:
                require(stage == "item.completed" and identifier == pending and
                        item["status"] == "completed" and type(item["exit_code"]) is int
                        and item["exit_code"] == 0, "incomplete or failed command", 4)
                outputs.append(response(item["aggregated_output"]))
                seen.add(identifier)
                pending = final = None
        elif kind == "agent_message":
            if stage == "item.completed" and started:
                final = item["text"]
        elif kind == "error":
            # Configuration/deprecation notices use this item type. Keep count only.
            warnings += 1
        else:
            require(kind in ("reasoning", "todo_list"), "unexpected activity in trial", 4)
    require(pending is None and len(outputs) == len(commands) and isinstance(final, str),
            "missing commands or final response", 4)
    usage = events[-1].get("usage")
    if usage is not None:
        require(type(usage) is dict, "invalid usage", 4)
        keys = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                "output_tokens", "reasoning_output_tokens")
        usage = {k: usage[k] for k in keys if k in usage}
        require(all(type(n) is int and n >= 0 for n in usage.values()), "invalid token counts", 4)
        if not any(usage.values()):
            usage = None
    return dict(thread=thread, outputs=outputs, answer=decode(final),
                metrics=dict(calls=len(outputs), warnings=warnings, usage=usage))


def check_outputs(observed, expected):
    require(encode(observed["outputs"]) == encode(expected),
            "native command output differs from independently read evidence", 4)


def distinct(first, second):
    require(first["thread"] != second["thread"], "expected different session IDs", 4)
